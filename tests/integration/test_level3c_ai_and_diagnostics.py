"""Level 3C regression tests: capability-driven candidate retrieval, multi-intent planning,
compact LLM facts & UTF-8 rupee handling, grounding validation, contextual follow-ups,
ExceptionGroup 401 auth classification, and protected MCP/AI diagnostics.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from unittest.mock import AsyncMock, patch

import httpx2
import pytest
from fastapi.testclient import TestClient

from backend.app.api.main import create_app
from backend.app.host.policy import PolicyRegistry
from backend.app.llm.assistant import (
    _build_compact_tool_facts,
    _validate_llm_prose,
)
from backend.app.llm.planner import build_multi_intent_plan
from backend.app.llm.retriever import retrieve_candidate_tools
from backend.app.mcp_clients.client_manager import (
    MCPHostError,
    MCPHostManager,
    _unwrap_http_status_error,
)
from backend.app.mcp_clients.transport import ServerTransportConfig
from shared.contracts.schemas import ToolCapabilityEntry
from shared.observability.metrics import get_metrics_registry

pytestmark = pytest.mark.integration


def _make_tool(server: str, name: str, desc: str, *, approval: bool = False, authorized: bool = True, params: list[str] | None = None) -> ToolCapabilityEntry:
    props = {p: {"type": "string", "description": p} for p in (params or [])}
    return ToolCapabilityEntry(
        server_name=server,
        tool_name=name,
        qualified_name=f"{server}__{name}",
        description=desc,
        input_schema={"type": "object", "properties": props},
        requires_approval=approval,
        authorized=authorized,
    )


def _sample_catalog() -> list[ToolCapabilityEntry]:
    return [
        _make_tool("analytics", "get_monthly_expenses", "Monthly income gross refund net expense totals", params=["month"]),
        _make_tool("analytics", "get_top_categories", "Top spending categories ranked by net expense", params=["month", "limit"]),
        _make_tool("analytics", "compare_monthly_expenses", "Compare spending across two months", params=["month_a", "month_b"]),
        _make_tool("analytics", "calculate_average_spending", "Average daily spending per day", params=["month"]),
        _make_tool("analytics", "generate_monthly_report", "Full consolidated monthly financial report summary", params=["month"]),
        _make_tool("analytics", "detect_unusual_transactions", "Detect unusual spending spikes outliers", params=["month"]),
        _make_tool("analytics", "detect_recurring_expenses", "Detect recurring expenses and bills", params=["lookback_days"]),
        _make_tool("analytics", "get_daily_spending", "Daily spending series chart", params=["month"]),
        _make_tool("analytics", "get_overview_metrics", "Overview dashboard KPI metrics", params=["month"]),
        _make_tool("analytics", "get_category_trends", "Category trends over time", params=["months_back"]),
        _make_tool("budgets", "check_budget_status", "Check budget limit utilization status", params=["month", "category_slug"]),
        _make_tool("budgets", "get_remaining_budget", "Remaining amount left in budget", params=["month", "category_slug"]),
        _make_tool("budgets", "get_budget_summary", "Summary of all monthly budgets", params=["month"]),
        _make_tool("budgets", "get_budget_alerts", "Unread budget alerts notifications", params=["month", "unread_only"]),
        _make_tool("budgets", "create_budget", "Create monthly budget limit", approval=True, params=["category_slug", "limit_inr", "month"]),
        _make_tool("transactions", "get_transactions", "List recent recorded transactions", params=["month", "page"]),
        _make_tool("transactions", "filter_transactions", "Filter transactions by category merchant amount date type", params=["month", "category_slug", "merchant", "min_amount_inr"]),
        _make_tool("transactions", "add_transaction", "Add new expense income refund transaction", approval=True, params=["tx_type", "amount_inr", "category_slug", "occurred_on"]),
        _make_tool("transactions", "delete_transaction", "Delete transaction permanently", approval=True, params=["transaction_id"]),
        _make_tool("transactions", "suggest_category", "Suggest category for merchant", params=["merchant"]),
        _make_tool("transactions", "secret_unauthorized", "Should never be retrieved", authorized=False),
    ]


def test_dynamic_candidate_retrieval_and_authorization_bounds() -> None:
    catalog = _sample_catalog()

    # 1. Dual-part paraphrase (wf1-paraphrase pattern) MUST retrieve BOTH get_monthly_expenses and get_top_categories
    r1 = retrieve_candidate_tools(
        "What is my total net expense in December 2026 and where did most of my money go?",
        catalog,
        max_tools=7,
    )
    q1 = {t.qualified_name for t in r1.tools}
    assert "analytics__get_monthly_expenses" in q1
    assert "analytics__get_top_categories" in q1
    assert "transactions__secret_unauthorized" not in q1
    assert "transactions__delete_transaction" not in q1
    assert len(r1.ranked) == 7
    assert r1.retrieval_ms >= 0.0

    # 2. Explicit report request MUST prioritize generate_monthly_report
    r2 = retrieve_candidate_tools(
        "Give me a full financial summary for December 2026 including income, expenses, refunds, and budgets.",
        catalog,
        max_tools=7,
    )
    assert "analytics__generate_monthly_report" in {t.qualified_name for t in r2.tools}

    # 3. Unseen wording "bulk of my money" & "net outflow"
    r3 = retrieve_candidate_tools(
        "Where did the bulk of my money go in December 2026?",
        catalog,
        max_tools=7,
    )
    assert "analytics__get_top_categories" in {t.qualified_name for t in r3.tools}

    # 4. Deterministic ranking stability across repeated calls
    r1_again = retrieve_candidate_tools(
        "What is my total net expense in December 2026 and where did most of my money go?",
        catalog,
        max_tools=7,
    )
    assert [t.qualified_name for t in r1.tools] == [t.qualified_name for t in r1_again.tools]

    # 5. Category suggest & budget alerts & create write
    assert "transactions__suggest_category" in {
        t.qualified_name for t in retrieve_candidate_tools("Which category should I assign to a Swiggy lunch?", catalog).tools
    }
    assert "transactions__add_transaction" in {
        t.qualified_name for t in retrieve_candidate_tools("Record ₹450 for groceries today.", catalog).tools
    }


def test_compact_facts_strip_paise_and_preserve_rupee_and_validator_strict() -> None:
    cmp_res = {
        "month_a": "2026-11",
        "month_b": "2026-12",
        "month_a_net_expense_paise": 3300000,
        "month_a_net_expense_inr_formatted": "₹33,000.00",
        "month_b_net_expense_paise": 4000000,
        "month_b_net_expense_inr_formatted": "₹40,000.00",
        "difference_paise": 700000,
        "difference_inr_formatted": "₹7,000.00",
        "percentage_change": "21.21",
    }
    facts = _build_compact_tool_facts("compare_monthly_expenses", cmp_res)
    dumped = json.dumps(facts, ensure_ascii=False)
    assert "₹33,000.00" in dumped
    assert "₹40,000.00" in dumped
    assert "\\u20b9" not in dumped
    assert "_paise" not in dumped
    assert facts["direction"] == "increased"
    assert "₹33,000.00" in facts["must_include"]

    # Grounding validator MUST still reject \u20b9->9 mangled values and 100x paise errors
    traces = [{"tool_name": "compare_monthly_expenses", "result": cmp_res}]
    bad_reasons = _validate_llm_prose("In 2026-11 you spent ₹933,000.00 and in 2026-12 ₹940,000.00.", traces)
    assert any("ungrounded_monetary_amount" in r for r in bad_reasons)
    good_reasons = _validate_llm_prose(
        "Your net spending increased from ₹33,000.00 in November 2026 to ₹40,000.00 in December 2026 (+₹7,000.00, 21.21%).",
        traces,
    )
    assert good_reasons == []


def test_multi_intent_planner_paraphrases_and_write_gate() -> None:
    auth_tools = {t.qualified_name for t in _sample_catalog() if t.authorized}
    p1 = build_multi_intent_plan(
        user_message="What is my total December 2026 spending and are there any unusual transactions?",
        today_ist=date(2026, 12, 24),
        user_categories=None,
        authorized_tools=auth_tools,
    )
    assert p1 is not None
    assert {"analytics__get_monthly_expenses", "analytics__detect_unusual_transactions"}.issubset(
        {s.qualified_tool for s in p1.subtasks}
    )

    p2 = build_multi_intent_plan(
        user_message="Show my total December 2026 spending and add ₹250 as a food expense for today.",
        today_ist=date(2026, 12, 24),
        user_categories=None,
        authorized_tools=auth_tools,
    )
    assert p2 is not None
    assert p2.unmatched_write_clause is not None
    assert all("add_transaction" not in s.qualified_tool for s in p2.subtasks)


def test_unwrap_exception_group_401_and_auth_rejection_classification() -> None:
    req = httpx2.Request("POST", "http://127.0.0.1:8111/mcp")
    resp = httpx2.Response(401, request=req)
    err = httpx2.HTTPStatusError("401 Unauthorized", request=req, response=resp)
    eg = ExceptionGroup("unhandled errors in TaskGroup", [err])
    unwrapped = _unwrap_http_status_error(eg)
    assert unwrapped is not None
    assert unwrapped.response.status_code == 401


@pytest.mark.asyncio
async def test_http_401_init_classified_as_auth_rejection_not_transport_failure() -> None:
    mgr = MCPHostManager(
        policy=PolicyRegistry(),
        configs=[
            ServerTransportConfig(
                server_name="transactions",
                transport="streamable_http",
                endpoint_url="http://127.0.0.1:8199/mcp",
            )
        ],
        timeout_seconds=5.0,
    )
    metrics = get_metrics_registry()
    before_auth = sum(
        s["value"]
        for s in metrics.snapshot_dict()["metrics"]["finpilot_mcp_auth_rejections_total"]["series"]
    )
    before_tx_fail = sum(
        s["value"]
        for s in metrics.snapshot_dict()["metrics"]["finpilot_mcp_transport_failures_total"]["series"]
    )
    req = httpx2.Request("POST", "http://127.0.0.1:8199/mcp")
    eg = ExceptionGroup("tg", [httpx2.HTTPStatusError("401", request=req, response=httpx2.Response(401, request=req))])

    class _FakeActor:
        _task = None
        last_used = 0.0

        def __init__(self, *args, **kwargs):
            import asyncio
            self.ready_future = asyncio.get_running_loop().create_future()
            self.ready_future.set_exception(eg)

        def start(self):
            pass

        async def close(self):
            pass

    with patch("backend.app.mcp_clients.client_manager._UserServerActor", _FakeActor):
        with pytest.raises(MCPHostError, match="HTTP 401"):
            await mgr.discover_all(
                user_id=f"u-{uuid.uuid4().hex[:6]}",
                session_id=f"s-{uuid.uuid4().hex[:6]}",
                tolerate_unavailable=False,
            )

    after_auth = sum(
        s["value"]
        for s in metrics.snapshot_dict()["metrics"]["finpilot_mcp_auth_rejections_total"]["series"]
    )
    after_tx_fail = sum(
        s["value"]
        for s in metrics.snapshot_dict()["metrics"]["finpilot_mcp_transport_failures_total"]["series"]
    )
    assert after_auth == before_auth + 1
    assert after_tx_fail == before_tx_fail
    # Healthy server MUST NOT be flipped unavailable on a single revoked session's 401
    assert mgr.get_health_summary()["transactions"]["available"] is not False
    await mgr.shutdown_all()


@pytest.mark.asyncio
async def test_http_401_wire_status_captured_even_when_sdk_wraps_jsonrpc_error() -> None:
    """Verify _FinPilotBearerOriginAuth records HTTP 401 when SDK v2 wraps POST errors into ExceptionGroup/MCPError."""
    from backend.app.mcp_clients.client_manager import _FinPilotBearerOriginAuth

    req = httpx2.Request("POST", "http://127.0.0.1:8199/mcp")
    auth = _FinPilotBearerOriginAuth(token="tok-dummy", origin="http://127.0.0.1:8000")
    flow = auth.auth_flow(req)
    sent_req = next(flow)
    assert sent_req.headers["Authorization"] == "Bearer tok-dummy"
    with pytest.raises(StopIteration):
        flow.send(httpx2.Response(401, request=sent_req))
    assert auth.last_auth_status_code == 401

    mgr = MCPHostManager(
        policy=PolicyRegistry(),
        configs=[
            ServerTransportConfig(
                server_name="analytics",
                transport="streamable_http",
                endpoint_url="http://127.0.0.1:8199/mcp",
            )
        ],
        timeout_seconds=5.0,
    )
    metrics = get_metrics_registry()
    before_auth = sum(
        s["value"]
        for s in metrics.snapshot_dict()["metrics"]["finpilot_mcp_auth_rejections_total"]["series"]
    )
    before_tx_fail = sum(
        s["value"]
        for s in metrics.snapshot_dict()["metrics"]["finpilot_mcp_transport_failures_total"]["series"]
    )
    sdk_wrapped = ExceptionGroup("TaskGroup", [RuntimeError("Server returned an error response")])

    class _FakeSdkActor:
        _task = None
        last_used = 0.0
        last_auth_status_code = 401

        def __init__(self, *args, **kwargs):
            import asyncio
            self.ready_future = asyncio.get_running_loop().create_future()
            self.ready_future.set_exception(sdk_wrapped)

        def start(self):
            pass

        async def close(self):
            pass

    with patch("backend.app.mcp_clients.client_manager._UserServerActor", _FakeSdkActor):
        with pytest.raises(MCPHostError, match="HTTP 401"):
            await mgr.discover_all(
                user_id=f"u-{uuid.uuid4().hex[:6]}",
                session_id=f"s-{uuid.uuid4().hex[:6]}",
                tolerate_unavailable=False,
            )

    after_auth = sum(
        s["value"]
        for s in metrics.snapshot_dict()["metrics"]["finpilot_mcp_auth_rejections_total"]["series"]
    )
    after_tx_fail = sum(
        s["value"]
        for s in metrics.snapshot_dict()["metrics"]["finpilot_mcp_transport_failures_total"]["series"]
    )
    assert after_auth == before_auth + 1
    assert after_tx_fail == before_tx_fail
    assert mgr.get_health_summary()["analytics"]["available"] is not False
    await mgr.shutdown_all()


def test_ops_status_exposes_sanitized_mcp_capabilities(pg_test_env: dict[str, str]) -> None:
    app = create_app()
    with TestClient(app) as client:
        with patch.object(
            app.state.services.ollama_client,
            "health_check",
            new=AsyncMock(return_value={"available": True, "model": "llama3.2:3b", "error_class": None}),
        ):
            r = client.get("/api/ops/status")
            assert r.status_code == 200
            data = r.json()
            assert "mcp_capabilities" in data
            caps = data["mcp_capabilities"]
            assert {"total_tools", "authorized_tools", "read_only_tools", "approval_required_tools", "tools"}.issubset(caps.keys())
            # Zero customer/private fields
            raw = r.text
            assert "email" not in raw.lower()
            assert "amount_paise" not in raw.lower()
