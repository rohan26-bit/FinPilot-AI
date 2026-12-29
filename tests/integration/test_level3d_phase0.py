"""Focused Level 3D Phase 0 regression tests (date boundaries, dated listings, truncation,
singular largest expense, reconciled monthly-report anomaly counts, and multi-intent final args).
"""

from __future__ import annotations

from datetime import date

import pytest

from backend.app.llm.assistant import _format_tool_results_deterministically
from backend.app.llm.constraints import extract_query_constraints
from shared.finance.anomalies import detect_unusual_spending_advanced

pytestmark = pytest.mark.unit


def test_last_week_vs_past_week_date_boundaries_exact_7_days() -> None:
    # 2026-12-27 is Sunday -> previous ISO calendar week is Mon 2026-12-14 .. Sun 2026-12-20 (7 days)
    today = date(2026, 12, 27)
    c_last = extract_query_constraints("How much did I spend on food last week?", today)
    assert c_last.start_date == "2026-12-14"
    assert c_last.end_date == "2026-12-20"
    assert (date.fromisoformat(c_last.end_date) - date.fromisoformat(c_last.start_date)).days == 6

    # Rolling "past week" / "last 7 days" -> strictly 7 inclusive days ending today
    c_past = extract_query_constraints("Show food expenses in the past week", today)
    assert c_past.start_date == "2026-12-21"
    assert c_past.end_date == "2026-12-27"
    assert (date.fromisoformat(c_past.end_date) - date.fromisoformat(c_past.start_date)).days == 6


def test_singular_largest_expense_sets_limit_one() -> None:
    c = extract_query_constraints(
        "Which individual expense was my largest in December 2026?", date(2026, 12, 27)
    )
    assert c.sort_by == "amount_paise"
    assert c.sort_order == "desc"
    assert c.limit_n == 1
    assert c.tx_type == "expense"
    assert c.month == "2026-12"


def test_get_transactions_renders_dated_typed_rows_and_truncation_disclosure() -> None:
    items = [
        {
            "occurred_on": f"2026-12-{18 - (i % 15):02d}",
            "merchant": f"Merchant{i}",
            "category_name": "Food",
            "tx_type": ("expense", "income", "refund")[i % 3],
            "amount_paise": 10000 + i * 100,
            "amount_inr_formatted": f"₹{100 + i}.00",
        }
        for i in range(18)
    ]
    traces = [{"tool_name": "get_transactions", "arguments": {}, "result": {"items": items, "total_count": 42}}]
    reply = _format_tool_results_deterministically(traces, "List my recent transactions.")
    assert "Merchant0" in reply
    assert "[EXPENSE:" in reply
    assert "[INCOME:" in reply
    assert "[REFUND:" in reply
    assert "15 of 42" in reply
    assert "showing first 15 of 42" in reply.lower()
    assert "Merchant17" not in reply


def test_filter_transactions_zero_spend_returns_inr_zero_and_period() -> None:
    traces = [
        {
            "tool_name": "filter_transactions",
            "arguments": {"category_slug": "food", "start_date": "2026-12-14", "end_date": "2026-12-20"},
            "result": {"items": [], "total_count": 0},
        }
    ]
    reply = _format_tool_results_deterministically(traces, "How much did I spend on food last week?")
    assert "₹0.00" in reply
    assert "2026-12-14 to 2026-12-20" in reply


def test_filter_transactions_singular_largest_identifies_single_row() -> None:
    traces = [
        {
            "tool_name": "filter_transactions",
            "arguments": {"month": "2026-12", "tx_type": "expense", "sort_by": "amount_paise", "sort_order": "desc"},
            "result": {
                "items": [
                    {
                        "occurred_on": "2026-12-02",
                        "merchant": "Skyline Homes",
                        "category_name": "Rent & Housing",
                        "tx_type": "expense",
                        "amount_paise": 2000000,
                        "amount_inr_formatted": "₹20,000.00",
                    }
                ],
                "total_count": 5,
                "limit_applied": 1,
            },
        }
    ]
    reply = _format_tool_results_deterministically(
        traces, "Which individual expense was my largest in December 2026?"
    )
    assert reply.startswith("Largest matching expense")
    assert "Skyline Homes" in reply
    assert "₹20,000.00" in reply
    assert "[EXPENSE:" in reply


def test_monthly_report_anomaly_formatter_displays_method_and_counts() -> None:
    traces = [
        {
            "tool_name": "generate_monthly_report",
            "arguments": {"month": "2026-12"},
            "result": {
                "month": "2026-12",
                "summary": {
                    "total_income_inr_formatted": "₹1,00,000.00",
                    "gross_expense_inr_formatted": "₹41,500.00",
                    "total_refund_inr_formatted": "₹1,500.00",
                    "net_expense_inr_formatted": "₹40,000.00",
                    "net_balance_inr_formatted": "₹60,000.00",
                    "average_daily_inr_formatted": "₹1,481.48",
                    "average_denominator_days": 27,
                },
                "categories": [{"category_slug": "rent"}],
                "budget_comparisons": [{"category_slug": "food"}],
                "unusual_expenses": {
                    "method": "robust_median_mad_and_iqr",
                    "transaction_findings_count": 1,
                    "monthly_findings_count": 2,
                    "items": [{}, {}, {}],
                },
            },
        }
    ]
    reply = _format_tool_results_deterministically(traces, "Generate my monthly report for December 2026")
    assert "robust_median_mad_and_iqr" in reply
    assert "3 (1 transaction, 2 monthly category)" in reply


def test_advanced_anomaly_detector_returns_consistent_scope_counts() -> None:
    txs = [
        {"id": f"t{i}", "tx_type": "expense", "amount_paise": 50000, "occurred_on": f"2026-11-{i+1:02d}", "category_slug": "food", "category_name": "Food", "merchant": "Swiggy"}
        for i in range(6)
    ] + [
        {"id": "big", "tx_type": "expense", "amount_paise": 500000, "occurred_on": "2026-12-05", "category_slug": "food", "category_name": "Food", "merchant": "FineDine"}
    ]
    out = detect_unusual_spending_advanced(txs, month="2026-12", as_of_date=date(2026, 12, 27))
    assert out["transaction_findings_count"] == sum(1 for f in out["flagged_transactions"] if f["finding_scope"] == "transaction")
    assert out["monthly_findings_count"] == sum(1 for f in out["flagged_transactions"] if f["finding_scope"] == "monthly")
    assert out["transaction_findings_count"] + out["monthly_findings_count"] == len(out["flagged_transactions"])
