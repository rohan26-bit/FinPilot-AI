# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Initial FinPilot AI schema, least-privilege grants, and RLS policies.

Revision ID: 20261224_0001
Revises:
Create Date: 2026-12-24
"""

from __future__ import annotations

import os
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261224_0001"
down_revision: str | None = None
branch_labels: tuple[str, ...] | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("default_currency", sa.String(length=3), nullable=False, server_default="INR"),
        sa.Column("timezone", sa.String(length=64), nullable=False, server_default="Asia/Kolkata"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_synthetic_demo", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("csrf_secret", sa.String(length=64), nullable=False),
        sa.Column("user_agent", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("ip_address", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"])
    op.create_index("ix_sessions_token_hash", "sessions", ["token_hash"], unique=True)
    op.create_index("ix_sessions_user_active", "sessions", ["user_id", "revoked_at", "expires_at"])

    op.create_table(
        "pending_approvals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("operation_id", postgresql.UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("server_name", sa.String(length=40), nullable=False),
        sa.Column("tool_name", sa.String(length=80), nullable=False),
        sa.Column("action_type", sa.String(length=80), nullable=False),
        sa.Column("summary", sa.String(length=500), nullable=False),
        sa.Column("parameters_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("params_hash", sa.String(length=64), nullable=False),
        sa.Column("target_record_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("target_version", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'cancelled', 'executed', 'expired')",
            name="ck_pending_approvals_status",
        ),
        sa.CheckConstraint(
            "server_name IN ('transactions', 'budgets')",
            name="ck_pending_approvals_server",
        ),
    )
    op.create_index("ix_pending_approvals_user_id", "pending_approvals", ["user_id"])
    op.create_index(
        "ix_pending_approvals_user_status", "pending_approvals", ["user_id", "status", "expires_at"]
    )

    op.create_table(
        "audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_type", sa.String(length=30), nullable=False),
        sa.Column("component", sa.String(length=60), nullable=False),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("resource_type", sa.String(length=60), nullable=True),
        sa.Column("resource_id", sa.String(length=80), nullable=True),
        sa.Column("outcome", sa.String(length=20), nullable=False),
        sa.Column("details_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "actor_type IN ('user', 'host', 'mcp_server', 'llm', 'system')",
            name="ck_audit_events_actor_type",
        ),
        sa.CheckConstraint(
            "outcome IN ('success', 'denied', 'error', 'cancelled')",
            name="ck_audit_events_outcome",
        ),
    )
    op.create_index("ix_audit_events_user_id", "audit_events", ["user_id"])
    op.create_index("ix_audit_events_event_type", "audit_events", ["event_type"])
    op.create_index("ix_audit_events_created_at", "audit_events", ["created_at"])

    op.create_table(
        "categories",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("slug", sa.String(length=48), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False, server_default="expense"),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('income', 'expense', 'both')", name="ck_categories_kind"),
        sa.UniqueConstraint("user_id", "slug", name="uq_categories_user_slug"),
    )
    op.create_index("ix_categories_user_id", "categories", ["user_id"])
    op.create_index(
        "uq_categories_system_slug",
        "categories",
        ["slug"],
        unique=True,
        postgresql_where=sa.text("user_id IS NULL"),
    )

    op.create_table(
        "transactions",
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
            sa.ForeignKey("categories.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("tx_type", sa.String(length=16), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="INR"),
        sa.Column("occurred_on", sa.Date(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("merchant", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("description", sa.String(length=500), nullable=False, server_default=""),
        sa.Column(
            "associated_transaction_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("transactions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("source", sa.String(length=24), nullable=False, server_default="manual"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("tx_type IN ('income', 'expense', 'refund')", name="ck_transactions_tx_type"),
        sa.CheckConstraint("amount_paise > 0", name="ck_transactions_positive_amount"),
        sa.CheckConstraint("currency = 'INR'", name="ck_transactions_currency_inr"),
        sa.CheckConstraint("source IN ('manual', 'assistant', 'seed')", name="ck_transactions_source"),
    )
    op.create_index("ix_transactions_user_date", "transactions", ["user_id", "occurred_on", "created_at"])
    op.create_index("ix_transactions_user_cat_date", "transactions", ["user_id", "category_id", "occurred_on"])
    op.create_index("ix_transactions_user_type_date", "transactions", ["user_id", "tx_type", "occurred_on"])

    op.create_table(
        "monthly_budgets",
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
            sa.ForeignKey("categories.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("month", sa.String(length=7), nullable=False),
        sa.Column("limit_paise", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="INR"),
        sa.Column("notes", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("limit_paise > 0", name="ck_monthly_budgets_positive_limit"),
        sa.CheckConstraint("currency = 'INR'", name="ck_monthly_budgets_currency_inr"),
        sa.CheckConstraint("month ~ '^[0-9]{4}-[0-9]{2}$'", name="ck_monthly_budgets_month_fmt"),
        sa.UniqueConstraint("user_id", "month", "category_id", name="uq_budgets_user_month_category"),
    )
    op.create_index("ix_monthly_budgets_user_month", "monthly_budgets", ["user_id", "month"])

    op.create_table(
        "idempotency_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("operation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "approval_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("pending_approvals.id", ondelete="RESTRICT"),
            nullable=False,
            unique=True,
        ),
        sa.Column("server_name", sa.String(length=40), nullable=False),
        sa.Column("tool_name", sa.String(length=80), nullable=False),
        sa.Column("params_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="completed"),
        sa.Column("response_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('completed', 'failed')", name="ck_idempotency_status"),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_idempotency_user_key"),
    )

    host_user = os.environ.get("POSTGRES_HOST_USER", "finpilot_host")
    server_user = os.environ.get("POSTGRES_SERVER_USER", "finpilot_server")

    # Ensure least-privilege roles exist even in test DBs where docker init ran on main DB only.
    host_pw = os.environ.get("POSTGRES_HOST_PASSWORD", "finpilot_host_dev_pass").replace("'", "''")
    server_pw = os.environ.get("POSTGRES_SERVER_PASSWORD", "finpilot_server_dev_pass").replace("'", "''")
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{host_user}') THEN
                CREATE ROLE {host_user} LOGIN PASSWORD '{host_pw}' NOBYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{server_user}') THEN
                CREATE ROLE {server_user} LOGIN PASSWORD '{server_pw}' NOBYPASSRLS NOSUPERUSER NOCREATEDB NOCREATEROLE;
            END IF;
        END
        $$;
        """
    )

    # Lock down public schema defaults first
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {host_user}, {server_user};")

    # Host role: strictly identity, sessions, pending approvals, audit events — NO financial tables!
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON users TO {host_user};")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON sessions TO {host_user};")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON pending_approvals TO {host_user};")
    op.execute(f"GRANT SELECT, INSERT ON audit_events TO {host_user};")
    op.execute(
        f"REVOKE ALL ON categories, transactions, monthly_budgets, idempotency_records FROM {host_user};"
    )

    # Server role: financial tables, approval execution, idempotency, audit, and narrow session verification columns ONLY
    op.execute(f"GRANT SELECT, INSERT ON categories TO {server_user};")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON transactions TO {server_user};")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON monthly_budgets TO {server_user};")
    op.execute(f"GRANT SELECT, UPDATE ON pending_approvals TO {server_user};")
    op.execute(f"GRANT SELECT, INSERT ON idempotency_records TO {server_user};")
    op.execute(f"GRANT INSERT ON audit_events TO {server_user};")
    op.execute(f"GRANT SELECT (id, user_id, expires_at, revoked_at) ON sessions TO {server_user};")
    op.execute(f"GRANT SELECT (id, is_active, timezone, default_currency) ON users TO {server_user};")

    # Row-Level Security (defense in depth, enforced even for table owner/non-superuser roles)
    for table_name in ("transactions", "monthly_budgets", "pending_approvals", "idempotency_records"):
        op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY {table_name}_tenant_isolation ON {table_name}
            USING (user_id::text = NULLIF(current_setting('app.current_user_id', true), ''))
            WITH CHECK (user_id::text = NULLIF(current_setting('app.current_user_id', true), ''));
            """
        )

    # Categories: visible if system category (user_id IS NULL) or owned by current user
    op.execute("ALTER TABLE categories ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE categories FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY categories_tenant_or_system ON categories
        USING (
            user_id IS NULL
            OR user_id::text = NULLIF(current_setting('app.current_user_id', true), '')
        )
        WITH CHECK (
            user_id::text = NULLIF(current_setting('app.current_user_id', true), '')
        );
        """
    )


def downgrade() -> None:
    op.drop_table("idempotency_records")
    op.drop_table("monthly_budgets")
    op.drop_table("transactions")
    op.drop_table("categories")
    op.drop_table("audit_events")
    op.drop_table("pending_approvals")
    op.drop_table("sessions")
    op.drop_table("users")
