# FinPilot AI — Human Approval Lifecycle

Every financial mutation (manual UI action, AI Assistant proposal, or Receipt OCR commit) **must** pass through an explicit human approval workflow before any financial table is modified.

## State Diagram

```mermaid
stateDiagram-v2
    [*] --> pending : Proposal created (0 financial writes)
    pending --> confirmed : User clicks Confirm & Execute (CSRF + session match)
    pending --> cancelled : User clicks Cancel (0 financial writes)
    pending --> expired : TTL elapsed (default 300s)
    confirmed --> executed : MCP server locks row FOR UPDATE + verifies hash/version + writes + idempotency + audit
    confirmed --> failed : Validation/stale-version/DB error (transaction rolled back)
    executed --> executed : Duplicate confirm replay returns cached idempotency response (0 extra writes)
```

## Integrity Guarantees

1. **Zero pre-approval writes**: Creating a proposal inserts only into `pending_approvals` (never `transactions` or `monthly_budgets`).
2. **Canonical parameter binding**: Parameters are normalized (integer paise / canonical INR strings, validated category slug, ISO IST date) and hashed with SHA-256 (`params_hash`). Any post-proposal tampering fails inside the MCP server with `APPROVAL_PARAM_MISMATCH`.
3. **Session & owner binding**: Confirming or cancelling requires matching `user_id`, active `session_id`, and valid `X-CSRF-Token`. Cross-user confirmation returns `404`.
4. **Optimistic concurrency & row locking**: Updates and deletes bind `target_record_id` + `target_version`; stale edits return `STALE_RECORD_VERSION`. Concurrent duplicate confirms serialize on `SELECT ... FROM pending_approvals WHERE id = :id FOR UPDATE` and `idempotency_records`, guaranteeing **strictly 1 financial mutation** (verified across 2 Uvicorn workers in `verify_level3d_container_stack.py`).
5. **Trusted metadata transport**: `finpilot_approval_id` and `finpilot_idempotency_key` travel exclusively in MCP request `_meta`, never as LLM-controllable tool parameters.
6. **Read-never-authorizes-write**: No tool output, prompt injection inside a receipt/merchant name, or prior chat turn can confirm a pending approval.
