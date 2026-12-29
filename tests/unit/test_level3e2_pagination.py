"""Level 3E.2 regression tests for exact financial pagination, zero-net offsetting baselines,
fallback paths, direct/contextual comparisons, budget combos, generate_secrets --mode prod,
and ambiguous model category filters.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from backend.app.llm.assistant import (
    FinanceAssistantService,
    _extract_exact_tx_aggregates,
    _format_period_diff_pct,
)
from backend.app.llm.context import ConversationContextStore
from backend.app.llm.ollama_client import OllamaChatResult
from scripts.generate_secrets import generate_env_file
from shared.contracts.schemas import ToolCapabilityEntry
from shared.finance.money import format_inr

CATEGORIES = [
    {"slug": "food", "name": "Food & Dining", "kind": "expense"},
    {"slug": "travel", "name": "Travel & Commute", "kind": "expense"},
    {"slug": "groceries", "name": "Groceries", "kind": "expense"},
]
CAT_NAMES = {c["slug"]: c["name"] for c in CATEGORIES}


def _tools() -> list[ToolCapabilityEntry]:
    specs = [
        ("transactions", "filter_transactions", False),
        ("transactions", "get_transactions", False),
        ("budgets", "check_budget_status", False),
        ("budgets", "get_budget", False),
        ("analytics", "get_monthly_expenses", False),
        ("analytics", "compare_monthly_expenses", False),
        ("analytics", "get_top_categories", False),
    ]
    return [
        ToolCapabilityEntry(
            qualified_name=f"{s}__{t}",
            server_name=s,
            tool_name=t,
            description=t,
            input_schema={
                "type": "object",
                "properties": {
                    "month": {"type": "string"},
                    "category_slug": {"type": "string"},
                    "page": {"type": "integer"},
                    "page_size": {"type": "integer"},
                    "tx_type": {"type": "string"},
                    "gt_amount_inr": {"type": "string"},
                    "min_amount_inr": {"type": "string"},
                },
            },
            requires_approval=req,
            authorized=True,
        )
        for s, t, req in specs
    ]


class _FakeReg:
    def __init__(self, entries: list[ToolCapabilityEntry]) -> None:
        self._e = entries

    def list_tools(self, *, authorized_only: bool = True) -> list[ToolCapabilityEntry]:
        return list(self._e)

    def get_tool(self, qn: str) -> ToolCapabilityEntry | None:
        return next((x for x in self._e if x.qualified_name == qn), None)

    def resolve_tool_by_raw_name(self, raw: str) -> list[ToolCapabilityEntry]:
        return [x for x in self._e if x.tool_name == raw]


class _FakeMgr:
    def __init__(self, entries: list[ToolCapabilityEntry]) -> None:
        self._reg = _FakeReg(entries)

    async def get_registry(self, *, user_id: str, session_id: str) -> _FakeReg:
        return self._reg

    async def read_resource(self, *, user_id: str, session_id: str, uri: str) -> dict[str, Any]:
        return {"contents": [{"categories": CATEGORIES}]}

    def get_server_transport(self, server_name: str) -> str:
        return "stdio"


class _PaginatedOrch:
    """In-memory orchestrator supporting BOTH SQL-like aggregate_summary and legacy no-aggregate modes."""

    def __init__(
        self,
        rows: list[dict[str, Any]],
        *,
        emit_aggregate_summary: bool = True,
        budgets: dict[tuple[str, str], int] | None = None,
    ) -> None:
        self.mcp_manager = _FakeMgr(_tools())
        self._rows = rows
        self._emit_agg = emit_aggregate_summary
        self._budgets = budgets or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def invoke_tool_or_propose(
        self,
        *,
        user_id: str,
        session_id: str,
        qualified_or_raw_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        self.calls.append((qualified_or_raw_name, dict(arguments)))
        srv, tool = qualified_or_raw_name.split("__", 1)
        if tool == "filter_transactions":
            rows = list(self._rows)
            if arguments.get("month"):
                rows = [r for r in rows if r["occurred_on"].startswith(str(arguments["month"]))]
            if arguments.get("category_slug"):
                rows = [r for r in rows if r["category_slug"] == str(arguments["category_slug"])]
            if arguments.get("tx_type"):
                rows = [r for r in rows if r["tx_type"] == str(arguments["tx_type"])]
            if arguments.get("min_amount_inr") is not None:
                min_p = int(round(float(str(arguments["min_amount_inr"])) * 100))
                rows = [r for r in rows if r["amount_paise"] >= min_p]
            if arguments.get("gt_amount_inr") is not None:
                gt_p = int(round(float(str(arguments["gt_amount_inr"])) * 100))
                rows = [r for r in rows if r["amount_paise"] > gt_p]

            total_count = len(rows)
            page = int(arguments.get("page") or 1)
            page_size = min(100, max(1, int(arguments.get("page_size") or 50)))
            total_pages = max(1, (total_count + page_size - 1) // page_size)
            chunk = rows[(page - 1) * page_size : page * page_size]
            res: dict[str, Any] = {
                "items": [
                    {**r, "category_name": CAT_NAMES[r["category_slug"]], "amount_inr_formatted": format_inr(r["amount_paise"])}
                    for r in chunk
                ],
                "total_count": total_count,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
            }
            if self._emit_agg:
                g = sum(r["amount_paise"] for r in rows if r["tx_type"] == "expense")
                rf = sum(r["amount_paise"] for r in rows if r["tx_type"] == "refund")
                inc = sum(r["amount_paise"] for r in rows if r["tx_type"] == "income")
                res["aggregate_summary"] = {
                    "scope": "all_matching_rows",
                    "total_matching_count": total_count,
                    "expense_count": sum(1 for r in rows if r["tx_type"] == "expense"),
                    "refund_count": sum(1 for r in rows if r["tx_type"] == "refund"),
                    "income_count": sum(1 for r in rows if r["tx_type"] == "income"),
                    "gross_expense_paise": g,
                    "gross_expense_inr_formatted": format_inr(g),
                    "refund_paise": rf,
                    "refund_inr_formatted": format_inr(rf),
                    "net_expense_paise": g - rf,
                    "net_expense_inr_formatted": format_inr(g - rf),
                    "income_paise": inc,
                    "income_inr_formatted": format_inr(inc),
                    "exact": True,
                }
            return {
                "kind": "executed",
                "server_name": srv,
                "tool_name": tool,
                "qualified_name": qualified_or_raw_name,
                "arguments": dict(arguments),
                "result": res,
            }

        if tool in ("check_budget_status", "get_budget"):
            m = str(arguments.get("month") or "2026-12")
            c = str(arguments.get("category_slug") or "food")
            rows = [r for r in self._rows if r["occurred_on"].startswith(m) and r["category_slug"] == c]
            g = sum(r["amount_paise"] for r in rows if r["tx_type"] == "expense")
            rf = sum(r["amount_paise"] for r in rows if r["tx_type"] == "refund")
            net = g - rf
            lim = self._budgets.get((c, m), 50000)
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
                        "id": f"b-{c}-{m}",
                        "version": 1,
                        "month": m,
                        "category_slug": c,
                        "category_name": CAT_NAMES[c],
                        "limit_paise": lim,
                        "limit_inr_formatted": format_inr(lim),
                        "gross_spent_paise": g,
                        "refund_paise": rf,
                        "net_spent_paise": net,
                        "net_spent_inr_formatted": format_inr(net),
                        "remaining_paise": rem,
                        "remaining_inr_formatted": format_inr(rem),
                        "utilization_pct": f"{(net * 100 / lim):.2f}",
                        "status": "over_budget" if rem < 0 else "under_budget",
                    },
                },
            }

        raise AssertionError(f"Unexpected tool call: {qualified_or_raw_name}")


class _ModelSkipsTools:
    model = "llama3.2:3b"
    num_ctx = 3072
    seed = 42

    async def chat(self, **kwargs: Any) -> OllamaChatResult:
        return OllamaChatResult(model="llama3.2:3b", content="", tool_calls=[], prompt_eval_count=10, eval_count=2)


class _ScriptedCategoryCall:
    def __init__(self) -> None:
        self.model = "llama3.2:3b"
        self.num_ctx = 3072
        self.seed = 42
        self.n = 0

    async def chat(self, **kwargs: Any) -> OllamaChatResult:
        self.n += 1
        if self.n == 1:
            return OllamaChatResult(
                model="llama3.2:3b",
                content="",
                tool_calls=[{"name": "transactions__filter_transactions", "arguments": {"category_slug": "food", "month": "2026-12"}}],
                prompt_eval_count=20,
                eval_count=10,
            )
        return OllamaChatResult(model="llama3.2:3b", content="Done.", tool_calls=[], prompt_eval_count=10, eval_count=2)


def _rows_dec_and_nov(dec_count: int) -> list[dict[str, Any]]:
    rows = [
        {"id": f"d-{i}", "category_slug": "food", "tx_type": "expense", "amount_paise": 100, "occurred_on": f"2026-12-{(i % 27) + 1:02d}", "merchant": "Tea Stall"}
        for i in range(dec_count)
    ]
    rows.append(
        {"id": "n-0", "category_slug": "food", "tx_type": "expense", "amount_paise": 100, "occurred_on": "2026-11-05", "merchant": "Tea Stall"}
    )
    return rows


@pytest.mark.unit
@pytest.mark.parametrize("dec_count", [19, 20, 21, 49, 50, 51, 99, 100, 101, 201, 2000, 2001])
@pytest.mark.asyncio
async def test_direct_comparison_exact_across_all_page_boundaries_with_sql_aggregate(
    monkeypatch: pytest.MonkeyPatch, dec_count: int
) -> None:
    monkeypatch.setenv("FINPILOT_SYNTHETIC_CLOCK", "2026-12-27")
    orch = _PaginatedOrch(_rows_dec_and_nov(dec_count), emit_aggregate_summary=True)
    svc = FinanceAssistantService(
        orchestrator=orch,  # type: ignore[arg-type]
        ollama_client=_ModelSkipsTools(),  # type: ignore[arg-type]
        context_store=ConversationContextStore(max_sessions=5, ttl_seconds=300.0),
    )
    res = await svc.handle_chat(
        user_id="u1",
        session_id=f"s-{dec_count}",
        user_message="Compare food spending in November 2026 and December 2026",
    )
    expected_dec = format_inr(dec_count * 100)
    expected_diff = format_inr((dec_count - 1) * 100)
    assert expected_dec in res["reply"], f"dec_count={dec_count} reply={res['reply']}"
    assert "₹1.00" in res["reply"]
    assert expected_diff in res["reply"]
    # With SQL aggregate_summary, Dec takes exactly 1 MCP call even at 2001 rows!
    dec_calls = [c for c in orch.calls if c[1].get("month") == "2026-12"]
    assert len(dec_calls) == 1


@pytest.mark.unit
@pytest.mark.parametrize("dec_count", [101, 201, 2001])
@pytest.mark.asyncio
async def test_direct_comparison_exact_without_sql_aggregate_legacy_pagination(
    monkeypatch: pytest.MonkeyPatch, dec_count: int
) -> None:
    monkeypatch.setenv("FINPILOT_SYNTHETIC_CLOCK", "2026-12-27")
    orch = _PaginatedOrch(_rows_dec_and_nov(dec_count), emit_aggregate_summary=False)
    svc = FinanceAssistantService(
        orchestrator=orch,  # type: ignore[arg-type]
        ollama_client=_ModelSkipsTools(),  # type: ignore[arg-type]
        context_store=ConversationContextStore(max_sessions=5, ttl_seconds=300.0),
    )
    res = await svc.handle_chat(
        user_id="u1",
        session_id=f"s-leg-{dec_count}",
        user_message="Compare food spending in November 2026 and December 2026",
    )
    expected_dec = format_inr(dec_count * 100)
    assert expected_dec in res["reply"], f"dec_count={dec_count} reply={res['reply']}"
    assert "₹1.00" in res["reply"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fallback_model_skipped_tools_and_contextual_comparison_exact_at_101_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FINPILOT_SYNTHETIC_CLOCK", "2026-12-27")
    rows = _rows_dec_and_nov(101)
    # 1. Fallback path (model skipped tools) with NO server aggregate -> must paginate ALL 101 rows, NOT ₹20 or ₹50!
    orch_fb = _PaginatedOrch(rows, emit_aggregate_summary=False)
    svc_fb = FinanceAssistantService(
        orchestrator=orch_fb,  # type: ignore[arg-type]
        ollama_client=_ModelSkipsTools(),  # type: ignore[arg-type]
        context_store=ConversationContextStore(max_sessions=5, ttl_seconds=300.0),
    )
    r_fb = await svc_fb.handle_chat(
        user_id="u1",
        session_id="s-fb",
        user_message="How much did I spend on food in December 2026?",
    )
    assert r_fb["fallback_used"] is True
    assert "₹101.00" in r_fb["reply"], r_fb["reply"]
    assert "101 transaction(s)" in r_fb["reply"]

    # 2. Contextual comparison chain (Turn 1 -> Turn 2 -> Turn 3 Compare both)
    orch_ctx = _PaginatedOrch(rows, emit_aggregate_summary=True)
    svc_ctx = FinanceAssistantService(
        orchestrator=orch_ctx,  # type: ignore[arg-type]
        ollama_client=_ScriptedCategoryCall(),  # type: ignore[arg-type]
        context_store=ConversationContextStore(max_sessions=5, ttl_seconds=300.0),
    )
    t1 = await svc_ctx.handle_chat(user_id="u1", session_id="s-ctx", user_message="How much did I spend on food in December 2026?")
    assert "₹101.00" in t1["reply"]
    t2 = await svc_ctx.handle_chat(user_id="u1", session_id="s-ctx", user_message="What about November 2026?")
    assert "₹1.00" in t2["reply"]
    t3 = await svc_ctx.handle_chat(user_id="u1", session_id="s-ctx", user_message="Compare both.")
    assert "₹1.00" in t3["reply"] and "₹101.00" in t3["reply"] and "₹100.00" in t3["reply"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_zero_net_offsetting_baseline_and_budget_combo_exact(monkeypatch: pytest.MonkeyPatch) -> None:
    """November has ₹500 expense + ₹500 refund (net ₹0.00, 2 rows) -> MUST say zero net baseline,
    NOT 'no previous activity'."""
    monkeypatch.setenv("FINPILOT_SYNTHETIC_CLOCK", "2026-12-27")
    rows = [
        {"id": "n1", "category_slug": "food", "tx_type": "expense", "amount_paise": 50000, "occurred_on": "2026-11-10", "merchant": "Bistro"},
        {"id": "n2", "category_slug": "food", "tx_type": "refund", "amount_paise": 50000, "occurred_on": "2026-11-12", "merchant": "Bistro"},
        *[
            {"id": f"d{i}", "category_slug": "food", "tx_type": "expense", "amount_paise": 100, "occurred_on": f"2026-12-{(i % 27) + 1:02d}", "merchant": "Cafe"}
            for i in range(101)
        ],
    ]
    orch = _PaginatedOrch(rows, emit_aggregate_summary=True, budgets={("food", "2026-12"): 5000})
    svc = FinanceAssistantService(
        orchestrator=orch,  # type: ignore[arg-type]
        ollama_client=_ModelSkipsTools(),  # type: ignore[arg-type]
        context_store=ConversationContextStore(max_sessions=5, ttl_seconds=300.0),
    )
    res = await svc.handle_chat(
        user_id="u1",
        session_id="s-zero-net",
        user_message="Compare food spending in November 2026 and December 2026",
    )
    assert "₹0.00" in res["reply"]
    assert "₹101.00" in res["reply"]
    assert "zero net baseline (offsetting activity)" in res["reply"]
    assert "no previous activity" not in res["reply"]

    # Budget + category spending combo with 101 Dec food rows
    r_combo = await svc.handle_chat(
        user_id="u1",
        session_id="s-combo",
        user_message="Am I over my food budget and how much did I spend on food in December 2026?",
    )
    assert "₹101.00" in r_combo["reply"]
    assert "over budget" in r_combo["reply"]

    # Direct helper check: incomplete page without server aggregate NEVER claims complete total
    partial_result = {
        "items": [{"tx_type": "expense", "amount_paise": 100}] * 20,
        "total_count": 101,
        "total_pages": 6,
    }
    _, _, _, _, cnt, is_exact = _extract_exact_tx_aggregates(partial_result)
    assert cnt == 101 and is_exact is False
    # Older MCP results may omit the count while still announcing additional pages.
    partial_result.pop("total_count")
    assert _extract_exact_tx_aggregates(partial_result)[-1] is False
    assert _format_period_diff_pct(0, 10100, count_prev=2, count_curr=101) == "zero net baseline (offsetting activity)"
    assert _format_period_diff_pct(0, 10100, count_prev=0, count_curr=101) == "no previous activity"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_threshold_filter_over_101_rows_exact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FINPILOT_SYNTHETIC_CLOCK", "2026-12-27")
    # 101 rows of ₹10.00 + 20 rows of ₹1.00 -> filter gt ₹5 must yield exact 101 rows = ₹1,010.00
    rows = [
        {"id": f"hi-{i}", "category_slug": "food", "tx_type": "expense", "amount_paise": 1000, "occurred_on": "2026-12-10", "merchant": "Meal"}
        for i in range(101)
    ] + [
        {"id": f"lo-{i}", "category_slug": "food", "tx_type": "expense", "amount_paise": 100, "occurred_on": "2026-12-10", "merchant": "Mint"}
        for i in range(20)
    ]
    orch = _PaginatedOrch(rows, emit_aggregate_summary=True)
    svc = FinanceAssistantService(
        orchestrator=orch,  # type: ignore[arg-type]
        ollama_client=_ModelSkipsTools(),  # type: ignore[arg-type]
        context_store=ConversationContextStore(max_sessions=5, ttl_seconds=300.0),
    )
    res = await svc.handle_chat(
        user_id="u1",
        session_id="s-thr",
        user_message="Show food transactions above ₹5 in December 2026",
    )
    assert "101" in res["reply"]
    assert "₹1,010.00" in res["reply"]
    assert date(2026, 12, 27)  # keep unused import clean


@pytest.mark.unit
def test_generate_secrets_prod_mode_and_no_overwrite(tmp_path: Path) -> None:
    target = tmp_path / ".env.prod"
    created1, p1 = generate_env_file(mode="prod", output_path=target)
    assert created1 is True and p1 == target
    content1 = target.read_text(encoding="utf-8")
    assert "change-me-" not in content1
    assert "APP_ENV=production" in content1
    assert "REDIS_PASSWORD=" in content1 and "OPS_DIAGNOSTICS_TOKEN=" in content1
    # Verify all generated secrets are independent & non-empty
    kv = {
        ln.split("=", 1)[0]: ln.split("=", 1)[1]
        for ln in content1.splitlines()
        if ln and not ln.startswith("#") and "=" in ln
    }
    secret_keys = [
        "OPS_DIAGNOSTICS_TOKEN",
        "POSTGRES_ADMIN_PASSWORD",
        "POSTGRES_HOST_PASSWORD",
        "POSTGRES_SERVER_PASSWORD",
        "POSTGRES_TX_SERVER_PASSWORD",
        "POSTGRES_BUDGET_SERVER_PASSWORD",
        "POSTGRES_ANALYTICS_SERVER_PASSWORD",
        "REDIS_PASSWORD",
        "SESSION_SECRET",
        "MCP_IDENTITY_SECRET",
        "APPROVAL_SECRET",
    ]
    vals = [kv[k] for k in secret_keys]
    assert len(set(vals)) == len(vals), "Generated production secrets must all be unique"

    # Second call MUST NOT overwrite existing secrets!
    created2, _ = generate_env_file(mode="prod", output_path=target)
    assert created2 is False
    assert target.read_text(encoding="utf-8") == content1


@pytest.mark.unit
def test_drops_hallucinated_multi_category_on_unscoped_read_query() -> None:
    """When user names zero categories on a read query, hallucinated multi-category LLM args are stripped."""
    svc = FinanceAssistantService.__new__(FinanceAssistantService)
    corrections: list[dict[str, object]] = []
    eff, sanitized, err = svc._validate_and_normalize_call(
        call_name="transactions__filter_transactions",
        raw_args={"month": "2026-11", "tx_type": "expense", "limit": 2, "category_slug": "groceries, healthcare"},
        entry=None,
        user_message="Show my 2 largest expenses in November 2026.",
        today_ist=date(2026, 12, 27),
        user_categories=[],
        corrections=corrections,
        user_id="u1",
        session_id="s1",
    )
    assert err is None
    assert eff == "transactions__filter_transactions"
    assert "category_slug" not in sanitized
    assert any(c.get("type") == "drop_unrequested_hallucinated_category" for c in corrections)

    # Negative control 1: when user mentions ambiguous category term ("bills") on a read tool,
    # STILL return clarification instead of silently dropping!
    _, _, err_bills = svc._validate_and_normalize_call(
        call_name="transactions__filter_transactions",
        raw_args={"month": "2026-11", "category_slug": "utilities, rent"},
        entry=None,
        user_message="Show my bills for November 2026.",
        today_ist=date(2026, 12, 27),
        user_categories=[],
        corrections=[],
        user_id="u1",
        session_id="s1",
    )
    assert err_bills is not None and "Multiple distinct categories" in err_bills

    # Negative control 2: write tools NEVER silently drop ambiguous categories!
    _, _, err_write = svc._validate_and_normalize_call(
        call_name="transactions__add_transaction",
        raw_args={"amount_inr": "500.00", "category_slug": "groceries, healthcare", "tx_type": "expense"},
        entry=None,
        user_message="Add ₹500 expense today.",
        today_ist=date(2026, 12, 27),
        user_categories=[],
        corrections=[],
        user_id="u1",
        session_id="s1",
    )
    assert err_write is not None and "Multiple distinct categories" in err_write
