"""Level 3D.1 regression tests for recurring-expense & anomaly temporal grounding.

Proves that the original defective Level 3D `dev-recurring-check` prose
('estimated to continue for the next 3 months (from December 31, 2026, to January 4, 2027)')
is rejected by BOTH the production prose validator AND the independent semantic evaluator.
"""

from __future__ import annotations

import json
from pathlib import Path

from backend.app.llm.assistant import _format_tool_results_deterministically, _validate_llm_prose
from tests.evaluation.semantic_evaluator import (
    detect_recurring_contradictions,
    evaluate_semantic_case,
)

ROOT = Path(__file__).resolve().parents[2]

_BAD_LEVEL3D_RECURRING_PROSE = (
    "Based on the spending history, there is one recurring expense detected:\n\n"
    "* Skyline Homes (rent): ₹20,000.00 (monthly)\n\n"
    "This expense has been observed for 2 months, with consistent fixed amounts, "
    "and is estimated to continue for the next 3 months "
    "(from December 31, 2026, to January 4, 2027). "
    "The confidence level for this detection is low."
)

_SAMPLE_RECURRING_TRACE = [
    {
        "qualified_name": "analytics__detect_recurring_expenses",
        "tool_name": "detect_recurring_expenses",
        "arguments": {"lookback_days": 365},
        "result": {
            "candidates": [
                {
                    "merchant": "Skyline Homes",
                    "category_name": "Rent & Housing",
                    "frequency": "monthly",
                    "typical_amount_paise": 2000000,
                    "typical_amount_inr_formatted": "₹20,000.00",
                    "monthly_equivalent_paise": 2000000,
                    "monthly_equivalent_inr_formatted": "₹20,000.00",
                    "last_observed_date": "2026-12-02",
                    "estimated_next_date": "2027-01-02",
                    "estimated_next_range": "2026-12-31 to 2027-01-04",
                    "occurrence_count": 2,
                    "confidence_label": "low",
                    "supporting_dates": ["2026-11-02", "2026-12-02"],
                }
            ],
            "estimated_monthly_total_paise": 2000000,
            "estimated_monthly_total_inr_formatted": "₹20,000.00",
        },
    }
]


def test_production_validator_rejects_original_bad_recurring_prose() -> None:
    reasons = _validate_llm_prose(
        _BAD_LEVEL3D_RECURRING_PROSE,
        _SAMPLE_RECURRING_TRACE,
        user_message="Check my recurring expenses",
    )
    assert any("ungrounded_forecast_horizon" in r for r in reasons), reasons
    assert any("forecast_window_contradiction" in r for r in reasons), reasons
    assert any("missing_recurring_next_date" in r for r in reasons), reasons


def test_production_validator_rejects_inverted_date_window() -> None:
    bad = (
        "Skyline Homes ₹20,000.00 monthly, 2 occurrences, estimated next 2027-01-02 "
        "(from January 4, 2027 to December 31, 2026), confidence: low."
    )
    reasons = _validate_llm_prose(bad, _SAMPLE_RECURRING_TRACE, user_message="recurring?")
    assert any("inverted_date_window" in r for r in reasons), reasons


def test_independent_semantic_evaluator_rejects_original_bad_recurring_prose() -> None:
    expectations = json.loads(
        (ROOT / "tests/evaluation/level3d_semantic_expectations.json").read_text(encoding="utf-8")
    )
    exp = expectations["single_turn"]["dev-recurring-check"]
    res = evaluate_semantic_case(
        expectation=exp,
        reply=_BAD_LEVEL3D_RECURRING_PROSE,
        actual_status="completed",
        raw_calls=[{"arguments": {"lookback_days": 365}}],
        executed_traces=_SAMPLE_RECURRING_TRACE,
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert res["semantic_passed"] is False
    assert any("ungrounded_forecast_horizon" in e for e in res["errors"]), res["errors"]
    assert any("forecast_window_contradiction" in e for e in res["errors"]), res["errors"]
    assert res["checks"]["recurring_facts"] is False


def test_deterministic_recurring_render_passes_strict_semantic_checks() -> None:
    reply = _format_tool_results_deterministically(_SAMPLE_RECURRING_TRACE, "Check my recurring expenses")
    for token in (
        "Skyline Homes",
        "₹20,000.00",
        "monthly",
        "2 occurrence(s)",
        "2026-11-02 to 2026-12-02",
        "2027-01-02",
        "2026-12-31 to 2027-01-04",
        "confidence: low",
        "not guaranteed",
    ):
        assert token.lower() in reply.lower(), f"Missing {token!r} in {reply!r}"

    expectations = json.loads(
        (ROOT / "tests/evaluation/level3d_semantic_expectations.json").read_text(encoding="utf-8")
    )
    exp = expectations["single_turn"]["dev-recurring-check"]
    res = evaluate_semantic_case(
        expectation=exp,
        reply=reply,
        actual_status="completed",
        raw_calls=[{"arguments": {"lookback_days": 365}}],
        executed_traces=_SAMPLE_RECURRING_TRACE,
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert res["semantic_passed"] is True, res["errors"]


def test_deterministic_unusual_render_includes_counts_method_and_disclaimer() -> None:
    trace = [
        {
            "qualified_name": "analytics__detect_unusual_transactions",
            "tool_name": "detect_unusual_transactions",
            "arguments": {"month": "2026-12"},
            "result": {
                "sufficient_history": True,
                "evaluated_expense_count": 5,
                "insufficient_history_count": 4,
                "method": "robust_median_mad_and_iqr",
                "flagged_transactions": [],
            },
        }
    ]
    reply = _format_tool_results_deterministically(trace, "Are there unusual transactions?")
    for tok in ("Evaluated 5 expense(s)", "4 had insufficient peer history", "robust_median_mad_and_iqr", "never confirmed fraud"):
        assert tok in reply, f"Missing {tok!r} in {reply!r}"


def test_detect_recurring_contradictions_allows_matching_upcoming_horizon() -> None:
    ok_text = (
        "Estimated upcoming recurring payments within the next 30 days: Skyline Homes ₹20,000.00 monthly, "
        "2 occurrence(s) observed 2026-11-02 to 2026-12-02, estimated next 2027-01-02 "
        "(window 2026-12-31 to 2027-01-04), confidence: low. Estimates only; future payments are not guaranteed."
    )
    assert detect_recurring_contradictions(ok_text, {"allowed_forecast_days": 30, "forbid_ungrounded_forecast": True}) == []


def test_total_spending_with_month_qualifier_is_aggregate_not_budget() -> None:
    from datetime import date

    from backend.app.llm.constraints import extract_query_constraints
    from backend.app.llm.retriever import _detect_intents

    today = date(2026, 12, 27)
    c1 = extract_query_constraints("What is my total December 2026 spending?", today)
    assert c1.is_aggregate_total_spending is True
    assert "monthly_total" in _detect_intents("What is my total December 2026 spending?")

    c2 = extract_query_constraints("What is my total December 2026 budget?", today)
    assert c2.is_aggregate_total_spending is False

    c3 = extract_query_constraints(
        "What is my total December 2026 food spending?",
        today,
        [{"slug": "food", "name": "Food & Dining"}],
    )
    assert c3.is_aggregate_total_spending is False
