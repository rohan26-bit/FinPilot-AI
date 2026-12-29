# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Sanitized stderr logging and SDK-native paginated MCPServer subclass."""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

from mcp.server.lowlevel.server import ServerRequestContext
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.server import (
    _needs_result_wrapper,
    _wrap_output_schema,
)
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    InputRequiredResult,
    ListPromptsResult,
    ListResourcesResult,
    ListToolsResult,
    PaginatedRequestParams,
)
from mcp.types import Tool as MCPTool

from shared.observability.logging import (
    bind_context,
    configure_logging,
    log_event,
    reset_context,
    validate_correlation_id,
)
from shared.security.tokens import redact_sensitive_dict


def configure_server_logger(server_name: str) -> logging.Logger:
    """Configure a structured stderr-only logger so stdout stays exclusively for JSON-RPC STDIO."""
    return configure_logging(logger_name=f"finpilot.mcp.{server_name}")


def safe_log_extra(data: dict[str, Any]) -> str:
    return json.dumps(redact_sensitive_dict(data), default=str)


def _paginate_items(items: list[Any], cursor: str | None, page_size: int) -> tuple[list[Any], str | None]:
    if page_size <= 0:
        return items, None
    offset = 0
    if cursor is not None:
        try:
            offset = int(cursor)
            if offset < 0:
                offset = 0
        except ValueError:
            offset = 0
    end = offset + page_size
    page = items[offset:end]
    next_cursor = str(end) if end < len(items) else None
    return page, next_cursor


class FinPilotMCPServer(MCPServer):
    """MCPServer with optional cursor-based discovery pagination via MCP_DISCOVERY_PAGE_SIZE."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

    @staticmethod
    def _discovery_page_size() -> int:
        raw = os.environ.get("MCP_DISCOVERY_PAGE_SIZE", "0").strip()
        try:
            return max(0, int(raw))
        except ValueError:
            return 0

    async def _handle_list_tools(
        self, ctx: ServerRequestContext[Any], params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        tools: list[MCPTool] = []
        for tool in await self.list_tools():
            schema = dict(tool.input_schema)
            if schema.get("type") == "object" and "additionalProperties" not in schema:
                schema["additionalProperties"] = False
                tool = tool.model_copy(update={"input_schema": schema})
            if _needs_result_wrapper(tool.output_schema, ctx.protocol_version):
                tool = tool.model_copy(update={"output_schema": _wrap_output_schema(tool.output_schema)})
            tools.append(tool)
        page_size = self._discovery_page_size()
        cursor = params.cursor if params else None
        sliced, next_cursor = _paginate_items(tools, cursor, page_size)
        return ListToolsResult(tools=sliced, next_cursor=next_cursor)

    async def _handle_list_resources(
        self, ctx: ServerRequestContext[Any], params: PaginatedRequestParams | None
    ) -> ListResourcesResult:
        resources = await self.list_resources()
        page_size = self._discovery_page_size()
        cursor = params.cursor if params else None
        sliced, next_cursor = _paginate_items(resources, cursor, page_size)
        return ListResourcesResult(resources=sliced, next_cursor=next_cursor)

    async def _handle_list_prompts(
        self, ctx: ServerRequestContext[Any], params: PaginatedRequestParams | None
    ) -> ListPromptsResult:
        prompts = await self.list_prompts()
        page_size = self._discovery_page_size()
        cursor = params.cursor if params else None
        sliced, next_cursor = _paginate_items(prompts, cursor, page_size)
        return ListPromptsResult(prompts=sliced, next_cursor=next_cursor)

    async def _handle_call_tool(
        self, ctx: ServerRequestContext[Any], params: CallToolRequestParams
    ) -> CallToolResult | InputRequiredResult:
        meta = getattr(ctx, "meta", None)
        if hasattr(meta, "model_dump"):
            meta = meta.model_dump()
        corr_id = (
            validate_correlation_id(str(meta.get("finpilot_correlation_id") or ""))
            if isinstance(meta, dict)
            else None
        )
        tokens = bind_context(correlation_id=corr_id, operation=f"mcp_tool:{params.name}")
        short_name = self.name.removeprefix("finpilot-")
        srv_logger = logging.getLogger(f"finpilot.mcp.{short_name}")
        transport = os.environ.get("MCP_TRANSPORT", "stdio").strip().lower()
        t0 = time.perf_counter()
        outcome = "ok"
        err_cls: str | None = None
        try:
            result = await super()._handle_call_tool(ctx, params)
            if isinstance(result, CallToolResult) and result.is_error:
                outcome = "error"
                err_cls = "ToolError"
            return result
        except Exception as exc:
            outcome = "error"
            err_cls = type(exc).__name__
            raise
        finally:
            log_event(
                srv_logger,
                "mcp.server_tool_call",
                component=self.name,
                mcp_server=self.name,
                tool_name=params.name,
                transport=transport,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                outcome=outcome,
                error_class=err_cls,
            )
            reset_context(tokens)
