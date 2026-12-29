# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Canonical monthly financial report builder orchestrated strictly through MCP tools.

Guarantees:
- Zero direct financial database queries from the host or reporting builder.
- Exhaustive pagination across ALL transactions in the requested month with count
  consistency verification (never silently truncates transactions).
- Explicit IncompleteReportError if any mandatory MCP capability fails or counts diverge.
- Shared canonical structure across on-screen report preview, PDF export, and Excel export.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from backend.app.mcp_clients.client_manager import (
    MCPHostError,
    MCPHostManager,
    MCPServerUnavailableError,
)
from shared.finance.dates import IST_TZ, parse_month_string
from shared.finance.money import format_inr


class IncompleteReportError(RuntimeError):
    """Raised when a canonical report cannot be assembled reliably across MCP servers."""


def _prev_month(year: int, month: int) -> str:
    py, pm = (year - 1, 12) if month == 1 else (year, month - 1)
    return f"{py:04d}-{pm:02d}"


async def _fetch_all_month_transactions(
    mcp_manager: MCPHostManager,
    *,
    user_id: str,
    session_id: str,
    month_str: str,
    page_size: int = 100,
    max_pages: int = 50,
) -> list[dict[str, Any]]:
    """Exhaustively paginate transactions for a month and verify zero silent truncation."""
    collected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    expected_total: int | None = None

    for page in range(1, max_pages + 1):
        res = await mcp_manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="filter_transactions",
            arguments={
                "month": month_str,
                "sort_by": "occurred_on",
                "sort_order": "asc",
                "page": page,
                "page_size": page_size,
            },
        )
        if expected_total is None:
            expected_total = int(res.get("total_count", 0))
        elif int(res.get("total_count", 0)) != expected_total:
            raise IncompleteReportError(
                "Transaction count changed while generating report; please retry for a consistent snapshot."
            )

        items = res.get("items") or []
        for item in items:
            tid = str(item.get("id", ""))
            if tid and tid not in seen_ids:
                seen_ids.add(tid)
                collected.append(item)

        if len(collected) >= expected_total or not items:
            break

    if expected_total is not None and len(collected) != expected_total:
        raise IncompleteReportError(
            f"Report incomplete: expected {expected_total} transactions for {month_str}, retrieved {len(collected)}."
        )
    return collected


async def build_canonical_monthly_report(
    *,
    mcp_manager: MCPHostManager,
    user_id: str,
    session_id: str,
    user_full_name: str,
    user_email: str,
    month: str,
) -> dict[str, Any]:
    """Assemble the single authoritative monthly report dict from MCP servers."""
    year, mon = parse_month_string(month)
    month_str = f"{year:04d}-{mon:02d}"
    prev_month_str = _prev_month(year, mon)

    try:
        (
            report_res,
            budget_res,
            comparison_res,
            overview_res,
            recurring_res,
            unusual_res,
            all_txs,
        ) = await asyncio.gather(
            mcp_manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="analytics",
                tool_name="generate_monthly_report",
                arguments={"month": month_str},
            ),
            mcp_manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="budgets",
                tool_name="get_budget_summary",
                arguments={"month": month_str},
            ),
            mcp_manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="analytics",
                tool_name="compare_monthly_expenses",
                arguments={"month_a": prev_month_str, "month_b": month_str},
            ),
            mcp_manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="analytics",
                tool_name="get_overview_metrics",
                arguments={"month": month_str, "months_back": 6},
            ),
            mcp_manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="analytics",
                tool_name="detect_recurring_expenses",
                arguments={"lookback_days": 365},
            ),
            mcp_manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="analytics",
                tool_name="detect_unusual_transactions",
                arguments={"lookback_days": 180, "month": month_str},
            ),
            _fetch_all_month_transactions(
                mcp_manager,
                user_id=user_id,
                session_id=session_id,
                month_str=month_str,
            ),
        )
    except (MCPServerUnavailableError, MCPHostError, IncompleteReportError) as exc:
        raise IncompleteReportError(f"Unable to build complete report for {month_str}: {exc}") from exc

    summary = report_res.get("summary") or {}
    # Verify summary transaction count matches exhaustively paginated list (consistency snapshot!)
    reported_tx_count = int(summary.get("transaction_count", 0))
    if reported_tx_count != len(all_txs):
        raise IncompleteReportError(
            f"Snapshot consistency mismatch for {month_str}: analytics reported {reported_tx_count} "
            f"transactions while transactions server returned {len(all_txs)}. Please retry."
        )

    # Sort deterministically by date, then type, then merchant
    all_txs.sort(key=lambda t: (str(t.get("occurred_on", "")), str(t.get("tx_type", "")), str(t.get("merchant", ""))))

    # Distinguish unbudgeted spending categories from budgeted overruns
    budget_items = budget_res.get("budgets") or []
    budgeted_slugs = {str(b.get("category_slug", "")) for b in budget_items}
    unbudgeted_categories = [
        c for c in (report_res.get("categories") or []) if str(c.get("category_slug", "")) not in budgeted_slugs
    ]

    generated_at = datetime.now(IST_TZ).strftime("%Y-%m-%d %H:%M IST")

    return {
        "schema_version": "2.0",
        "month": month_str,
        "previous_month": prev_month_str,
        "currency": "INR",
        "timezone": "Asia/Kolkata",
        "generated_at_ist": generated_at,
        "user": {
            "display_name": user_full_name,
            "email": user_email,
        },
        "data_disclaimer": (
            "Figures reflect recorded INR transactions in FinPilot AI as of the generation timestamp. "
            "Recorded balances are not verified bank balances. Recurring payment schedules and unusual "
            "spending flags are deterministic analytical estimates for human review only — never confirmed fraud "
            "or financial advice."
        ),
        "summary": {
            **summary,
            "lifetime_recorded_balance_paise": int(overview_res.get("lifetime_recorded_balance_paise", 0)),
            "lifetime_recorded_balance_inr_formatted": overview_res.get(
                "lifetime_recorded_balance_inr_formatted", format_inr(0)
            ),
            "recorded_balance_note": overview_res.get("recorded_balance_note", ""),
        },
        "comparison": comparison_res,
        "categories": report_res.get("categories") or [],
        "budgets": {
            "total_limit_paise": int(budget_res.get("total_limit_paise", 0)),
            "total_limit_inr_formatted": budget_res.get("total_limit_inr_formatted", format_inr(0)),
            "total_budgeted_net_spent_paise": int(budget_res.get("total_budgeted_net_spent_paise", 0)),
            "total_budgeted_net_spent_inr_formatted": budget_res.get(
                "total_budgeted_net_spent_inr_formatted", format_inr(0)
            ),
            "total_remaining_paise": int(budget_res.get("total_remaining_paise", 0)),
            "total_remaining_inr_formatted": budget_res.get("total_remaining_inr_formatted", format_inr(0)),
            "items": budget_items,
            "unbudgeted_categories": unbudgeted_categories,
        },
        "trends": overview_res.get("monthly_series") or [],
        "available_months": overview_res.get("available_months") or [],
        "recurring": {
            "note": "Estimated recurring payments derived from historical transaction intervals.",
            "estimated_monthly_total_paise": int(recurring_res.get("estimated_monthly_total_paise", 0)),
            "estimated_monthly_total_inr_formatted": recurring_res.get(
                "estimated_monthly_total_inr_formatted", format_inr(0)
            ),
            "candidates": recurring_res.get("candidates") or [],
        },
        "unusual": {
            "method": unusual_res.get("method", "robust_median_mad_and_iqr"),
            "notice": unusual_res.get("notice")
            or "Statistical anomalies are flagged for human review only — never confirmed fraud.",
            "insufficient_history_count": int(unusual_res.get("insufficient_history_count", 0)),
            "items": unusual_res.get("flagged_transactions") or [],
        },
        "transactions": all_txs,
    }
