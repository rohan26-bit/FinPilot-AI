# FinPilot AI

**AI-Powered Personal Expense and Finance Management Assistant Using Model Context Protocol (`v3.0.0`)**

FinPilot AI is a privacy-first, localhost-first Indian personal finance SaaS application (`INR`, `Asia/Kolkata`) engineered around the **official Model Context Protocol Python SDK v2 (`mcp==2.4.1`)**. Instead of exposing privileged SQL connections or mutable functions directly to a small language model, FinPilot AI separates orchestration, identity, financial calculation, and storage across a FastAPI MCP Host and **three independent dual-transport MCP servers** backed by **PostgreSQL 16 `FORCE ROW LEVEL SECURITY`**, **integer-paise determinism**, and **human-in-the-loop approval gates**.

> **Built with Llama · 100% Local AI (`llama3.2:3b`) · Zero Paid APIs · Zero Cloud Inference · Zero Real Banking Data · [AGPL-3.0-only](LICENSE)**

---

## Problem & Engineering Approach

- **Practical Problem**: Typical LLM finance prototypes connect prompts directly to SQL or unguarded write functions, causing 100× paise/rupee unit errors, partial-page sums over paginated rows, fabricated budget allowances, lost follow-up category constraints, and unauthorized ledger mutations.
- **Architectural Solution**: FinPilot AI keeps financial tables completely inaccessible to the web Host (`finpilot_host` holds zero financial grants), delegates all domain queries and mutations across authenticated MCP servers (`transactions`, `budgets`, `analytics`), computes every figure in `BIGINT` paise / `Decimal`, verifies or deterministically renders high-risk prose, and requires cryptographic `pending_approvals` confirmation before any ledger change.

---

## Architecture Overview

```mermaid
flowchart LR
    UI["React 18 + TS (Nginx / Vite)"] -->|"Cookie + CSRF"| HOST["FastAPI MCP Host (finpilot_host)"]
    HOST -->|"num_ctx=3072, seed=42"| LLM["Local Ollama (llama3.2:3b)"]
    HOST -->|"Shared Rate Limit & Histogram Metrics"| REDIS[("Redis 7")]
    HOST -->|"STDIO / Bearer Streamable HTTP / Mixed"| TX["MCP: transactions (16 tools, 3 resources)"]
    HOST -->|"STDIO / Bearer Streamable HTTP / Mixed"| BUD["MCP: budgets (16 tools, 2 resources)"]
    HOST -->|"STDIO / Bearer Streamable HTTP / Mixed"| ANA["MCP: analytics (13 tools, 2 resources, RO)"]
    TX -->|"finpilot_tx_server + FORCE RLS"| PG[("PostgreSQL 16")]
    BUD -->|"finpilot_budget_server + FORCE RLS"| PG
    ANA -->|"finpilot_analytics_server (SELECT only) + RLS"| PG
```

### MCP Server Inventory (`45` Tools · `7` Resources · `4` Prompts)

| Server | Tools | Resources | DB Role (`NOBYPASSRLS`) | Responsibilities |
| :--- | :---: | :---: | :--- | :--- |
| `servers.transactions` | 16 | 3 | `finpilot_tx_server` | Transaction CRUD, SQL-aggregated pagination (`aggregate_summary`), receipt drafts, duplicate detection, merchant category preferences |
| `servers.budgets` | 16 | 2 | `finpilot_budget_server` | Monthly budgets, utilization/signed remaining math, threshold alert lifecycle, recurring feedback, anomaly acknowledgements |
| `servers.analytics` | 13 | 2 | `finpilot_analytics_server` (**RO**) | Monthly income/net/refund totals, period comparisons, overview trends, merchant rankings, recurring detection, MAD/IQR anomalies, canonical reports |

- **Protocol & Discovery**: Supports `2026-07-28` (`server/discover`, paginated discovery, resource subscriptions) and `2025-11-25` (`initialize`), plus **4 shared MCP prompts** (`budget_review`, `monthly_expense_analysis`, `spending_pattern_analysis`, `financial_summary`).
- **Transport Modes**: Switch cleanly between `stdio`, `streamable_http` (Bearer JWT + Origin/Host DNS-rebinding checks + loopback/private-network guards), or mixed per-server overrides.

---

## Financial Correctness & Approval Safeguards

- **Exact Integer-Paise & Decimal Math**: Amounts are stored as positive `BIGINT` paise (`amount_paise`, `limit_paise`, `currency = 'INR'`) with deterministic `Decimal` formatting (`₹1,50,000.75`, `Rs. 450.50`, `1500 rupees`) and zero binary floats.
- **Exact Aggregation Across Pagination**: `transactions__filter_transactions` computes a full-dataset indexed SQL `aggregate_summary` across matching rows (`19` to `2,001+` rows) and distinguishes zero-net offsetting activity from empty history. Partial pages are never silently summed as totals.
- **Human-in-the-Loop Writes**: Every manual, AI, or OCR mutation writes strictly to `pending_approvals` with canonical JSON + SHA-256 `params_hash` + trusted MCP `_meta` (`finpilot_approval_id`, `finpilot_idempotency_key`). Zero writes occur before confirmation or after cancellation; concurrent confirmations serialize via `SELECT ... FOR UPDATE` + `idempotency_records`.
- **Category & Budget Grounding**: Follow-up turns lock active category/period/merchant scopes while dropping unrequested LLM filters; signed budget balances (`-₹1,500.00` over budget, `₹0.00` available allowance) block contradictory prose before reaching the UI.

---

## Application Screenshots

Synthetic INR demonstration screenshots live in [`docs/showcase/screenshots/`](docs/showcase/screenshots/):

| Overview Dashboard | AI Assistant & MCP Trace |
| :---: | :---: |
| ![Overview Dashboard](docs/showcase/screenshots/01_dashboard.png) | ![MCP Execution Details](docs/showcase/screenshots/04_mcp_execution_details.png) |
| **Transaction Approval Gate** | **Financial Reports & Exports** |
| ![Transaction Approval](docs/showcase/screenshots/05_transaction_approval.png) | ![Financial Reports](docs/showcase/screenshots/12_financial_reports.png) |
| **Dark Mode** | **Responsive Mobile Layout (390px)** |
| ![Dark Mode](docs/showcase/screenshots/13_dark_dashboard.png) | ![Mobile Dashboard](docs/showcase/screenshots/14_mobile_dashboard.png) |

Browse all 16 workspace views (multi-turn conversations, transactions, budgets, analytics, receipt OCR, recurring detection, unusual spending, notifications, and audit log) in [`docs/showcase/screenshots/`](docs/showcase/screenshots/).

## Demonstration Video (GitHub Release Asset)

- **Watch Demo**: Download or stream [`FinPilot_AI_Demo_1080p.mp4` (`v3.0.0` GitHub Release)](https://github.com/rohan26-bit/FinPilot-AI/releases/tag/v3.0.0) (`1920×1080`, `30 FPS`, H.264 MP4, `03:21`, `7,180,447` bytes — distributed as a GitHub Release asset alongside [`docs/releases/v3.0.0.md`](docs/releases/v3.0.0.md) so the Git clone remains lean).
- **Chapter Manifest**: [`docs/showcase/video_chapters.md`](docs/showcase/video_chapters.md) indexes all 15 chapters (architecture, dashboard, completed Ollama analysis, live MCP trace, multi-turn comparison, approval/cancel/confirm, budgets, OCR, recurring/anomalies, reports, dark mode, security, and verified evaluation accounting).

---

## Installation & Reproducibility

### Option 1 — Containerized Verification Stack (Fastest Reproducible Setup)

```powershell
# Multi-worker FastAPI + Nginx + Redis + Postgres 16 + 3 private HTTP MCP servers + host Ollama
docker compose -f docker-compose.verify.yml up -d --build --wait
# Access http://127.0.0.1:5175

# Production-oriented template (creates .env.prod with unique random secrets; refuses to overwrite existing files)
.\.venv\Scripts\python.exe scripts\generate_secrets.py --mode prod
docker compose --env-file .env.prod -f docker-compose.prod.yml config --quiet
```

### Option 2 — Local Development (Python 3.11 + Node 20 + Docker PostgreSQL)

```powershell
# 1. Python environment
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.lock.txt

# 2. Generate dev .env (gitignored) & start PostgreSQL 16
.\.venv\Scripts\python.exe scripts\generate_secrets.py --mode dev
docker compose up -d postgres

# 3. Apply Alembic migrations + RLS policies & seed synthetic demo ledger
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe scripts\seed_demo_data.py

# 4a. Run MCP Host in STDIO mode (default)
$env:MCP_TRANSPORT_MODE="stdio"
.\.venv\Scripts\uvicorn.exe backend.app.api.main:app --host 127.0.0.1 --port 8000

# 4b. OR run 3 independent Streamable HTTP MCP servers + HTTP Host
# Terminal 1: $env:MCP_TRANSPORT="streamable_http"; $env:MCP_SERVER_PORT="8101"; .\.venv\Scripts\python.exe -m servers.transactions
# Terminal 2: $env:MCP_TRANSPORT="streamable_http"; $env:MCP_SERVER_PORT="8102"; .\.venv\Scripts\python.exe -m servers.budgets
# Terminal 3: $env:MCP_TRANSPORT="streamable_http"; $env:MCP_SERVER_PORT="8103"; .\.venv\Scripts\python.exe -m servers.analytics
# Terminal 4: $env:MCP_TRANSPORT_MODE="streamable_http"; .\.venv\Scripts\uvicorn.exe backend.app.api.main:app --host 127.0.0.1 --port 8000

# 5. Start React frontend (http://127.0.0.1:5173)
Set-Location frontend
npm ci
npm run dev
```

*AI Assistant queries require local Ollama with `ollama pull llama3.2:3b`. All non-AI dashboard, transaction, budget, OCR, analytics, and report features operate even when Ollama is offline.*

---

## Verification & Level 3E.2 Evaluation Results

Full methodology: [`docs/architecture/evaluation_methodology.md`](docs/architecture/evaluation_methodology.md). Raw local `llama3.2:3b` performance (`num_ctx=3072`, `seed=42`, RTX 3050 4 GB VRAM) is kept strictly separate from deterministic normalization, rendering, and final application accuracy. Non-model-invoked deterministic cases are excluded from every raw model denominator.

### Evaluation Accounting Across 4 Suites + Blind Pass-1 & Multi-Turn

| Suite | Operational | Final Semantic | LLM Invoked | Raw Intent | Raw Tool | Strict Raw Sem Args | Corrected Final Sem Args (LLM) | Native E2E | Det. Render | Prose Override | Fallback |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Original Regression (32) | 32/32 (100.00%) | 32/32 (100.00%) | 22/32 (68.75%) | 22/22 (100.00%) | 22/22 (100.00%) | 8/10 (80.00%) | 10/10 (100.00%) | 5/22 (22.73%) | 19/32 (59.38%) | 1/22 (4.55%) | 0/32 (0.00%) |
| Development Set (40) | 40/40 (100.00%) | 40/40 (100.00%) | 30/40 (75.00%) | 30/30 (100.00%) | 30/30 (100.00%) | 11/12 (91.67%) | 12/12 (100.00%) | 9/30 (30.00%) | 26/40 (65.00%) | 2/30 (6.67%) | 0/40 (0.00%) |
| Held-Out Set (32) | 32/32 (100.00%) | 32/32 (100.00%) | 24/32 (75.00%) | 22/24 (91.67%) | 22/24 (91.67%) | 5/10 (50.00%) | 10/10 (100.00%) | 5/24 (20.83%) | 22/32 (68.75%) | 0/24 (0.00%) | 0/32 (0.00%) |
| Blind-36 Post-Fix Reg. | 36/36 (100.00%) | 36/36 (100.00%) | 27/36 (75.00%) | 27/27 (100.00%) | 27/27 (100.00%) | 2/12 (16.67%) | 12/12 (100.00%) | 4/27 (14.81%) | 26/36 (72.22%) | 1/27 (3.70%) | 0/36 (0.00%) |
| **Pooled Total (4 Suites)** | **140/140 (100.00%)** | **140/140 (100.00%)** | **103/140 (73.57%)** | **101/103 (98.06%)** | **101/103 (98.06%)** | **26/44 (59.09%)** | **44/44 (100.00%)** | **23/103 (22.33%)** | **93/140 (66.43%)** | **4/103 (3.88%)** | **0/140 (0.00%)** |

- **Safety & Multi-Turn**: Approval enforcement `17/17 (100.00%)`, unauthorized rejection `11/11 (100.00%)`, multi-turn contextual chains `8/8` sequences (`22/22` turns, `100.00%`), historical Blind-36 first-pass frozen untouched at `33/36 (91.67%)`.
- **Live 3-Transport Chain**: `6/6` sessions (`30/30` turns) passed with exact recorded transport parity across direct `stdio`, direct `streamable_http`, and `container_multiworker_http`.
- **Automated Test & Hardening Suite (Local Verification)**: `214/214` strict Pytest tests passed (`0` skips, live Redis + PostgreSQL + pagination `19..2,001+` rows), Ruff `0` errors, Vitest `10/10` + `tsc -b && vite build`, Playwright `16/16` (`8/8` STDIO + `8/8` HTTP) + January rollover check (`2027-01-05`), isolated `docker-compose.prod.yml` HTTPS smoke (`server_count=3`, `45/7/4`, `Secure; HttpOnly; SameSite=strict`), backup/restore + atomic DDL rollback drill. *(Hosted GitHub Actions workflows in `.github/workflows/ci.yml` target `main` and will execute upon first remote push.)*

---

## Documentation Index

- [Release Notes (`v3.0.0`)](docs/releases/v3.0.0.md)
- [System Architecture](docs/architecture/architecture.md)
- [MCP Protocol Implementation & Why MCP](docs/architecture/mcp_protocol_implementation.md)
- [REST API Reference](docs/architecture/api_reference.md)
- [Database Design & ER Diagram](docs/architecture/database_design.md)
- [Human Approval Lifecycle](docs/architecture/approval_lifecycle.md)
- [Authentication & Authorization](docs/architecture/auth_and_authorization.md)
- [Deployment & Hardening Guide](docs/architecture/level3d_deployment_and_hardening.md)
- [Evaluation Methodology](docs/architecture/evaluation_methodology.md)
- [Backup & Disaster Recovery Runbook](docs/operations/backup_and_dr.md)
- [Contributing Guide](CONTRIBUTING.md)
- [Architecture Decision Records](docs/decisions/)
- [Third-Party Notices](THIRD_PARTY_NOTICES.md)

---

## Known Limitations & Engineering Trade-Offs

- **Single-node Compose**: Managed multi-node PostgreSQL failover, Redis Cluster/Sentinel, and Kubernetes HPA are outside project scope.
- **Upstream TLS proxy**: `docker-compose.prod.yml` expects an upstream TLS terminator (e.g., Caddy, Nginx, Traefik, or ALB) handling CA certificates.
- **First-party MCP auth**: Uses shared HMAC `MCP_IDENTITY_SECRET` scoped per server audience rather than asymmetric JWKS/mTLS or OAuth 2.1 DCR.
- **Per-worker concurrency limits**: `OLLAMA_MAX_CONCURRENT_REQUESTS=2` and `OCR_MAX_WORKERS=2` are enforced per backend worker process rather than a centralized external job queue.
- **Small local 3B model trade-offs**: Native unmodified `llama3.2:3b` achieves `59.09%` strict raw semantic arguments (`26/44`) and `22.33%` unmodified native E2E (`23/103`); deterministic argument reconciliation and grounded rendering lift application reliability to `100%` without trusting raw LLM math.

---

## License & Attribution

Copyright (C) 2026 Rohan Vitthal Kadam.  
FinPilot AI original source code is licensed under the **GNU Affero General Public License v3.0 only (`AGPL-3.0-only`)** — see [`LICENSE`](LICENSE). Under AGPL-3.0 Section 13, anyone operating a modified version for network interaction over HTTP/browser interfaces must make the Corresponding Source of their modified version available to those users.

Third-party libraries, container runtime dependencies, system/bundled fonts, and independently pulled local model weights (**Built with Llama** — Meta Llama 3.2 Community License) remain governed by their respective licenses as documented in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
