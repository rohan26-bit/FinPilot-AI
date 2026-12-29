# FinPilot AI — MCP Protocol Implementation & Engineering Rationale

## Why Model Context Protocol Instead of Direct Function Calling?

Direct Python function calling couples the LLM orchestration layer directly to database sessions, business logic, and privileged credentials. FinPilot AI deliberately separates those responsibilities using the **official Model Context Protocol Python SDK v2 (`mcp==2.4.1`)**:

| Architectural Property | Direct Function Calling | FinPilot AI Real MCP Architecture |
| :--- | :--- | :--- |
| **Credential Blast Radius** | Host holds DB credentials for every financial domain | Host (`finpilot_host`) has **zero** SQL access to transactions, budgets, receipts, alerts, or feedback tables (`20261225_0005`) |
| **Process Isolation** | Same memory space as FastAPI & prompt rendering | Three independent server processes (`servers.transactions`, `servers.budgets`, `servers.analytics`) |
| **Read vs Write Separation** | Enforced only by code convention | `servers.analytics` runs under strictly `SELECT`-only PostgreSQL role `finpilot_analytics_server` |
| **Transport Portability** | In-process Python imports only | Identical servers run over **STDIO** (`mcp.run(transport="stdio")`), **Streamable HTTP** (`/mcp`), or **mixed per-server mode** |
| **Capability Discovery** | Hardcoded tool list in prompt code | Dynamic discovery via MCP `server/discover` (`2026-07-28`) or `initialize` (`2025-11-25`) at session connect |
| **Client Portability** | Coupled to one app | Authenticated external MCP clients can reuse the same Streamable HTTP servers without touching FastAPI |
| **Human Approval Boundary** | Prompt instructions | Verified inside each MCP server via trusted request `_meta` (`finpilot_approval_id`, `finpilot_idempotency_key`), `SELECT ... FOR UPDATE`, and SHA-256 `params_hash` |

## Protocol Versions & Official SDK

- **SDK**: Official Python MCP SDK `mcp==2.4.1` (FastMCP / `MCPServer` v2).
- **Negotiated Protocol**: Modern `2026-07-28` (`server/discover`) with legacy `2025-11-25` (`initialize` + `notifications/initialized`) compatibility verified across all 6 `(server × transport)` combinations.
- **Total Discovered Capabilities**: **45 authorized tools**, **7 resources**, and **4 prompts** across 3 independent servers.

## Communication Flow

```mermaid
sequenceDiagram
    participant U as Browser (React + TS)
    participant H as FastAPI MCP Host
    participant L as Local Ollama (llama3.2:3b)
    participant C as MCPHostManager (SDK v2 Client)
    participant S as MCP Server (tx / budgets / analytics)
    participant DB as PostgreSQL 16 (FORCE RLS)

    U->>H: POST /api/assistant/chat (HttpOnly cookie + CSRF)
    H->>C: discover_all(user_id, session_id)
    C->>S: JSON-RPC server/discover (STDIO env or HTTP Bearer JWT)
    S-->>C: Tools, Resources, Prompts, Annotations
    H->>H: Retrieve bounded top-k authorized candidates (retriever.py)
    H->>L: /api/chat (num_ctx=3072, seed=42, candidate schemas)
    L-->>H: Tool call proposal (name + args)
    alt Read-only tool
        H->>C: call_tool(read_tool, validated_args)
        C->>S: JSON-RPC tools/call + correlation _meta
        S->>S: Verify token + active DB session
        S->>DB: BEGIN; SET LOCAL app.current_user_id = uid; SELECT ...
        DB-->>S: RLS-scoped rows
        S-->>H: Canonical INR/paise JSON
        H->>H: Deterministic grounding / temporal validation
        H-->>U: Verified answer + expandable MCP Execution Details
    else Financial mutation tool
        H->>H: Create pending_approvals row (canonical params + SHA-256 hash)
        H-->>U: PENDING Approval Card (0 DB writes)
        U->>H: POST /api/approvals/{id}/confirm (CSRF)
        H->>C: call_tool(write_tool, canonical_args, _meta={approval_id, idempotency_key})
        C->>S: JSON-RPC tools/call
        S->>DB: Lock pending_approvals FOR UPDATE + verify hash/session/version + write + idempotency + audit
        DB-->>S: COMMIT
        S-->>H: Executed receipt
        H-->>U: EXECUTED status + updated ledger
    end
```

## Transport Modes & Security Controls

| Mode | Configuration | Auth & Boundary |
| :--- | :--- | :--- |
| **STDIO (default local dev)** | `MCP_TRANSPORT_MODE=stdio` | Per-user subprocess spawned with `FINPILOT_IDENTITY_TOKEN` (`aud=<server>`, `token_use=mcp_identity`); diagnostic logs strictly on `stderr` (never `stdout`) |
| **Streamable HTTP** | `MCP_TRANSPORT_MODE=streamable_http` | Independent ASGI services on `/mcp` with `FinPilotBearerTokenVerifier` (`aud`, `resource`, `scope=finpilot:mcp:<server>`, `token_use=mcp_http`), `Origin`/`Host` DNS-rebinding guard, `1 MiB` payload limit (`413`), rate limit (`429`), and security headers; unauthenticated minimal `/healthz` only |
| **Mixed Mode** | `MCP_TRANSACTIONS_TRANSPORT=stdio`, `MCP_BUDGETS_TRANSPORT=streamable_http`, etc. | Per-server override in `Settings.get_effective_server_transports()` with matching service-scoped credential checks |

## Key Implementation Files

- Host client lifecycle & discovery: `backend/app/mcp_clients/client_manager.py`, `backend/app/mcp_clients/registry.py`, `backend/app/mcp_clients/transport.py`
- Host orchestration & policy: `backend/app/host/orchestrator.py`, `backend/app/host/policy.py`, `backend/app/host/workflows.py`
- Server shared security & DB boundary: `servers/common/auth.py`, `servers/common/db.py`, `servers/common/http_app.py`, `servers/common/mcp_base.py`
- Independent servers: `servers/transactions/server.py`, `servers/budgets/server.py`, `servers/analytics/server.py`
