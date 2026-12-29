# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Structured application errors for MCP servers surfaced via official SDK ToolError."""

from __future__ import annotations

from mcp.server.mcpserver.exceptions import ToolError


class ServerApplicationError(ToolError):
    """Domain or security error surfaced cleanly to MCP clients."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
