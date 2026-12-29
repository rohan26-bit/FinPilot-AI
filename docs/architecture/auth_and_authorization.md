# FinPilot AI — Authentication, Authorization & Security Controls

## Authentication & Session Security
- **Password hashing**: Argon2id via `argon2-cffi` (salted, memory-hard). Password change invalidates existing sessions immediately and clears Redis conversation context.
- **Session cookies**: Opaque random session token stored only as SHA-256 `token_hash` in PostgreSQL `sessions`, issued via `HttpOnly` cookies (`SameSite=strict`, `Secure=true` in production — verified over HTTPS in `finpilot-prod-smoke`).
- **CSRF & Origin protection**: State-changing endpoints require matching `X-CSRF-Token` header derived from the session's `csrf_secret`, plus strict non-wildcard `ALLOWED_ORIGINS` and `TrustedHostMiddleware` (`ALLOWED_HOSTS`).
- **Request limits**: `1 MiB` max JSON body (`413` elsewhere), dedicated `8 MiB` upload cap (`9m` Nginx) for receipt OCR, and Redis-backed sliding-window rate limiting shared across Uvicorn workers (`429` on exhaustion).
- **Sanitized errors**: Validation handlers strip raw rejected `input` values so passwords/tokens are never echoed. Structured JSON logs redact sensitive keys.

## MCP Identity & Authorization
- **STDIO**: Host mints short-lived audience-bound HMAC token (`aud=<server>`, `token_use=mcp_identity`, `user_id`, `session_id`, `jti`) passed via subprocess env.
- **Streamable HTTP**: Host mints short-lived Bearer token (`aud=<server>`, `resource=<endpoint_url>`, `scope=finpilot:mcp:<server>`, `token_use=mcp_http`). `FinPilotBearerTokenVerifier` validates signature, expiration, audience, resource, scope, **and active non-revoked DB session** on every request.
- **Cross-user isolation**: Enforced at 3 independent layers: (1) authenticated session owner check in Host, (2) token + session check in MCP server, and (3) PostgreSQL `FORCE ROW LEVEL SECURITY` scoped via `SET LOCAL app.current_user_id`.

## Operational Diagnostics Protection
- `/api/health/live` and `/api/health/ready`: minimal unauthenticated probes (zero PII, SQL, or tokens; `503` when PostgreSQL is unavailable).
- `/api/ops/status`, `/api/ops/metrics`, `/api/ops/metrics/prometheus`: blocked at edge Nginx (`403`), disabled or gated by `X-Ops-Token` (`>=24` chars, constant-time `hmac.compare_digest`) in production, and restricted to loopback or opted-in private clients.

## Production Fail-Closed Validation
- `Settings.validate_runtime_security(service_role="backend")` validates host DB credentials and **only** STDIO-transported MCP server passwords (never distributing HTTP MCP DB passwords to `backend`).
- `servers.common.db.validate_mcp_server_runtime_security(server_name)` runs inside every MCP server process when `APP_ENV=production`, rejecting `*_dev_pass`, `change-me*`, `finpilot_admin`, and short `MCP_IDENTITY_SECRET`.
- Security headers at Nginx (`frontend/nginx.conf`): `Content-Security-Policy` (`default-src 'self'`, inline script SHA-256 hash — no `'unsafe-inline'` scripts), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Resource-Policy`, `server_tokens off`.
