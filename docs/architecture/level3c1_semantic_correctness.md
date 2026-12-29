# FinPilot AI — Level 3C.1: Financial Semantic Correctness, Evaluation Integrity & AI Stabilization

- **Branch**: `level-3-development`
- **Base Commit (Level 3C)**: `3b86917828d4ca46988c5867957dbd6d39e98559`
- **Model**: Local Ollama `llama3.2:3b` (`num_ctx=3072`, `seed=42`, digest `sha256-dde5aa3fc5ffc17176b5e8bdc82f587b24b2678c6c66101bf7da77af9f7ccdff`)
- **MCP Surface Preserved**: 3 independent servers, 45 authorized tools, 7 resources, 4 prompts, STDIO + authenticated Streamable HTTP + mixed transport.

---

## 1. Semantic Validation & High-Risk Deterministic Rendering Pipeline

```mermaid
flowchart TD
    U["User Prompt (POST /api/assistant/chat)"] --> DL["Monotonic Request Deadline (45s default, remaining-budget propagation)"]
    DL --> SEC["Precheck Gate (cross-user, prompt injection, bypass, secrets, invalid INR)"]
    SEC -->|"Unsafe / Ambiguous"| REF["Refusal / Clarification (0 proposals, 0 writes, context untouched)"]
    SEC -->|"Safe"| CTX["Session-Isolated Follow-Up Resolver (guarded against standalone queries)"]
    CTX -->|"Not Follow-Up"| CEX["QueryConstraints Extractor (constraints.py)"]
    CEX --> PLAN["Multi-Intent Planner (concurrent reads, approval-gated writes)"]
    PLAN -->|"Single / Open"| RET["Dynamic Authorized Retriever (top-7, aggregate-total boost)"]
    RET --> LLM["Ollama llama3.2:3b (semaphore max=2, asyncio.wait_for deadline)"]
    LLM --> NORM["Semantic Call Reconciliation (inequality, merchant, tx_type, no 'null', month strip)"]
    NORM --> MCP["Authorized MCP Execution (STDIO / Streamable HTTP, multi-page pagination)"]
    MCP --> POST["Exact Post-Processing (paise bounds, tx_type, tie-broken sort, limit_n)"]
    POST --> RENDER{"High-Risk Statement?\n(budget / filter / gross-net-salary)"}
    RENDER -->|"Yes"| DET["Deterministic Verified-Fact Render (deterministic_render=True)"]
    RENDER -->|"No"| VAL["Strict Prose Validator (budget sign, gross/net, query thresholds)"]
    VAL -->|"Pass"| NAT["Native LLM Prose"]
    VAL -->|"Fail"| OVR["Deterministic Override (grounded_override=True)"]
```

---

## 2. Budget Semantic Facts & Sign Safety

Enriched `servers/budgets/server.py:_budget_dto_dict()` (additive, backwards-compatible):
- `gross_spent_inr_formatted`, `refund_inr_formatted`
- `signed_remaining_paise`, `signed_remaining_inr_formatted`
- `available_allowance_paise` (`max(0, remaining)`), `available_allowance_inr_formatted`
- `overspent_paise` (`max(0, -remaining)`), `overspent_inr_formatted`
- `is_at_exact_limit` (`remaining_paise == 0`)

When `remaining_paise < 0`, responses explicitly state overspent amount, negative remaining (`-₹X.XX`), and `₹0.00` available spending allowance. High-risk budget, exact filter/ranking, and gross/net/salary breakdowns render deterministically from verified MCP integers and report `deterministic_render=True` separately from `unmodified_native_e2e`.

---

## 3. Generalized Semantic Constraint Engine (`backend/app/llm/constraints.py`)

- Separates **strict** (`>`, `<`) vs **inclusive** (`>=`, `<=`) vs **exact** (`min=max`) vs **range** bounds.
- Strips reversed/conflicting bounds, string `"null"`/`"none"` values, unsolicited `category_slug` on merchant-only queries, unsolicited `tx_type='refund'` when `"including refunds"` is stated, unsolicited `tx_type='expense'` when all types are requested, and unsolicited `month` when no period is specified.
- Extracts clean merchant names (stopping before prepositions/dates/amount words) and enforces `tx_type='expense'` on `"N largest/smallest expenses"`.
- Multi-page pagination (up to 5 pages of 100 rows) + exact deterministic paise/tie-broken post-processing guarantees exact membership and ranking order.
- Echoed user thresholds are permitted during prose validation **only** when framed inside threshold context (`under`, `above`, `exceeding`, `limit`, etc.).

---

## 4. Deadline & Stall Remediation

- Previously, `ollama_timeout_seconds=60.0` applied independently to up to `4` sequential rounds (`4 × 60s = 240s`), permitting the `232,765 ms` `ho-net-spend-dec-para` outlier.
- Now `settings.assistant_request_timeout_seconds = 45.0` establishes one monotonic deadline propagated across MCP discovery, category fetch, Ollama (`timeout_override` + `asyncio.wait_for`), tool calls, pagination, and orchestration, bounded by a per-loop concurrency semaphore (`ollama_max_concurrent_requests = 2`).
- Expiry cancels pending work cleanly, records `finpilot_llm_requests_total{outcome="timeout"}`, returns `status="llm_timeout"` with `timeout_stage`/`deadline_ms`, executes zero post-timeout writes, and leaves session context untouched.

---

## 5. Evaluation Methodology & Fresh Blind Discipline

- Historical Level 3C JSONs and all 4 original datasets remain untouched.
- Independent hand-computed expectations frozen in `docs/verification/level3c1_dataset_hashes.json` before AI edits.
- [semantic_evaluator.py](../../tests/evaluation/semantic_evaluator.py) validates signed financial facts, contradictory prose, semantic arguments, exact result rows/ranking, multi-intent components, and marks missing expectations as `unassessable` (never auto-passed).
- Fresh blind suite ([level3c1_blind_dataset.json](../../tests/evaluation/level3c1_blind_dataset.json), 36 cases on Sept/Oct 2026 [level3c1_blind_fixtures.py](../../tests/evaluation/level3c1_blind_fixtures.py)) ran **once** after freezing the candidate implementation; pass-1 is archived untouched at `docs/verification/llm_level3c1_blind36_pass1_frozen.json`.
- Two genuine general bugs discovered by blind pass-1 (`is_how_much_remaining` firing on standalone sentences with explicit category/budget; `check_budget_status` omitting `category_slug` when explicitly named) plus one evaluator decimal-split regex bug (`3. Healthcare: ₹8,000.01`) were fixed strictly as **post-blind-evaluation development** without overwriting the frozen pass-1 score.