# FinPilot AI Architecture (Level 2A)

## Dual-Transport System Diagram

```mermaid
flowchart LR
    UI["React + TypeScript + Vite UI (127.0.0.1:5173)"] -->|"HttpOnly Cookie + X-CSRF-Token"| API["FastAPI Host (127.0.0.1:8000)"]
    API --> AUTH["Auth & Session Service (Argon2id)"]
    API --> APPR["Approval Service (PendingApproval)"]
    API --> LLM["Assistant Service + ContextStore + Ollama (llama3.2:3b)"]
    API --> WF["FinancialWorkflowCoordinator (Multi-Server Orchestration)"]
    API --> HOST["MCPHostManager (Dual-Transport: STDIO / Streamable HTTP / Mixed)"]
    WF --> HOST

    HOST -->|"STDIO env token OR HTTP Bearer + Origin/Host"| S1["Server 1: transactions (8101/mcp)"]
    HOST -->|"STDIO env token OR HTTP Bearer + Origin/Host"| S2["Server 2: budgets (8102/mcp)"]
    HOST -->|"STDIO env token OR HTTP Bearer + Origin/Host"| S3["Server 3: analytics (8103/mcp)"]

    AUTH -->|"finpilot_host role (users, sessions, approvals, audit)"| PG[("PostgreSQL 16 (127.0.0.1:5439)")]
    APPR -->|"finpilot_host role"| PG
    S1 -->|"finpilot_tx_server + FORCE RLS"| PG
    S2 -->|"finpilot_budget_server + FORCE RLS"| PG
    S3 -->|"finpilot_analytics_server (RO) + FORCE RLS"| PG
```

## Multi-Server Workflow Diagram (Workflow 5 Consolidated Report)

```mermaid
flowchart TD
    Q["User Request: Monthly Financial Report / Spending Overview"] --> COORD["FinancialWorkflowCoordinator"]
    COORD -->|"Parallel Step #1"| T1["transactions.filter_transactions"]
    COORD -->|"Parallel Step #2"| B1["budgets.get_budget_summary"]
    COORD -->|"Parallel Step #3"| A1["analytics.generate_monthly_report"]
    T1 --> CHK{"Cross-Server Period, Count & Partial-Failure Check"}
    B1 --> CHK
    A1 --> CHK
    CHK -->|"All 3 Healthy & Consistent"| OK["Consolidated Grounded Report + Traces"]
    CHK -->|"Any Mandatory Server Failed"| ERR["Explicit Partial-Failure Error (Never Claims Complete)"]
```

## Repository Structure

- `shared/` — Pure deterministic financial math (`shared/finance/money.py`, `dates.py`, `calculations.py`), deterministic monetary extractor (`shared/finance/extraction.py`), category alias normalizer (`shared/finance/categories.py`), Pydantic contracts (`shared/contracts/`), and cryptographic token/redaction primitives (`shared/security/`).
- `database/` — SQLAlchemy 2.x models (`models/`), Alembic migrations (`migrations/` including `0003` composite `(user_id, amount_paise, occurred_on)` index), least-privilege role & test DB init (`init/`), and deterministic synthetic data/fixtures (`seeds/`).
- `servers/` — Three independent dual-transport MCP servers (`transactions/`, `budgets/`, `analytics/`) plus shared DB/auth/ASGI HTTP security wrapper (`common/`).
- `backend/app/` — FastAPI Host (`api/`, `auth/`, `approvals/`, `host/orchestrator.py`, `host/workflows.py`, `host/policy.py`, `mcp_clients/`, `llm/assistant.py`, `llm/context.py`, `security/`, `config/`).
- `frontend/` — React + TypeScript + Tailwind CSS UI with advanced transaction filters, multi-step dual-transport MCP execution details, Vitest, and Playwright E2E specs.
- `tests/` — Separated `unit/`, `integration/`, `mcp/`, `security/`, `evaluation/`, and `e2e/` suites running cleanly against isolated `finpilot_test`.

## Monetary Extraction & Grounding Contract

1. **External Representation**: Monetary inputs/proposals use canonical INR decimal strings (e.g., `"450.50"`, `"12000.00"`). Internal PostgreSQL storage uses integer `amount_paise` (`45050`, `1200000`) via `Decimal` conversion (`shared/finance/money.py`).
2. **Independent Extraction & Validation**: `shared/finance/extraction.py` deterministically parses `₹`, `Rs.`, `INR`, and `<amount> rupees` with Indian comma grouping, ignores dates/quantities/percentages/order IDs, rejects non-INR currencies, negative/zero write values, invalid grouping, and `> 2` decimal places.
3. **Write Reconciliation**: Before creating any `PendingApproval`, `reconcile_proposed_write_amount` compares the model-proposed rupee amount against the user's explicit input. Unit mismatches (e.g., model proposing `45050` for `₹450.50`) are deterministically corrected to `"450.50"` when unambiguous or rejected with clarification if ambiguous.
4. **Prose Grounding**: Raw `*_paise` fields are stripped from LLM tool summaries, and `_validate_llm_prose` rejects hallucinated INR amounts, ungrounded percentages, and budget status contradictions.

## Dual-Transport HTTP Authentication Design & Limitations

1. **Local First-Party Bearer Profile**: For Streamable HTTP (`127.0.0.1:8101..8103/mcp`), `MCPHostManager` mints short-lived (default `900s`) HMAC-SHA256 tokens signed with `MCP_IDENTITY_SECRET`, strictly bound to `user_id` (`sub`), `session_id`, `aud` (server name), `resource` (endpoint URL), `scope` (`finpilot:mcp:<server>`), `token_use="mcp_identity"`, and `jti`.
2. **Server-Side Enforcement**:
   - `FinPilotBearerTokenVerifier` checks signature, expiry, `aud`, `resource`, required scope, AND verifies an active unrevoked DB row in `sessions` via `finpilot_<server>` role.
   - Pure ASGI middleware (`servers/common/http_app.py`) enforces loopback client IP (`127.0.0.1`/`::1`), `Origin` allowlist (`403`), loopback `Host` header (`403`, DNS-rebinding defense), `<= 1 MiB` request size (`413`), sliding-window rate limiting (`429`), and `Cache-Control: no-store` / `X-Content-Type-Options: nosniff`, without buffering SSE streams.
   - HTTP identity is strictly request-scoped via `get_access_token()`, never shared global state or URL query tokens, and `SET LOCAL app.current_user_id` keeps pooled connections isolated per transaction.
3. **Documented Scope & Limitations**:
   - This is a **private first-party localhost authentication profile** (`AuthSettings` resource validation + HMAC JWT verification) suited for single-host deployments; it does **not** expose public OAuth 2.1 Dynamic Client Registration (DCR) or third-party federated Authorization Server discovery (`/.well-known/oauth-authorization-server` issuing external tokens).
   - `@modelcontextprotocol/inspector@0.15.0` `--cli --transport http` does not inject Bearer Authorization headers and is cleanly rejected (`401`) without weakening authentication; Inspector CLI remains fully functional over authenticated STDIO (`scripts/run_mcp_inspector_check.py`).

## Session-Isolated Multi-Turn Context & Advanced Filtering

- `ConversationContextStore` (`backend/app/llm/context.py`) stores bounded (`50` sessions, `12` raw turns, configurable TTL matching `session_ttl_minutes`) structured entity state (`active_category`, `active_month`, `last_comparison_months`, `last_transactions`, `last_selected_budget`, `last_selected_merchant`) completely separate from raw conversational prose and invalidated immediately on logout/revocation.
- Follow-up updates like `"Increase it to ₹12,000"` require an explicit fresh monetary amount and verified `last_selected_budget` context and always create a `PendingApproval` card rather than executing automatically.
- `transactions.filter_transactions` supports parameterized SQLAlchemy filtering for custom date ranges, multi-category `category_slugs`, inclusive (`min`/`max`) and strict (`gt`/`lt`) INR bounds, `merchant`, `description_search`, `sort_by` (`occurred_on` | `amount_paise`), `sort_order`, backed by composite PostgreSQL index `ix_transactions_user_amount_date` (`alembic 20261225_0003`).
