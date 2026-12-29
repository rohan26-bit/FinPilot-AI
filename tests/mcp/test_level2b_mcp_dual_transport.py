"""Dual-transport (STDIO + Streamable HTTP) verification for all Level 2B MCP tools and resources."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from backend.app.auth.service import authenticate_and_create_session, register_user
from backend.app.host.policy import PolicyRegistry
from backend.app.mcp_clients.client_manager import MCPHostManager
from backend.app.mcp_clients.transport import ServerTransportConfig
from backend.app.security.db import reset_host_engine
from servers.common.db import reset_server_engine

pytestmark = pytest.mark.mcp


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _spawn_http_server(server_name: str, db_url: str, tmp_path: Path) -> tuple[subprocess.Popen[bytes], str]:
    port = _free_port()
    env = os.environ.copy()
    env["MCP_TRANSPORT"] = "streamable_http"
    env["MCP_SERVER_HOST"] = "127.0.0.1"
    env["MCP_SERVER_PORT"] = str(port)
    env["MCP_HTTP_PATH"] = "/mcp"
    env["SERVER_DATABASE_URL"] = db_url
    log_path = tmp_path / f"l2b_http_{server_name}_{port}.log"
    fh = log_path.open("ab")
    try:
        proc = subprocess.Popen(
            [sys.executable, "-m", f"servers.{server_name}"],
            env=env,
            stdout=fh,
            stderr=subprocess.STDOUT,
        )
    finally:
        fh.close()
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"HTTP server {server_name} exited early: {log_path.read_text(errors='replace')}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.4):
                return proc, f"http://127.0.0.1:{port}/mcp"
        except OSError:
            time.sleep(0.15)
    proc.terminate()
    raise TimeoutError(f"HTTP server {server_name} did not listen on port {port}")


@pytest.mark.asyncio
async def test_level2b_tools_and_resources_over_stdio_and_streamable_http(
    pg_test_env: dict[str, str], tmp_path: Path
) -> None:
    reset_host_engine()
    reset_server_engine()
    email = f"l2b-dual-{uuid.uuid4().hex[:6]}@test.local"
    register_user(email=email, full_name="Dual Transport User", password="StrongPass!2026")
    principal, _ = authenticate_and_create_session(email=email, password="StrongPass!2026")

    tx_proc, tx_url = _spawn_http_server("transactions", pg_test_env["tx_url"], tmp_path)
    b_proc, b_url = _spawn_http_server("budgets", pg_test_env["budget_url"], tmp_path)
    a_proc, a_url = _spawn_http_server("analytics", pg_test_env["analytics_url"], tmp_path)

    stdio_mgr = MCPHostManager(policy=PolicyRegistry(), timeout_seconds=15.0)
    http_mgr = MCPHostManager(
        policy=PolicyRegistry(),
        timeout_seconds=15.0,
        configs=[
            ServerTransportConfig(server_name="transactions", transport="streamable_http", endpoint_url=tx_url),
            ServerTransportConfig(server_name="budgets", transport="streamable_http", endpoint_url=b_url),
            ServerTransportConfig(server_name="analytics", transport="streamable_http", endpoint_url=a_url),
        ],
    )
    try:
        for label, mgr in (("stdio", stdio_mgr), ("streamable_http", http_mgr)):
            reg = await mgr.discover_all(user_id=principal.user_id, session_id=principal.session_id)
            names = {t["qualified_name"] for t in reg["tools"]}
            expected_subset = {
                "transactions__add_transaction",
                "transactions__suggest_category",
                "transactions__create_receipt_draft",
                "transactions__commit_receipt_transaction",
                "budgets__create_budget",
                "budgets__get_budget_alerts",
                "budgets__get_budget_alert_preferences",
                "analytics__generate_monthly_report",
                "analytics__detect_recurring_expenses",
                "analytics__get_subscription_summary",
                "analytics__get_upcoming_recurring_payments",
                "analytics__get_category_trends",
            }
            assert expected_subset.issubset(names), f"Missing tools over {label}: {expected_subset - names}"

            r_drafts = await mgr.read_resource(
                user_id=principal.user_id, session_id=principal.session_id, uri="finance://receipts/drafts"
            )
            r_alerts = await mgr.read_resource(
                user_id=principal.user_id, session_id=principal.session_id, uri="finance://alerts/unread"
            )
            r_rec = await mgr.read_resource(
                user_id=principal.user_id, session_id=principal.session_id, uri="finance://analytics/recurring"
            )
            assert r_drafts["contents"]
            assert r_alerts["contents"]
            assert r_rec["contents"]

        s_sug = await stdio_mgr.call_tool(
            user_id=principal.user_id,
            session_id=principal.session_id,
            server_name="transactions",
            tool_name="suggest_category",
            arguments={"merchant": "Apollo Pharmacy"},
        )
        h_sug = await http_mgr.call_tool(
            user_id=principal.user_id,
            session_id=principal.session_id,
            server_name="transactions",
            tool_name="suggest_category",
            arguments={"merchant": "Apollo Pharmacy"},
        )
        assert s_sug["category_slug"] == h_sug["category_slug"] == "healthcare"

        s_rec = await stdio_mgr.call_tool(
            user_id=principal.user_id,
            session_id=principal.session_id,
            server_name="analytics",
            tool_name="detect_recurring_expenses",
            arguments={},
        )
        h_rec = await http_mgr.call_tool(
            user_id=principal.user_id,
            session_id=principal.session_id,
            server_name="analytics",
            tool_name="detect_recurring_expenses",
            arguments={},
        )
        assert s_rec["active_count"] == h_rec["active_count"]
    finally:
        await stdio_mgr.shutdown_all()
        await http_mgr.shutdown_all()
        for proc in (tx_proc, b_proc, a_proc):
            if proc.poll() is None:
                proc.terminate()
        for proc in (tx_proc, b_proc, a_proc):
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
