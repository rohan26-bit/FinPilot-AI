"""MCP protocol smoke tests using real STDIO subprocesses (modern discover, legacy init, pagination, collisions, notifications)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from backend.app.host.policy import PolicyRegistry, ToolPolicyRule
from backend.app.mcp_clients.client_manager import MCPHostManager, MCPUnauthorizedToolError
from backend.app.mcp_clients.transport import ServerTransportConfig

pytestmark = pytest.mark.mcp

TEMP_SERVER_SCRIPT = """
import os
from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations
from servers.common.mcp_base import FinPilotMCPServer

srv = FinPilotMCPServer(name=os.environ.get("TEST_SRV_NAME", "temp-srv"), version="1.0.0")

@srv.tool(name="ping", description="Collision-safe ping tool", annotations=ToolAnnotations(readOnlyHint=True))
async def ping(tag: str = "ok") -> dict:
    return {"server": os.environ.get("TEST_SRV_NAME", "temp-srv"), "tag": tag}

@srv.tool(name="extra_alpha", description="Extra tool 1", annotations=ToolAnnotations(readOnlyHint=True))
async def extra_alpha() -> dict:
    return {"ok": 1}

@srv.tool(name="extra_beta", description="Extra tool 2", annotations=ToolAnnotations(readOnlyHint=True))
async def extra_beta() -> dict:
    return {"ok": 2}

@srv.tool(name="trigger_update", description="Trigger resource notification", annotations=ToolAnnotations(readOnlyHint=True))
async def trigger_update(ctx: Context) -> dict:
    await ctx.notify_resource_updated("finance://temp/items")
    return {"notified": True}

@srv.resource("finance://temp/items", name="temp_items", mime_type="application/json")
async def temp_items() -> str:
    return '{"items": [1, 2, 3]}'

@srv.prompt(name="temp_prompt", description="Sample prompt")
async def temp_prompt(topic: str = "finance") -> str:
    return f"Prompt for {topic}"

if __name__ == "__main__":
    srv.run(transport="stdio")
"""


@pytest.mark.asyncio
async def test_modern_discovery_legacy_init_pagination_collisions_and_notifications(tmp_path: Path) -> None:
    srv_file = tmp_path / "temp_mcp_srv.py"
    srv_file.write_text(TEMP_SERVER_SCRIPT, encoding="utf-8")

    # 1. Policy allows srv_a.ping, srv_a.trigger_update, srv_b.ping; leaves extra_alpha/extra_beta unauthorized!
    policy = PolicyRegistry(
        rules=(
            ToolPolicyRule("srv_a", "ping", False, "ping"),
            ToolPolicyRule("srv_a", "trigger_update", False, "notify"),
            ToolPolicyRule("srv_b", "ping", False, "ping"),
        )
    )
    configs = [
        ServerTransportConfig(
            server_name="srv_a",
            command=sys.executable,
            args=(str(srv_file),),
            protocol_mode="auto",  # Modern server/discover (2026-07-28)
            extra_env={"TEST_SRV_NAME": "srv_a", "MCP_DISCOVERY_PAGE_SIZE": "2"},
        ),
        ServerTransportConfig(
            server_name="srv_b",
            command=sys.executable,
            args=(str(srv_file),),
            protocol_mode="legacy",  # Legacy initialize + notifications/initialized (2025-11-25)
            extra_env={"TEST_SRV_NAME": "srv_b"},
        ),
    ]

    manager = MCPHostManager(policy=policy, configs=configs, timeout_seconds=10.0)
    try:
        discovery = await manager.discover_all(user_id="user-1", session_id="sess-1", tolerate_unavailable=False)
        assert discovery["unavailable_servers"] == {}

        # Modern 2026-07-28 vs Legacy handshake protocol versions
        assert discovery["servers"]["srv_a"]["protocol_version"] == "2026-07-28"
        assert discovery["servers"]["srv_b"]["protocol_version"] != "2026-07-28"

        # Pagination fetched all 4 tools across 2 pages of size 2
        srv_a_tools = [t for t in discovery["tools"] if t["server_name"] == "srv_a"]
        assert len(srv_a_tools) == 4

        # Collision isolation: srv_a__ping and srv_b__ping both execute cleanly
        res_a = await manager.call_tool(
            user_id="user-1", session_id="sess-1", server_name="srv_a", tool_name="ping", arguments={"tag": "A"}
        )
        res_b = await manager.call_tool(
            user_id="user-1", session_id="sess-1", server_name="srv_b", tool_name="ping", arguments={"tag": "B"}
        )
        assert res_a == {"server": "srv_a", "tag": "A"}
        assert res_b == {"server": "srv_b", "tag": "B"}

        # Unknown/unlisted tools are unauthorized by default
        with pytest.raises(MCPUnauthorizedToolError):
            await manager.call_tool(
                user_id="user-1", session_id="sess-1", server_name="srv_a", tool_name="extra_alpha", arguments={}
            )

        # Resource read + prompt get + resource update notification
        r_data = await manager.read_resource(user_id="user-1", session_id="sess-1", uri="finance://temp/items")
        assert r_data["contents"][0] == {"items": [1, 2, 3]}

        p_data = await manager.get_prompt(
            user_id="user-1", session_id="sess-1", prompt_name="srv_a__temp_prompt", arguments={"topic": "INR"}
        )
        assert "Prompt for INR" in p_data["messages"][0]["text"]

        await manager.call_tool(
            user_id="user-1", session_id="sess-1", server_name="srv_a", tool_name="trigger_update", arguments={}
        )
        await asyncio.sleep(0.1)
        notes = await manager.get_notifications(user_id="user-1", session_id="sess-1")
        assert any("temp/items" in str(n) for n in notes)
    finally:
        await manager.shutdown_all()


def test_streamable_http_transport_config_validation() -> None:
    ok_cfg = ServerTransportConfig(
        server_name="transactions",
        transport="streamable_http",
        endpoint_url="http://127.0.0.1:8101/mcp",
    )
    ok_cfg.validate_supported()

    bad_missing = ServerTransportConfig(server_name="bad", transport="streamable_http")
    with pytest.raises(ValueError, match="endpoint_url"):
        bad_missing.validate_supported()

    bad_ext = ServerTransportConfig(
        server_name="bad",
        transport="streamable_http",
        endpoint_url="https://evil.example.com/mcp",
    )
    with pytest.raises(ValueError, match="loopback"):
        bad_ext.validate_supported()
