# ADR-003: Level 2B Receipt Intelligence, Analytics Engines, Budget Alerts & Least-Privilege Feedback Split

- **Status**: Accepted (Level 2B)
- **Date**: 2026-12-25
- **Branch**: `level-2-development`

## Context

Level 2B extends FinPilot AI with:
1. Local receipt/bill OCR & structured extraction (images + PDFs up to 8 MiB / 3 pages).
2. Explainable hybrid expense categorization with opt-in user merchant preferences.
3. Deterministic recurring expense & subscription detection with user feedback.
4. Robust statistical unusual spending detection (median/MAD & IQR) with acknowledgements.
5. Configurable budget alerts (80%/100%/overrun) with refund cycle reactivation.
6. Multi-turn context semantics fix & general capability-based multi-intent orchestration.

We must keep `finpilot_host` completely blocked from financial ledger, receipt, preference, and alert tables, AND keep `finpilot_analytics_server` strictly READ-ONLY across every table in PostgreSQL.

## Decisions

1. **CPU-Only Local OCR (`rapidocr-onnxruntime==1.4.4`, `onnxruntime==1.32.0`, `pypdfium2==5.16.0`, `Pillow==13.0.0`)**
   - Runs entirely on CPU (observed ~8 MiB VRAM idle on RTX 3050 Laptop GPU) so full 4 GB VRAM remains available for Ollama (`llama3.2:3b`).
   - File format validated strictly by magic bytes (JPEG/PNG/WebP/PDF); active content (SVG/HTML/XML) and encrypted/oversized files rejected.
   - Narrow `8 MiB` (+256 KiB multipart overhead) size limit applies strictly to `POST /api/receipts/upload`; all other API routes retain the `1 MiB` body limit.
   - Temporary files are written inside a private UUID directory and deleted unconditionally in `finally`. Original receipt bytes are never permanently stored.

2. **Receipt Trust Boundary & Prompt-Injection Defense**
   - OCR text is strictly untrusted data. Optional local LLM refinement runs extraction-only with ZERO tool access and strict JSON merge rules (cannot invent missing monetary amounts absent from OCR text).
   - No receipt upload can automatically create a transaction; `transactions.commit_receipt_transaction` requires explicit human approval bound to `draft_id` + `expected_version` + canonical parameters.
   - Duplicate prevention uses a user-scoped unique constraint on `content_sha256` (never disclosing whether another user uploaded the same file).

3. **Least-Privilege Database Role Separation**
   - `finpilot_tx_server`: owns CRUD on `transactions`, `receipt_drafts`, `merchant_category_preferences`, and append on `receipt_metadata`.
   - `finpilot_budget_server`: owns CRUD on `monthly_budgets`, `budget_alert_preferences`, `budget_alerts` (with `cycle_epoch` deduplication & refund reactivation), plus (amended in `20261225_0005`) `recurring_feedback` and `unusual_spending_acknowledgements`.
   - `finpilot_analytics_server`: **strictly `SELECT`-only** on `categories`, `transactions`, `monthly_budgets`, `recurring_feedback`, and `unusual_spending_acknowledgements`. Zero write privileges anywhere (`INSERT`, `UPDATE`, `DELETE`, `TRUNCATE` explicitly revoked).
   - `finpilot_host`: strictly manages identity, sessions, approvals, and audit (`users`, `sessions`, `pending_approvals`, `audit_events`). Revoked from ALL financial, receipt, preference, alert, recurring-feedback, and unusual-acknowledgement tables (`20261225_0005`).
   - All new user-owned tables enforce `ENABLE ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY` via `SET LOCAL app.current_user_id`.

4. **Stabilization Amendment — Controlled `num_ctx=3072` & Reconciliation**
   - Single-variable Ollama `num_ctx` benchmark (`llama3.2:3b`, `seed=42`, `temperature=0.0`, 32-case regression): `2048` averaged `2049.6` prompt tokens (right at truncation boundary, 2308 MiB VRAM), `3072` achieved `32/32` with headroom (`2049.9` avg prompt tokens, 2366 MiB / 4096 MiB VRAM), `4096` scored `31/32` (2332 MiB VRAM). Retained `OLLAMA_NUM_CTX=3072`.
   - Added transient-outage alert sync queue (`_pending_alert_syncs`) + `reconcile_pending_alerts` on `GET /api/alerts` and multi-month alert sync when `month=None`.

4. **MCP Inspector Streamable HTTP Bearer Limitation**
   - Checked `@modelcontextprotocol/inspector@2.20.0` (local cache `0.15.0`). Inspector Web UI supports Bearer auth manually in its Authentication panel; raw CLI `--header` injection varies across minor versions and `0.15.0` CLI rejects Bearer-protected servers with `401`.
   - We do NOT weaken authentication for Inspector convenience. Official Python MCP SDK v2.4.1 dual-transport tests remain the primary automated verification evidence.

5. **Honest Evaluation Accounting**
   - Previously tuned datasets (`dataset.json`, `level2a_unseen_dataset.json`, `unseen_paraphrases.json`) are labeled as **regression datasets**.
   - `level2b_frozen_dataset.json` was authored BEFORE Level 2B tuning and evaluated honestly as a frozen dataset with separated metrics: raw intent, raw tool, raw arg, uncorrected native tool exec, routing correction, arg correction, fallback, prose replacement, unmodified native E2E, final application accuracy, and multi-intent fulfillment.

## Consequences

- Every existing Level 1 tool (18 tools) and Level 2A Streamable HTTP contract remains intact while expanding to 38 dynamically discovered authorized MCP tools and 7 resources across 3 independent servers.
- Zero external cloud APIs, zero paid services, zero raw receipt retention, and strict tenant isolation verified in PostgreSQL and browser tests.
