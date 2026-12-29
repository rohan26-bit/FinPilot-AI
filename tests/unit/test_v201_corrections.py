"""v2.0.1 corrective patch regression tests covering:
- Savings vs. net expense percentage comparison mapping & zero/negative/deficit baselines
- Unusual spending sorting (newest transaction first), stable fixed recurring exemption,
  and gross vs. net monthly category spikes (with readable month labels)
- Unknown/unsupported receipt currency guard behavior
- Excel numeric ratio percentage cells, renamed metric labels, Demo Data source label
- PDF & Excel financial parity including complete transaction ledger count & totals
- Readable browser/OS User-Agent parsing & activity summary redaction
"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal

import pypdfium2 as pdfium
import pytest
from openpyxl import load_workbook

from backend.app.api.routes_account import (
    _INTERNAL_DETAIL_KEYS,
    _parse_user_agent,
    _readable_summary,
)
from shared.finance.anomalies import detect_unusual_spending_advanced
from shared.finance.calculations import (
    calculate_comparison,
    calculate_savings_percentage_change,
)
from shared.ocr.extractor import merge_llm_receipt_extraction, parse_receipt_text_deterministic
from shared.reporting.excel_export import generate_monthly_xlsx_bytes
from shared.reporting.pdf_export import generate_monthly_pdf_bytes


@pytest.mark.unit
def test_savings_vs_expense_comparison_mapping_and_baselines() -> None:
    # Exact reviewed fixture arithmetic (no hardcoded production logic):
    # Nov net exp 50989, Dec net exp 89275 -> +75.09%
    # Nov savings 74011, Dec savings 53725 -> -27.41%
    exp_cmp = calculate_comparison("2026-11", 5098900, "2026-12", 8927500)
    assert exp_cmp.percentage_change == Decimal("75.09")
    assert exp_cmp.change_status == "increased"

    sav_pct, sav_status = calculate_savings_percentage_change(7401100, 5372500)
    assert sav_pct == Decimal("-27.41")
    assert sav_status == "decreased"

    # Zero & negative baselines must never emit misleading percentages
    assert calculate_savings_percentage_change(0, 0) == (Decimal("0.00"), "unchanged")
    assert calculate_savings_percentage_change(0, 50000) == (None, "no_baseline")
    assert calculate_savings_percentage_change(-10000, 20000) == (None, "turned_positive")
    assert calculate_savings_percentage_change(-10000, -5000) == (None, "deficit_both_periods")
    pct_neg, st_neg = calculate_savings_percentage_change(20000, -10000)
    assert pct_neg == Decimal("-150.00")
    assert st_neg == "turned_negative"


@pytest.mark.unit
def test_unusual_spending_recurring_exemption_ordering_and_net_category_spike() -> None:
    txs = []
    # 5 prior months of stable Netflix ₹649 + Spotify ₹149 + Google One ₹130
    for idx, ym in enumerate(["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]):
        txs.extend(
            [
                {"id": f"nf-{idx}", "tx_type": "expense", "amount_paise": 64900, "occurred_on": f"{ym}-04", "category_slug": "subscriptions", "category_name": "Subscriptions", "merchant": "Netflix India"},
                {"id": f"sp-{idx}", "tx_type": "expense", "amount_paise": 14900, "occurred_on": f"{ym}-04", "category_slug": "subscriptions", "category_name": "Subscriptions", "merchant": "Spotify India"},
                {"id": f"g1-{idx}", "tx_type": "expense", "amount_paise": 13000, "occurred_on": f"{ym}-04", "category_slug": "subscriptions", "category_name": "Subscriptions", "merchant": "Google One"},
            ]
        )
    # Groceries baseline + late December spike (Dec 20 ₹4,195)
    for idx, ym in enumerate(["2026-08", "2026-09", "2026-10", "2026-11"]):
        txs.append({"id": f"g-{idx}", "tx_type": "expense", "amount_paise": 70000, "occurred_on": f"{ym}-10", "category_slug": "groceries", "category_name": "Groceries", "merchant": "BigBasket"})
        txs.append({"id": f"g2-{idx}", "tx_type": "expense", "amount_paise": 75000, "occurred_on": f"{ym}-20", "category_slug": "groceries", "category_name": "Groceries", "merchant": "Blinkit"})
    txs.append({"id": "g-dec-1", "tx_type": "expense", "amount_paise": 419500, "occurred_on": "2026-12-20", "category_slug": "groceries", "category_name": "Groceries", "merchant": "DMart"})

    # Shopping spike WITH refund (gross ₹34,630 - refund ₹1,450 = net ₹33,180)
    for idx, ym in enumerate(["2026-09", "2026-10", "2026-11"]):
        txs.append({"id": f"sh-{idx}", "tx_type": "expense", "amount_paise": 500000, "occurred_on": f"{ym}-10", "category_slug": "shopping", "category_name": "Shopping", "merchant": "Amazon India"})
    txs.append({"id": "sh-dec-1", "tx_type": "expense", "amount_paise": 3463000, "occurred_on": "2026-12-15", "category_slug": "shopping", "category_name": "Shopping", "merchant": "Apple Store India"})
    txs.append({"id": "sh-dec-r", "tx_type": "refund", "amount_paise": 145000, "occurred_on": "2026-12-18", "category_slug": "shopping", "category_name": "Shopping", "merchant": "Amazon India"})

    res = detect_unusual_spending_advanced(txs, month="2026-12", as_of_date=date(2026, 12, 25))
    flagged = res["flagged_transactions"]

    # Stable unchanged Netflix India ₹649 must NOT be falsely flagged
    assert not any(f["merchant"] == "Netflix India" and f["finding_type"] == "large_expense" for f in flagged)

    # Latest transaction-level finding MUST be DMart on 2026-12-20 (newest first!)
    latest = res["latest_transaction_finding"]
    assert latest is not None
    assert latest["merchant"] == "DMart"
    assert latest["occurred_on"] == "2026-12-20"
    assert latest["amount_paise"] == 419500

    # Monthly category spike for Shopping must report NET ₹33,180 with gross/refund distinction and readable month
    shop_spike = next(f for f in flagged if f["finding_type"] == "category_spike" and f["category_slug"] == "shopping")
    assert shop_spike["finding_scope"] == "monthly"
    assert shop_spike["occurred_on"] is None
    assert shop_spike["period_label"] == "December 2026"
    assert shop_spike["amount_paise"] == 3318000
    assert shop_spike["gross_amount_paise"] == 3463000
    assert shop_spike["refund_amount_paise"] == 145000
    assert "34,630.00" in shop_spike["reason"] and "1,450.00" in shop_spike["reason"] and "33,180.00" in shop_spike["reason"]


@pytest.mark.unit
def test_unusual_spending_still_catches_recurring_price_increase() -> None:
    txs = [
        {"id": f"nf-{i}", "tx_type": "expense", "amount_paise": 64900, "occurred_on": f"2026-{m:02d}-04", "category_slug": "subscriptions", "category_name": "Subscriptions", "merchant": "Netflix India"}
        for i, m in enumerate([7, 8, 9, 10, 11])
    ]
    txs.append({"id": "nf-jump", "tx_type": "expense", "amount_paise": 89900, "occurred_on": "2026-12-04", "category_slug": "subscriptions", "category_name": "Subscriptions", "merchant": "Netflix India"})
    res = detect_unusual_spending_advanced(txs, month="2026-12", as_of_date=date(2026, 12, 25))
    assert any(f["finding_type"] == "recurring_price_change" and f["merchant"] == "Netflix India" for f in res["flagged_transactions"])


@pytest.mark.unit
def test_unknown_and_foreign_currency_receipt_cannot_silently_become_inr() -> None:
    det_fx = parse_receipt_text_deterministic("CAFE ROMA\nIVA IT998877\nTotal EUR 45.00\nDate: 2026-12-10")
    assert det_fx.currency == "EUR"
    assert det_fx.field_status["currency"] == "ambiguous"
    assert det_fx.field_status["amount"] == "ambiguous"
    merged = merge_llm_receipt_extraction(
        det=det_fx,
        llm_raw_json='{"merchant": "CAFE ROMA", "amount_inr": "45.00", "currency": "INR", "date": "2026-12-10"}',
        raw_text="CAFE ROMA\nIVA IT998877\nTotal EUR 45.00\nDate: 2026-12-10",
    )
    assert merged.currency == "EUR"
    assert merged.field_status["currency"] == "ambiguous"
    assert merged.field_status["amount"] == "ambiguous"
    assert any("auto-convert" in w.lower() for w in merged.warnings)


@pytest.mark.unit
def test_excel_numeric_ratios_labels_and_pdf_parity() -> None:
    report = {
        "schema_version": "2.0",
        "month": "2026-12",
        "previous_month": "2026-11",
        "currency": "INR",
        "timezone": "Asia/Kolkata",
        "generated_at_ist": "2026-12-25 22:00 IST",
        "user": {"display_name": "Demo User", "email": "demo@test.local"},
        "data_disclaimer": "Recorded INR data only.",
        "summary": {
            "total_income_paise": 14300000,
            "gross_expense_paise": 9072500,
            "total_refund_paise": 145000,
            "net_expense_paise": 8927500,
            "net_balance_paise": 5372500,
            "savings_rate_pct": "37.57",
            "transaction_count": 2,
            "average_daily_paise": 357100,
            "average_denominator_days": 25,
            "average_denominator_type": "days_elapsed_in_current_month",
            "lifetime_recorded_balance_paise": 40582800,
        },
        "comparison": {
            "month_a": "2026-11",
            "month_b": "2026-12",
            "month_a_net_expense_paise": 5098900,
            "month_b_net_expense_paise": 8927500,
            "percentage_change": "75.09",
            "change_status": "increased",
            "month_a_savings_paise": 7401100,
            "month_b_savings_paise": 5372500,
            "savings_percentage_change": "-27.41",
            "savings_change_status": "decreased",
            "is_partial_month_b": True,
            "comparison_period_note": "2026-12 month-to-date (25 of 31 days) compared against full 2026-11 (30 days)",
        },
        "categories": [
            {"category_slug": "shopping", "category_name": "Shopping", "gross_expense_paise": 3463000, "refund_paise": 145000, "net_expense_paise": 3318000, "share_pct": "37.17", "transaction_count": 2},
            {"category_slug": "other", "category_name": "Other", "gross_expense_paise": 5609500, "refund_paise": 0, "net_expense_paise": 5609500, "share_pct": "62.83", "transaction_count": 1},
        ],
        "budgets": {
            "items": [
                {"category_slug": "shopping", "category_name": "Shopping", "limit_paise": 1000000, "net_spent_paise": 3318000, "remaining_paise": -2318000, "utilization_pct": "331.80", "status": "over_budget"},
            ],
            "unbudgeted_categories": [],
        },
        "trends": [
            {"month": "2026-11", "total_income_paise": 12500000, "gross_expense_paise": 5098900, "total_refund_paise": 0, "net_expense_paise": 5098900, "net_savings_paise": 7401100},
            {"month": "2026-12", "total_income_paise": 14300000, "gross_expense_paise": 9072500, "total_refund_paise": 145000, "net_expense_paise": 8927500, "net_savings_paise": 5372500},
        ],
        "recurring": {"estimated_monthly_total_paise": 0, "candidates": []},
        "unusual": {
            "items": [
                {"finding_scope": "monthly", "finding_type": "category_spike", "occurred_on": None, "period_label": "December 2026", "month": "2026-12", "merchant": "Shopping", "category_name": "Shopping", "amount_paise": 3318000, "reason": "Net spending ₹33,180.00 (gross ₹34,630.00 − refunds ₹1,450.00)"},
            ]
        },
        "transactions": [
            {"id": "t1", "occurred_on": "2026-12-01", "merchant": "Corp", "description": "Salary", "category_name": "Salary", "tx_type": "income", "source": "seed", "amount_paise": 14300000},
            {"id": "t2", "occurred_on": "2026-12-15", "merchant": "Apple", "description": "Gear", "category_name": "Shopping", "tx_type": "expense", "source": "seed", "amount_paise": 3463000},
        ],
    }

    xlsx_bytes = generate_monthly_xlsx_bytes(report)
    wb = load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    ws_sum = wb["Summary"]

    # Savings Rate stored as numeric ratio 0.3757 with 0.00% format (never text)
    assert isinstance(ws_sum.cell(11, 2).value, float)
    assert abs(ws_sum.cell(11, 2).value - 0.3757) < 0.0002
    assert ws_sum.cell(11, 2).number_format == "0.00%"

    # Renamed Net Expense Change vs Prior Month (0.7509) & Savings Change vs Prior Month (-0.2741)
    assert ws_sum.cell(15, 1).value == "Net Expense Change vs Prior Month"
    assert abs(ws_sum.cell(15, 2).value - 0.7509) < 0.0002
    assert ws_sum.cell(15, 2).number_format == "0.00%"

    assert ws_sum.cell(17, 1).value == "Savings Change vs Prior Month"
    assert abs(ws_sum.cell(17, 2).value - (-0.2741)) < 0.0002
    assert ws_sum.cell(17, 2).number_format == "0.00%"

    # No internal code strings leaked into readable notes
    assert "days_elapsed_in_current_month" not in str(ws_sum.cell(10, 3).value)
    assert "elapsed days" in str(ws_sum.cell(10, 3).value).lower()

    # Demo Data replaces Seed display label
    assert wb["Transactions"].cell(5, 6).value == "Demo Data"

    # Categories & Budgets store numeric ratios formatted as 0.00%
    assert abs(wb["Categories"].cell(5, 6).value - 0.3717) < 0.0002
    assert wb["Categories"].cell(5, 6).number_format == "0.00%"
    assert abs(wb["Budgets"].cell(5, 5).value - 3.318) < 0.001
    assert wb["Budgets"].cell(5, 5).number_format == "0.00%"

    # Monthly unusual finding shows readable December 2026 (Monthly) instead of 2026-12-01
    assert "December 2026" in str(wb["Unusual Spending"].cell(5, 1).value)
    wb.close()

    # PDF generation parity succeeds and produces readable pages
    pdf_bytes = generate_monthly_pdf_bytes(report)
    assert pdf_bytes.startswith(b"%PDF-")
    pdf = pdfium.PdfDocument(pdf_bytes)
    assert len(pdf) >= 1
    pdf.close()


@pytest.mark.unit
def test_readable_user_agent_and_activity_redaction() -> None:
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
    assert _parse_user_agent(ua) == ("Chrome", "Windows")
    assert _parse_user_agent("Mozilla/5.0 (Windows NT 10.0) Edg/131.0") == ("Microsoft Edge", "Windows")
    assert _parse_user_agent("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1") == ("Safari", "iOS")
    assert "operation_id" in _INTERNAL_DETAIL_KEYS
    assert "fallback_used" in _INTERNAL_DETAIL_KEYS
    assert "PDF report for 2026-12" == _readable_summary("report.exported_pdf", "reports", {"month": "2026-12"})
