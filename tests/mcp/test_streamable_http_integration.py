"""Real MCP Streamable HTTP & Mixed Transport integration, parity, and security tests."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Generator
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, text

from backend.app.approvals.service import ApprovalService
from backend.app.auth.service import authenticate_and_create_session, register_user, revoke_session
from backend.app.config.settings import get_settings
from backend.app.host.policy import PolicyRegistry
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
from shared.security.tokens import issue_mcp_identity_token

pytestmark = pytest.mark.mcp

HTTP_TEST_PORTS = {
    "transactions": 8111,
    "budgets": 8112,
    "analytics": 8113,
}


def _wait_for_port(
    host: str,
    port: int,
    proc: subprocess.Popen[bytes],
    log_path: Path,
    timeout_s: float = 15.0,
) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        rc = proc.poll()
        if rc is not None:
            log_tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
            raise RuntimeError(
                f"MCP HTTP server exited early (code={rc}) on {host}:{port}.\n{log_tail}"
            )
        try:
            with socket.create_connection((host, port), timeout=0.4):
                return
        except OSError:
            time.sleep(0.15)
    log_tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
    raise RuntimeError(
        f"MCP HTTP server failed to listen on {host}:{port} within {timeout_s}s.\n{log_tail}"
    )


def _spawn_http_server(
    server_name: str,
    port: int,
    log_dir: Path,
    server_db_url: str | None = None,
) -> tuple[subprocess.Popen[bytes], Path]:
    log_path = log_dir / f"{server_name}_{port}.log"
    env = os.environ.copy()
    env["MCP_TRANSPORT"] = "streamable_http"
    env["MCP_SERVER_HOST"] = "127.0.0.1"
    env["MCP_SERVER_PORT"] = str(port)
    env["MCP_HTTP_PATH"] = "/mcp"
    if server_db_url:
        env["SERVER_DATABASE_URL"] = server_db_url
    # Close handles via subprocess after redirection so child owns open file
    log_fh = log_path.open("ab")
    try:
        proc = subprocess.Popen(
            [sys.executable, "-m", f"servers.{server_name}"],
            env=env,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
        )
    finally:
        log_fh.close()
    _wait_for_port("127.0.0.1", port, proc, log_path, timeout_s=15.0)
    return proc, log_path


@pytest.fixture
def http_mcp_cluster(
    pg_test_env: dict[str, str], tmp_path: Path
) -> Generator[dict[str, ServerTransportConfig], None, None]:
    """Start all three independent MCP servers over genuine Streamable HTTP."""
    procs: list[subprocess.Popen[bytes]] = []
    configs: dict[str, ServerTransportConfig] = {}
    role_url_map = {
        "transactions": pg_test_env.get("tx_url"),
        "budgets": pg_test_env.get("budget_url"),
        "analytics": pg_test_env.get("analytics_url"),
    }
    try:
        for srv_name, port in HTTP_TEST_PORTS.items():
            proc, _ = _spawn_http_server(srv_name, port, tmp_path, role_url_map.get(srv_name))
            procs.append(proc)
            configs[srv_name] = ServerTransportConfig(
                server_name=srv_name,
                transport="streamable_http",
                endpoint_url=f"http://127.0.0.1:{port}/mcp",
                protocol_mode="auto",
            )
        yield configs
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.terminate()
        for proc in procs:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


DEC_FIXTURE_TX_COUNT = len(
    [t for t in FIXTURE_TRANSACTIONS if str(t["occurred_on"]).startswith("2026-12")]
)


def _create_isolated_fixture_user(admin_url: str, *, empty: bool = False) -> tuple[str, str, str]:
    email = f"http-mcp-{uuid.uuid4().hex[:10]}@test.local"
    pw = "HttpMcpPass!2026"
    register_user(email=email, full_name="HTTP MCP User", password=pw)
    principal, _ = authenticate_and_create_session(email=email, password=pw)
    if not empty:
        engine = create_engine(admin_url)
        with engine.begin() as conn:
            cats = {
                row[0]: row[1]
                for row in conn.execute(
                    text("SELECT slug, id FROM categories WHERE user_id IS NULL")
                ).all()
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
async def test_streamable_http_all_18_tools_4_resources_4_prompts_and_notifications(
    pg_test_env: dict[str, str],
    http_mcp_cluster: dict[str, ServerTransportConfig],
) -> None:
    user_id, session_id, _ = _create_isolated_fixture_user(pg_test_env["admin_url"])
    policy = PolicyRegistry()
    manager = MCPHostManager(
        policy=policy,
        configs=list(http_mcp_cluster.values()),
        timeout_seconds=15.0,
    )
    approvals = ApprovalService(policy=policy, mcp_manager=manager)

    try:
        # 1. Discover all 3 Streamable HTTP servers (2026-07-28 modern handshake + pagination)
        discovery = await manager.discover_all(
            user_id=user_id, session_id=session_id, tolerate_unavailable=False
        )
        assert discovery["unavailable_servers"] == {}
        assert set(discovery["servers"].keys()) == {"transactions", "budgets", "analytics"}
        for srv_meta in discovery["servers"].values():
            assert srv_meta["protocol_version"] == "2026-07-28"
            assert srv_meta["transport"] == "streamable_http"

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

        # 2. Read tools & pagination across all 3 Streamable HTTP servers
        tx_page1 = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="get_transactions",
            arguments={"month": "2026-12", "page": 1, "page_size": 3},
        )
        tx_page2 = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="get_transactions",
            arguments={"month": "2026-12", "page": 2, "page_size": 3},
        )
        assert tx_page1["total_count"] == DEC_FIXTURE_TX_COUNT
        assert len(tx_page1["items"]) == 3
        assert len(tx_page2["items"]) == 3
        assert {x["id"] for x in tx_page1["items"]}.isdisjoint(
            {x["id"] for x in tx_page2["items"]}
        )

        filtered_adv = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="filter_transactions",
            arguments={
                "month": "2026-12",
                "category_slugs": ["food", "travel"],
                "gt_amount_inr": "1000",
                "sort_by": "amount_paise",
                "sort_order": "desc",
            },
        )
        assert filtered_adv["total_count"] >= 1
        amounts = [t["amount_paise"] for t in filtered_adv["items"]]
        assert all(a > 100_000 for a in amounts)
        assert amounts == sorted(amounts, reverse=True)

        b_get = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="budgets",
            tool_name="get_budget",
            arguments={"category_slug": "food", "month": "2026-12"},
        )
        assert b_get["budget"]["limit_paise"] == 600_000

        b_rem = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="budgets",
            tool_name="get_remaining_budget",
            arguments={"category_slug": "food", "month": "2026-12"},
        )
        assert b_rem["budget"]["remaining_paise"] == 600_000 - EXPECTED_DEC_2026["food_net_spent_paise"]

        b_stat = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="budgets",
            tool_name="check_budget_status",
            arguments={"month": "2026-12"},
        )
        assert b_stat["budgets"]

        b_sum = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="budgets",
            tool_name="get_budget_summary",
            arguments={"month": "2026-12"},
        )
        assert len(b_sum["budgets"]) == 1
        assert b_sum["total_limit_paise"] == 600_000

        a_mon = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="get_monthly_expenses",
            arguments={"month": "2026-12"},
        )
        assert a_mon["net_expense_paise"] == EXPECTED_DEC_2026["net_expense_paise"]

        a_top = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="get_top_categories",
            arguments={"month": "2026-12", "limit": 5},
        )
        assert a_top["top_categories"][0]["category_slug"] == "rent"

        a_cmp = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="compare_monthly_expenses",
            arguments={"month_a": "2026-11", "month_b": "2026-12"},
        )
        assert a_cmp["month_a_net_expense_paise"] == EXPECTED_NOV_2026["net_expense_paise"]

        a_avg = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="calculate_average_spending",
            arguments={"month": "2026-12"},
        )
        assert a_avg["calendar_days_in_month"] == 31

        a_unusual = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="detect_unusual_transactions",
            arguments={"month": "2026-12"},
        )
        assert "flagged_transactions" in a_unusual

        a_rep = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="generate_monthly_report",
            arguments={"month": "2026-12"},
        )
        assert a_rep["summary"]["net_expense_paise"] == EXPECTED_DEC_2026["net_expense_paise"]

        # 3. All 6 approval-gated mutation tools over Streamable HTTP
        p_add = approvals.create_pending_approval(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="add_transaction",
            raw_params={
                "tx_type": "expense",
                "amount_inr": "450.50",
                "category_slug": "food",
                "occurred_on": "2026-12-25",
                "merchant": "HTTP Cafe",
                "description": "Streamable HTTP Coffee",
            },
        )
        res_add = await approvals.confirm_and_execute(
            user_id=user_id, session_id=session_id, approval_id=p_add.approval_id
        )
        created_tx = res_add["execution_result"]["transaction"]
        assert created_tx["amount_paise"] == 45_050

        p_upd = approvals.create_pending_approval(
            user_id=user_id,
            session_id=session_id,
            server_name="transactions",
            tool_name="update_transaction",
            raw_params={
                "transaction_id": created_tx["id"],
                "expected_version": 1,
                "amount_inr": "500.25",
            },
        )
        res_upd = await approvals.confirm_and_execute(
            user_id=user_id, session_id=session_id, approval_id=p_upd.approval_id
        )
        assert res_upd["execution_result"]["transaction"]["amount_paise"] == 50_025
        assert res_upd["execution_result"]["transaction"]["version"] == 2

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

        p_ub = approvals.create_pending_approval(
            user_id=user_id,
            session_id=session_id,
            server_name="budgets",
            tool_name="update_budget",
            raw_params={"budget_id": created_budget["id"], "expected_version": 1, "limit_inr": "12000"},
        )
        res_ub = await approvals.confirm_and_execute(
            user_id=user_id, session_id=session_id, approval_id=p_ub.approval_id
        )
        assert res_ub["execution_result"]["budget"]["limit_paise"] == 1_200_000

        # 4. Resources and prompts over Streamable HTTP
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

        # 5. Application error, unknown tool error, & ResourceUpdated notifications over HTTP
        with pytest.raises(MCPHostError, match="INVALID_AMOUNT"):
            await manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="transactions",
                tool_name="filter_transactions",
                arguments={"min_amount_inr": "10.123"},
            )

        with pytest.raises(MCPHostError):
            await manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name="transactions",
                tool_name="nonexistent_tool",
                arguments={},
            )

        # Read connection recovery if an HTTP actor drops
        bundle = await manager._ensure_bundle(user_id, session_id)
        await bundle.actors["analytics"].close()
        recovered = await manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="get_monthly_expenses",
            arguments={"month": "2026-11"},
        )
        assert recovered["net_expense_paise"] == EXPECTED_NOV_2026["net_expense_paise"]

        await asyncio.sleep(0.2)
        notes = await manager.get_notifications(user_id=user_id, session_id=session_id)
        note_text = str(notes)
        assert "finance://transactions/current-month" in note_text
        assert "finance://budgets/current-month" in note_text
    finally:
        await manager.shutdown_all()


@pytest.mark.asyncio
async def test_streamable_http_legacy_mode_and_stdio_parity_and_mixed_transports(
    pg_test_env: dict[str, str],
    http_mcp_cluster: dict[str, ServerTransportConfig],
) -> None:
    user_id, session_id, _ = _create_isolated_fixture_user(pg_test_env["admin_url"])

    # A. Legacy mode across all 3 HTTP servers
    legacy_http = [
        ServerTransportConfig(
            server_name=name,
            transport="streamable_http",
            endpoint_url=cfg.endpoint_url,
            protocol_mode="legacy",
        )
        for name, cfg in http_mcp_cluster.items()
    ]
    mgr_legacy = MCPHostManager(policy=PolicyRegistry(), configs=legacy_http, timeout_seconds=15.0)
    try:
        disc = await mgr_legacy.discover_all(
            user_id=user_id, session_id=session_id, tolerate_unavailable=False
        )
        for name in ("transactions", "budgets", "analytics"):
            assert disc["servers"][name]["protocol_version"] != "2026-07-28"
    finally:
        await mgr_legacy.shutdown_all()

    # B. Mixed transport configuration: transactions=STDIO, budgets=HTTP, analytics=HTTP
    mixed_cfg = [
        ServerTransportConfig(server_name="transactions", transport="stdio", module="servers.transactions"),
        http_mcp_cluster["budgets"],
        http_mcp_cluster["analytics"],
    ]
    mgr_mixed = MCPHostManager(policy=PolicyRegistry(), configs=mixed_cfg, timeout_seconds=15.0)
    try:
        mixed_disc = await mgr_mixed.discover_all(
            user_id=user_id, session_id=session_id, tolerate_unavailable=False
        )
        assert mixed_disc["servers"]["transactions"]["transport"] == "stdio"
        assert mixed_disc["servers"]["budgets"]["transport"] == "streamable_http"
        assert mixed_disc["servers"]["analytics"]["transport"] == "streamable_http"

        http_analytics = await mgr_mixed.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="generate_monthly_report",
            arguments={"month": "2026-12"},
        )
    finally:
        await mgr_mixed.shutdown_all()

    # C. STDIO baseline parity on identical user fixtures
    stdio_cfg = [
        ServerTransportConfig(server_name="transactions", transport="stdio", module="servers.transactions"),
        ServerTransportConfig(server_name="budgets", transport="stdio", module="servers.budgets"),
        ServerTransportConfig(server_name="analytics", transport="stdio", module="servers.analytics"),
    ]
    mgr_stdio = MCPHostManager(policy=PolicyRegistry(), configs=stdio_cfg, timeout_seconds=15.0)
    try:
        stdio_analytics = await mgr_stdio.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name="analytics",
            tool_name="generate_monthly_report",
            arguments={"month": "2026-12"},
        )
        assert stdio_analytics["summary"] == http_analytics["summary"]
        assert stdio_analytics["categories"] == http_analytics["categories"]
        assert stdio_analytics["budget_comparisons"] == http_analytics["budget_comparisons"]
    finally:
        await mgr_stdio.shutdown_all()


@pytest.mark.asyncio
async def test_streamable_http_security_auth_origin_host_revocation_and_tenant_isolation(
    pg_test_env: dict[str, str],
    http_mcp_cluster: dict[str, ServerTransportConfig],
) -> None:
    user_a, sess_a, _ = _create_isolated_fixture_user(pg_test_env["admin_url"])
    user_b, sess_b, _ = _create_isolated_fixture_user(pg_test_env["admin_url"], empty=True)
    settings = get_settings()
    tx_url = http_mcp_cluster["transactions"].endpoint_url
    budgets_url = http_mcp_cluster["budgets"].endpoint_url
    assert tx_url and budgets_url

    token_tx_a = issue_mcp_identity_token(
        secret=settings.mcp_identity_secret,
        user_id=user_a,
        session_id=sess_a,
        audience="transactions",
        token_use="mcp_http",
        scopes=["finpilot:mcp:transactions"],
        resource=tx_url,
    )
    stdio_token_tx_a = issue_mcp_identity_token(
        secret=settings.mcp_identity_secret,
        user_id=user_a,
        session_id=sess_a,
        audience="transactions",
        token_use="mcp_identity",
        scopes=["finpilot:mcp:transactions"],
        resource=tx_url,
    )
    expired_token_tx = issue_mcp_identity_token(
        secret=settings.mcp_identity_secret,
        user_id=user_a,
        session_id=sess_a,
        audience="transactions",
        token_use="mcp_http",
        scopes=["finpilot:mcp:transactions"],
        resource=tx_url,
        ttl_seconds=-10,
    )

    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2026-07-28",
            "capabilities": {},
            "clientInfo": {"name": "sec-probe", "version": "1.0"},
        },
    }

    async with httpx.AsyncClient(timeout=5.0) as client:
        # 1. Unauthenticated HTTP request must fail with 401
        r_unauth = await client.post(
            tx_url,
            json=init_payload,
            headers={"Accept": "application/json, text/event-stream"},
        )
        assert r_unauth.status_code == 401

        # 2. Cross-server token reuse (transactions token sent to budgets HTTP server) -> 401/403
        r_cross = await client.post(
            budgets_url,
            json=init_payload,
            headers={
                "Authorization": f"Bearer {token_tx_a}",
                "Accept": "application/json, text/event-stream",
            },
        )
        assert r_cross.status_code in (401, 403)

        # 2b. STDIO token_use cannot be replayed against Streamable HTTP endpoint -> 401
        r_wrong_use = await client.post(
            tx_url,
            json=init_payload,
            headers={
                "Authorization": f"Bearer {stdio_token_tx_a}",
                "Accept": "application/json, text/event-stream",
            },
        )
        assert r_wrong_use.status_code == 401

        # 3. Expired token -> 401
        r_exp = await client.post(
            tx_url,
            json=init_payload,
            headers={
                "Authorization": f"Bearer {expired_token_tx}",
                "Accept": "application/json, text/event-stream",
            },
        )
        assert r_exp.status_code == 401

        # 4. Disallowed Origin header -> 403
        r_orig = await client.post(
            tx_url,
            json=init_payload,
            headers={
                "Authorization": f"Bearer {token_tx_a}",
                "Origin": "https://evil.example",
                "Accept": "application/json, text/event-stream",
            },
        )
        assert r_orig.status_code == 403

        # 5. Disallowed Host header -> 403/421
        r_host = await client.post(
            tx_url,
            json=init_payload,
            headers={
                "Authorization": f"Bearer {token_tx_a}",
                "Host": "evil.example:8111",
                "Accept": "application/json, text/event-stream",
            },
        )
        assert r_host.status_code in (400, 403, 421)

        # 6. Oversized payload > 1 MiB -> 413
        oversized = json.dumps({"pad": "x" * (1_048_576 + 128)})
        r_big = await client.post(
            tx_url,
            content=oversized,
            headers={
                "Authorization": f"Bearer {token_tx_a}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        assert r_big.status_code == 413

    # 7. Concurrent multi-user HTTP calls maintain strict tenant isolation + session revocation
    manager = MCPHostManager(
        policy=PolicyRegistry(),
        configs=list(http_mcp_cluster.values()),
        timeout_seconds=10.0,
    )
    try:
        res_a, res_b = await asyncio.gather(
            manager.call_tool(
                user_id=user_a,
                session_id=sess_a,
                server_name="transactions",
                tool_name="get_transactions",
                arguments={"month": "2026-12"},
            ),
            manager.call_tool(
                user_id=user_b,
                session_id=sess_b,
                server_name="transactions",
                tool_name="get_transactions",
                arguments={"month": "2026-12"},
            ),
        )
        assert res_a["total_count"] == DEC_FIXTURE_TX_COUNT
        assert res_b["total_count"] == 0

        # Revoking session A invalidates further HTTP MCP calls even with existing session token
        revoke_session(sess_a, user_a)
        with pytest.raises((MCPHostError, MCPServerUnavailableError, Exception)):
            await manager.call_tool(
                user_id=user_a,
                session_id=sess_a,
                server_name="transactions",
                tool_name="get_transactions",
                arguments={"month": "2026-12"},
            )
    finally:
        await manager.shutdown_all()
