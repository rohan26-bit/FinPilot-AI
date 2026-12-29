# FinPilot AI — REST API Reference

All endpoints bind to loopback/private networks by default. Mutating (`POST`) endpoints require an authenticated `HttpOnly` session cookie **and** matching `X-CSRF-Token` header (except `/api/auth/register` and `/api/auth/login`, which enforce `Origin` validation and Redis-backed rate limits). All financial mutations return a `pending_approvals` proposal — zero financial writes occur until confirmed via `/api/approvals/{approval_id}/confirm`.

## Authentication & Sessions (`/api/auth`, `/api`)
| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/auth/register` | Public + Origin | Register user, create session cookie & CSRF token (`201`) |
| `POST` | `/api/auth/login` | Public + Origin | Authenticate with Argon2id, create session cookie (`200`) |
| `POST` | `/api/auth/logout` | Cookie + CSRF | Revoke session & delete Redis conversation context |
| `GET` | `/api/auth/me` | Cookie | Current authenticated user profile |
| `GET` | `/api/auth/session` | Cookie | Session validity metadata & CSRF token |
| `GET` | `/api/auth/sessions` | Cookie | List active/recent user sessions |
| `POST` | `/api/auth/sessions/revoke-others` | Cookie + CSRF | Revoke all other active sessions |
| `POST` | `/api/auth/change-password` | Cookie + CSRF | Change password & revoke existing sessions |
| `GET` | `/api/activity` | Cookie | Sanitized user audit & approval history |

## Core Financial Workspace (`/api`)
| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/categories` | Cookie | System & user categories (via `transactions` MCP) |
| `GET` | `/api/dashboard` | Cookie | Aggregated overview metrics, trends, budgets, recent txs, alerts & unusual count |
| `GET` | `/api/transactions` | Cookie | Paginated & filtered transactions (category, merchant, date, amount, sort) |
| `POST` | `/api/transactions/propose` | Cookie + CSRF | Propose new transaction (requires approval) |
| `POST` | `/api/transactions/{tx_id}/propose-update` | Cookie + CSRF | Propose optimistic-versioned update |
| `POST` | `/api/transactions/{tx_id}/propose-categorize` | Cookie + CSRF | Propose recategorization |
| `POST` | `/api/transactions/{tx_id}/propose-delete` | Cookie + CSRF | Propose versioned deletion |
| `GET` | `/api/budgets` | Cookie | Monthly budgets, utilization & unbudgeted spending |
| `POST` | `/api/budgets/propose` | Cookie + CSRF | Propose new monthly category budget |
| `POST` | `/api/budgets/{budget_id}/propose-update` | Cookie + CSRF | Propose budget limit/notes update |

## Approvals (`/api/approvals`)
| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/approvals` | Cookie | List user's approval requests |
| `POST` | `/api/approvals/{approval_id}/confirm` | Cookie + CSRF | Confirm & execute via MCP server (`FOR UPDATE` + idempotency) |
| `POST` | `/api/approvals/{approval_id}/cancel` | Cookie + CSRF | Cancel pending request (0 financial writes) |

## AI Assistant & MCP Discovery (`/api/assistant`)
| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/assistant/chat` | Cookie + CSRF | Run MCP-grounded local Ollama assistant (returns answer or approval proposal) |
| `GET` | `/api/assistant/history` | Cookie | Session-scoped conversation history |
| `GET` | `/api/assistant/capabilities` | Cookie | Live MCP discovery summary (45 tools, 7 resources, 4 prompts) & Ollama health |

## Analytics & Canonical Reporting (`/api/analytics`, `/api/reports`)
| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/analytics/overview` | Cookie | Lifetime balance, backed months & multi-month trends |
| `GET` | `/api/analytics/daily` | Cookie | Daily income, gross, refund & net series |
| `GET` | `/api/analytics/merchants` | Cookie | Merchant net spend rankings |
| `GET` | `/api/analytics/report` | Cookie | Monthly financial summary |
| `GET` | `/api/analytics/compare` | Cookie | Period-over-period expense comparison |
| `GET` | `/api/analytics/anomalies` | Cookie | Robust median/MAD + IQR unusual spending review |
| `GET` | `/api/analytics/recurring` | Cookie | Recurring expense candidates |
| `GET` | `/api/analytics/subscriptions` | Cookie | Estimated recurring subscriptions |
| `GET` | `/api/analytics/upcoming` | Cookie | Estimated upcoming recurring payments |
| `GET` | `/api/analytics/trends` | Cookie | Multi-month category trends |
| `POST` | `/api/analytics/recurring/feedback` | Cookie + CSRF | Confirm/dismiss/correct recurring candidate |
| `GET` | `/api/analytics/unusual` | Cookie | Detailed unusual spending findings |
| `POST` | `/api/analytics/unusual/acknowledge` | Cookie + CSRF | Acknowledge or dismiss finding |
| `GET` | `/api/reports/canonical` | Cookie | Canonical monthly report JSON snapshot |
| `GET` | `/api/reports/export/pdf` | Cookie | Download A4 multi-page PDF report (`reportlab`) |
| `GET` | `/api/reports/export/xlsx` | Cookie | Download 7-sheet Excel `.xlsx` workbook (`openpyxl`) |

## Receipts, Categorization & Alerts (`/api`)
| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/receipts/upload` | Cookie + CSRF | Upload receipt (`<=8 MiB`) for local CPU OCR (`rapidocr-onnxruntime`) |
| `GET` | `/api/receipts/drafts` | Cookie | List user receipt drafts |
| `GET` | `/api/receipts/drafts/{draft_id}` | Cookie | Read receipt draft |
| `POST` | `/api/receipts/drafts/{draft_id}` | Cookie + CSRF | Update extracted receipt fields |
| `POST` | `/api/receipts/drafts/{draft_id}/cancel` | Cookie + CSRF | Delete/cancel draft |
| `POST` | `/api/receipts/drafts/{draft_id}/propose` | Cookie + CSRF | Duplicate-check & create transaction approval proposal |
| `POST` | `/api/categories/suggest` | Cookie + CSRF | Hybrid deterministic/preference category suggestion |
| `GET` / `POST` | `/api/preferences/merchants` | Cookie (+CSRF) | Read/save merchant category preferences |
| `GET` | `/api/alerts` | Cookie | List budget threshold/overrun alerts |
| `GET` / `POST` | `/api/alerts/preferences` | Cookie (+CSRF) | Read/save alert threshold preferences |
| `POST` | `/api/alerts/{alert_id}/acknowledge` | Cookie + CSRF | Acknowledge alert |
| `POST` | `/api/alerts/{alert_id}/dismiss` | Cookie + CSRF | Dismiss alert |

## Health & Operational Diagnostics
| Method | Path | Access | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/health/live` | Public minimal | Fast process liveness probe |
| `GET` | `/api/health/ready` | Public minimal | Readiness probe (`503` when PostgreSQL down; `degraded` when Redis/Ollama/MCP down; reports Ollama `status`) |
| `GET` | `/api/ops/status` | Blocked at edge (`403`); loopback/private + `X-Ops-Token` | Detailed dependency, worker hash & MCP capability status |
| `GET` | `/api/ops/metrics` | Blocked at edge (`403`); loopback/private + `X-Ops-Token` | Bounded JSON metrics snapshot (`redis_shared_multi_worker` when Redis enabled) |
| `GET` | `/api/ops/metrics/prometheus` | Blocked at edge (`403`); loopback/private + `X-Ops-Token` | Prometheus `0.0.4` text exposition |
