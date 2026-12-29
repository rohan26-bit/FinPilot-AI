# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Professional 7-sheet Excel (.xlsx) report generator using openpyxl.

Security & Accuracy Guarantees:
- Formula-injection protection: any untrusted text starting with '=', '+', '-', '@', '\\t', or '\\r'
  is escaped with a leading single quote AND forced to literal string cell type ('s').
- Monetary values are computed from integer paise using Decimal and converted to exact 2-dp floats
  strictly at the cell-write boundary with Indian INR format `₹#,##,##0.00`.
- Zero macros, zero remote links, zero hidden sheets, zero uncalculated summary formulas.
- Sheet set: Summary, Transactions, Categories, Budgets, Trends, Recurring Payments, Unusual Spending.
"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal
from typing import Any

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_INR_NUM_FMT = '[$₹-4009]#,##,##0.00;-[$₹-4009]#,##,##0.00;[$₹-4009]0.00'
_PCT_NUM_FMT = "0.00%"
_DATE_FMT = "yyyy-mm-dd"


def _pct_to_ratio(pct_value: Any) -> float | None:
    """Convert a percentage value like '37.57' or 75.09 into an Excel ratio (0.3757 / 0.7509)."""
    if pct_value is None or str(pct_value).strip() == "":
        return None
    try:
        dec = Decimal(str(pct_value).strip().rstrip("%")) / Decimal("100")
        return float(dec.quantize(Decimal("0.0001")))
    except Exception:
        return None


def _display_source(source: Any) -> str:
    raw = str(source or "manual").strip().lower()
    if raw == "seed":
        return "Demo Data"
    if raw == "receipt":
        return "Receipt"
    if raw == "manual":
        return "Manual"
    return raw.title()


def _readable_denominator_note(denom_days: Any, denom_type: Any) -> str:
    d_str = str(denom_days or 0)
    if str(denom_type) == "days_elapsed_in_current_month":
        return f"Over {d_str} elapsed days (month-to-date)"
    return f"Over {d_str} calendar days in month"


def _readable_month(ym: str) -> str:
    try:
        y, m = int(ym[:4]), int(ym[5:7])
        return date(y, m, 1).strftime("%B %Y")
    except (ValueError, IndexError):
        return ym

NAVY_FILL = PatternFill("solid", fgColor="0F172A")
TEAL_FILL = PatternFill("solid", fgColor="0F766E")
SURFACE_FILL = PatternFill("solid", fgColor="F8FAFC")
EMERALD_FILL = PatternFill("solid", fgColor="ECFDF5")
AMBER_FILL = PatternFill("solid", fgColor="FFFBEB")
RED_FILL = PatternFill("solid", fgColor="FEF2F2")
THIN_SIDE = Side(style="thin", color="E2E8F0")
CELL_BORDER = Border(bottom=THIN_SIDE)
HDR_FONT = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
TITLE_FONT = Font(name="Calibri", size=15, bold=True, color="0F172A")
SUB_FONT = Font(name="Calibri", size=9.5, color="64748B")
BODY_FONT = Font(name="Calibri", size=10, color="0F172A")
BOLD_FONT = Font(name="Calibri", size=10, bold=True, color="0F172A")


def sanitize_excel_text(value: Any) -> str:
    """Prevent Excel/CSV formula injection on untrusted user/OCR strings."""
    if value is None:
        return ""
    text = str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    stripped = text.lstrip()
    if (text and text[0] in _FORMULA_PREFIXES) or (stripped and stripped[0] in _FORMULA_PREFIXES):
        return "'" + text
    return text


def _paise_to_excel_num(paise: int | None) -> float:
    if paise is None:
        return 0.0
    dec = (Decimal(int(paise)) / Decimal("100")).quantize(Decimal("0.01"))
    return float(dec)


def _write_text_cell(ws: Any, row: int, col: int, value: Any, *, bold: bool = False) -> Any:
    cell = ws.cell(row=row, column=col)
    safe = sanitize_excel_text(value)
    cell.value = safe
    cell.data_type = "s"
    cell.font = BOLD_FONT if bold else BODY_FONT
    cell.alignment = Alignment(vertical="center", wrap_text=True)
    cell.border = CELL_BORDER
    return cell


def _write_money_cell(ws: Any, row: int, col: int, paise: int | None, *, bold: bool = False) -> Any:
    cell = ws.cell(row=row, column=col, value=_paise_to_excel_num(paise))
    cell.number_format = _INR_NUM_FMT
    cell.font = BOLD_FONT if bold else BODY_FONT
    cell.alignment = Alignment(horizontal="right", vertical="center")
    cell.border = CELL_BORDER
    return cell


def _write_pct_cell(ws: Any, row: int, col: int, pct_value: Any, *, fallback_text: str = "N/A") -> Any:
    ratio = _pct_to_ratio(pct_value)
    if ratio is None:
        return _write_text_cell(ws, row, col, fallback_text)
    cell = ws.cell(row=row, column=col, value=ratio)
    cell.number_format = _PCT_NUM_FMT
    cell.font = BODY_FONT
    cell.alignment = Alignment(horizontal="right", vertical="center")
    cell.border = CELL_BORDER
    return cell


def _auto_row_height(text: str, col_chars: int = 40, base_h: float = 19.0) -> float:
    if not text:
        return base_h
    lines = max(1, (len(text) + col_chars - 1) // max(col_chars, 1))
    return max(base_h, min(72.0, lines * 14.5 + 5.0))


def _write_date_cell(ws: Any, row: int, col: int, iso_str: str | None) -> Any:
    cell = ws.cell(row=row, column=col)
    if iso_str:
        try:
            cell.value = date.fromisoformat(str(iso_str)[:10])
            cell.number_format = _DATE_FMT
        except ValueError:
            cell.value = sanitize_excel_text(iso_str)
            cell.data_type = "s"
    else:
        cell.value = ""
    cell.font = BODY_FONT
    cell.alignment = Alignment(vertical="center")
    cell.border = CELL_BORDER
    return cell


def _style_header_row(ws: Any, row: int, headers: list[str], fill: PatternFill = NAVY_FILL) -> None:
    for idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=row, column=idx, value=h)
        cell.fill = fill
        cell.font = HDR_FONT
        cell.alignment = Alignment(horizontal="left" if idx == 1 else "left", vertical="center", wrap_text=True)
    ws.row_dimensions[row].height = 22


def _add_sheet_banner(ws: Any, title: str, subtitle: str, col_span: int) -> None:
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(col_span, 2))
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=max(col_span, 2))
    t = ws.cell(row=1, column=1, value=sanitize_excel_text(title))
    t.font = TITLE_FONT
    t.alignment = Alignment(vertical="center")
    s = ws.cell(row=2, column=1, value=sanitize_excel_text(subtitle))
    s.font = SUB_FONT
    s.alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 26
    ws.row_dimensions[2].height = 18


def _setup_print(ws: Any, landscape: bool = True) -> None:
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE if landscape else ws.ORIENTATION_PORTRAIT
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0


def generate_monthly_xlsx_bytes(report: dict[str, Any]) -> bytes:
    """Generate a 7-sheet professional XLSX workbook from the canonical monthly report."""
    wb = Workbook()
    month_str = str(report.get("month", ""))
    generated_at = str(report.get("generated_at_ist", ""))
    user_info = report.get("user") or {}
    subtitle = f"Period: {month_str} · User: {user_info.get('display_name', '')} ({user_info.get('email', '')}) · Generated {generated_at} · Currency: INR (Asia/Kolkata)"

    # ------------------------------------------------------------------
    # 1. Summary
    # ------------------------------------------------------------------
    ws_sum = wb.active
    ws_sum.title = "Summary"
    _add_sheet_banner(ws_sum, f"FinPilot AI — Monthly Financial Summary ({month_str})", subtitle, 4)

    summary = report.get("summary") or {}
    comp = report.get("comparison") or {}
    prev_m = str(report.get("previous_month", ""))
    period_note = str(comp.get("comparison_period_note") or "")
    denom_note = _readable_denominator_note(
        summary.get("average_denominator_days"), summary.get("average_denominator_type")
    )
    exp_status = str(comp.get("change_status", ""))
    exp_fallback = (
        "No comparison available" if exp_status == "no_comparison_data"
        else "No previous activity" if exp_status in ("no_previous_activity", "new_spending_from_zero")
        else "No transactions this month" if exp_status == "no_transactions_current_month"
        else "No prior baseline"
    )
    sav_status = str(comp.get("savings_change_status", ""))
    sav_fallback = (
        "No comparison available" if sav_status == "no_comparison_data"
        else "No previous activity" if sav_status == "no_previous_activity"
        else "No transactions this month" if sav_status == "no_transactions_current_month"
        else "Turned positive" if sav_status == "turned_positive"
        else "Deficit both periods" if sav_status == "deficit_both_periods"
        else "No prior baseline"
    )
    _style_header_row(ws_sum, 4, ["Metric", "Value", "Notes", "Period"])
    summary_rows: list[tuple[str, str, Any, str, str]] = [
        ("Total Income", "money", summary.get("total_income_paise"), "All income entries", month_str),
        ("Gross Expenses", "money", summary.get("gross_expense_paise"), "Before refunds", month_str),
        ("Total Refunds", "money", summary.get("total_refund_paise"), "Refund offsets", month_str),
        ("Net Expenses", "money", summary.get("net_expense_paise"), "Gross minus refunds", month_str),
        ("Monthly Savings (Income − Net Expenses)", "money", summary.get("net_balance_paise"), "Monthly surplus or deficit (distinct from lifetime balance)", month_str),
        ("Average Daily Net Spending", "money", summary.get("average_daily_paise"), denom_note, month_str),
        ("Savings Rate", "pct", summary.get("savings_rate_pct"), "Monthly savings divided by income", month_str),
        ("Transaction Count", "int", int(summary.get("transaction_count", 0)), "Total entries recorded", month_str),
        ("Lifetime Recorded Balance", "money", summary.get("lifetime_recorded_balance_paise"), "All-time sum of recorded entries (not a bank balance)", "All-time"),
        ("Prior Month Net Expenses", "money", comp.get("month_a_net_expense_paise", comp.get("month_a_net_paise")), "Previous full calendar month", prev_m),
        ("Net Expense Change vs Prior Month", "pct", comp.get("percentage_change"), period_note or str(comp.get("change_status", "")).replace("_", " "), f"{prev_m} → {month_str}"),
        ("Prior Month Savings", "money", comp.get("month_a_savings_paise", 0), "Income minus net expenses (prior month)", prev_m),
        ("Savings Change vs Prior Month", "pct", comp.get("savings_percentage_change"), f"{sav_status.replace('_', ' ')} ({period_note})" if period_note else sav_status.replace("_", " "), f"{prev_m} → {month_str}"),
    ]
    for offset, (label, kind, val, note, period) in enumerate(summary_rows, start=5):
        _write_text_cell(ws_sum, offset, 1, label, bold=label in ("Net Expenses", "Monthly Savings (Income − Net Expenses)", "Total Income"))
        if kind == "money":
            _write_money_cell(ws_sum, offset, 2, int(val or 0), bold=label in ("Net Expenses", "Monthly Savings (Income − Net Expenses)"))
        elif kind == "pct":
            fb = sav_fallback if "Savings Change" in label else (exp_fallback if "Expense Change" in label else "N/A")
            _write_pct_cell(ws_sum, offset, 2, val, fallback_text=fb)
        elif kind == "int":
            c = ws_sum.cell(row=offset, column=2, value=int(val))
            c.font = BODY_FONT
            c.alignment = Alignment(horizontal="right", vertical="center")
            c.border = CELL_BORDER
        else:
            _write_text_cell(ws_sum, offset, 2, val)
        _write_text_cell(ws_sum, offset, 3, note)
        _write_text_cell(ws_sum, offset, 4, period)
        ws_sum.row_dimensions[offset].height = _auto_row_height(note, col_chars=44, base_h=20.0)
        if offset % 2 == 1:
            ws_sum.cell(row=offset, column=1).fill = SURFACE_FILL

    disc_row = 5 + len(summary_rows) + 1
    ws_sum.merge_cells(start_row=disc_row, start_column=1, end_row=disc_row, end_column=4)
    dc = ws_sum.cell(row=disc_row, column=1, value=sanitize_excel_text(report.get("data_disclaimer", "")))
    dc.font = SUB_FONT
    dc.alignment = Alignment(wrap_text=True, vertical="center")
    ws_sum.row_dimensions[disc_row].height = 38

    for col_i, w in enumerate((38, 22, 46, 22), start=1):
        ws_sum.column_dimensions[get_column_letter(col_i)].width = w
    ws_sum.freeze_panes = "A5"
    _setup_print(ws_sum, landscape=False)

    # ------------------------------------------------------------------
    # 2. Transactions
    # ------------------------------------------------------------------
    ws_tx = wb.create_sheet("Transactions")
    txs = report.get("transactions") or []
    tx_label = "entry" if len(txs) == 1 else "entries"
    _add_sheet_banner(ws_tx, f"Transactions — {month_str} ({len(txs)} {tx_label})", subtitle, 7)
    tx_headers = ["Date", "Merchant", "Description", "Category", "Type", "Source", "Amount (INR)"]
    _style_header_row(ws_tx, 4, tx_headers)
    for idx, t in enumerate(txs, start=5):
        _write_date_cell(ws_tx, idx, 1, t.get("occurred_on"))
        _write_text_cell(ws_tx, idx, 2, t.get("merchant") or "")
        desc_str = str(t.get("description") or "")
        _write_text_cell(ws_tx, idx, 3, desc_str)
        _write_text_cell(ws_tx, idx, 4, t.get("category_name") or t.get("category_slug") or "")
        _write_text_cell(ws_tx, idx, 5, str(t.get("tx_type", "")).title())
        _write_text_cell(ws_tx, idx, 6, _display_source(t.get("source")))
        _write_money_cell(ws_tx, idx, 7, int(t.get("amount_paise", 0)))
        ws_tx.row_dimensions[idx].height = _auto_row_height(desc_str, col_chars=44, base_h=19.0)
    if txs:
        tot_r = 5 + len(txs)
        _write_text_cell(ws_tx, tot_r, 1, "Totals", bold=True)
        _write_text_cell(ws_tx, tot_r, 6, "Net Expenses:", bold=True)
        _write_money_cell(ws_tx, tot_r, 7, int(summary.get("net_expense_paise", 0)), bold=True)
        ws_tx.auto_filter.ref = f"A4:G{4 + len(txs)}"
    for col_i, w in enumerate((13, 28, 48, 22, 12, 14, 18), start=1):
        ws_tx.column_dimensions[get_column_letter(col_i)].width = w
    ws_tx.freeze_panes = "A5"
    _setup_print(ws_tx)

    # ------------------------------------------------------------------
    # 3. Categories (+ BarChart)
    # ------------------------------------------------------------------
    ws_cat = wb.create_sheet("Categories")
    categories = report.get("categories") or []
    _add_sheet_banner(ws_cat, f"Category Spending Breakdown — {month_str}", subtitle, 6)
    _style_header_row(ws_cat, 4, ["Category", "Transactions", "Gross (INR)", "Refunds (INR)", "Net (INR)", "Share (%)"])
    tot_cat_net = sum(int(c.get("net_expense_paise", 0)) for c in categories)
    has_neg_cat = any(int(c.get("net_expense_paise", 0)) < 0 for c in categories)
    for idx, c in enumerate(categories, start=5):
        _write_text_cell(ws_cat, idx, 1, c.get("category_name") or c.get("category_slug") or "")
        cnt = ws_cat.cell(row=idx, column=2, value=int(c.get("transaction_count", 0)))
        cnt.alignment = Alignment(horizontal="right", vertical="center")
        cnt.border = CELL_BORDER
        _write_money_cell(ws_cat, idx, 3, int(c.get("gross_expense_paise", 0)))
        _write_money_cell(ws_cat, idx, 4, int(c.get("refund_paise", 0)))
        c_net = int(c.get("net_expense_paise", 0))
        _write_money_cell(ws_cat, idx, 5, c_net)
        if tot_cat_net > 0 and not has_neg_cat and c_net >= 0:
            exact_ratio = float(Decimal(c_net) / Decimal(tot_cat_net))
            sh_cell = ws_cat.cell(row=idx, column=6, value=exact_ratio)
            sh_cell.number_format = _PCT_NUM_FMT
            sh_cell.font = BODY_FONT
            sh_cell.alignment = Alignment(horizontal="right", vertical="center")
            sh_cell.border = CELL_BORDER
        else:
            _write_pct_cell(ws_cat, idx, 6, c.get("share_pct"), fallback_text="—")
    if categories:
        tr = 5 + len(categories)
        _write_text_cell(ws_cat, tr, 1, "Total", bold=True)
        ws_cat.cell(row=tr, column=2, value=sum(int(c.get("transaction_count", 0)) for c in categories)).font = BOLD_FONT
        _write_money_cell(ws_cat, tr, 3, sum(int(c.get("gross_expense_paise", 0)) for c in categories), bold=True)
        _write_money_cell(ws_cat, tr, 4, sum(int(c.get("refund_paise", 0)) for c in categories), bold=True)
        tot_net = sum(int(c.get("net_expense_paise", 0)) for c in categories)
        _write_money_cell(ws_cat, tr, 5, tot_net, bold=True)
        if tot_net > 0:
            sh_tot = ws_cat.cell(row=tr, column=6, value=1.0)
            sh_tot.number_format = _PCT_NUM_FMT
            sh_tot.font = BOLD_FONT
            sh_tot.alignment = Alignment(horizontal="right", vertical="center")
            sh_tot.border = CELL_BORDER
        bar = BarChart()
        bar.title = "Net Spending by Category (INR)"
        bar.y_axis.title = "INR"
        data_ref = Reference(ws_cat, min_col=5, min_row=4, max_row=4 + len(categories))
        cat_ref = Reference(ws_cat, min_col=1, min_row=5, max_row=4 + len(categories))
        bar.add_data(data_ref, titles_from_data=True)
        bar.set_categories(cat_ref)
        bar.series[0].graphicalProperties.solidFill = "0F766E"
        bar.width = 18
        bar.height = 9
        ws_cat.add_chart(bar, f"A{tr + 2}")
        ws_cat.auto_filter.ref = f"A4:F{4 + len(categories)}"
    for col_i, w in enumerate((26, 14, 18, 18, 18, 13), start=1):
        ws_cat.column_dimensions[get_column_letter(col_i)].width = w
    ws_cat.freeze_panes = "A5"
    _setup_print(ws_cat)

    # ------------------------------------------------------------------
    # 4. Budgets (with conditional formatting)
    # ------------------------------------------------------------------
    ws_bud = wb.create_sheet("Budgets")
    budgets = (report.get("budgets") or {}).get("items") or []
    _add_sheet_banner(ws_bud, f"Budgets vs. Actual — {month_str}", subtitle, 6)
    _style_header_row(ws_bud, 4, ["Category", "Budget Limit (INR)", "Net Spent (INR)", "Remaining (INR)", "Utilization (%)", "Status"])
    for idx, b in enumerate(budgets, start=5):
        _write_text_cell(ws_bud, idx, 1, b.get("category_name") or b.get("category_slug") or "")
        b_limit = int(b.get("budget_paise", b.get("limit_paise", 0)))
        b_spent = int(b.get("net_spent_paise", 0))
        _write_money_cell(ws_bud, idx, 2, b_limit)
        _write_money_cell(ws_bud, idx, 3, b_spent)
        _write_money_cell(ws_bud, idx, 4, int(b.get("remaining_paise", 0)))
        if b_limit > 0:
            exact_util = float(Decimal(max(b_spent, 0)) / Decimal(b_limit))
            u_cell = ws_bud.cell(row=idx, column=5, value=exact_util)
            u_cell.number_format = _PCT_NUM_FMT
            u_cell.font = BODY_FONT
            u_cell.alignment = Alignment(horizontal="right", vertical="center")
            u_cell.border = CELL_BORDER
        else:
            _write_pct_cell(ws_bud, idx, 5, b.get("utilization_pct"), fallback_text="—")
        _write_text_cell(ws_bud, idx, 6, str(b.get("status", "on_track")).replace("_", " ").title())
    if budgets:
        rng = f"E5:E{4 + len(budgets)}"
        ws_bud.conditional_formatting.add(rng, CellIsRule(operator="greaterThan", formula=["1"], fill=RED_FILL))
        ws_bud.conditional_formatting.add(rng, CellIsRule(operator="between", formula=["0.8", "1"], fill=AMBER_FILL))
        ws_bud.conditional_formatting.add(rng, CellIsRule(operator="lessThan", formula=["0.8"], fill=EMERALD_FILL))
        ws_bud.auto_filter.ref = f"A4:F{4 + len(budgets)}"
    for col_i, w in enumerate((26, 20, 18, 18, 16, 18), start=1):
        ws_bud.column_dimensions[get_column_letter(col_i)].width = w
    ws_bud.freeze_panes = "A5"
    _setup_print(ws_bud)

    # ------------------------------------------------------------------
    # 5. Trends (+ LineChart with all 3 series: Income, Net Expenses, Net Savings)
    # ------------------------------------------------------------------
    ws_tr = wb.create_sheet("Trends")
    trends = report.get("trends") or []
    _add_sheet_banner(ws_tr, "Monthly Financial Trends (Recorded Months Only)", subtitle, 6)
    _style_header_row(ws_tr, 4, ["Month", "Income (INR)", "Gross Expenses (INR)", "Refunds (INR)", "Net Expenses (INR)", "Net Savings (INR)"])
    for idx, tr in enumerate(trends, start=5):
        _write_text_cell(ws_tr, idx, 1, tr.get("month", ""))
        _write_money_cell(ws_tr, idx, 2, int(tr.get("total_income_paise", 0)))
        _write_money_cell(ws_tr, idx, 3, int(tr.get("gross_expense_paise", 0)))
        _write_money_cell(ws_tr, idx, 4, int(tr.get("total_refund_paise", 0)))
        _write_money_cell(ws_tr, idx, 5, int(tr.get("net_expense_paise", 0)))
        _write_money_cell(ws_tr, idx, 6, int(tr.get("net_savings_paise", 0)))
    if len(trends) >= 1:
        line = LineChart()
        line.title = "Income vs. Net Expenses vs. Savings"
        line.y_axis.title = "INR"
        line.x_axis.crosses = "min"
        line.x_axis.tickLblPos = "low"
        inc_ref = Reference(ws_tr, min_col=2, max_col=2, min_row=4, max_row=4 + len(trends))
        exp_ref = Reference(ws_tr, min_col=5, max_col=5, min_row=4, max_row=4 + len(trends))
        sav_ref = Reference(ws_tr, min_col=6, max_col=6, min_row=4, max_row=4 + len(trends))
        cats_ref = Reference(ws_tr, min_col=1, min_row=5, max_row=4 + len(trends))
        line.add_data(inc_ref, titles_from_data=True)
        line.add_data(exp_ref, titles_from_data=True)
        line.add_data(sav_ref, titles_from_data=True)
        line.set_categories(cats_ref)
        # Visually distinguishable styles: solid emerald, dashed navy, solid teal with markers
        line.series[0].graphicalProperties.line.solidFill = "059669"
        line.series[0].graphicalProperties.line.width = 28575
        line.series[1].graphicalProperties.line.solidFill = "0F172A"
        line.series[1].graphicalProperties.line.dashStyle = "dash"
        line.series[1].graphicalProperties.line.width = 25400
        line.series[2].graphicalProperties.line.solidFill = "0F766E"
        line.series[2].graphicalProperties.line.width = 25400
        line.series[2].marker.symbol = "circle"
        line.series[2].marker.size = 6
        line.width = 19
        line.height = 10
        ws_tr.add_chart(line, f"A{6 + len(trends)}")
    for col_i, w in enumerate((14, 18, 20, 16, 18, 18), start=1):
        ws_tr.column_dimensions[get_column_letter(col_i)].width = w
    ws_tr.freeze_panes = "A5"
    _setup_print(ws_tr)

    # ------------------------------------------------------------------
    # 6. Recurring Payments
    # ------------------------------------------------------------------
    ws_rec = wb.create_sheet("Recurring Payments")
    rec_items = (report.get("recurring") or {}).get("candidates") or []
    _add_sheet_banner(ws_rec, "Estimated Recurring Payments & Subscriptions", subtitle, 6)
    _style_header_row(ws_rec, 4, ["Merchant", "Category", "Frequency", "Typical Amount (INR)", "Est. Next Date", "Occurrences"], fill=TEAL_FILL)
    for idx, r in enumerate(rec_items, start=5):
        _write_text_cell(ws_rec, idx, 1, r.get("merchant") or "")
        _write_text_cell(ws_rec, idx, 2, r.get("category_name") or r.get("category_slug") or "")
        _write_text_cell(ws_rec, idx, 3, str(r.get("frequency", "")).title())
        _write_money_cell(ws_rec, idx, 4, int(r.get("typical_amount_paise", 0)))
        _write_date_cell(ws_rec, idx, 5, r.get("estimated_next_date"))
        occ = ws_rec.cell(row=idx, column=6, value=int(r.get("occurrence_count", 0)))
        occ.alignment = Alignment(horizontal="right", vertical="center")
        occ.border = CELL_BORDER
    if rec_items:
        ws_rec.auto_filter.ref = f"A4:F{4 + len(rec_items)}"
    for col_i, w in enumerate((26, 20, 14, 20, 16, 14), start=1):
        ws_rec.column_dimensions[get_column_letter(col_i)].width = w
    ws_rec.freeze_panes = "A5"
    _setup_print(ws_rec)

    # ------------------------------------------------------------------
    # 7. Unusual Spending
    # ------------------------------------------------------------------
    ws_un = wb.create_sheet("Unusual Spending")
    un_items = (report.get("unusual") or {}).get("items") or []
    _add_sheet_banner(ws_un, "Unusual Spending Review (For Human Review — Never Confirmed Fraud)", subtitle, 7)
    _style_header_row(ws_un, 4, ["Date / Period", "Merchant / Category", "Category", "Basis", "Amount (INR)", "Finding Type", "Notes"])
    for idx, u in enumerate(un_items, start=5):
        is_monthly = u.get("finding_scope") == "monthly" or u.get("finding_type") == "category_spike"
        if is_monthly:
            _write_text_cell(
                ws_un,
                idx,
                1,
                str(u.get("period_label") or _readable_month(str(u.get("month") or month_str))) + " (Monthly)",
            )
            basis_label = "Monthly Net"
        else:
            _write_date_cell(ws_un, idx, 1, u.get("occurred_on"))
            basis_label = "Transaction"
        _write_text_cell(ws_un, idx, 2, u.get("merchant") or u.get("category_name") or "")
        _write_text_cell(ws_un, idx, 3, u.get("category_name") or "")
        _write_text_cell(ws_un, idx, 4, basis_label)
        _write_money_cell(ws_un, idx, 5, int(u.get("amount_paise", 0)))
        _write_text_cell(ws_un, idx, 6, str(u.get("finding_type", "large_expense")).replace("_", " ").title())
        reason_str = str(u.get("reason") or "")
        _write_text_cell(ws_un, idx, 7, reason_str)
        ws_un.row_dimensions[idx].height = _auto_row_height(reason_str, col_chars=50, base_h=20.0)
    if un_items:
        ws_un.auto_filter.ref = f"A4:G{4 + len(un_items)}"
    for col_i, w in enumerate((22, 24, 18, 14, 18, 22, 54), start=1):
        ws_un.column_dimensions[get_column_letter(col_i)].width = w
    ws_un.freeze_panes = "A5"
    _setup_print(ws_un)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
