# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Shared Pydantic v2 data contracts separating schemas from server business logic."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from shared.finance.money import MoneyValidationError, parse_inr_to_paise

TransactionType = Literal["income", "expense", "refund"]
BudgetHealthStatus = Literal["under_budget", "near_limit", "over_budget"]


class StrictContract(BaseModel):
    """Base model forbidding unexpected extra fields."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MoneyInputMixin(StrictContract):
    """Validates INR amount inputs without binary float rounding."""

    amount_inr: str | int = Field(
        ...,
        description="Positive INR amount as decimal string (up to 2 decimals) or integer rupees, e.g. '1500' or '249.50'.",
    )

    @field_validator("amount_inr", mode="before")
    @classmethod
    def _reject_float_and_validate(cls, value: Any) -> str | int:
        if isinstance(value, float):
            raise ValueError("Binary float values are not permitted for amount_inr; pass a string or integer.")
        if isinstance(value, bool):
            raise ValueError("Boolean values are not permitted for amount_inr.")
        try:
            parse_inr_to_paise(value)
        except MoneyValidationError as exc:
            raise ValueError(str(exc)) from exc
        return value


class TransactionDTO(StrictContract):
    id: str
    tx_type: TransactionType
    amount_paise: int
    amount_inr_formatted: str
    category_slug: str
    category_name: str
    occurred_on: date
    merchant: str
    description: str
    associated_transaction_id: str | None = None
    version: int
    created_at: datetime
    updated_at: datetime


class PaginatedTransactionsDTO(StrictContract):
    items: list[TransactionDTO]
    total_count: int
    page: int
    page_size: int
    total_pages: int


class BudgetDTO(StrictContract):
    id: str
    month: str
    category_slug: str
    category_name: str
    limit_paise: int
    limit_inr_formatted: str
    gross_spent_paise: int
    refund_paise: int
    net_spent_paise: int
    net_spent_inr_formatted: str
    remaining_paise: int
    remaining_inr_formatted: str
    utilization_pct: str
    status: BudgetHealthStatus
    version: int


class CategoryBreakdownDTO(StrictContract):
    category_slug: str
    category_name: str
    gross_expense_paise: int
    refund_paise: int
    net_expense_paise: int
    net_expense_inr_formatted: str
    share_pct: str | None
    transaction_count: int


class MonthlySummaryDTO(StrictContract):
    month: str
    total_income_paise: int
    total_income_inr_formatted: str
    gross_expense_paise: int
    gross_expense_inr_formatted: str
    total_refund_paise: int
    total_refund_inr_formatted: str
    net_expense_paise: int
    net_expense_inr_formatted: str
    net_balance_paise: int
    net_balance_inr_formatted: str
    savings_rate_pct: str | None
    transaction_count: int


class ToolCapabilityEntry(StrictContract):
    """Namespaced discovered tool metadata stored in the Host capability registry."""

    qualified_name: str
    server_name: str
    tool_name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None = None
    annotations: dict[str, Any] | None = None
    requires_approval: bool = False
    authorized: bool = True


class ProposedActionDTO(StrictContract):
    """Structured action proposed to the user for human approval."""

    approval_id: str
    operation_id: str
    server_name: str
    tool_name: str
    action_type: str
    summary: str
    parameters: dict[str, Any]
    target_record_id: str | None = None
    target_version: int | None = None
    status: Literal["pending", "confirmed", "cancelled", "executed", "expired", "failed"]
    expires_at: datetime
    created_at: datetime
