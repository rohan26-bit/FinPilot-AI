# FinPilot AI — Level 3D Deployment, Containerization & Hardening Guide

## 1. Service Topology

FinPilot AI separates runtime responsibilities across isolated container networks:

```mermaid
flowchart LR
    U["Browser / Client"] -->|"HTTP/HTTPS (8080 inside container)"| FE["frontend (nginx-unprivileged:1.27-alpine)"]
    FE -->|"/api/* (ops blocked 403)"| BE["backend (FastAPI + uvicorn --workers N)"]
    BE -->|"data_net (internal: true)"| PG[("postgres:16-alpine (RLS + least-privilege roles)")]
    BE -->|"data_net (internal: true)"| RD[("redis:7-alpine (rate limit, metrics, context)")]
    BE -->|"mcp_net (internal: true) Bearer JWT"| S1["mcp-transactions:8101/mcp"]
    BE -->|"mcp_net (internal: true) Bearer JWT"| S2["mcp-budgets:8102/mcp"]
    BE -->|"mcp_net (internal: true) Bearer JWT"| S3["mcp-analytics:8103/mcp (RO)"]
    S1 -->|"finpilot_tx_server"| PG
    S2 -->|"finpilot_budget_server"| PG
    S3 -->|"finpilot_analytics_server (RO)"| PG
    BE -->|"host.docker.internal:11434"| OL["Host Ollama (llama3.2:3b, num_ctx=3072)"]
    MIG["migrate (one-shot alembic upgrade head)"] -.->|"admin creds only during init"| PG
```

### Network & Port Isolation
| Stack | Project Name | Postgres Port | Redis Port | MCP Servers | Backend Port | Frontend Port |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Existing Demo DB (`docker-compose.yml`) | `finpilot-ai` | `127.0.0.1:5439` | N/A | Host-managed | Host `8000` | Host `5173` |
| Local Container Dev (`docker-compose.dev.yml`) | `finpilot-dev` | internal | internal | internal | `127.0.0.1:8001` | `127.0.0.1:5174` |
| Disposable Verify (`docker-compose.verify.yml`) | `finpilot-verify` | internal | internal | internal | `127.0.0.1:8002` (2 workers) | `127.0.0.1:5175` |
| Production Template (`docker-compose.prod.yml`) | `finpilot-prod` | internal | internal | internal | internal (2 workers) | `${EDGE_BIND:-127.0.0.1}:${EDGE_PORT:-8443}` |

Existing local services on unrelated ports and persistent volumes remain isolated from these Compose projects.

## 2. Container Hardening Controls (Accurate Per-Service Matrix)
- **Multi-stage builds**: `Dockerfile.backend` compiles wheels into `/opt/venv` from `requirements.linux.txt`; `frontend/Dockerfile` compiles React/Vite assets in `node:20-alpine` and copies only `dist/` to `nginxinc/nginx-unprivileged:1.27-alpine`.
- **Per-service hardening matrix (`docker-compose.prod.yml`)**:

| Service | Non-Root User | `read_only: true` | `cap_drop: [ALL]` | `no-new-privileges` | Writes Permitted |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `postgres` | Default image entrypoint (`postgres:16-alpine` drops privileges after init) | **No** | **No** (needs `CHOWN`/`SETUID`/`SETGID`/`DAC_OVERRIDE`) | No | Persistent volume `finpilot_prod_pgdata` |
| `redis` | Default image (`redis:7-alpine`) | **No** | **No** | No | Persistent volume `finpilot_prod_redisdata` |
| `migrate` | UID/GID `10001` (`finpilot`) | No | Yes | Yes | One-shot migration/seed job |
| `mcp-transactions` | UID/GID `10001` (`finpilot`) | Yes | Yes | Yes | `tmpfs /tmp` (64 MiB) |
| `mcp-budgets` | UID/GID `10001` (`finpilot`) | Yes | Yes | Yes | `tmpfs /tmp` (64 MiB) |
| `mcp-analytics` | UID/GID `10001` (`finpilot`) | Yes | Yes | Yes | `tmpfs /tmp` (64 MiB) |
| `backend` | UID/GID `10001` (`finpilot`) | Yes | Yes | Yes | `tmpfs /tmp` (128 MiB) |
| `frontend` | UID/GID `101` (`nginx-unprivileged`) | Yes | Yes | Yes | `tmpfs /tmp`, `/var/cache/nginx`, `/var/run` |

- **Least-privilege DB credentials**: Only the one-shot `migrate` service receives `ALEMBIC_DATABASE_URL` (admin). Runtime `backend` receives `finpilot_host` only (never MCP server DB passwords in HTTP mode); `mcp-transactions` receives `finpilot_tx_server`; `mcp-budgets` receives `finpilot_budget_server`; `mcp-analytics` receives read-only `finpilot_analytics_server`.
- **Redis authentication**: `docker-compose.prod.yml` passes `REDISCLI_AUTH` via environment rather than `redis-cli -a <password>` CLI arguments so the password is not exposed in process arguments during health checks.
- **Reverse proxy hardening (`frontend/nginx.conf`)**: `server_tokens off`, `client_max_body_size 9m`, `proxy_read_timeout 65s` (>45s AI deadline), CSP (`default-src 'self'` with inline script SHA-256 hash, no `'unsafe-inline'` scripts), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Resource-Policy`, and explicit `403` edge block on `/api/ops/`.
- **Service-specific, transport-aware production validation (Level 3D.1)**:
  - `Settings.validate_runtime_security(service_role="backend")` validates `POSTGRES_HOST_PASSWORD` (and non-admin/non-dev `HOST_DATABASE_URL`) and ONLY validates `POSTGRES_<SRV>_SERVER_PASSWORD` for servers whose effective transport is `stdio`. For `streamable_http` servers, the backend validates credential-free HTTP(S) URLs and never requires or holds server DB passwords.
  - Each independent MCP server runs `servers.common.db.validate_mcp_server_runtime_security(server_name)` in `run_mcp_server()` and `build_server_database_url()`, refusing startup when `APP_ENV=production` with weak/placeholder/`*_dev_pass` credentials, `finpilot_admin`, or short `MCP_IDENTITY_SECRET`.
  - Distinguish verification levels explicitly:
    1. *Compose config validation* (`docker compose config --quiet`) checks YAML/interpolation syntax only.
    2. *Runtime startup validation* confirms container processes start and pass healthchecks.
    3. *Local HTTPS prod-mode smoke* (`scripts/run_prod_mode_smoke.py`) exercises `docker-compose.prod.yml` with `APP_ENV=production`, `BACKEND_WORKERS=2`, fresh secrets, unique volumes, and a local loopback self-signed TLS proxy (`https://127.0.0.1:8444`).
    4. *External production deployment* (CA-issued TLS, managed HA Postgres/Redis, external secret manager, image CVE/SBOM scanning, formal pen-test) is outside local Level 3D.1 scope.

## 3. Distributed State & Multi-Worker Architecture
- **Shared Redis (`shared/redis_store.py`)**: Optional in local host dev, enabled across Compose stacks with bounded `1.5s` timeouts and a `10s` circuit-breaker cooldown.
  - **Rate Limiting** (`backend/app/security/rate_limit.py`): Atomic Lua sliding-window over sorted sets (`ZREMRANGEBYSCORE`, `ZCARD`, `ZADD`, `PEXPIRE`) shared across all Uvicorn workers.
  - **Operational Metrics** (`shared/observability/metrics.py`): Mirrors counters, gauges, histogram buckets + min/max/sum/count, and a capped 100-entry sanitized event ring into Redis (`scope: "redis_shared_multi_worker"`).
  - **Multi-Turn AI Context** (`backend/app/llm/context.py`): Persists structured session context in Redis JSON with TTL matching `session_ttl_minutes`; deleted immediately on logout/password-change/revocation.
  - **Pending Budget Alert Syncs** (`backend/app/approvals/service.py`): Redis set coordinates deferred budget-alert evaluations across workers.
- **Transactional Approval Safety**: PostgreSQL `SELECT ... FOR UPDATE` on `pending_approvals` plus unique `idempotency_records` ensures concurrent duplicate confirmation requests across workers execute strictly once.
- **Degraded Mode**: When Redis drops, core non-AI financial routes continue working via in-process fallbacks while `/api/health/ready` reports `status: "degraded"` and `essential_ready: true`.

## 4. Private MCP Networking & Transports
- Host-run MCP HTTP defaults strictly to loopback (`127.0.0.1`/`localhost`/`::1`).
- Container stacks opt in via `MCP_ALLOW_PRIVATE_NETWORK=true` plus explicit `MCP_ALLOWED_HOSTS` (e.g., `mcp-transactions,mcp-budgets,mcp-analytics,backend`) inside an `internal: true` Docker network. Public domains and embedded URL credentials remain rejected.
- All 3 servers retain `/mcp` Bearer JWT + `Origin` + `Host` + DB session-revocation enforcement and expose unauthenticated minimal `/healthz` for container probes only.
- `STDIO`, `Streamable HTTP`, and mixed per-server overrides remain supported.

## 5. Local Ollama Integration
- Containers reach host-bound Ollama via `extra_hosts: ["host.docker.internal:host-gateway"]` at `http://host.docker.internal:11434`, keeping Ollama bound locally (`127.0.0.1`) rather than exposed publicly.
- Enforces `llama3.2:3b`, `num_ctx=3072`, `ollama_timeout_seconds=35`, `assistant_request_timeout_seconds=45`, and a **per-worker** event-loop semaphore `OLLAMA_MAX_CONCURRENT_REQUESTS=2` (`WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]`). With `BACKEND_WORKERS=2`, effective max concurrent Ollama requests across the container is **`2 × 2 = 4`** (NOT shared in Redis).
- Timed-out requests return `llm_timeout` and never create proposals or mutate PostgreSQL.

## 6. Windows PowerShell Execution Commands

```powershell
# Isolated verification stack (multi-worker + Redis + private HTTP MCP + Nginx)
docker compose -f docker-compose.verify.yml up -d --build --wait

# Run isolated backup/restore & migration reversibility drill (NEVER touches demo DB)
.\.venv\Scripts\python.exe scripts/backup_and_restore_drill.py

# Run live containerized security, multi-worker, restart & resilience checks
.\.venv\Scripts\python.exe scripts/verify_level3d_container_stack.py

# Run containerized Playwright browser E2E
Set-Location frontend; npx playwright test e2e/level3d_container.spec.ts

# Tear down disposable verification stack cleanly (preserves demo DB volume finpilot_pgdata!)
docker compose -f docker-compose.verify.yml down -v --remove-orphans

# Local dev containerized stack
Copy-Item .env.docker.example .env.docker
docker compose --env-file .env.docker -f docker-compose.dev.yml up -d --build --wait

# Production-oriented stack (requires real generated secrets + upstream TLS proxy)
.\.venv\Scripts\python.exe scripts/generate_secrets.py
docker compose --env-file .env.prod -f docker-compose.prod.yml config --quiet
```

## 7. Backup, Restore, Rollback & Troubleshooting
- **Backup**: `docker compose -f <file> exec -T postgres pg_dump -U finpilot_admin -d <db> -Fc --no-owner > backup.dump` (store outside Git!).
- **Restore**: Create empty target DB, pipe into `pg_restore -U finpilot_admin -d <target> --no-owner --exit-on-error`, then verify row counts & integer-paise sums before swapping traffic.
- **Migration Rollback**: Step back safely with `alembic downgrade <prior_rev>` only after taking a verified `pg_dump`. Re-applying `alembic upgrade head` is idempotent.
- **Troubleshooting**:
  - `503` on `/api/health/ready` → PostgreSQL unavailable (`docker compose -f <file> logs postgres migrate`).
  - `degraded` on `/api/health/ready` → Redis, Ollama, or one MCP server unavailable; core non-AI routes remain usable when Postgres + relevant MCP server are healthy.
  - `403` on `/api/ops/` via Nginx → expected edge protection; query backend directly on loopback/private network with `X-Ops-Token`.
  - `llm_timeout` → Ollama exceeded 45s total deadline; check GPU VRAM (`nvidia-smi`) and host Ollama status (`curl http://127.0.0.1:11434/api/tags`).

## 8. Remaining Production Limitations (Explicitly Disclosed)
- **TLS termination**: `docker-compose.prod.yml` serves HTTP on `127.0.0.1:8443` expecting an upstream TLS terminator (e.g., Caddy/Traefik/ALB) enforcing HTTPS and HSTS.
- **Single-node deployment**: Compose targets single-host deployments; horizontal multi-node HA (managed Postgres failover, Redis Sentinel/Cluster, Kubernetes HPA) is outside Level 3D scope.
- **Local first-party MCP auth**: Uses shared HMAC `MCP_IDENTITY_SECRET` rather than asymmetric JWKS/mTLS or public OAuth 2.1 DCR.
- **In-process OCR executor**: Heavy receipt OCR remains bounded per backend worker (`OCR_MAX_WORKERS=2`) rather than a dedicated async worker queue.
- **Per-worker Ollama concurrency limit**: `OLLAMA_MAX_CONCURRENT_REQUESTS=2` is enforced per Uvicorn worker event loop rather than globally via Redis, so `2` workers permit up to `4` concurrent Ollama requests.
- **Dependency/Image CVE scanning**: Neither `pip-audit` nor `trivy` is installed locally in this Windows environment; `.github/workflows/ci.yml` runs `pip-audit` on hosted runners, and pinned container image scanning/SBOM generation should be added prior to external deployment.
- **Local HTTPS smoke vs external prod**: `scripts/run_prod_mode_smoke.py` validates `docker-compose.prod.yml` locally using a disposable self-signed SAN cert pinned in `httpx`; external production CA-issued TLS, HSTS, managed backups, and multi-node HA remain outside local Level 3D.1 scope.
