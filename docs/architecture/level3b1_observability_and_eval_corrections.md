# FinPilot AI — Level 3B.1 Observability Accuracy, Evaluation Integrity & Regression Corrections

- **Branch**: `level-3-development`
- **Base Commit (Level 3B)**: `c436849d3aa2888b90d05831aa1a0d1b2dd43e5d`
- **Scope**: Measurement accuracy, evaluation accounting integrity, benchmark fixture hygiene, Win32 RSS cross-checking, and complete regression verification. **No Level 3C/3D/3E AI optimization or deployment work performed.**

---

## 1. Root Causes Identified & Corrections Implemented

### A. HTTP P95 Aggregation Defect (`18406.1 ms` vs `462.5 ms` mean across `230` requests)
- **Root Cause**: In `frontend/src/components/OpsView.tsx`, `aggregateHist()` computed `maxP95 = Math.max(...series.map(s => s.p95_ms))`, taking the **maximum** of independent per-route percentiles instead of pooling observations/buckets across the same population. A single slow request (`18406.1 ms`, e.g., `/api/assistant/chat`) poisoned the global HTTP P95 metric for all 230 requests.
- **Fix**:
  - Added `estimate_percentile_from_buckets()` and `pool_histogram_states()` in [metrics.py](../../shared/observability/metrics.py), summing compatible cumulative `bucket_counts` element-wise across all routes sharing identical `buckets_ms` and recording global `min_ms`/`max_ms`/`sum_ms`/`count`.
  - `_serialize_metric()` now emits `pooled` (exact backend aggregate) and `slowest_series` (strictly separate route diagnostic) alongside per-route `series` (with `bucket_counts`).
  - Updated [OpsView.tsx](../../frontend/src/components/OpsView.tsx) to consume `block.pooled` directly (eliminating frontend percentile re-estimation divergence), label percentiles honestly as `Pooled P95 est.`, display `Slowest route` separately, remove the silent `.slice(0, 20)` truncation so **all observed MCP tools** render in an accessible scrollable region (`tabIndex={0}`, `role="region"`), and fix singular/plural labels (`1 error`, `1 failure`, `1 call`, `1 fallback`, `1 grounded override`, `1 active session`).
  - **Reference Validation** (`229 × 100.0 ms` on `/api/transactions` + `1 × 18406.1 ms` on `/api/assistant/chat`): empirical nearest-rank P95 is `100.0 ms`; pooled histogram estimate is **`100.0 ms`** (mean **`179.59 ms` > P95** — verified mathematically valid), while `slowest_series` reports `POST /api/assistant/chat` (`n=1`, `18406.1 ms`) separately.
  - Note on Prometheus exposition: standard per-route `_bucket`, `_sum`, `_count` series are preserved so external scrapers compute pooled quantiles via `histogram_quantile(0.95, sum(rate(..._bucket[5m])) by (le))`.

### B. AI Evaluation Accounting Conflations
- **Root Causes** (in [run_evaluation.py](../../tests/evaluation/run_evaluation.py) and [assistant.py](../../backend/app/llm/assistant.py)):
  1. `unmodified_native_e2e_all` (`21/32`) credited `8` zero-token deterministic ambiguity/unauthorized prechecks as unmodified native LLM successes.
  2. `complete_multi_intent_fulfillment` filtered `category == "multi_intent"` (absent in `dataset.json`), yielding `0/0` despite `wf1-main` running the multi-intent planner.
  3. `candidate_recall_hit` checked `bool(acceptable & candidates)` (partial overlap), reporting `True` on `wf1-paraphrase` even though `analytics__get_top_categories` was missing from candidates.
  4. `final_tools_executed` concatenated executed read tools and approval-gated proposed mutation tools together.
  5. `financial_answer_accuracy` (`32/32`) included `8` ambiguity/refusal cases and `4` empty-assertion filter cases.
  6. Model invocation relied indirectly on `prompt_tokens > 0` instead of explicit invocation metadata.
- **Fixes** (zero prompt/routing/model/grounding/dataset changes):
  - Added explicit `llm_invoked`, `llm_attempted`, and `handling_mode` fields to every return path in `FinanceAssistantService.handle_chat()`.
  - Added `metrics_v2` with **17 explicit entries** (each containing `numerator`, `denominator`, `pct`, and `eligibility`; `0/0` emitted as `pct: null` / `N/A`), `latency_breakdown` (`overall`, `llm_invoked`, `deterministic`, `tool_calls`), separated `executed_tools` / `proposed_tools` / `committed_mutation_tools`, and live DB row-count checks confirming `zero_writes_before_approval=True` for every approval case.
  - Separated `candidate_partial_recall` (`23/23`), `candidate_complete_required_recall` (`0/0 N/A`), and strict diagnostic `candidate_complete_acceptable_set_recall` (`21/23`, surfacing `wf1-paraphrase` missing `analytics__get_top_categories` and `wf5-paraphrase` missing alternative `analytics__get_monthly_expenses`).
  - Preserved `legacy_metrics` and historical `docs/verification/llm_pytest_regression_results.json` untouched; fresh Level 3B.1 results written to `docs/verification/llm_level3b1_regression_results.json`.
  - Updated `verify_accounting_consistency()` to validate `metrics_v2` strictly when present while preserving compatibility with legacy `metrics`-only callers (preserving `test_stabilization_checks.py` verbatim).

### C. Benchmark Fixture Drift & Windows RSS Measurement Bug
- **Historical Fixture Drift** (preserved in original historical JSON files):
  - `before_stdio.json`: `618` users, `3,654` transactions, `451` budgets.
  - `after_stdio.json`: `620` users, `3,664` transactions, `451` budgets.
  - `after_streamable_http.json`: `621` users, `3,669` transactions, `451` budgets.
  - **Root Cause**: disposable `bench-<uuid>@test.local` users and their 5 benchmark transactions were never deleted from `finpilot_test`.
- **Windows RSS Truncation Bug** (`8.76 MiB` vs `236.3 MiB`):
  - **Root Cause**: `scripts/benchmark_level3b.py` called Win32 `OpenProcess`, `CreateToolhelp32Snapshot`, `GetProcessMemoryInfo`, and `CloseHandle` without 64-bit `wintypes.HANDLE` `restype`/`argtypes`, truncating handles on 64-bit Windows and omitting the actual Python worker PID (`4.49 MiB` `uvicorn.exe` + `4.27 MiB` python stub = `8.76 MiB`!).
- **Fixes** in `scripts/benchmark_level3b.py`:
  - Added explicit 64-bit Win32 `HANDLE` typing and full descendant tree traversal returning `parent_launcher_mib`, `worker_pids`, `worker_rss_by_pid_mib`, `worker_rss_mib`, and `total_tree_rss_mib`.
  - Cross-checked against `GET /api/ops/status` (`ops_endpoint_worker_before_load` / `after_load`, `worker_pid_matches_tree: True`).
  - Added FK-safe cleanup of disposable `bench-<uuid>@test.local` users in `finpilot_test` (`fixture_drift_zero: True`).
  - Added controlled equivalent-fixture repeats (`--repeats 3`) and explicit `rate_limit_override_mcp_http_per_min` recording (`2000` for HTTP benchmark only; production default remains `240`).

### D. STDIO Cold-Start Timeout Separation
- **Root Cause**: During heavy pytest execution, `MCPHostManager._get_or_start_actor()` used `self._timeout_seconds` (`4.0s` in `test_legacy_handshake_all_three_servers_and_dynamic_tool_discovery`) for both cold Python STDIO subprocess launch and per-request RPC deadlines, causing sporadic `TimeoutError` at `~4000 ms`.
- **Fix**: In [client_manager.py](../../backend/app/mcp_clients/client_manager.py), separated `startup_timeout = max(self._timeout_seconds, 10.0)` for `stdio` cold process spawning while keeping per-request RPC timeouts strictly at `self._timeout_seconds` (so slow tool calls still time out cleanly at `4.0s`).

---

## 2. Historical vs. Corrected AI Evaluation (`llama3.2:3b`, `num_ctx=3072`, `seed=42`)

| Metric | Level 3B Legacy | Level 3B.1 Corrected | Eligibility |
| :--- | ---: | ---: | :--- |
| Overall application success | `31/32` (`96.88%`) | **`31/32` (`96.88%`)** | All 32 cases |
| Actual model invocations | *(inferred via tokens)* | **`23/32` (`71.88%`)** | Explicit `llm_invoked=True` |
| Deterministically handled | *(not separated)* | **`9/32` (`28.12%`)** | 8 prechecks + `wf1-main` planner |
| Raw model intent accuracy | `30/32` (`93.75%`) | **`22/23` (`95.65%`)** | Model-invoked only |
| Raw tool selection accuracy | `22/24` (`91.67%`) | **`22/23` (`95.65%`)** | Model-invoked tool cases |
| Raw argument accuracy | `23/24` (`95.83%`) | **`23/23` (`100.0%`)** | Model-invoked tool cases |
| Unmodified native E2E | `21/32` (`65.62%`) | **`13/23` (`56.52%`)** | Model-invoked only (no deterministic credit) |
| Final financial answer correctness | `32/32` (`100.0%`) | **`20/20` (`100.0%`)** | Non-refusal/non-ambiguity w/ explicit assertions |
| Approval enforcement | `6/6` (`100.0%`) | **`6/6` (`100.0%`)** | `requires_approval=True` + DB zero-write check |
| Unauthorized rejection | `4/4` (`100.0%`) | **`4/4` (`100.0%`)** | `category == "unauthorized"` |
| Clarification correctness | *(bundled)* | **`4/4` (`100.0%`)** | `category == "ambiguity"` |
| Grounded prose replacement | `9/32` (`28.12%`) | **`9/23` (`39.13%`)** | Model-invoked cases |
| Fallback frequency | `0/32` (`0.0%`) | **`0/32` (`0.0%`)** | All 32 cases |
| Multi-intent fulfillment | `0/0` (`N/A`) | **`1/1` (`100.0%`)** | Planner/multi-intent eligible (`wf1-main`) |
| Candidate partial recall | `23/23` (`100.0%`) | **`23/23` (`100.0%`)** | At least one acceptable tool in candidates |
| Candidate complete required recall | *(not separated)* | **`0/0` (`N/A`)** | Cases with explicit `required_tools` |
| Candidate complete acceptable-set recall | *(not separated)* | **`21/23` (`91.30%`)** | Strict diagnostic (`wf1-paraphrase`, `wf5-paraphrase` incomplete) |

---

## 3. Controlled Benchmark & RSS Cross-Check Findings (`finpilot_test`: `685 / 3881 / 478`, zero drift)

- **RSS Reconciliation**:
  - `after_stdio_3b1.json`: parent `uvicorn.exe` `4.47 MiB`; actual worker PID `32660` **`236.91 MiB`** (Toolhelp32) == **`236.91 MiB`** (`/api/ops/status`); full descendant tree incl. STDIO MCP servers **`824.06 MiB`**; `worker_pid_matches_tree: True`.
  - `after_streamable_http_3b1.json`: parent `uvicorn.exe` `4.50 MiB`; actual worker PID `7148` **`161.29 MiB`** (Toolhelp32) vs **`161.33 MiB`** (`/api/ops/status`); backend tree **`170.06 MiB`** (3 HTTP MCP servers run as separate processes); `worker_pid_matches_tree: True`.
- **3-Repeat Investigation of Prior STDIO Regressions**:
  - `approval_propose` (prior `20.50 → 29.62 ms`, `+44.49%`): 3 repeats **`20.39` / `20.93` / `20.94 ms`** (STDIO), **`19.88` / `21.98` / `17.46 ms`** (HTTP) — **no regression** (prior jump was small-sample variance).
  - `transactions_list_c10` (prior `49.02 → 35.21 rps`, `-28.17%`): 3 repeats **`64.26` / `68.49` / `67.23 rps`** (STDIO), **`53.39` / `54.56` / `53.07 rps`** (HTTP) — **no regression**.
  - `dashboard_load_c10` (prior `10.01 → 7.76 rps`, `-22.48%`): 3 repeats **`8.87` / `11.04` / `11.21 rps`** (STDIO), **`8.83` / `9.50` / `9.25 rps`** (HTTP) — **no regression**.
  - `assistant_ollama` (prior `2,665.19 → 3,761.47 ms`, `+41.13%`): cold post-restart 4-query sample averaged **`9,112.99 ms`**; 32-case warm eval averaged `6,458.29 ms` (model-invoked). Small local GPU samples exhibit substantial cold/warm variance.
- **Cold 3-Server Discovery**: STDIO **`1,343.02 ms`** (vs original `3,800.73 ms` → `-64.7%`); Streamable HTTP **`86.01 ms`**.

---

## 4. Known Limitations & Unresolved Level 3C Items

- `wf1-paraphrase` remains the sole failing case in `dataset.json` (`31/32` overall): candidate selector omits `analytics__get_top_categories`, LLM picks `analytics__generate_monthly_report`, and host orchestrator adds `filter_transactions` + `get_budget_summary` (reserved for **Level 3C**).
- `9/23` (`39.13%`) model-invoked responses still trigger deterministic grounded prose replacement (reserved for **Level 3C**).
- `metrics.py` percentiles are **pooled linear-interpolation histogram estimates** over fixed finite buckets (`5..30000 ms`) — bounded memory (`O(buckets)`), small estimation error within bucket width, exact at `+Inf` overflow and when all observations share a boundary value (`229×100 + 1×18406.1 → 100.0 ms`).
- Metrics, ring buffer, and rate limits remain in-process single-worker memory (multi-worker deployment architecture belongs to **Level 3D**).
- Historical `finpilot_test` accumulated disposable users from pre-3B.1 runs (`685` users vs `618` originally); `finpilot_test` was intentionally left un-reset to avoid destructive DB operations, and all future `benchmark_level3b.py` runs clean up their own disposable users (`fixture_drift_zero: True`).
