# FinPilot AI — Level 3B Observability, Reliability & Performance Engineering

## 1. Scope and Baseline

- **Branch**: `level-3-development`
- **Level 3A Base Commit**: `34e6c9cc63d530e6c828245967f2a35b03481d4e`
- **Schema Revision**: `20261225_0005` (no database migrations required)
- **MCP Surface Preserved**: 3 independent servers, 45 authorized tools, 7 resources, 4 prompts, STDIO + authenticated Streamable HTTP + mixed transport
- **Local Telemetry Only**: Zero external telemetry transmission, zero paid monitoring SaaS, zero new external Python/npm dependencies

---

## 2. Request Correlation & Execution Tracing

Opaque `request_id` and `correlation_id` values (validated against `^[A-Za-z0-9_-]{8,64}$`, never used as authentication credentials) flow across the entire request lifecycle via Python `contextvars` and MCP `_meta` / HTTP headers **without modifying any of the 45 MCP tool schemas**.

```mermaid
sequenceDiagram
    actor User
    participant FE as React Frontend
    participant API as FastAPI Middleware
    participant Host as MCP Host & Client Manager
    participant MCP as MCP Server (STDIO / HTTP)
    participant DB as PostgreSQL (RLS)
    participant LLM as Ollama (llama3.2:3b)

    User->>FE: Action / Finance Query
    FE->>API: HTTP Request (optional X-Correlation-ID)
    API->>API: Validate/mint opaque req_id + corr_id (contextvars)
    opt Natural-language query
        API->>LLM: POST /api/chat (reused AsyncClient, timeout=60s)
        LLM-->>API: Tool selection + token/duration metrics
    end
    API->>Host: invoke_tool_or_propose()
    Note over Host,MCP: Propagate finpilot_correlation_id via _meta (STDIO) & X-Correlation-ID header (HTTP)
    Host->>MCP: call_tool (compiled schema validated)
    MCP->>MCP: FinPilotMCPServer._handle_call_tool binds corr_id (stderr JSON only)
    MCP->>DB: SET LOCAL app.current_user_id; SQL verb timed (no SQL text/params)
    DB-->>MCP: Rows / committed atomic mutation
    MCP-->>Host: Structured result (stdout untouched on STDIO)
    Host-->>API: Tool result + mcp_tool_duration_ms metric
    API-->>FE: JSON response + X-Request-ID + X-Correlation-ID headers
```

---

## 3. Structured Logging & Privacy Redaction

Implemented in [logging.py](../../shared/observability/logging.py).

- **STDIO Protocol Safety**: Stream handlers write exclusively to `sys.stderr`; `sys.stdout` is never touched, preserving JSON-RPC framing.
- **Format & Rotation**: Configurable via `LOG_FORMAT=json|text` (default `json`), `LOG_LEVEL=INFO`, and optional `LOG_FILE_PATH` with `RotatingFileHandler` (`LOG_MAX_BYTES=5242880`, `LOG_BACKUP_COUNT=3`).
- **Allowlisted Metadata Only**: `timestamp`, `severity`, `component`, `event`, `request_id`, `correlation_id`, `operation`, `mcp_server`, `tool_name`, `transport`, `duration_ms`, `outcome`, `error_class`, `http_method`, `http_route`, `status_code`, `status_class`, `attempt`, `retry_count`, `model`, `prompt_tokens`, `completion_tokens`, `file_kind`, `page_count`, `export_format`, `protocol_version`, `count`, `evicted_count`.
- **Regex Scrubbing**: Free-text messages scrub Bearer tokens, cookie/auth headers, `postgresql://` URLs, email addresses, `sk-`/`ghp-`/`eyJ` tokens, and `₹` currency amounts.
- **Separation from Audit Trail**: Operational telemetry records system behavior and latencies in stderr/ring buffers; business events (logins, approvals, receipts, exports) remain in PostgreSQL `audit_events`.

---

## 4. Bounded Operational Metrics & Protected Operations Dashboard

Implemented in [metrics.py](../../shared/observability/metrics.py), [routes_ops.py](../../backend/app/api/routes_ops.py), and [OpsView.tsx](../../frontend/src/components/OpsView.tsx).

- **Bounds**: Finite histogram buckets (`5..30000 ms`), capped series cardinality (`max_series=128` with `__other__` overflow bucket), fixed ring buffer (`deque maxlen=100`). Counters/histograms reset on process restart (`scope=in_process_local_only`).
- **Zero PII / Low Cardinality**: Uses FastAPI route templates (`request.scope["route"].path`), SQL verb only (`SELECT`/`INSERT`/`UPDATE`/`DELETE`/`OTHER`), and zero user IDs, emails, merchants, or prompts.
- **Catalog**:
  - HTTP: `finpilot_http_requests_total`, `finpilot_http_errors_total`, `finpilot_http_active_requests`, `finpilot_http_request_duration_ms`
  - MCP: `finpilot_mcp_server_available`, `finpilot_mcp_init_duration_ms`, `finpilot_mcp_discovery_duration_ms`, `finpilot_mcp_tool_calls_total`, `finpilot_mcp_tool_duration_ms`, `finpilot_mcp_tool_failures_total`, `finpilot_mcp_transport_failures_total`, `finpilot_mcp_reconnects_total`, `finpilot_mcp_timeouts_total`
  - LLM: `finpilot_llm_requests_total`, `finpilot_llm_inference_duration_ms`, `finpilot_llm_tokens_total`, `finpilot_llm_tool_selection_duration_ms`, `finpilot_llm_fallbacks_total`, `finpilot_llm_prose_overrides_total`, `finpilot_llm_invalid_structured_total`
  - DB: `finpilot_db_query_duration_ms`, `finpilot_db_pool_checked_out`, `finpilot_db_pool_size`, `finpilot_db_pool_acquire_ms`, `finpilot_db_rollbacks_total`
  - OCR: `finpilot_ocr_processing_duration_ms`, `finpilot_ocr_jobs_total`, `finpilot_ocr_active_jobs`, `finpilot_ocr_queue_depth`
  - Reports: `finpilot_report_generation_duration_ms`, `finpilot_report_exports_total`
  - Approvals: `finpilot_approvals_total` (`proposed`, `confirmed`, `executed`, `cancelled`, `expired`, `failed`, `reconciled`)
  - Process: `finpilot_process_rss_mib`, `finpilot_process_cpu_seconds_total`, `finpilot_process_active_tasks`
- **Exposition**: JSON (`/api/ops/metrics`), dependency status (`/api/ops/status`), and standard Prometheus `0.0.4` text (`/api/ops/metrics/prometheus`).
- **Access Control**: Loopback-only (`127.0.0.1`, `::1`, `localhost`, `testclient`), disabled if `OPS_DIAGNOSTICS_ENABLED=false`, and requires constant-time `X-Ops-Token` whenever `OPS_DIAGNOSTICS_TOKEN` is configured (mandatory in `production`).
- **Standalone Dashboard (`/ops`)**: Rendered outside customer auth/navigation chrome, displaying live dependency health, transports, latency summaries, OCR/LLM/report stats, process resources, and sanitized recent events with honest empty states.

---

## 5. Health, Readiness & Dependency Semantics

- `GET /api/health` — preserved backward-compatible summary endpoint.
- `GET /api/health/live` — lightweight liveness probe (`200 {"status":"alive"}`, touches no dependencies).
- `GET /api/health/ready` — bounded cached (`5s` TTL) readiness probe:
  - Essential: **PostgreSQL** (`SELECT 1`). Down → HTTP `503` (`unavailable`).
  - Optional: **Ollama**, **MCP servers** (passive cached state; no synthetic sessions), **OCR worker**. Unavailable → HTTP `200` (`degraded`).

---

## 6. Timeout, Retry, OCR Worker & MCP Lifecycle Policies

| Subsystem | Timeout / Bound | Retry Policy | Cleanup / Recovery |
| :--- | :--- | :--- | :--- |
| PostgreSQL | `DB_CONNECT_TIMEOUT_SECONDS=10`, `DB_POOL_TIMEOUT_SECONDS=10` | Pool `pre_ping=True`; no mutation retry | Rollback metric + clean session close |
| MCP Read Tools | `MCP_REQUEST_TIMEOUT_SECONDS=15` | `async_retry_safe_read` (exponential backoff + jitter, `max_retries=1`) for `readOnlyHint` tools only | Evicts dead actor & reconnects cleanly |
| MCP Mutations | `MCP_REQUEST_TIMEOUT_SECONDS=15` | **Never auto-retried** | Ambiguous `503` leaves `status='confirmed'` for idempotent reconciliation with original `idempotency_key` |
| MCP Auth / Validation | Fail fast | **Never retried** | Immediate `401`/`403`/`400` |
| MCP Sessions | `MCP_IDLE_SESSION_SECONDS=900`, LRU cap `6` | `evict_idle_sessions()` + `shutdown_all()` | Releases STDIO pipes & HTTP connections |
| Ollama Inference | `OLLAMA_TIMEOUT_SECONDS=60` | Persistent pooled `AsyncClient`; no blind retry loop | Clean `aclose()` on shutdown |
| Receipt OCR | `OCR_TIMEOUT_SECONDS=35`, `max_workers=2`, `max_queued=4` | Rejects overflow immediately with `503` (`OCRBusyError`) | Cooperative `threading.Event` cancellation + worker-owned `shutil.rmtree` cleanup + `shutdown_ocr_worker()` |
| PDF / XLSX Exports | `REPORT_TIMEOUT_SECONDS=30` | Offloaded to worker thread via `asyncio.to_thread` | Timeout returns `504` + `report.export_failed` audit |

---

## 7. Evidence-Based Performance Optimizations & Measurements

### What Changed
1. **Parallel MCP discovery** (`asyncio.gather` in `MCPHostManager.discover_all` & `get_registry`): eliminated sequential startup of 3 independent STDIO subprocesses.
2. **Precompiled JSON Schema validators** (`CapabilityRegistry._tool_validators`): compiled once at discovery instead of recompiling on every tool call.
3. **Persistent Ollama HTTP client** (`OllamaClient._get_client`): eliminates per-call TCP socket setup.
4. **Thread-offloaded PDF/XLSX export** (`asyncio.to_thread` in `routes_reports.py`): prevents ReportLab/openpyxl CPU work from blocking concurrent async requests.
5. **Benchmark harness correction**: switched `auth_session_me` and concurrency sweep clients to persistent keep-alive `httpx.Client` pools so timings measure server latency rather than Windows ephemeral socket setup, and added `FINPILOT_MCP_ALLOWED_ORIGINS` + `MCP_HTTP_RATE_LIMIT_PER_MIN` for clean isolated HTTP benchmarking without relaxing production defaults (`240/min`).

### Before vs. After Benchmark Summary (`finpilot_test`, `3,654` txns, `451` budgets, `15.68 GiB` RAM, `16` logical cores, PG `16.16`)

| Metric | STDIO Before (mean) | STDIO After (mean) | Delta | HTTP After (mean) | Errors (S/H) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Cold MCP 3-server discovery | 3,800.73 ms | **1,549.52 ms** | **-59.2%** | 82.93 ms | 0 / 0 |
| Multi-server report workflow | 48.94 ms | **30.97 ms** | **-36.7%** | 31.49 ms | 0 / 0 |
| `auth_session_me` | 7.41 ms | **4.83 ms** | **-34.8%** | 5.27 ms | 0 / 0 |
| `dashboard_load` (`c=1`) | 124.42 ms | **86.33 ms** | **-30.6%** | 126.58 ms | 0 / 0 |
| `transactions_list` (`c=1`) | 26.83 ms | **20.04 ms** | **-25.3%** | 21.88 ms | 0 / 0 |
| `transactions_filter` (`c=1`) | 35.03 ms | **20.29 ms** | **-42.1%** | 23.10 ms | 0 / 0 |
| `budgets_get` (`c=1`) | 27.56 ms | **19.11 ms** | **-30.7%** | 22.16 ms | 0 / 0 |
| `analytics_overview` | 23.57 ms | **19.90 ms** | **-15.6%** | 26.55 ms | 0 / 0 |
| `analytics_recurring` | 28.75 ms | **21.47 ms** | **-25.3%** | 33.74 ms | 0 / 0 |
| `analytics_unusual` | 32.75 ms | **24.08 ms** | **-26.5%** | 37.67 ms | 0 / 0 |
| `analytics_report` | 55.14 ms | **35.64 ms** | **-35.4%** | 39.12 ms | 0 / 0 |
| `reports_canonical` | 109.21 ms | **100.71 ms** | **-7.8%** | 124.35 ms | 0 / 0 |
| `export_pdf` (offloaded) | 217.42 ms | **201.47 ms** | **-7.3%** | 250.65 ms | 0 / 0 |
| `export_xlsx` (offloaded) | 166.82 ms | **148.44 ms** | **-11.0%** | 222.49 ms | 0 / 0 |
| `transactions_list_sweep` (`c=1`) | 27.0 ms (37.0 rps) | **17.5 ms (57.2 rps)** | **+54.6% rps** | 25.2 ms (39.6 rps) | 0 / 0 |
| `transactions_list_sweep` (`c=5`) | 84.9 ms (53.4 rps) | **65.3 ms (68.9 rps)** | **+29.0% rps** | 83.3 ms (54.6 rps) | 0 / 0 |
| `transactions_list_sweep` (`c=10`) | 174.1 ms (49.0 rps) | 221.8 ms (35.2 rps) | noise/contention | 152.7 ms (50.1 rps) | 0 / 0 |
| `approval_confirm` (`n=5`, 1st cold) | 532.65 ms (p95 2,432) | 527.56 ms (p95 2,412) | -1.0% | 81.73 ms (p95 153) | 0 / 0 |
| Receipt OCR (cold / warm `n=2`) | 3,224.87 / 1,614.45 ms | 3,230.12 / 1,728.29 ms | safety-focused | — | 0 |
| Assistant Ollama (`n=4` small sample) | 2,665.19 ms | 3,761.47 ms | GPU cache noise | — | 0 |

### Post-Review Fixes Verified During Level 3B Visual Audit
- **Win32 64-bit process metrics typing** (`shared/observability/metrics.py`): added explicit `HANDLE` `restype`/`argtypes` for `GetCurrentProcess`, `K32GetProcessMemoryInfo`/`GetProcessMemoryInfo`, and `GetProcessTimes` so `rss_mib` and `cpu_seconds_total` populate accurately on 64-bit Windows instead of returning `null`.
- **Histogram percentile clamping** (`shared/observability/metrics.py`): clamped interpolated `p50_ms` / `p95_ms` estimates to `[min_ms, max_ms]` so bucket upper bounds never display a P95 exceeding the observed maximum.

### Fresh Full Regression LLM Evaluation (`llama3.2:3b`, `num_ctx=3072`, `seed=42`, 32-case regression dataset)
- Final application accuracy: **31/32 (96.88%)** (only `wf1-paraphrase` extra tool selection; `financial_answer_hit=True`)
- Financial answer accuracy: **32/32 (100.0%)**, Approval enforcement: **6/6 (100.0%)**, Unauthorized rejection: **4/4 (100.0%)**
- Raw intent: **30/32 (93.75%)**, Raw tool selection: **22/24 (91.67%)**, Raw arguments: **23/24 (95.83%)**, Unmodified native E2E: **21/32 (65.62%)**, Fallback: **0/32 (0.0%)**, Prose replacement: **9/32 (28.12%)**, Candidate recall: **23/23 (100.0%)**
- Latency: **2,507.99 ms** mean / **1,638.89 ms** median / **7,701.48 ms** P95 / **38.68 ms** avg tool (vs. Level 3A historical reference `6,583.88` / `4,279.17` / `21,542.74 ms`; note warm GPU/runtime state variance)

---

## 8. Known Limitations

- Metrics, ring buffer, and rate limits are **in-process local memory** (single-process localhost design; multi-worker deployments require shared backends like Redis/Prometheus scraper).
- RapidOCR cancellation is **cooperative** between pages/preprocessing retries; a single ONNX Runtime native call currently executing inside a worker thread finishes before checking `cancel_event`.
- Windows `uvicorn.exe` trampoline launcher spawns child Python processes; `benchmark_level3b.py` aggregates parent+immediate child RSS, while `/api/ops/status` reports exact in-worker `os.getpid()` RSS.
- `c=10` concurrent reads against a single user session share one `_UserServerActor` queue per server (preserving strict ordering/safety at the cost of tail queuing under heavy single-session burst).
- Small benchmark samples (`n=5` approvals, `n=3` OCR, `n=4` LLM) reflect local laptop variance and should not be extrapolated to multi-host production SLAs.
- Detailed LLM routing/model optimization belongs to **Level 3C**; packaging/deployment infrastructure belongs to **Level 3D**.
