# Contributing to FinPilot AI

Thank you for your interest in FinPilot AI! All contributions to original source code are submitted under **`AGPL-3.0-only`** (`Copyright (C) 2026 Rohan Vitthal Kadam` / contributor copyright retained per Git history; see `LICENSE`). Please keep the following engineering invariants intact when contributing:

## Core Architectural Invariants
1. **MCP Isolation**: Never grant `finpilot_host` access to financial, receipt, alert, preference, or feedback tables. Every financial read/write must traverse an authenticated MCP server.
2. **Exact Monetary Arithmetic**: Store monetary amounts exclusively as integer paise (`BIGINT`) and perform arithmetic with `Decimal` or integers — never binary floats.
3. **Human Approval Boundary**: Every financial mutation must create a `pending_approvals` record and execute strictly after explicit user confirmation via trusted MCP `_meta`.
4. **Local-First & Zero Paid APIs**: Keep inference, OCR, PDF/Excel generation, and font hosting 100% local.
5. **No Real Financial Data**: Use synthetic fixtures only; never commit `.env`, credentials, dumps, or private receipts.

## Local Setup & Checks

```powershell
# Python environment (3.11+)
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.lock.txt

# Generate local secrets and start isolated DB
.\.venv\Scripts\python.exe scripts\generate_secrets.py
docker compose up -d postgres
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe scripts\seed_demo_data.py

# Lint & tests (against isolated finpilot_test; matches CI without requiring Ollama)
.\.venv\Scripts\ruff.exe check backend servers shared database tests scripts
$env:FINPILOT_TEST_MODE="1"
$env:FINPILOT_EXPECTED_DB="finpilot_test"
$env:FINPILOT_STRICT_VERIFICATION="1"
$env:FINPILOT_SYNTHETIC_CLOCK="2026-12-27"
.\.venv\Scripts\python.exe -m pytest -m "not evaluation" -ra --strict-markers

# Optional: full evaluation suite when local Ollama (llama3.2:3b) is running
# .\.venv\Scripts\python.exe -m pytest -ra --strict-markers

# Frontend checks
Set-Location frontend
npm ci
npm test -- --run
npm run build
```

## Pull Request Checklist
- All Ruff, Pytest (no unexpected skips), Vitest, TypeScript, and Vite build checks pass.
- Compose configs (`dev`, `verify`, `prod`) pass `docker compose -f <file> config --quiet`.
- New monetary/budget/temporal logic includes negative regression tests proving invalid claims are rejected.
- No secrets, local paths, `.env` files, or private artifacts are staged.
- New original backend/server/database/frontend source files carry `# SPDX-License-Identifier: AGPL-3.0-only` (or `// SPDX-License-Identifier: AGPL-3.0-only`).
