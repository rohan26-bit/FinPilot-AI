"""Real isolated PostgreSQL + MCP integration tests for Level 3E.2 exact pagination
(101, 201, 2001+ rows, refunds, zero-net offsetting baseline, threshold filter, and RLS).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine, text

from backend.app.approvals.service import ApprovalService
from backend.app.auth.service import authenticate_and_create_session, register_user
from backend.app.host.orchestrator import HostOrchestrator
from backend.app.host.policy import PolicyRegistry
from backend.app.host.workflows import FinancialWorkflowCoordinator
from backend.app.llm.assistant import FinanceAssistantService
from backend.app.llm.ollama_client import OllamaChatResult
from backend.app.mcp_clients.client_manager import MCPHostManager


class _SkipToolsOllama:
    model = "llama3.2:3b"
    num_ctx = 3072
    seed = 42

    async def chat(self, **kwargs):
        return OllamaChatResult(model="llama3.2:3b", content="", tool_calls=[], prompt_eval_count=8, eval_count=2)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_postgres_mcp_exact_aggregation_101_201_and_2001_rows_with_rls(
    pg_test_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FINPILOT_SYNTHETIC_CLOCK", "2026-12-27")
    email_a = f"pg-pag-a-{uuid.uuid4().hex[:8]}@test.local"
    email_b = f"pg-pag-b-{uuid.uuid4().hex[:8]}@test.local"
    register_user(email=email_a, full_name="Pag A", password="PagPass!2026")
    register_user(email=email_b, full_name="Pag B", password="PagPass!2026")
    pa, _ = authenticate_and_create_session(email=email_a, password="PagPass!2026")
    pb, _ = authenticate_and_create_session(email=email_b, password="PagPass!2026")

    eng = create_engine(pg_test_env["admin_url"])
    with eng.begin() as conn:
        food_id = conn.execute(text("SELECT id FROM categories WHERE slug='food' AND user_id IS NULL")).scalar_one()
        # User A: 101 Dec food expenses of ₹1 + 1 Nov food expense of ₹1
        rows_a = [
            {
                "id": str(uuid.uuid4()),
                "uid": pa.user_id,
                "cid": str(food_id),
                "ttype": "expense",
                "amt": 100,
                "dt": f"2026-12-{(i % 27) + 1:02d}",
                "merch": "Chai Point",
                "desc": f"row {i}",
            }
            for i in range(101)
        ] + [
            {
                "id": str(uuid.uuid4()),
                "uid": pa.user_id,
                "cid": str(food_id),
                "ttype": "expense",
                "amt": 100,
                "dt": "2026-11-05",
                "merch": "Chai Point",
                "desc": "nov row",
            }
        ]
        # User B: 2001 Dec food expenses of ₹1 + offsetting Nov ₹500 expense & ₹500 refund (net ₹0.00!)
        rows_b = [
            {
                "id": str(uuid.uuid4()),
                "uid": pb.user_id,
                "cid": str(food_id),
                "ttype": "expense",
                "amt": 100,
                "dt": f"2026-12-{(i % 27) + 1:02d}",
                "merch": "Bulk Test",
                "desc": f"bulk {i}",
            }
            for i in range(2001)
        ] + [
            {"id": str(uuid.uuid4()), "uid": pb.user_id, "cid": str(food_id), "ttype": "expense", "amt": 50000, "dt": "2026-11-10", "merch": "Offset", "desc": "exp"},
            {"id": str(uuid.uuid4()), "uid": pb.user_id, "cid": str(food_id), "ttype": "refund", "amt": 50000, "dt": "2026-11-12", "merch": "Offset", "desc": "ref"},
        ]
        ins = text(
            "INSERT INTO transactions (id, user_id, category_id, tx_type, amount_paise, currency, occurred_on, occurred_at, merchant, description, source, version) "
            "VALUES (:id, :uid, :cid, :ttype, :amt, 'INR', :dt, now(), :merch, :desc, 'seed', 1)"
        )
        # The October refund sorts onto page three, outside the first 100 expenses.
        october = [
            {**rows_a[0], "id": str(uuid.uuid4()), "dt": "2026-10-02"}
            for _ in range(200)
        ]
        october.append({
            **rows_a[0], "id": str(uuid.uuid4()), "dt": "2026-10-01", "ttype": "refund", "amt": 1250,
        })
        conn.execute(ins, october)
        conn.execute(ins, rows_a)
        conn.execute(ins, rows_b)
    eng.dispose()

    policy = PolicyRegistry()
    manager = MCPHostManager(policy=policy, timeout_seconds=15.0)
    approvals = ApprovalService(policy=policy, mcp_manager=manager)
    orch = HostOrchestrator(mcp_manager=manager, policy=policy, approval_service=approvals)
    svc = FinanceAssistantService(
        orchestrator=orch,
        ollama_client=_SkipToolsOllama(),  # type: ignore[arg-type]
        workflow_coordinator=FinancialWorkflowCoordinator(orch),
    )
    try:
        # Direct MCP SQL aggregate check (User A page_size=10 MUST still return exact ₹101.00 across 101 rows!)
        mcp_a = await manager.call_tool(
            user_id=pa.user_id,
            session_id=pa.session_id,
            server_name="transactions",
            tool_name="filter_transactions",
            arguments={"month": "2026-12", "category_slug": "food", "page": 1, "page_size": 10},
        )
        assert mcp_a["total_count"] == 101
        assert len(mcp_a["items"]) == 10
        assert mcp_a["aggregate_summary"]["exact"] is True
        assert mcp_a["aggregate_summary"]["net_expense_paise"] == 10100

        october_page = await manager.call_tool(
            user_id=pa.user_id,
            session_id=pa.session_id,
            server_name="transactions",
            tool_name="filter_transactions",
            arguments={"month": "2026-10", "category_slug": "food", "page": 1, "page_size": 100,
                       "sort_by": "occurred_on", "sort_order": "desc"},
        )
        assert october_page["total_count"] == 201 and october_page["total_pages"] == 3
        assert len(october_page["items"]) == 100
        assert all(item["tx_type"] == "expense" for item in october_page["items"])
        summary = october_page["aggregate_summary"]
        assert summary["exact"] is True and summary["total_matching_count"] == 201
        assert (summary["gross_expense_paise"], summary["refund_paise"], summary["net_expense_paise"]) == (
            20000, 1250, 18750,
        )

        # Assistant comparison (User A: Dec ₹101.00 vs Nov ₹1.00, diff ₹100.00; RLS hides User B's 2001 rows!)
        res_a = await svc.handle_chat(
            user_id=pa.user_id,
            session_id=pa.session_id,
            user_message="Compare food spending in November 2026 and December 2026",
        )
        assert "₹101.00" in res_a["reply"], res_a["reply"]
        assert "₹1.00" in res_a["reply"]
        assert "₹100.00" in res_a["reply"]
        assert "2,001.00" not in res_a["reply"]

        # Assistant comparison (User B: Dec ₹2,001.00 vs Nov ₹0.00 zero net baseline offsetting activity!)
        res_b = await svc.handle_chat(
            user_id=pb.user_id,
            session_id=pb.session_id,
            user_message="Compare food spending in November 2026 and December 2026",
        )
        assert "₹2,001.00" in res_b["reply"], res_b["reply"]
        assert "₹0.00" in res_b["reply"]
        assert "zero net baseline (offsetting activity)" in res_b["reply"]
        assert "no previous activity" not in res_b["reply"]
    finally:
        await manager.shutdown_all()
