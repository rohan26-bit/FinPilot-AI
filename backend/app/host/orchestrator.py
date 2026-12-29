# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Host orchestrator routing read calls through MCP clients and gating mutations behind approvals."""

from __future__ import annotations

import time
from typing import Any

from backend.app.approvals.service import ApprovalService
from backend.app.host.policy import PolicyRegistry
from backend.app.mcp_clients.client_manager import (
    MCPHostError,
    MCPHostManager,
    MCPUnauthorizedToolError,
)
from shared.security.tokens import redact_sensitive_dict


class HostOrchestrator:
    """Coordinates authorized MCP tool/resource/prompt execution and sanitized execution traces."""

    def __init__(
        self,
        *,
        mcp_manager: MCPHostManager,
        policy: PolicyRegistry,
        approval_service: ApprovalService,
    ) -> None:
        self.mcp_manager = mcp_manager
        self.policy = policy
        self.approval_service = approval_service

    async def invoke_tool_or_propose(
        self,
        *,
        user_id: str,
        session_id: str,
        qualified_or_raw_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute an authorized read tool via MCP, or create a PendingApproval for any mutation."""
        registry = await self.mcp_manager.get_registry(user_id=user_id, session_id=session_id)
        entry = registry.get_tool(qualified_or_raw_name)
        if entry is None:
            matches = registry.resolve_tool_by_raw_name(qualified_or_raw_name)
            if len(matches) == 1:
                entry = matches[0]
            elif len(matches) > 1:
                raise MCPHostError(
                    f"Ambiguous tool name {qualified_or_raw_name!r}; specify server namespace."
                )

        if entry is None or not entry.authorized:
            raise MCPUnauthorizedToolError(
                f"Tool {qualified_or_raw_name!r} is unknown or unauthorized."
            )

        if entry.requires_approval:
            proposal = self.approval_service.create_pending_approval(
                user_id=user_id,
                session_id=session_id,
                server_name=entry.server_name,
                tool_name=entry.tool_name,
                raw_params=arguments,
            )
            return {
                "kind": "approval_required",
                "server_name": entry.server_name,
                "tool_name": entry.tool_name,
                "qualified_name": entry.qualified_name,
                "proposal": proposal.model_dump(mode="json"),
            }

        started = time.perf_counter()
        result = await self.mcp_manager.call_tool(
            user_id=user_id,
            session_id=session_id,
            server_name=entry.server_name,
            tool_name=entry.tool_name,
            arguments=arguments,
        )
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "kind": "tool_result",
            "server_name": entry.server_name,
            "tool_name": entry.tool_name,
            "qualified_name": entry.qualified_name,
            "transport": self.mcp_manager.get_server_transport(entry.server_name),
            "status": "completed",
            "latency_ms": elapsed_ms,
            "arguments": redact_sensitive_dict(arguments),
            "result": result,
        }
