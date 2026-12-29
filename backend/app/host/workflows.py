# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Multi-server financial workflow coordinator using dynamically discovered MCP tools."""

from __future__ import annotations

import asyncio
from typing import Any

from backend.app.host.orchestrator import HostOrchestrator
from backend.app.mcp_clients.client_manager import MCPHostError, MCPServerUnavailableError


class FinancialWorkflowCoordinator:
    """Executes genuine bounded multi-server financial workflows with parallel reads & integrity checks."""

    def __init__(self, orchestrator: HostOrchestrator) -> None:
        self._orchestrator = orchestrator

    async def run_spending_overview(
        self, *, user_id: str, session_id: str, month: str
    ) -> dict[str, Any]:
        """Workflow 1: Coordinate analytics + transactions servers for monthly spending & top category."""
        registry = await self._orchestrator.mcp_manager.get_registry(
            user_id=user_id, session_id=session_id
        )
        required = (
            "analytics__get_monthly_expenses",
            "analytics__get_top_categories",
            "transactions__filter_transactions",
        )
        for qname in required:
            entry = registry.get_tool(qname)
            if entry is None or not entry.authorized:
                raise MCPHostError(f"Required discovered capability {qname!r} is unavailable.")

        monthly_res, top_cats_res, txs_res = await asyncio.gather(
            self._orchestrator.invoke_tool_or_propose(
                user_id=user_id,
                session_id=session_id,
                qualified_or_raw_name="analytics__get_monthly_expenses",
                arguments={"month": month},
            ),
            self._orchestrator.invoke_tool_or_propose(
                user_id=user_id,
                session_id=session_id,
                qualified_or_raw_name="analytics__get_top_categories",
                arguments={"month": month, "limit": 5},
            ),
            self._orchestrator.invoke_tool_or_propose(
                user_id=user_id,
                session_id=session_id,
                qualified_or_raw_name="transactions__filter_transactions",
                arguments={"month": month, "page": 1, "page_size": 50},
            ),
        )
        for idx, step in enumerate((monthly_res, top_cats_res, txs_res), start=1):
            step["step_order"] = idx

        m_data = monthly_res["result"]
        t_data = txs_res["result"]
        consistent = int(m_data.get("transaction_count", -1)) == int(t_data.get("total_count", -2))
        return {
            "workflow": "monthly_spending_overview",
            "month": month,
            "servers_used": ["analytics", "transactions"],
            "consistent": consistent,
            "monthly_summary": m_data,
            "top_categories": top_cats_res["result"],
            "transactions": t_data,
            "traces": [monthly_res, top_cats_res, txs_res],
        }

    async def run_budget_check(
        self, *, user_id: str, session_id: str, category_slug: str, month: str
    ) -> dict[str, Any]:
        """Workflow 2: Coordinate budgets + transactions servers for category spending vs budget cap."""
        budget_step, tx_step = await asyncio.gather(
            self._orchestrator.invoke_tool_or_propose(
                user_id=user_id,
                session_id=session_id,
                qualified_or_raw_name="budgets__check_budget_status",
                arguments={"month": month, "category_slug": category_slug},
            ),
            self._orchestrator.invoke_tool_or_propose(
                user_id=user_id,
                session_id=session_id,
                qualified_or_raw_name="transactions__filter_transactions",
                arguments={"month": month, "category_slug": category_slug, "page": 1, "page_size": 50},
            ),
        )
        budget_step["step_order"] = 1
        tx_step["step_order"] = 2

        return {
            "workflow": "budget_check",
            "month": month,
            "category_slug": category_slug,
            "servers_used": ["budgets", "transactions"],
            "budget": budget_step["result"],
            "transactions": tx_step["result"],
            "traces": [budget_step, tx_step],
        }

    async def run_monthly_report(
        self, *, user_id: str, session_id: str, month: str
    ) -> dict[str, Any]:
        """Workflow 5: Genuine Host-managed 3-server orchestration across transactions, budgets, and analytics.

        Detects partial server failures or cross-server period/count inconsistencies and refuses
        to declare a complete report if any mandatory server failed.
        """
        async def _safe_invoke(qname: str, args: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
            try:
                res = await self._orchestrator.invoke_tool_or_propose(
                    user_id=user_id,
                    session_id=session_id,
                    qualified_or_raw_name=qname,
                    arguments=args,
                )
                return res, None
            except (MCPServerUnavailableError, MCPHostError) as exc:
                return None, str(exc)

        (tx_step, tx_err), (budget_step, budget_err), (analytics_step, analytics_err) = await asyncio.gather(
            _safe_invoke(
                "transactions__filter_transactions",
                {"month": month, "page": 1, "page_size": 100},
            ),
            _safe_invoke(
                "budgets__get_budget_summary",
                {"month": month},
            ),
            _safe_invoke(
                "analytics__generate_monthly_report",
                {"month": month},
            ),
        )

        traces: list[dict[str, Any]] = []
        errors: dict[str, str] = {}
        if tx_step is not None:
            tx_step["step_order"] = len(traces) + 1
            traces.append(tx_step)
        elif tx_err:
            errors["transactions"] = tx_err

        if budget_step is not None:
            budget_step["step_order"] = len(traces) + 1
            traces.append(budget_step)
        elif budget_err:
            errors["budgets"] = budget_err

        if analytics_step is not None:
            analytics_step["step_order"] = len(traces) + 1
            traces.append(analytics_step)
        elif analytics_err:
            errors["analytics"] = analytics_err

        if errors:
            return {
                "workflow": "monthly_financial_report",
                "month": month,
                "complete": False,
                "partial_failure": True,
                "errors": errors,
                "servers_used": [t["server_name"] for t in traces],
                "traces": traces,
                "report": analytics_step["result"] if analytics_step else None,
            }

        assert tx_step is not None and budget_step is not None and analytics_step is not None
        tx_res = tx_step["result"]
        budget_res = budget_step["result"]
        rep_res = analytics_step["result"]

        # Consistency checks across the 3 independent servers
        tx_count_report = int((rep_res.get("summary") or {}).get("transaction_count", -1))
        tx_count_server = int(tx_res.get("total_count", -2))
        budget_count_report = len(rep_res.get("budget_comparisons") or [])
        budget_count_server = len(budget_res.get("budgets") or [])
        period_match = (
            rep_res.get("month") == month
            and budget_res.get("month") == month
            and rep_res.get("currency") == "INR"
            and rep_res.get("timezone") == "Asia/Kolkata"
        )
        consistent = (
            period_match
            and tx_count_report == tx_count_server
            and budget_count_report == budget_count_server
        )

        # Return exact report structure expected by UI/API plus explicit multi-server orchestration metadata
        return {
            **rep_res,
            "orchestration": {
                "workflow": "monthly_financial_report",
                "complete": True,
                "partial_failure": False,
                "consistent": consistent,
                "servers_used": ["transactions", "budgets", "analytics"],
                "transports_used": {t["server_name"]: t.get("transport") for t in traces},
                "transaction_count_verified": tx_count_server,
                "budget_count_verified": budget_count_server,
                "traces": traces,
            },
        }
