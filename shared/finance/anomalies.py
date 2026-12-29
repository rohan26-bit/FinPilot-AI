# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Advanced explainable unusual spending detection engine.

Uses robust median + MAD (Median Absolute Deviation) and IQR statistics strictly
with integer paise and Decimal arithmetic. Excludes the evaluated transaction from
its own baseline, prevents future data leakage, handles zero variance/MAD, refunds,
normal expected rent/recurring bills, sparse categories, and detects:
- unusually large expenses
- unexpected category spending increases (monthly spikes)
- significant changes in recurring payment amounts
- potential duplicate transactions

NEVER describes flagged items as confirmed fraud.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from shared.finance.categorization import normalize_merchant_name
from shared.finance.money import format_inr
from shared.finance.recurring import detect_recurring_expenses

MIN_PEER_SAMPLES = 4


def _decimal_median(values: list[int]) -> Decimal:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return Decimal(ordered[mid])
    return (Decimal(ordered[mid - 1]) + Decimal(ordered[mid])) / Decimal("2")


def _decimal_percentile(values: list[int], pct: Decimal) -> Decimal:
    ordered = sorted(values)
    n = len(ordered)
    if n == 1:
        return Decimal(ordered[0])
    idx = (Decimal(n - 1) * pct) / Decimal("100")
    lo = int(idx)
    hi = min(lo + 1, n - 1)
    frac = idx - Decimal(lo)
    return Decimal(ordered[lo]) + (Decimal(ordered[hi]) - Decimal(ordered[lo])) * frac


def _to_date(val: Any) -> date | None:
    if isinstance(val, date):
        return val
    if isinstance(val, str):
        try:
            return date.fromisoformat(val[:10])
        except ValueError:
            return None
    return None


def _round_paise(val: Decimal) -> int:
    return int(val.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _format_month_label(ym: str) -> str:
    """Format 'YYYY-MM' as readable month name, e.g. 'December 2026'."""
    try:
        y, m = int(ym[:4]), int(ym[5:7])
        return date(y, m, 1).strftime("%B %Y")
    except (ValueError, IndexError):
        return ym


def detect_unusual_spending_advanced(
    transactions: list[dict[str, Any]],
    *,
    month: str | None = None,
    acknowledgements: dict[str, dict[str, Any]] | None = None,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Run multi-signal explainable unusual spending detection with strict self & future exclusion."""
    ack_map = acknowledgements or {}
    expenses: list[dict[str, Any]] = []
    refunds: list[dict[str, Any]] = []
    for tx in transactions:
        tx_type = tx.get("tx_type")
        amt = tx.get("amount_paise")
        dt = _to_date(tx.get("occurred_on"))
        if not isinstance(amt, int) or amt <= 0 or dt is None:
            continue
        if as_of_date is not None and dt > as_of_date:
            continue
        row = {
            "id": str(tx.get("id") or ""),
            "amount_paise": amt,
            "occurred_on": dt,
            "month": f"{dt.year:04d}-{dt.month:02d}",
            "category_slug": str(tx.get("category_slug") or "other").lower(),
            "category_name": str(tx.get("category_name") or "Other"),
            "merchant": str(tx.get("merchant") or "").strip(),
            "norm_merchant": normalize_merchant_name(str(tx.get("merchant") or "")),
        }
        if tx_type == "expense":
            expenses.append(row)
        elif tx_type == "refund":
            refunds.append(row)

    # Identify known normal recurring bills (rent, fixed subscriptions, stable recurring payments)
    # so expected unchanged charges are not flagged as category-level outliers — while still
    # catching genuine price increases and abnormal deviations via recurring_price_change.
    recurring_info = detect_recurring_expenses(
        [{**e, "tx_type": "expense"} for e in expenses],
        as_of_date=as_of_date,
    )
    normal_recurring_by_merch: dict[str, dict[str, Any]] = {}
    for cand in recurring_info["candidates"]:
        normal_recurring_by_merch[cand["normalized_merchant"]] = cand

    target_expenses = [e for e in expenses if (month is None or e["month"] == month)]
    findings: list[dict[str, Any]] = []
    insufficient_history_count = 0
    seen_finding_keys: set[str] = set()

    # 1. Unusually large individual expenses (robust median + MAD / IQR, exclude self, NO future leakage)
    for tx in target_expenses:
        # Exclude self and ANY transaction strictly after tx.occurred_on (no future leakage!)
        peers = [
            e["amount_paise"]
            for e in expenses
            if e["id"] != tx["id"]
            and e["category_slug"] == tx["category_slug"]
            and e["occurred_on"] <= tx["occurred_on"]
        ]
        # Skip stable, expected recurring charges (rent, fixed subscriptions, fixed recurring)
        # only when the merchant has established consistent history and the amount matches
        # its merchant-specific baseline without a recent price jump.
        rec = normal_recurring_by_merch.get(tx["norm_merchant"])
        if rec and not rec["amount_changed_recently"]:
            typical_paise = int(rec["typical_amount_paise"])
            within_baseline = typical_paise > 0 and (
                Decimal(abs(tx["amount_paise"] - typical_paise)) / Decimal(typical_paise)
                <= Decimal("0.08")
            )
            if rec["kind"] == "rent" and within_baseline:
                continue
            if (
                rec["kind"] in ("subscription", "fixed_recurring")
                and not rec["is_variable"]
                and int(rec["occurrence_count"]) >= 3
                and within_baseline
            ):
                continue

        if len(peers) < MIN_PEER_SAMPLES:
            insufficient_history_count += 1
            continue

        med = _decimal_median(peers)
        abs_devs = [abs(Decimal(p) - med) for p in peers]
        mad = _decimal_median([_round_paise(d) for d in abs_devs])
        q1 = _decimal_percentile(peers, Decimal("25"))
        q3 = _decimal_percentile(peers, Decimal("75"))
        iqr = q3 - q1

        amt_d = Decimal(tx["amount_paise"])
        is_flagged = False
        method = "median_mad"
        threshold_d = Decimal("0")
        reason = ""

        if mad > 0:
            # Modified z-score equivalent: 0.6745 * (x - median) / MAD >= 3.5 -> threshold = med + (3.5/0.6745)*MAD
            mod_z = (Decimal("0.6745") * (amt_d - med)) / mad
            threshold_d = med + (Decimal("3.5") * mad) / Decimal("0.6745")
            if mod_z >= Decimal("3.5") and amt_d >= med * Decimal("1.8"):
                is_flagged = True
                ratio = (amt_d / med).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if med > 0 else Decimal("0")
                reason = (
                    f"{format_inr(tx['amount_paise'])} is {ratio}x the typical {tx['category_name']} expense "
                    f"({format_inr(_round_paise(med))})."
                )
        elif iqr > 0:
            method = "iqr"
            threshold_d = q3 + Decimal("1.5") * iqr
            if amt_d > threshold_d and amt_d >= med * Decimal("1.8"):
                is_flagged = True
                reason = (
                    f"{format_inr(tx['amount_paise'])} is well above your usual {tx['category_name']} range "
                    f"(typical {format_inr(_round_paise(med))})."
                )
        else:
            # Zero variance / zero MAD baseline: flag only large relative jump (>= 2.0x)
            method = "zero_variance_ratio"
            threshold_d = med * Decimal("2.0")
            if med > 0 and amt_d >= threshold_d:
                is_flagged = True
                ratio = (amt_d / med).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                reason = (
                    f"Previous {tx['category_name']} expenses were consistently {format_inr(_round_paise(med))}; "
                    f"this expense is {ratio}x higher."
                )

        if is_flagged:
            fkey = f"tx:{tx['id']}"
            seen_finding_keys.add(fkey)
            ack = ack_map.get(fkey)
            findings.append(
                {
                    "finding_key": fkey,
                    "finding_type": "large_expense",
                    "finding_scope": "transaction",
                    "transaction_id": tx["id"],
                    "occurred_on": tx["occurred_on"].isoformat(),
                    "period_label": tx["occurred_on"].strftime("%d %b %Y"),
                    "month": tx["month"],
                    "category_slug": tx["category_slug"],
                    "category_name": tx["category_name"],
                    "merchant": tx["merchant"],
                    "amount_paise": tx["amount_paise"],
                    "amount_inr_formatted": format_inr(tx["amount_paise"]),
                    "gross_amount_paise": tx["amount_paise"],
                    "refund_amount_paise": 0,
                    "net_amount_paise": tx["amount_paise"],
                    "amount_basis": "transaction",
                    "baseline_paise": _round_paise(med),
                    "baseline_inr_formatted": format_inr(_round_paise(med)),
                    "threshold_paise": _round_paise(threshold_d),
                    "threshold_inr_formatted": format_inr(_round_paise(threshold_d)),
                    "peer_count": len(peers),
                    "method": method,
                    "review_priority": "high" if (med > 0 and amt_d >= med * Decimal("3.0")) else "medium",
                    "reason": reason,
                    "disclaimer": "Flagged for review only — not confirmed fraud.",
                    "acknowledgement_status": str(ack["status"]) if ack else None,
                }
            )

    # 2. Recurring payment amount changes
    for cand in recurring_info["candidates"]:
        if not cand["amount_changed_recently"]:
            continue
        last_dt = cand["last_observed_date"]
        if month is not None and not last_dt.startswith(month):
            continue
        fkey = f"rec_chg:{cand['normalized_merchant']}:{last_dt}"
        if fkey in seen_finding_keys:
            continue
        seen_finding_keys.add(fkey)
        ack = ack_map.get(fkey)
        try:
            period_lbl = date.fromisoformat(last_dt[:10]).strftime("%d %b %Y")
        except ValueError:
            period_lbl = last_dt
        findings.append(
            {
                "finding_key": fkey,
                "finding_type": "recurring_price_change",
                "finding_scope": "transaction",
                "transaction_id": None,
                "occurred_on": last_dt,
                "period_label": period_lbl,
                "month": last_dt[:7],
                "category_slug": cand["category_slug"],
                "category_name": cand["category_name"],
                "merchant": cand["merchant"],
                "amount_paise": cand["last_amount_paise"],
                "amount_inr_formatted": cand["last_amount_inr_formatted"],
                "gross_amount_paise": cand["last_amount_paise"],
                "refund_amount_paise": 0,
                "net_amount_paise": cand["last_amount_paise"],
                "amount_basis": "transaction",
                "baseline_paise": cand["typical_amount_paise"],
                "baseline_inr_formatted": cand["typical_amount_inr_formatted"],
                "threshold_paise": None,
                "threshold_inr_formatted": None,
                "peer_count": cand["occurrence_count"],
                "method": "recurring_baseline",
                "review_priority": "medium",
                "reason": (
                    f"Recurring payment to {cand['merchant']} changed from typical "
                    f"{cand['typical_amount_inr_formatted']} to {cand['last_amount_inr_formatted']}."
                ),
                "disclaimer": "Recurring amount change for review only.",
                "acknowledgement_status": str(ack["status"]) if ack else None,
            }
        )

    # 3. Unexpected monthly category spending spikes (distinguish GROSS vs NET clearly!)
    monthly_cat_gross: dict[tuple[str, str], int] = defaultdict(int)
    monthly_cat_refunds: dict[tuple[str, str], int] = defaultdict(int)
    cat_names: dict[str, str] = {}
    for e in expenses:
        monthly_cat_gross[(e["month"], e["category_slug"])] += e["amount_paise"]
        cat_names[e["category_slug"]] = e["category_name"]
    for rf in refunds:
        monthly_cat_refunds[(rf["month"], rf["category_slug"])] += rf["amount_paise"]

    check_months = [month] if month else sorted({e["month"] for e in expenses})
    for m in check_months:
        if m is None:
            continue
        m_label = _format_month_label(m)
        for cat_slug in sorted(cat_names):
            cur_gross = monthly_cat_gross.get((m, cat_slug), 0)
            cur_refund = monthly_cat_refunds.get((m, cat_slug), 0)
            cur_net = max(cur_gross - cur_refund, 0)
            if cur_net <= 0:
                continue
            prior_nets = [
                max(monthly_cat_gross[(pm, pc)] - monthly_cat_refunds.get((pm, pc), 0), 0)
                for (pm, pc) in monthly_cat_gross
                if pc == cat_slug and pm < m and max(monthly_cat_gross[(pm, pc)] - monthly_cat_refunds.get((pm, pc), 0), 0) > 0
            ]
            if len(prior_nets) < 2:
                continue
            med_prior = _decimal_median(prior_nets)
            if med_prior > 0 and Decimal(cur_net) >= med_prior * Decimal("1.6"):
                ratio = (Decimal(cur_net) / med_prior).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                fkey = f"cat_spike:{m}:{cat_slug}"
                if fkey in seen_finding_keys:
                    continue
                seen_finding_keys.add(fkey)
                ack = ack_map.get(fkey)
                if cur_refund > 0:
                    basis_note = (
                        f"Net spending {format_inr(cur_net)} (gross {format_inr(cur_gross)} − "
                        f"refunds {format_inr(cur_refund)})"
                    )
                else:
                    basis_note = f"Net spending {format_inr(cur_net)}"
                findings.append(
                    {
                        "finding_key": fkey,
                        "finding_type": "category_spike",
                        "finding_scope": "monthly",
                        "transaction_id": None,
                        "occurred_on": None,
                        "period_label": m_label,
                        "month": m,
                        "category_slug": cat_slug,
                        "category_name": cat_names[cat_slug],
                        "merchant": cat_names[cat_slug],
                        "amount_paise": cur_net,
                        "amount_inr_formatted": format_inr(cur_net),
                        "gross_amount_paise": cur_gross,
                        "gross_amount_inr_formatted": format_inr(cur_gross),
                        "refund_amount_paise": cur_refund,
                        "refund_amount_inr_formatted": format_inr(cur_refund),
                        "net_amount_paise": cur_net,
                        "net_amount_inr_formatted": format_inr(cur_net),
                        "amount_basis": "net_category_monthly",
                        "baseline_paise": _round_paise(med_prior),
                        "baseline_inr_formatted": format_inr(_round_paise(med_prior)),
                        "threshold_paise": _round_paise(med_prior * Decimal("1.6")),
                        "threshold_inr_formatted": format_inr(_round_paise(med_prior * Decimal("1.6"))),
                        "peer_count": len(prior_nets),
                        "method": "category_month_median",
                        "review_priority": "medium",
                        "reason": (
                            f"{cat_names[cat_slug]} {basis_note} in {m_label} is "
                            f"{ratio}x your prior median monthly net spend ({format_inr(_round_paise(med_prior))})."
                        ),
                        "disclaimer": "Monthly category increase for review only — not confirmed fraud.",
                        "acknowledgement_status": str(ack["status"]) if ack else None,
                    }
                )

    # 4. Potential duplicate transactions (same merchant, exact amount, within 1 day)
    sorted_target = sorted(target_expenses, key=lambda e: (e["norm_merchant"], e["amount_paise"], e["occurred_on"]))
    for i in range(1, len(sorted_target)):
        prev_tx = sorted_target[i - 1]
        cur_tx = sorted_target[i]
        if (
            cur_tx["norm_merchant"]
            and cur_tx["norm_merchant"] == prev_tx["norm_merchant"]
            and cur_tx["amount_paise"] == prev_tx["amount_paise"]
            and abs((cur_tx["occurred_on"] - prev_tx["occurred_on"]).days) <= 1
        ):
            fkey = f"dup:{cur_tx['id']}"
            if fkey in seen_finding_keys:
                continue
            seen_finding_keys.add(fkey)
            ack = ack_map.get(fkey)
            findings.append(
                {
                    "finding_key": fkey,
                    "finding_type": "potential_duplicate",
                    "finding_scope": "transaction",
                    "transaction_id": cur_tx["id"],
                    "occurred_on": cur_tx["occurred_on"].isoformat(),
                    "period_label": cur_tx["occurred_on"].strftime("%d %b %Y"),
                    "month": cur_tx["month"],
                    "category_slug": cur_tx["category_slug"],
                    "category_name": cur_tx["category_name"],
                    "merchant": cur_tx["merchant"],
                    "amount_paise": cur_tx["amount_paise"],
                    "amount_inr_formatted": format_inr(cur_tx["amount_paise"]),
                    "gross_amount_paise": cur_tx["amount_paise"],
                    "refund_amount_paise": 0,
                    "net_amount_paise": cur_tx["amount_paise"],
                    "amount_basis": "transaction",
                    "baseline_paise": prev_tx["amount_paise"],
                    "baseline_inr_formatted": format_inr(prev_tx["amount_paise"]),
                    "threshold_paise": None,
                    "threshold_inr_formatted": None,
                    "peer_count": 2,
                    "method": "duplicate_heuristic",
                    "review_priority": "medium",
                    "reason": (
                        f"Identical amount ({format_inr(cur_tx['amount_paise'])}) at {cur_tx['merchant']} "
                        f"within 1 day ({prev_tx['occurred_on'].isoformat()} and {cur_tx['occurred_on'].isoformat()})."
                    ),
                    "disclaimer": "Potential duplicate for review — could be two legitimate purchases.",
                    "acknowledgement_status": str(ack["status"]) if ack else None,
                }
            )

    # Sort deterministically: transaction-level findings FIRST newest-to-oldest (by date, then amount desc),
    # followed by monthly category findings newest-to-oldest (by month, then amount desc).
    tx_findings = sorted(
        [f for f in findings if f.get("finding_scope") == "transaction"],
        key=lambda f: (f.get("occurred_on") or "", int(f.get("amount_paise") or 0)),
        reverse=True,
    )
    monthly_findings = sorted(
        [f for f in findings if f.get("finding_scope") == "monthly"],
        key=lambda f: (f.get("month") or "", int(f.get("amount_paise") or 0)),
        reverse=True,
    )
    ordered_findings = tx_findings + monthly_findings

    sufficient = len(target_expenses) > 0 and (len(ordered_findings) > 0 or insufficient_history_count < len(target_expenses))
    return {
        "month": month,
        "sufficient_history": sufficient,
        "evaluated_count": len(target_expenses),
        "insufficient_history_count": insufficient_history_count,
        "method": "robust_median_mad_and_iqr",
        "flagged_transactions": ordered_findings,
        "transaction_findings_count": len(tx_findings),
        "monthly_findings_count": len(monthly_findings),
        "latest_transaction_finding": tx_findings[0] if tx_findings else None,
        "notice": (
            f"Evaluated {len(target_expenses)} expense(s) ({insufficient_history_count} had insufficient peer history). "
            "Flagged entries are statistical anomalies for human review — never confirmed fraud."
        ),
    }
