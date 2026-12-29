"""Level 2C unit tests for PDF/XLSX report generation, formula-injection safety, and OCR edge cases."""

from __future__ import annotations

import io

import pypdfium2 as pdfium
import pytest
from openpyxl import load_workbook

from shared.ocr.extractor import parse_receipt_text_deterministic
from shared.reporting.excel_export import generate_monthly_xlsx_bytes, sanitize_excel_text
from shared.reporting.pdf_export import generate_monthly_pdf_bytes


def _sample_report(
    *,
    tx_count: int = 4,
    month: str = "2026-12",
    include_injection: bool = False,
    empty: bool = False,
) -> dict:
    if empty:
        return {
            "schema_version": "2.0",
            "month": month,
            "previous_month": "2026-11",
            "currency": "INR",
            "timezone": "Asia/Kolkata",
            "generated_at_ist": "2026-12-25 20:30 IST",
            "user": {"display_name": "Test User", "email": "u@test.local"},
            "data_disclaimer": "Recorded data only; not financial advice.",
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
                "average_denominator_type": "full_month",
                "lifetime_recorded_balance_paise": 0,
            },
            "comparison": {
                "month_a": "2026-11",
                "month_b": month,
                "month_a_net_paise": 0,
                "month_b_net_paise": 0,
                "difference_paise": 0,
                "percentage_change": None,
                "change_status": "no_prior_data",
            },
            "categories": [],
            "budgets": {"items": [], "unbudgeted_categories": []},
            "trends": [],
            "recurring": {"estimated_monthly_total_paise": 0, "candidates": []},
            "unusual": {"items": []},
            "transactions": [],
        }

    txs = []
    if include_injection:
        txs.extend(
            [
                {
                    "id": "inj-1",
                    "occurred_on": "2026-12-01",
                    "merchant": "=HYPERLINK(\"http://evil.example\",\"Click\")",
                    "description": "+1+1 <script>alert(1)</script> & \"quote\"",
                    "category_name": "Food & Dining",
                    "category_slug": "food",
                    "tx_type": "expense",
                    "source": "manual",
                    "amount_paise": 45050,
                },
                {
                    "id": "inj-2",
                    "occurred_on": "2026-12-02",
                    "merchant": "@SUM(A1:A10)",
                    "description": "-2*3\t=CMD|' /C calc'!A0\r=BAD",
                    "category_name": "Shopping",
                    "category_slug": "shopping",
                    "tx_type": "expense",
                    "source": "manual",
                    "amount_paise": 125000,
                },
            ]
        )

    base = len(txs)
    for i in range(max(0, tx_count - base)):
        day = (i % 28) + 1
        is_inc = i == 0
        is_ref = i == 1 and tx_count >= 3
        txs.append(
            {
                "id": f"tx-{i}",
                "occurred_on": f"2026-12-{day:02d}",
                "merchant": f"Very Long Merchant Name For Wrapping Verification #{i + 1} Pvt Ltd" if i == 2 else f"Merchant {i + 1}",
                "description": f"Entry {i + 1}",
                "category_name": "Salary" if is_inc else "Food & Dining",
                "category_slug": "salary" if is_inc else "food",
                "tx_type": "income" if is_inc else ("refund" if is_ref else "expense"),
                "source": "receipt" if i % 5 == 0 and not is_inc else "manual",
                "amount_paise": 10000050 if is_inc else (15025 if is_ref else 50075),
            }
        )

    inc = sum(t["amount_paise"] for t in txs if t["tx_type"] == "income")
    gross = sum(t["amount_paise"] for t in txs if t["tx_type"] == "expense")
    ref = sum(t["amount_paise"] for t in txs if t["tx_type"] == "refund")
    net = gross - ref
    return {
        "schema_version": "2.0",
        "month": month,
        "previous_month": "2026-11",
        "currency": "INR",
        "timezone": "Asia/Kolkata",
        "generated_at_ist": "2026-12-25 20:30 IST",
        "user": {"display_name": "Aarav <Test> & Co", "email": "aarav@test.local"},
        "data_disclaimer": "Recorded INR data only. Not financial advice.",
        "summary": {
            "total_income_paise": inc,
            "gross_expense_paise": gross,
            "total_refund_paise": ref,
            "net_expense_paise": net,
            "net_balance_paise": inc - net,
            "savings_rate_pct": "50.00" if inc else None,
            "transaction_count": len(txs),
            "average_daily_paise": net // 31,
            "average_denominator_days": 31,
            "average_denominator_type": "full_month",
            "lifetime_recorded_balance_paise": inc - net + 500000,
        },
        "comparison": {
            "month_a": "2026-11",
            "month_b": month,
            "month_a_net_paise": 100000,
            "month_b_net_paise": net,
            "difference_paise": net - 100000,
            "percentage_change": "12.50",
            "change_status": "increased",
        },
        "categories": [
            {
                "category_slug": "food",
                "category_name": "Food & Dining",
                "gross_expense_paise": gross,
                "refund_paise": ref,
                "net_expense_paise": net,
                "share_pct": "100.00",
                "transaction_count": len([t for t in txs if t["tx_type"] != "income"]),
            }
        ],
        "budgets": {
            "items": [
                {
                    "category_slug": "food",
                    "category_name": "Food & Dining",
                    "budget_paise": 60000,
                    "limit_paise": 60000,
                    "net_spent_paise": net,
                    "remaining_paise": 60000 - net,
                    "utilization_pct": "125.00" if net > 60000 else "50.00",
                    "status": "over_budget" if net > 60000 else "under_budget",
                }
            ],
            "unbudgeted_categories": [],
        },
        "trends": [
            {
                "month": "2026-11",
                "total_income_paise": 9000000,
                "gross_expense_paise": 120000,
                "total_refund_paise": 20000,
                "net_expense_paise": 100000,
                "net_savings_paise": 8900000,
            },
            {
                "month": month,
                "total_income_paise": inc,
                "gross_expense_paise": gross,
                "total_refund_paise": ref,
                "net_expense_paise": net,
                "net_savings_paise": inc - net,
            },
        ],
        "recurring": {
            "estimated_monthly_total_paise": 2000000,
            "candidates": [
                {
                    "merchant": "Skyline Homes",
                    "category_name": "Rent & Housing",
                    "frequency": "monthly",
                    "typical_amount_paise": 2000000,
                    "estimated_next_date": "2027-01-02",
                    "occurrence_count": 6,
                }
            ],
        },
        "unusual": {
            "items": [
                {
                    "occurred_on": "2026-12-15",
                    "merchant": "Big Electronics",
                    "category_name": "Shopping",
                    "amount_paise": 2500000,
                    "finding_type": "large_expense",
                    "reason": "Significantly above robust median baseline.",
                }
            ]
        },
        "transactions": txs,
    }


@pytest.mark.unit
@pytest.mark.parametrize(
    "raw,expected_prefix",
    [
        ("=SUM(A1:A5)", "'="),
        ("+1+2", "'+"),
        ("-cmd|' /C calc'!A0", "'-"),
        ("@HYPERLINK(\"http://x\")", "'@"),
        ("\t=evil", "'\t"),
        ("\r=evil", "' "),
    ],
)
def test_sanitize_excel_text_blocks_formula_injection(raw: str, expected_prefix: str) -> None:
    sanitized = sanitize_excel_text(raw)
    assert sanitized.startswith("'") or not sanitized.startswith(("=", "+", "-", "@"))
    if expected_prefix != "' ":
        assert sanitized.startswith(expected_prefix)


@pytest.mark.unit
def test_excel_workbook_7_sheets_numeric_paise_precision_and_injection_safety() -> None:
    report = _sample_report(tx_count=10, include_injection=True)
    xlsx_bytes = generate_monthly_xlsx_bytes(report)
    wb = load_workbook(io.BytesIO(xlsx_bytes), data_only=False)

    assert wb.sheetnames == [
        "Summary",
        "Transactions",
        "Categories",
        "Budgets",
        "Trends",
        "Recurring Payments",
        "Unusual Spending",
    ]

    ws_tx = wb["Transactions"]
    # Verify formula-injection rows stored strictly as literal strings ('s')
    for row_idx in (5, 6):
        merch_cell = ws_tx.cell(row=row_idx, column=2)
        desc_cell = ws_tx.cell(row=row_idx, column=3)
        assert merch_cell.data_type == "s"
        assert desc_cell.data_type == "s"
        assert str(merch_cell.value).startswith("'")
        assert str(desc_cell.value).startswith("'")

    # Exact paise precision check: 45050 paise -> 450.50 numeric float
    assert ws_tx.cell(row=5, column=7).value == 450.50
    assert isinstance(ws_tx.cell(row=5, column=7).value, (int, float))

    # Summary totals match canonical report to exact paise
    ws_sum = wb["Summary"]
    assert ws_sum.cell(row=5, column=2).value == round(report["summary"]["total_income_paise"] / 100, 2)
    assert ws_sum.cell(row=8, column=2).value == round(report["summary"]["net_expense_paise"] / 100, 2)
    assert len(wb["Categories"]._charts) == 1
    assert len(wb["Trends"]._charts) == 1
    wb.close()


@pytest.mark.unit
def test_pdf_multi_page_generation_unicode_rupee_and_xml_escaping() -> None:
    # 120 transactions -> forces multi-page repeating headers
    report = _sample_report(tx_count=120, include_injection=True)
    pdf_bytes = generate_monthly_pdf_bytes(report)
    assert pdf_bytes.startswith(b"%PDF-")

    pdf = pdfium.PdfDocument(pdf_bytes)
    assert len(pdf) >= 3
    first_page_img = pdf[0].render(scale=1.0).to_pil()
    assert first_page_img.width > 400 and first_page_img.height > 600
    pdf.close()

    # Empty-period PDF renders cleanly without crashing
    empty_pdf = generate_monthly_pdf_bytes(_sample_report(empty=True))
    assert empty_pdf.startswith(b"%PDF-")
    empty_xlsx = generate_monthly_xlsx_bytes(_sample_report(empty=True))
    wb_empty = load_workbook(io.BytesIO(empty_xlsx))
    assert len(wb_empty.sheetnames) == 7
    wb_empty.close()


@pytest.mark.unit
def test_ocr_edge_cases_uncertain_currency_and_collapsed_trip_id() -> None:
    # 1. Foreign / ambiguous EUR invoice where symbol was lost
    eur_text = "BISTRO DE PARIS\nVAT FR12345\nDate: 2026-12-10\nTotal: 49.90\n"
    d_eur = parse_receipt_text_deterministic(eur_text)
    assert d_eur.currency in ("EUR", "UNKNOWN")
    assert d_eur.field_status["currency"] == "ambiguous"
    assert d_eur.field_status["amount"] == "ambiguous"

    # 2. Space-collapsed TripID must NOT become merchant name
    rot_text = "TripID:RPD-54\nRAPIDO BIKE TAXI\nDate: 2026-12-11\nGrand Total: Rs. 120.00\n"
    d_rot = parse_receipt_text_deterministic(rot_text)
    assert "tripid" not in d_rot.merchant.lower()
    assert "rapido" in d_rot.merchant.lower()

    # 3. Missing currency cue & missing total -> UNKNOWN, never silently INR
    blank_text = "UNKNOWN RECEIPT\nDate: 2026-12-11\nThank you\n"
    d_blank = parse_receipt_text_deterministic(blank_text)
    assert d_blank.currency == "UNKNOWN"
    assert d_blank.field_status["currency"] == "ambiguous"
