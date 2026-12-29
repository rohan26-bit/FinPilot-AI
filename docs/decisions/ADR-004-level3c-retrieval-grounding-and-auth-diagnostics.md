# ADR-004: Level 3C Capability Retrieval, UTF-8 Grounded Facts & MCP Auth Diagnostics

- **Status**: Accepted
- **Date**: 2026-12-26
- **Branch / Base**: `level-3-development` (from `f53c77ceafae70f1e43dd171367d37cf7536b777`)

## Context

Level 3B.1 identified three structural bottlenecks in the local `llama3.2:3b` pipeline and MCP diagnostics:

1. **Unicode rupee mangling & raw paise duplication**: `json.dumps(...)` defaulted to `ensure_ascii=True`, converting `₹` into `\u20b9` (whose trailing digit `9` caused `llama3.2:3b` to emit `₹940,000.00`, `₹933,000.00`, `₹9,00,000.00`, etc.) and forcing `9/23 (39.13%)` grounded prose replacements.
2. **Candidate retrieval blind spots**: Ad-hoc keyword checks missed paraphrases like `"where did most of my money go"` (`wf1-paraphrase`), omitting `analytics__get_top_categories`, and `Workflow 1`/`Workflow 5` over-escalated dual-part or top-N queries into unnecessary multi-server calls.
3. **Misclassified HTTP MCP auth rejections**: When an active user session was revoked mid-flight, `anyio` wrapped `httpx2.HTTPStatusError(401)` inside `ExceptionGroup`. `MCPHostManager._get_or_start_actor()` failed to unwrap it, incrementing `finpilot_mcp_transport_failures_total` (`9` fake transport failures = `3 × 3`) and marking healthy servers `available=False`.

## Decision

1. **Lightweight dynamic capability retriever** ([retriever.py](../../backend/app/llm/retriever.py)): lexical + multi-clause semantic intent scoring strictly over policy-authorized discovered tools, bounded to `max_tools=7`, with deterministic tie-breaking and sanitized diagnostic metadata. No embedding model or vector DB added (preserving the 16 GB Windows footprint).
2. **UTF-8 compact verified facts**: pass `ensure_ascii=False` on all JSON sent to Ollama and project tool results through `_build_compact_tool_facts()` (zero `*_paise` integers, explicit `currency: "INR"`, readable month names, `must_include` headline totals). Keep `_validate_llm_prose()` 100% strict.
3. **ExceptionGroup & SDK v2 wire-status auth rejection classification**: `_unwrap_http_status_error()` catches `HTTPStatusError` inside `ExceptionGroup`, and `_FinPilotBearerOriginAuth.auth_flow()` records wire HTTP `401/403` status codes before `mcp/client/streamable_http.py:433-470` converts POST `>= 400` responses into `JSONRPCError`/`MCPError`. Both paths route to `finpilot_mcp_auth_rejections_total` without marking healthy servers down (live `streamable_http` Playwright: `9 → 0` transport errors, `0 → 9` auth rejections).
4. **Separate frozen held-out evaluation**: freeze `dataset.json` (32) and `level3c_heldout_dataset.json` (32) with recorded SHA-256 hashes before iterative tuning; tune strictly on `orig32` + `level3c_dev_dataset.json` (40) + `level3c_multiturn_dataset.json` (8 sequences).

## Consequences

- `orig32` grounded prose replacements dropped **`9/23 (39.13%)` → `2/22 (9.09%)`**, native unmodified E2E jumped **`13/23 (56.52%)` → `20/22 (90.91%)`**, unsupported monetary claim detections dropped to **`1/22 (4.55%)`** (intercepted before reaching the user), model-invoked mean latency fell **`6,458.29 ms` → `3,355.17 ms`** (median `5,106.50 ms` → `2,596.75 ms`), and overall success reached **`32/32 (100.0%)`**.
- Across all `104` single-turn cases: **`76/76 (100.0%)`** raw intent, raw tool selection, and raw argument extraction, **`42/42 (100.0%)`** required-tool recall (`dev40` + `heldout32`), **`54/54 (100.0%)`** alternative-group coverage (`dev40` + `heldout32`), **`11/11 (100.0%)`** multi-intent fulfillment, **`15/15 (100.0%)`** approval enforcement, and **`0/104`** forbidden tool violations or fallbacks.
- Multi-process metrics persistence and multi-worker rate limiting remain deferred to **Level 3D**.
