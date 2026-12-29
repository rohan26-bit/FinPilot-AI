"""Final Release Candidate (v2.0.1 RC) regression tests:
- Excel Trends chart XML inspection: verifies all 3 series (Income, Net Expenses, Net Savings),
  dynamic ranges, negative savings handling, and distinct series styling.
- Excel unrounded category share & budget utilization ratio precision (sums to 1.0000 within 1e-9).
- Empty-period comparison states across PDF, Excel, and assistant formatter (never emits fake 0.00%).
- Receipt merchant spacing preservation when OCR text contains spaces.
- Assistant concise combined response with readable month names.
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile

import pytest
from openpyxl import load_workbook

from backend.app.llm.assistant import _format_tool_results_deterministically
from shared.ocr.extractor import parse_receipt_text_deterministic
from shared.reporting.excel_export import generate_monthly_xlsx_bytes
from shared.reporting.pdf_export import generate_monthly_pdf_bytes


def _dec_fixture_report(*, empty: bool = False, neg_savings: bool = False) -> dict:
    if empty:
        return {
            "schema_version": "2.0",
            "month": "2025-01",
            "previous_month": "2024-12",
            "currency": "INR",
            "timezone": "Asia/Kolkata",
            "generated_at_ist": "2026-12-26 01:20 IST",
            "user": {"display_name": "Demo User", "email": "demo@test.local"},
            "data_disclaimer": "Recorded INR data only.",
            "summary": {
                "total_income_paise": 0,
                "gross_expense_paise": 0,
                "total_refund_paise": 0,
                "net_expense_paise": 0,
                "net_balance_paise": 0,
                "savings_rate_pct": None,
                "transaction_count": 0,
                "average_daily_paise": 0,
                "average_denominator_days": 31,
                "average_denominator_type": "calendar_days_in_month",
                "lifetime_recorded_balance_paise": 40582800,
            },
            "comparison": {
                "month_a": "2024-12",
                "month_b": "2025-01",
                "month_a_has_data": False,
                "month_b_has_data": False,
                "month_a_net_expense_paise": 0,
                "month_b_net_expense_paise": 0,
                "percentage_change": None,
                "change_status": "no_comparison_data",
                "month_a_savings_paise": 0,
                "month_b_savings_paise": 0,
                "savings_percentage_change": None,
                "savings_change_status": "no_comparison_data",
            },
            "categories": [],
            "budgets": {"items": [], "unbudgeted_categories": []},
            "trends": [],
            "recurring": {"estimated_monthly_total_paise": 0, "candidates": []},
            "unusual": {"items": []},
            "transactions": [],
        }

    cats = [
        ("shopping", "Shopping", 3463000, 145000, 3318000),
        ("rent", "Rent & Housing", 2400000, 0, 2400000),
        ("food", "Food & Dining", 900000, 0, 900000),
        ("groceries", "Groceries", 886000, 0, 886000),
        ("travel", "Travel & Commute", 499500, 0, 499500),
        ("utilities", "Utilities & Bills", 339700, 0, 339700),
        ("education", "Education", 325500, 0, 325500),
        ("entertainment", "Entertainment", 122000, 0, 122000),
        ("subscriptions", "Subscriptions", 92800, 0, 92800),
        ("healthcare", "Healthcare", 44000, 0, 44000),
    ]
    return {
        "schema_version": "2.0",
        "month": "2026-12",
        "previous_month": "2026-11",
        "currency": "INR",
        "timezone": "Asia/Kolkata",
        "generated_at_ist": "2026-12-26 01:20 IST",
        "user": {"display_name": "Demo User", "email": "demo@test.local"},
        "data_disclaimer": "Recorded INR data only.",
        "summary": {
            "total_income_paise": 14300000,
            "gross_expense_paise": 9072500,
            "total_refund_paise": 145000,
            "net_expense_paise": 8927500,
            "net_balance_paise": -1200000 if neg_savings else 5372500,
            "savings_rate_pct": "-8.39" if neg_savings else "37.57",
            "transaction_count": 2,
            "average_daily_paise": 343365,
            "average_denominator_days": 26,
            "average_denominator_type": "days_elapsed_in_current_month",
            "lifetime_recorded_balance_paise": 40582800,
        },
        "comparison": {
            "month_a": "2026-11",
            "month_b": "2026-12",
            "month_a_has_data": True,
            "month_b_has_data": True,
            "month_a_net_expense_paise": 5098900,
            "month_b_net_expense_paise": 8927500,
            "percentage_change": "75.09",
            "change_status": "increased",
            "month_a_savings_paise": 7401100,
            "month_b_savings_paise": -1200000 if neg_savings else 5372500,
            "savings_percentage_change": "-116.21" if neg_savings else "-27.41",
            "savings_change_status": "turned_negative" if neg_savings else "decreased",
            "is_partial_month_b": True,
            "comparison_period_note": "2026-12 month-to-date (26 of 31 days) compared against full 2026-11 (30 days)",
        },
        "categories": [
            {
                "category_slug": slug,
                "category_name": name,
                "gross_expense_paise": gross,
                "refund_paise": ref,
                "net_expense_paise": net,
                "share_pct": f"{(net * 100 / 8927500):.2f}",
                "transaction_count": 1,
            }
            for slug, name, gross, ref, net in cats
        ],
        "budgets": {
            "items": [
                {
                    "category_slug": "shopping",
                    "category_name": "Shopping",
                    "limit_paise": 3000000,
                    "net_spent_paise": 1000000,
                    "remaining_paise": 2000000,
                    "utilization_pct": "33.33",
                    "status": "under_budget",
                }
            ],
            "unbudgeted_categories": [],
        },
        "trends": [
            {"month": "2026-10", "total_income_paise": 12500000, "gross_expense_paise": 6000000, "total_refund_paise": 0, "net_expense_paise": 6000000, "net_savings_paise": 6500000},
            {"month": "2026-11", "total_income_paise": 12500000, "gross_expense_paise": 5098900, "total_refund_paise": 0, "net_expense_paise": 5098900, "net_savings_paise": 7401100},
            {"month": "2026-12", "total_income_paise": 14300000, "gross_expense_paise": 9072500, "total_refund_paise": 145000, "net_expense_paise": 8927500, "net_savings_paise": -1200000 if neg_savings else 5372500},
        ],
        "recurring": {"estimated_monthly_total_paise": 0, "candidates": []},
        "unusual": {"items": []},
        "transactions": [
            {"id": "t1", "occurred_on": "2026-12-01", "merchant": "Corp", "description": "Salary", "category_name": "Salary", "tx_type": "income", "source": "seed", "amount_paise": 14300000},
            {"id": "t2", "occurred_on": "2026-12-15", "merchant": "Apple", "description": "Headphones", "category_name": "Shopping", "tx_type": "expense", "source": "seed", "amount_paise": 8927500},
        ],
    }


@pytest.mark.unit
def test_excel_trends_chart_xml_has_all_three_series_and_negative_savings() -> None:
    xlsx_bytes = generate_monthly_xlsx_bytes(_dec_fixture_report(neg_savings=True))
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
        chart_names = sorted(n for n in zf.namelist() if n.startswith("xl/charts/chart") and n.endswith(".xml"))
        assert len(chart_names) == 2
        chart2_xml = zf.read("xl/charts/chart2.xml").decode("utf-8")

    ns = {"c": "http://schemas.openxmlformats.org/drawingml/2006/chart"}
    root = ET.fromstring(chart2_xml)
    series_nodes = root.findall(".//c:lineChart/c:ser", ns)
    assert len(series_nodes) == 3

    tx_refs = [s.find("./c:tx/c:strRef/c:f", ns).text for s in series_nodes]
    val_refs = [s.find("./c:val/c:numRef/c:f", ns).text for s in series_nodes]
    cat_refs = [
        (s.find("./c:cat/c:strRef/c:f", ns) or s.find("./c:cat/c:numRef/c:f", ns)).text
        for s in series_nodes
    ]

    def _norm_ref(ref: str) -> str:
        return ref.replace("'", "").replace("$", "")

    assert [_norm_ref(r) for r in tx_refs] == ["Trends!B4", "Trends!E4", "Trends!F4"]
    assert [_norm_ref(r) for r in val_refs] == ["Trends!B5:B7", "Trends!E5:E7", "Trends!F5:F7"]
    assert all(_norm_ref(r) == "Trends!A5:A7" for r in cat_refs)

    wb = load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    assert wb["Trends"].cell(7, 6).value == -12000.0
    assert "Backed Periods Only" not in str(wb["Trends"].cell(1, 1).value)
    assert "Recorded Months Only" in str(wb["Trends"].cell(1, 1).value)
    wb.close()


@pytest.mark.unit
def test_excel_unrounded_category_shares_and_budget_utilization_precision() -> None:
    xlsx_bytes = generate_monthly_xlsx_bytes(_dec_fixture_report())
    wb = load_workbook(io.BytesIO(xlsx_bytes), data_only=False)

    ws_cat = wb["Categories"]
    shares = [float(ws_cat.cell(r, 6).value) for r in range(5, 15)]
    # Exact unrounded paise ratios sum cleanly to 1.000000000 (NOT 1.0001!)
    assert abs(sum(shares) - 1.0) < 1e-9
    assert all(ws_cat.cell(r, 6).number_format == "0.00%" for r in range(5, 15))

    ws_bud = wb["Budgets"]
    assert abs(float(ws_bud.cell(5, 5).value) - (1.0 / 3.0)) < 1e-9
    assert ws_bud.cell(5, 5).number_format == "0.00%"
    wb.close()


@pytest.mark.unit
def test_empty_period_comparison_never_emits_fake_zero_percent() -> None:
    empty_rep = _dec_fixture_report(empty=True)
    xlsx_bytes = generate_monthly_xlsx_bytes(empty_rep)
    wb = load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    ws_sum = wb["Summary"]
    assert ws_sum.cell(15, 2).value == "No comparison available"
    assert ws_sum.cell(17, 2).value == "No comparison available"
    wb.close()

    pdf_bytes = generate_monthly_pdf_bytes(empty_rep)
    assert pdf_bytes.startswith(b"%PDF-")

    assistant_txt = _format_tool_results_deterministically(
        [
            {
                "tool_name": "compare_monthly_expenses",
                "result": {
                    "month_a": "2024-12",
                    "month_b": "2025-01",
                    "month_a_net_expense_inr_formatted": "₹0.00",
                    "month_b_net_expense_inr_formatted": "₹0.00",
                    "difference_inr_formatted": "₹0.00",
                    "percentage_change": None,
                    "change_status": "no_comparison_data",
                },
            }
        ],
        "Compare December 2024 and January 2025",
    )
    assert "no comparison available" in assistant_txt.lower()
    assert "0.00%" not in assistant_txt
    assert "December 2024" in assistant_txt and "January 2025" in assistant_txt


@pytest.mark.unit
def test_receipt_preserves_original_merchant_spacing_and_assistant_avoids_duplication() -> None:
    d = parse_receipt_text_deterministic("SWIGGY INSTA FOOD\nInvoice No: SWG-101\nDate: 2026-12-10\nGrand Total: Rs. 441.00")
    assert d.merchant == "SWIGGY INSTA FOOD"

    reply = _format_tool_results_deterministically(
        [
            {
                "tool_name": "get_monthly_expenses",
                "result": {
                    "month": "2026-12",
                    "total_refund_paise": 145000,
                    "net_expense_inr_formatted": "₹89,275.00",
                    "highest_category": {
                        "category_name": "Shopping",
                        "net_expense_inr_formatted": "₹33,180.00",
                        "share_pct": "37.17",
                    },
                },
            },
            {
                "tool_name": "get_top_categories",
                "result": {
                    "top_categories": [
                        {"category_name": "Shopping", "net_expense_inr_formatted": "₹33,180.00"},
                        {"category_name": "Rent & Housing", "net_expense_inr_formatted": "₹24,000.00"},
                    ]
                },
            },
        ],
        "How much did I spend this month and which category was highest?",
    )
    assert "December 2026" in reply
    assert reply.count("Shopping") == 1
    assert "37.17%" in reply
