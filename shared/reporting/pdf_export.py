# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Professional multi-page A4 PDF report generator using ReportLab.

Features:
- Registers local TrueType font (Segoe UI / Arial fallback) supporting the Indian Rupee symbol (₹).
- Original minimal vector FinPilot AI compass-ledger brand mark.
- Restrained SaaS palette (#0F172A navy, #059669 emerald, #0F766E teal, #64748B slate).
- Vector bar/trend charts rendered locally without external APIs or Matplotlib overhead.
- Repeating table headers across pages, proper XML escaping of ALL untrusted text.
- Honest empty-state sections and explicit recorded-vs-estimated disclosures.
"""

from __future__ import annotations

import io
import os
from decimal import Decimal
from typing import Any
from xml.sax.saxutils import escape

from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.shapes import Circle, Drawing, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from shared.finance.money import format_inr

NAVY = colors.HexColor("#0F172A")
EMERALD = colors.HexColor("#059669")
TEAL = colors.HexColor("#0F766E")
SLATE = colors.HexColor("#64748B")
BORDER = colors.HexColor("#E2E8F0")
SURFACE = colors.HexColor("#F8FAFC")
AMBER = colors.HexColor("#D97706")
RED = colors.HexColor("#DC2626")
WHITE = colors.white
EMERALD_BG = colors.HexColor("#ECFDF5")
AMBER_BG = colors.HexColor("#FFFBEB")
RED_BG = colors.HexColor("#FEF2F2")

_FONTS_INITIALIZED = False
FONT_REG = "Helvetica"
FONT_BOLD = "Helvetica-Bold"


def _ensure_unicode_fonts() -> tuple[str, str]:
    """Register a locally installed TTF font pair supporting U+20B9 (₹)."""
    global _FONTS_INITIALIZED, FONT_REG, FONT_BOLD
    if _FONTS_INITIALIZED:
        return FONT_REG, FONT_BOLD
    candidates = [
        (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf", "FinPilotUI", "FinPilotUIBold"),
        (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf", "FinPilotArial", "FinPilotArialBold"),
        (r"/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", r"/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "FinPilotDejaVu", "FinPilotDejaVuBold"),
    ]
    for reg_path, bold_path, reg_name, bold_name in candidates:
        if os.path.exists(reg_path) and os.path.exists(bold_path):
            try:
                pdfmetrics.registerFont(TTFont(reg_name, reg_path))
                pdfmetrics.registerFont(TTFont(bold_name, bold_path))
                FONT_REG = reg_name
                FONT_BOLD = bold_name
                break
            except Exception:
                continue
    _FONTS_INITIALIZED = True
    return FONT_REG, FONT_BOLD


def _safe(val: Any) -> str:
    """Escape untrusted text for safe ReportLab Paragraph markup."""
    if val is None:
        return ""
    return escape(str(val).replace("\r", " ").replace("\t", " "))


def _inr_from_paise(paise: int | None) -> str:
    if paise is None:
        return "₹0.00"
    return format_inr(int(paise))


def _brand_logo_drawing(size: float = 28.0) -> Drawing:
    """Original FinPilot AI vector mark: dark navy squircle with emerald compass-chevron & ledger line."""
    d = Drawing(size, size)
    d.add(Rect(0, 0, size, size, rx=size * 0.24, ry=size * 0.24, fillColor=NAVY, strokeColor=None))
    # Navigation chevron pointing NE (symbolizing financial direction / pilot)
    s = size
    d.add(
        Polygon(
            points=[
                s * 0.26, s * 0.50,
                s * 0.72, s * 0.76,
                s * 0.56, s * 0.46,
                s * 0.74, s * 0.26,
            ],
            fillColor=EMERALD,
            strokeColor=None,
        )
    )
    d.add(Circle(s * 0.30, s * 0.30, s * 0.06, fillColor=WHITE, strokeColor=None))
    return d


def _trend_chart_drawing(trends: list[dict[str, Any]], font_reg: str) -> Drawing | None:
    """Build a compact grouped bar chart of Income vs Net Expenses across available months."""
    if not trends:
        return None
    d = Drawing(174 * mm, 52 * mm)
    chart = VerticalBarChart()
    chart.x = 18 * mm
    chart.y = 10 * mm
    chart.height = 34 * mm
    chart.width = 148 * mm
    incomes = [round(float(Decimal(int(t.get("total_income_paise", 0))) / Decimal("100")), 2) for t in trends]
    expenses = [round(float(Decimal(int(t.get("net_expense_paise", 0))) / Decimal("100")), 2) for t in trends]
    max_v = max([*incomes, *expenses, 100.0])
    chart.data = [incomes, expenses]
    chart.valueAxis.valueMin = 0
    chart.valueAxis.valueMax = max_v * 1.18
    chart.valueAxis.labels.fontName = font_reg
    chart.valueAxis.labels.fontSize = 6.5
    chart.valueAxis.labels.fillColor = SLATE
    chart.valueAxis.strokeColor = BORDER
    chart.categoryAxis.categoryNames = [str(t.get("month", "")) for t in trends]
    chart.categoryAxis.labels.fontName = font_reg
    chart.categoryAxis.labels.fontSize = 7
    chart.categoryAxis.labels.fillColor = SLATE
    chart.categoryAxis.strokeColor = BORDER
    chart.bars[0].fillColor = EMERALD
    chart.bars[0].strokeColor = None
    chart.bars[1].fillColor = NAVY
    chart.bars[1].strokeColor = None
    chart.groupSpacing = 12
    chart.barSpacing = 2
    d.add(chart)

    # Simple inline legend
    d.add(Rect(18 * mm, 46.5 * mm, 3.2 * mm, 3.2 * mm, fillColor=EMERALD, strokeColor=None))
    d.add(String(22.5 * mm, 46.8 * mm, "Income (INR)", fontName=font_reg, fontSize=7, fillColor=NAVY))
    d.add(Rect(48 * mm, 46.5 * mm, 3.2 * mm, 3.2 * mm, fillColor=NAVY, strokeColor=None))
    d.add(String(52.5 * mm, 46.8 * mm, "Net Expenses (INR)", fontName=font_reg, fontSize=7, fillColor=NAVY))
    return d


def _format_month_name(ym: str) -> str:
    try:
        from datetime import date as _d

        y, m = int(ym[:4]), int(ym[5:7])
        return _d(y, m, 1).strftime("%B %Y")
    except (ValueError, IndexError):
        return ym


def _format_readable_date(iso_str: str | None) -> str:
    if not iso_str:
        return "—"
    try:
        from datetime import date as _d

        return _d.fromisoformat(str(iso_str)[:10]).strftime("%d %b %Y")
    except ValueError:
        return str(iso_str)


def _display_source(source: Any) -> str:
    raw = str(source or "manual").strip().lower()
    if raw == "seed":
        return "Demo Data"
    if raw == "receipt":
        return "Receipt"
    if raw == "manual":
        return "Manual"
    return raw.title()


def _category_bar_drawing(categories: list[dict[str, Any]], font_reg: str) -> tuple[Drawing | None, str]:
    """Horizontal proportional bars showing ALL categories when <= 12, else explicitly labeled Top 10."""
    max_bars = 12 if len(categories) <= 12 else 10
    top = categories[:max_bars]
    if not top:
        return None, ""
    if len(categories) > max_bars:
        chart_title = f"Top {max_bars} of {len(categories)} Expense Categories (Net Spending)"
    else:
        chart_title = f"All {len(categories)} Expense Categories (Net Spending)"
    row_h = 6.2 * mm
    height = max(16 * mm, len(top) * row_h + 6 * mm)
    d = Drawing(174 * mm, height)
    max_p = max([abs(int(c.get("net_expense_paise", 0))) for c in top] + [1])
    bar_max_w = 82 * mm
    x_bar = 44 * mm
    for idx, c in enumerate(top):
        y = height - (idx + 1) * row_h - 1 * mm
        name = str(c.get("category_name", c.get("category_slug", "")))[:24]
        val_p = int(c.get("net_expense_paise", 0))
        bar_w = max(1.0, (max(val_p, 0) / max_p) * bar_max_w)
        share = c.get("share_pct")
        share_txt = f" ({share}%)" if share is not None else ""
        d.add(String(0, y + 1.5 * mm, name, fontName=font_reg, fontSize=7.2, fillColor=NAVY))
        d.add(Rect(x_bar, y + 1.0 * mm, bar_max_w, 3.6 * mm, fillColor=SURFACE, strokeColor=BORDER, strokeWidth=0.3))
        if val_p > 0:
            d.add(Rect(x_bar, y + 1.0 * mm, bar_w, 3.6 * mm, fillColor=TEAL if idx % 2 == 0 else EMERALD, strokeColor=None))
        label_txt = f"{_inr_from_paise(val_p)}{share_txt}"
        d.add(String(x_bar + bar_max_w + 3 * mm, y + 1.5 * mm, label_txt, fontName=font_reg, fontSize=7, fillColor=SLATE))
    return d, chart_title


def generate_monthly_pdf_bytes(report: dict[str, Any]) -> bytes:
    """Render the canonical monthly report dict into an A4 multi-page PDF."""
    font_reg, font_bold = _ensure_unicode_fonts()
    buf = io.BytesIO()
    month_str = str(report.get("month", ""))
    generated_at = str(report.get("generated_at_ist", ""))
    user_info = report.get("user") or {}
    user_line = f"{user_info.get('display_name', '')} ({user_info.get('email', '')})".strip()

    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=18 * mm,
        title=f"FinPilot AI Monthly Report — {month_str}",
        author="FinPilot AI",
    )

    styles = getSampleStyleSheet()
    s_title = ParagraphStyle("FPTitle", parent=styles["Normal"], fontName=font_bold, fontSize=17, textColor=NAVY, leading=21)
    s_sub = ParagraphStyle("FPSub", parent=styles["Normal"], fontName=font_reg, fontSize=8.5, textColor=SLATE, leading=12)
    s_h2 = ParagraphStyle("FPH2", parent=styles["Normal"], fontName=font_bold, fontSize=11, textColor=NAVY, spaceBefore=10, spaceAfter=4, keepWithNext=True)
    s_body = ParagraphStyle("FPBody", parent=styles["Normal"], fontName=font_reg, fontSize=8, textColor=NAVY, leading=11)
    s_note = ParagraphStyle("FPNote", parent=styles["Normal"], fontName=font_reg, fontSize=7.2, textColor=SLATE, leading=10)
    s_kpi_lbl = ParagraphStyle("FPKpiLbl", parent=styles["Normal"], fontName=font_reg, fontSize=7, textColor=SLATE, leading=9)
    s_kpi_val = ParagraphStyle("FPKpiVal", parent=styles["Normal"], fontName=font_bold, fontSize=11.5, textColor=NAVY, leading=14)
    s_cell = ParagraphStyle("FPCell", parent=styles["Normal"], fontName=font_reg, fontSize=7.2, textColor=NAVY, leading=9.5, alignment=TA_LEFT)
    s_cell_r = ParagraphStyle("FPCellR", parent=s_cell, alignment=TA_RIGHT)
    s_th = ParagraphStyle("FPTh", parent=styles["Normal"], fontName=font_bold, fontSize=7.2, textColor=WHITE, leading=9, alignment=TA_LEFT)
    s_th_r = ParagraphStyle("FPThR", parent=s_th, alignment=TA_RIGHT)

    def _draw_footer(canvas_obj: Any, doc_obj: Any) -> None:
        canvas_obj.saveState()
        canvas_obj.setStrokeColor(BORDER)
        canvas_obj.setLineWidth(0.5)
        canvas_obj.line(16 * mm, 12.5 * mm, A4[0] - 16 * mm, 12.5 * mm)
        canvas_obj.setFont(font_reg, 7)
        canvas_obj.setFillColor(SLATE)
        canvas_obj.drawString(16 * mm, 8.5 * mm, f"FinPilot AI · Monthly Financial Report ({month_str}) · Generated {generated_at}")
        canvas_obj.drawRightString(A4[0] - 16 * mm, 8.5 * mm, f"Page {doc_obj.page}")
        canvas_obj.restoreState()

    story: list[Any] = []

    # Header block with vector logo
    hdr_table = Table(
        [
            [
                _brand_logo_drawing(30),
                Paragraph(
                    f"FinPilot AI — Monthly Financial Report<br/>"
                    f"<font size='9' color='#64748B'>Reporting Period: {_safe(month_str)} &nbsp;·&nbsp; Currency: INR (Asia/Kolkata)</font>",
                    s_title,
                ),
            ]
        ],
        colWidths=[14 * mm, 164 * mm],
    )
    hdr_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LINEBELOW", (0, 0), (-1, 0), 1.0, NAVY),
            ]
        )
    )
    story.append(hdr_table)
    story.append(Spacer(1, 3 * mm))
    story.append(
        Paragraph(
            f"Prepared for: <b>{_safe(user_line)}</b> &nbsp;|&nbsp; Generated: {_safe(generated_at)}",
            s_sub,
        )
    )
    story.append(Spacer(1, 4 * mm))

    # Executive Summary KPI grid
    summary = report.get("summary") or {}
    comp = report.get("comparison") or {}
    cur_month_label = _format_month_name(month_str)
    is_partial = bool(comp.get("is_partial_month_b"))
    pct_chg = comp.get("percentage_change")
    prev_short = _format_month_name(str(report.get("previous_month", "")))[:3] + " " + str(report.get("previous_month", ""))[:4]
    exp_status = str(comp.get("change_status", ""))
    if pct_chg is not None:
        sign_e = "+" if float(pct_chg) > 0 else ""
        chg_text = f"Net {sign_e}{pct_chg}% vs {prev_short}"
    elif exp_status == "no_comparison_data":
        chg_text = "No comparison available"
    elif exp_status == "no_transactions_current_month":
        chg_text = "No transactions this month"
    elif exp_status in ("no_previous_activity", "new_spending_from_zero"):
        chg_text = "No previous activity"
    else:
        chg_text = f"vs {prev_short}: no baseline"

    sav_pct_chg = comp.get("savings_percentage_change")
    sav_status = str(comp.get("savings_change_status", ""))
    rate_prefix = f"Rate {summary.get('savings_rate_pct')}% · " if summary.get("savings_rate_pct") is not None else ""
    if sav_pct_chg is not None:
        sign_s = "+" if float(sav_pct_chg) > 0 else ""
        sav_sub = f"{rate_prefix}{sign_s}{sav_pct_chg}% vs prev"
    elif sav_status == "no_comparison_data":
        sav_sub = "No comparison available"
    elif sav_status == "no_transactions_current_month":
        sav_sub = "No transactions this month"
    elif sav_status == "no_previous_activity":
        sav_sub = "No previous activity"
    elif sav_status == "turned_positive":
        sav_sub = f"{rate_prefix}Turned positive"
    elif sav_status == "deficit_both_periods":
        sav_sub = "Deficit in both periods"
    else:
        sav_sub = f"Rate: {summary.get('savings_rate_pct') or 'N/A'}%"

    avg_days = summary.get("average_denominator_days", 0)
    avg_sub = (
        f"Over {avg_days} elapsed days (MTD)"
        if summary.get("average_denominator_type") == "days_elapsed_in_current_month"
        else f"Over {avg_days} calendar days"
    )

    def _kpi_box(label: str, value: str, sub: str = "", val_color: Any = NAVY) -> Table:
        v_style = ParagraphStyle("tmpv", parent=s_kpi_val, textColor=val_color)
        t = Table(
            [
                [Paragraph(_safe(label), s_kpi_lbl)],
                [Paragraph(_safe(value), v_style)],
                [Paragraph(_safe(sub), s_note)],
            ],
            colWidths=[42 * mm],
        )
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), SURFACE),
                    ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        return t

    net_bal_p = int(summary.get("net_balance_paise", 0))
    kpi_grid = Table(
        [
            [
                _kpi_box("TOTAL INCOME", _inr_from_paise(summary.get("total_income_paise")), f"Credits in {cur_month_label}", EMERALD),
                _kpi_box("GROSS EXPENSES", _inr_from_paise(summary.get("gross_expense_paise")), "Before refunds", NAVY),
                _kpi_box("REFUNDS", _inr_from_paise(summary.get("total_refund_paise")), "Offset against spend", TEAL),
                _kpi_box("NET EXPENSES", _inr_from_paise(summary.get("net_expense_paise")), chg_text, NAVY),
            ],
            [
                _kpi_box(
                    "MONTHLY SAVINGS",
                    _inr_from_paise(net_bal_p),
                    sav_sub,
                    EMERALD if net_bal_p >= 0 else RED,
                ),
                _kpi_box(
                    "AVG. DAILY NET SPEND",
                    _inr_from_paise(summary.get("average_daily_paise")),
                    avg_sub,
                    NAVY,
                ),
                _kpi_box("TRANSACTIONS", str(summary.get("transaction_count", 0)), cur_month_label, NAVY),
                _kpi_box(
                    "RECORDED BALANCE*",
                    _inr_from_paise(summary.get("lifetime_recorded_balance_paise")),
                    "All-time ledger sum",
                    NAVY,
                ),
            ],
        ],
        colWidths=[44.5 * mm] * 4,
    )
    kpi_grid.setStyle(
        TableStyle(
            [
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(kpi_grid)
    period_note = str(comp.get("comparison_period_note") or "")
    if period_note or is_partial:
        story.append(Paragraph(f"Comparison basis: {_safe(period_note)}", s_note))
    story.append(Paragraph(f"* {_safe(report.get('data_disclaimer', ''))}", s_note))

    # Multi-month trend chart
    trends = report.get("trends") or []
    if trends:
        story.append(Paragraph("Income vs. Net Expense Trend", s_h2))
        d_trend = _trend_chart_drawing(trends, font_reg)
        if d_trend:
            story.append(d_trend)

    # Category Breakdown
    categories = report.get("categories") or []
    story.append(Paragraph("Category Breakdown (Net Spending)", s_h2))
    if not categories:
        story.append(Paragraph("No expense transactions recorded for this period.", s_body))
    else:
        d_cat, cat_chart_title = _category_bar_drawing(categories, font_reg)
        if d_cat:
            story.append(Paragraph(_safe(cat_chart_title), s_note))
            story.append(Spacer(1, 1.5 * mm))
            story.append(d_cat)
            story.append(Spacer(1, 2 * mm))
        cat_rows = [
            [
                Paragraph("Category", s_th),
                Paragraph("Txns", s_th_r),
                Paragraph("Gross (INR)", s_th_r),
                Paragraph("Refunds (INR)", s_th_r),
                Paragraph("Net (INR)", s_th_r),
                Paragraph("Share", s_th_r),
            ]
        ]
        for c in categories:
            cat_rows.append(
                [
                    Paragraph(_safe(c.get("category_name", "")), s_cell),
                    Paragraph(str(c.get("transaction_count", 0)), s_cell_r),
                    Paragraph(_safe(_inr_from_paise(c.get("gross_expense_paise"))), s_cell_r),
                    Paragraph(_safe(_inr_from_paise(c.get("refund_paise"))), s_cell_r),
                    Paragraph(_safe(_inr_from_paise(c.get("net_expense_paise"))), s_cell_r),
                    Paragraph(f"{_safe(c.get('share_pct') if c.get('share_pct') is not None else '—')}%", s_cell_r),
                ]
            )
        cat_tbl = Table(cat_rows, colWidths=[58 * mm, 14 * mm, 29 * mm, 29 * mm, 29 * mm, 19 * mm], repeatRows=1)
        cat_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, SURFACE]),
                    ("LINEBELOW", (0, 0), (-1, -1), 0.35, BORDER),
                    ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ]
            )
        )
        story.append(cat_tbl)

    # Budget vs Actual
    budgets = (report.get("budgets") or {}).get("items") or []
    story.append(Paragraph("Budgets vs. Actual Expenditure", s_h2))
    if not budgets:
        story.append(Paragraph("No monthly category budgets configured for this period.", s_body))
    else:
        b_rows = [
            [
                Paragraph("Category", s_th),
                Paragraph("Budget Limit", s_th_r),
                Paragraph("Net Spent", s_th_r),
                Paragraph("Remaining", s_th_r),
                Paragraph("Utilization", s_th_r),
                Paragraph("Status", s_th),
            ]
        ]
        for b in budgets:
            st = str(b.get("status", "on_track"))
            b_rows.append(
                [
                    Paragraph(_safe(b.get("category_name", "")), s_cell),
                    Paragraph(_safe(_inr_from_paise(b.get("budget_paise", b.get("limit_paise")))), s_cell_r),
                    Paragraph(_safe(_inr_from_paise(b.get("net_spent_paise"))), s_cell_r),
                    Paragraph(_safe(_inr_from_paise(b.get("remaining_paise"))), s_cell_r),
                    Paragraph(f"{_safe(b.get('utilization_pct', '0.00'))}%", s_cell_r),
                    Paragraph(_safe(st.replace("_", " ").title()), s_cell),
                ]
            )
        b_tbl = Table(b_rows, colWidths=[46 * mm, 29 * mm, 29 * mm, 29 * mm, 21 * mm, 24 * mm], repeatRows=1)
        b_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, SURFACE]),
                    ("LINEBELOW", (0, 0), (-1, -1), 0.35, BORDER),
                    ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                ]
            )
        )
        story.append(b_tbl)

    # Recurring Payments (Estimated)
    rec = report.get("recurring") or {}
    rec_items = rec.get("candidates") or []
    story.append(Paragraph("Recurring Payments Overview (Estimated)", s_h2))
    if not rec_items:
        story.append(Paragraph("No recurring payment patterns detected from available history.", s_body))
    else:
        story.append(
            Paragraph(
                f"Estimated monthly equivalent: <b>{_safe(_inr_from_paise(rec.get('estimated_monthly_total_paise')))}</b> (analytical estimate only).",
                s_note,
            )
        )
        r_rows = [
            [
                Paragraph("Merchant", s_th),
                Paragraph("Frequency", s_th),
                Paragraph("Typical Amount", s_th_r),
                Paragraph("Est. Next Date", s_th),
            ]
        ]
        for r in rec_items[:20]:
            r_rows.append(
                [
                    Paragraph(_safe(r.get("merchant", "")), s_cell),
                    Paragraph(_safe(str(r.get("frequency", "")).title()), s_cell),
                    Paragraph(_safe(_inr_from_paise(r.get("typical_amount_paise"))), s_cell_r),
                    Paragraph(_safe(r.get("estimated_next_date") or "—"), s_cell),
                ]
            )
        r_tbl = Table(r_rows, colWidths=[68 * mm, 32 * mm, 42 * mm, 36 * mm], repeatRows=1)
        r_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), TEAL),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, SURFACE]),
                    ("LINEBELOW", (0, 0), (-1, -1), 0.35, BORDER),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(r_tbl)

    # Unusual Spending Review
    unusual = report.get("unusual") or {}
    u_items = unusual.get("items") or []
    story.append(Paragraph("Unusual Spending Review (For Review Only)", s_h2))
    if not u_items:
        story.append(Paragraph("No statistical spending outliers flagged for this month.", s_body))
    else:
        u_rows = [
            [
                Paragraph("Date / Period", s_th),
                Paragraph("Merchant / Category", s_th),
                Paragraph("Basis", s_th),
                Paragraph("Amount", s_th_r),
                Paragraph("Notes", s_th),
            ]
        ]
        for u in u_items[:30]:
            is_monthly = u.get("finding_scope") == "monthly" or u.get("finding_type") == "category_spike"
            when_str = (
                str(u.get("period_label") or _format_month_name(str(u.get("month") or month_str)))
                if is_monthly
                else _format_readable_date(u.get("occurred_on"))
            )
            basis_str = "Monthly Net" if is_monthly else "Transaction"
            u_rows.append(
                [
                    Paragraph(_safe(when_str), s_cell),
                    Paragraph(_safe(u.get("merchant") or u.get("category_name") or "—"), s_cell),
                    Paragraph(_safe(basis_str), s_cell),
                    Paragraph(_safe(_inr_from_paise(u.get("amount_paise"))), s_cell_r),
                    Paragraph(_safe(u.get("reason") or ""), s_cell),
                ]
            )
        u_tbl = Table(u_rows, colWidths=[25 * mm, 34 * mm, 21 * mm, 25 * mm, 73 * mm], repeatRows=1)
        u_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), AMBER),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, AMBER_BG]),
                    ("LINEBELOW", (0, 0), (-1, -1), 0.35, BORDER),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(u_tbl)

    # Complete Transaction Ledger (repeating headers across pages!)
    txs = report.get("transactions") or []
    story.append(Paragraph(f"Complete Transaction Details ({len(txs)} Recorded Entries)", s_h2))
    if not txs:
        story.append(Paragraph("No transactions were recorded in this calendar month.", s_body))
    else:
        tx_rows = [
            [
                Paragraph("Date", s_th),
                Paragraph("Merchant / Description", s_th),
                Paragraph("Category", s_th),
                Paragraph("Source", s_th),
                Paragraph("Type", s_th),
                Paragraph("Amount (INR)", s_th_r),
            ]
        ]
        for t in txs:
            merch = str(t.get("merchant") or "").strip()
            desc = str(t.get("description") or "").strip()
            label = f"<b>{_safe(merch)}</b>" if merch else _safe(desc or "—")
            if merch and desc and desc.lower() != merch.lower():
                label += f"<br/><font size='6.4' color='#64748B'>{_safe(desc[:140])}</font>"
            tx_type = str(t.get("tx_type", "expense"))
            amt_str = _inr_from_paise(t.get("amount_paise"))
            if tx_type == "income":
                amt_html = f"<font color='#059669'>+{_safe(amt_str)}</font>"
            elif tx_type == "refund":
                amt_html = f"<font color='#0F766E'>+{_safe(amt_str)} (R)</font>"
            else:
                amt_html = _safe(amt_str)
            tx_rows.append(
                [
                    Paragraph(_safe(_format_readable_date(t.get("occurred_on"))), s_cell),
                    Paragraph(label, s_cell),
                    Paragraph(_safe(t.get("category_name") or t.get("category_slug") or ""), s_cell),
                    Paragraph(_safe(_display_source(t.get("source"))), s_cell),
                    Paragraph(_safe(tx_type.title()), s_cell),
                    Paragraph(amt_html, s_cell_r),
                ]
            )
        tx_tbl = Table(tx_rows, colWidths=[21 * mm, 64 * mm, 29 * mm, 18 * mm, 17 * mm, 29 * mm], repeatRows=1)
        tx_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, SURFACE]),
                    ("LINEBELOW", (0, 0), (-1, -1), 0.3, BORDER),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        story.append(tx_tbl)

    story.append(Spacer(1, 5 * mm))
    story.append(
        Paragraph(
            f"<i>Disclaimer: {_safe(report.get('data_disclaimer', ''))} "
            f"All figures are generated deterministically from FinPilot AI MCP servers.</i>",
            s_note,
        )
    )

    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    return buf.getvalue()
