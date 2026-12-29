# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Independent STDIO MCP Server 3 — Financial Analytics."""

from __future__ import annotations

import json
import uuid
from datetime import date, timedelta
from typing import Annotated, Any

from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from database.models.finance import MonthlyBudget, Transaction
from database.models.identity import RecurringFeedback, UnusualSpendingAcknowledgement
from servers.common.auth import authenticate_server_context
from servers.common.db import open_server_transaction
from servers.common.errors import ServerApplicationError
from servers.common.http_app import build_streamable_http_app, run_mcp_server
from servers.common.mcp_base import FinPilotMCPServer, configure_server_logger
from shared.finance.anomalies import detect_unusual_spending_advanced
from shared.finance.calculations import (
    TransactionRecord,
    calculate_average_daily_spending,
    calculate_budget_status,
    calculate_comparison,
    calculate_financial_summary,
    calculate_savings_percentage_change,
    compute_category_totals,
)
from shared.finance.dates import (
    calendar_month_bounds,
    current_ist_date,
    date_range_inclusive_to_exclusive,
    days_in_month,
    parse_iso_date,
    parse_month_string,
)
from shared.finance.money import format_inr
from shared.finance.recurring import detect_recurring_expenses as _detect_recurring_core

SERVER_NAME = "analytics"
logger = configure_server_logger(SERVER_NAME)

mcp = FinPilotMCPServer(
    name="finpilot-analytics",
    title="FinPilot Financial Analytics Server",
    description="Deterministic INR financial analytics, comparisons, averages, outlier baselines, and monthly reports.",
    version="1.0.0",
)

READ_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)


def _current_month_str() -> str:
    today = current_ist_date()
    return f"{today.year:04d}-{today.month:02d}"


def _parse_month(month: str | None) -> tuple[str, int, int]:
    target = month.strip() if month else _current_month_str()
    try:
        year, mon = parse_month_string(target)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_MONTH", str(exc)) from exc
    return f"{year:04d}-{mon:02d}", year, mon


def _load_records(
    db: Any,
    user_uuid: uuid.UUID,
    start_date: date | None = None,
    end_exclusive: date | None = None,
) -> list[TransactionRecord]:
    filters = [Transaction.user_id == user_uuid]
    if start_date is not None:
        filters.append(Transaction.occurred_on >= start_date)
    if end_exclusive is not None:
        filters.append(Transaction.occurred_on < end_exclusive)
    rows = (
        db.execute(
            select(Transaction)
            .options(joinedload(Transaction.category))
            .where(*filters)
            .order_by(Transaction.occurred_on.asc(), Transaction.created_at.asc())
        )
        .scalars()
        .all()
    )
    return [
        TransactionRecord(
            id=str(r.id),
            tx_type=r.tx_type,
            amount_paise=int(r.amount_paise),
            category_slug=r.category.slug,
            category_name=r.category.name,
            occurred_on=r.occurred_on,
            merchant=r.merchant,
            description=r.description,
        )
        for r in rows
    ]


def _category_dict(c: Any) -> dict[str, Any]:
    return {
        "category_slug": c.category_slug,
        "category_name": c.category_name,
        "gross_expense_paise": c.gross_expense_paise,
        "refund_paise": c.refund_paise,
        "net_expense_paise": c.net_expense_paise,
        "net_expense_inr_formatted": format_inr(c.net_expense_paise),
        "share_pct": f"{c.share_of_net_expenses_pct:.2f}"
        if c.share_of_net_expenses_pct is not None
        else None,
        "transaction_count": c.transaction_count,
    }


@mcp.tool(
    name="get_monthly_expenses",
    description="Calculate deterministic monthly income, gross expenses, refunds, net expenses, savings, and category breakdown for a YYYY-MM month.",
    annotations=READ_ANNOTATIONS,
)
async def get_monthly_expenses(
    month: Annotated[str | None, Field(description="Optional month in YYYY-MM format, e.g. '2026-12'. Defaults to current month.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    month_str, year, mon = _parse_month(month)
    start_d, end_excl = calendar_month_bounds(year, mon)
    user_uuid = uuid.UUID(claims.user_id)

    with open_server_transaction(claims.user_id) as db:
        records = _load_records(db, user_uuid, start_d, end_excl)

    summary = calculate_financial_summary(records)
    categories = compute_category_totals(records)
    salary_income_paise = sum(
        r.amount_paise for r in records if r.tx_type == "income" and r.category_slug == "salary"
    )
    other_income_paise = summary.total_income_paise - salary_income_paise
    income_by_cat: dict[str, int] = {}
    for r in records:
        if r.tx_type == "income":
            income_by_cat[r.category_slug] = income_by_cat.get(r.category_slug, 0) + r.amount_paise

    return {
        "month": month_str,
        "currency": "INR",
        "timezone": "Asia/Kolkata",
        "total_income_paise": summary.total_income_paise,
        "total_income_inr_formatted": format_inr(summary.total_income_paise),
        "salary_income_paise": salary_income_paise,
        "salary_income_inr_formatted": format_inr(salary_income_paise),
        "other_income_paise": other_income_paise,
        "other_income_inr_formatted": format_inr(other_income_paise),
        "income_by_category": [
            {"category_slug": slug, "amount_paise": amt, "amount_inr_formatted": format_inr(amt)}
            for slug, amt in sorted(income_by_cat.items())
        ],
        "gross_expense_paise": summary.gross_expense_paise,
        "gross_expense_inr_formatted": format_inr(summary.gross_expense_paise),
        "total_refund_paise": summary.total_refund_paise,
        "total_refund_inr_formatted": format_inr(summary.total_refund_paise),
        "net_expense_paise": summary.net_expense_paise,
        "net_expense_inr_formatted": format_inr(summary.net_expense_paise),
        "net_balance_paise": summary.net_balance_paise,
        "net_balance_inr_formatted": format_inr(summary.net_balance_paise),
        "savings_rate_pct": f"{summary.savings_rate_pct:.2f}"
        if summary.savings_rate_pct is not None
        else None,
        "transaction_count": summary.transaction_count,
        "highest_category": _category_dict(categories[0]) if categories else None,
        "categories": [_category_dict(c) for c in categories],
    }


@mcp.tool(
    name="get_top_categories",
    description="Return top N expense categories ranked by net INR spending (use for 'top categories' or 'highest spending').",
    annotations=READ_ANNOTATIONS,
)
async def get_top_categories(
    limit: Annotated[int, Field(description="Integer count of top categories (1..25), e.g. 5.")] = 5,
    month: Annotated[str | None, Field(description="Optional month in YYYY-MM format, e.g. '2026-12'.")] = None,
    start_date: Annotated[str | None, Field(description="Optional start date YYYY-MM-DD.")] = None,
    end_date: Annotated[str | None, Field(description="Optional end date YYYY-MM-DD.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    if limit < 1 or limit > 25:
        raise ServerApplicationError("INVALID_LIMIT", "limit must be between 1 and 25.")

    period_label: str
    if start_date and end_date:
        try:
            s_d = parse_iso_date(start_date)
            e_d = parse_iso_date(end_date)
            range_start, range_excl = date_range_inclusive_to_exclusive(s_d, e_d)
        except ValueError as exc:
            raise ServerApplicationError("INVALID_DATE_RANGE", str(exc)) from exc
        period_label = f"{s_d.isoformat()}..{e_d.isoformat()}"
    else:
        month_str, year, mon = _parse_month(month)
        range_start, range_excl = calendar_month_bounds(year, mon)
        period_label = month_str

    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        records = _load_records(db, user_uuid, range_start, range_excl)

    categories = compute_category_totals(records)
    top = [_category_dict(c) for c in categories[:limit]]
    return {
        "period": period_label,
        "limit": limit,
        "total_categories": len(categories),
        "top_categories": top,
    }


@mcp.tool(
    name="compare_monthly_expenses",
    description="Compare net and gross expenses between two calendar months in YYYY-MM format (month_a vs month_b) including category deltas.",
    annotations=READ_ANNOTATIONS,
)
async def compare_monthly_expenses(
    month_a: Annotated[str, Field(description="Earlier month in YYYY-MM format, e.g. '2026-11'.")],
    month_b: Annotated[str, Field(description="Later month in YYYY-MM format, e.g. '2026-12'.")],
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    label_a, year_a, mon_a = _parse_month(month_a)
    label_b, year_b, mon_b = _parse_month(month_b)

    start_a, excl_a = calendar_month_bounds(year_a, mon_a)
    start_b, excl_b = calendar_month_bounds(year_b, mon_b)
    user_uuid = uuid.UUID(claims.user_id)

    with open_server_transaction(claims.user_id) as db:
        recs_a = _load_records(db, user_uuid, start_a, excl_a)
        recs_b = _load_records(db, user_uuid, start_b, excl_b)

    sum_a = calculate_financial_summary(recs_a)
    sum_b = calculate_financial_summary(recs_b)
    has_a = sum_a.transaction_count > 0
    has_b = sum_b.transaction_count > 0

    # Distinguish empty/missing periods cleanly from genuine 0.00% unchanged values!
    if not has_a and not has_b:
        exp_pct_str: str | None = None
        exp_status = "no_comparison_data"
        sav_pct_str: str | None = None
        sav_status = "no_comparison_data"
        diff_paise = 0
        sav_diff = 0
    elif not has_a and has_b:
        exp_pct_str = None
        exp_status = "no_previous_activity"
        sav_pct_str = None
        sav_status = "no_previous_activity"
        diff_paise = sum_b.net_expense_paise
        sav_diff = sum_b.net_balance_paise
    elif has_a and not has_b:
        exp_pct_str = None
        exp_status = "no_transactions_current_month"
        sav_pct_str = None
        sav_status = "no_transactions_current_month"
        diff_paise = sum_b.net_expense_paise - sum_a.net_expense_paise
        sav_diff = sum_b.net_balance_paise - sum_a.net_balance_paise
    else:
        comp = calculate_comparison(label_a, sum_a.net_expense_paise, label_b, sum_b.net_expense_paise)
        exp_pct_str = f"{comp.percentage_change:.2f}" if comp.percentage_change is not None else None
        exp_status = comp.change_status
        diff_paise = comp.difference_paise
        sav_pct, sav_status = calculate_savings_percentage_change(
            sum_a.net_balance_paise, sum_b.net_balance_paise
        )
        sav_pct_str = f"{sav_pct:.2f}" if sav_pct is not None else None
        sav_diff = sum_b.net_balance_paise - sum_a.net_balance_paise

    today_ist = current_ist_date()
    days_a = days_in_month(year_a, mon_a)
    days_b = days_in_month(year_b, mon_b)
    is_partial_b = today_ist.year == year_b and today_ist.month == mon_b and today_ist.day < days_b
    days_elapsed_b = today_ist.day if is_partial_b else days_b

    mtd_equivalent: dict[str, Any] | None = None
    if is_partial_b:
        cutoff_day_a = min(days_elapsed_b, days_a)
        mtd_end_a = date(year_a, mon_a, cutoff_day_a) + timedelta(days=1)
        mtd_end_b = date(year_b, mon_b, days_elapsed_b) + timedelta(days=1)
        mtd_recs_a = [r for r in recs_a if r.occurred_on < mtd_end_a]
        mtd_recs_b = [r for r in recs_b if r.occurred_on < mtd_end_b]
        mtd_sum_a = calculate_financial_summary(mtd_recs_a)
        mtd_sum_b = calculate_financial_summary(mtd_recs_b)
        mtd_exp_comp = calculate_comparison(
            f"{label_a} (1–{cutoff_day_a})",
            mtd_sum_a.net_expense_paise,
            f"{label_b} (1–{days_elapsed_b})",
            mtd_sum_b.net_expense_paise,
        )
        mtd_sav_pct, mtd_sav_status = calculate_savings_percentage_change(
            mtd_sum_a.net_balance_paise, mtd_sum_b.net_balance_paise
        )
        mtd_equivalent = {
            "days_compared": days_elapsed_b,
            "month_a_cutoff_day": cutoff_day_a,
            "month_b_cutoff_day": days_elapsed_b,
            "month_a_net_expense_paise": mtd_sum_a.net_expense_paise,
            "month_a_net_expense_inr_formatted": format_inr(mtd_sum_a.net_expense_paise),
            "month_b_net_expense_paise": mtd_sum_b.net_expense_paise,
            "month_b_net_expense_inr_formatted": format_inr(mtd_sum_b.net_expense_paise),
            "expense_percentage_change": f"{mtd_exp_comp.percentage_change:.2f}"
            if mtd_exp_comp.percentage_change is not None
            else None,
            "expense_change_status": mtd_exp_comp.change_status,
            "month_a_savings_paise": mtd_sum_a.net_balance_paise,
            "month_b_savings_paise": mtd_sum_b.net_balance_paise,
            "savings_percentage_change": f"{mtd_sav_pct:.2f}" if mtd_sav_pct is not None else None,
            "savings_change_status": mtd_sav_status,
        }

    if is_partial_b:
        period_note = (
            f"{label_b} month-to-date ({days_elapsed_b} of {days_b} days) "
            f"compared against full {label_a} ({days_a} days)"
        )
    else:
        period_note = f"Full {label_b} ({days_b} days) compared against full {label_a} ({days_a} days)"

    cats_a = {c.category_slug: c for c in compute_category_totals(recs_a)}
    cats_b = {c.category_slug: c for c in compute_category_totals(recs_b)}
    all_slugs = sorted(set(cats_a.keys()) | set(cats_b.keys()))
    category_deltas = []
    for slug in all_slugs:
        val_a = cats_a[slug].net_expense_paise if slug in cats_a else 0
        val_b = cats_b[slug].net_expense_paise if slug in cats_b else 0
        name = (cats_b.get(slug) or cats_a[slug]).category_name
        c_comp = calculate_comparison(label_a, val_a, label_b, val_b)
        category_deltas.append(
            {
                "category_slug": slug,
                "category_name": name,
                "month_a_net_paise": val_a,
                "month_a_inr_formatted": format_inr(val_a),
                "month_b_net_paise": val_b,
                "month_b_inr_formatted": format_inr(val_b),
                "difference_paise": c_comp.difference_paise,
                "difference_inr_formatted": format_inr(c_comp.difference_paise),
                "percentage_change": f"{c_comp.percentage_change:.2f}"
                if c_comp.percentage_change is not None
                else None,
                "change_status": c_comp.change_status,
            }
        )
    category_deltas.sort(key=lambda item: -abs(int(item["difference_paise"])))

    return {
        "month_a": label_a,
        "month_b": label_b,
        "month_a_has_data": has_a,
        "month_b_has_data": has_b,
        "month_a_income_paise": sum_a.total_income_paise,
        "month_b_income_paise": sum_b.total_income_paise,
        "month_a_refund_paise": sum_a.total_refund_paise,
        "month_b_refund_paise": sum_b.total_refund_paise,
        "month_a_net_expense_paise": sum_a.net_expense_paise,
        "month_a_net_expense_inr_formatted": format_inr(sum_a.net_expense_paise),
        "month_b_net_expense_paise": sum_b.net_expense_paise,
        "month_b_net_expense_inr_formatted": format_inr(sum_b.net_expense_paise),
        "month_a_gross_expense_paise": sum_a.gross_expense_paise,
        "month_b_gross_expense_paise": sum_b.gross_expense_paise,
        "difference_paise": diff_paise,
        "difference_inr_formatted": format_inr(diff_paise),
        "percentage_change": exp_pct_str,
        "change_status": exp_status,
        "month_a_savings_paise": sum_a.net_balance_paise,
        "month_a_savings_inr_formatted": format_inr(sum_a.net_balance_paise),
        "month_b_savings_paise": sum_b.net_balance_paise,
        "month_b_savings_inr_formatted": format_inr(sum_b.net_balance_paise),
        "savings_difference_paise": sav_diff,
        "savings_difference_inr_formatted": format_inr(sav_diff),
        "savings_percentage_change": sav_pct_str,
        "savings_change_status": sav_status,
        "is_partial_month_b": is_partial_b,
        "month_b_days_elapsed": days_elapsed_b,
        "month_a_calendar_days": days_a,
        "month_b_calendar_days": days_b,
        "comparison_period_note": period_note,
        "mtd_equivalent": mtd_equivalent,
        "category_deltas": category_deltas,
    }


@mcp.tool(
    name="calculate_average_spending",
    description="Calculate average daily INR spending for a YYYY-MM month with explicit denominator transparency.",
    annotations=READ_ANNOTATIONS,
)
async def calculate_average_spending(
    month: Annotated[str | None, Field(description="Optional month in YYYY-MM format, e.g. '2026-12'.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    month_str, year, mon = _parse_month(month)
    start_d, end_excl = calendar_month_bounds(year, mon)
    user_uuid = uuid.UUID(claims.user_id)

    with open_server_transaction(claims.user_id) as db:
        records = _load_records(db, user_uuid, start_d, end_excl)

    summary = calculate_financial_summary(records)
    today_ist = current_ist_date()
    avg_info = calculate_average_daily_spending(
        summary.net_expense_paise, year, mon, as_of_date=today_ist
    )
    return {
        "month": month_str,
        "average_daily_paise": avg_info["average_daily_paise"],
        "average_daily_inr_formatted": format_inr(int(avg_info["average_daily_paise"])),
        "net_expense_paise": avg_info["net_expense_paise"],
        "net_expense_inr_formatted": format_inr(int(avg_info["net_expense_paise"])),
        "denominator_days": avg_info["denominator_days"],
        "denominator_type": avg_info["denominator_type"],
        "calendar_days_in_month": avg_info["calendar_days_in_month"],
        "full_month_denominator_avg_paise": avg_info["full_month_denominator_avg_paise"],
        "full_month_denominator_avg_inr_formatted": format_inr(
            int(avg_info["full_month_denominator_avg_paise"])
        ),
    }


@mcp.tool(
    name="detect_unusual_transactions",
    description="Detect statistically unusual expenses, category spikes, recurring price changes, and potential duplicates using robust median/MAD and IQR baselines. Never labels findings as confirmed fraud.",
    annotations=READ_ANNOTATIONS,
)
async def detect_unusual_transactions(
    lookback_days: Annotated[int, Field(description="Integer lookback window in days (7..730), default 180.")] = 180,
    month: Annotated[str | None, Field(description="Optional YYYY-MM month filter.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    if lookback_days < 7 or lookback_days > 730:
        raise ServerApplicationError("INVALID_LOOKBACK", "lookback_days must be between 7 and 730.")

    today_ist = current_ist_date()
    start_d = today_ist - timedelta(days=lookback_days)
    end_excl = today_ist + timedelta(days=1)

    target_month_str: str | None = None
    if month is not None:
        target_month_str, y, m = _parse_month(month)
        m_start, _ = calendar_month_bounds(y, m)
        if m_start < start_d:
            start_d = m_start - timedelta(days=180)

    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        rows = (
            db.execute(
                select(Transaction)
                .options(joinedload(Transaction.category))
                .where(
                    Transaction.user_id == user_uuid,
                    Transaction.occurred_on >= start_d,
                    Transaction.occurred_on < end_excl,
                )
                .order_by(Transaction.occurred_on.asc())
            )
            .scalars()
            .all()
        )
        ack_rows = (
            db.execute(
                select(UnusualSpendingAcknowledgement).where(
                    UnusualSpendingAcknowledgement.user_id == user_uuid
                )
            )
            .scalars()
            .all()
        )
        tx_dicts = [
            {
                "id": str(r.id),
                "tx_type": r.tx_type,
                "amount_paise": int(r.amount_paise),
                "occurred_on": r.occurred_on.isoformat(),
                "category_slug": r.category.slug,
                "category_name": r.category.name,
                "merchant": r.merchant,
            }
            for r in rows
        ]
        ack_map = {a.finding_key: {"status": a.status, "notes": a.notes} for a in ack_rows}
    res = detect_unusual_spending_advanced(
        tx_dicts, month=target_month_str, acknowledgements=ack_map, as_of_date=today_ist
    )
    flagged = res["flagged_transactions"]
    return {
        "month_filter": target_month_str,
        "lookback_days": lookback_days,
        "evaluated_expense_count": res["evaluated_count"],
        "insufficient_history_count": res["insufficient_history_count"],
        "method": res["method"],
        "sufficient_history": res["sufficient_history"],
        "notice": res["notice"],
        "flagged_count": len(flagged),
        "flagged_transactions": flagged,
    }


@mcp.tool(
    name="detect_recurring_expenses",
    description="Detect recurring bills, rent, utilities, and subscriptions from historical transactions. Strictly read-only estimates.",
    annotations=READ_ANNOTATIONS,
)
async def detect_recurring_expenses(
    lookback_days: Annotated[int, Field(description="Lookback window in days (30..730), default 365.")] = 365,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    if lookback_days < 30 or lookback_days > 730:
        raise ServerApplicationError("INVALID_LOOKBACK", "lookback_days must be between 30 and 730.")
    today_ist = current_ist_date()
    start_d = today_ist - timedelta(days=lookback_days)
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        rows = (
            db.execute(
                select(Transaction)
                .options(joinedload(Transaction.category))
                .where(
                    Transaction.user_id == user_uuid,
                    Transaction.tx_type == "expense",
                    Transaction.occurred_on >= start_d,
                    Transaction.occurred_on <= today_ist,
                )
                .order_by(Transaction.occurred_on.asc())
            )
            .scalars()
            .all()
        )
        fb_rows = (
            db.execute(select(RecurringFeedback).where(RecurringFeedback.user_id == user_uuid))
            .scalars()
            .all()
        )
        tx_dicts = [
            {
                "tx_type": r.tx_type,
                "amount_paise": int(r.amount_paise),
                "occurred_on": r.occurred_on.isoformat(),
                "merchant": r.merchant,
                "category_slug": r.category.slug,
                "category_name": r.category.name,
            }
            for r in rows
        ]
        fb_map = {
            f.candidate_key: {
                "status": f.status,
                "override_category_slug": f.override_category_slug,
                "override_frequency": f.override_frequency,
            }
            for f in fb_rows
        }
    return _detect_recurring_core(tx_dicts, as_of_date=today_ist, feedback_map=fb_map)


@mcp.tool(
    name="get_subscription_summary",
    description="Summarize detected digital subscriptions and estimated monthly equivalent cost. Strictly read-only estimates.",
    annotations=READ_ANNOTATIONS,
)
async def get_subscription_summary(
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    data = await detect_recurring_expenses(lookback_days=365, ctx=ctx)
    subs = [
        c
        for c in data["candidates"]
        if c["is_subscription"] and c.get("feedback_status") != "dismissed"
    ]
    monthly_total = sum(int(c["monthly_equivalent_paise"]) for c in subs)
    return {
        "subscription_count": len(subs),
        "estimated_monthly_total_paise": monthly_total,
        "estimated_monthly_total_inr_formatted": format_inr(monthly_total),
        "subscriptions": subs,
        "notice": data["notice"],
    }


@mcp.tool(
    name="get_upcoming_recurring_payments",
    description="Estimate upcoming recurring payments due within the next N days based on historical cadence.",
    annotations=READ_ANNOTATIONS,
)
async def get_upcoming_recurring_payments(
    days_ahead: Annotated[int, Field(description="Days ahead to forecast (7..120), default 30.")] = 30,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    _ = claims
    if days_ahead < 7 or days_ahead > 120:
        raise ServerApplicationError("INVALID_DAYS", "days_ahead must be between 7 and 120.")
    today_ist = current_ist_date()
    horizon = today_ist + timedelta(days=days_ahead)
    data = await detect_recurring_expenses(lookback_days=365, ctx=ctx)
    upcoming = []
    for c in data["candidates"]:
        if c.get("feedback_status") == "dismissed":
            continue
        try:
            est_dt = date.fromisoformat(str(c["estimated_next_date"]))
        except ValueError:
            continue
        if today_ist <= est_dt <= horizon:
            upcoming.append(c)
    upcoming.sort(key=lambda c: c["estimated_next_date"])
    total_est = sum(int(c["typical_amount_paise"]) for c in upcoming)
    return {
        "days_ahead": days_ahead,
        "as_of_date": today_ist.isoformat(),
        "upcoming_count": len(upcoming),
        "estimated_total_paise": total_est,
        "estimated_total_inr_formatted": format_inr(total_est),
        "upcoming": upcoming,
        "notice": "All upcoming payment dates and amounts are historical estimates only.",
    }


@mcp.tool(
    name="get_category_trends",
    description="Return month-by-month net expense totals per category over the last N calendar months.",
    annotations=READ_ANNOTATIONS,
)
async def get_category_trends(
    months: Annotated[int, Field(description="Number of calendar months (2..12), default 6.")] = 6,
    category_slug: str | None = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    n_months = min(max(months, 2), 12)
    today_ist = current_ist_date()
    month_list: list[str] = []
    y, m = today_ist.year, today_ist.month
    for _ in range(n_months):
        month_list.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    month_list.reverse()

    start_d, _ = calendar_month_bounds(*_parse_month(month_list[0])[1:])
    _, end_excl = calendar_month_bounds(*_parse_month(month_list[-1])[1:])
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        records = _load_records(db, user_uuid, start_d, end_excl)

    target_cat = category_slug.strip().lower() if category_slug else None
    trends: list[dict[str, Any]] = []
    for m_str in month_list:
        ms, me = calendar_month_bounds(*_parse_month(m_str)[1:])
        m_recs = [
            r
            for r in records
            if ms <= r.occurred_on < me and (target_cat is None or r.category_slug == target_cat)
        ]
        cats = compute_category_totals(m_recs)
        trends.append(
            {
                "month": m_str,
                "net_expense_paise": sum(c.net_expense_paise for c in cats),
                "net_expense_inr_formatted": format_inr(sum(c.net_expense_paise for c in cats)),
                "categories": [_category_dict(c) for c in cats],
            }
        )
    return {"months": n_months, "category_filter": target_cat, "trends": trends}


@mcp.tool(
    name="get_overview_metrics",
    description="Return lifetime recorded balance (sum of all recorded transactions, clearly NOT a verified bank balance), available data months, and deterministic multi-month income/expense/refund/savings trends.",
    annotations=READ_ANNOTATIONS,
)
async def get_overview_metrics(
    month: Annotated[str | None, Field(description="Optional focal month in YYYY-MM format.")] = None,
    months_back: Annotated[int, Field(description="Number of recent months to return (1..24).")] = 6,
    start_date: Annotated[str | None, Field(description="Optional custom start date YYYY-MM-DD.")] = None,
    end_date: Annotated[str | None, Field(description="Optional custom end date YYYY-MM-DD.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    if months_back < 1 or months_back > 24:
        raise ServerApplicationError("INVALID_MONTHS", "months_back must be between 1 and 24.")

    focal_str, focal_y, focal_m = _parse_month(month)
    user_uuid = uuid.UUID(claims.user_id)

    with open_server_transaction(claims.user_id) as db:
        all_records = _load_records(db, user_uuid)

    # Lifetime recorded balance (deterministic integer paise across ALL recorded entries)
    lifetime_sum = calculate_financial_summary(all_records)
    available_months = sorted(
        {f"{r.occurred_on.year:04d}-{r.occurred_on.month:02d}" for r in all_records}
    )

    # Determine trend window strictly from backed calendar months (no fabricated history)
    if start_date and end_date:
        try:
            s_d = parse_iso_date(start_date)
            e_d = parse_iso_date(end_date)
            range_start, range_excl = date_range_inclusive_to_exclusive(s_d, e_d)
        except ValueError as exc:
            raise ServerApplicationError("INVALID_DATE_RANGE", str(exc)) from exc
        window_months = sorted(
            {
                f"{r.occurred_on.year:04d}-{r.occurred_on.month:02d}"
                for r in all_records
                if range_start <= r.occurred_on < range_excl
            }
        )
    else:
        # Build consecutive months ending at focal_str, keeping only months within data range (or focal month itself)
        all_window: list[str] = []
        cy, cm = focal_y, focal_m
        for _ in range(months_back):
            all_window.append(f"{cy:04d}-{cm:02d}")
            cy, cm = (cy - 1, 12) if cm == 1 else (cy, cm - 1)
        all_window.reverse()
        avail_set = set(available_months)
        window_months = [m_s for m_s in all_window if m_s in avail_set]
        if not window_months and all_records:
            window_months = available_months[-months_back:]

    monthly_series: list[dict[str, Any]] = []
    for m_str in window_months:
        _, my, mm = _parse_month(m_str)
        ms, me = calendar_month_bounds(my, mm)
        m_recs = [r for r in all_records if ms <= r.occurred_on < me]
        msum = calculate_financial_summary(m_recs)
        monthly_series.append(
            {
                "month": m_str,
                "total_income_paise": msum.total_income_paise,
                "total_income_inr_formatted": format_inr(msum.total_income_paise),
                "gross_expense_paise": msum.gross_expense_paise,
                "gross_expense_inr_formatted": format_inr(msum.gross_expense_paise),
                "total_refund_paise": msum.total_refund_paise,
                "total_refund_inr_formatted": format_inr(msum.total_refund_paise),
                "net_expense_paise": msum.net_expense_paise,
                "net_expense_inr_formatted": format_inr(msum.net_expense_paise),
                "net_savings_paise": msum.net_balance_paise,
                "net_savings_inr_formatted": format_inr(msum.net_balance_paise),
                "savings_rate_pct": f"{msum.savings_rate_pct:.2f}"
                if msum.savings_rate_pct is not None
                else None,
                "transaction_count": msum.transaction_count,
            }
        )

    return {
        "currency": "INR",
        "timezone": "Asia/Kolkata",
        "focal_month": focal_str,
        "lifetime_recorded_balance_paise": lifetime_sum.net_balance_paise,
        "lifetime_recorded_balance_inr_formatted": format_inr(lifetime_sum.net_balance_paise),
        "lifetime_income_paise": lifetime_sum.total_income_paise,
        "lifetime_income_inr_formatted": format_inr(lifetime_sum.total_income_paise),
        "lifetime_net_expense_paise": lifetime_sum.net_expense_paise,
        "lifetime_net_expense_inr_formatted": format_inr(lifetime_sum.net_expense_paise),
        "lifetime_transaction_count": lifetime_sum.transaction_count,
        "recorded_balance_note": "Sum of recorded transactions only; not a verified bank account balance.",
        "available_months": available_months,
        "monthly_series": monthly_series,
    }


@mcp.tool(
    name="get_daily_spending",
    description="Return deterministic daily income, gross expenses, refunds, net expenses, and transaction count for a month or custom date range.",
    annotations=READ_ANNOTATIONS,
)
async def get_daily_spending(
    month: Annotated[str | None, Field(description="Optional month in YYYY-MM format.")] = None,
    start_date: Annotated[str | None, Field(description="Optional custom start date YYYY-MM-DD.")] = None,
    end_date: Annotated[str | None, Field(description="Optional custom end date YYYY-MM-DD.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    if start_date and end_date:
        try:
            s_d = parse_iso_date(start_date)
            e_d = parse_iso_date(end_date)
            range_start, range_excl = date_range_inclusive_to_exclusive(s_d, e_d)
        except ValueError as exc:
            raise ServerApplicationError("INVALID_DATE_RANGE", str(exc)) from exc
        if (range_excl - range_start).days > 366:
            raise ServerApplicationError("INVALID_DATE_RANGE", "Date range for daily breakdown cannot exceed 366 days.")
        period_label = f"{s_d.isoformat()}..{e_d.isoformat()}"
    else:
        month_str, year, mon = _parse_month(month)
        range_start, range_excl = calendar_month_bounds(year, mon)
        period_label = month_str

    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        records = _load_records(db, user_uuid, range_start, range_excl)

    by_day: dict[date, list[TransactionRecord]] = {}
    for r in records:
        by_day.setdefault(r.occurred_on, []).append(r)

    days: list[dict[str, Any]] = []
    cur = range_start
    while cur < range_excl:
        recs = by_day.get(cur, [])
        dsum = calculate_financial_summary(recs)
        days.append(
            {
                "date": cur.isoformat(),
                "day": cur.day,
                "income_paise": dsum.total_income_paise,
                "gross_expense_paise": dsum.gross_expense_paise,
                "refund_paise": dsum.total_refund_paise,
                "net_expense_paise": dsum.net_expense_paise,
                "net_expense_inr_formatted": format_inr(dsum.net_expense_paise),
                "transaction_count": dsum.transaction_count,
            }
        )
        cur += timedelta(days=1)

    return {
        "period": period_label,
        "currency": "INR",
        "total_net_expense_paise": sum(d["net_expense_paise"] for d in days),
        "days": days,
    }


@mcp.tool(
    name="get_merchant_rankings",
    description="Return top N merchants ranked by deterministic net INR spending for a month or custom date range.",
    annotations=READ_ANNOTATIONS,
)
async def get_merchant_rankings(
    limit: Annotated[int, Field(description="Max merchants to return (1..25).")] = 10,
    month: Annotated[str | None, Field(description="Optional month in YYYY-MM format.")] = None,
    start_date: Annotated[str | None, Field(description="Optional custom start date YYYY-MM-DD.")] = None,
    end_date: Annotated[str | None, Field(description="Optional custom end date YYYY-MM-DD.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    from decimal import Decimal

    claims = authenticate_server_context(SERVER_NAME)
    if limit < 1 or limit > 25:
        raise ServerApplicationError("INVALID_LIMIT", "limit must be between 1 and 25.")

    if start_date and end_date:
        try:
            s_d = parse_iso_date(start_date)
            e_d = parse_iso_date(end_date)
            range_start, range_excl = date_range_inclusive_to_exclusive(s_d, e_d)
        except ValueError as exc:
            raise ServerApplicationError("INVALID_DATE_RANGE", str(exc)) from exc
        period_label = f"{s_d.isoformat()}..{e_d.isoformat()}"
    else:
        month_str, year, mon = _parse_month(month)
        range_start, range_excl = calendar_month_bounds(year, mon)
        period_label = month_str

    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        records = _load_records(db, user_uuid, range_start, range_excl)

    groups: dict[str, dict[str, Any]] = {}
    total_net_paise = 0
    for r in records:
        if r.tx_type not in ("expense", "refund"):
            continue
        label = (r.merchant or "").strip() or r.category_name or "Unspecified"
        key = label.lower()
        entry = groups.setdefault(
            key,
            {
                "merchant": label,
                "category_name": r.category_name,
                "gross_expense_paise": 0,
                "refund_paise": 0,
                "transaction_count": 0,
            },
        )
        if r.tx_type == "expense":
            entry["gross_expense_paise"] += r.amount_paise
        else:
            entry["refund_paise"] += r.amount_paise
        entry["transaction_count"] += 1

    ranked = []
    for entry in groups.values():
        net_p = entry["gross_expense_paise"] - entry["refund_paise"]
        if net_p <= 0 and entry["gross_expense_paise"] <= 0:
            continue
        total_net_paise += max(net_p, 0)
        ranked.append({**entry, "net_expense_paise": net_p})

    ranked.sort(key=lambda x: (-x["net_expense_paise"], x["merchant"].lower()))
    out = []
    for item in ranked[:limit]:
        share = (
            f"{(Decimal(max(item['net_expense_paise'], 0)) * Decimal('100') / Decimal(total_net_paise)):.2f}"
            if total_net_paise > 0
            else "0.00"
        )
        out.append(
            {
                **item,
                "net_expense_inr_formatted": format_inr(item["net_expense_paise"]),
                "share_pct": share,
            }
        )
    return {
        "period": period_label,
        "currency": "INR",
        "total_merchants": len(ranked),
        "merchants": out,
    }


@mcp.resource(
    "finance://analytics/recurring",
    name="recurring_expenses_summary",
    title="Recurring Expenses & Subscriptions",
    description="Deterministic estimated recurring expense and subscription candidates for the authenticated user.",
    mime_type="application/json",
)
async def recurring_expenses_resource() -> str:
    data = await detect_recurring_expenses(lookback_days=365)
    return json.dumps(data, indent=2)


@mcp.tool(
    name="generate_monthly_report",
    description="Generate a comprehensive deterministic monthly financial report for a YYYY-MM month combining income, gross/net expenses, refunds, categories, budgets, and unusual expenses.",
    annotations=READ_ANNOTATIONS,
)
async def generate_monthly_report(
    month: Annotated[str | None, Field(description="Optional month in YYYY-MM format, e.g. '2026-12'. Defaults to current month.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    month_str, year, mon = _parse_month(month)
    start_d, end_excl = calendar_month_bounds(year, mon)
    lookback_start = start_d - timedelta(days=180)
    user_uuid = uuid.UUID(claims.user_id)

    with open_server_transaction(claims.user_id) as db:
        month_records = _load_records(db, user_uuid, start_d, end_excl)
        history_rows = (
            db.execute(
                select(Transaction)
                .options(joinedload(Transaction.category))
                .where(
                    Transaction.user_id == user_uuid,
                    Transaction.occurred_on >= lookback_start,
                    Transaction.occurred_on < end_excl,
                )
                .order_by(Transaction.occurred_on.asc())
            )
            .scalars()
            .all()
        )
        ack_rows = (
            db.execute(
                select(UnusualSpendingAcknowledgement).where(
                    UnusualSpendingAcknowledgement.user_id == user_uuid
                )
            )
            .scalars()
            .all()
        )
        budgets = (
            db.execute(
                select(MonthlyBudget)
                .options(joinedload(MonthlyBudget.category))
                .where(MonthlyBudget.user_id == user_uuid, MonthlyBudget.month == month_str)
            )
            .scalars()
            .all()
        )
        tx_dicts = [
            {
                "id": str(r.id),
                "tx_type": r.tx_type,
                "amount_paise": int(r.amount_paise),
                "occurred_on": r.occurred_on.isoformat(),
                "category_slug": r.category.slug,
                "category_name": r.category.name,
                "merchant": r.merchant,
            }
            for r in history_rows
        ]
        ack_map = {a.finding_key: {"status": a.status, "notes": a.notes} for a in ack_rows}

    summary = calculate_financial_summary(month_records)
    categories = compute_category_totals(month_records)
    cat_map = {c.category_slug: c for c in categories}

    today_ist = current_ist_date()
    avg_info = calculate_average_daily_spending(
        summary.net_expense_paise, year, mon, as_of_date=today_ist
    )

    budget_comparisons = []
    for b in budgets:
        cat_stat = cat_map.get(b.category.slug)
        gross = cat_stat.gross_expense_paise if cat_stat else 0
        refund = cat_stat.refund_paise if cat_stat else 0
        status_res = calculate_budget_status(
            category_slug=b.category.slug,
            category_name=b.category.name,
            month=b.month,
            budget_paise=int(b.limit_paise),
            gross_spent_paise=gross,
            refund_paise=refund,
        )
        budget_comparisons.append(
            {
                "category_slug": status_res.category_slug,
                "category_name": status_res.category_name,
                "limit_paise": status_res.budget_paise,
                "limit_inr_formatted": format_inr(status_res.budget_paise),
                "net_spent_paise": status_res.net_spent_paise,
                "net_spent_inr_formatted": format_inr(status_res.net_spent_paise),
                "remaining_paise": status_res.remaining_paise,
                "remaining_inr_formatted": format_inr(status_res.remaining_paise),
                "utilization_pct": f"{status_res.utilization_pct:.2f}",
                "status": status_res.status,
            }
        )
    budget_comparisons.sort(key=lambda x: (-float(x["utilization_pct"]), x["category_slug"]))

    adv_unusual = detect_unusual_spending_advanced(
        tx_dicts, month=month_str, acknowledgements=ack_map, as_of_date=today_ist
    )

    return {
        "month": month_str,
        "currency": "INR",
        "timezone": "Asia/Kolkata",
        "summary": {
            "total_income_paise": summary.total_income_paise,
            "total_income_inr_formatted": format_inr(summary.total_income_paise),
            "gross_expense_paise": summary.gross_expense_paise,
            "gross_expense_inr_formatted": format_inr(summary.gross_expense_paise),
            "total_refund_paise": summary.total_refund_paise,
            "total_refund_inr_formatted": format_inr(summary.total_refund_paise),
            "net_expense_paise": summary.net_expense_paise,
            "net_expense_inr_formatted": format_inr(summary.net_expense_paise),
            "net_balance_paise": summary.net_balance_paise,
            "net_balance_inr_formatted": format_inr(summary.net_balance_paise),
            "savings_rate_pct": f"{summary.savings_rate_pct:.2f}"
            if summary.savings_rate_pct is not None
            else None,
            "transaction_count": summary.transaction_count,
            "average_daily_paise": avg_info["average_daily_paise"],
            "average_daily_inr_formatted": format_inr(int(avg_info["average_daily_paise"])),
            "average_denominator_days": avg_info["denominator_days"],
            "average_denominator_type": avg_info["denominator_type"],
        },
        "categories": [_category_dict(c) for c in categories],
        "budget_comparisons": budget_comparisons,
        "unusual_expenses": {
            "method": adv_unusual["method"],
            "sufficient_history": adv_unusual["sufficient_history"],
            "evaluated_expense_count": adv_unusual["evaluated_count"],
            "insufficient_history_count": adv_unusual["insufficient_history_count"],
            "transaction_findings_count": adv_unusual["transaction_findings_count"],
            "monthly_findings_count": adv_unusual["monthly_findings_count"],
            "flagged_count": len(adv_unusual["flagged_transactions"]),
            "notice": adv_unusual["notice"],
            "items": adv_unusual["flagged_transactions"],
        },
    }


@mcp.resource(
    "finance://reports/monthly-summary",
    name="monthly_summary_report",
    title="Current Month Financial Report",
    description="Consolidated deterministic financial report for the authenticated user's current month.",
    mime_type="application/json",
)
async def monthly_summary_resource() -> str:
    report = await generate_monthly_report(month=None)
    return json.dumps(report, indent=2)


@mcp.prompt(
    name="monthly_expense_analysis",
    title="Monthly Expense Analysis",
    description="Prompt template grounded in verified monthly expense and category data.",
)
async def monthly_expense_analysis_prompt(month: str | None = None) -> str:
    data = await get_monthly_expenses(month=month)
    return (
        "Analyze the user's monthly INR expenses using strictly the verified figures below.\n"
        "Report gross expenses, refunds, net expenses, top categories, and savings.\n\n"
        f"VERIFIED_MONTHLY_EXPENSES:\n{json.dumps(data, indent=2)}"
    )


@mcp.prompt(
    name="spending_pattern_analysis",
    title="Spending Pattern Analysis",
    description="Prompt template grounded in top categories, daily averages, and statistical outliers.",
)
async def spending_pattern_analysis_prompt(month: str | None = None) -> str:
    avg = await calculate_average_spending(month=month)
    outliers = await detect_unusual_transactions(month=month)
    return (
        "Summarize the user's spending pace and notable statistical outliers.\n"
        "Never describe statistical outliers as confirmed fraud.\n\n"
        f"VERIFIED_AVERAGE_SPENDING:\n{json.dumps(avg, indent=2)}\n\n"
        f"VERIFIED_OUTLIERS:\n{json.dumps(outliers, indent=2)}"
    )


@mcp.prompt(
    name="financial_summary",
    title="Comprehensive Financial Summary",
    description="Prompt template for a complete executive financial summary using verified monthly report data.",
)
async def financial_summary_prompt(month: str | None = None) -> str:
    report = await generate_monthly_report(month=month)
    return (
        "Produce a clear, concise personal finance summary using strictly the verified monthly report.\n\n"
        f"VERIFIED_MONTHLY_REPORT:\n{json.dumps(report, indent=2, ensure_ascii=False)}"
    )


def create_http_app(*, host: str = "127.0.0.1", port: int = 8103, path: str = "/mcp"):
    return build_streamable_http_app(
        mcp, server_name=SERVER_NAME, host=host, port=port, streamable_http_path=path
    )


def main() -> None:
    run_mcp_server(mcp, server_name=SERVER_NAME, default_port=8103, logger=logger)


if __name__ == "__main__":
    main()
