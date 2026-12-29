# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Deterministic financial arithmetic, currency formatting, and calendar utilities."""

from shared.finance.calculations import (
    AnomalyResult,
    BudgetStatusResult,
    CategoryTotal,
    ComparisonResult,
    FinancialSummary,
    TransactionRecord,
    calculate_average_daily_spending,
    calculate_budget_status,
    calculate_comparison,
    calculate_financial_summary,
    calculate_percentage_change,
    classify_budget_status,
    compute_category_totals,
    detect_unusual_expenses,
)
from shared.finance.dates import (
    IST_TZ,
    calendar_month_bounds,
    current_ist_date,
    current_ist_now,
    days_in_month,
    parse_iso_date,
    parse_month_string,
    to_ist_datetime,
)
from shared.finance.money import (
    CURRENCY_CODE,
    CURRENCY_SYMBOL,
    MoneyValidationError,
    format_inr,
    format_paise_plain,
    paise_to_decimal_inr,
    parse_inr_to_paise,
)

__all__ = [
    "CURRENCY_CODE",
    "CURRENCY_SYMBOL",
    "IST_TZ",
    "MoneyValidationError",
    "AnomalyResult",
    "BudgetStatusResult",
    "CategoryTotal",
    "ComparisonResult",
    "FinancialSummary",
    "TransactionRecord",
    "calculate_average_daily_spending",
    "calculate_budget_status",
    "calculate_comparison",
    "calculate_financial_summary",
    "calculate_percentage_change",
    "calendar_month_bounds",
    "classify_budget_status",
    "compute_category_totals",
    "current_ist_date",
    "current_ist_now",
    "days_in_month",
    "detect_unusual_expenses",
    "format_inr",
    "format_paise_plain",
    "paise_to_decimal_inr",
    "parse_inr_to_paise",
    "parse_iso_date",
    "parse_month_string",
    "to_ist_datetime",
]
