# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Add composite index on transactions(user_id, amount_paise, occurred_on) for advanced filtering and sorting.

Revision ID: 20261225_0003
Revises: 20261224_0002
Create Date: 2026-12-25
"""

from __future__ import annotations

from alembic import op

revision: str = "20261225_0003"
down_revision: str | None = "20261224_0002"
branch_labels: tuple[str, ...] | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_index(
        "ix_transactions_user_amount_date",
        "transactions",
        ["user_id", "amount_paise", "occurred_on"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_transactions_user_amount_date", table_name="transactions")
