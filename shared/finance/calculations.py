# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Deterministic financial calculations used by authorized MCP servers and tests.

All calculations operate on integer paise and Decimal arithmetic—never binary float.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from statistics import median
from typing import Iterable

from shared.finance.dates import days_in_month
from shared.finance.money import format_inr

PCT_QUANT = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class TransactionRecord:
    """Immutable projection of a financial transaction for deterministic computation."""

    id: str
    tx_type: str  # 'income' | 'expense' | 'refund'
    amount_paise: int
    category_slug: str
    category_name: str
    occurred_on: date
    merchant: str = ""
    description: str = ""


@dataclass(frozen=True, slots=True)
class FinancialSummary:
    """Aggregated income, gross/net expenses, refunds, and savings in integer paise."""

    total_income_paise: int
    gross_expense_paise: int
    total_refund_paise: int
    net_expense_paise: int
    net_balance_paise: int
    savings_rate_pct: Decimal | None
    transaction_count: int


@dataclass(frozen=True, slots=True)
class CategoryTotal:
    """Category-level expense and refund breakdown."""

    category_slug: str
    category_name: str
    gross_expense_paise: int
    refund_paise: int
    net_expense_paise: int
    share_of_net_expenses_pct: Decimal | None
    transaction_count: int


@dataclass(frozen=True, slots=True)
class BudgetStatusResult:
    """Budget utilization and status classification."""

    category_slug: str
    category_name: str
    month: str
    budget_paise: int
    gross_spent_paise: int
    refund_paise: int
    net_spent_paise: int
    remaining_paise: int
    utilization_pct: Decimal | None
    status: str  # 'under_budget' | 'near_limit' | 'over_budget'


@dataclass(frozen=True, slots=True)
class ComparisonResult:
    """Period-over-period expense comparison."""

    period_a_label: str
    period_b_label: str
    period_a_paise: int
    period_b_paise: int
    difference_paise: int
    percentage_change: Decimal | None
    change_status: str  # 'increased' | 'decreased' | 'unchanged' | 'new_spending_from_zero'


@dataclass(frozen=True, slots=True)
class AnomalyResult:
    """Explainable statistical outlier finding (never labeled as confirmed fraud)."""

    transaction_id: str
    occurred_on: date
    category_slug: str
    category_name: str
    merchant: str
    amount_paise: int
    baseline_median_paise: int
    baseline_mean_paise: int
    ratio_to_median: Decimal
    z_score: Decimal | None
    reason: str


def _round_pct(value: Decimal) -> Decimal:
    return value.quantize(PCT_QUANT, rounding=ROUND_HALF_UP)


def calculate_percentage_change(previous_paise: int, current_paise: int) -> tuple[Decimal | None, str]:
    """Compute percentage change from previous to current using Decimal.

    Zero-previous-period rule:
    - previous == 0 and current == 0 -> (Decimal("0.00"), "unchanged")
    - previous == 0 and current != 0 -> (None, "new_spending_from_zero")
    """
    if previous_paise == 0:
        if current_paise == 0:
            return Decimal("0.00"), "unchanged"
        return None, "new_spending_from_zero"

    diff = Decimal(current_paise - previous_paise)
    pct = _round_pct((diff / Decimal(abs(previous_paise))) * Decimal(100))
    if current_paise > previous_paise:
        return pct, "increased"
    if current_paise < previous_paise:
        return pct, "decreased"
    return Decimal("0.00"), "unchanged"


def calculate_savings_percentage_change(previous_paise: int, current_paise: int) -> tuple[Decimal | None, str]:
    """Compute savings percentage change with safe handling for zero/negative baselines.

    - previous == 0 and current == 0 -> (Decimal("0.00"), "unchanged")
    - previous == 0 and current != 0 -> (None, "no_baseline")
    - previous < 0 and current >= 0 -> (None, "turned_positive")  (avoids misleading >100% sign inversion)
    - previous > 0 and current < 0 -> (pct, "turned_negative")
    - previous < 0 and current < 0 -> (None, "deficit_both_periods")
    """
    if previous_paise == 0:
        if current_paise == 0:
            return Decimal("0.00"), "unchanged"
        return None, "no_baseline"
    if previous_paise < 0:
        if current_paise >= 0:
            return None, "turned_positive"
        return None, "deficit_both_periods"

    diff = Decimal(current_paise - previous_paise)
    pct = _round_pct((diff / Decimal(previous_paise)) * Decimal(100))
    if current_paise < 0:
        return pct, "turned_negative"
    if current_paise > previous_paise:
        return pct, "increased"
    if current_paise < previous_paise:
        return pct, "decreased"
    return Decimal("0.00"), "unchanged"


def calculate_financial_summary(records: Iterable[TransactionRecord]) -> FinancialSummary:
    """Calculate income, gross expenses, refunds, net expenses, and net balance."""
    income = 0
    gross_expense = 0
    refunds = 0
    count = 0

    for rec in records:
        if rec.amount_paise <= 0:
            raise ValueError(f"Transaction {rec.id} has non-positive amount {rec.amount_paise}.")
        count += 1
        if rec.tx_type == "income":
            income += rec.amount_paise
        elif rec.tx_type == "expense":
            gross_expense += rec.amount_paise
        elif rec.tx_type == "refund":
            refunds += rec.amount_paise
        else:
            raise ValueError(f"Unknown transaction type {rec.tx_type!r}.")

    net_expense = gross_expense - refunds
    net_balance = income - net_expense
    savings_rate: Decimal | None = None
    if income > 0:
        savings_rate = _round_pct((Decimal(net_balance) / Decimal(income)) * Decimal(100))

    return FinancialSummary(
        total_income_paise=income,
        gross_expense_paise=gross_expense,
        total_refund_paise=refunds,
        net_expense_paise=net_expense,
        net_balance_paise=net_balance,
        savings_rate_pct=savings_rate,
        transaction_count=count,
    )


def compute_category_totals(records: Iterable[TransactionRecord]) -> list[CategoryTotal]:
    """Aggregate expense and refund totals by category, sorted descending by net expense."""
    buckets: dict[str, dict[str, object]] = {}
    total_net_expense = 0

    for rec in records:
        if rec.tx_type == "income":
            continue
        if rec.tx_type not in ("expense", "refund"):
            raise ValueError(f"Unsupported tx_type {rec.tx_type!r} in category totals.")

        entry = buckets.get(rec.category_slug)
        if entry is None:
            entry = {
                "slug": rec.category_slug,
                "name": rec.category_name,
                "gross": 0,
                "refund": 0,
                "count": 0,
            }
            buckets[rec.category_slug] = entry

        entry["count"] = int(entry["count"]) + 1  # type: ignore[arg-type]
        if rec.tx_type == "expense":
            entry["gross"] = int(entry["gross"]) + rec.amount_paise  # type: ignore[arg-type]
            total_net_expense += rec.amount_paise
        else:
            entry["refund"] = int(entry["refund"]) + rec.amount_paise  # type: ignore[arg-type]
            total_net_expense -= rec.amount_paise

    results: list[CategoryTotal] = []
    for entry in buckets.values():
        gross = int(entry["gross"])  # type: ignore[arg-type]
        refund = int(entry["refund"])  # type: ignore[arg-type]
        net = gross - refund
        share: Decimal | None = None
        if total_net_expense > 0 and net >= 0:
            share = _round_pct((Decimal(net) / Decimal(total_net_expense)) * Decimal(100))
        results.append(
            CategoryTotal(
                category_slug=str(entry["slug"]),
                category_name=str(entry["name"]),
                gross_expense_paise=gross,
                refund_paise=refund,
                net_expense_paise=net,
                share_of_net_expenses_pct=share,
                transaction_count=int(entry["count"]),  # type: ignore[arg-type]
            )
        )

    results.sort(key=lambda item: (-item.net_expense_paise, item.category_slug))
    return results


def classify_budget_status(budget_paise: int, net_spent_paise: int) -> str:
    """Classify budget health: under_budget (<80%), near_limit (80%..100%), over_budget (>100%)."""
    if budget_paise <= 0:
        raise ValueError("Budget amount must be positive.")
    if net_spent_paise > budget_paise:
        return "over_budget"
    # 80% threshold using integer math to avoid float inaccuracies
    if net_spent_paise * 100 >= budget_paise * 80:
        return "near_limit"
    return "under_budget"


def calculate_budget_status(
    *,
    category_slug: str,
    category_name: str,
    month: str,
    budget_paise: int,
    gross_spent_paise: int,
    refund_paise: int,
) -> BudgetStatusResult:
    """Compute remaining budget and utilization percentage."""
    if budget_paise <= 0:
        raise ValueError("Budget amount must be greater than zero.")
    net_spent = gross_spent_paise - refund_paise
    remaining = budget_paise - net_spent
    utilization = _round_pct((Decimal(max(net_spent, 0)) / Decimal(budget_paise)) * Decimal(100))
    status = classify_budget_status(budget_paise, net_spent)

    return BudgetStatusResult(
        category_slug=category_slug,
        category_name=category_name,
        month=month,
        budget_paise=budget_paise,
        gross_spent_paise=gross_spent_paise,
        refund_paise=refund_paise,
        net_spent_paise=net_spent,
        remaining_paise=remaining,
        utilization_pct=utilization,
        status=status,
    )


def calculate_comparison(
    period_a_label: str,
    period_a_paise: int,
    period_b_label: str,
    period_b_paise: int,
) -> ComparisonResult:
    """Compare spending between period A (earlier) and period B (later)."""
    pct, status = calculate_percentage_change(period_a_paise, period_b_paise)
    return ComparisonResult(
        period_a_label=period_a_label,
        period_b_label=period_b_label,
        period_a_paise=period_a_paise,
        period_b_paise=period_b_paise,
        difference_paise=period_b_paise - period_a_paise,
        percentage_change=pct,
        change_status=status,
    )


def calculate_average_daily_spending(
    net_expense_paise: int,
    year: int,
    month: int,
    *,
    as_of_date: date | None = None,
) -> dict[str, object]:
    """Compute average daily spending with explicit denominator documentation.

    - For a completed month (or when `as_of_date` is outside the target month),
      denominator = `days_in_month(year, month)` (handles leap years).
    - For an active month (`as_of_date` within `(year, month)`), primary denominator =
      `as_of_date.day` (days elapsed in IST), while also returning `days_in_month`
      and `full_month_denominator_avg_paise` for transparency.
    """
    total_days = days_in_month(year, month)
    if as_of_date is not None and as_of_date.year == year and as_of_date.month == month:
        denominator_days = as_of_date.day
        denominator_type = "days_elapsed_in_current_month"
    else:
        denominator_days = total_days
        denominator_type = "calendar_days_in_month"

    avg_paise = int(
        (Decimal(net_expense_paise) / Decimal(denominator_days)).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
    full_month_avg_paise = int(
        (Decimal(net_expense_paise) / Decimal(total_days)).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )

    return {
        "net_expense_paise": net_expense_paise,
        "average_daily_paise": avg_paise,
        "denominator_days": denominator_days,
        "denominator_type": denominator_type,
        "calendar_days_in_month": total_days,
        "full_month_denominator_avg_paise": full_month_avg_paise,
    }


def detect_unusual_expenses(
    records: Iterable[TransactionRecord],
    *,
    min_history_count: int = 5,
    median_multiplier: Decimal = Decimal("2.5"),
    z_threshold: Decimal = Decimal("2.0"),
) -> tuple[list[AnomalyResult], str | None]:
    """Explainable statistical baseline outlier detection for expense transactions.

    Requires at least `min_history_count` expense transactions overall (and >=3 in a
    category for category-specific comparison, otherwise falls back to global baseline
    if global >= min_history_count). Never claims confirmed fraud.
    """
    expenses = [r for r in records if r.tx_type == "expense"]
    if len(expenses) < min_history_count:
        return (
            [],
            f"Insufficient expense history ({len(expenses)} expenses; at least {min_history_count} required for baseline comparison).",
        )

    by_category: dict[str, list[TransactionRecord]] = {}
    for rec in expenses:
        by_category.setdefault(rec.category_slug, []).append(rec)

    findings: list[AnomalyResult] = []

    for rec in expenses:
        cat_recs = by_category[rec.category_slug]
        use_category = len(cat_recs) >= 4
        peer_amounts = [
            r.amount_paise for r in (cat_recs if use_category else expenses) if r.id != rec.id
        ]
        if len(peer_amounts) < 3:
            peer_amounts = [r.amount_paise for r in expenses if r.id != rec.id]
            use_category = False
        if not peer_amounts:
            continue

        med_val = Decimal(str(median(peer_amounts)))
        mean_val = Decimal(sum(peer_amounts)) / Decimal(len(peer_amounts))
        variance = sum((Decimal(x) - mean_val) ** 2 for x in peer_amounts) / Decimal(len(peer_amounts))
        std_val = variance.sqrt() if variance > 0 else Decimal(0)

        ratio = (Decimal(rec.amount_paise) / med_val).quantize(PCT_QUANT, rounding=ROUND_HALF_UP) if med_val > 0 else Decimal("0.00")
        z_score: Decimal | None = None
        if std_val > 0:
            z_score = ((Decimal(rec.amount_paise) - mean_val) / std_val).quantize(
                PCT_QUANT, rounding=ROUND_HALF_UP
            )

        flagged_by_ratio = med_val > 0 and ratio >= median_multiplier
        flagged_by_z = z_score is not None and z_score >= z_threshold

        # Require both statistical significance or very strong ratio (>= 3.0x median) to reduce noise
        if flagged_by_ratio and (flagged_by_z or ratio >= Decimal("3.0")):
            scope_label = f"{rec.category_name} category" if use_category else "overall expense"
            med_int = int(med_val.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            mean_int = int(mean_val.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            reason = (
                f"Amount {format_inr(rec.amount_paise)} is {ratio}x the {scope_label} "
                f"peer median ({format_inr(med_int)})"
            )
            if z_score is not None:
                reason += f" (z-score {z_score} against peer mean {format_inr(mean_int)})"
            reason += ". Flagged for review as a statistical outlier, not confirmed fraud."

            findings.append(
                AnomalyResult(
                    transaction_id=rec.id,
                    occurred_on=rec.occurred_on,
                    category_slug=rec.category_slug,
                    category_name=rec.category_name,
                    merchant=rec.merchant,
                    amount_paise=rec.amount_paise,
                    baseline_median_paise=med_int,
                    baseline_mean_paise=mean_int,
                    ratio_to_median=ratio,
                    z_score=z_score,
                    reason=reason,
                )
            )

    findings.sort(key=lambda item: (-item.amount_paise, item.occurred_on))
    return findings, None
