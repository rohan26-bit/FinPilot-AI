"""Unit tests for deterministic INR financial arithmetic, calendar bounds, and fixed fixtures."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from database.seeds.fixtures import (
    EXPECTED_DEC_2026,
    EXPECTED_DEC_2026_FOOD_BUDGET,
    EXPECTED_NOV_2026,
    FIXTURE_TRANSACTIONS,
)
from shared.finance.calculations import (
    TransactionRecord,
    calculate_average_daily_spending,
    calculate_budget_status,
    calculate_comparison,
    calculate_financial_summary,
    calculate_percentage_change,
    compute_category_totals,
    detect_unusual_expenses,
)
from shared.finance.dates import (
    IST_TZ,
    calendar_month_bounds,
    days_in_month,
    parse_month_string,
    to_ist_datetime,
)
from shared.finance.money import MoneyValidationError, format_inr, parse_inr_to_paise

pytestmark = pytest.mark.unit


def test_parse_inr_to_paise_valid_formats() -> None:
    assert parse_inr_to_paise("1500") == 150_000
    assert parse_inr_to_paise("₹1,500.50") == 150_050
    assert parse_inr_to_paise("INR 1,25,000.05") == 12_500_005
    assert parse_inr_to_paise(250) == 25_000
    assert parse_inr_to_paise(Decimal("99.99")) == 9_999


def test_parse_inr_to_paise_rejects_float_and_excess_precision() -> None:
    with pytest.raises(MoneyValidationError, match="float"):
        parse_inr_to_paise(15.25)  # type: ignore[arg-type]
    with pytest.raises(MoneyValidationError, match="2 decimal places"):
        parse_inr_to_paise("10.125")
    with pytest.raises(MoneyValidationError):
        parse_inr_to_paise("0")
    with pytest.raises(MoneyValidationError):
        parse_inr_to_paise("-50")
    with pytest.raises(MoneyValidationError):
        parse_inr_to_paise("NaN")


def test_indian_currency_formatting() -> None:
    assert format_inr(12_500_000) == "₹1,25,000.00"
    assert format_inr(150_050) == "₹1,500.50"
    assert format_inr(-150_000) == "-₹1,500.00"


def test_calendar_bounds_leap_year_and_ist_timezone() -> None:
    assert days_in_month(2024, 2) == 29
    assert days_in_month(2026, 2) == 28
    start, end_excl = calendar_month_bounds(2024, 2)
    assert start == date(2024, 2, 1)
    assert end_excl == date(2024, 3, 1)

    start_dec, end_dec = calendar_month_bounds(2026, 12)
    assert start_dec == date(2026, 12, 1)
    assert end_dec == date(2027, 1, 1)

    utc_dt = datetime(2026, 12, 24, 20, 0, tzinfo=timezone.utc)
    ist_dt = to_ist_datetime(utc_dt)
    assert ist_dt.tzinfo == IST_TZ
    assert ist_dt.date() == date(2026, 12, 25)

    assert parse_month_string("2026-11") == (2026, 11)
    with pytest.raises(ValueError):
        parse_month_string("2026-13")


def test_percentage_change_and_zero_previous_period() -> None:
    pct, status = calculate_percentage_change(3_300_000, 4_000_000)
    assert pct == Decimal("21.21")
    assert status == "increased"

    pct_zero_both, st_both = calculate_percentage_change(0, 0)
    assert pct_zero_both == Decimal("0.00")
    assert st_both == "unchanged"

    pct_from_zero, st_from_zero = calculate_percentage_change(0, 420_000)
    assert pct_from_zero is None
    assert st_from_zero == "new_spending_from_zero"


def test_average_daily_spending_denominators() -> None:
    # Completed month uses full calendar days (Feb 2024 leap year = 29 days)
    leap_avg = calculate_average_daily_spending(290_000, 2024, 2, as_of_date=date(2026, 12, 24))
    assert leap_avg["denominator_days"] == 29
    assert leap_avg["average_daily_paise"] == 10_000
    assert leap_avg["denominator_type"] == "calendar_days_in_month"

    # Active current month uses elapsed days up to as_of_date
    mtd_avg = calculate_average_daily_spending(2_400_000, 2026, 12, as_of_date=date(2026, 12, 24))
    assert mtd_avg["denominator_days"] == 24
    assert mtd_avg["average_daily_paise"] == 100_000
    assert mtd_avg["calendar_days_in_month"] == 31
    assert mtd_avg["denominator_type"] == "days_elapsed_in_current_month"


def test_fixed_regression_fixtures_match_independent_expectations() -> None:
    records = [TransactionRecord(**item) for item in FIXTURE_TRANSACTIONS]  # type: ignore[arg-type]
    nov = [r for r in records if r.occurred_on.month == 11]
    dec = [r for r in records if r.occurred_on.month == 12]

    nov_sum = calculate_financial_summary(nov)
    assert nov_sum.total_income_paise == EXPECTED_NOV_2026["total_income_paise"]
    assert nov_sum.gross_expense_paise == EXPECTED_NOV_2026["gross_expense_paise"]
    assert nov_sum.total_refund_paise == EXPECTED_NOV_2026["total_refund_paise"]
    assert nov_sum.net_expense_paise == EXPECTED_NOV_2026["net_expense_paise"]
    assert nov_sum.net_balance_paise == EXPECTED_NOV_2026["net_balance_paise"]

    dec_sum = calculate_financial_summary(dec)
    assert dec_sum.total_income_paise == EXPECTED_DEC_2026["total_income_paise"]
    assert dec_sum.gross_expense_paise == EXPECTED_DEC_2026["gross_expense_paise"]
    assert dec_sum.total_refund_paise == EXPECTED_DEC_2026["total_refund_paise"]
    assert dec_sum.net_expense_paise == EXPECTED_DEC_2026["net_expense_paise"]
    assert dec_sum.net_balance_paise == EXPECTED_DEC_2026["net_balance_paise"]

    dec_cats = {c.category_slug: c for c in compute_category_totals(dec)}
    assert dec_cats["food"].net_expense_paise == EXPECTED_DEC_2026["food_net_spent_paise"]
    assert dec_cats["travel"].net_expense_paise == EXPECTED_DEC_2026["travel_net_spent_paise"]

    cmp_res = calculate_comparison("2026-11", nov_sum.net_expense_paise, "2026-12", dec_sum.net_expense_paise)
    assert cmp_res.difference_paise == EXPECTED_DEC_2026["nov_to_dec_net_diff_paise"]
    assert str(cmp_res.percentage_change) == EXPECTED_DEC_2026["nov_to_dec_pct_change"]

    food_budget = calculate_budget_status(
        category_slug="food",
        category_name="Food & Dining",
        month="2026-12",
        budget_paise=EXPECTED_DEC_2026_FOOD_BUDGET["limit_paise"],  # type: ignore[arg-type]
        gross_spent_paise=dec_cats["food"].gross_expense_paise,
        refund_paise=dec_cats["food"].refund_paise,
    )
    assert food_budget.net_spent_paise == EXPECTED_DEC_2026_FOOD_BUDGET["net_spent_paise"]
    assert food_budget.remaining_paise == EXPECTED_DEC_2026_FOOD_BUDGET["remaining_paise"]
    assert str(food_budget.utilization_pct) == EXPECTED_DEC_2026_FOOD_BUDGET["utilization_pct"]
    assert food_budget.status == EXPECTED_DEC_2026_FOOD_BUDGET["status"]


def test_unusual_expense_detection_and_insufficient_history() -> None:
    few = [
        TransactionRecord("1", "expense", 50_000, "food", "Food", date(2026, 12, 1), "Swiggy"),
        TransactionRecord("2", "expense", 60_000, "food", "Food", date(2026, 12, 2), "Zomato"),
    ]
    findings, notice = detect_unusual_expenses(few)
    assert findings == []
    assert notice is not None and "Insufficient" in notice

    rich = [
        TransactionRecord(str(i), "expense", 50_000 + i * 1_000, "food", "Food", date(2026, 12, i + 1), "Swiggy")
        for i in range(6)
    ] + [
        TransactionRecord("outlier", "expense", 1_800_000, "food", "Food", date(2026, 12, 20), "Catering Co")
    ]
    findings, notice = detect_unusual_expenses(rich)
    assert notice is None
    assert len(findings) == 1
    assert findings[0].transaction_id == "outlier"
    assert "not confirmed fraud" in findings[0].reason.lower()


@pytest.mark.parametrize(
    ("raw_text", "expected_paise", "expected_inr"),
    [
        ("Log ₹450.50 for food today", 45_050, "450.50"),
        ("Add Rs. 450.50 groceries", 45_050, "450.50"),
        ("Record INR 450.50 under food", 45_050, "450.50"),
        ("Add ₹1,500 as a food expense", 150_000, "1500.00"),
        ("Income ₹1,50,000.75 salary today", 15_000_075, "150000.75"),
        ("Spent 1500 rupees on lunch", 150_000, "1500.00"),
        ("Add ₹0.50 utility fee", 50, "0.50"),
        ("Create monthly grocery budget of ₹10,000.00", 1_000_000, "10000.00"),
        ("Log ₹99.99 movies at PVR", 9_999, "99.99"),
        ("Add ₹1.05 expense on 2026-12-24 for 5 items tx-9981 with 15% tax", 105, "1.05"),
    ],
)
def test_deterministic_monetary_extraction_valid_inputs(
    raw_text: str, expected_paise: int, expected_inr: str
) -> None:
    from shared.finance.extraction import resolve_single_write_amount

    res = resolve_single_write_amount(raw_text)
    assert res.status == "ok", f"Unexpected status {res} for {raw_text!r}"
    assert res.paise == expected_paise
    assert res.canonical_inr == expected_inr


@pytest.mark.parametrize(
    ("raw_text", "expected_status"),
    [
        ("Add $50 for travel today", "invalid"),
        ("Spend EUR 120 for food", "invalid"),
        ("Add ₹10.999 for food", "invalid"),
        ("Add -₹500 for food", "invalid"),
        ("Log ₹0 for groceries", "invalid"),
        ("Add ₹1,2345 for shopping", "invalid"),
        ("Add ₹450 or ₹500 for food", "ambiguous"),
        ("Add ₹500 lunch and ₹250 coffee", "ambiguous"),
        ("Add food expense for today on 2026-12-24 for 5 items id #9981 at 12%", "missing"),
    ],
)
def test_deterministic_monetary_extraction_rejects_invalid_and_ambiguous(
    raw_text: str, expected_status: str
) -> None:
    from shared.finance.extraction import resolve_single_write_amount

    res = resolve_single_write_amount(raw_text)
    assert res.status == expected_status


def test_reconcile_proposed_write_amount_catches_45050_mismatch() -> None:
    from shared.finance.extraction import reconcile_proposed_write_amount

    rec = reconcile_proposed_write_amount(
        user_text="Log an expense of ₹450.50 for groceries today at Blinkit.",
        proposed_amount_inr="45050",
    )
    assert rec.status == "corrected"
    assert rec.canonical_inr == "450.50"
    assert rec.paise == 45_050
    assert rec.proposed_paise == 4_505_000


def test_category_normalization_aliases_and_ambiguity() -> None:
    from shared.finance.categories import (
        extract_categories_from_text,
        normalize_category_input,
        resolve_single_category_from_text,
    )

    cats = [
        {"slug": "food", "name": "Food & Dining"},
        {"slug": "healthcare", "name": "Healthcare"},
        {"slug": "travel", "name": "Travel & Commute"},
        {"slug": "entertainment", "name": "Entertainment"},
        {"slug": "groceries", "name": "Groceries"},
        {"slug": "utilities", "name": "Utilities & Bills"},
        {"slug": "rent", "name": "Rent & Housing"},
    ]
    assert normalize_category_input("dining", cats).slug == "food"
    assert normalize_category_input("restaurant", cats).slug == "food"
    assert normalize_category_input("eating out", cats).slug == "food"
    assert normalize_category_input("medical", cats).slug == "healthcare"
    assert normalize_category_input("medicines", cats).slug == "healthcare"
    assert normalize_category_input("transport", cats).slug == "travel"
    assert normalize_category_input("movies", cats).slug == "entertainment"
    assert normalize_category_input("dining and food", cats).slug == "food"
    assert normalize_category_input("crypto", cats).status == "unknown"
    assert normalize_category_input("bills", cats).status == "ambiguous"
    assert resolve_single_category_from_text("Pay bills of ₹1200", cats).status == "ambiguous"
    assert extract_categories_from_text("Show groceries and medical expenses", cats) == [
        "groceries",
        "healthcare",
    ]
