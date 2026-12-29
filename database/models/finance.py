# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Financial ORM models (accessible ONLY to MCP servers via finpilot_server role, NEVER to Host)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database.models.base import Base, TimestampMixin, new_uuid, utc_now


class Category(Base, TimestampMixin):
    __tablename__ = "categories"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    slug: Mapped[str] = mapped_column(String(48), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="expense")
    is_system: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    __table_args__ = (
        CheckConstraint("kind IN ('income', 'expense', 'both')", name="ck_categories_kind"),
        UniqueConstraint("user_id", "slug", name="uq_categories_user_slug"),
        Index(
            "uq_categories_system_slug",
            "slug",
            unique=True,
            postgresql_where=(user_id.is_(None)),
        ),
    )


class Transaction(Base, TimestampMixin):
    __tablename__ = "transactions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False
    )
    tx_type: Mapped[str] = mapped_column(String(16), nullable=False)
    amount_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    occurred_on: Mapped[date] = mapped_column(Date, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    merchant: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    description: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    associated_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(24), default="manual", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    category: Mapped[Category] = relationship()

    __table_args__ = (
        CheckConstraint("tx_type IN ('income', 'expense', 'refund')", name="ck_transactions_tx_type"),
        CheckConstraint("amount_paise > 0", name="ck_transactions_positive_amount"),
        CheckConstraint("currency = 'INR'", name="ck_transactions_currency_inr"),
        CheckConstraint(
            "source IN ('manual', 'assistant', 'seed', 'receipt')", name="ck_transactions_source"
        ),
        Index("ix_transactions_user_date", "user_id", "occurred_on", "created_at"),
        Index("ix_transactions_user_cat_date", "user_id", "category_id", "occurred_on"),
        Index("ix_transactions_user_type_date", "user_id", "tx_type", "occurred_on"),
        Index("ix_transactions_user_amount_date", "user_id", "amount_paise", "occurred_on"),
    )


class MonthlyBudget(Base, TimestampMixin):
    __tablename__ = "monthly_budgets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False
    )
    month: Mapped[str] = mapped_column(String(7), nullable=False)
    limit_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    notes: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    category: Mapped[Category] = relationship()

    __table_args__ = (
        CheckConstraint("limit_paise > 0", name="ck_monthly_budgets_positive_limit"),
        CheckConstraint("currency = 'INR'", name="ck_monthly_budgets_currency_inr"),
        CheckConstraint("month ~ '^[0-9]{4}-[0-9]{2}$'", name="ck_monthly_budgets_month_fmt"),
        UniqueConstraint("user_id", "month", "category_id", name="uq_budgets_user_month_category"),
        Index("ix_monthly_budgets_user_month", "user_id", "month"),
    )


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    approval_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pending_approvals.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False,
    )
    server_name: Mapped[str] = mapped_column(String(40), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(80), nullable=False)
    params_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="completed")
    response_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    __table_args__ = (
        CheckConstraint("status IN ('completed', 'failed')", name="ck_idempotency_status"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_idempotency_user_key"),
    )


class ReceiptDraft(Base, TimestampMixin):
    __tablename__ = "receipt_drafts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    merchant: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    normalized_merchant: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    occurred_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    occurred_time: Mapped[str | None] = mapped_column(String(16), nullable=True)
    amount_paise: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    currency: Mapped[str] = mapped_column(String(12), default="INR", nullable=False)
    tax_paise: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    invoice_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    suggested_category_slug: Mapped[str] = mapped_column(String(48), default="other", nullable=False)
    category_explanation: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    extraction_method: Mapped[str] = mapped_column(String(32), default="ocr_deterministic", nullable=False)
    field_status_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    warnings_json: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    ocr_text_excerpt: Mapped[str] = mapped_column(String(4000), default="", nullable=False)
    linked_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    __table_args__ = (
        CheckConstraint("file_kind IN ('jpeg', 'png', 'webp', 'pdf')", name="ck_receipt_drafts_file_kind"),
        CheckConstraint("page_count >= 1 AND page_count <= 3", name="ck_receipt_drafts_page_count"),
        CheckConstraint(
            "status IN ('draft', 'confirmed', 'cancelled', 'expired')",
            name="ck_receipt_drafts_status",
        ),
        CheckConstraint(
            "amount_paise IS NULL OR amount_paise > 0",
            name="ck_receipt_drafts_positive_amount",
        ),
        CheckConstraint(
            "tax_paise IS NULL OR tax_paise >= 0",
            name="ck_receipt_drafts_nonneg_tax",
        ),
        Index("ix_receipt_drafts_user_status", "user_id", "status", "created_at"),
        Index("ix_receipt_drafts_user_hash", "user_id", "content_sha256"),
        Index(
            "uq_receipt_drafts_user_confirmed_hash",
            "user_id",
            "content_sha256",
            unique=True,
            postgresql_where=(status == "confirmed"),
        ),
    )


class ReceiptMetadata(Base):
    __tablename__ = "receipt_metadata"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("transactions.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("receipt_drafts.id", ondelete="SET NULL"), nullable=True
    )
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_merchant: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    invoice_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    tax_paise: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    __table_args__ = (
        CheckConstraint("currency = 'INR'", name="ck_receipt_metadata_currency_inr"),
        UniqueConstraint("user_id", "content_sha256", name="uq_receipt_metadata_user_hash"),
        Index(
            "uq_receipt_metadata_user_merch_invoice",
            "user_id",
            "normalized_merchant",
            "invoice_id",
            unique=True,
            postgresql_where=(invoice_id != ""),
        ),
    )


class MerchantCategoryPreference(Base, TimestampMixin):
    __tablename__ = "merchant_category_preferences"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    normalized_merchant: Mapped[str] = mapped_column(String(160), nullable=False)
    display_merchant: Mapped[str] = mapped_column(String(160), nullable=False)
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(24), default="user_confirmed", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    category: Mapped[Category] = relationship()

    __table_args__ = (
        CheckConstraint(
            "source IN ('user_confirmed', 'manual')",
            name="ck_merchant_cat_prefs_source",
        ),
        UniqueConstraint(
            "user_id", "normalized_merchant", name="uq_merchant_cat_prefs_user_merchant"
        ),
    )


class BudgetAlertPreference(Base, TimestampMixin):
    __tablename__ = "budget_alert_preferences"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("categories.id", ondelete="CASCADE"), nullable=True
    )
    warning_threshold_pct: Mapped[int] = mapped_column(Integer, default=80, nullable=False)
    limit_threshold_pct: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    overrun_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    category: Mapped[Category | None] = relationship()

    __table_args__ = (
        CheckConstraint(
            "warning_threshold_pct >= 1 AND warning_threshold_pct < limit_threshold_pct",
            name="ck_budget_alert_prefs_warning_pct",
        ),
        CheckConstraint(
            "limit_threshold_pct >= 50 AND limit_threshold_pct <= 150",
            name="ck_budget_alert_prefs_limit_pct",
        ),
        UniqueConstraint("user_id", "category_id", name="uq_budget_alert_prefs_user_cat"),
        Index(
            "uq_budget_alert_prefs_user_global",
            "user_id",
            unique=True,
            postgresql_where=(category_id.is_(None)),
        ),
    )


class BudgetAlert(Base, TimestampMixin):
    __tablename__ = "budget_alerts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    budget_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("monthly_budgets.id", ondelete="CASCADE"), nullable=True
    )
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("categories.id", ondelete="CASCADE"), nullable=False
    )
    month: Mapped[str] = mapped_column(String(7), nullable=False)
    threshold_type: Mapped[str] = mapped_column(String(20), nullable=False)
    threshold_pct: Mapped[int] = mapped_column(Integer, nullable=False)
    cycle_epoch: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    utilization_pct: Mapped[str] = mapped_column(String(16), nullable=False)
    limit_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    spent_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    category: Mapped[Category] = relationship()

    __table_args__ = (
        CheckConstraint(
            "threshold_type IN ('warning', 'limit_reached', 'overrun')",
            name="ck_budget_alerts_threshold_type",
        ),
        CheckConstraint(
            "status IN ('active', 'acknowledged', 'dismissed', 'resolved')",
            name="ck_budget_alerts_status",
        ),
        CheckConstraint("month ~ '^[0-9]{4}-[0-9]{2}$'", name="ck_budget_alerts_month_fmt"),
        CheckConstraint("cycle_epoch >= 1", name="ck_budget_alerts_cycle_epoch"),
        UniqueConstraint(
            "user_id",
            "month",
            "category_id",
            "threshold_type",
            "cycle_epoch",
            name="uq_budget_alerts_dedup",
        ),
        Index("ix_budget_alerts_user_month_status", "user_id", "month", "status", "is_read"),
    )
