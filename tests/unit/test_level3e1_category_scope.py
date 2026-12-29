"""Regression, multi-turn, scope-validation, and negative-control tests for Level 3E.1
category-specific financial accuracy.

Zero hardcoded fixture totals in production code; tests compute expected values independently
from synthetic in-memory rows and verify actual executed MCP tool arguments.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from backend.app.llm.assistant import (
    FinanceAssistantService,
    _validate_llm_prose,
)
from backend.app.llm.context import ConversationContextStore
from backend.app.llm.ollama_client import OllamaChatResult
from backend.app.llm.planner import build_multi_intent_plan
from backend.app.llm.retriever import retrieve_candidate_tools
from shared.contracts.schemas import ToolCapabilityEntry
from shared.finance.money import format_inr

CATEGORIES = [
    {"slug": "food", "name": "Food & Dining", "kind": "expense"},
    {"slug": "groceries", "name": "Groceries", "kind": "expense"},
    {"slug": "travel", "name": "Travel & Commute", "kind": "expense"},
    {"slug": "shopping", "name": "Shopping", "kind": "expense"},
    {"slug": "entertainment", "name": "Entertainment", "kind": "expense"},
    {"slug": "utilities", "name": "Utilities", "kind": "expense"},
    {"slug": "healthcare", "name": "Healthcare", "kind": "expense"},
    {"slug": "rent", "name": "Rent", "kind": "expense"},
    {"slug": "salary", "name": "Salary", "kind": "income"},
]

CAT_NAMES = {c["slug"]: c["name"] for c in CATEGORIES}


def _make_tool_entries() -> list[ToolCapabilityEntry]:
    specs = [
        ("transactions", "filter_transactions", "Filter transactions by category, month, dates, merchant, amount.", False),
        ("transactions", "get_transactions", "List recent transactions.", False),
        ("transactions", "add_transaction", "Create a transaction.", True),
        ("budgets", "get_budget", "Get monthly budget and net spending for a category.", False),
        ("budgets", "get_remaining_budget", "Get remaining budget for a category.", False),
        ("budgets", "check_budget_status", "Check monthly budget status.", False),
        ("budgets", "get_budget_summary", "Get summary of all monthly budgets.", False),
        ("budgets", "create_budget", "Create a monthly budget.", True),
        ("analytics", "get_monthly_expenses", "Get total overall monthly income and expenses.", False),
        ("analytics", "compare_monthly_expenses", "Compare total expenses across two months.", False),
        ("analytics", "get_top_categories", "Get top expense categories for a month.", False),
        ("analytics", "calculate_average_spending", "Average daily spending.", False),
        ("analytics", "generate_monthly_report", "Generate monthly report.", False),
        ("analytics", "detect_unusual_transactions", "Detect unusual expenses.", False),
    ]
    return [
        ToolCapabilityEntry(
            qualified_name=f"{srv}__{name}",
            server_name=srv,
            tool_name=name,
            description=desc,
            input_schema={
                "type": "object",
                "properties": {
                    "month": {"type": "string"},
                    "category_slug": {"type": "string"},
                    "merchant": {"type": "string"},
                    "sort_by": {"type": "string"},
                    "sort_order": {"type": "string"},
                    "page": {"type": "integer"},
                    "page_size": {"type": "integer"},
                },
            },
            requires_approval=req_app,
            authorized=True,
        )
        for srv, name, desc, req_app in specs
    ]


class _FakeRegistry:
    def __init__(self, entries: list[ToolCapabilityEntry]) -> None:
        self._entries = entries

    def list_tools(self, *, authorized_only: bool = True) -> list[ToolCapabilityEntry]:
        return [e for e in self._entries if (e.authorized or not authorized_only)]

    def get_tool(self, qname: str) -> ToolCapabilityEntry | None:
        return next((e for e in self._entries if e.qualified_name == qname), None)

    def resolve_tool_by_raw_name(self, raw: str) -> list[ToolCapabilityEntry]:
        return [e for e in self._entries if e.tool_name == raw]


class _FakeMCPManager:
    def __init__(self, entries: list[ToolCapabilityEntry]) -> None:
        self._registry = _FakeRegistry(entries)

    async def get_registry(self, *, user_id: str, session_id: str) -> _FakeRegistry:
        return self._registry

    async def read_resource(self, *, user_id: str, session_id: str, uri: str) -> dict[str, Any]:
        return {"contents": [{"categories": CATEGORIES}]}

    def get_server_transport(self, server_name: str) -> str:
        return "stdio"


class _SyntheticLedgerOrchestrator:
    """In-memory orchestrator backed by independent synthetic rows per user_id."""

    def __init__(self, entries: list[ToolCapabilityEntry], rows_by_user: dict[str, list[dict[str, Any]]], budgets_by_user: dict[str, dict[tuple[str, str], int]] | None = None) -> None:
        self.mcp_manager = _FakeMCPManager(entries)
        self._rows_by_user = rows_by_user
        self._budgets_by_user = budgets_by_user or {}
        self.executed_calls: list[tuple[str, str, dict[str, Any]]] = []

    def _net_for_month(self, user_id: str, month: str, category_slug: str | None = None) -> tuple[int, int, int, list[dict[str, Any]]]:
        rows = [
            r for r in self._rows_by_user.get(user_id, [])
            if r["occurred_on"].startswith(month) and (category_slug is None or r["category_slug"] == category_slug)
        ]
        gross = sum(r["amount_paise"] for r in rows if r["tx_type"] == "expense")
        ref = sum(r["amount_paise"] for r in rows if r["tx_type"] == "refund")
        return gross, ref, gross - ref, rows

    async def invoke_tool_or_propose(
        self,
        *,
        user_id: str,
        session_id: str,
        qualified_or_raw_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        self.executed_calls.append((user_id, qualified_or_raw_name, dict(arguments)))
        srv, tool = qualified_or_raw_name.split("__", 1)
        if tool == "filter_transactions":
            rows = list(self._rows_by_user.get(user_id, []))
            if arguments.get("month"):
                rows = [r for r in rows if r["occurred_on"].startswith(str(arguments["month"]))]
            if arguments.get("category_slug"):
                rows = [r for r in rows if r["category_slug"] == str(arguments["category_slug"])]
            if arguments.get("tx_type"):
                rows = [r for r in rows if r["tx_type"] == str(arguments["tx_type"])]
            if arguments.get("merchant"):
                m = str(arguments["merchant"]).lower()
                rows = [r for r in rows if m in str(r.get("merchant", "")).lower()]
            if arguments.get("sort_by") == "amount_paise":
                rev = arguments.get("sort_order", "desc") == "desc"
                rows.sort(key=lambda r: (r["amount_paise"], r["occurred_on"]), reverse=rev)
            else:
                rows.sort(key=lambda r: (r["occurred_on"], r["amount_paise"]), reverse=True)
            page = int(arguments.get("page") or 1)
            page_size = int(arguments.get("page_size") or 50)
            start = (page - 1) * page_size
            chunk = rows[start : start + page_size]
            total_pages = max(1, (len(rows) + page_size - 1) // page_size)
            items = [
                {
                    **r,
                    "category_name": CAT_NAMES[r["category_slug"]],
                    "amount_inr_formatted": format_inr(r["amount_paise"]),
                }
                for r in chunk
            ]
            return {
                "kind": "executed",
                "server_name": srv,
                "tool_name": tool,
                "qualified_name": qualified_or_raw_name,
                "arguments": dict(arguments),
                "result": {
                    "items": items,
                    "total_count": len(rows),
                    "page": page,
                    "page_size": page_size,
                    "total_pages": total_pages,
                },
            }

        if tool in ("get_budget", "get_remaining_budget", "check_budget_status"):
            month = str(arguments.get("month") or "2026-12")
            cat = str(arguments.get("category_slug") or "food")
            gross, ref, net, _ = self._net_for_month(user_id, month, cat)
            lim = self._budgets_by_user.get(user_id, {}).get((cat, month))
            if lim is None:
                return {
                    "kind": "executed",
                    "server_name": srv,
                    "tool_name": tool,
                    "qualified_name": qualified_or_raw_name,
                    "arguments": dict(arguments),
                    "result": {
                        "exists": False,
                        "month": month,
                        "category_slug": cat,
                        "category_name": CAT_NAMES[cat],
                        "gross_spent_paise": gross,
                        "refund_paise": ref,
                        "net_spent_paise": net,
                        "net_spent_inr_formatted": format_inr(net),
                    },
                }
            rem = lim - net
            return {
                "kind": "executed",
                "server_name": srv,
                "tool_name": tool,
                "qualified_name": qualified_or_raw_name,
                "arguments": dict(arguments),
                "result": {
                    "exists": True,
                    "budget": {
                        "id": f"b-{cat}-{month}",
                        "version": 1,
                        "month": month,
                        "category_slug": cat,
                        "category_name": CAT_NAMES[cat],
                        "limit_paise": lim,
                        "limit_inr_formatted": format_inr(lim),
                        "gross_spent_paise": gross,
                        "refund_paise": ref,
                        "net_spent_paise": net,
                        "net_spent_inr_formatted": format_inr(net),
                        "remaining_paise": rem,
                        "remaining_inr_formatted": format_inr(rem),
                        "utilization_pct": f"{(net * 100 / lim):.2f}",
                        "status": "over_budget" if rem < 0 else "under_budget",
                    },
                },
            }

        if tool == "get_monthly_expenses":
            month = str(arguments.get("month") or "2026-12")
            gross, ref, net, _ = self._net_for_month(user_id, month, None)
            return {
                "kind": "executed",
                "server_name": srv,
                "tool_name": tool,
                "qualified_name": qualified_or_raw_name,
                "arguments": dict(arguments),
                "result": {
                    "month": month,
                    "gross_expense_paise": gross,
                    "gross_expense_inr_formatted": format_inr(gross),
                    "total_refund_paise": ref,
                    "total_refund_inr_formatted": format_inr(ref),
                    "net_expense_paise": net,
                    "net_expense_inr_formatted": format_inr(net),
                    "total_income_paise": 0,
                    "total_income_inr_formatted": "₹0.00",
                    "net_balance_paise": -net,
                    "net_balance_inr_formatted": format_inr(-net),
                },
            }

        if tool == "compare_monthly_expenses":
            ma = str(arguments["month_a"])
            mb = str(arguments["month_b"])
            _, _, na, _ = self._net_for_month(user_id, ma, None)
            _, _, nb, _ = self._net_for_month(user_id, mb, None)
            return {
                "kind": "executed",
                "server_name": srv,
                "tool_name": tool,
                "qualified_name": qualified_or_raw_name,
                "arguments": dict(arguments),
                "result": {
                    "month_a": ma,
                    "month_b": mb,
                    "month_a_net_expense_paise": na,
                    "month_a_net_expense_inr_formatted": format_inr(na),
                    "month_b_net_expense_paise": nb,
                    "month_b_net_expense_inr_formatted": format_inr(nb),
                    "difference_paise": nb - na,
                    "difference_inr_formatted": format_inr(nb - na),
                    "percentage_change": None if na == 0 else f"{((nb - na) * 100 / na):.2f}",
                    "change_status": "no_previous_activity" if na == 0 else "increased" if nb > na else "decreased",
                },
            }

        raise AssertionError(f"Unexpected tool: {qualified_or_raw_name}")


class _ScriptedOllama:
    """Returns scripted tool calls (including intentionally buggy unscoped calls!)."""

    def __init__(self, responses: list[OllamaChatResult]) -> None:
        self._responses = list(responses)
        self.model = "llama3.2:3b"
        self.num_ctx = 3072
        self.seed = 42

    async def chat(self, **kwargs: Any) -> OllamaChatResult:
        if not self._responses:
            return OllamaChatResult(model="llama3.2:3b", content="Done.", tool_calls=[], prompt_eval_count=10, eval_count=5)
        return self._responses.pop(0)


def _sample_rows_u1() -> list[dict[str, Any]]:
    return [
        # Dec 2026: Food gross=8600, refund=500 -> net=8100; Rent=25000; Travel=3000; Total net=36100
        {"id": "1", "category_slug": "food", "tx_type": "expense", "amount_paise": 450000, "occurred_on": "2026-12-20", "merchant": "Bistro Nine"},
        {"id": "2", "category_slug": "food", "tx_type": "expense", "amount_paise": 260000, "occurred_on": "2026-12-12", "merchant": "Spice Garden"},
        {"id": "3", "category_slug": "food", "tx_type": "expense", "amount_paise": 150000, "occurred_on": "2026-12-05", "merchant": "Corner Cafe"},
        {"id": "4", "category_slug": "food", "tx_type": "refund", "amount_paise": 50000, "occurred_on": "2026-12-06", "merchant": "Corner Cafe"},
        {"id": "5", "category_slug": "rent", "tx_type": "expense", "amount_paise": 2500000, "occurred_on": "2026-12-01", "merchant": "Greenview Residency"},
        {"id": "6", "category_slug": "travel", "tx_type": "expense", "amount_paise": 300000, "occurred_on": "2026-12-15", "merchant": "Uber India"},
        # Nov 2026: Food=5400; Travel=0; Rent=25000 -> Total net=30400
        {"id": "7", "category_slug": "food", "tx_type": "expense", "amount_paise": 320000, "occurred_on": "2026-11-18", "merchant": "Curry House"},
        {"id": "8", "category_slug": "food", "tx_type": "expense", "amount_paise": 220000, "occurred_on": "2026-11-03", "merchant": "Bakery One"},
        {"id": "9", "category_slug": "rent", "tx_type": "expense", "amount_paise": 2500000, "occurred_on": "2026-11-01", "merchant": "Greenview Residency"},
        # Cross-year: Dec 2025 Food=2000; Jan 2026 Food=3500
        {"id": "10", "category_slug": "food", "tx_type": "expense", "amount_paise": 200000, "occurred_on": "2025-12-14", "merchant": "Winter Diner"},
        {"id": "11", "category_slug": "food", "tx_type": "expense", "amount_paise": 350000, "occurred_on": "2026-01-10", "merchant": "Metro Kitchen"},
        # Healthcare with NO budget
        {"id": "12", "category_slug": "healthcare", "tx_type": "expense", "amount_paise": 125050, "occurred_on": "2026-12-09", "merchant": "Apollo Pharmacy"},
    ]


@pytest.mark.unit
def test_retriever_prioritizes_category_filter_over_monthly_total() -> None:
    tools = _make_tool_entries()
    res_cat = retrieve_candidate_tools(
        "How much did I spend on food in December 2026?",
        tools,
        user_categories=CATEGORIES,
        max_tools=7,
    )
    top_names = [t.qualified_name for t in res_cat.tools[:3]]
    assert "transactions__filter_transactions" in top_names
    assert res_cat.tools[0].qualified_name == "transactions__filter_transactions"

    # Pure aggregate total query must STILL rank get_monthly_expenses at top
    res_tot = retrieve_candidate_tools(
        "What is my total December 2026 spending?",
        tools,
        user_categories=CATEGORIES,
        max_tools=7,
    )
    assert res_tot.tools[0].qualified_name == "analytics__get_monthly_expenses"

    # Salary income / gross-vs-net breakdown MUST NOT be hijacked as a category-expense filter
    res_sal = retrieve_candidate_tools(
        "What was my December 2026 salary income and gross spending before refunds?",
        tools,
        user_categories=CATEGORIES,
        max_tools=7,
    )
    assert res_sal.tools[0].qualified_name == "analytics__get_monthly_expenses"

    res_sal2 = retrieve_candidate_tools(
        "Show my salary income and total income for September 2026.",
        tools,
        user_categories=CATEGORIES,
        max_tools=7,
    )
    assert res_sal2.tools[0].qualified_name == "analytics__get_monthly_expenses"


@pytest.mark.unit
def test_planner_does_not_add_unscoped_total_for_category_budget_combo() -> None:
    auth = {t.qualified_name for t in _make_tool_entries()}
    plan = build_multi_intent_plan(
        user_message="What is my total food spending and am I over my food budget in December 2026?",
        today_ist=date(2026, 12, 27),
        user_categories=CATEGORIES,
        authorized_tools=auth,
    )
    if plan is not None:
        assert all(s.qualified_tool != "analytics__get_monthly_expenses" for s in plan.subtasks)

    # Single category across two months must build category-scoped month comparison plan
    plan_cmp = build_multi_intent_plan(
        user_message="Compare food spending in November 2026 and December 2026",
        today_ist=date(2026, 12, 27),
        user_categories=CATEGORIES,
        authorized_tools=auth,
    )
    assert plan_cmp is not None
    assert plan_cmp.is_category_month_comparison is True
    assert plan_cmp.comparison_categories == ["food"]
    assert plan_cmp.comparison_months == ("2026-11", "2026-12")
    assert all(s.qualified_tool == "transactions__filter_transactions" for s in plan_cmp.subtasks)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_adversarial_unscoped_model_call_redirected_and_5_turn_chain_exact(monkeypatch: pytest.MonkeyPatch) -> None:
    """Even if Ollama mistakenly picks unscoped get_monthly_expenses, host redirects to food filter,
    and all 5 follow-up turns preserve Food & Dining with exact refund-adjusted net totals."""
    monkeypatch.setenv("FINPILOT_SYNTHETIC_CLOCK", "2026-12-27")
    entries = _make_tool_entries()
    orch = _SyntheticLedgerOrchestrator(entries, {"u1": _sample_rows_u1()}, budgets_by_user={"u1": {}})
    # Adversarial Ollama tries to call unscoped get_monthly_expenses!
    ollama = _ScriptedOllama([
        OllamaChatResult(
            model="llama3.2:3b",
            content="",
            tool_calls=[{"name": "analytics__get_monthly_expenses", "arguments": {"month": "2026-12"}}],
            prompt_eval_count=120,
            eval_count=18,
        ),
        OllamaChatResult(model="llama3.2:3b", content="Total spending was ₹36,100.00.", tool_calls=[], prompt_eval_count=100, eval_count=12),
    ])
    svc = FinanceAssistantService(
        orchestrator=orch,  # type: ignore[arg-type]
        ollama_client=ollama,  # type: ignore[arg-type]
        context_store=ConversationContextStore(max_sessions=10, ttl_seconds=600.0),
    )

    # Turn 1: Dec 2026 food net = 4500 + 2600 + 1500 - 500 = 8100 (NOT 36100 total!)
    r1 = await svc.handle_chat(user_id="u1", session_id="s1", user_message="How much did I spend on food in December 2026?")
    assert "₹8,100.00" in r1["reply"]
    assert "₹36,100.00" not in r1["reply"]
    assert "refunds ₹500.00" in r1["reply"]
    assert r1["tool_traces"][0]["qualified_name"] == "transactions__filter_transactions"
    assert r1["tool_traces"][0]["arguments"]["category_slug"] == "food"
    assert r1["tool_traces"][0]["arguments"]["month"] == "2026-12"

    # Turn 2: Explicit month follow-up -> Nov 2026 food net = 5400 (NOT 30400 total!)
    r2 = await svc.handle_chat(user_id="u1", session_id="s1", user_message="What about November 2026?")
    assert "₹5,400.00" in r2["reply"]
    assert "₹30,400.00" not in r2["reply"]
    assert r2["tool_traces"][0]["arguments"]["category_slug"] == "food"
    assert r2["tool_traces"][0]["arguments"]["month"] == "2026-11"

    # Turn 3: Compare both -> food only (5400 vs 8100, diff 2700, 50.00%)
    r3 = await svc.handle_chat(user_id="u1", session_id="s1", user_message="Compare both.")
    assert "₹5,400.00" in r3["reply"]
    assert "₹8,100.00" in r3["reply"]
    assert "₹2,700.00" in r3["reply"]
    assert "50.00%" in r3["reply"]
    assert "₹30,400.00" not in r3["reply"]
    assert "₹36,100.00" not in r3["reply"]

    # Turn 4: Show individual transactions -> only food rows for active month (2026-12)
    r4 = await svc.handle_chat(user_id="u1", session_id="s1", user_message="Show individual transactions.")
    assert "Bistro Nine" in r4["reply"]
    assert "Spice Garden" in r4["reply"]
    assert "Corner Cafe" in r4["reply"]
    assert "Greenview Residency" not in r4["reply"]
    assert r4["tool_traces"][0]["arguments"]["category_slug"] == "food"

    # Turn 5: Which transaction was largest? -> Bistro Nine ₹4,500.00 (NOT Rent ₹25,000.00!)
    r5 = await svc.handle_chat(user_id="u1", session_id="s1", user_message="Which transaction was largest?")
    assert "₹4,500.00" in r5["reply"]
    assert "Bistro Nine" in r5["reply"]
    assert "Greenview Residency" not in r5["reply"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_budget_exists_false_preserves_category_and_scope_switches(monkeypatch: pytest.MonkeyPatch) -> None:
    """When Turn 1 routes through budgets__get_budget and no budget exists (exists: False),
    active_category must still persist; category/total switches and zero-spending months stay exact."""
    monkeypatch.setenv("FINPILOT_SYNTHETIC_CLOCK", "2026-12-27")
    entries = _make_tool_entries()
    orch = _SyntheticLedgerOrchestrator(entries, {"u1": _sample_rows_u1()}, budgets_by_user={"u1": {}})
    ollama = _ScriptedOllama([
        # Turn 1: get_budget returns exists: False for healthcare
        OllamaChatResult(
            model="llama3.2:3b",
            content="",
            tool_calls=[{"name": "budgets__get_budget", "arguments": {"category_slug": "healthcare", "month": "2026-12"}}],
            prompt_eval_count=80,
            eval_count=15,
        ),
        OllamaChatResult(model="llama3.2:3b", content="No budget configured.", tool_calls=[], prompt_eval_count=50, eval_count=8),
        # Turn 4: explicit scope switch to total spending
        OllamaChatResult(
            model="llama3.2:3b",
            content="",
            tool_calls=[{"name": "analytics__get_monthly_expenses", "arguments": {"month": "2026-12"}}],
            prompt_eval_count=80,
            eval_count=15,
        ),
        OllamaChatResult(model="llama3.2:3b", content="December 2026 total net expenses were ₹36,100.00.", tool_calls=[], prompt_eval_count=60, eval_count=10),
    ])
    svc = FinanceAssistantService(
        orchestrator=orch,  # type: ignore[arg-type]
        ollama_client=ollama,  # type: ignore[arg-type]
        context_store=ConversationContextStore(max_sessions=10, ttl_seconds=600.0),
    )

    r1 = await svc.handle_chat(user_id="u1", session_id="s-hc", user_message="What is my healthcare budget for December 2026?")
    assert "₹1,250.50" in r1["reply"]
    ctx = svc.get_context(user_id="u1", session_id="s-hc")
    assert ctx is not None and ctx.active_category == "healthcare"

    # Follow-up month with zero healthcare transactions -> must report ₹0.00, NOT total ₹30,400
    r2 = await svc.handle_chat(user_id="u1", session_id="s-hc", user_message="What about November 2026?")
    assert "₹0.00" in r2["reply"]
    assert "₹30,400.00" not in r2["reply"]

    # Category switch while keeping month=2026-11 (travel=₹0.00)
    r3 = await svc.handle_chat(user_id="u1", session_id="s-hc", user_message="What about travel?")
    assert "Travel" in r3["reply"]
    assert "₹0.00" in r3["reply"]

    # Explicit scope switch to total spending clears category (8100 + 25000 + 3000 + 1250.50 = 37350.50)
    r4 = await svc.handle_chat(user_id="u1", session_id="s-hc", user_message="What is my total spending in December 2026?")
    assert "₹37,350.50" in r4["reply"]
    ctx_after = svc.get_context(user_id="u1", session_id="s-hc")
    assert ctx_after is not None and ctx_after.active_category is None
    assert ctx_after.last_comparison_dimension == "total"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cross_year_comparison_zero_baseline_and_multisession_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINPILOT_SYNTHETIC_CLOCK", "2026-12-27")
    entries = _make_tool_entries()
    orch = _SyntheticLedgerOrchestrator(entries, {"u1": _sample_rows_u1()}, budgets_by_user={"u1": {}})
    ollama = _ScriptedOllama([
        # Session A: Jan 2026 food
        OllamaChatResult(model="llama3.2:3b", content="", tool_calls=[{"name": "transactions__filter_transactions", "arguments": {"category_slug": "food", "month": "2026-01"}}], prompt_eval_count=60, eval_count=12),
        OllamaChatResult(model="llama3.2:3b", content="done", tool_calls=[], prompt_eval_count=40, eval_count=4),
        # Session B: Dec 2026 travel
        OllamaChatResult(model="llama3.2:3b", content="", tool_calls=[{"name": "transactions__filter_transactions", "arguments": {"category_slug": "travel", "month": "2026-12"}}], prompt_eval_count=60, eval_count=12),
        OllamaChatResult(model="llama3.2:3b", content="done", tool_calls=[], prompt_eval_count=40, eval_count=4),
    ])
    svc = FinanceAssistantService(
        orchestrator=orch,  # type: ignore[arg-type]
        ollama_client=ollama,  # type: ignore[arg-type]
        context_store=ConversationContextStore(max_sessions=10, ttl_seconds=600.0),
    )

    await svc.handle_chat(user_id="u1", session_id="sess-a", user_message="How much did I spend on food in January 2026?")
    await svc.handle_chat(user_id="u1", session_id="sess-b", user_message="How much did I spend on travel in December 2026?")

    # Session A cross-year follow-up -> Dec 2025 food (₹2,000.00)
    ra2 = await svc.handle_chat(user_id="u1", session_id="sess-a", user_message="What about December 2025?")
    assert "₹2,000.00" in ra2["reply"]
    ra3 = await svc.handle_chat(user_id="u1", session_id="sess-a", user_message="Compare both.")
    assert "₹2,000.00" in ra3["reply"]
    assert "₹3,500.00" in ra3["reply"]
    assert "₹1,500.00" in ra3["reply"]
    assert "75.00%" in ra3["reply"]

    # Session B must NOT leak Session A's food category! Travel Nov 2026 = ₹0.00 -> Compare both has no_previous_activity
    rb2 = await svc.handle_chat(user_id="u1", session_id="sess-b", user_message="What about last month?")
    assert "Travel" in rb2["reply"] and "₹0.00" in rb2["reply"]
    rb3 = await svc.handle_chat(user_id="u1", session_id="sess-b", user_message="Compare both.")
    assert "Travel" in rb3["reply"]
    assert "₹0.00" in rb3["reply"] and "₹3,000.00" in rb3["reply"]
    assert "no previous activity" in rb3["reply"]


@pytest.mark.unit
def test_scope_validation_negative_controls() -> None:
    """Negative controls: numerically valid outputs for wrong category or period MUST fail validation."""
    # 1. Unscoped total executed for category query (valid ₹36,100.00 number, WRONG scope!)
    unscoped_trace = [
        {
            "tool_name": "get_monthly_expenses",
            "arguments": {"month": "2026-12"},
            "result": {"month": "2026-12", "net_expense_paise": 3610000, "net_expense_inr_formatted": "₹36,100.00"},
        }
    ]
    reasons1 = _validate_llm_prose(
        "Your total monthly spending for December 2026 was ₹36,100.00.",
        unscoped_trace,
        user_message="How much did I spend on food in December 2026?",
    )
    assert any("scope_mismatch_unscoped_total_for_category:food" in r for r in reasons1)

    # 2. Wrong category executed (travel instead of food)
    wrong_cat_trace = [
        {
            "tool_name": "filter_transactions",
            "arguments": {"month": "2026-12", "category_slug": "travel"},
            "result": {"items": [{"amount_paise": 300000, "amount_inr_formatted": "₹3,000.00", "tx_type": "expense", "category_name": "Travel & Commute"}]},
        }
    ]
    reasons2 = _validate_llm_prose(
        "You spent ₹3,000.00 on travel in December 2026.",
        wrong_cat_trace,
        user_message="How much did I spend on food in December 2026?",
    )
    assert any("scope_mismatch_wrong_category" in r for r in reasons2)

    # 3. Wrong period executed (2026-11 instead of 2026-12)
    wrong_period_trace = [
        {
            "tool_name": "filter_transactions",
            "arguments": {"month": "2026-11", "category_slug": "food"},
            "result": {"items": [{"amount_paise": 540000, "amount_inr_formatted": "₹5,400.00", "tx_type": "expense", "category_name": "Food & Dining"}]},
        }
    ]
    reasons3 = _validate_llm_prose(
        "Food & Dining spending for November 2026 was ₹5,400.00.",
        wrong_period_trace,
        user_message="How much did I spend on food in December 2026?",
    )
    assert any("scope_mismatch_wrong_period" in r for r in reasons3)
    assert any("scope_mismatch_prose_wrong_month" in r for r in reasons3)
