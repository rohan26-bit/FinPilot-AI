# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Deterministic recurring expense and subscription detection engine.

Uses integer paise and Decimal arithmetic only. Distinguishes fixed subscriptions,
rent, variable recurring utilities, weekly/quarterly bills, and repeated irregular
purchases (like groceries or restaurants) which MUST NOT be falsely flagged as
subscriptions. Never creates future transactions automatically and labels all
projections clearly as estimates.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from statistics import median
from typing import Any

from shared.finance.categorization import normalize_merchant_name
from shared.finance.money import format_inr

_IRREGULAR_CATEGORY_SLUGS = {"groceries", "food", "shopping", "entertainment"}


def _add_months(dt: date, months: int, anchor_day: int | None = None) -> date:
    """Add calendar months safely preserving month-end semantics (e.g. Jan 31 -> Feb 28/29)."""
    total_m = (dt.month - 1) + months
    year = dt.year + total_m // 12
    month = (total_m % 12) + 1
    last_day = calendar.monthrange(year, month)[1]
    target_day = anchor_day if anchor_day is not None else dt.day
    return date(year, month, min(target_day, last_day))


def _month_diff(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month)


def _median_int(vals: list[int]) -> int:
    if not vals:
        return 0
    m = median(vals)
    return int(Decimal(str(m)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _coeff_of_variation(vals: list[int]) -> Decimal:
    if len(vals) < 2:
        return Decimal("0")
    mean_v = sum(Decimal(v) for v in vals) / Decimal(len(vals))
    if mean_v <= 0:
        return Decimal("0")
    var = sum((Decimal(v) - mean_v) ** 2 for v in vals) / Decimal(len(vals))
    std = var.sqrt()
    return (std / mean_v).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


@dataclass(slots=True)
class RecurringCandidate:
    candidate_key: str
    merchant: str
    normalized_merchant: str
    category_slug: str
    category_name: str
    frequency: str  # "weekly" | "monthly" | "quarterly"
    kind: str  # "subscription" | "rent" | "utility" | "fixed_recurring" | "variable_recurring"
    is_subscription: bool
    is_variable: bool
    typical_amount_paise: int
    monthly_equivalent_paise: int
    last_amount_paise: int
    last_observed_date: str
    estimated_next_date: str
    estimated_next_range: str
    occurrence_count: int
    missing_cycles: int
    confidence_label: str  # "high" | "medium" | "low"
    explanation: str
    amount_changed_recently: bool
    supporting_dates: list[str]
    feedback_status: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_key": self.candidate_key,
            "merchant": self.merchant,
            "normalized_merchant": self.normalized_merchant,
            "category_slug": self.category_slug,
            "category_name": self.category_name,
            "frequency": self.frequency,
            "kind": self.kind,
            "is_subscription": self.is_subscription,
            "is_variable": self.is_variable,
            "is_estimate": True,
            "typical_amount_paise": self.typical_amount_paise,
            "typical_amount_inr_formatted": format_inr(self.typical_amount_paise),
            "monthly_equivalent_paise": self.monthly_equivalent_paise,
            "monthly_equivalent_inr_formatted": format_inr(self.monthly_equivalent_paise),
            "last_amount_paise": self.last_amount_paise,
            "last_amount_inr_formatted": format_inr(self.last_amount_paise),
            "last_observed_date": self.last_observed_date,
            "estimated_next_date": self.estimated_next_date,
            "estimated_next_range": self.estimated_next_range,
            "occurrence_count": self.occurrence_count,
            "missing_cycles": self.missing_cycles,
            "confidence_label": self.confidence_label,
            "explanation": self.explanation,
            "amount_changed_recently": self.amount_changed_recently,
            "supporting_dates": self.supporting_dates,
            "feedback_status": self.feedback_status,
        }


def detect_recurring_expenses(
    transactions: list[dict[str, Any]],
    *,
    as_of_date: date | None = None,
    feedback_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Analyze expense transactions deterministically to identify recurring payment patterns.

    Expected fields per transaction dict:
    `tx_type`, `amount_paise`, `occurred_on` (date or ISO str), `merchant`,
    `category_slug`, `category_name`.
    """
    fb_map = feedback_map or {}
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for tx in transactions:
        if tx.get("tx_type") != "expense":
            continue
        amt = tx.get("amount_paise")
        if not isinstance(amt, int) or amt <= 0:
            continue
        raw_dt = tx.get("occurred_on")
        if isinstance(raw_dt, str):
            try:
                dt = date.fromisoformat(raw_dt[:10])
            except ValueError:
                continue
        elif isinstance(raw_dt, date):
            dt = raw_dt
        else:
            continue
        if as_of_date is not None and dt > as_of_date:
            continue

        norm_m = normalize_merchant_name(str(tx.get("merchant") or ""))
        if not norm_m:
            continue
        cat_slug = str(tx.get("category_slug") or "other").lower()
        key = f"{norm_m}|{cat_slug}"
        groups[key].append(
            {
                "dt": dt,
                "amount_paise": amt,
                "merchant": str(tx.get("merchant") or norm_m).strip(),
                "norm_merchant": norm_m,
                "category_slug": cat_slug,
                "category_name": str(tx.get("category_name") or cat_slug.replace("_", " ").title()),
            }
        )

    candidates: list[RecurringCandidate] = []
    for _, items in groups.items():
        if len(items) < 2:
            continue
        items.sort(key=lambda x: x["dt"])

        # Deduplicate same-day identical entries so double taps don't look weekly
        deduped: list[dict[str, Any]] = []
        for it in items:
            if deduped and deduped[-1]["dt"] == it["dt"]:
                if it["amount_paise"] > deduped[-1]["amount_paise"]:
                    deduped[-1] = it
                continue
            deduped.append(it)

        if len(deduped) < 2:
            continue

        cat_slug = deduped[-1]["category_slug"]
        cat_name = deduped[-1]["category_name"]
        norm_m = deduped[-1]["norm_merchant"]
        display_m = deduped[-1]["merchant"]

        # Require >=3 occurrences normally; allow 2 only for quarterly or explicit rent/subscriptions
        is_explicit_recurring_cat = cat_slug in ("rent", "subscriptions", "utilities")
        if len(deduped) < 3 and not is_explicit_recurring_cat:
            continue

        dates = [it["dt"] for it in deduped]
        amounts = [it["amount_paise"] for it in deduped]
        gaps = [(dates[i] - dates[i - 1]).days for i in range(1, len(dates))]
        if not gaps:
            continue

        med_gap = Decimal(str(median(gaps)))
        cv_amt = _coeff_of_variation(amounts)

        freq: str | None = None
        missing_cycles = 0
        expected_cycle_days = Decimal("30")

        # Classify interval pattern
        if Decimal("6") <= med_gap <= Decimal("8") and len(deduped) >= 3:
            # Weekly pattern: most gaps should be 5..9 days
            good_gaps = sum(1 for g in gaps if 5 <= g <= 9)
            if good_gaps >= len(gaps) * 0.7:
                freq = "weekly"
                expected_cycle_days = Decimal("7")
                missing_cycles = sum(max(0, round(g / 7.0) - 1) for g in gaps if g > 10)
        elif Decimal("25") <= med_gap <= Decimal("36"):
            month_diffs = [_month_diff(dates[i - 1], dates[i]) for i in range(1, len(dates))]
            good_m = sum(1 for md in month_diffs if md == 1)
            if good_m >= 1 and (good_m / len(month_diffs)) >= 0.5:
                freq = "monthly"
                expected_cycle_days = Decimal("30")
                missing_cycles = sum(max(0, md - 1) for md in month_diffs if md >= 2)
        elif is_explicit_recurring_cat and Decimal("25") <= med_gap <= Decimal("65"):
            month_diffs = [_month_diff(dates[i - 1], dates[i]) for i in range(1, len(dates))]
            if any(md == 1 for md in month_diffs) and all(1 <= md <= 2 for md in month_diffs):
                freq = "monthly"
                expected_cycle_days = Decimal("30")
                missing_cycles = sum(max(0, md - 1) for md in month_diffs if md >= 2)
        elif Decimal("80") <= med_gap <= Decimal("100"):
            month_diffs = [_month_diff(dates[i - 1], dates[i]) for i in range(1, len(dates))]
            good_q = sum(1 for md in month_diffs if md == 3)
            if good_q >= 1 and (good_q / len(month_diffs)) >= 0.6:
                freq = "quarterly"
                expected_cycle_days = Decimal("91")
                missing_cycles = sum(max(0, (md // 3) - 1) for md in month_diffs if md >= 5)

        if freq is None:
            continue

        # Handle missed months in monthly series (e.g., paid Jan, Feb, Apr -> med_gap ~30..45)
        if freq == "monthly":
            # Also require day-of-month regularity for irregular categories like food/groceries
            day_spread = max(d.day for d in dates) - min(d.day for d in dates)
            # Treat end-of-month (28..31) as clustered
            is_month_end = all(d.day >= 28 for d in dates)
            if is_month_end:
                day_spread = 3
            if cat_slug in _IRREGULAR_CATEGORY_SLUGS:
                # Repeated restaurant or grocery visits are NOT recurring bills unless both
                # nearly identical amount AND tight day-of-month schedule across >=3 cycles!
                if len(deduped) < 3 or cv_amt > Decimal("0.08") or day_spread > 4:
                    continue

        is_variable = cv_amt > Decimal("0.08")
        # Reject wildly inconsistent variable charges for non-utility categories
        if cat_slug not in ("utilities", "rent") and cv_amt > Decimal("0.35"):
            continue

        typical_amt = _median_int(amounts)
        last_amt = amounts[-1]
        prev_typical = _median_int(amounts[:-1]) if len(amounts) >= 2 else typical_amt
        amount_changed_recently = False
        if prev_typical > 0:
            delta_ratio = abs(Decimal(last_amt) - Decimal(prev_typical)) / Decimal(prev_typical)
            amount_changed_recently = delta_ratio >= Decimal("0.10")

        if freq == "weekly":
            monthly_eq = int((Decimal(typical_amt) * Decimal("52") / Decimal("12")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            next_dt = dates[-1] + timedelta(days=7)
            next_range = f"{(next_dt - timedelta(days=1)).isoformat()} to {(next_dt + timedelta(days=1)).isoformat()}"
        elif freq == "quarterly":
            monthly_eq = int((Decimal(typical_amt) / Decimal("3")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            anchor_day = _median_int([d.day for d in dates])
            next_dt = _add_months(dates[-1], 3, anchor_day=anchor_day)
            next_range = f"{(next_dt - timedelta(days=3)).isoformat()} to {(next_dt + timedelta(days=3)).isoformat()}"
        else:
            monthly_eq = typical_amt
            anchor_day = _median_int([d.day for d in dates])
            next_dt = _add_months(dates[-1], 1, anchor_day=anchor_day)
            next_range = f"{(next_dt - timedelta(days=2)).isoformat()} to {(next_dt + timedelta(days=2)).isoformat()}"

        if cat_slug == "subscriptions":
            kind = "subscription"
            is_sub = True
        elif cat_slug == "rent":
            kind = "rent"
            is_sub = False
        elif cat_slug == "utilities":
            kind = "utility"
            is_sub = False
        elif not is_variable and freq in ("monthly", "quarterly"):
            kind = "fixed_recurring"
            is_sub = cat_slug in ("education", "other") and cv_amt <= Decimal("0.05")
        else:
            kind = "variable_recurring"
            is_sub = False

        # Explainable qualitative confidence label (never fabricated %)
        if len(deduped) >= 4 and missing_cycles == 0 and cv_amt <= Decimal("0.12"):
            conf_label = "high"
        elif len(deduped) >= 3 and missing_cycles <= 1 and (not is_variable or cat_slug == "utilities"):
            conf_label = "medium"
        else:
            conf_label = "low"

        cand_key = f"{norm_m}|{freq}|{cat_slug}"
        fb = fb_map.get(cand_key)
        fb_status = str(fb["status"]) if fb and fb.get("status") else None

        var_desc = "variable amount" if is_variable else "consistent fixed amount"
        miss_desc = f", {missing_cycles} missed cycle(s)" if missing_cycles > 0 else ""
        chg_desc = " (recent amount change detected)" if amount_changed_recently else ""
        explanation = (
            f"Observed {len(deduped)} {freq} payment(s) to {display_m} with {var_desc}"
            f"{miss_desc} (median interval ~{expected_cycle_days} days){chg_desc}."
        )

        candidates.append(
            RecurringCandidate(
                candidate_key=cand_key,
                merchant=display_m,
                normalized_merchant=norm_m,
                category_slug=cat_slug,
                category_name=cat_name,
                frequency=freq,
                kind=kind,
                is_subscription=is_sub,
                is_variable=is_variable,
                typical_amount_paise=typical_amt,
                monthly_equivalent_paise=monthly_eq,
                last_amount_paise=last_amt,
                last_observed_date=dates[-1].isoformat(),
                estimated_next_date=next_dt.isoformat(),
                estimated_next_range=next_range,
                occurrence_count=len(deduped),
                missing_cycles=missing_cycles,
                confidence_label=conf_label,
                explanation=explanation,
                amount_changed_recently=amount_changed_recently,
                supporting_dates=[d.isoformat() for d in dates[-6:]],
                feedback_status=fb_status,
            )
        )

    candidates.sort(key=lambda c: (-c.monthly_equivalent_paise, c.merchant.lower()))
    active_cands = [c for c in candidates if c.feedback_status != "dismissed"]
    monthly_total_paise = sum(c.monthly_equivalent_paise for c in active_cands)

    return {
        "candidates": [c.to_dict() for c in candidates],
        "active_count": len(active_cands),
        "subscription_count": sum(1 for c in active_cands if c.is_subscription),
        "estimated_monthly_total_paise": monthly_total_paise,
        "estimated_monthly_total_inr_formatted": format_inr(monthly_total_paise),
        "notice": "All frequencies and next payment dates are deterministic estimates from historical data. No future transactions are created automatically.",
    }
