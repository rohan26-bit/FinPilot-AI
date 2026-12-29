"""Level 2A integration tests: advanced filtering, multi-server workflows & partial failures, and multi-turn conversation context."""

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
from backend.app.llm.context import ConversationContextStore
from backend.app.llm.ollama_client import OllamaChatResult, OllamaClient
from backend.app.mcp_clients.client_manager import MCPHostError, MCPHostManager
from backend.app.mcp_clients.transport import ServerTransportConfig
from database.seeds.fixtures import EXPECTED_DEC_2026, EXPECTED_NOV_2026, FIXTURE_TRANSACTIONS

pytestmark = pytest.mark.integration


def _seed_user_with_fixtures(admin_url: str) -> tuple[str, str]:
    email = f"l2a-ctx-{uuid.uuid4().hex[:8]}@test.local"
    pw = "Level2APass!2026"
    register_user(email=email, full_name="Level2A User", password=pw)
    principal, _ = authenticate_and_create_session(email=email, password=pw)

    engine = create_engine(admin_url)
    with engine.begin() as conn:
        cats = {
            r[0]: r[1]
            for r in conn.execute(text("SELECT slug, id FROM categories WHERE user_id IS NULL")).all()
        }
        for tx in FIXTURE_TRANSACTIONS:
            conn.execute(
                text(
                    """
                    INSERT INTO transactions
                    (id, user_id, category_id, tx_type, amount_paise, currency, occurred_on, occurred_at, merchant, description, source, version)
                    VALUES (:id, :uid, :cid, :ttype, :amt, 'INR', :dt, now(), :merch, :desc, 'seed', 1)
                    """
                ),
                {
                    "id": str(uuid.uuid4()),
                    "uid": principal.user_id,
                    "cid": str(cats[str(tx["category_slug"])]),
                    "ttype": tx["tx_type"],
                    "amt": tx["amount_paise"],
                    "dt": tx["occurred_on"],
                    "merch": tx["merchant"],
                    "desc": tx["description"],
                },
            )
        for cat_slug, limit_p in (("food", 600_000), ("groceries", 800_000)):
            conn.execute(
                text(
                    """
                    INSERT INTO monthly_budgets (id, user_id, category_id, month, limit_paise, currency, notes, version)
                    VALUES (:id, :uid, :cid, '2026-12', :lim, 'INR', 'Test budget', 1)
                    """
                ),
                {"id": str(uuid.uuid4()), "uid": principal.user_id, "cid": str(cats[cat_slug]), "lim": limit_p},
            )
    engine.dispose()
    return principal.user_id, principal.session_id


@pytest.mark.asyncio
async def test_advanced_transaction_filtering_and_partial_report_failure(
    pg_test_env: dict[str, str],
) -> None:
    user_id, session_id = _seed_user_with_fixtures(pg_test_env["admin_url"])
    policy = PolicyRegistry()
    manager = MCPHostManager(policy=policy, timeout_seconds=15.0)
    approvals = ApprovalService(policy=policy, mcp_manager=manager)
    orch = HostOrchestrator(mcp_manager=manager, policy=policy, approval_service=approvals)
    wf = FinancialWorkflowCoordinator(orchestrator=orch)

    try:
        # 1. Multi-category + strict bounds + amount sorting
        res = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="filter_transactions",
            arguments={
                "month": "2026-12",
                "category_slugs": ["food", "groceries", "travel"],
                "gt_amount_inr": "3500",
                "lt_amount_inr": "9500",
                "sort_by": "amount_paise",
                "sort_order": "desc",
            },
        )
        amts = [t["amount_paise"] for t in res["items"]]
        assert amts == [900_000, 500_000, 420_000]

        # 2. Merchant + description + custom date range
        merch_res = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="filter_transactions",
            arguments={
                "start_date": "2026-12-01",
                "end_date": "2026-12-31",
                "merchant": "Swiggy",
                "description_search": "Lunch",
            },
        )
        assert merch_res["total_count"] == 1
        assert merch_res["items"][0]["amount_paise"] == 330_000

        # 3. Workflow 5 genuine 3-server orchestration + consistency check
        report = await wf.run_monthly_report(user_id=user_id, session_id=session_id, month="2026-12")
        assert report["orchestration"]["complete"] is True
        assert report["orchestration"]["partial_failure"] is False
        assert report["orchestration"]["consistent"] is True
        assert set(report["orchestration"]["servers_used"]) == {
            "transactions",
            "budgets",
            "analytics",
        }
        assert report["summary"]["net_expense_paise"] == EXPECTED_DEC_2026["net_expense_paise"]

        # 4. Invalid filter bound inversion rejected cleanly
        with pytest.raises(MCPHostError):
            await manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="transactions",
                tool_name="filter_transactions",
                arguments={"min_amount_inr": "5000", "max_amount_inr": "1000"},
            )
    finally:
        await manager.shutdown_all()

    # 5. Partial failure detection: analytics unavailable -> Workflow 5 must NOT return complete=True
    broken_cfgs = [
        ServerTransportConfig(server_name="transactions", transport="stdio", module="servers.transactions"),
        ServerTransportConfig(server_name="budgets", transport="stdio", module="servers.budgets"),
        ServerTransportConfig(server_name="analytics", transport="stdio", module="servers.broken_analytics"),
    ]
    broken_mgr = MCPHostManager(policy=policy, configs=broken_cfgs, timeout_seconds=15.0)
    broken_orch = HostOrchestrator(
        mcp_manager=broken_mgr,
        policy=policy,
        approval_service=ApprovalService(policy=policy, mcp_manager=broken_mgr),
    )
    broken_wf = FinancialWorkflowCoordinator(orchestrator=broken_orch)
    try:
        partial = await broken_wf.run_monthly_report(
            user_id=user_id, session_id=session_id, month="2026-12"
        )
        assert partial["complete"] is False
        assert partial["partial_failure"] is True
        assert "analytics" in partial["errors"]
        assert "transactions" in partial["servers_used"]
        assert "budgets" in partial["servers_used"]
    finally:
        await broken_mgr.shutdown_all()


class _ScriptedOllamaClient(OllamaClient):
    """Test double simulating deterministic LLM tool choices for turn 1 while testing real MCP & Context."""

    def __init__(self, script: list[OllamaChatResult]) -> None:
        super().__init__()
        self._script = list(script)

    async def chat(self, **kwargs):  # type: ignore[override]
        if self._script:
            return self._script.pop(0)
        return OllamaChatResult(content="Verified financial summary.", tool_calls=[], raw_message={})


@pytest.mark.asyncio
async def test_multi_turn_conversation_context_followup_and_invalidation(
    pg_test_env: dict[str, str],
) -> None:
    user_a, sess_a = _seed_user_with_fixtures(pg_test_env["admin_url"])
    user_b, sess_b = _seed_user_with_fixtures(pg_test_env["admin_url"])

    policy = PolicyRegistry()
    manager = MCPHostManager(policy=policy, timeout_seconds=15.0)
    approvals = ApprovalService(policy=policy, mcp_manager=manager)
    orch = HostOrchestrator(mcp_manager=manager, policy=policy, approval_service=approvals)
    wf = FinancialWorkflowCoordinator(orchestrator=orch)
    ctx_store = ConversationContextStore(max_sessions=20, ttl_seconds=60.0)

    scripted_llm = _ScriptedOllamaClient(
        [
            # Turn 1: "How much did I spend on food this month?"
            OllamaChatResult(
                model="llama3.2:3b",
                content="",
                tool_calls=[
                    {
                        "name": "transactions__filter_transactions",
                        "arguments": {"month": "2026-12", "category_slug": "food"},
                    }
                ],
                raw_message={
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "transactions__filter_transactions",
                                "arguments": {"month": "2026-12", "category_slug": "food"},
                            }
                        }
                    ],
                },
            ),
            OllamaChatResult(
                model="llama3.2:3b",
                content="You spent ₹7,500.00 across 2 food transactions in 2026-12.",
                tool_calls=[],
                raw_message={},
            ),
            # Budget turn 1: "Show my grocery budget."
            OllamaChatResult(
                model="llama3.2:3b",
                content="",
                tool_calls=[
                    {
                        "name": "budgets__get_budget",
                        "arguments": {"category_slug": "groceries", "month": "2026-12"},
                    }
                ],
                raw_message={
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "budgets__get_budget",
                                "arguments": {"category_slug": "groceries", "month": "2026-12"},
                            }
                        }
                    ],
                },
            ),
            OllamaChatResult(
                model="llama3.2:3b",
                content="Your Groceries budget for 2026-12 has a limit of ₹8,000.00 and net spending of ₹5,000.00.",
                tool_calls=[],
                raw_message={},
            ),
        ]
    )

    assistant = FinanceAssistantService(
        orchestrator=orch,
        ollama_client=scripted_llm,
        workflow_coordinator=wf,
        context_store=ctx_store,
    )

    try:
        # Turn 1: Food this month (2026-12)
        t1 = await assistant.handle_chat(
            user_id=user_a,
            session_id=sess_a,
            user_message="How much did I spend on food this month?",
        )
        assert t1["status"] == "completed"

        # Turn 2: Contextual follow-up -> previous month (2026-11) food spending
        t2 = await assistant.handle_chat(
            user_id=user_a, session_id=sess_a, user_message="What about last month?"
        )
        assert t2["status"] == "completed"
        assert "4,500.00" in t2["reply"]

        # Turn 3: Compare both (2026-11 vs 2026-12) — MUST preserve food-only category constraint!
        t3 = await assistant.handle_chat(
            user_id=user_a, session_id=sess_a, user_message="Compare both."
        )
        assert t3["status"] == "completed"
        assert EXPECTED_NOV_2026["net_expense_paise"] == 3_300_000
        assert "4,500.00" in t3["reply"] and "7,500.00" in t3["reply"]
        assert "3,000.00" in t3["reply"]
        assert "33,000.00" not in t3["reply"] and "40,000.00" not in t3["reply"]

        # Turn 4: Show individual transactions (reuses active food + 2026-11 context)
        t4 = await assistant.handle_chat(
            user_id=user_a, session_id=sess_a, user_message="Show the individual transactions."
        )
        assert t4["status"] == "completed"
        assert "Swiggy" in t4["reply"]

        # Turn 5: Which one was the largest? (in 2026-12 food: Zomato ₹4,200 > Swiggy ₹3,300)
        t5 = await assistant.handle_chat(
            user_id=user_a, session_id=sess_a, user_message="Which one was the largest?"
        )
        assert t5["status"] == "completed"
        assert "Zomato" in t5["reply"] and "4,200.00" in t5["reply"]

        t6 = await assistant.handle_chat(
            user_id=user_a,
            session_id=sess_a,
            user_message="Which transactions were made at this merchant?",
        )
        assert t6["status"] == "completed"
        assert "Zomato" in t6["reply"]

        # Cross-user isolation: User B must NOT see User A's context
        b_res = await assistant.handle_chat(
            user_id=user_b, session_id=sess_b, user_message="Compare both."
        )
        assert b_res["status"] == "clarification_needed"

        # Turn 7: "Show my grocery budget." -> "Increase it to ₹12,000." -> MUST require approval
        b1 = await assistant.handle_chat(
            user_id=user_a, session_id=sess_a, user_message="Show my grocery budget."
        )
        assert b1["status"] == "completed"

        # Ambiguous write without amount must NEVER reuse earlier amount -> clarification
        b_no_amt = await assistant.handle_chat(
            user_id=user_a, session_id=sess_a, user_message="Update it"
        )
        assert b_no_amt["status"] == "clarification_needed"
        assert not b_no_amt["proposals"]

        b2 = await assistant.handle_chat(
            user_id=user_a, session_id=sess_a, user_message="Increase it to ₹12,000."
        )
        assert b2["status"] == "approval_required"
        assert len(b2["proposals"]) == 1
        prop = b2["proposals"][0]
        assert prop["tool_name"] == "update_budget"
        assert prop["parameters"]["limit_inr"] == "12000.00"

        # Verify zero write before confirmation
        before_b = await manager.call_tool(
            user_id=user_a,
            session_id=sess_a,
            server_name="budgets",
            tool_name="get_budget",
            arguments={"category_slug": "groceries", "month": "2026-12"},
        )
        assert before_b["budget"]["limit_paise"] == 800_000

        # Confirm via ApprovalService -> persists ₹12,000.00
        await approvals.confirm_and_execute(
            user_id=user_a, session_id=sess_a, approval_id=prop["approval_id"]
        )
        after_b = await manager.call_tool(
            user_id=user_a,
            session_id=sess_a,
            server_name="budgets",
            tool_name="get_budget",
            arguments={"category_slug": "groceries", "month": "2026-12"},
        )
        assert after_b["budget"]["limit_paise"] == 1_200_000

        # Session logout invalidation clears context immediately
        assistant.clear_session_history(user_id=user_a, session_id=sess_a)
        assert assistant.get_context(user_id=user_a, session_id=sess_a) is None
        post_logout = await assistant.handle_chat(
            user_id=user_a, session_id=sess_a, user_message="Increase it to ₹15,000."
        )
        assert post_logout["status"] == "clarification_needed"
    finally:
        await manager.shutdown_all()
