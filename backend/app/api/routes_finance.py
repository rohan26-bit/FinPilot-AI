# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Authenticated financial presentation endpoints orchestrated strictly through MCP clients."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from backend.app.api.deps import AppServices, get_services
from backend.app.auth.service import AuthenticatedPrincipal, get_current_principal, require_csrf
from backend.app.mcp_clients.client_manager import MCPHostError, MCPServerUnavailableError
from shared.finance.dates import current_ist_date, parse_month_string

router = APIRouter(prefix="/api", tags=["finance"])


def _normalize_month_param(month: str | None) -> str:
    if not month:
        today = current_ist_date()
        return f"{today.year:04d}-{today.month:02d}"
    try:
        y, m = parse_month_string(month.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return f"{y:04d}-{m:02d}"


class ProposeAddTransactionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    tx_type: Literal["income", "expense", "refund"] = "expense"
    amount_inr: str | int
    category_slug: str = Field(..., min_length=1, max_length=48)
    occurred_on: str
    merchant: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=500)


class ProposeUpdateTransactionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_version: int = Field(..., ge=1)
    tx_type: Literal["income", "expense", "refund"] | None = None
    amount_inr: str | int | None = None
    category_slug: str | None = Field(default=None, min_length=1, max_length=48)
    occurred_on: str | None = Field(default=None, max_length=16)
    merchant: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=500)


class ProposeCategorizeTransactionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_version: int = Field(..., ge=1)
    category_slug: str = Field(..., min_length=1, max_length=48)


class ProposeDeleteTransactionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(..., ge=1)


class ProposeCreateBudgetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    category_slug: str = Field(..., min_length=1, max_length=48)
    limit_inr: str | int
    month: str | None = None
    notes: str = Field(default="", max_length=300)


class ProposeUpdateBudgetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_version: int = Field(..., ge=1)
    limit_inr: str | int | None = None
    notes: str | None = Field(default=None, max_length=300)


async def _mcp_call(
    services: AppServices,
    principal: AuthenticatedPrincipal,
    server_name: str,
    tool_name: str,
    arguments: dict[str, object],
) -> dict[str, object]:
    try:
        return await services.mcp_manager.call_tool(
            user_id=principal.user_id,
            session_id=principal.session_id,
            server_name=server_name,
            tool_name=tool_name,
            arguments=arguments,
        )
    except MCPServerUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except MCPHostError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/categories")
async def get_categories(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    try:
        res = await services.mcp_manager.read_resource(
            user_id=principal.user_id,
            session_id=principal.session_id,
            uri="finance://categories",
        )
        contents = res.get("contents") or []
        if contents and isinstance(contents[0], dict):
            return contents[0]
        return {"categories": []}
    except MCPServerUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except MCPHostError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/dashboard")
async def get_dashboard(
    month: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    import asyncio

    target_month = _normalize_month_param(month)
    y, m = int(target_month[:4]), int(target_month[5:7])
    prev_y, prev_m = (y - 1, 12) if m == 1 else (y, m - 1)
    prev_month = f"{prev_y:04d}-{prev_m:02d}"

    monthly, budgets, recent, comparison, overview, upcoming, alerts, unusual = await asyncio.gather(
        _mcp_call(services, principal, "analytics", "get_monthly_expenses", {"month": target_month}),
        _mcp_call(services, principal, "budgets", "get_budget_summary", {"month": target_month}),
        _mcp_call(
            services,
            principal,
            "transactions",
            "get_transactions",
            {"page": 1, "page_size": 8, "month": target_month},
        ),
        _mcp_call(
            services,
            principal,
            "analytics",
            "compare_monthly_expenses",
            {"month_a": prev_month, "month_b": target_month},
        ),
        _mcp_call(
            services,
            principal,
            "analytics",
            "get_overview_metrics",
            {"month": target_month, "months_back": 6},
        ),
        _mcp_call(
            services,
            principal,
            "analytics",
            "get_upcoming_recurring_payments",
            {"days_ahead": 30},
        ),
        _mcp_call(
            services,
            principal,
            "budgets",
            "get_budget_alerts",
            {"month": target_month, "unread_only": False},
        ),
        _mcp_call(
            services,
            principal,
            "analytics",
            "detect_unusual_transactions",
            {"lookback_days": 180, "month": target_month},
        ),
    )
    return {
        "month": target_month,
        "previous_month": prev_month,
        "monthly_summary": monthly,
        "budget_summary": budgets,
        "recent_transactions": recent.get("items", []),
        "comparison": comparison,
        "overview_metrics": overview,
        "upcoming_recurring": upcoming,
        "budget_alerts": alerts,
        "unusual_summary": unusual,
    }


@router.get("/transactions")
async def list_transactions(
    month: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    category_slug: str | None = None,
    category_slugs: list[str] | None = Query(default=None),
    tx_type: Literal["income", "expense", "refund"] | None = None,
    min_amount_inr: str | None = None,
    max_amount_inr: str | None = None,
    gt_amount_inr: str | None = None,
    lt_amount_inr: str | None = None,
    merchant: str | None = None,
    description_search: str | None = None,
    search_text: str | None = None,
    sort_by: Literal["occurred_on", "amount_paise"] = "occurred_on",
    sort_order: Literal["asc", "desc"] = "desc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    args: dict[str, object] = {
        "page": page,
        "page_size": page_size,
        "sort_by": sort_by,
        "sort_order": sort_order,
    }
    if month:
        args["month"] = _normalize_month_param(month)
    if start_date:
        args["start_date"] = start_date
    if end_date:
        args["end_date"] = end_date
    if category_slug:
        args["category_slug"] = category_slug
    if category_slugs:
        args["category_slugs"] = category_slugs
    if tx_type:
        args["tx_type"] = tx_type
    if min_amount_inr:
        args["min_amount_inr"] = min_amount_inr
    if max_amount_inr:
        args["max_amount_inr"] = max_amount_inr
    if gt_amount_inr:
        args["gt_amount_inr"] = gt_amount_inr
    if lt_amount_inr:
        args["lt_amount_inr"] = lt_amount_inr
    if merchant:
        args["merchant"] = merchant
    if description_search:
        args["description_search"] = description_search
    if search_text:
        args["search_text"] = search_text

    return await _mcp_call(services, principal, "transactions", "filter_transactions", args)


@router.post("/transactions/propose")
async def propose_add_transaction(
    body: ProposeAddTransactionRequest,
    principal: AuthenticatedPrincipal = Depends(require_csrf),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    dto = services.approval_service.create_pending_approval(
        user_id=principal.user_id,
        session_id=principal.session_id,
        server_name="transactions",
        tool_name="add_transaction",
        raw_params={**body.model_dump(), "source": "manual"},
    )
    return {"approval": dto.model_dump(mode="json")}


@router.post("/transactions/{tx_id}/propose-update")
async def propose_update_transaction(
    tx_id: str,
    body: ProposeUpdateTransactionRequest,
    principal: AuthenticatedPrincipal = Depends(require_csrf),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    params = {"transaction_id": tx_id, **body.model_dump(exclude_none=True)}
    dto = services.approval_service.create_pending_approval(
        user_id=principal.user_id,
        session_id=principal.session_id,
        server_name="transactions",
        tool_name="update_transaction",
        raw_params=params,
    )
    return {"approval": dto.model_dump(mode="json")}


@router.post("/transactions/{tx_id}/propose-categorize")
async def propose_categorize_transaction(
    tx_id: str,
    body: ProposeCategorizeTransactionRequest,
    principal: AuthenticatedPrincipal = Depends(require_csrf),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    dto = services.approval_service.create_pending_approval(
        user_id=principal.user_id,
        session_id=principal.session_id,
        server_name="transactions",
        tool_name="categorize_transaction",
        raw_params={"transaction_id": tx_id, **body.model_dump()},
    )
    return {"approval": dto.model_dump(mode="json")}


@router.post("/transactions/{tx_id}/propose-delete")
async def propose_delete_transaction(
    tx_id: str,
    body: ProposeDeleteTransactionRequest,
    principal: AuthenticatedPrincipal = Depends(require_csrf),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    dto = services.approval_service.create_pending_approval(
        user_id=principal.user_id,
        session_id=principal.session_id,
        server_name="transactions",
        tool_name="delete_transaction",
        raw_params={"transaction_id": tx_id, **body.model_dump()},
    )
    return {"approval": dto.model_dump(mode="json")}


@router.get("/budgets")
async def get_budgets(
    month: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    args: dict[str, object] = {}
    if month:
        args["month"] = _normalize_month_param(month)
    return await _mcp_call(services, principal, "budgets", "get_budget_summary", args)


@router.post("/budgets/propose")
async def propose_create_budget(
    body: ProposeCreateBudgetRequest,
    principal: AuthenticatedPrincipal = Depends(require_csrf),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    dto = services.approval_service.create_pending_approval(
        user_id=principal.user_id,
        session_id=principal.session_id,
        server_name="budgets",
        tool_name="create_budget",
        raw_params=body.model_dump(),
    )
    return {"approval": dto.model_dump(mode="json")}


@router.post("/budgets/{budget_id}/propose-update")
async def propose_update_budget(
    budget_id: str,
    body: ProposeUpdateBudgetRequest,
    principal: AuthenticatedPrincipal = Depends(require_csrf),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    dto = services.approval_service.create_pending_approval(
        user_id=principal.user_id,
        session_id=principal.session_id,
        server_name="budgets",
        tool_name="update_budget",
        raw_params={"budget_id": budget_id, **body.model_dump(exclude_none=True)},
    )
    return {"approval": dto.model_dump(mode="json")}


@router.get("/analytics/report")
async def get_monthly_report(
    month: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    target_month = _normalize_month_param(month)
    result = await services.workflow_coordinator.run_monthly_report(
        user_id=principal.user_id,
        session_id=principal.session_id,
        month=target_month,
    )
    if result.get("partial_failure"):
        failed_servers = sorted((result.get("errors") or {}).keys())
        raise HTTPException(
            status_code=503,
            detail=(
                "Monthly report is temporarily incomplete because one or more finance services "
                f"are unavailable ({', '.join(failed_servers) or 'unknown'})."
            ),
        )
    return result


@router.get("/analytics/compare")
async def compare_months(
    month_a: str,
    month_b: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    norm_a = _normalize_month_param(month_a)
    norm_b = _normalize_month_param(month_b)
    return await _mcp_call(
        services,
        principal,
        "analytics",
        "compare_monthly_expenses",
        {"month_a": norm_a, "month_b": norm_b},
    )


@router.get("/analytics/anomalies")
async def get_anomalies(
    lookback_days: int = Query(default=180, ge=7, le=730),
    month: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    args: dict[str, object] = {"lookback_days": lookback_days}
    if month:
        args["month"] = _normalize_month_param(month)
    return await _mcp_call(services, principal, "analytics", "detect_unusual_transactions", args)


@router.get("/analytics/overview")
async def get_analytics_overview(
    month: str | None = None,
    months_back: int = Query(default=6, ge=1, le=24),
    start_date: str | None = None,
    end_date: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    args: dict[str, object] = {"months_back": months_back}
    if month:
        args["month"] = _normalize_month_param(month)
    if start_date and end_date:
        args["start_date"] = start_date
        args["end_date"] = end_date
    return await _mcp_call(services, principal, "analytics", "get_overview_metrics", args)


@router.get("/analytics/daily")
async def get_analytics_daily(
    month: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    args: dict[str, object] = {}
    if start_date and end_date:
        args["start_date"] = start_date
        args["end_date"] = end_date
    elif month:
        args["month"] = _normalize_month_param(month)
    return await _mcp_call(services, principal, "analytics", "get_daily_spending", args)


@router.get("/analytics/merchants")
async def get_analytics_merchants(
    limit: int = Query(default=10, ge=1, le=25),
    month: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    args: dict[str, object] = {"limit": limit}
    if start_date and end_date:
        args["start_date"] = start_date
        args["end_date"] = end_date
    elif month:
        args["month"] = _normalize_month_param(month)
    return await _mcp_call(services, principal, "analytics", "get_merchant_rankings", args)
