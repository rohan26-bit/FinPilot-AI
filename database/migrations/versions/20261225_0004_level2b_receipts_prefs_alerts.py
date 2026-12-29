# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Level 2B schema: receipts, merchant preferences, budget alerts, recurring & unusual feedback with RLS.

Revision ID: 20261225_0004
Revises: 20261225_0003
Create Date: 2026-12-25
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261225_0004"
down_revision: str | None = "20261225_0003"
branch_labels: tuple[str, ...] | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Allow 'receipt' as a verified transaction source
    op.drop_constraint("ck_transactions_source", "transactions", type_="check")
    op.create_check_constraint(
        "ck_transactions_source",
        "transactions",
        "source IN ('manual', 'assistant', 'seed', 'receipt')",
    )

    op.create_table(
        "receipt_drafts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("file_kind", sa.String(length=12), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
        sa.Column("merchant", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("normalized_merchant", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("occurred_on", sa.Date(), nullable=True),
        sa.Column("occurred_time", sa.String(length=16), nullable=True),
        sa.Column("amount_paise", sa.BigInteger(), nullable=True),
        sa.Column("currency", sa.String(length=12), nullable=False, server_default="INR"),
        sa.Column("tax_paise", sa.BigInteger(), nullable=True),
        sa.Column("invoice_id", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("suggested_category_slug", sa.String(length=48), nullable=False, server_default="other"),
        sa.Column("category_explanation", sa.String(length=240), nullable=False, server_default=""),
        sa.Column("extraction_method", sa.String(length=32), nullable=False, server_default="ocr_deterministic"),
        sa.Column("field_status_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("evidence_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("warnings_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("ocr_text_excerpt", sa.String(length=4000), nullable=False, server_default=""),
        sa.Column(
            "linked_transaction_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("transactions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("file_kind IN ('jpeg', 'png', 'webp', 'pdf')", name="ck_receipt_drafts_file_kind"),
        sa.CheckConstraint("page_count >= 1 AND page_count <= 3", name="ck_receipt_drafts_page_count"),
        sa.CheckConstraint("status IN ('draft', 'confirmed', 'cancelled', 'expired')", name="ck_receipt_drafts_status"),
        sa.CheckConstraint("amount_paise IS NULL OR amount_paise > 0", name="ck_receipt_drafts_positive_amount"),
        sa.CheckConstraint("tax_paise IS NULL OR tax_paise >= 0", name="ck_receipt_drafts_nonneg_tax"),
    )
    op.create_index("ix_receipt_drafts_user_id", "receipt_drafts", ["user_id"])
    op.create_index("ix_receipt_drafts_user_status", "receipt_drafts", ["user_id", "status", "created_at"])
    op.create_index("ix_receipt_drafts_user_hash", "receipt_drafts", ["user_id", "content_sha256"])
    op.create_index(
        "uq_receipt_drafts_user_confirmed_hash",
        "receipt_drafts",
        ["user_id", "content_sha256"],
        unique=True,
        postgresql_where=sa.text("status = 'confirmed'"),
    )

    op.create_table(
        "receipt_metadata",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "transaction_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("transactions.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "draft_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("receipt_drafts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("normalized_merchant", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("invoice_id", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("tax_paise", sa.BigInteger(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="INR"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("currency = 'INR'", name="ck_receipt_metadata_currency_inr"),
        sa.UniqueConstraint("user_id", "content_sha256", name="uq_receipt_metadata_user_hash"),
    )
    op.create_index("ix_receipt_metadata_user_id", "receipt_metadata", ["user_id"])
    op.create_index(
        "uq_receipt_metadata_user_merch_invoice",
        "receipt_metadata",
        ["user_id", "normalized_merchant", "invoice_id"],
        unique=True,
        postgresql_where=sa.text("invoice_id <> ''"),
    )

    op.create_table(
        "merchant_category_preferences",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("normalized_merchant", sa.String(length=160), nullable=False),
        sa.Column("display_merchant", sa.String(length=160), nullable=False),
        sa.Column(
            "category_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("categories.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("source", sa.String(length=24), nullable=False, server_default="user_confirmed"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("source IN ('user_confirmed', 'manual')", name="ck_merchant_cat_prefs_source"),
        sa.UniqueConstraint("user_id", "normalized_merchant", name="uq_merchant_cat_prefs_user_merchant"),
    )
    op.create_index("ix_merchant_category_preferences_user_id", "merchant_category_preferences", ["user_id"])

    op.create_table(
        "budget_alert_preferences",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "category_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("categories.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("warning_threshold_pct", sa.Integer(), nullable=False, server_default="80"),
        sa.Column("limit_threshold_pct", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("overrun_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "warning_threshold_pct >= 1 AND warning_threshold_pct < limit_threshold_pct",
            name="ck_budget_alert_prefs_warning_pct",
        ),
        sa.CheckConstraint(
            "limit_threshold_pct >= 50 AND limit_threshold_pct <= 150",
            name="ck_budget_alert_prefs_limit_pct",
        ),
        sa.UniqueConstraint("user_id", "category_id", name="uq_budget_alert_prefs_user_cat"),
    )
    op.create_index("ix_budget_alert_preferences_user_id", "budget_alert_preferences", ["user_id"])
    op.create_index(
        "uq_budget_alert_prefs_user_global",
        "budget_alert_preferences",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("category_id IS NULL"),
    )

    op.create_table(
        "budget_alerts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "budget_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("monthly_budgets.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "category_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("categories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("month", sa.String(length=7), nullable=False),
        sa.Column("threshold_type", sa.String(length=20), nullable=False),
        sa.Column("threshold_pct", sa.Integer(), nullable=False),
        sa.Column("cycle_epoch", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("utilization_pct", sa.String(length=16), nullable=False),
        sa.Column("limit_paise", sa.BigInteger(), nullable=False),
        sa.Column("spent_paise", sa.BigInteger(), nullable=False),
        sa.Column("message", sa.String(length=300), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("threshold_type IN ('warning', 'limit_reached', 'overrun')", name="ck_budget_alerts_threshold_type"),
        sa.CheckConstraint("status IN ('active', 'acknowledged', 'dismissed', 'resolved')", name="ck_budget_alerts_status"),
        sa.CheckConstraint("month ~ '^[0-9]{4}-[0-9]{2}$'", name="ck_budget_alerts_month_fmt"),
        sa.CheckConstraint("cycle_epoch >= 1", name="ck_budget_alerts_cycle_epoch"),
        sa.UniqueConstraint(
            "user_id",
            "month",
            "category_id",
            "threshold_type",
            "cycle_epoch",
            name="uq_budget_alerts_dedup",
        ),
    )
    op.create_index("ix_budget_alerts_user_id", "budget_alerts", ["user_id"])
    op.create_index("ix_budget_alerts_user_month_status", "budget_alerts", ["user_id", "month", "status", "is_read"])

    op.create_table(
        "recurring_feedback",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("candidate_key", sa.String(length=128), nullable=False),
        sa.Column("normalized_merchant", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("frequency", sa.String(length=24), nullable=False, server_default="monthly"),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("override_category_slug", sa.String(length=48), nullable=True),
        sa.Column("override_frequency", sa.String(length=24), nullable=True),
        sa.Column("notes", sa.String(length=240), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('confirmed', 'dismissed', 'corrected')", name="ck_recurring_feedback_status"),
        sa.UniqueConstraint("user_id", "candidate_key", name="uq_recurring_feedback_user_key"),
    )
    op.create_index("ix_recurring_feedback_user_id", "recurring_feedback", ["user_id"])

    op.create_table(
        "unusual_spending_acknowledgements",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("finding_key", sa.String(length=160), nullable=False),
        sa.Column("finding_type", sa.String(length=32), nullable=False, server_default="large_expense"),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("notes", sa.String(length=240), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('acknowledged', 'dismissed')", name="ck_unusual_ack_status"),
        sa.CheckConstraint(
            "finding_type IN ('large_expense', 'category_spike', 'recurring_price_change', 'potential_duplicate')",
            name="ck_unusual_ack_type",
        ),
        sa.UniqueConstraint("user_id", "finding_key", name="uq_unusual_ack_user_key"),
    )
    op.create_index("ix_unusual_spending_acknowledgements_user_id", "unusual_spending_acknowledgements", ["user_id"])

    # Enable FORCE ROW LEVEL SECURITY on all new user-owned tables
    new_tables = (
        "receipt_drafts",
        "receipt_metadata",
        "merchant_category_preferences",
        "budget_alert_preferences",
        "budget_alerts",
        "recurring_feedback",
        "unusual_spending_acknowledgements",
    )
    for table_name in new_tables:
        op.execute(f"REVOKE ALL ON {table_name} FROM PUBLIC;")
        op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY {table_name}_tenant_isolation ON {table_name}
            USING (user_id::text = NULLIF(current_setting('app.current_user_id', true), ''))
            WITH CHECK (user_id::text = NULLIF(current_setting('app.current_user_id', true), ''));
            """
        )

    host_user = os.environ.get("POSTGRES_HOST_USER", "finpilot_host")
    tx_user = os.environ.get("POSTGRES_TX_SERVER_USER", "finpilot_tx_server")
    budget_user = os.environ.get("POSTGRES_BUDGET_SERVER_USER", "finpilot_budget_server")
    analytics_user = os.environ.get("POSTGRES_ANALYTICS_SERVER_USER", "finpilot_analytics_server")

    # Host role: strictly NO access to receipt/preference/alert financial tables!
    # Host may manage user UI review state ONLY (recurring_feedback, unusual_spending_acknowledgements).
    op.execute(
        f"REVOKE ALL ON receipt_drafts, receipt_metadata, merchant_category_preferences, budget_alert_preferences, budget_alerts FROM {host_user};"
    )
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON recurring_feedback, unusual_spending_acknowledgements TO {host_user};"
    )

    # Transaction server: receipts + metadata + merchant category preferences
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON receipt_drafts, merchant_category_preferences TO {tx_user};"
    )
    op.execute(f"GRANT SELECT, INSERT ON receipt_metadata TO {tx_user};")

    # Budget server: budget alert preferences + alerts
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON budget_alert_preferences, budget_alerts TO {budget_user};"
    )

    # Analytics server: strictly READ-ONLY (adds SELECT on user review state only; ZERO writes anywhere!)
    op.execute(
        f"GRANT SELECT ON recurring_feedback, unusual_spending_acknowledgements TO {analytics_user};"
    )


def downgrade() -> None:
    for table_name in (
        "unusual_spending_acknowledgements",
        "recurring_feedback",
        "budget_alerts",
        "budget_alert_preferences",
        "merchant_category_preferences",
        "receipt_metadata",
        "receipt_drafts",
    ):
        op.drop_table(table_name)
    op.drop_constraint("ck_transactions_source", "transactions", type_="check")
    op.create_check_constraint(
        "ck_transactions_source",
        "transactions",
        "source IN ('manual', 'assistant', 'seed')",
    )
