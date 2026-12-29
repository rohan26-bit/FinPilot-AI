# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Move recurring_feedback and unusual_spending_acknowledgements strictly behind MCP (finpilot_budget_server).

Revokes direct access from finpilot_host so Host touches ONLY identity, sessions,
approvals, and audit events. Keeps finpilot_analytics_server strictly read-only.

Revision ID: 20261225_0005
Revises: 20261225_0004
Create Date: 2026-12-25
"""

from __future__ import annotations

import os

from alembic import op

revision: str = "20261225_0005"
down_revision: str | None = "20261225_0004"
branch_labels: tuple[str, ...] | None = None
depends_on: str | None = None


def upgrade() -> None:
    host_user = os.environ.get("POSTGRES_HOST_USER", "finpilot_host")
    budget_user = os.environ.get("POSTGRES_BUDGET_SERVER_USER", "finpilot_budget_server")
    analytics_user = os.environ.get("POSTGRES_ANALYTICS_SERVER_USER", "finpilot_analytics_server")

    # Revoke direct feedback table access from Host
    op.execute(
        f"REVOKE ALL ON recurring_feedback, unusual_spending_acknowledgements FROM {host_user};"
    )
    # Grant user feedback persistence to the authorized Budgets MCP Server (already manages alert prefs/acks)
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON recurring_feedback, unusual_spending_acknowledgements TO {budget_user};"
    )
    # Explicitly confirm Analytics Server remains strictly SELECT-only
    op.execute(
        f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON recurring_feedback, unusual_spending_acknowledgements FROM {analytics_user};"
    )
    op.execute(
        f"GRANT SELECT ON recurring_feedback, unusual_spending_acknowledgements TO {analytics_user};"
    )


def downgrade() -> None:
    host_user = os.environ.get("POSTGRES_HOST_USER", "finpilot_host")
    budget_user = os.environ.get("POSTGRES_BUDGET_SERVER_USER", "finpilot_budget_server")
    op.execute(
        f"REVOKE ALL ON recurring_feedback, unusual_spending_acknowledgements FROM {budget_user};"
    )
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON recurring_feedback, unusual_spending_acknowledgements TO {host_user};"
    )
