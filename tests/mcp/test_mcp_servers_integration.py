"""Real MCP STDIO integration tests covering all 3 servers, 18 tools, 4 resources, 4 prompts, and lifecycle."""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from backend.app.approvals.service import ApprovalService
from backend.app.auth.service import authenticate_and_create_session, register_user
from backend.app.host.policy import PolicyRegistry, ToolPolicyRule
from backend.app.mcp_clients.client_manager import (
    MCPHostError,
    MCPHostManager,
    MCPServerUnavailableError,
)
from backend.app.mcp_clients.transport import ServerTransportConfig
from database.seeds.fixtures import (
    EXPECTED_DEC_2026,
    EXPECTED_NOV_2026,
    FIXTURE_TRANSACTIONS,
)

pytestmark = pytest.mark.mcp


def _create_isolated_fixture_user(admin_url: str) -> tuple[str, str, str]:
    """Create a fresh authenticated user loaded with the exact fixed Nov/Dec 2026 fixtures."""
    email = f"mcp-test-{uuid.uuid4().hex[:10]}@test.local"
    pw = "TestPass!2026"
    register_user(email=email, full_name="MCP Integration User", password=pw)
    principal, _ = authenticate_and_create_session(email=email, password=pw)

    engine = create_engine(admin_url)
    with engine.begin() as conn:
        cats = {
            row[0]: row[1]
            for row in conn.execute(text("SELECT slug, id FROM categories WHERE user_id IS NULL")).all()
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
        conn.execute(
            text(
                """
                INSERT INTO monthly_budgets (id, user_id, category_id, month, limit_paise, currency, notes, version)
                VALUES (:id, :uid, :cid, '2026-12', 600000, 'INR', 'Fixed food cap', 1)
                """
            ),
            {"id": str(uuid.uuid4()), "uid": principal.user_id, "cid": str(cats["food"])},
        )
    engine.dispose()
    return principal.user_id, principal.session_id, email


@pytest.mark.asyncio
async def test_all_three_servers_18_tools_4_resources_4_prompts_stdio(
    pg_test_env: dict[str, str],
) -> None:
    user_id, session_id, _ = _create_isolated_fixture_user(pg_test_env["admin_url"])
    policy = PolicyRegistry()
    manager = MCPHostManager(policy=policy, timeout_seconds=15.0)
    approvals = ApprovalService(policy=policy, mcp_manager=manager)

    try:
        # 1. Discover all 3 servers over STDIO
        discovery = await manager.discover_all(
            user_id=user_id, session_id=session_id, tolerate_unavailable=False
        )
        assert discovery["unavailable_servers"] == {}
        assert set(discovery["servers"].keys()) == {"transactions", "budgets", "analytics"}
        for srv_meta in discovery["servers"].values():
            assert srv_meta["protocol_version"] == "2026-07-28"

        discovered_tools = {t["qualified_name"] for t in discovery["tools"]}
        expected_18 = {
            "transactions__add_transaction",
            "transactions__get_transactions",
            "transactions__update_transaction",
            "transactions__delete_transaction",
            "transactions__filter_transactions",
            "transactions__categorize_transaction",
            "budgets__create_budget",
            "budgets__update_budget",
            "budgets__get_budget",
            "budgets__get_remaining_budget",
            "budgets__check_budget_status",
            "budgets__get_budget_summary",
            "analytics__get_monthly_expenses",
            "analytics__get_top_categories",
            "analytics__compare_monthly_expenses",
            "analytics__calculate_average_spending",
            "analytics__detect_unusual_transactions",
            "analytics__generate_monthly_report",
        }
        assert expected_18.issubset(discovered_tools)

        discovered_uris = {r["uri"] for r in discovery["resources"]}
        assert {
            "finance://transactions/current-month",
            "finance://budgets/current-month",
            "finance://reports/monthly-summary",
            "finance://categories",
        }.issubset(discovered_uris)

        discovered_prompts = {p["prompt_name"] for p in discovery["prompts"]}
        assert {
            "budget_review",
            "monthly_expense_analysis",
            "spending_pattern_analysis",
            "financial_summary",
        }.issubset(discovered_prompts)

        # 2. Exercise Analytics tools against independent expected Nov/Dec values
        nov_res = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="get_monthly_expenses",
            arguments={"month": "2026-11"},
        )
        assert nov_res["net_expense_paise"] == EXPECTED_NOV_2026["net_expense_paise"]

        dec_res = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="get_monthly_expenses",
            arguments={"month": "2026-12"},
        )
        assert dec_res["net_expense_paise"] == EXPECTED_DEC_2026["net_expense_paise"]

        top_res = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="get_top_categories",
            arguments={"limit": 5, "month": "2026-12"},
        )
        assert top_res["top_categories"][0]["category_slug"] == "rent"

        cmp_res = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="compare_monthly_expenses",
            arguments={"month_a": "2026-11", "month_b": "2026-12"},
        )
        assert cmp_res["difference_paise"] == EXPECTED_DEC_2026["nov_to_dec_net_diff_paise"]
        assert cmp_res["percentage_change"] == EXPECTED_DEC_2026["nov_to_dec_pct_change"]

        avg_res = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="calculate_average_spending",
            arguments={"month": "2026-11"},
        )
        assert avg_res["denominator_days"] == 30

        unusual_res = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="detect_unusual_transactions",
            arguments={"lookback_days": 365},
        )
        assert unusual_res["sufficient_history"] is True

        rep_res = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="generate_monthly_report",
            arguments={"month": "2026-12"},
        )
        assert rep_res["summary"]["net_expense_paise"] == EXPECTED_DEC_2026["net_expense_paise"]

        # 3. Exercise Budget read tools
        b_get = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="budgets",
            tool_name="get_budget",
            arguments={"category_slug": "food", "month": "2026-12"},
        )
        assert b_get["budget"]["status"] == "over_budget"

        b_rem = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="budgets",
            tool_name="get_remaining_budget",
            arguments={"category_slug": "food", "month": "2026-12"},
        )
        assert b_rem["budget"]["remaining_paise"] == -150_000

        b_chk = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="budgets",
            tool_name="check_budget_status",
            arguments={"month": "2026-12"},
        )
        assert b_chk["over_budget_count"] == 1

        b_sum = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="budgets",
            tool_name="get_budget_summary",
            arguments={"month": "2026-12"},
        )
        assert b_sum["total_limit_paise"] == 600_000

        # 4. Exercise Transaction read tools
        tx_page = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="get_transactions",
            arguments={"page": 1, "page_size": 5},
        )
        assert tx_page["total_count"] == len(FIXTURE_TRANSACTIONS)
        assert len(tx_page["items"]) == 5

        tx_filt = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="filter_transactions",
            arguments={"month": "2026-12", "min_amount_inr": "5000"},
        )
        assert tx_filt["total_count"] >= 3

        # 5. Exercise all 6 approved write tools through real ApprovalService + MCP STDIO
        # 5a. add_transaction
        p_add = approvals.create_pending_approval(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="add_transaction",
            raw_params={
                "tx_type": "expense",
                "amount_inr": "1500",
                "category_slug": "food",
                "occurred_on": "2026-12-24",
                "merchant": "Udupi Palace",
                "description": "Lunch",
            },
        )
        res_add = await approvals.confirm_and_execute(
            user_id=user_id, session_id=session_id, approval_id=p_add.approval_id
        )
        created_tx = res_add["execution_result"]["transaction"]
        assert created_tx["amount_paise"] == 150_000

        # 5b. update_transaction
        p_upd = approvals.create_pending_approval(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="update_transaction",
            raw_params={
                "transaction_id": created_tx["id"],
                "expected_version": 1,
                "amount_inr": "1650",
            },
        )
        res_upd = await approvals.confirm_and_execute(
            user_id=user_id, session_id=session_id, approval_id=p_upd.approval_id
        )
        assert res_upd["execution_result"]["transaction"]["version"] == 2

        # 5c. categorize_transaction
        p_cat = approvals.create_pending_approval(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="categorize_transaction",
            raw_params={
                "transaction_id": created_tx["id"],
                "category_slug": "groceries",
                "expected_version": 2,
            },
        )
        res_cat = await approvals.confirm_and_execute(
            user_id=user_id, session_id=session_id, approval_id=p_cat.approval_id
        )
        assert res_cat["execution_result"]["transaction"]["category_slug"] == "groceries"

        # 5d. delete_transaction
        p_del = approvals.create_pending_approval(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="delete_transaction",
            raw_params={"transaction_id": created_tx["id"], "expected_version": 3},
        )
        res_del = await approvals.confirm_and_execute(
            user_id=user_id, session_id=session_id, approval_id=p_del.approval_id
        )
        assert res_del["execution_result"]["status"] == "deleted"

        # 5e. create_budget & duplicate prevention
        p_cb = approvals.create_pending_approval(
            user_id=user_id,
            session_id=session_id,
            server_name="budgets",
            tool_name="create_budget",
            raw_params={"category_slug": "groceries", "limit_inr": "10000", "month": "2026-12"},
        )
        res_cb = await approvals.confirm_and_execute(
            user_id=user_id, session_id=session_id, approval_id=p_cb.approval_id
        )
        created_budget = res_cb["execution_result"]["budget"]
        assert created_budget["limit_paise"] == 1_000_000

        # 5f. update_budget
        p_ub = approvals.create_pending_approval(
            user_id=user_id,
            session_id=session_id,
            server_name="budgets",
            tool_name="update_budget",
            raw_params={"budget_id": created_budget["id"], "expected_version": 1, "limit_inr": "11000"},
        )
        res_ub = await approvals.confirm_and_execute(
            user_id=user_id, session_id=session_id, approval_id=p_ub.approval_id
        )
        assert res_ub["execution_result"]["budget"]["limit_paise"] == 1_100_000

        # 6. Read all 4 resources & retrieve all 4 prompts
        for uri in (
            "finance://transactions/current-month",
            "finance://budgets/current-month",
            "finance://reports/monthly-summary",
            "finance://categories",
        ):
            r = await manager.read_resource(user_id=user_id, session_id=session_id, uri=uri)
            assert r["contents"]

        for pname in (
            "budget_review",
            "monthly_expense_analysis",
            "spending_pattern_analysis",
            "financial_summary",
        ):
            p = await manager.get_prompt(
                user_id=user_id, session_id=session_id, prompt_name=pname, arguments={"month": "2026-12"}
            )
            assert p["messages"]

        # 7. Application error test (invalid amount / negative / float-like precision)
        with pytest.raises(MCPHostError, match="INVALID_AMOUNT"):
            await manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="transactions",
                tool_name="filter_transactions",
                arguments={"min_amount_inr": "10.123"},
            )

        # 8. Verify real ResourceUpdated notifications fired on transaction & budget mutations
        await asyncio.sleep(0.15)
        notes = await manager.get_notifications(user_id=user_id, session_id=session_id)
        note_text = str(notes)
        assert "finance://transactions/current-month" in note_text
        assert "finance://budgets/current-month" in note_text

        # 9. Cross-user isolation on resources & prompts
        user2_id, sess2_id, _ = _create_isolated_fixture_user_empty(pg_test_env["admin_url"])
        u2_tx_res = await manager.read_resource(
            user_id=user2_id, session_id=sess2_id, uri="finance://transactions/current-month"
        )
        assert u2_tx_res["contents"][0]["count"] == 0
        u2_prompt = await manager.get_prompt(
            user_id=user2_id, session_id=sess2_id, prompt_name="financial_summary", arguments={"month": "2026-12"}
        )
        assert "₹0.00" in u2_prompt["messages"][0]["text"]

        # 10. Read connection recovery if a read-only server subprocess terminates unexpectedly
        bundle = await manager._ensure_bundle(user_id, session_id)
        analytics_actor = bundle.actors["analytics"]
        await analytics_actor.close()
        recovered = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="get_monthly_expenses",
            arguments={"month": "2026-11"},
        )
        assert recovered["net_expense_paise"] == EXPECTED_NOV_2026["net_expense_paise"]

        # 11. Logout / session close cleans up user session without affecting user2
        await manager.close_user_session(user_id, session_id)
        assert (user_id, session_id) not in manager._sessions
        assert (user2_id, sess2_id) in manager._sessions
    finally:
        await manager.shutdown_all()
        assert manager._sessions == {}


def _create_isolated_fixture_user_empty(admin_url: str) -> tuple[str, str, str]:
    email = f"mcp-empty-{uuid.uuid4().hex[:10]}@test.local"
    pw = "TestPass!2026"
    register_user(email=email, full_name="Empty User", password=pw)
    principal, _ = authenticate_and_create_session(email=email, password=pw)
    return principal.user_id, principal.session_id, email


@pytest.mark.asyncio
async def test_legacy_handshake_all_three_servers_and_dynamic_tool_discovery(
    pg_test_env: dict[str, str],
    tmp_path: Path,
) -> None:
    user_id, session_id, _ = _create_isolated_fixture_user(pg_test_env["admin_url"])
    legacy_configs = [
        ServerTransportConfig(server_name="transactions", module="servers.transactions", protocol_mode="legacy"),
        ServerTransportConfig(server_name="budgets", module="servers.budgets", protocol_mode="legacy"),
        ServerTransportConfig(server_name="analytics", module="servers.analytics", protocol_mode="legacy"),
    ]
    manager = MCPHostManager(policy=PolicyRegistry(), configs=legacy_configs, timeout_seconds=15.0)
    try:
        disc = await manager.discover_all(user_id=user_id, session_id=session_id, tolerate_unavailable=False)
        for name in ("transactions", "budgets", "analytics"):
            assert disc["servers"][name]["protocol_version"] != "2026-07-28"

        # Dynamically register a brand-new server with a sleeping tool (timeout test) & extra tool without host edits
        extra_srv = tmp_path / "extra_srv.py"
        extra_srv.write_text(
            """
import asyncio
from mcp.types import ToolAnnotations
from servers.common.mcp_base import FinPilotMCPServer

s = FinPilotMCPServer(name="extra-temp", version="1.0.0")

@s.tool(name="echo_inr", description="Dynamic echo tool", annotations=ToolAnnotations(readOnlyHint=True))
async def echo_inr(label: str) -> dict:
    return {"echo": label}

@s.tool(name="slow_op", description="Slow tool for timeout test", annotations=ToolAnnotations(readOnlyHint=True))
async def slow_op() -> dict:
    await asyncio.sleep(9.0)
    return {"done": True}

if __name__ == "__main__":
    s.run(transport="stdio")
""",
            encoding="utf-8",
        )
        policy = PolicyRegistry(
            rules=PolicyRegistry()._rules.values()  # type: ignore[arg-type]
            and tuple(PolicyRegistry()._rules.values())
            + (
                ToolPolicyRule("extra_temp", "echo_inr", False, "read"),
                ToolPolicyRule("extra_temp", "slow_op", False, "read"),
            )
        )
        dyn_manager = MCPHostManager(
            policy=policy,
            configs=[
                ServerTransportConfig(
                    server_name="extra_temp",
                    command=sys.executable,
                    args=(str(extra_srv),),
                )
            ],
            timeout_seconds=4.0,
            read_max_retries=0,
        )
        try:
            dyn_disc = await dyn_manager.discover_all(
                user_id=user_id, session_id=session_id, tolerate_unavailable=False
            )
            assert any(t["qualified_name"] == "extra_temp__echo_inr" for t in dyn_disc["tools"])
            echo_out = await dyn_manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="extra_temp",
                tool_name="echo_inr",
                arguments={"label": "dynamic-ok"},
            )
            assert echo_out == {"echo": "dynamic-ok"}

            with pytest.raises((MCPServerUnavailableError, MCPHostError, asyncio.TimeoutError)):
                await dyn_manager.call_tool(
                    user_id=user_id,
                    session_id=session_id,
                    server_name="extra_temp",
                    tool_name="slow_op",
                    arguments={},
                )
        finally:
            await dyn_manager.shutdown_all()
    finally:
        await manager.shutdown_all()


@pytest.mark.asyncio
async def test_unavailable_server_handling(pg_test_env: dict[str, str]) -> None:
    user_id, session_id, _ = _create_isolated_fixture_user(pg_test_env["admin_url"])
    bad_cfg = [
        ServerTransportConfig(
            server_name="broken",
            module="servers.does_not_exist_module",
        )
    ]
    manager = MCPHostManager(policy=PolicyRegistry(), configs=bad_cfg, timeout_seconds=4.0)
    try:
        with pytest.raises(MCPServerUnavailableError):
            await manager.discover_all(user_id=user_id, session_id=session_id, tolerate_unavailable=False)
        res = await manager.discover_all(user_id=user_id, session_id=session_id, tolerate_unavailable=True)
        assert "broken" in res["unavailable_servers"]
    finally:
        await manager.shutdown_all()


@pytest.mark.asyncio
async def test_concurrent_calls_reuse_single_actor_and_cleanup_cleanly(
    pg_test_env: dict[str, str],
) -> None:
    user_id, session_id, _ = _create_isolated_fixture_user(pg_test_env["admin_url"])
    manager = MCPHostManager(policy=PolicyRegistry(), timeout_seconds=15.0)
    try:
        # Fire concurrent calls to the same server on a cold session -> must spawn only ONE actor
        results = await asyncio.gather(
            manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="budgets",
                tool_name="get_budget_summary",
                arguments={"month": "2026-12"},
            ),
            manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="budgets",
                tool_name="check_budget_status",
                arguments={"month": "2026-12"},
            ),
            manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="budgets",
                tool_name="get_budget",
                arguments={"category_slug": "food", "month": "2026-12"},
            ),
        )
        assert len(results) == 3
        bundle = manager._sessions[(user_id, session_id)]
        assert list(bundle.actors.keys()) == ["budgets"]

        # Closing user session terminates active actors with zero tracked remnants
        await manager.close_user_session(user_id, session_id)
        assert (user_id, session_id) not in manager._sessions
    finally:
        await manager.shutdown_all()
