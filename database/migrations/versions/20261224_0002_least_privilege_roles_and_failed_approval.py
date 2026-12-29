# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Separate per-server least-privilege PostgreSQL roles and add failed approval status.

Revision ID: 20261224_0002
Revises: 20261224_0001
Create Date: 2026-12-24
"""

from __future__ import annotations

import os
from alembic import op

revision: str = "20261224_0002"
down_revision: str | None = "20261224_0001"
branch_labels: tuple[str, ...] | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Allow 'failed' terminal status on pending_approvals when MCP execution fails cleanly
    op.drop_constraint("ck_pending_approvals_status", "pending_approvals", type_="check")
    op.create_check_constraint(
        "ck_pending_approvals_status",
        "pending_approvals",
        "status IN ('pending', 'confirmed', 'cancelled', 'executed', 'expired', 'failed')",
    )

    tx_user = os.environ.get("POSTGRES_TX_SERVER_USER", "finpilot_tx_server")
    tx_pw = os.environ.get("POSTGRES_TX_SERVER_PASSWORD", "finpilot_tx_dev_pass").replace("'", "''")

    budget_user = os.environ.get("POSTGRES_BUDGET_SERVER_USER", "finpilot_budget_server")
    budget_pw = os.environ.get("POSTGRES_BUDGET_SERVER_PASSWORD", "finpilot_budget_dev_pass").replace("'", "''")

    analytics_user = os.environ.get("POSTGRES_ANALYTICS_SERVER_USER", "finpilot_analytics_server")
    analytics_pw = os.environ.get("POSTGRES_ANALYTICS_SERVER_PASSWORD", "finpilot_analytics_dev_pass").replace("'", "''")

    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{tx_user}') THEN
                CREATE ROLE {tx_user} LOGIN PASSWORD '{tx_pw}' NOBYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{budget_user}') THEN
                CREATE ROLE {budget_user} LOGIN PASSWORD '{budget_pw}' NOBYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{analytics_user}') THEN
                CREATE ROLE {analytics_user} LOGIN PASSWORD '{analytics_pw}' NOBYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE;
            END IF;
        END
        $$;
        """
    )

    op.execute(f"GRANT USAGE ON SCHEMA public TO {tx_user}, {budget_user}, {analytics_user};")

    # 1. Transaction Server: read/write transactions, read categories, consume approvals, write idempotency/audit
    op.execute(f"GRANT SELECT ON categories TO {tx_user};")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON transactions TO {tx_user};")
    op.execute(f"GRANT SELECT, UPDATE ON pending_approvals TO {tx_user};")
    op.execute(f"GRANT SELECT, INSERT ON idempotency_records TO {tx_user};")
    op.execute(f"GRANT INSERT ON audit_events TO {tx_user};")
    op.execute(f"GRANT SELECT (id, user_id, expires_at, revoked_at) ON sessions TO {tx_user};")
    op.execute(f"GRANT SELECT (id, is_active, timezone, default_currency) ON users TO {tx_user};")

    # 2. Budget Server: read/write monthly_budgets, read-only transactions & categories, consume approvals, write idempotency/audit
    op.execute(f"GRANT SELECT ON categories, transactions TO {budget_user};")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON monthly_budgets TO {budget_user};")
    op.execute(f"GRANT SELECT, UPDATE ON pending_approvals TO {budget_user};")
    op.execute(f"GRANT SELECT, INSERT ON idempotency_records TO {budget_user};")
    op.execute(f"GRANT INSERT ON audit_events TO {budget_user};")
    op.execute(f"GRANT SELECT (id, user_id, expires_at, revoked_at) ON sessions TO {budget_user};")
    op.execute(f"GRANT SELECT (id, is_active, timezone, default_currency) ON users TO {budget_user};")

    # 3. Analytics Server: strictly READ-ONLY on financial tables; ZERO financial write privileges!
    op.execute(f"GRANT SELECT ON categories, transactions, monthly_budgets TO {analytics_user};")
    op.execute(f"GRANT SELECT (id, user_id, expires_at, revoked_at) ON sessions TO {analytics_user};")
    op.execute(f"GRANT SELECT (id, is_active, timezone, default_currency) ON users TO {analytics_user};")


def downgrade() -> None:
    op.drop_constraint("ck_pending_approvals_status", "pending_approvals", type_="check")
    op.create_check_constraint(
        "ck_pending_approvals_status",
        "pending_approvals",
        "status IN ('pending', 'confirmed', 'cancelled', 'executed', 'expired')",
    )
