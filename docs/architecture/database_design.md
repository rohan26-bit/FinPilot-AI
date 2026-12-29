# FinPilot AI — Database Design & Entity-Relationship Diagram

FinPilot AI uses **PostgreSQL 16** managed via **SQLAlchemy 2.x** and **Alembic** (head revision `20261225_0005`). Every monetary amount is stored as exact **signed/positive integer paise (`BIGINT`)** alongside `currency = 'INR'` check constraints — never binary floating point.

## Entity-Relationship Diagram

```mermaid
erDiagram
    users ||--o{ sessions : "has"
    users ||--o{ pending_approvals : "requests"
    users ||--o{ audit_events : "generates"
    users ||--o{ categories : "owns custom"
    users ||--o{ transactions : "records"
    users ||--o{ monthly_budgets : "sets"
    users ||--o{ idempotency_records : "scopes"
    users ||--o{ recurring_feedback : "annotates"
    users ||--o{ unusual_spending_acknowledgements : "reviews"
    sessions ||--o{ pending_approvals : "binds"
    categories ||--o{ transactions : "classifies"
    categories ||--o{ monthly_budgets : "limits"
    transactions ||--o| transactions : "associated refund"
    pending_approvals ||--o| idempotency_records : "executes once"

    users {
        uuid id PK
        string email UK
        string full_name
        text password_hash
        string default_currency
        string timezone
        boolean is_active
        boolean is_synthetic_demo
        int version
    }
    sessions {
        uuid id PK
        uuid user_id FK
        string token_hash UK
        string csrf_secret
        datetime expires_at
        datetime revoked_at
    }
    categories {
        uuid id PK
        uuid user_id FK "NULL for system"
        string slug
        string name
        string kind "income|expense|both"
        boolean is_system
    }
    transactions {
        uuid id PK
        uuid user_id FK
        uuid category_id FK
        string tx_type "income|expense|refund"
        bigint amount_paise "CHECK > 0"
        string currency "CHECK = INR"
        date occurred_on
        timestamptz occurred_at
        string merchant
        string source "manual|assistant|seed|receipt"
        int version
    }
    monthly_budgets {
        uuid id PK
        uuid user_id FK
        uuid category_id FK
        string month "YYYY-MM"
        bigint limit_paise "CHECK > 0"
        string currency "CHECK = INR"
        int version
    }
    pending_approvals {
        uuid id PK
        uuid operation_id UK
        uuid user_id FK
        uuid session_id FK
        string server_name "transactions|budgets"
        string tool_name
        jsonb parameters_json
        string params_hash
        string status "pending|confirmed|cancelled|executed|expired|failed"
        datetime expires_at
        int version
    }
    idempotency_records {
        uuid id PK
        uuid user_id FK
        string idempotency_key
        uuid approval_id UK
        string params_hash
        jsonb response_json
    }
    audit_events {
        uuid id PK
        uuid user_id FK
        uuid session_id
        string actor_type
        string component
        string event_type
        string outcome
        jsonb details_json
        timestamptz created_at
    }
```

Additional Level 2B domain tables (also RLS-isolated and revoked from `finpilot_host`): `receipt_drafts`, `merchant_preferences`, `budget_alerts`, `budget_alert_preferences`, `recurring_feedback`, and `unusual_spending_acknowledgements`.

## Least-Privilege Database Roles (`NOBYPASSRLS`)

| Role | Owner / Used By | Access Scope |
| :--- | :--- | :--- |
| `finpilot_admin` | One-shot `migrate` service only | Schema DDL (`alembic upgrade head`); **forbidden** for runtime Host or MCP servers |
| `finpilot_host` | FastAPI Backend / MCP Host | Identity, `sessions`, `pending_approvals`, `audit_events` only — **zero grants** on all financial, receipt, alert, preference, feedback, and acknowledgement tables |
| `finpilot_tx_server` | `servers.transactions` | RLS-scoped read/write on `transactions`, `categories`, `receipt_drafts`, `merchant_preferences`, `idempotency_records`, `pending_approvals` consumption, `audit_events` insert |
| `finpilot_budget_server` | `servers.budgets` | RLS-scoped read/write on `monthly_budgets`, `budget_alerts`, `budget_alert_preferences`, `recurring_feedback`, `unusual_spending_acknowledgements`, `idempotency_records`, `pending_approvals` consumption |
| `finpilot_analytics_server` | `servers.analytics` | **Strictly `SELECT`-only** RLS-scoped read access |

## Row-Level Security & Pool Safety

Every MCP server transaction runs via `open_server_transaction(user_id)` in `servers/common/db.py`, executing:

```sql
SELECT set_config('app.current_user_id', :uid, true);
```

Because `is_local = true` (`SET LOCAL`), identity scoping is automatically cleared when the transaction commits or rolls back — preventing cross-user identity leakage across pooled SQLAlchemy connections. Missing identity fails closed (`0` rows visible).
