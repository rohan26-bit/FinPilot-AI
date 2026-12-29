# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Deterministic budget alert threshold evaluation helper (Decimal + integer paise only)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from shared.finance.money import format_inr


@dataclass(slots=True, frozen=True)
class ThresholdEvaluation:
    threshold_type: str  # "warning" | "limit_reached" | "overrun"
    threshold_pct: int
    utilization_pct_str: str
    message: str


def evaluate_budget_thresholds(
    *,
    category_name: str,
    month: str,
    limit_paise: int,
    net_spent_paise: int,
    warning_threshold_pct: int = 80,
    limit_threshold_pct: int = 100,
    overrun_enabled: bool = True,
    enabled: bool = True,
) -> list[ThresholdEvaluation]:
    """Return every currently crossed budget alert threshold deterministically."""
    if not enabled or limit_paise <= 0:
        return []

    util_pct = (Decimal(net_spent_paise) * Decimal("100") / Decimal(limit_paise)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    util_str = f"{util_pct:.2f}"
    results: list[ThresholdEvaluation] = []

    if util_pct >= Decimal(warning_threshold_pct) and util_pct < Decimal(limit_threshold_pct):
        results.append(
            ThresholdEvaluation(
                threshold_type="warning",
                threshold_pct=warning_threshold_pct,
                utilization_pct_str=util_str,
                message=(
                    f"{category_name} ({month}) reached {util_str}% of your "
                    f"{format_inr(limit_paise)} budget (warning threshold {warning_threshold_pct}%)."
                ),
            )
        )
    if util_pct == Decimal(limit_threshold_pct):
        results.append(
            ThresholdEvaluation(
                threshold_type="limit_reached",
                threshold_pct=limit_threshold_pct,
                utilization_pct_str=util_str,
                message=(
                    f"{category_name} ({month}) reached {util_str}% of your "
                    f"{format_inr(limit_paise)} budget ({format_inr(net_spent_paise)} spent)."
                ),
            )
        )
    if util_pct > Decimal(limit_threshold_pct) and overrun_enabled:
        over_paise = net_spent_paise - limit_paise
        results.append(
            ThresholdEvaluation(
                threshold_type="overrun",
                threshold_pct=limit_threshold_pct,
                utilization_pct_str=util_str,
                message=(
                    f"{category_name} ({month}) exceeded its {format_inr(limit_paise)} budget by "
                    f"{format_inr(max(0, over_paise))} ({util_str}% used)."
                ),
            )
        )
    return results


def should_reactivate_cycle(
    *,
    existing_status: str | None,
    currently_crossed: bool,
) -> bool:
    """True when a prior alert was resolved (e.g. via refund drop) and is now re-crossed."""
    return existing_status == "resolved" and currently_crossed


def serialize_alert_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        **row,
        "limit_inr_formatted": format_inr(int(row["limit_paise"])),
        "spent_inr_formatted": format_inr(int(row["spent_paise"])),
    }
