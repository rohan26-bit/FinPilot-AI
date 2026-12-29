# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""SQLAlchemy 2.x ORM models split logically into identity/approval/feedback and financial schemas."""

from database.models.base import Base
from database.models.finance import (
    BudgetAlert,
    BudgetAlertPreference,
    Category,
    IdempotencyRecord,
    MerchantCategoryPreference,
    MonthlyBudget,
    ReceiptDraft,
    ReceiptMetadata,
    Transaction,
)
from database.models.identity import (
    AuditEvent,
    PendingApproval,
    RecurringFeedback,
    Session,
    UnusualSpendingAcknowledgement,
    User,
)

__all__ = [
    "AuditEvent",
    "Base",
    "BudgetAlert",
    "BudgetAlertPreference",
    "Category",
    "IdempotencyRecord",
    "MerchantCategoryPreference",
    "MonthlyBudget",
    "PendingApproval",
    "ReceiptDraft",
    "ReceiptMetadata",
    "RecurringFeedback",
    "Session",
    "Transaction",
    "UnusualSpendingAcknowledgement",
    "User",
]
