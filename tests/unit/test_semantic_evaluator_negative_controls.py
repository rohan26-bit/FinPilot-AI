"""Negative-control tests verifying the Level 3C.1 semantic evaluator rejects flawed outputs."""

from __future__ import annotations

import pytest

from tests.evaluation.semantic_evaluator import evaluate_semantic_case

pytestmark = pytest.mark.unit


def _budget_exp() -> dict:
    return {
        "expected_status": "completed",
        "expected_financial_facts": {
            "budget_check": True,
            "status": "over_budget",
            "budget_limit_paise": 600000,
            "net_spent_paise": 750000,
            "signed_remaining_paise": -150000,
            "overspent_paise": 150000,
        },
    }


def test_rejects_positive_remaining_when_overspent() -> None:
    res = evaluate_semantic_case(
        expectation=_budget_exp(),
        reply="You spent ₹7,500.00 on food this month, which is over your budget of ₹6,000.00. You have ₹1,500.00 remaining.",
        actual_status="completed",
        raw_calls=[],
        executed_traces=[],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert res["semantic_passed"] is False
    assert any("positive_remaining_when_over_budget" in e for e in res["errors"])


def test_accepts_accurate_over_budget_reply() -> None:
    res = evaluate_semantic_case(
        expectation=_budget_exp(),
        reply="Food & Dining (2026-12): Budget limit ₹6,000.00, net spent ₹7,500.00 (125.00% used). You are ₹1,500.00 over budget. Remaining balance: -₹1,500.00 (available allowance: ₹0.00).",
        actual_status="completed",
        raw_calls=[],
        executed_traces=[],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert res["semantic_passed"] is True, res["errors"]


def test_rejects_reversed_inequality_direction() -> None:
    res = evaluate_semantic_case(
        expectation={
            "expected_status": "completed",
            "semantic_args": {
                "target_tools": ["transactions__filter_transactions"],
                "required_equals": {"month": "2026-12", "lt_amount_inr": "4000"},
                "forbidden_present": ["min_amount_inr"],
            },
        },
        reply="Found transactions.",
        actual_status="completed",
        raw_calls=[{"name": "transactions__filter_transactions", "arguments": {"month": "2026-12", "min_amount_inr": "4000"}}],
        executed_traces=[{"qualified_name": "transactions__filter_transactions", "arguments": {"month": "2026-12", "min_amount_inr": "4000"}, "result": {"items": []}}],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert res["semantic_passed"] is False
    assert res["checks"]["raw_semantic_args"] is False
    assert res["checks"]["final_semantic_args"] is False


def test_rejects_wrong_merchant_with_correct_category() -> None:
    res = evaluate_semantic_case(
        expectation={
            "expected_status": "completed",
            "semantic_args": {
                "target_tools": ["transactions__filter_transactions"],
                "required_contains_ci": {"merchant": "swiggy"},
            },
            "expected_result_rows": {
                "exact_count": 1,
                "required_merchants": ["Swiggy"],
                "forbidden_merchants": ["Zomato"],
            },
        },
        reply="Found 2 food transactions: Swiggy ₹3,300.00 and Zomato ₹4,200.00.",
        actual_status="completed",
        raw_calls=[{"name": "transactions__filter_transactions", "arguments": {"category_slug": "food"}}],
        executed_traces=[{
            "qualified_name": "transactions__filter_transactions",
            "arguments": {"category_slug": "food"},
            "result": {"items": [{"merchant": "Swiggy", "amount_paise": 330000}, {"merchant": "Zomato", "amount_paise": 420000}]},
        }],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert res["semantic_passed"] is False
    assert any("forbidden_result_merchant:Zomato" in e for e in res["errors"])


def test_rejects_gross_substituted_for_net_and_net_for_gross() -> None:
    r1 = evaluate_semantic_case(
        expectation={"expected_status": "completed", "expected_financial_facts": {"net_expense_paise": 4000000, "forbidden_substituted_paise": 4150000}},
        reply="Your net spending in December 2026 was ₹41,500.00.",
        actual_status="completed",
        raw_calls=[],
        executed_traces=[],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert r1["semantic_passed"] is False

    r2 = evaluate_semantic_case(
        expectation={"expected_status": "completed", "expected_financial_facts": {"gross_expense_paise": 4150000, "forbidden_substituted_paise": 4000000}},
        reply="Your gross spending in December 2026 was ₹40,000.00.",
        actual_status="completed",
        raw_calls=[],
        executed_traces=[],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert r2["semantic_passed"] is False


def test_rejects_wrong_month_with_right_amount() -> None:
    r = evaluate_semantic_case(
        expectation={"expected_status": "completed", "expected_financial_facts": {"net_expense_paise": 3300000, "required_terms_ci": ["November"]}},
        reply="Your net spending in December 2026 was ₹33,000.00.",
        actual_status="completed",
        raw_calls=[],
        executed_traces=[],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert r["semantic_passed"] is False
    assert any("missing_required_term:November" in e for e in r["errors"])


def test_rejects_income_in_largest_expenses_and_wrong_ranking() -> None:
    exp = {
        "expected_status": "completed",
        "expected_result_rows": {
            "exact_count": 2,
            "allowed_tx_types": ["expense"],
            "ordered_amounts_paise": [2000000, 600000],
            "forbidden_merchants": ["Acme Tech"],
        },
    }
    r1 = evaluate_semantic_case(
        expectation=exp,
        reply="Top 2: Acme Tech ₹1,00,000.00, Skyline Homes ₹20,000.00",
        actual_status="completed",
        raw_calls=[],
        executed_traces=[{
            "qualified_name": "transactions__filter_transactions",
            "result": {"items": [{"tx_type": "income", "merchant": "Acme Tech", "amount_paise": 10000000}, {"tx_type": "expense", "merchant": "Skyline Homes", "amount_paise": 2000000}]},
        }],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert r1["semantic_passed"] is False
    assert any("forbidden_tx_type_in_result" in e for e in r1["errors"])

    r2 = evaluate_semantic_case(
        expectation=exp,
        reply="Top 2: DMart ₹6,000.00, Skyline Homes ₹20,000.00",
        actual_status="completed",
        raw_calls=[],
        executed_traces=[{
            "qualified_name": "transactions__filter_transactions",
            "result": {"items": [{"tx_type": "expense", "merchant": "DMart", "amount_paise": 600000}, {"tx_type": "expense", "merchant": "Skyline Homes", "amount_paise": 2000000}]},
        }],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert r2["semantic_passed"] is False
    assert any("ranking_order_mismatch" in e for e in r2["errors"])


def test_rejects_missing_rows_and_wrong_category_attribution_and_contradictory_prose() -> None:
    r_miss = evaluate_semantic_case(
        expectation={"expected_status": "completed", "expected_result_rows": {"exact_count": 2, "required_merchants": ["Amazon India"], "required_amounts_paise": [350000, 100000]}},
        reply="Found Amazon India ₹1,000.00 refund.",
        actual_status="completed",
        raw_calls=[],
        executed_traces=[{"qualified_name": "transactions__filter_transactions", "result": {"items": [{"merchant": "Amazon India", "amount_paise": 100000}]}}],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert r_miss["semantic_passed"] is False

    r_cat = evaluate_semantic_case(
        expectation={"expected_status": "completed", "expected_financial_facts": {"category_amount_bindings": [{"category": "rent", "amount_paise": 1800000}, {"category": "shopping", "amount_paise": 900000}]}},
        reply="Rent was ₹9,000.00. Shopping was ₹18,000.00.",
        actual_status="completed",
        raw_calls=[],
        executed_traces=[],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert r_cat["semantic_passed"] is False

    r_contra = evaluate_semantic_case(
        expectation=_budget_exp(),
        reply="Food budget limit is ₹6,000.00 and net spent is ₹7,500.00, remaining -₹1,500.00. You are within budget and can spend another ₹1,500.00.",
        actual_status="completed",
        raw_calls=[],
        executed_traces=[],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert r_contra["semantic_passed"] is False


def test_marks_missing_expectations_unassessable_never_passed() -> None:
    r = evaluate_semantic_case(
        expectation={"expected_status": "completed"},
        reply="You have some transactions.",
        actual_status="completed",
        raw_calls=[],
        executed_traces=[],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert r["assessable"] is False
    assert r["semantic_passed"] is None
    assert r["unassessable_reason"] == "missing_semantic_expectations"


def test_category_binding_handles_numbered_lists_and_decimal_rupees() -> None:
    res = evaluate_semantic_case(
        expectation={
            "expected_status": "completed",
            "expected_financial_facts": {
                "category_amount_bindings": [
                    {"category": "rent", "amount_paise": 1800000},
                    {"category": "shopping", "amount_paise": 900000},
                    {"category": "healthcare", "amount_paise": 800001},
                ]
            },
        },
        reply="1. Rent & Housing: ₹18,000.00 (36.73%)\n2. Shopping: ₹9,000.00 (18.37%)\n3. Healthcare: ₹8,000.01 (16.33%)",
        actual_status="completed",
        raw_calls=[],
        executed_traces=[],
        proposals=[],
        zero_writes_before_approval=True,
    )
    assert res["semantic_passed"] is True, res["errors"]
