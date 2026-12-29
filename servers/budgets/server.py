# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Independent STDIO MCP Server 2 — Budget Management."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Annotated, Any

from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from database.models.finance import (
    BudgetAlert,
    BudgetAlertPreference,
    Category,
    MonthlyBudget,
    Transaction,
)
from database.models.identity import RecurringFeedback, UnusualSpendingAcknowledgement
from servers.common.auth import (
    authenticate_server_context,
    consume_confirmed_approval,
    extract_approval_metadata,
    record_idempotency_and_audit,
)
from servers.common.db import open_server_transaction
from servers.common.errors import ServerApplicationError
from servers.common.http_app import build_streamable_http_app, run_mcp_server
from servers.common.mcp_base import FinPilotMCPServer, configure_server_logger, safe_log_extra
from shared.finance.alerts import evaluate_budget_thresholds, serialize_alert_dict
from shared.finance.calculations import calculate_budget_status
from shared.finance.dates import calendar_month_bounds, current_ist_date, parse_month_string
from shared.finance.money import MoneyValidationError, format_inr, parse_inr_to_paise

SERVER_NAME = "budgets"
logger = configure_server_logger(SERVER_NAME)

mcp = FinPilotMCPServer(
    name="finpilot-budgets",
    title="FinPilot Budget Management Server",
    description="Manages monthly INR category budgets, utilization tracking, and overrun detection.",
    version="1.0.0",
)

READ_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
WRITE_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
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


def _parse_limit(limit_inr: str | int) -> int:
    try:
        return parse_inr_to_paise(limit_inr)
    except MoneyValidationError as exc:
        raise ServerApplicationError("INVALID_AMOUNT", str(exc)) from exc


def _resolve_expense_category(db: Any, user_uuid: uuid.UUID, category_slug: str) -> Category:
    slug = category_slug.strip().lower()
    cat = db.execute(
        select(Category)
        .where(
            Category.slug == slug,
            (Category.user_id == user_uuid) | (Category.user_id.is_(None)),
        )
        .order_by(Category.user_id.desc().nulls_last())
    ).scalar_one_or_none()
    if cat is None:
        raise ServerApplicationError("INVALID_CATEGORY", f"Unknown category {category_slug!r}.")
    if cat.kind == "income":
        raise ServerApplicationError(
            "CATEGORY_TYPE_MISMATCH", f"Budgets apply to expense categories, not {cat.slug!r}."
        )
    return cat


def _category_spending_for_month(
    db: Any, user_uuid: uuid.UUID, year: int, mon: int
) -> dict[uuid.UUID, tuple[int, int]]:
    """Return {category_id: (gross_expense_paise, refund_paise)} for the month."""
    start_d, end_excl = calendar_month_bounds(year, mon)
    rows = db.execute(
        select(
            Transaction.category_id,
            Transaction.tx_type,
            func.coalesce(func.sum(Transaction.amount_paise), 0),
        )
        .where(
            Transaction.user_id == user_uuid,
            Transaction.occurred_on >= start_d,
            Transaction.occurred_on < end_excl,
            Transaction.tx_type.in_(["expense", "refund"]),
        )
        .group_by(Transaction.category_id, Transaction.tx_type)
    ).all()

    totals: dict[uuid.UUID, list[int]] = {}
    for cat_id, tx_type, total in rows:
        bucket = totals.setdefault(cat_id, [0, 0])
        if tx_type == "expense":
            bucket[0] += int(total)
        else:
            bucket[1] += int(total)
    return {k: (v[0], v[1]) for k, v in totals.items()}


def _budget_dto_dict(
    budget: MonthlyBudget, gross_spent_paise: int, refund_paise: int
) -> dict[str, Any]:
    calc = calculate_budget_status(
        category_slug=budget.category.slug,
        category_name=budget.category.name,
        month=budget.month,
        budget_paise=int(budget.limit_paise),
        gross_spent_paise=gross_spent_paise,
        refund_paise=refund_paise,
    )
    available_allowance_paise = max(0, calc.remaining_paise)
    overspent_paise = max(0, -calc.remaining_paise)
    return {
        "id": str(budget.id),
        "month": calc.month,
        "category_slug": calc.category_slug,
        "category_name": calc.category_name,
        "limit_paise": calc.budget_paise,
        "limit_inr_formatted": format_inr(calc.budget_paise),
        "gross_spent_paise": calc.gross_spent_paise,
        "gross_spent_inr_formatted": format_inr(calc.gross_spent_paise),
        "refund_paise": calc.refund_paise,
        "refund_inr_formatted": format_inr(calc.refund_paise),
        "net_spent_paise": calc.net_spent_paise,
        "net_spent_inr_formatted": format_inr(calc.net_spent_paise),
        "remaining_paise": calc.remaining_paise,
        "remaining_inr_formatted": format_inr(calc.remaining_paise),
        "signed_remaining_paise": calc.remaining_paise,
        "signed_remaining_inr_formatted": format_inr(calc.remaining_paise),
        "available_allowance_paise": available_allowance_paise,
        "available_allowance_inr_formatted": format_inr(available_allowance_paise),
        "overspent_paise": overspent_paise,
        "overspent_inr_formatted": format_inr(overspent_paise),
        "is_at_exact_limit": calc.remaining_paise == 0,
        "utilization_pct": f"{calc.utilization_pct:.2f}" if calc.utilization_pct is not None else "0.00",
        "status": calc.status,
        "notes": budget.notes,
        "version": int(budget.version),
    }


async def _notify_budgets_updated(ctx: Context[Any, Any] | None) -> None:
    if ctx is None:
        return
    try:
        if ctx.protocol_version == "2026-07-28":
            await ctx.notify_resource_updated("finance://budgets/current-month")
        else:
            await ctx.session.send_resource_updated("finance://budgets/current-month")
    except Exception as exc:  # pragma: no cover
        logger.warning("Failed to send budget resource update notification: %s", exc)


@mcp.tool(
    name="create_budget",
    description="Create a monthly INR budget for a category. Fails if a budget already exists for that user, month, and category. Requires confirmed human approval.",
    annotations=WRITE_ANNOTATIONS,
)
async def create_budget(
    category_slug: Annotated[str, Field(description="Expense category slug (e.g. 'food', 'groceries', 'travel').")],
    limit_inr: Annotated[str | int, Field(description="Monthly INR rupees limit (NOT paise), e.g. '10000'.")],
    month: Annotated[str | None, Field(description="Target month in YYYY-MM format, e.g. '2026-12'. Defaults to current month if omitted.")] = None,
    notes: Annotated[str, Field(description="Optional notes.")] = "",
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    approval_id, idempotency_key = extract_approval_metadata(ctx)

    month_str, year, mon = _parse_month(month)
    limit_paise = _parse_limit(limit_inr)
    canonical_params = {
        "month": month_str,
        "category_slug": category_slug.strip().lower(),
        "limit_paise": limit_paise,
        "notes": notes.strip()[:300],
    }

    with open_server_transaction(claims.user_id) as db:
        approval, cached = consume_confirmed_approval(
            db,
            claims=claims,
            server_name=SERVER_NAME,
            tool_name="create_budget",
            canonical_params=canonical_params,
            approval_id_str=approval_id,
            idempotency_key=idempotency_key,
        )
        if cached is not None:
            return cached
        assert approval is not None

        user_uuid = uuid.UUID(claims.user_id)
        cat = _resolve_expense_category(db, user_uuid, canonical_params["category_slug"])

        existing = db.execute(
            select(MonthlyBudget).where(
                MonthlyBudget.user_id == user_uuid,
                MonthlyBudget.month == month_str,
                MonthlyBudget.category_id == cat.id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ServerApplicationError(
                "DUPLICATE_BUDGET",
                f"A budget for {cat.name} in {month_str} already exists; use update_budget instead.",
            )

        budget = MonthlyBudget(
            user_id=user_uuid,
            category_id=cat.id,
            month=month_str,
            limit_paise=limit_paise,
            currency="INR",
            notes=canonical_params["notes"],
            version=1,
        )
        db.add(budget)
        try:
            db.flush()
        except IntegrityError as exc:
            raise ServerApplicationError(
                "DUPLICATE_BUDGET",
                f"A budget for {cat.name} in {month_str} already exists.",
            ) from exc
        db.refresh(budget)
        budget.category = cat
        _sync_budget_alerts_for_month(db, user_uuid, month_str)

        spending = _category_spending_for_month(db, user_uuid, year, mon)
        gross_spent, refund = spending.get(cat.id, (0, 0))
        response_payload = {
            "status": "created",
            "budget": _budget_dto_dict(budget, gross_spent, refund),
        }
        record_idempotency_and_audit(
            db,
            claims=claims,
            approval=approval,
            idempotency_key=idempotency_key,
            server_name=SERVER_NAME,
            tool_name="create_budget",
            canonical_params=canonical_params,
            response_payload=response_payload,
            resource_type="monthly_budget",
            resource_id=str(budget.id),
        )

    await _notify_budgets_updated(ctx)
    logger.info("create_budget succeeded %s", safe_log_extra({"month": month_str, "cat": cat.slug}))
    return response_payload


@mcp.tool(
    name="update_budget",
    description="Update an existing monthly category budget limit or notes. Requires confirmed human approval and matching version.",
    annotations=WRITE_ANNOTATIONS,
)
async def update_budget(
    budget_id: Annotated[str, Field(description="UUID of the monthly budget.")],
    expected_version: Annotated[int, Field(description="Current integer version of the budget.")],
    limit_inr: Annotated[str | int | None, Field(description="Optional monthly INR RUPEE budget limit (NEVER paise), e.g. '12000'.")] = None,
    notes: Annotated[str | None, Field(description="Optional budget notes.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    approval_id, idempotency_key = extract_approval_metadata(ctx)

    try:
        budget_uuid = uuid.UUID(budget_id)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_ID", "Invalid budget_id UUID.") from exc

    parsed_limit = _parse_limit(limit_inr) if limit_inr is not None else None
    canonical_params: dict[str, Any] = {
        "budget_id": str(budget_uuid),
        "expected_version": expected_version,
    }
    if parsed_limit is not None:
        canonical_params["limit_paise"] = parsed_limit
    if notes is not None:
        canonical_params["notes"] = notes.strip()[:300]

    with open_server_transaction(claims.user_id) as db:
        user_uuid = uuid.UUID(claims.user_id)
        budget = db.execute(
            select(MonthlyBudget)
            .where(MonthlyBudget.id == budget_uuid, MonthlyBudget.user_id == user_uuid)
            .with_for_update()
        ).scalar_one_or_none()

        approval, cached = consume_confirmed_approval(
            db,
            claims=claims,
            server_name=SERVER_NAME,
            tool_name="update_budget",
            canonical_params=canonical_params,
            approval_id_str=approval_id,
            idempotency_key=idempotency_key,
            target_record_id=budget_uuid,
            target_version=budget.version if budget is not None else None,
        )
        if cached is not None:
            return cached
        assert approval is not None

        if budget is None:
            raise ServerApplicationError("NOT_FOUND", "Budget not found for current user.")
        if budget.version != expected_version:
            raise ServerApplicationError(
                "STALE_RECORD_VERSION",
                f"Expected version {expected_version}, current version is {budget.version}.",
            )

        if parsed_limit is not None:
            budget.limit_paise = parsed_limit
        if notes is not None:
            budget.notes = canonical_params["notes"]
        budget.category = db.get(Category, budget.category_id)  # type: ignore[assignment]
        budget.version += 1
        db.flush()
        db.refresh(budget)
        _sync_budget_alerts_for_month(db, user_uuid, budget.month)

        _, year, mon = _parse_month(budget.month)
        spending = _category_spending_for_month(db, user_uuid, year, mon)
        gross_spent, refund = spending.get(budget.category_id, (0, 0))
        response_payload = {
            "status": "updated",
            "budget": _budget_dto_dict(budget, gross_spent, refund),
        }
        record_idempotency_and_audit(
            db,
            claims=claims,
            approval=approval,
            idempotency_key=idempotency_key,
            server_name=SERVER_NAME,
            tool_name="update_budget",
            canonical_params=canonical_params,
            response_payload=response_payload,
            resource_type="monthly_budget",
            resource_id=str(budget.id),
        )

    await _notify_budgets_updated(ctx)
    return response_payload


@mcp.tool(
    name="get_budget",
    description="Get the monthly budget and current spending for a specific category and YYYY-MM month.",
    annotations=READ_ANNOTATIONS,
)
async def get_budget(
    category_slug: Annotated[str, Field(description="Expense category slug (e.g. 'food', 'groceries').")],
    month: Annotated[str | None, Field(description="Month in YYYY-MM format, e.g. '2026-12'.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    month_str, year, mon = _parse_month(month)
    user_uuid = uuid.UUID(claims.user_id)

    with open_server_transaction(claims.user_id) as db:
        cat = _resolve_expense_category(db, user_uuid, category_slug)
        budget = db.execute(
            select(MonthlyBudget)
            .options(joinedload(MonthlyBudget.category))
            .where(
                MonthlyBudget.user_id == user_uuid,
                MonthlyBudget.month == month_str,
                MonthlyBudget.category_id == cat.id,
            )
        ).scalar_one_or_none()
        spending = _category_spending_for_month(db, user_uuid, year, mon)
        gross_spent, refund = spending.get(cat.id, (0, 0))

    if budget is None:
        return {
            "exists": False,
            "month": month_str,
            "category_slug": cat.slug,
            "category_name": cat.name,
            "gross_spent_paise": gross_spent,
            "refund_paise": refund,
            "net_spent_paise": gross_spent - refund,
            "net_spent_inr_formatted": format_inr(gross_spent - refund),
            "message": f"No budget configured for {cat.name} in {month_str}.",
        }

    return {"exists": True, "budget": _budget_dto_dict(budget, gross_spent, refund)}


@mcp.tool(
    name="get_remaining_budget",
    description="Calculate remaining INR budget and utilization percentage for a category and YYYY-MM month.",
    annotations=READ_ANNOTATIONS,
)
async def get_remaining_budget(
    category_slug: Annotated[str, Field(description="Expense category slug (e.g. 'food', 'groceries').")],
    month: Annotated[str | None, Field(description="Month in YYYY-MM format, e.g. '2026-12'.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    return await get_budget(category_slug=category_slug, month=month, ctx=ctx)


@mcp.tool(
    name="check_budget_status",
    description="Check monthly budget limits (over_budget/under_budget). Only for budget checks, not top spending rankings.",
    annotations=READ_ANNOTATIONS,
)
async def check_budget_status(
    month: Annotated[str | None, Field(description="Month in YYYY-MM format, e.g. '2026-12'.")] = None,
    category_slug: Annotated[str | None, Field(description="Optional expense category slug, e.g. 'food'.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    month_str, year, mon = _parse_month(month)
    user_uuid = uuid.UUID(claims.user_id)

    if category_slug is not None:
        return await get_budget(category_slug=category_slug, month=month_str, ctx=ctx)

    with open_server_transaction(claims.user_id) as db:
        budgets = (
            db.execute(
                select(MonthlyBudget)
                .options(joinedload(MonthlyBudget.category))
                .where(MonthlyBudget.user_id == user_uuid, MonthlyBudget.month == month_str)
                .order_by(MonthlyBudget.month.desc())
            )
            .scalars()
            .all()
        )
        spending = _category_spending_for_month(db, user_uuid, year, mon)

    items = [
        _budget_dto_dict(b, *spending.get(b.category_id, (0, 0)))
        for b in budgets
    ]
    items.sort(key=lambda b: (-float(b["utilization_pct"]), b["category_slug"]))
    over_budget = [b for b in items if b["status"] == "over_budget"]
    near_limit = [b for b in items if b["status"] == "near_limit"]
    return {
        "month": month_str,
        "budget_count": len(items),
        "over_budget_count": len(over_budget),
        "near_limit_count": len(near_limit),
        "budgets": items,
    }


@mcp.tool(
    name="get_budget_summary",
    description="Return a full monthly budget summary for a YYYY-MM month including total budgeted limit, total spent, remaining, and unbudgeted categories.",
    annotations=READ_ANNOTATIONS,
)
async def get_budget_summary(
    month: Annotated[str | None, Field(description="Month in YYYY-MM format, e.g. '2026-12'.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    month_str, year, mon = _parse_month(month)
    user_uuid = uuid.UUID(claims.user_id)

    with open_server_transaction(claims.user_id) as db:
        budgets = (
            db.execute(
                select(MonthlyBudget)
                .options(joinedload(MonthlyBudget.category))
                .where(MonthlyBudget.user_id == user_uuid, MonthlyBudget.month == month_str)
            )
            .scalars()
            .all()
        )
        spending = _category_spending_for_month(db, user_uuid, year, mon)
        all_cats = {
            c.id: c
            for c in db.execute(
                select(Category).where((Category.user_id == user_uuid) | (Category.user_id.is_(None)))
            )
            .scalars()
            .all()
        }

    budgeted_cat_ids = {b.category_id for b in budgets}
    budget_items = [
        _budget_dto_dict(b, *spending.get(b.category_id, (0, 0)))
        for b in budgets
    ]
    budget_items.sort(key=lambda b: (-float(b["utilization_pct"]), b["category_slug"]))

    total_limit = sum(b["limit_paise"] for b in budget_items)
    total_budgeted_net_spent = sum(b["net_spent_paise"] for b in budget_items)
    total_remaining = total_limit - total_budgeted_net_spent

    unbudgeted = []
    for cat_id, (gross, refund) in spending.items():
        if cat_id not in budgeted_cat_ids and (gross - refund) != 0:
            cat = all_cats.get(cat_id)
            unbudgeted.append(
                {
                    "category_slug": cat.slug if cat else "unknown",
                    "category_name": cat.name if cat else "Unknown",
                    "net_spent_paise": gross - refund,
                    "net_spent_inr_formatted": format_inr(gross - refund),
                }
            )
    unbudgeted.sort(key=lambda x: -int(x["net_spent_paise"]))

    return {
        "month": month_str,
        "total_limit_paise": total_limit,
        "total_limit_inr_formatted": format_inr(total_limit),
        "total_budgeted_net_spent_paise": total_budgeted_net_spent,
        "total_budgeted_net_spent_inr_formatted": format_inr(total_budgeted_net_spent),
        "total_remaining_paise": total_remaining,
        "total_remaining_inr_formatted": format_inr(total_remaining),
        "budgets": budget_items,
        "unbudgeted_categories": unbudgeted,
    }


def _effective_alert_prefs(
    db: Any, user_uuid: uuid.UUID, category_id: uuid.UUID
) -> tuple[int, int, bool, bool]:
    """Return (warning_pct, limit_pct, overrun_enabled, enabled) preferring category override -> global -> defaults."""
    cat_pref = db.execute(
        select(BudgetAlertPreference).where(
            BudgetAlertPreference.user_id == user_uuid,
            BudgetAlertPreference.category_id == category_id,
        )
    ).scalar_one_or_none()
    if cat_pref is not None:
        return (
            int(cat_pref.warning_threshold_pct),
            int(cat_pref.limit_threshold_pct),
            bool(cat_pref.overrun_enabled),
            bool(cat_pref.enabled),
        )
    global_pref = db.execute(
        select(BudgetAlertPreference).where(
            BudgetAlertPreference.user_id == user_uuid,
            BudgetAlertPreference.category_id.is_(None),
        )
    ).scalar_one_or_none()
    if global_pref is not None:
        return (
            int(global_pref.warning_threshold_pct),
            int(global_pref.limit_threshold_pct),
            bool(global_pref.overrun_enabled),
            bool(global_pref.enabled),
        )
    return (80, 100, True, True)


def _sync_budget_alerts_for_month(db: Any, user_uuid: uuid.UUID, month_str: str) -> list[dict[str, Any]]:
    """Deterministically sync budget alerts for `month_str` handling deduplication & refund re-cross cycles."""
    _, year, mon = _parse_month(month_str)
    budgets = (
        db.execute(
            select(MonthlyBudget)
            .options(joinedload(MonthlyBudget.category))
            .where(MonthlyBudget.user_id == user_uuid, MonthlyBudget.month == month_str)
        )
        .scalars()
        .all()
    )
    spending = _category_spending_for_month(db, user_uuid, year, mon)
    now_utc = datetime.now(timezone.utc)
    created_or_updated: list[dict[str, Any]] = []

    for b in budgets:
        gross, refund = spending.get(b.category_id, (0, 0))
        net_spent = gross - refund
        warn_pct, lim_pct, overrun_on, enabled = _effective_alert_prefs(db, user_uuid, b.category_id)
        crossed = evaluate_budget_thresholds(
            category_name=b.category.name,
            month=month_str,
            limit_paise=int(b.limit_paise),
            net_spent_paise=net_spent,
            warning_threshold_pct=warn_pct,
            limit_threshold_pct=lim_pct,
            overrun_enabled=overrun_on,
            enabled=enabled,
        )
        crossed_types = {ev.threshold_type: ev for ev in crossed}

        existing_rows = (
            db.execute(
                select(BudgetAlert)
                .where(
                    BudgetAlert.user_id == user_uuid,
                    BudgetAlert.month == month_str,
                    BudgetAlert.category_id == b.category_id,
                )
                .order_by(BudgetAlert.cycle_epoch.desc())
            )
            .scalars()
            .all()
        )
        latest_by_type: dict[str, BudgetAlert] = {}
        for row in existing_rows:
            latest_by_type.setdefault(row.threshold_type, row)

        # Resolve alerts whose threshold is no longer crossed (e.g. refund dropped spending below threshold!)
        for ttype, row in latest_by_type.items():
            if ttype not in crossed_types and row.status in ("active", "acknowledged"):
                row.status = "resolved"
                row.resolved_at = now_utc

        # Create or update crossed alerts with cycle_epoch reactivation
        for ttype, ev in crossed_types.items():
            latest = latest_by_type.get(ttype)
            if latest is None:
                alert = BudgetAlert(
                    id=uuid.uuid4(),
                    user_id=user_uuid,
                    budget_id=b.id,
                    category_id=b.category_id,
                    month=month_str,
                    threshold_type=ev.threshold_type,
                    threshold_pct=ev.threshold_pct,
                    cycle_epoch=1,
                    utilization_pct=ev.utilization_pct_str,
                    limit_paise=int(b.limit_paise),
                    spent_paise=net_spent,
                    message=ev.message[:300],
                    status="active",
                    is_read=False,
                )
                try:
                    with db.begin_nested():
                        db.add(alert)
                        db.flush()
                    created_or_updated.append({"category_slug": b.category.slug, "threshold_type": ttype, "cycle_epoch": 1})
                except IntegrityError:
                    pass
            elif latest.status == "resolved":
                # Refund previously resolved this alert, and spending re-crossed it -> new cycle epoch!
                next_epoch = int(latest.cycle_epoch) + 1
                alert = BudgetAlert(
                    id=uuid.uuid4(),
                    user_id=user_uuid,
                    budget_id=b.id,
                    category_id=b.category_id,
                    month=month_str,
                    threshold_type=ev.threshold_type,
                    threshold_pct=ev.threshold_pct,
                    cycle_epoch=next_epoch,
                    utilization_pct=ev.utilization_pct_str,
                    limit_paise=int(b.limit_paise),
                    spent_paise=net_spent,
                    message=ev.message[:300],
                    status="active",
                    is_read=False,
                )
                try:
                    with db.begin_nested():
                        db.add(alert)
                        db.flush()
                    created_or_updated.append({"category_slug": b.category.slug, "threshold_type": ttype, "cycle_epoch": next_epoch})
                except IntegrityError:
                    pass
            else:
                # Same active/acknowledged/dismissed cycle: update metrics without duplicating!
                latest.utilization_pct = ev.utilization_pct_str
                latest.limit_paise = int(b.limit_paise)
                latest.spent_paise = net_spent
                latest.message = ev.message[:300]

    db.flush()
    return created_or_updated


@mcp.tool(
    name="get_budget_alert_preferences",
    description="Get the authenticated user's global and per-category budget alert threshold preferences.",
    annotations=READ_ANNOTATIONS,
)
async def get_budget_alert_preferences(
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        rows = (
            db.execute(
                select(BudgetAlertPreference)
                .options(joinedload(BudgetAlertPreference.category))
                .where(BudgetAlertPreference.user_id == user_uuid)
            )
            .scalars()
            .all()
        )
        global_pref = {
            "category_slug": None,
            "warning_threshold_pct": 80,
            "limit_threshold_pct": 100,
            "overrun_enabled": True,
            "enabled": True,
        }
        overrides: list[dict[str, Any]] = []
        for r in rows:
            item = {
                "id": str(r.id),
                "category_slug": r.category.slug if r.category else None,
                "category_name": r.category.name if r.category else "Global default",
                "warning_threshold_pct": int(r.warning_threshold_pct),
                "limit_threshold_pct": int(r.limit_threshold_pct),
                "overrun_enabled": bool(r.overrun_enabled),
                "enabled": bool(r.enabled),
                "version": int(r.version),
            }
            if r.category_id is None:
                global_pref = item
            else:
                overrides.append(item)
    return {"global": global_pref, "category_overrides": overrides}


@mcp.tool(
    name="update_budget_alert_preferences",
    description="Update global or per-category budget alert thresholds and enable/disable settings.",
    annotations=WRITE_ANNOTATIONS,
)
async def update_budget_alert_preferences(
    warning_threshold_pct: int = 80,
    limit_threshold_pct: int = 100,
    overrun_enabled: bool = True,
    enabled: bool = True,
    category_slug: str | None = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    if warning_threshold_pct < 1 or warning_threshold_pct >= limit_threshold_pct:
        raise ServerApplicationError(
            "INVALID_THRESHOLD", "warning_threshold_pct must be between 1 and limit_threshold_pct - 1."
        )
    if limit_threshold_pct < 50 or limit_threshold_pct > 150:
        raise ServerApplicationError(
            "INVALID_THRESHOLD", "limit_threshold_pct must be between 50 and 150."
        )
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        cat_id: uuid.UUID | None = None
        if category_slug:
            cat = _resolve_expense_category(db, user_uuid, category_slug)
            cat_id = cat.id
        stmt = select(BudgetAlertPreference).where(
            BudgetAlertPreference.user_id == user_uuid,
            BudgetAlertPreference.category_id == cat_id
            if cat_id is not None
            else BudgetAlertPreference.category_id.is_(None),
        )
        pref = db.execute(stmt).scalar_one_or_none()
        if pref is None:
            pref = BudgetAlertPreference(
                id=uuid.uuid4(),
                user_id=user_uuid,
                category_id=cat_id,
                warning_threshold_pct=warning_threshold_pct,
                limit_threshold_pct=limit_threshold_pct,
                overrun_enabled=overrun_enabled,
                enabled=enabled,
                version=1,
            )
            db.add(pref)
        else:
            pref.warning_threshold_pct = warning_threshold_pct
            pref.limit_threshold_pct = limit_threshold_pct
            pref.overrun_enabled = overrun_enabled
            pref.enabled = enabled
            pref.version += 1
        db.flush()
        _sync_budget_alerts_for_month(db, user_uuid, _current_month_str())
    return {
        "status": "updated",
        "category_slug": category_slug,
        "warning_threshold_pct": warning_threshold_pct,
        "limit_threshold_pct": limit_threshold_pct,
        "overrun_enabled": overrun_enabled,
        "enabled": enabled,
    }


@mcp.tool(
    name="evaluate_budget_alerts",
    description="Deterministically recalculate and synchronize budget alerts for a YYYY-MM month after financial mutations.",
    annotations=WRITE_ANNOTATIONS,
)
async def evaluate_budget_alerts(
    month: str | None = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    month_str, _, _ = _parse_month(month)
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        synced = _sync_budget_alerts_for_month(db, user_uuid, month_str)
    return {"month": month_str, "triggered_count": len(synced), "triggered": synced}


@mcp.tool(
    name="get_budget_alerts",
    description="List budget threshold alerts (warning/limit_reached/overrun) for the authenticated user with unread count.",
    annotations=READ_ANNOTATIONS,
)
async def get_budget_alerts(
    month: str | None = None,
    unread_only: bool = False,
    include_resolved: bool = False,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    user_uuid = uuid.UUID(claims.user_id)
    month_str = _parse_month(month)[0] if month else None
    with open_server_transaction(claims.user_id) as db:
        # Ensure alerts reflect latest transactions across requested month or all budgeted months
        if month_str:
            _sync_budget_alerts_for_month(db, user_uuid, month_str)
        else:
            budget_months = {
                str(m)
                for m in db.execute(
                    select(MonthlyBudget.month)
                    .where(MonthlyBudget.user_id == user_uuid)
                    .distinct()
                ).scalars().all()
            }
            budget_months.add(_current_month_str())
            for bm in sorted(budget_months):
                _sync_budget_alerts_for_month(db, user_uuid, bm)
        stmt = (
            select(BudgetAlert)
            .options(joinedload(BudgetAlert.category))
            .where(BudgetAlert.user_id == user_uuid)
        )
        if month_str:
            stmt = stmt.where(BudgetAlert.month == month_str)
        if unread_only:
            stmt = stmt.where(BudgetAlert.is_read.is_(False))
        if not include_resolved:
            stmt = stmt.where(BudgetAlert.status != "resolved")
        rows = db.execute(stmt.order_by(BudgetAlert.updated_at.desc())).scalars().all()
        alerts_out = [
            serialize_alert_dict(
                {
                    "id": str(r.id),
                    "budget_id": str(r.budget_id) if r.budget_id else None,
                    "category_slug": r.category.slug,
                    "category_name": r.category.name,
                    "month": r.month,
                    "threshold_type": r.threshold_type,
                    "threshold_pct": int(r.threshold_pct),
                    "cycle_epoch": int(r.cycle_epoch),
                    "utilization_pct": r.utilization_pct,
                    "limit_paise": int(r.limit_paise),
                    "spent_paise": int(r.spent_paise),
                    "message": r.message,
                    "status": r.status,
                    "is_read": bool(r.is_read),
                    "created_at": r.created_at.isoformat(),
                    "updated_at": r.updated_at.isoformat(),
                }
            )
            for r in rows
        ]
        unread_cnt = db.execute(
            select(func.count(BudgetAlert.id)).where(
                BudgetAlert.user_id == user_uuid,
                BudgetAlert.is_read.is_(False),
                BudgetAlert.status == "active",
            )
        ).scalar_one()
    return {
        "month": month_str,
        "unread_count": int(unread_cnt or 0),
        "active_count": sum(1 for a in alerts_out if a["status"] == "active"),
        "alerts": alerts_out,
    }


@mcp.tool(
    name="acknowledge_budget_alert",
    description="Mark a budget alert owned by the authenticated user as read and acknowledged.",
    annotations=WRITE_ANNOTATIONS,
)
async def acknowledge_budget_alert(
    alert_id: str,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    try:
        aid = uuid.UUID(alert_id)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_ID", "Invalid alert_id UUID.") from exc
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        row = db.execute(
            select(BudgetAlert).where(BudgetAlert.id == aid, BudgetAlert.user_id == user_uuid)
        ).scalar_one_or_none()
        if row is None:
            raise ServerApplicationError("NOT_FOUND", "Budget alert not found.")
        row.is_read = True
        if row.status == "active":
            row.status = "acknowledged"
            row.acknowledged_at = datetime.now(timezone.utc)
    return {"status": "acknowledged", "alert_id": str(aid)}


@mcp.tool(
    name="dismiss_budget_alert",
    description="Dismiss a budget alert owned by the authenticated user.",
    annotations=WRITE_ANNOTATIONS,
)
async def dismiss_budget_alert(
    alert_id: str,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    try:
        aid = uuid.UUID(alert_id)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_ID", "Invalid alert_id UUID.") from exc
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        row = db.execute(
            select(BudgetAlert).where(BudgetAlert.id == aid, BudgetAlert.user_id == user_uuid)
        ).scalar_one_or_none()
        if row is None:
            raise ServerApplicationError("NOT_FOUND", "Budget alert not found.")
        row.is_read = True
        row.status = "dismissed"
        row.dismissed_at = datetime.now(timezone.utc)
    return {"status": "dismissed", "alert_id": str(aid)}


@mcp.tool(
    name="save_recurring_feedback",
    description="Persist user feedback (confirmed/dismissed/corrected) for a detected recurring expense candidate.",
    annotations=WRITE_ANNOTATIONS,
)
async def save_recurring_feedback(
    candidate_key: str,
    status: str,
    normalized_merchant: str = "",
    frequency: str = "monthly",
    override_category_slug: str | None = None,
    override_frequency: str | None = None,
    notes: str = "",
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    if status not in ("confirmed", "dismissed", "corrected"):
        raise ServerApplicationError("INVALID_STATUS", "status must be confirmed, dismissed, or corrected.")
    key_clean = candidate_key.strip()[:128]
    if not key_clean:
        raise ServerApplicationError("INVALID_KEY", "candidate_key is required.")
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        row = db.execute(
            select(RecurringFeedback).where(
                RecurringFeedback.user_id == user_uuid,
                RecurringFeedback.candidate_key == key_clean,
            )
        ).scalar_one_or_none()
        if row is None:
            row = RecurringFeedback(
                id=uuid.uuid4(),
                user_id=user_uuid,
                candidate_key=key_clean,
                normalized_merchant=normalized_merchant.strip()[:160],
                frequency=frequency.strip()[:24] or "monthly",
                status=status,
                override_category_slug=override_category_slug[:48] if override_category_slug else None,
                override_frequency=override_frequency[:24] if override_frequency else None,
                notes=notes.strip()[:240],
            )
            db.add(row)
        else:
            row.status = status
            row.override_category_slug = override_category_slug[:48] if override_category_slug else None
            row.override_frequency = override_frequency[:24] if override_frequency else None
            row.notes = notes.strip()[:240]
        db.flush()
    return {"status": status, "candidate_key": key_clean}


@mcp.tool(
    name="list_recurring_feedback",
    description="List user feedback saved for recurring expense candidates.",
    annotations=READ_ANNOTATIONS,
)
async def list_recurring_feedback(
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        rows = (
            db.execute(select(RecurringFeedback).where(RecurringFeedback.user_id == user_uuid))
            .scalars()
            .all()
        )
        items = [
            {
                "candidate_key": r.candidate_key,
                "normalized_merchant": r.normalized_merchant,
                "frequency": r.frequency,
                "status": r.status,
                "override_category_slug": r.override_category_slug,
                "override_frequency": r.override_frequency,
                "notes": r.notes,
            }
            for r in rows
        ]
    return {"feedback": items, "count": len(items)}


@mcp.tool(
    name="save_unusual_acknowledgement",
    description="Acknowledge or dismiss a statistical unusual spending finding for the authenticated user.",
    annotations=WRITE_ANNOTATIONS,
)
async def save_unusual_acknowledgement(
    finding_key: str,
    status: str,
    finding_type: str = "large_expense",
    notes: str = "",
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    if status not in ("acknowledged", "dismissed"):
        raise ServerApplicationError("INVALID_STATUS", "status must be acknowledged or dismissed.")
    if finding_type not in ("large_expense", "category_spike", "recurring_price_change", "potential_duplicate"):
        raise ServerApplicationError("INVALID_TYPE", "Invalid finding_type.")
    key_clean = finding_key.strip()[:160]
    if not key_clean:
        raise ServerApplicationError("INVALID_KEY", "finding_key is required.")
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        row = db.execute(
            select(UnusualSpendingAcknowledgement).where(
                UnusualSpendingAcknowledgement.user_id == user_uuid,
                UnusualSpendingAcknowledgement.finding_key == key_clean,
            )
        ).scalar_one_or_none()
        if row is None:
            row = UnusualSpendingAcknowledgement(
                id=uuid.uuid4(),
                user_id=user_uuid,
                finding_key=key_clean,
                finding_type=finding_type,
                status=status,
                notes=notes.strip()[:240],
            )
            db.add(row)
        else:
            row.status = status
            row.notes = notes.strip()[:240]
        db.flush()
    return {"status": status, "finding_key": key_clean}


@mcp.tool(
    name="list_unusual_acknowledgements",
    description="List acknowledgements and dismissals saved for unusual spending findings.",
    annotations=READ_ANNOTATIONS,
)
async def list_unusual_acknowledgements(
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        rows = (
            db.execute(
                select(UnusualSpendingAcknowledgement).where(
                    UnusualSpendingAcknowledgement.user_id == user_uuid
                )
            )
            .scalars()
            .all()
        )
        items = [
            {
                "finding_key": r.finding_key,
                "finding_type": r.finding_type,
                "status": r.status,
                "notes": r.notes,
            }
            for r in rows
        ]
    return {"acknowledgements": items, "count": len(items)}


@mcp.resource(
    "finance://alerts/unread",
    name="unread_budget_alerts",
    title="Unread Budget Alerts",
    description="Authenticated user's unread budget threshold alerts.",
    mime_type="application/json",
)
async def unread_alerts_resource() -> str:
    data = await get_budget_alerts(month=None, unread_only=True, include_resolved=False)
    return json.dumps(data, indent=2)


@mcp.resource(
    "finance://budgets/current-month",
    name="current_month_budgets",
    title="Current Month Budgets",
    description="Authenticated user's monthly budgets and utilization for the current IST month.",
    mime_type="application/json",
)
async def current_month_budgets_resource() -> str:
    summary = await get_budget_summary(month=None)
    return json.dumps(summary, indent=2)


@mcp.prompt(
    name="budget_review",
    title="Monthly Budget Review",
    description="Generate a grounded prompt for reviewing the user's monthly category budgets and overruns.",
)
async def budget_review_prompt(month: str | None = None) -> str:
    summary = await get_budget_summary(month=month)
    return (
        "Review the user's monthly INR budgets below using only these verified figures.\n"
        "Highlight any over_budget or near_limit categories, remaining headroom, and unbudgeted spending.\n\n"
        f"VERIFIED_BUDGET_SUMMARY:\n{json.dumps(summary, indent=2)}"
    )


def create_http_app(*, host: str = "127.0.0.1", port: int = 8102, path: str = "/mcp"):
    return build_streamable_http_app(
        mcp, server_name=SERVER_NAME, host=host, port=port, streamable_http_path=path
    )


def main() -> None:
    run_mcp_server(mcp, server_name=SERVER_NAME, default_port=8102, logger=logger)


if __name__ == "__main__":
    main()
