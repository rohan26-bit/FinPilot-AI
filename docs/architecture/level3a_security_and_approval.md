# FinPilot AI — Level 3A Authorization, Session & Approval Hardening

## 1. Purpose and Scope

Level 3A strengthens FinPilot AI's defensive engineering, authorization enforcement, session lifecycle management, financial approval integrity, transport consistency, and audit accuracy without altering the existing UI design, MCP server topology, deterministic integer-paise math, or Level 1/Level 2 capabilities.

- **Base Release**: `v2.0.1` (`8f43918e40422e8567d2c5f100d10c035477204a`)
- **Development Branch**: `level-3-development`
- **Database Schema Revision**: `20261225_0005` (no schema migrations required in Level 3A)
- **MCP Surface Preserved**: 3 independent servers, 45 authorized tools, 7 resources, 4 prompts, STDIO + Streamable HTTP + mixed transport

> Note: Automated security and regression tests reduce risk on documented local workflows but do **not** alone establish production readiness. Deployment-specific TLS termination, external secret management, distributed rate limiting, monitoring/alerting (Level 3B), backup recovery drills, and independent penetration testing remain outside Level 3A scope.

---

## 2. Control Inventory (Before vs. After Level 3A)

| Domain | Existing Controls Retained | Level 3A Strengthening Added |
| :--- | :--- | :--- |
| **Authentication** | Argon2id (`time_cost=3, memory_cost=65536, parallelism=2`), generic invalid-credential message, per-IP+email rate limit (`15/min`). | Constant-cost dummy Argon2id verify for missing/inactive accounts; per-IP login cap (`60/min`) alongside per-IP+email; bounded in-memory rate limiter (`max_buckets=4096`); email omitted from auth `details_json`. |
| **Session Management** | 256-bit `secrets.token_urlsafe(32)` stored solely as SHA-256 `token_hash`; `HttpOnly` cookie; session-bound HMAC-SHA256 CSRF; logout & revoke-others endpoints. | `clear_session_cookie` matches `HttpOnly`/`SameSite`/`Secure`; cookie length guard (`<=256`); `check_session` catches `HTTPException(401)` only; `revoke_other_sessions` and `change_password` immediately evict cached MCP actors and assistant history for revoked sessions; password change rate-limited (`10/min`), rejects password reuse, and audits failed attempts. |
| **User Ownership** | Server-derived `AuthenticatedPrincipal` only; `extra="forbid"` on core routes; PostgreSQL `FORCE ROW LEVEL SECURITY` on user-owned financial and approval tables. | `open_host_user_db` and `open_server_transaction` validate UUID format before `set_config('app.current_user_id', ...)`; `extra="forbid"` extended to all Level 2B request models; cross-user integration tests spanning transactions, budgets, receipts, alerts, recurring, unusual, reports, approvals, sessions, and activity. |
| **API Authorization** | Explicit `get_current_principal` / `require_csrf` dependencies; Origin/Referer enforcement; 1 MiB body limit (8 MiB narrow upload route). | `TrustedHostMiddleware` using `settings.get_allowed_hosts()`; unified origin allowlist via `settings.get_allowed_origins()`; `security.origin_rejected` audit event; HTTP `400` month validation replacing unhandled `500` on malformed `?month=`. |
| **MCP Authorization** | Deny-by-default `PolicyRegistry`; HMAC-SHA256 signed audience/resource/scope tokens; PostgreSQL active-session check on every call; loopback/DNS-rebinding/Origin/Bearer checks on Streamable HTTP. | Strict `expected_token_use` separation (`mcp_http` vs `mcp_identity`) preventing cross-transport token replay; `x-frame-options: DENY` and `referrer-policy: no-referrer` on Streamable HTTP responses. |
| **PostgreSQL Isolation** | Separate least-privilege roles (`finpilot_host`, `finpilot_tx_server`, `finpilot_budget_server`, `finpilot_analytics_server`); `NOBYPASSRLS NOSUPERUSER`; Host blocked from all financial tables; Analytics strictly `SELECT`-only. | UUID fail-closed guard on `SET LOCAL app.current_user_id`; verified zero schema drift from `20261225_0005`. |
| **Approval Enforcement** | Proposal/confirmation split; canonical SHA-256 `params_hash`; `SELECT ... FOR UPDATE`; session + user binding; optimistic `expected_version`; `idempotency_records` uniqueness. | Fixed expiration rollback bug so expired rows **commit** `status='expired'` and emit `approval.expired` exactly once (including during `cancel_approval`); `associated_transaction_id` UUID + refund-only check and `expected_version >= 1` check at proposal time; explicit `409` on already-`failed` rows; ambiguous `MCPServerUnavailableError` leaves `status='confirmed'` for safe lost-response idempotent reconciliation; `approval.confirm_denied` audit events. |
| **Financial Mutation Integrity** | Integer paise storage, `Decimal` parsing, float/negative/zero/>2dp/FX rejection, Asia/Kolkata month boundaries, `CATEGORY_TYPE_MISMATCH` on add/categorize. | `update_transaction` now enforces `CATEGORY_TYPE_MISMATCH` against effective `(tx_type, category.kind)`; `filter_transactions` caps search string lengths (`<=160`). |
| **Receipt Processing** | Magic-byte validation (JPEG/PNG/WebP/PDF), 8 MiB / 3-page / 4096 px / 16 MP limits, CPU RapidOCR semaphore, private temp files, SHA-256 dedup, explicit FX block, human review before commit. | `asyncio.wait_for(..., timeout=35.0)` bounds OCR execution; `shutil.rmtree(..., ignore_errors=True)` cleanup; `DRAFT_EXPIRED` enforced in `update_receipt_draft` and `commit_receipt_transaction`; `receipt.upload_succeeded` / `receipt.upload_failed` audited with metadata only. |
| **Report Generation** | Authenticated single canonical MCP report dataset, exhaustive pagination snapshot check, `no-store` headers, PDF XML escaping, Excel formula-injection escaping & string typing. | `sanitize_excel_text` also catches leading-whitespace formula payloads; `report.export_failed` audited when report assembly fails. |
| **Input Validation** | Centralized `parse_inr_to_paise`, `parse_iso_date`, `parse_month_string`, JSON Schema `additionalProperties: false` on MCP tool calls. | Sanitized global `RequestValidationError` handler (HTTP `422`) strips raw `input` values so rejected passwords/tokens are never echoed; `max_length` added to optional update request fields. |
| **Audit Events** | Redacted `audit_events` table with actor/component/event/outcome separation. | Added `approval.expired` (once per transition), `approval.confirmed`, `approval.confirm_denied`, `auth.password_change_failed`, `security.origin_rejected`, `receipt.upload_succeeded`, `receipt.upload_failed`, `report.export_failed`; fixed `tool` vs `tool_name` summary lookup and stripped internal `params` from user Activity view. |
| **Secret Handling** | `.env` gitignored; minimal child STDIO env (no Host/admin credentials); `redact_sensitive_dict`. | Expanded `redact_sensitive_dict` (`current_password`, `new_password`, `raw_token`, `access_token`, `refresh_token`, `api_key`, `*_database_url`, `postgres_*_password`, `ocr_text_excerpt`, `raw_text`); `.env.example` documents `DEBUG`, `ALLOWED_ORIGINS`, `ALLOWED_HOSTS`. |
| **Error Handling** | Explicit HTTP 400/401/403/404/409/410/413/429/503 responses. | Global `Exception` handler returns generic HTTP `500` without stack traces; `routes_level2b._handle_mcp_error` no longer leaks raw `str(exc)` on `500`; `routes_finance.get_monthly_report` returns failed server names only on `503`. |

---

## 3. Authentication & Session Lifecycle

1. **Registration (`POST /api/auth/register`)**: Validates email/name/password (`min_length=8`, `max_length=128`), enforces `Origin`, rate-limits per IP (`10/min`), hashes with Argon2id, creates session with SHA-256 `token_hash` and per-session `csrf_secret`, sets `HttpOnly` cookie (`SameSite`, `Secure` configurable), returns HMAC-SHA256 `csrf_token`.
2. **Sign-In (`POST /api/auth/login`)**: Enforces `Origin`, rate-limits per IP (`60/min`) and per IP+email (`15/min`). Unknown or inactive accounts invoke `verify_dummy_password` to dampen timing differences and return the same `401 Invalid email or password.` response.
3. **Authenticated Requests**: Browser sends `HttpOnly` cookie automatically (`credentials: 'include'`); state-changing requests additionally require `Origin` validation and matching `X-CSRF-Token`. Oversized cookies (`>256` chars), revoked sessions, expired sessions, or inactive users fail with `401`.
4. **Password Change (`POST /api/auth/change-password`) & Revoke Others (`POST /api/auth/sessions/revoke-others`)**: Rate-limited (`10/min` on password change), verifies current password (audits failures), rejects reuse of current password, atomically revokes all other sessions in PostgreSQL, clears their in-memory conversation context, and closes their cached MCP client actors.
5. **Logout (`POST /api/auth/logout`)**: Revokes current session in PostgreSQL, clears conversation context, closes MCP actors, and clears cookie with matching `HttpOnly`/`SameSite`/`Secure` flags.
6. **Production Fail-Closed Startup (`Settings.validate_runtime_security`)**: When `APP_ENV=production`, startup refuses `DEBUG=true`, `COOKIE_SECURE=false`, placeholder/short secrets (`<32` chars), and `*_dev_pass` DB credentials; OpenAPI docs (`/docs`, `/redoc`, `/openapi.json`) are disabled unless `DEBUG=true`.

---

## 4. Authorization & Ownership Matrix

| Feature Area | API / Entry Point | Authoritative Identity | Enforcement Layer |
| :--- | :--- | :--- | :--- |
| Transactions | `/api/transactions*` | Session cookie -> `AuthenticatedPrincipal` | `transactions` MCP (`finpilot_tx_server`) + PG RLS (`user_id`) |
| Budgets | `/api/budgets*` | Session cookie -> `AuthenticatedPrincipal` | `budgets` MCP (`finpilot_budget_server`) + PG RLS |
| Categories & Merchant Prefs | `/api/categories*`, `/api/preferences/merchants` | Session cookie -> `AuthenticatedPrincipal` | `transactions` MCP (`finpilot_tx_server`) + PG RLS (system OR own categories) |
| Analytics | `/api/analytics/*`, `/api/dashboard` | Session cookie -> `AuthenticatedPrincipal` | `analytics` MCP (`finpilot_analytics_server`, SELECT-only) + PG RLS |
| Conversation History | `/api/assistant/*` | `(user_id, session_id)` key | In-memory LRU `ConversationContextStore`, cleared on logout/revoke |
| Receipt Drafts | `/api/receipts/*` | Session cookie -> `AuthenticatedPrincipal` | `transactions` MCP (`finpilot_tx_server`) + PG RLS + `DRAFT_EXPIRED` |
| Recurring Payments | `/api/analytics/recurring*` | Session cookie -> `AuthenticatedPrincipal` | `analytics` MCP (reads) / `budgets` MCP (feedback) + PG RLS |
| Unusual Spending | `/api/analytics/unusual*` | Session cookie -> `AuthenticatedPrincipal` | `analytics` MCP (reads) / `budgets` MCP (acks) + PG RLS |
| Budget Alerts & Notifications | `/api/alerts*` | Session cookie -> `AuthenticatedPrincipal` | `budgets` MCP (`finpilot_budget_server`) + PG RLS |
| Financial Reports & Exports | `/api/reports/*` | Session cookie -> `AuthenticatedPrincipal` | Canonical MCP builder + `no-store` private attachment headers |
| Approval Requests | `/api/approvals/*` | `(user_id, session_id)` binding | Host `pending_approvals` RLS + MCP server independent verification |
| Session Management | `/api/auth/sessions*`, `/api/auth/change-password` | Session cookie -> `user_id` | Host `sessions` query scoped to `user_id` |
| Activity History | `/api/activity` | Session cookie -> `user_id` | Host `audit_events` filtered by `user_id` + redacted details |

---

## 5. Financial Approval Lifecycle & Authorization Boundaries

```mermaid
sequenceDiagram
    actor User
    participant UI as React Frontend
    participant API as FastAPI Host API
    participant Auth as Auth & CSRF Layer
    participant HostDB as PostgreSQL (finpilot_host)
    participant MCP as Transactions / Budgets MCP Server
    participant FinDB as PostgreSQL (finpilot_tx/budget_server)

    User->>UI: Submit financial action (manual, receipt, or assistant proposal)
    UI->>API: POST /api/.../propose (HttpOnly cookie + X-CSRF-Token)
    API->>Auth: Verify session, expiry, revocation, Origin, CSRF
    Auth-->>API: AuthenticatedPrincipal(user_id, session_id)
    API->>HostDB: INSERT pending_approvals (canonical params_hash, status='pending', TTL=300s)
    Note over API,FinDB: Zero financial writes occur prior to explicit user confirmation
    HostDB-->>API: approval_id, operation_id, summary
    API-->>UI: Render approval card with canonical INR amount & details

    User->>UI: Click Confirm & Execute
    UI->>API: POST /api/approvals/{id}/confirm (cookie + X-CSRF-Token)
    API->>Auth: Verify active session, Origin, CSRF
    API->>HostDB: SELECT ... FOR UPDATE (check user_id, session_id, status, expiry)
    alt Expired
        HostDB->>HostDB: COMMIT status='expired', version+1
        API-->>UI: 410 Gone (zero ledger change; approval.expired audited once)
    else Cancelled / Failed / Session Mismatch / Other User
        API-->>UI: 403 / 404 / 409 (zero ledger change)
    else Valid pending
        HostDB->>HostDB: COMMIT status='confirmed', version+1
        API->>MCP: call_tool with signed scoped token (mcp_identity or mcp_http) + _meta(approval_id, idempotency_key)
        MCP->>FinDB: Verify active session & non-revoked user (column-level SELECT)
        MCP->>FinDB: BEGIN; SET LOCAL app.current_user_id; check IdempotencyRecord
        MCP->>FinDB: Lock pending_approvals FOR UPDATE; verify user_id, session_id, tool, params_hash, version
        MCP->>FinDB: Execute mutation + mark status='executed' + INSERT IdempotencyRecord + INSERT AuditEvent
        MCP->>FinDB: COMMIT (atomic exactly-once effect)
        MCP-->>API: Execution result (+ ResourceUpdated notification)
        API-->>UI: Confirmed result & refreshed ledger
    end
```

---

## 6. MCP Trust Boundaries & Database Role Responsibilities

- **STDIO Transport**: Host spawns per-user isolated subprocesses with a minimal allowlisted environment containing ONLY that server's PostgreSQL role credentials and a short-lived HMAC-SHA256 token with `token_use="mcp_identity"`, `aud=<server_name>`, `sub=<user_id>`, `sid=<session_id>`.
- **Streamable HTTP Transport**: Servers bind strictly to loopback (`127.0.0.1`), enforce DNS-rebinding `Host` checks, `Origin` allowlists, 1 MiB body limit, per-client rate limiting, and `TokenVerifier` checking `token_use="mcp_http"`, `aud`, `res` (resource URL), `scp` (`finpilot:mcp:<server>`), and active PostgreSQL session status.
- **Database Roles** (all `NOSUPERUSER`, `NOBYPASSRLS`):
  - `finpilot_host`: `users`, `sessions`, `pending_approvals`, `audit_events` only. Zero financial tables.
  - `finpilot_tx_server`: `transactions`, `receipt_drafts`, `receipt_metadata`, `merchant_category_preferences`, read-only `categories`, narrow approval/idempotency/audit/session checks.
  - `finpilot_budget_server`: `monthly_budgets`, `budget_alert_preferences`, `budget_alerts`, `recurring_feedback`, `unusual_spending_acknowledgements`, read-only `categories`/`transactions`, narrow approval/idempotency/audit/session checks.
  - `finpilot_analytics_server`: strictly `SELECT`-only across financial and review tables plus narrow session/user checks. Zero writes anywhere.

---

## 7. Receipt & Report Export Safeguards

- **Receipts**: Magic-byte verification (`jpeg`, `png`, `webp`, `pdf`), active format rejection (SVG/HTML/XML), 8 MiB / 3 PDF pages / 4096 px / 16 MP limits, 35s async timeout bounding CPU OCR, unconditional `shutil.rmtree` temp cleanup, 24h draft expiry (`DRAFT_EXPIRED`), SHA-256 duplicate prevention per user, explicit foreign-currency rejection prior to user INR confirmation, OCR text treated strictly as untrusted data.
- **Exports**: Single canonical MCP report snapshot, exhaustive transaction pagination check, `Cache-Control: no-store, private`, strict `YYYY_MM` filename sanitization, XML escaping in ReportLab PDF, formula-injection escaping (including leading whitespace) and explicit string cell typing (`data_type='s'`) in openpyxl XLSX.

---

## 8. Remaining Limitations & Level 3B Readiness

- Rate limiting and assistant conversation context remain **in-process** memory (appropriate for localhost single-process deployment; multi-worker deployments would require shared state such as Redis).
- MCP identity assertions use a shared symmetric HMAC secret (`MCP_IDENTITY_SECRET`); multi-host deployments should adopt asymmetric signing (e.g., Ed25519) with per-service rotation.
- Level 3A does not implement structured JSON log shipping, OpenTelemetry traces, latency/memory dashboards, or load benchmarking — those belong to **Level 3B**.
- The previously accepted RapidOCR merchant-spacing quirk (`SWIGGYINSTAFOOD` on one synthetic receipt) remains documented and unchanged.
- Live backend/frontend verification relies on isolated `finpilot_test`; production TLS termination, reverse-proxy hardening, and external security assessment have not been executed.
