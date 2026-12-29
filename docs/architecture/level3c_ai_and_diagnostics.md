# FinPilot AI — Level 3C Architecture: AI Routing, Financial Grounding & MCP Diagnostics

- **Branch**: `level-3-development`
- **Base Commit (Level 3B.1)**: `f53c77ceafae70f1e43dd171367d37cf7536b777`
- **Model**: Local Ollama `llama3.2:3b` (`num_ctx=3072`, `seed=42`, digest `sha256-dde5aa3fc5ffc17176b5e8bdc82f587b24b2678c6c66101bf7da77af9f7ccdff`)
- **MCP Surface Preserved**: 3 independent servers, 45 authorized tools, 7 resources, 4 prompts, STDIO + authenticated Streamable HTTP + mixed transport.

---

## 1. End-to-End AI Execution & Grounding Flow

```mermaid
flowchart TD
    U["User Message (HTTP POST /api/assistant/chat)"] --> SEC["General Security & Precheck Gate (cross-user, bypass, secrets, invalid INR)"]
    SEC -->|"Unsafe / Ambiguous"| REF["Deterministic Refusal / Clarification (llm_invoked=False)"]
    SEC -->|"Safe"| CTX["Session-Isolated Contextual Follow-Up Resolver (7+ patterns)"]
    CTX -->|"Matched"| EXEC["Authorized MCP Tool Execution"]
    CTX -->|"Not Follow-Up"| PLAN["Multi-Intent Planner (compound clauses, concurrent reads, write gate)"]
    PLAN -->|"Compound Plan"| EXEC
    PLAN -->|"Single / Open Intent"| RET["Dynamic Capability Retriever (retriever.py, authorized only, top-7)"]
    RET --> LLM["Ollama llama3.2:3b (UTF-8 ensure_ascii=False, compact tool schemas)"]
    LLM --> VAL["Arg & Monetary Reconciliation (never mutates unapproved)"]
    VAL -->|"Mutation Tool"| PROP["PendingApproval Card (zero DB writes before human confirmation)"]
    VAL -->|"Read Tool"| EXEC
    EXEC --> FACTS["Compact Verified Facts Builder (zero *_paise, ₹ verbatim, must_include)"]
    FACTS --> PROSE["Ollama Prose Generation (temp=0.0)"]
    PROSE --> GVAL["Strict Grounding Validator (_validate_llm_prose)"]
    GVAL -->|"Pass"| NAT["Native Grounded Response (llm_invoked=True)"]
    GVAL -->|"Unsupported / Incomplete"| DET["Deterministic Grounded Replacement (logged w/ reason category)"]
```

---

## 2. Dynamic Capability Retrieval (`backend/app/llm/retriever.py`)

- Scores only policy-authorized tools returned by live MCP discovery (never injects unauthorized or unavailable tools).
- Multi-clause splitting ensures compound prompts surface capabilities for **every** clause (e.g., `"total net expense ... and where did most of my money go?"` ranks both `analytics__get_monthly_expenses` and `analytics__get_top_categories` ahead of `generate_monthly_report`).
- Weighted lexical tokens (`name: 3`, `description: 1`, `schema: 1`) + general financial intent affinities + negative penalties on unrelated specialized tools (`get_daily_spending`, `get_overview_metrics`, `budgets` when no budget keyword is present, `alerts`/`receipts`/feedback tools).
- Deterministic tie-breaking (`(-score, qualified_name)`) and structured metadata (`rank`, `score`, `matched_intents`, `read_only`, `requires_approval`, `retrieval_ms`).
- Zero embedding models, vector DBs, case IDs, exact evaluation sentences, or fixture dates.

---

## 3. Financial Grounding Breakthrough

- **Root Cause Found**: `json.dumps(..., ensure_ascii=True)` escaped `₹` to `\u20b9`; `llama3.2:3b` copied the trailing `9` producing `₹940,000.00`, `₹933,000.00`, `₹9,00,000.00`, etc. (accounting for 6 of 9 Level 3B.1 overrides).
- **Solution**:
  - `ensure_ascii=False` on all tool/proposal JSON sent to Ollama.
  - `_build_compact_tool_facts()` strips raw `*_paise` integers, adds readable month labels, direction (`increased`/`decreased`/`unchanged`), and `must_include` headline keys.
  - Concise system prompt instructs verbatim copying of `₹` strings and inclusion of headline totals.
  - `_validate_llm_prose()` remains **100% strict** (zero loosened tolerances or suppressed detections).

---

## 4. MCP Auth Rejection Classification & `/ops` Diagnostics

- **Root Cause of 9 Level 3B.1 Transport Failures**: An in-flight assistant request finished after Playwright logged out and revoked its session; Streamable HTTP MCP servers correctly returned `HTTP 401`, wrapped by `anyio` in `ExceptionGroup`. Additionally, official MCP SDK v2 (`mcp/client/streamable_http.py:433-470`) converts POST `status_code >= 400` responses into `JSONRPCError`/`MCPError` rather than raising `httpx2.HTTPStatusError`.
- **Fix**: `_unwrap_http_status_error()` recursively unwraps `BaseExceptionGroup`/`__cause__`/`__context__` **and** `_FinPilotBearerOriginAuth.auth_flow()` records wire HTTP `401/403` status codes directly, routing both startup and `call_tool` rejections to `finpilot_mcp_auth_rejections_total` without flipping healthy server health or incrementing `finpilot_mcp_transport_failures_total`. Confirmed live in dual-transport Playwright (`0 transport errors · 9 auth rejections`).
- **Extended `/ops` Diagnostics** (loopback-only, token-protected in prod, zero customer data/prompts/hidden reasoning):
  - `MCP Capability Inventory & Pipeline`: authorized/total tools, read-only vs approval-required counts, resources/prompts, trace stage sequence.
  - `AI Assistant Diagnostics`: model invocations, deterministic turns, multi-intent completed, clarifications, candidate retrieval mean latency, prompt/completion tokens, grounding override reason categories.
  - Separated MCP counters: `transport error`, `auth rejection`, `timeout`, `reconnect`.
  - Fixed desktop `Slowest route` ellipsis (`break-words`).

---

## 5. Evaluation Methodology & Capability Matrix

- **4 Independent Suites** (SHA-256 frozen in `docs/verification/level3c_dataset_hashes.json`):
  - `dataset.json` (32 cases — permanent frozen regression, byte-identical to Level 3B.1).
  - `level3c_dev_dataset.json` (40 cases — development tuning set).
  - `level3c_heldout_dataset.json` (32 cases — frozen pre-tuning; untouched pass-1 archived at `llm_level3c_heldout32_pass1_frozen.json`).
  - `level3c_multiturn_dataset.json` (8 sequences, 22 turns).
- Independent expected values hand-computed from `database/seeds/fixtures.py` (never calling production code).
- Separated metrics: `informational_financial_answer_correctness` vs `approval_proposal_correctness`; `native_unmodified_e2e_success` vs `native_informational_response_success`; `candidate_partial_recall` vs `candidate_complete_required_recall` vs `alternative_group_coverage` vs `candidate_complete_acceptable_set_recall`; independent `multi_intent_eligible` (regardless of planner activation).

| Capability | Status | Verified Via |
| :--- | :--- | :--- |
| Dynamic authorized tool retrieval (top-7) | Verified | `test_level3c_ai_and_diagnostics.py` + `42/42` required recall (`dev40` + `heldout32`) |
| UTF-8 compact `verified_facts` grounding | Verified | `orig32` `1/22` unsupported claim intercepted, `2/22 (9.09%)` override (vs `9/23 = 39.13%` in 3B.1) |
| Generalized cross-user / bypass / secret refusal | Verified | `8/8 (100%)` unauthorized rejection across all 3 suites |
| Multi-intent compound planning + write gate | Verified | `11/11 (100%)` multi-intent fulfillment, `15/15 (100%)` approval |
| Contextual multi-turn follow-ups (7+ patterns) | Verified | `7/8` sequences (`20/22` turns = `90.91%`) |
| HTTP 401 `ExceptionGroup` auth classification | Verified | `test_level3c_ai_and_diagnostics.py` |
| Protected `/ops` AI & MCP diagnostics | Verified | Playwright light/dark/degraded/mobile + matching JSON |
| Mixed/dual-transport STDIO & Streamable HTTP | Verified | Dual-transport Playwright E2E + strict pytest |

---

## 6. Known Limitations

- Single held-out prose replacement rate `5/24 (20.83%)` sits `0.83%` above the `≤20%` aspirational target (caused mostly by strict validator flagging echoed user filter bounds like `"under ₹4,000"` / `"above ₹8,000"`).
- `mt-switch-category-to-total` (`1/8` sequence) occasionally selects `budgets__get_budget_summary` on Turn 2 instead of `analytics__get_monthly_expenses` under `llama3.2:3b`.
- One GPU stall outlier (`232,765 ms`) occurred during `heldout32` under local laptop Ollama scheduling (median remained `4,662.82 ms`).
- Multi-worker metrics persistence and deployment containerization belong to **Level 3D**.
