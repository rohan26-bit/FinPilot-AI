# ADR-001: Official MCP Python SDK v2.4.1 & Host-Server Separation

- **Status**: Accepted
- **Date**: 2026-12-24
- **Context**: FinPilot AI requires official MCP SDK compatibility with both modern capability discovery (`2026-07-28`) and legacy `initialize` handshake compatibility (`2025-11-25`), running three independent STDIO servers while guaranteeing the FastAPI Host cannot directly access financial tables or server business functions.
- **Decisions**:
  1. Installed official `mcp==2.4.1` (`mcp-types==2.4.1`) from PyPI. Verified `KNOWN_PROTOCOL_VERSIONS = ('2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25', '2026-07-28')`.
  2. Implemented `FinPilotMCPServer(MCPServer)` adding cursor-based discovery pagination (`PaginatedRequestParams` / `next_cursor`) and protocol-aware notifications (`ctx.notify_resource_updated` for `2026-07-28` `subscriptions/listen` vs `ctx.session.send_resource_updated` for legacy clients).
  3. Isolated Host and Server privileges at both the Python AST layer (enforced by `tests/unit/test_architecture_boundary.py`) and PostgreSQL layer (`finpilot_host` vs `finpilot_server` roles + `FORCE ROW LEVEL SECURITY`).
  4. Used single-task asyncio actor loops (`_UserServerActor`) per `(user_id, session_id, server_name)` so `anyio` cancel scopes inside `mcp.Client` always enter and exit on the same task without cross-task exceptions.
- **Consequences**: Clean separation of concerns, zero orphan STDIO processes, and direct readiness for Level 2 Streamable HTTP transport.
