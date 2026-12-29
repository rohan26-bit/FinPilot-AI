# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Independent STDIO MCP Server 1 — Transaction Management."""

from __future__ import annotations

import json
import math
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations
from pydantic import Field
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from database.models.finance import (
    Category,
    MerchantCategoryPreference,
    ReceiptDraft,
    ReceiptMetadata,
    Transaction,
)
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
from shared.finance.categorization import normalize_merchant_name, suggest_category_hybrid
from shared.finance.dates import (
    IST_TZ,
    calendar_month_bounds,
    current_ist_date,
    date_range_inclusive_to_exclusive,
    parse_iso_date,
    parse_month_string,
)
from shared.finance.money import MoneyValidationError, format_inr, parse_inr_to_paise

SERVER_NAME = "transactions"
logger = configure_server_logger(SERVER_NAME)

mcp = FinPilotMCPServer(
    name="finpilot-transactions",
    title="FinPilot Transaction Management Server",
    description="Manages personal INR income, expense, and refund transactions with strict ownership and approval controls.",
    version="1.0.0",
)

READ_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
WRITE_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
)
DELETE_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False
)


def _resolve_category(db: Any, user_uuid: uuid.UUID, category_slug: str) -> Category:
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
    return cat


def _tx_to_dict(tx: Transaction) -> dict[str, Any]:
    return {
        "id": str(tx.id),
        "tx_type": tx.tx_type,
        "amount_paise": int(tx.amount_paise),
        "amount_inr_formatted": format_inr(int(tx.amount_paise)),
        "currency": tx.currency,
        "category_slug": tx.category.slug,
        "category_name": tx.category.name,
        "occurred_on": tx.occurred_on.isoformat(),
        "occurred_at": tx.occurred_at.isoformat(),
        "merchant": tx.merchant,
        "description": tx.description,
        "associated_transaction_id": str(tx.associated_transaction_id)
        if tx.associated_transaction_id
        else None,
        "source": tx.source,
        "version": int(tx.version),
        "created_at": tx.created_at.isoformat(),
        "updated_at": tx.updated_at.isoformat(),
    }


def _parse_amount(amount_inr: str | int) -> int:
    try:
        return parse_inr_to_paise(amount_inr)
    except MoneyValidationError as exc:
        raise ServerApplicationError("INVALID_AMOUNT", str(exc)) from exc


async def _notify_tx_updated(ctx: Context[Any, Any] | None) -> None:
    if ctx is None:
        return
    try:
        if ctx.protocol_version == "2026-07-28":
            await ctx.notify_resource_updated("finance://transactions/current-month")
        else:
            await ctx.session.send_resource_updated("finance://transactions/current-month")
    except Exception as exc:  # pragma: no cover - defensive notification logging
        logger.warning("Failed to send resource update notification: %s", exc)


@mcp.tool(
    name="add_transaction",
    description="Create a new INR income, expense, or refund transaction. Requires confirmed human approval.",
    annotations=WRITE_ANNOTATIONS,
)
async def add_transaction(
    tx_type: Annotated[Literal["income", "expense", "refund"], Field(description="'income', 'expense', or 'refund'.")],
    amount_inr: Annotated[str | int, Field(description="INR rupees decimal string (NOT paise), e.g. '450.50' or '1500'.")],
    category_slug: Annotated[str, Field(description="Canonical category slug: food, groceries, shopping, travel, entertainment, utilities, healthcare, education, rent, subscriptions, salary, other_income, other.")],
    occurred_on: Annotated[str, Field(description="Transaction date in ISO YYYY-MM-DD format, e.g. '2026-12-24'.")],
    merchant: Annotated[str, Field(description="Merchant or payee name, optional.")] = "",
    description: Annotated[str, Field(description="Short note or description, optional.")] = "",
    associated_transaction_id: Annotated[str | None, Field(description="Optional UUID of linked expense for refunds.")] = None,
    source: Annotated[Literal["manual", "assistant"], Field(description="Source tag ('manual' or 'assistant').")] = "assistant",
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    approval_id, idempotency_key = extract_approval_metadata(ctx)

    amount_paise = _parse_amount(amount_inr)
    try:
        parsed_date = parse_iso_date(occurred_on)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_DATE", str(exc)) from exc

    canonical_params = {
        "tx_type": tx_type,
        "amount_paise": amount_paise,
        "category_slug": category_slug.strip().lower(),
        "occurred_on": parsed_date.isoformat(),
        "merchant": merchant.strip()[:160],
        "description": description.strip()[:500],
        "associated_transaction_id": associated_transaction_id,
        "source": source,
    }

    with open_server_transaction(claims.user_id) as db:
        approval, cached = consume_confirmed_approval(
            db,
            claims=claims,
            server_name=SERVER_NAME,
            tool_name="add_transaction",
            canonical_params=canonical_params,
            approval_id_str=approval_id,
            idempotency_key=idempotency_key,
        )
        if cached is not None:
            return cached
        assert approval is not None

        user_uuid = uuid.UUID(claims.user_id)
        category = _resolve_category(db, user_uuid, canonical_params["category_slug"])
        if tx_type == "income" and category.kind == "expense":
            raise ServerApplicationError(
                "CATEGORY_TYPE_MISMATCH",
                f"Category {category.slug!r} is an expense category and cannot be used for income.",
            )
        if tx_type in ("expense", "refund") and category.kind == "income":
            raise ServerApplicationError(
                "CATEGORY_TYPE_MISMATCH",
                f"Category {category.slug!r} is an income category and cannot be used for {tx_type}.",
            )

        assoc_uuid: uuid.UUID | None = None
        if associated_transaction_id:
            if tx_type != "refund":
                raise ServerApplicationError(
                    "INVALID_ARGUMENT", "associated_transaction_id is only supported for refunds."
                )
            try:
                assoc_uuid = uuid.UUID(associated_transaction_id)
            except ValueError as exc:
                raise ServerApplicationError("INVALID_ID", "Invalid associated_transaction_id.") from exc
            orig = db.execute(
                select(Transaction).where(
                    Transaction.id == assoc_uuid, Transaction.user_id == user_uuid
                )
            ).scalar_one_or_none()
            if orig is None:
                raise ServerApplicationError(
                    "NOT_FOUND", "Associated expense transaction not found for current user."
                )

        tx = Transaction(
            user_id=user_uuid,
            category_id=category.id,
            tx_type=tx_type,
            amount_paise=amount_paise,
            currency="INR",
            occurred_on=parsed_date,
            occurred_at=datetime.combine(parsed_date, time(12, 0), tzinfo=IST_TZ),
            merchant=canonical_params["merchant"],
            description=canonical_params["description"],
            associated_transaction_id=assoc_uuid,
            source=source,
            version=1,
        )
        db.add(tx)
        db.flush()
        db.refresh(tx)
        tx.category = category

        response_payload = {"status": "created", "transaction": _tx_to_dict(tx)}
        record_idempotency_and_audit(
            db,
            claims=claims,
            approval=approval,
            idempotency_key=idempotency_key,
            server_name=SERVER_NAME,
            tool_name="add_transaction",
            canonical_params=canonical_params,
            response_payload=response_payload,
            resource_type="transaction",
            resource_id=str(tx.id),
        )

    await _notify_tx_updated(ctx)
    logger.info("add_transaction succeeded %s", safe_log_extra({"tx_id": str(tx.id)}))
    return response_payload


@mcp.tool(
    name="get_transactions",
    description="Get unfiltered paginated recent transactions (no category/amount/type filter; use filter_transactions for filters).",
    annotations=READ_ANNOTATIONS,
)
async def get_transactions(
    page: Annotated[int, Field(description="1-based page integer, default 1.")] = 1,
    page_size: Annotated[int, Field(description="Page size integer 1..100, default 20.")] = 20,
    month: Annotated[str | None, Field(description="Optional month in YYYY-MM format, e.g. '2026-12'. Omit if not filtering by month.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    if page < 1 or page_size < 1 or page_size > 100:
        raise ServerApplicationError(
            "INVALID_PAGINATION", "page must be >= 1 and page_size must be between 1 and 100."
        )

    start_date: date | None = None
    end_exclusive: date | None = None
    if month:
        try:
            y, m = parse_month_string(month)
        except ValueError as exc:
            raise ServerApplicationError("INVALID_MONTH", str(exc)) from exc
        start_date, end_exclusive = calendar_month_bounds(y, m)

    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        filters = [Transaction.user_id == user_uuid]
        if start_date is not None and end_exclusive is not None:
            filters.extend([Transaction.occurred_on >= start_date, Transaction.occurred_on < end_exclusive])

        total_count = int(
            db.execute(select(func.count(Transaction.id)).where(*filters)).scalar_one()
        )
        rows = (
            db.execute(
                select(Transaction)
                .options(joinedload(Transaction.category))
                .where(*filters)
                .order_by(Transaction.occurred_on.desc(), Transaction.created_at.desc(), Transaction.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            .scalars()
            .all()
        )

    total_pages = max(1, math.ceil(total_count / page_size)) if total_count > 0 else 1
    return {
        "items": [_tx_to_dict(row) for row in rows],
        "total_count": total_count,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "month": month,
    }


@mcp.tool(
    name="filter_transactions",
    description="Filter transactions by categories, tx_type, dates, YYYY-MM month, min/max/gt/lt INR, merchant/description search, and sort.",
    annotations=READ_ANNOTATIONS,
)
async def filter_transactions(
    start_date: Annotated[str | None, Field(description="Start date YYYY-MM-DD.")] = None,
    end_date: Annotated[str | None, Field(description="End date YYYY-MM-DD.")] = None,
    month: Annotated[str | None, Field(description="Month YYYY-MM, e.g. '2026-12'.")] = None,
    category_slug: Annotated[str | None, Field(description="Category slug (e.g. 'food', 'travel', 'healthcare').")] = None,
    category_slugs: Annotated[list[str] | None, Field(description="Optional list of category slugs, e.g. ['groceries', 'healthcare'].")] = None,
    tx_type: Annotated[Literal["income", "expense", "refund"] | None, Field(description="'income', 'expense', or 'refund'.")] = None,
    min_amount_inr: Annotated[str | int | None, Field(description="Minimum inclusive INR rupees (>=), e.g. '500'.")] = None,
    max_amount_inr: Annotated[str | int | None, Field(description="Maximum inclusive INR rupees (<=), e.g. '2000'.")] = None,
    gt_amount_inr: Annotated[str | int | None, Field(description="Strictly greater than INR rupees (>), e.g. '5000'.")] = None,
    lt_amount_inr: Annotated[str | int | None, Field(description="Strictly less than INR rupees (<), e.g. '2000'.")] = None,
    merchant: Annotated[str | None, Field(description="Optional merchant substring filter.")] = None,
    description_search: Annotated[str | None, Field(description="Optional description substring filter.")] = None,
    search_text: Annotated[str | None, Field(description="Optional merchant or description substring.")] = None,
    sort_by: Annotated[Literal["occurred_on", "amount_paise"], Field(description="Sort field: 'occurred_on' or 'amount_paise'.")] = "occurred_on",
    sort_order: Annotated[Literal["asc", "desc"], Field(description="Sort direction: 'asc' or 'desc'.")] = "desc",
    page: Annotated[int, Field(description="1-based page integer.")] = 1,
    page_size: Annotated[int, Field(description="Page size integer 1..100.")] = 50,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    if page < 1 or page_size < 1 or page_size > 100:
        raise ServerApplicationError(
            "INVALID_PAGINATION", "page must be >= 1 and page_size must be between 1 and 100."
        )

    range_start: date | None = None
    range_end_excl: date | None = None
    if month:
        try:
            y, m = parse_month_string(month)
        except ValueError as exc:
            raise ServerApplicationError("INVALID_MONTH", str(exc)) from exc
        range_start, range_end_excl = calendar_month_bounds(y, m)
    elif start_date or end_date:
        try:
            s_d = parse_iso_date(start_date) if start_date else None
            e_d = parse_iso_date(end_date) if end_date else None
        except ValueError as exc:
            raise ServerApplicationError("INVALID_DATE", str(exc)) from exc
        if s_d and e_d:
            try:
                range_start, range_end_excl = date_range_inclusive_to_exclusive(s_d, e_d)
            except ValueError as exc:
                raise ServerApplicationError("INVALID_DATE_RANGE", str(exc)) from exc
        elif s_d:
            range_start = s_d
        elif e_d:
            _, range_end_excl = date_range_inclusive_to_exclusive(e_d, e_d)

    min_paise = _parse_amount(min_amount_inr) if min_amount_inr is not None else None
    max_paise = _parse_amount(max_amount_inr) if max_amount_inr is not None else None
    gt_paise = _parse_amount(gt_amount_inr) if gt_amount_inr is not None else None
    lt_paise = _parse_amount(lt_amount_inr) if lt_amount_inr is not None else None
    if min_paise is not None and max_paise is not None and min_paise > max_paise:
        raise ServerApplicationError("INVALID_RANGE", "min_amount_inr cannot exceed max_amount_inr.")
    if gt_paise is not None and lt_paise is not None and gt_paise >= lt_paise:
        raise ServerApplicationError("INVALID_RANGE", "gt_amount_inr must be less than lt_amount_inr.")
    if min_paise is not None and lt_paise is not None and min_paise >= lt_paise:
        raise ServerApplicationError("INVALID_RANGE", "min_amount_inr must be less than lt_amount_inr.")
    if gt_paise is not None and max_paise is not None and gt_paise >= max_paise:
        raise ServerApplicationError("INVALID_RANGE", "gt_amount_inr must be less than max_amount_inr.")

    requested_slugs: list[str] = []
    if category_slug:
        requested_slugs.append(category_slug)
    if category_slugs:
        for s in category_slugs:
            if s and s not in requested_slugs:
                requested_slugs.append(s)

    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        filters = [Transaction.user_id == user_uuid]
        if range_start is not None:
            filters.append(Transaction.occurred_on >= range_start)
        if range_end_excl is not None:
            filters.append(Transaction.occurred_on < range_end_excl)
        if tx_type is not None:
            filters.append(Transaction.tx_type == tx_type)
        if requested_slugs:
            cat_ids = [_resolve_category(db, user_uuid, slug).id for slug in requested_slugs]
            if len(cat_ids) == 1:
                filters.append(Transaction.category_id == cat_ids[0])
            else:
                filters.append(Transaction.category_id.in_(cat_ids))
        if min_paise is not None:
            filters.append(Transaction.amount_paise >= min_paise)
        if max_paise is not None:
            filters.append(Transaction.amount_paise <= max_paise)
        if gt_paise is not None:
            filters.append(Transaction.amount_paise > gt_paise)
        if lt_paise is not None:
            filters.append(Transaction.amount_paise < lt_paise)
        if merchant and merchant.strip():
            filters.append(Transaction.merchant.ilike(f"%{merchant.strip()[:160]}%"))
        if description_search and description_search.strip():
            filters.append(Transaction.description.ilike(f"%{description_search.strip()[:160]}%"))
        if search_text and search_text.strip():
            needle = f"%{search_text.strip()[:160]}%"
            filters.append(
                Transaction.merchant.ilike(needle) | Transaction.description.ilike(needle)
            )

        primary_col = Transaction.amount_paise if sort_by == "amount_paise" else Transaction.occurred_on
        if sort_order == "asc":
            order_clauses = (primary_col.asc(), Transaction.occurred_on.asc(), Transaction.created_at.asc(), Transaction.id.asc())
        else:
            order_clauses = (primary_col.desc(), Transaction.occurred_on.desc(), Transaction.created_at.desc(), Transaction.id.desc())

        total_count = int(
            db.execute(select(func.count(Transaction.id)).where(*filters)).scalar_one()
        )
        agg_row = db.execute(
            select(
                func.coalesce(
                    func.sum(case((Transaction.tx_type == "expense", Transaction.amount_paise), else_=0)),
                    0,
                ),
                func.coalesce(
                    func.sum(case((Transaction.tx_type == "refund", Transaction.amount_paise), else_=0)),
                    0,
                ),
                func.coalesce(
                    func.sum(case((Transaction.tx_type == "income", Transaction.amount_paise), else_=0)),
                    0,
                ),
                func.coalesce(func.sum(case((Transaction.tx_type == "expense", 1), else_=0)), 0),
                func.coalesce(func.sum(case((Transaction.tx_type == "refund", 1), else_=0)), 0),
                func.coalesce(func.sum(case((Transaction.tx_type == "income", 1), else_=0)), 0),
            ).where(*filters)
        ).one()
        gross_paise = int(agg_row[0])
        refund_paise = int(agg_row[1])
        income_paise = int(agg_row[2])
        expense_count = int(agg_row[3])
        refund_count = int(agg_row[4])
        income_count = int(agg_row[5])
        rows = (
            db.execute(
                select(Transaction)
                .options(joinedload(Transaction.category))
                .where(*filters)
                .order_by(*order_clauses)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            .scalars()
            .all()
        )

    total_pages = max(1, math.ceil(total_count / page_size)) if total_count > 0 else 1
    net_expense_paise = gross_paise - refund_paise
    return {
        "items": [_tx_to_dict(row) for row in rows],
        "total_count": total_count,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "sort_by": sort_by,
        "sort_order": sort_order,
        "aggregate_summary": {
            "scope": "all_matching_rows",
            "total_matching_count": total_count,
            "expense_count": expense_count,
            "refund_count": refund_count,
            "income_count": income_count,
            "gross_expense_paise": gross_paise,
            "gross_expense_inr_formatted": format_inr(gross_paise),
            "refund_paise": refund_paise,
            "refund_inr_formatted": format_inr(refund_paise),
            "net_expense_paise": net_expense_paise,
            "net_expense_inr_formatted": format_inr(net_expense_paise),
            "income_paise": income_paise,
            "income_inr_formatted": format_inr(income_paise),
            "exact": True,
        },
    }


@mcp.tool(
    name="update_transaction",
    description="Update an existing transaction owned by the user. Requires confirmed human approval and matching version.",
    annotations=WRITE_ANNOTATIONS,
)
async def update_transaction(
    transaction_id: Annotated[str, Field(description="UUID of the transaction to update.")],
    expected_version: Annotated[int, Field(description="Current integer version of the transaction.")],
    amount_inr: Annotated[str | int | None, Field(description="Optional INR RUPEE decimal string (NEVER paise), e.g. '450.50'.")] = None,
    category_slug: Annotated[str | None, Field(description="Optional canonical category slug.")] = None,
    occurred_on: Annotated[str | None, Field(description="Optional ISO YYYY-MM-DD date.")] = None,
    merchant: Annotated[str | None, Field(description="Optional merchant name.")] = None,
    description: Annotated[str | None, Field(description="Optional note/description.")] = None,
    tx_type: Annotated[Literal["income", "expense", "refund"] | None, Field(description="Optional transaction type.")] = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    approval_id, idempotency_key = extract_approval_metadata(ctx)

    try:
        tx_uuid = uuid.UUID(transaction_id)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_ID", "Invalid transaction_id UUID.") from exc

    parsed_amount = _parse_amount(amount_inr) if amount_inr is not None else None
    parsed_date: date | None = None
    if occurred_on is not None:
        try:
            parsed_date = parse_iso_date(occurred_on)
        except ValueError as exc:
            raise ServerApplicationError("INVALID_DATE", str(exc)) from exc

    canonical_params: dict[str, Any] = {
        "transaction_id": str(tx_uuid),
        "expected_version": expected_version,
    }
    if parsed_amount is not None:
        canonical_params["amount_paise"] = parsed_amount
    if category_slug is not None:
        canonical_params["category_slug"] = category_slug.strip().lower()
    if parsed_date is not None:
        canonical_params["occurred_on"] = parsed_date.isoformat()
    if merchant is not None:
        canonical_params["merchant"] = merchant.strip()[:160]
    if description is not None:
        canonical_params["description"] = description.strip()[:500]
    if tx_type is not None:
        canonical_params["tx_type"] = tx_type

    with open_server_transaction(claims.user_id) as db:
        user_uuid = uuid.UUID(claims.user_id)
        tx = db.execute(
            select(Transaction)
            .where(Transaction.id == tx_uuid, Transaction.user_id == user_uuid)
            .with_for_update()
        ).scalar_one_or_none()

        approval, cached = consume_confirmed_approval(
            db,
            claims=claims,
            server_name=SERVER_NAME,
            tool_name="update_transaction",
            canonical_params=canonical_params,
            approval_id_str=approval_id,
            idempotency_key=idempotency_key,
            target_record_id=tx_uuid,
            target_version=tx.version if tx is not None else None,
        )
        if cached is not None:
            return cached
        assert approval is not None

        if tx is None:
            raise ServerApplicationError("NOT_FOUND", "Transaction not found for current user.")
        if tx.version != expected_version:
            raise ServerApplicationError(
                "STALE_RECORD_VERSION",
                f"Expected version {expected_version}, current version is {tx.version}.",
            )

        effective_tx_type = tx_type if tx_type is not None else tx.tx_type
        if category_slug is not None:
            effective_cat = _resolve_category(db, user_uuid, canonical_params["category_slug"])
        else:
            effective_cat = db.get(Category, tx.category_id)  # type: ignore[assignment]
        if effective_cat is None:
            raise ServerApplicationError("INVALID_CATEGORY", "Transaction category could not be resolved.")
        if effective_tx_type == "income" and effective_cat.kind == "expense":
            raise ServerApplicationError(
                "CATEGORY_TYPE_MISMATCH",
                f"Category {effective_cat.slug!r} is an expense category and cannot be used for income.",
            )
        if effective_tx_type in ("expense", "refund") and effective_cat.kind == "income":
            raise ServerApplicationError(
                "CATEGORY_TYPE_MISMATCH",
                f"Category {effective_cat.slug!r} is an income category and cannot be used for {effective_tx_type}.",
            )

        if parsed_amount is not None:
            tx.amount_paise = parsed_amount
        if parsed_date is not None:
            tx.occurred_on = parsed_date
            tx.occurred_at = datetime.combine(parsed_date, time(12, 0), tzinfo=IST_TZ)
        if merchant is not None:
            tx.merchant = canonical_params["merchant"]
        if description is not None:
            tx.description = canonical_params["description"]
        tx.tx_type = effective_tx_type
        tx.category_id = effective_cat.id
        tx.category = effective_cat

        tx.version += 1
        db.flush()
        db.refresh(tx)

        response_payload = {"status": "updated", "transaction": _tx_to_dict(tx)}
        record_idempotency_and_audit(
            db,
            claims=claims,
            approval=approval,
            idempotency_key=idempotency_key,
            server_name=SERVER_NAME,
            tool_name="update_transaction",
            canonical_params=canonical_params,
            response_payload=response_payload,
            resource_type="transaction",
            resource_id=str(tx.id),
        )

    await _notify_tx_updated(ctx)
    return response_payload


@mcp.tool(
    name="categorize_transaction",
    description="Change the category of an existing transaction. Requires confirmed human approval and matching version.",
    annotations=WRITE_ANNOTATIONS,
)
async def categorize_transaction(
    transaction_id: str,
    category_slug: str,
    expected_version: int,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    approval_id, idempotency_key = extract_approval_metadata(ctx)

    try:
        tx_uuid = uuid.UUID(transaction_id)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_ID", "Invalid transaction_id UUID.") from exc

    canonical_params = {
        "transaction_id": str(tx_uuid),
        "category_slug": category_slug.strip().lower(),
        "expected_version": expected_version,
    }

    with open_server_transaction(claims.user_id) as db:
        user_uuid = uuid.UUID(claims.user_id)
        tx = db.execute(
            select(Transaction)
            .where(Transaction.id == tx_uuid, Transaction.user_id == user_uuid)
            .with_for_update()
        ).scalar_one_or_none()

        approval, cached = consume_confirmed_approval(
            db,
            claims=claims,
            server_name=SERVER_NAME,
            tool_name="categorize_transaction",
            canonical_params=canonical_params,
            approval_id_str=approval_id,
            idempotency_key=idempotency_key,
            target_record_id=tx_uuid,
            target_version=tx.version if tx is not None else None,
        )
        if cached is not None:
            return cached
        assert approval is not None

        if tx is None:
            raise ServerApplicationError("NOT_FOUND", "Transaction not found for current user.")
        if tx.version != expected_version:
            raise ServerApplicationError(
                "STALE_RECORD_VERSION",
                f"Expected version {expected_version}, current version is {tx.version}.",
            )

        cat = _resolve_category(db, user_uuid, canonical_params["category_slug"])
        if tx.tx_type == "income" and cat.kind == "expense":
            raise ServerApplicationError("CATEGORY_TYPE_MISMATCH", "Cannot assign expense category to income.")
        if tx.tx_type in ("expense", "refund") and cat.kind == "income":
            raise ServerApplicationError("CATEGORY_TYPE_MISMATCH", "Cannot assign income category to expense/refund.")

        tx.category_id = cat.id
        tx.category = cat
        tx.version += 1
        db.flush()
        db.refresh(tx)

        response_payload = {"status": "categorized", "transaction": _tx_to_dict(tx)}
        record_idempotency_and_audit(
            db,
            claims=claims,
            approval=approval,
            idempotency_key=idempotency_key,
            server_name=SERVER_NAME,
            tool_name="categorize_transaction",
            canonical_params=canonical_params,
            response_payload=response_payload,
            resource_type="transaction",
            resource_id=str(tx.id),
        )

    await _notify_tx_updated(ctx)
    return response_payload


@mcp.tool(
    name="delete_transaction",
    description="Delete an existing transaction owned by the user. Requires confirmed human approval and matching version.",
    annotations=DELETE_ANNOTATIONS,
)
async def delete_transaction(
    transaction_id: str,
    expected_version: int,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    approval_id, idempotency_key = extract_approval_metadata(ctx)

    try:
        tx_uuid = uuid.UUID(transaction_id)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_ID", "Invalid transaction_id UUID.") from exc

    canonical_params = {
        "transaction_id": str(tx_uuid),
        "expected_version": expected_version,
    }

    with open_server_transaction(claims.user_id) as db:
        user_uuid = uuid.UUID(claims.user_id)
        tx = db.execute(
            select(Transaction)
            .where(Transaction.id == tx_uuid, Transaction.user_id == user_uuid)
            .with_for_update()
        ).scalar_one_or_none()

        approval, cached = consume_confirmed_approval(
            db,
            claims=claims,
            server_name=SERVER_NAME,
            tool_name="delete_transaction",
            canonical_params=canonical_params,
            approval_id_str=approval_id,
            idempotency_key=idempotency_key,
            target_record_id=tx_uuid,
            target_version=tx.version if tx is not None else None,
        )
        if cached is not None:
            return cached
        assert approval is not None

        if tx is None:
            raise ServerApplicationError("NOT_FOUND", "Transaction not found for current user.")
        if tx.version != expected_version:
            raise ServerApplicationError(
                "STALE_RECORD_VERSION",
                f"Expected version {expected_version}, current version is {tx.version}.",
            )

        deleted_id = str(tx.id)
        db.delete(tx)
        db.flush()

        response_payload = {"status": "deleted", "deleted_transaction_id": deleted_id}
        record_idempotency_and_audit(
            db,
            claims=claims,
            approval=approval,
            idempotency_key=idempotency_key,
            server_name=SERVER_NAME,
            tool_name="delete_transaction",
            canonical_params=canonical_params,
            response_payload=response_payload,
            resource_type="transaction",
            resource_id=deleted_id,
        )

    await _notify_tx_updated(ctx)
    return response_payload


def _draft_to_dict(d: ReceiptDraft) -> dict[str, Any]:
    return {
        "id": str(d.id),
        "content_sha256": d.content_sha256,
        "file_kind": d.file_kind,
        "page_count": int(d.page_count),
        "status": d.status,
        "merchant": d.merchant,
        "normalized_merchant": d.normalized_merchant,
        "occurred_on": d.occurred_on.isoformat() if d.occurred_on else None,
        "occurred_time": d.occurred_time,
        "amount_paise": int(d.amount_paise) if d.amount_paise is not None else None,
        "amount_inr": f"{d.amount_paise / 100:.2f}" if d.amount_paise is not None else None,
        "amount_inr_formatted": format_inr(int(d.amount_paise)) if d.amount_paise is not None else None,
        "currency": d.currency,
        "tax_paise": int(d.tax_paise) if d.tax_paise is not None else None,
        "tax_inr_formatted": format_inr(int(d.tax_paise)) if d.tax_paise is not None else None,
        "invoice_id": d.invoice_id,
        "suggested_category_slug": d.suggested_category_slug,
        "category_explanation": d.category_explanation,
        "extraction_method": d.extraction_method,
        "field_status": dict(d.field_status_json or {}),
        "evidence": dict(d.evidence_json or {}),
        "warnings": list(d.warnings_json or []),
        "ocr_text_excerpt": d.ocr_text_excerpt,
        "linked_transaction_id": str(d.linked_transaction_id) if d.linked_transaction_id else None,
        "expires_at": d.expires_at.isoformat(),
        "version": int(d.version),
        "created_at": d.created_at.isoformat(),
        "updated_at": d.updated_at.isoformat(),
    }


def _check_duplicate_in_db(
    db: Any,
    user_uuid: uuid.UUID,
    *,
    content_sha256: str = "",
    normalized_merchant: str = "",
    invoice_id: str = "",
    occurred_on: date | None = None,
    amount_paise: int | None = None,
    exclude_draft_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Check user-scoped exact file hash duplicates and possible semantic duplicates.

    NEVER reveals or inspects records belonging to any other user.
    """
    exact_matches: list[dict[str, Any]] = []
    possible_matches: list[dict[str, Any]] = []

    if content_sha256:
        meta_row = db.execute(
            select(ReceiptMetadata).where(
                ReceiptMetadata.user_id == user_uuid,
                ReceiptMetadata.content_sha256 == content_sha256,
            )
        ).scalar_one_or_none()
        if meta_row is not None:
            exact_matches.append(
                {
                    "reason": "exact_file_hash",
                    "transaction_id": str(meta_row.transaction_id),
                    "invoice_id": meta_row.invoice_id,
                    "message": "This exact receipt file was already confirmed as a transaction.",
                }
            )
        draft_q = select(ReceiptDraft).where(
            ReceiptDraft.user_id == user_uuid,
            ReceiptDraft.content_sha256 == content_sha256,
            ReceiptDraft.status == "confirmed",
        )
        if exclude_draft_id is not None:
            draft_q = draft_q.where(ReceiptDraft.id != exclude_draft_id)
        if not exact_matches and db.execute(draft_q).scalar_one_or_none() is not None:
            exact_matches.append(
                {
                    "reason": "exact_confirmed_draft",
                    "transaction_id": None,
                    "message": "A receipt draft with this exact file fingerprint was already confirmed.",
                }
            )

    if normalized_merchant and invoice_id:
        inv_meta = db.execute(
            select(ReceiptMetadata).where(
                ReceiptMetadata.user_id == user_uuid,
                ReceiptMetadata.normalized_merchant == normalized_merchant,
                ReceiptMetadata.invoice_id == invoice_id,
            )
        ).scalar_one_or_none()
        if inv_meta is not None:
            possible_matches.append(
                {
                    "reason": "merchant_invoice_match",
                    "transaction_id": str(inv_meta.transaction_id),
                    "invoice_id": inv_meta.invoice_id,
                    "message": f"An existing confirmed receipt matches merchant and invoice #{invoice_id}.",
                }
            )

    if occurred_on is not None and amount_paise is not None and amount_paise > 0:
        tx_rows = (
            db.execute(
                select(Transaction)
                .options(joinedload(Transaction.category))
                .where(
                    Transaction.user_id == user_uuid,
                    Transaction.amount_paise == amount_paise,
                    Transaction.occurred_on >= occurred_on - timedelta(days=1),
                    Transaction.occurred_on <= occurred_on + timedelta(days=1),
                )
            )
            .scalars()
            .all()
        )
        for tr in tx_rows:
            if not normalized_merchant or normalize_merchant_name(tr.merchant) == normalized_merchant:
                possible_matches.append(
                    {
                        "reason": "semantic_date_amount_merchant",
                        "transaction_id": str(tr.id),
                        "occurred_on": tr.occurred_on.isoformat(),
                        "merchant": tr.merchant,
                        "amount_inr_formatted": format_inr(int(tr.amount_paise)),
                        "message": f"Possible duplicate: existing transaction on {tr.occurred_on.isoformat()} for {format_inr(int(tr.amount_paise))} at {tr.merchant or tr.category.name}.",
                    }
                )

    return {
        "has_exact_duplicate": len(exact_matches) > 0,
        "has_possible_duplicate": len(possible_matches) > 0,
        "exact_matches": exact_matches,
        "possible_matches": possible_matches[:5],
    }


def _load_user_merchant_prefs(db: Any, user_uuid: uuid.UUID) -> dict[str, str]:
    rows = (
        db.execute(
            select(MerchantCategoryPreference)
            .options(joinedload(MerchantCategoryPreference.category))
            .where(MerchantCategoryPreference.user_id == user_uuid)
        )
        .scalars()
        .all()
    )
    return {r.normalized_merchant: r.category.slug for r in rows}


def _load_user_category_list(db: Any, user_uuid: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        db.execute(
            select(Category).where((Category.user_id == user_uuid) | (Category.user_id.is_(None)))
        )
        .scalars()
        .all()
    )
    return [{"id": str(c.id), "slug": c.slug, "name": c.name, "kind": c.kind} for c in rows]


@mcp.tool(
    name="suggest_category",
    description="Suggest an expense category for a merchant or description using user preferences, merchant rules, and explainable keywords.",
    annotations=READ_ANNOTATIONS,
)
async def suggest_category(
    merchant: str = "",
    description: str = "",
    explicit_category: str | None = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        prefs = _load_user_merchant_prefs(db, user_uuid)
        cats = _load_user_category_list(db, user_uuid)
    sug = suggest_category_hybrid(
        merchant=merchant,
        description=description,
        explicit_category=explicit_category,
        user_preferences=prefs,
        available_categories=cats,
    )
    return sug.to_dict()


@mcp.tool(
    name="save_merchant_preference",
    description="Save a user-specific merchant-to-category preference for future suggestions. Does not modify historical transactions.",
    annotations=WRITE_ANNOTATIONS,
)
async def save_merchant_preference(
    merchant: str,
    category_slug: str,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    norm_m = normalize_merchant_name(merchant)
    if not norm_m:
        raise ServerApplicationError("INVALID_MERCHANT", "A valid merchant name is required.")
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        cat = _resolve_category(db, user_uuid, category_slug)
        existing = db.execute(
            select(MerchantCategoryPreference).where(
                MerchantCategoryPreference.user_id == user_uuid,
                MerchantCategoryPreference.normalized_merchant == norm_m,
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.category_id = cat.id
            existing.display_merchant = merchant.strip()[:160]
            existing.version += 1
            pref = existing
        else:
            pref = MerchantCategoryPreference(
                id=uuid.uuid4(),
                user_id=user_uuid,
                normalized_merchant=norm_m,
                display_merchant=merchant.strip()[:160],
                category_id=cat.id,
                source="user_confirmed",
                version=1,
            )
            db.add(pref)
        db.flush()
    return {
        "status": "saved",
        "normalized_merchant": norm_m,
        "display_merchant": merchant.strip()[:160],
        "category_slug": cat.slug,
        "category_name": cat.name,
        "note": "Applies to future suggestions only; historical transactions are unchanged.",
    }


@mcp.tool(
    name="list_merchant_preferences",
    description="List the authenticated user's saved merchant-category preferences.",
    annotations=READ_ANNOTATIONS,
)
async def list_merchant_preferences(
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        rows = (
            db.execute(
                select(MerchantCategoryPreference)
                .options(joinedload(MerchantCategoryPreference.category))
                .where(MerchantCategoryPreference.user_id == user_uuid)
                .order_by(MerchantCategoryPreference.display_merchant.asc())
            )
            .scalars()
            .all()
        )
    return {
        "preferences": [
            {
                "id": str(r.id),
                "normalized_merchant": r.normalized_merchant,
                "display_merchant": r.display_merchant,
                "category_slug": r.category.slug,
                "category_name": r.category.name,
                "source": r.source,
                "version": int(r.version),
            }
            for r in rows
        ]
    }


@mcp.tool(
    name="create_receipt_draft",
    description="Store a validated OCR receipt draft (metadata only, no raw file bytes) for user review prior to approval.",
    annotations=WRITE_ANNOTATIONS,
)
async def create_receipt_draft(
    content_sha256: str,
    file_kind: Literal["jpeg", "png", "webp", "pdf"],
    page_count: int = 1,
    merchant: str = "",
    occurred_on: str | None = None,
    occurred_time: str | None = None,
    amount_inr: str | int | None = None,
    currency: str = "INR",
    tax_inr: str | int | None = None,
    invoice_id: str = "",
    suggested_category_slug: str = "other",
    category_explanation: str = "",
    extraction_method: str = "ocr_deterministic",
    field_status: dict[str, Any] | None = None,
    evidence: dict[str, Any] | None = None,
    warnings: list[Any] | None = None,
    ocr_text_excerpt: str = "",
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    user_uuid = uuid.UUID(claims.user_id)
    if len(content_sha256.strip()) != 64:
        raise ServerApplicationError("INVALID_HASH", "content_sha256 must be a 64-character hex SHA-256 digest.")
    if page_count < 1 or page_count > 3:
        raise ServerApplicationError("INVALID_PAGES", "page_count must be between 1 and 3.")

    parsed_date: date | None = None
    if occurred_on:
        try:
            parsed_date = parse_iso_date(occurred_on)
        except ValueError:
            parsed_date = None

    amount_paise: int | None = None
    if amount_inr is not None and str(amount_inr).strip():
        try:
            amount_paise = parse_inr_to_paise(amount_inr)
        except MoneyValidationError:
            amount_paise = None

    tax_paise: int | None = None
    if tax_inr is not None and str(tax_inr).strip():
        try:
            tax_paise = parse_inr_to_paise(tax_inr, allow_zero=True)
        except MoneyValidationError:
            tax_paise = None

    norm_merch = normalize_merchant_name(merchant)
    with open_server_transaction(claims.user_id) as db:
        # Refine suggestion using authenticated user's merchant preferences in PostgreSQL
        prefs = _load_user_merchant_prefs(db, user_uuid)
        cats = _load_user_category_list(db, user_uuid)
        sug = suggest_category_hybrid(
            merchant=merchant,
            description=ocr_text_excerpt[:400],
            user_preferences=prefs,
            available_categories=cats,
            llm_suggestion=(suggested_category_slug, category_explanation)
            if suggested_category_slug and suggested_category_slug != "other"
            else None,
        )
        draft = ReceiptDraft(
            id=uuid.uuid4(),
            user_id=user_uuid,
            content_sha256=content_sha256.strip().lower(),
            file_kind=file_kind,
            page_count=page_count,
            status="draft",
            merchant=merchant.strip()[:160],
            normalized_merchant=norm_merch,
            occurred_on=parsed_date,
            occurred_time=occurred_time[:16] if occurred_time else None,
            amount_paise=amount_paise,
            currency=(currency or "INR").strip().upper()[:12],
            tax_paise=tax_paise,
            invoice_id=invoice_id.strip()[:120],
            suggested_category_slug=sug.category_slug,
            category_explanation=sug.explanation[:240],
            extraction_method=extraction_method[:32],
            field_status_json=dict(field_status or {}),
            evidence_json=dict(evidence or {}),
            warnings_json=list(warnings or [])[:15],
            ocr_text_excerpt=ocr_text_excerpt[:4000],
            expires_at=datetime.now(IST_TZ) + timedelta(hours=24),
            version=1,
        )
        db.add(draft)
        db.flush()
        db.refresh(draft)
        dup_info = _check_duplicate_in_db(
            db,
            user_uuid,
            content_sha256=draft.content_sha256,
            normalized_merchant=draft.normalized_merchant,
            invoice_id=draft.invoice_id,
            occurred_on=draft.occurred_on,
            amount_paise=int(draft.amount_paise) if draft.amount_paise is not None else None,
            exclude_draft_id=draft.id,
        )
        draft_dict = _draft_to_dict(draft)
    return {"draft": draft_dict, "duplicates": dup_info}


@mcp.tool(
    name="get_receipt_draft",
    description="Retrieve a receipt draft owned by the authenticated user along with duplicate check status.",
    annotations=READ_ANNOTATIONS,
)
async def get_receipt_draft(
    draft_id: str,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    try:
        did = uuid.UUID(draft_id)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_ID", "Invalid draft_id UUID.") from exc
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        draft = db.execute(
            select(ReceiptDraft).where(ReceiptDraft.id == did, ReceiptDraft.user_id == user_uuid)
        ).scalar_one_or_none()
        if draft is None:
            raise ServerApplicationError("NOT_FOUND", "Receipt draft not found.")
        dup_info = _check_duplicate_in_db(
            db,
            user_uuid,
            content_sha256=draft.content_sha256,
            normalized_merchant=draft.normalized_merchant,
            invoice_id=draft.invoice_id,
            occurred_on=draft.occurred_on,
            amount_paise=int(draft.amount_paise) if draft.amount_paise is not None else None,
            exclude_draft_id=draft.id,
        )
        draft_dict = _draft_to_dict(draft)
    return {"draft": draft_dict, "duplicates": dup_info}


@mcp.tool(
    name="list_receipt_drafts",
    description="List receipt drafts belonging to the authenticated user.",
    annotations=READ_ANNOTATIONS,
)
async def list_receipt_drafts(
    status: str | None = None,
    limit: int = 30,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    user_uuid = uuid.UUID(claims.user_id)
    lim = min(max(limit, 1), 100)
    with open_server_transaction(claims.user_id) as db:
        stmt = select(ReceiptDraft).where(ReceiptDraft.user_id == user_uuid)
        if status and status in ("draft", "confirmed", "cancelled", "expired"):
            stmt = stmt.where(ReceiptDraft.status == status)
        rows = db.execute(stmt.order_by(ReceiptDraft.created_at.desc()).limit(lim)).scalars().all()
    return {"drafts": [_draft_to_dict(r) for r in rows], "count": len(rows)}


@mcp.tool(
    name="update_receipt_draft",
    description="Update reviewed fields on a receipt draft. Increments version (invalidating any prior unexecuted approval proposal).",
    annotations=WRITE_ANNOTATIONS,
)
async def update_receipt_draft(
    draft_id: str,
    expected_version: int,
    merchant: str | None = None,
    occurred_on: str | None = None,
    amount_inr: str | int | None = None,
    currency: str | None = None,
    invoice_id: str | None = None,
    category_slug: str | None = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    try:
        did = uuid.UUID(draft_id)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_ID", "Invalid draft_id UUID.") from exc
    user_uuid = uuid.UUID(claims.user_id)

    with open_server_transaction(claims.user_id) as db:
        draft = db.execute(
            select(ReceiptDraft)
            .where(ReceiptDraft.id == did, ReceiptDraft.user_id == user_uuid)
            .with_for_update()
        ).scalar_one_or_none()
        if draft is None:
            raise ServerApplicationError("NOT_FOUND", "Receipt draft not found.")
        if draft.status != "draft":
            raise ServerApplicationError("DRAFT_IMMUTABLE", f"Cannot edit receipt draft in status '{draft.status}'.")
        if draft.expires_at <= datetime.now(timezone.utc):
            raise ServerApplicationError("DRAFT_EXPIRED", "Receipt draft has expired; please upload the receipt again.")
        if draft.version != expected_version:
            raise ServerApplicationError("STALE_DRAFT_VERSION", f"Expected version {expected_version}, got {draft.version}.")

        if merchant is not None:
            draft.merchant = merchant.strip()[:160]
            draft.normalized_merchant = normalize_merchant_name(draft.merchant)
        if occurred_on is not None:
            try:
                draft.occurred_on = parse_iso_date(occurred_on)
            except ValueError as exc:
                raise ServerApplicationError("INVALID_DATE", str(exc)) from exc
        if amount_inr is not None:
            draft.amount_paise = _parse_amount(amount_inr)
        if currency is not None:
            cur_u = currency.strip().upper()[:12]
            if cur_u != "INR":
                raise ServerApplicationError("UNSUPPORTED_CURRENCY", "Only INR is supported for confirmed transactions.")
            draft.currency = "INR"
        if invoice_id is not None:
            draft.invoice_id = invoice_id.strip()[:120]
        if category_slug is not None:
            cat = _resolve_category(db, user_uuid, category_slug)
            draft.suggested_category_slug = cat.slug
            draft.category_explanation = "Manually selected by user during receipt review."

        draft.version += 1
        db.flush()
        db.refresh(draft)
        dup_info = _check_duplicate_in_db(
            db,
            user_uuid,
            content_sha256=draft.content_sha256,
            normalized_merchant=draft.normalized_merchant,
            invoice_id=draft.invoice_id,
            occurred_on=draft.occurred_on,
            amount_paise=int(draft.amount_paise) if draft.amount_paise is not None else None,
            exclude_draft_id=draft.id,
        )
        draft_dict = _draft_to_dict(draft)
    return {"draft": draft_dict, "duplicates": dup_info}


@mcp.tool(
    name="delete_receipt_draft",
    description="Cancel/discard a draft receipt without creating any transaction (safe retry allowed).",
    annotations=DELETE_ANNOTATIONS,
)
async def delete_receipt_draft(
    draft_id: str,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    try:
        did = uuid.UUID(draft_id)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_ID", "Invalid draft_id UUID.") from exc
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        draft = db.execute(
            select(ReceiptDraft)
            .where(ReceiptDraft.id == did, ReceiptDraft.user_id == user_uuid)
            .with_for_update()
        ).scalar_one_or_none()
        if draft is None:
            raise ServerApplicationError("NOT_FOUND", "Receipt draft not found.")
        if draft.status == "confirmed":
            raise ServerApplicationError("DRAFT_CONFIRMED", "Confirmed receipt drafts cannot be cancelled.")
        draft.status = "cancelled"
        draft.version += 1
    return {"status": "cancelled", "draft_id": str(did)}


@mcp.tool(
    name="check_receipt_duplicate",
    description="Check whether a receipt file hash, merchant/invoice ID, or date/amount matches an existing transaction owned by the user.",
    annotations=READ_ANNOTATIONS,
)
async def check_receipt_duplicate(
    content_sha256: str = "",
    merchant: str = "",
    invoice_id: str = "",
    occurred_on: str | None = None,
    amount_inr: str | int | None = None,
    exclude_draft_id: str | None = None,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    user_uuid = uuid.UUID(claims.user_id)
    dt: date | None = None
    if occurred_on:
        try:
            dt = parse_iso_date(occurred_on)
        except ValueError:
            dt = None
    amt_p: int | None = None
    if amount_inr is not None and str(amount_inr).strip():
        try:
            amt_p = parse_inr_to_paise(amount_inr)
        except MoneyValidationError:
            amt_p = None
    ex_id: uuid.UUID | None = None
    if exclude_draft_id:
        try:
            ex_id = uuid.UUID(exclude_draft_id)
        except ValueError:
            ex_id = None

    with open_server_transaction(claims.user_id) as db:
        return _check_duplicate_in_db(
            db,
            user_uuid,
            content_sha256=content_sha256.strip().lower(),
            normalized_merchant=normalize_merchant_name(merchant),
            invoice_id=invoice_id.strip()[:120],
            occurred_on=dt,
            amount_paise=amt_p,
            exclude_draft_id=ex_id,
        )


@mcp.tool(
    name="commit_receipt_transaction",
    description="Create a verified transaction from a reviewed receipt draft with duplicate-hash prevention. Requires confirmed human approval.",
    annotations=WRITE_ANNOTATIONS,
)
async def commit_receipt_transaction(
    draft_id: str,
    expected_version: int,
    amount_inr: Annotated[str | int, Field(description="Confirmed INR RUPEE decimal string (NEVER paise), e.g. '450.50'.")],
    category_slug: str,
    occurred_on: str,
    merchant: str = "",
    description: str = "",
    invoice_id: str = "",
    remember_merchant_preference: bool = False,
    ctx: Context[Any, Any] | None = None,
) -> dict[str, Any]:
    claims = authenticate_server_context(SERVER_NAME)
    approval_id, idempotency_key = extract_approval_metadata(ctx)

    try:
        did = uuid.UUID(draft_id)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_ID", "Invalid draft_id UUID.") from exc

    amount_paise = _parse_amount(amount_inr)
    try:
        parsed_date = parse_iso_date(occurred_on)
    except ValueError as exc:
        raise ServerApplicationError("INVALID_DATE", str(exc)) from exc

    clean_cat = category_slug.strip().lower()
    clean_merch = merchant.strip()[:160]
    clean_desc = description.strip()[:500]
    clean_inv = invoice_id.strip()[:120]

    canonical_params = {
        "draft_id": str(did),
        "expected_version": int(expected_version),
        "amount_paise": amount_paise,
        "category_slug": clean_cat,
        "occurred_on": parsed_date.isoformat(),
        "merchant": clean_merch,
        "description": clean_desc,
        "invoice_id": clean_inv,
        "remember_merchant_preference": bool(remember_merchant_preference),
    }

    with open_server_transaction(claims.user_id) as db:
        user_uuid = uuid.UUID(claims.user_id)
        draft = db.execute(
            select(ReceiptDraft)
            .where(ReceiptDraft.id == did, ReceiptDraft.user_id == user_uuid)
            .with_for_update()
        ).scalar_one_or_none()

        approval, cached = consume_confirmed_approval(
            db,
            claims=claims,
            server_name=SERVER_NAME,
            tool_name="commit_receipt_transaction",
            canonical_params=canonical_params,
            approval_id_str=approval_id,
            idempotency_key=idempotency_key,
            target_record_id=did,
            target_version=draft.version if draft is not None else None,
        )
        if cached is not None:
            return cached
        assert approval is not None

        if draft is None:
            raise ServerApplicationError("NOT_FOUND", "Receipt draft not found.")
        if draft.status != "draft":
            raise ServerApplicationError("DRAFT_NOT_ACTIVE", f"Receipt draft is already '{draft.status}'.")
        if draft.expires_at <= datetime.now(timezone.utc):
            raise ServerApplicationError(
                "DRAFT_EXPIRED", "Receipt draft has expired; please upload the receipt again."
            )
        if draft.version != expected_version:
            raise ServerApplicationError(
                "STALE_DRAFT_VERSION",
                f"Receipt draft changed (expected v{expected_version}, actual v{draft.version}); please review and re-approve.",
            )
        if draft.currency != "INR":
            raise ServerApplicationError(
                "UNSUPPORTED_CURRENCY",
                "Foreign currency receipt requires explicit INR confirmation before saving.",
            )

        # Check exact duplicate fingerprint atomically
        existing_hash = db.execute(
            select(ReceiptMetadata).where(
                ReceiptMetadata.user_id == user_uuid,
                ReceiptMetadata.content_sha256 == draft.content_sha256,
            )
        ).scalar_one_or_none()
        if existing_hash is not None:
            raise ServerApplicationError(
                "DUPLICATE_RECEIPT",
                "This exact receipt file has already been confirmed and recorded as a transaction.",
            )

        cat = _resolve_category(db, user_uuid, clean_cat)
        if cat.kind == "income":
            raise ServerApplicationError("CATEGORY_TYPE_MISMATCH", "Receipts must use an expense category.")

        tx = Transaction(
            id=uuid.uuid4(),
            user_id=user_uuid,
            category_id=cat.id,
            tx_type="expense",
            amount_paise=amount_paise,
            currency="INR",
            occurred_on=parsed_date,
            occurred_at=datetime.combine(parsed_date, time(12, 0), tzinfo=IST_TZ),
            merchant=clean_merch,
            description=clean_desc or (f"Receipt {clean_inv}" if clean_inv else "Uploaded receipt"),
            source="receipt",
            version=1,
        )
        db.add(tx)
        db.flush()

        norm_m = normalize_merchant_name(clean_merch)
        meta = ReceiptMetadata(
            id=uuid.uuid4(),
            user_id=user_uuid,
            transaction_id=tx.id,
            draft_id=draft.id,
            content_sha256=draft.content_sha256,
            normalized_merchant=norm_m,
            invoice_id=clean_inv,
            tax_paise=draft.tax_paise,
            currency="INR",
        )
        db.add(meta)

        draft.status = "confirmed"
        draft.linked_transaction_id = tx.id
        draft.merchant = clean_merch
        draft.normalized_merchant = norm_m
        draft.occurred_on = parsed_date
        draft.amount_paise = amount_paise
        draft.invoice_id = clean_inv
        draft.suggested_category_slug = cat.slug
        draft.version += 1

        if remember_merchant_preference and norm_m:
            pref = db.execute(
                select(MerchantCategoryPreference).where(
                    MerchantCategoryPreference.user_id == user_uuid,
                    MerchantCategoryPreference.normalized_merchant == norm_m,
                )
            ).scalar_one_or_none()
            if pref is not None:
                pref.category_id = cat.id
                pref.display_merchant = clean_merch
                pref.version += 1
            else:
                db.add(
                    MerchantCategoryPreference(
                        id=uuid.uuid4(),
                        user_id=user_uuid,
                        normalized_merchant=norm_m,
                        display_merchant=clean_merch,
                        category_id=cat.id,
                        source="user_confirmed",
                        version=1,
                    )
                )

        try:
            db.flush()
        except IntegrityError as exc:
            raise ServerApplicationError(
                "DUPLICATE_RECEIPT",
                "Duplicate receipt fingerprint or merchant invoice detected concurrently.",
            ) from exc

        db.refresh(tx)
        tx.category = cat
        response_payload = {
            "status": "committed",
            "transaction": _tx_to_dict(tx),
            "draft_id": str(draft.id),
        }
        record_idempotency_and_audit(
            db,
            claims=claims,
            approval=approval,
            idempotency_key=idempotency_key,
            server_name=SERVER_NAME,
            tool_name="commit_receipt_transaction",
            canonical_params=canonical_params,
            response_payload=response_payload,
            resource_type="receipt_transaction",
            resource_id=str(tx.id),
        )

    await _notify_tx_updated(ctx)
    return response_payload


@mcp.resource(
    "finance://receipts/drafts",
    name="receipt_drafts",
    title="Pending Receipt Drafts",
    description="Authenticated user's receipt drafts awaiting review or recently confirmed.",
    mime_type="application/json",
)
async def receipt_drafts_resource() -> str:
    data = await list_receipt_drafts(status="draft", limit=25)
    return json.dumps(data, indent=2)


@mcp.resource(
    "finance://transactions/current-month",
    name="current_month_transactions",
    title="Current Month Transactions",
    description="Authenticated user's transactions for the current calendar month in Asia/Kolkata.",
    mime_type="application/json",
)
async def current_month_transactions_resource() -> str:
    claims = authenticate_server_context(SERVER_NAME)
    today = current_ist_date()
    start_d, end_excl = calendar_month_bounds(today.year, today.month)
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
                .order_by(Transaction.occurred_on.desc(), Transaction.created_at.desc())
            )
            .scalars()
            .all()
        )
    payload = {
        "month": f"{today.year:04d}-{today.month:02d}",
        "timezone": "Asia/Kolkata",
        "currency": "INR",
        "count": len(rows),
        "transactions": [_tx_to_dict(r) for r in rows],
    }
    return json.dumps(payload, indent=2)


@mcp.resource(
    "finance://categories",
    name="categories",
    title="Finance Categories",
    description="Available INR income and expense categories for the authenticated user.",
    mime_type="application/json",
)
async def categories_resource() -> str:
    claims = authenticate_server_context(SERVER_NAME)
    user_uuid = uuid.UUID(claims.user_id)
    with open_server_transaction(claims.user_id) as db:
        rows = (
            db.execute(
                select(Category)
                .where((Category.user_id == user_uuid) | (Category.user_id.is_(None)))
                .order_by(Category.kind.asc(), Category.name.asc())
            )
            .scalars()
            .all()
        )
    payload = {
        "categories": [
            {"id": str(c.id), "slug": c.slug, "name": c.name, "kind": c.kind, "is_system": c.is_system}
            for c in rows
        ]
    }
    return json.dumps(payload, indent=2)


def create_http_app(*, host: str = "127.0.0.1", port: int = 8101, path: str = "/mcp"):
    return build_streamable_http_app(
        mcp, server_name=SERVER_NAME, host=host, port=port, streamable_http_path=path
    )


def main() -> None:
    run_mcp_server(mcp, server_name=SERVER_NAME, default_port=8101, logger=logger)


if __name__ == "__main__":
    main()
