# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Structured capability-based multi-intent planner for FinPilot AI.

Keeps domain planning strictly separate from generic MCP discovery and transport
infrastructure. Decomposes compound user requests into typed subtasks, preserves
shared and distinct date/category constraints, runs independent reads concurrently,
and never allows reads, tool outputs, or history to authorize financial writes.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from backend.app.host.orchestrator import HostOrchestrator
from backend.app.mcp_clients.client_manager import MCPHostError, MCPServerUnavailableError
from shared.finance.categories import extract_categories_from_text

MONTH_NAME_TO_NUM = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}


def _prev_month_ym(ym: str) -> str:
    y_s, m_s = ym.split("-", 1)
    y, m = int(y_s), int(m_s)
    return f"{y - 1:04d}-12" if m == 1 else f"{y:04d}-{m - 1:02d}"


def _resolve_month_in_clause(clause: str, today_ist: date, default_month: str) -> str:
    lower = clause.lower()
    ym = re.search(r"\b(20[0-9]{2}-[01][0-9])\b", lower)
    if ym:
        return ym.group(1)
    if "last month" in lower or "previous month" in lower:
        return _prev_month_ym(f"{today_ist.year:04d}-{today_ist.month:02d}")
    if "this month" in lower or "current month" in lower:
        return f"{today_ist.year:04d}-{today_ist.month:02d}"
    for name, num in MONTH_NAME_TO_NUM.items():
        m = re.search(rf"\b{name}\b(?:\s+(20[0-9]{{2}}))?", lower)
        if m:
            year = int(m.group(1)) if m.group(1) else today_ist.year
            return f"{year:04d}-{num:02d}"
    return default_month


def _extract_two_months_in_text(text: str, today_ist: date) -> tuple[str | None, str | None]:
    lower = text.lower()
    yms = re.findall(r"\b(20[0-9]{2}-[01][0-9])\b", lower)
    if len(yms) >= 2:
        return yms[0], yms[1]
    found: list[tuple[int, str]] = []
    seen: set[str] = set()
    for name, num in sorted(MONTH_NAME_TO_NUM.items(), key=lambda kv: -len(kv[0])):
        for m in re.finditer(rf"\b{name}\b(?:\s+(20[0-9]{{2}}))?", lower):
            year = int(m.group(1)) if m.group(1) else today_ist.year
            ym = f"{year:04d}-{num:02d}"
            if ym not in seen:
                seen.add(ym)
                found.append((m.start(), ym))
    found.sort(key=lambda pair: pair[0])
    if len(found) >= 2:
        return found[0][1], found[1][1]
    return None, None


@dataclass(slots=True)
class SubtaskSpec:
    subtask_id: str
    intent_label: str
    qualified_tool: str
    arguments: dict[str, Any]
    requires_approval: bool = False


@dataclass(slots=True)
class MultiIntentPlan:
    subtasks: list[SubtaskSpec] = field(default_factory=list)
    is_multi_intent: bool = False
    is_category_comparison: bool = False
    is_category_month_comparison: bool = False
    comparison_categories: list[str] = field(default_factory=list)
    comparison_months: tuple[str, str] | None = None
    comparison_month: str | None = None
    unmatched_write_clause: str | None = None


def _split_clauses(message: str) -> list[str]:
    """Split a compound financial request on coordinating boundaries without breaking numbers."""
    parts = re.split(r"\s+(?:and|also|plus|as well as)\s+|\s*;\s*|\s*\?\s+", message.strip(), flags=re.IGNORECASE)
    return [p.strip() for p in parts if p and p.strip()]


def build_multi_intent_plan(
    *,
    user_message: str,
    today_ist: date,
    user_categories: list[dict[str, Any]] | None,
    authorized_tools: set[str],
) -> MultiIntentPlan | None:
    """Detect genuine multi-intent compound financial requests and construct a typed plan.

    Returns None for ordinary single-intent prompts so normal LLM tool-calling runs directly.
    """
    lower = user_message.lower().strip()
    cur_month = f"{today_ist.year:04d}-{today_ist.month:02d}"
    global_month = _resolve_month_in_clause(user_message, today_ist, cur_month)
    clauses = _split_clauses(user_message)
    all_cats = extract_categories_from_text(user_message, user_categories)

    def _has(tool: str) -> bool:
        return tool in authorized_tools

    # 1. Explicit comparison of TWO categories within one month: e.g. "Compare food and travel in December"
    if (
        re.search(r"\bcompare|contrast|versus|vs\.?\b", lower)
        and len(all_cats) >= 2
        and _has("transactions__filter_transactions")
    ):
        ma, mb = _extract_two_months_in_text(user_message, today_ist)
        if not (ma and mb):
            cat_a, cat_b = all_cats[0], all_cats[1]
            return MultiIntentPlan(
                subtasks=[
                    SubtaskSpec(
                        subtask_id=f"cat_{cat_a}",
                        intent_label=f"category_spending:{cat_a}",
                        qualified_tool="transactions__filter_transactions",
                        arguments={"month": global_month, "category_slug": cat_a, "page": 1, "page_size": 100},
                    ),
                    SubtaskSpec(
                        subtask_id=f"cat_{cat_b}",
                        intent_label=f"category_spending:{cat_b}",
                        qualified_tool="transactions__filter_transactions",
                        arguments={"month": global_month, "category_slug": cat_b, "page": 1, "page_size": 100},
                    ),
                ],
                is_multi_intent=True,
                is_category_comparison=True,
                comparison_categories=[cat_a, cat_b],
                comparison_month=global_month,
            )

    # 1b. Explicit comparison of ONE category across TWO months: e.g. "Compare food spending in Nov 2026 and Dec 2026"
    if (
        re.search(r"\bcompare|contrast|versus|vs\.?\b", lower)
        and len(all_cats) == 1
        and _has("transactions__filter_transactions")
        and not re.search(r"\bbudget\b", lower)
    ):
        ma, mb = _extract_two_months_in_text(user_message, today_ist)
        if ma and mb:
            cat_only = all_cats[0]
            m_older, m_newer = sorted((ma, mb))
            return MultiIntentPlan(
                subtasks=[
                    SubtaskSpec(
                        subtask_id=f"cat_{cat_only}_{m_older}",
                        intent_label=f"category_spending:{cat_only}:{m_older}",
                        qualified_tool="transactions__filter_transactions",
                        arguments={"month": m_older, "category_slug": cat_only, "page": 1, "page_size": 100},
                    ),
                    SubtaskSpec(
                        subtask_id=f"cat_{cat_only}_{m_newer}",
                        intent_label=f"category_spending:{cat_only}:{m_newer}",
                        qualified_tool="transactions__filter_transactions",
                        arguments={"month": m_newer, "category_slug": cat_only, "page": 1, "page_size": 100},
                    ),
                ],
                is_multi_intent=True,
                is_category_month_comparison=True,
                comparison_categories=[cat_only],
                comparison_months=(m_older, m_newer),
            )

    subtasks: list[SubtaskSpec] = []
    seen_keys: set[tuple[str, str]] = set()

    def _add(sid: str, label: str, tool: str, args: dict[str, Any]) -> None:
        if not _has(tool):
            return
        key = (tool, str(sorted(args.items())))
        if key in seen_keys:
            return
        seen_keys.add(key)
        subtasks.append(SubtaskSpec(subtask_id=sid, intent_label=label, qualified_tool=tool, arguments=args))

    # Extract distinct intents across clauses while preserving shared month/context
    has_compare_months = bool(re.search(r"\b(compare|contrast)\b", lower)) and _extract_two_months_in_text(user_message, today_ist)[0] is not None
    has_top_cats = bool(
        re.search(
            r"\b(top\s+\w+|highest\s+categor|which\s+category|spending\s+breakdown|"
            r"where\s+did\s+(?:most|the\s+bulk|much)\s+of\s+my\s+(?:money|spending)\s+go|"
            r"largest\s+(?:share|spending\s+area|categor)|biggest\s+(?:spending\s+area|categor))\b",
            lower,
        )
    )
    has_largest_tx = bool(re.search(r"\b(largest|biggest|highest)\s+(expense|transaction|purchase|spend)\b", lower))
    has_recurring = bool(re.search(r"\b(recurring|subscriptions?|monthly bills?)\b", lower))
    has_unusual = bool(re.search(r"\b(unusual|anomal|suspicious|unexpected|spike|outlier)\b", lower))
    has_alert = bool(re.search(r"\b(budget\s+alerts?|unread\s+alerts?|active\s+alerts?|alerts?)\b", lower))
    has_remaining_monthly_budget = bool(re.search(r"\b(remaining|left)\b.*\b(monthly\s+)?budget\b|\bbudget\s+(remaining|left)\b", lower))
    has_budget_check = bool(re.search(r"\b(over|exceed|exceeding|exceeded|within|check|status)\b.*\bbudget\b|\bbudget\b.*\b(over|exceed|exceeded|status)\b", lower))
    has_total_spending = bool(
        re.search(
            r"\b(total|overall|monthly)\b.*\b(spend|spending|expenses?|outflow|outlay)\b|"
            r"\bnet\s+(?:expense|expenses|outflow|outlay|spending)\b|"
            r"\bhow much did i spend\b|\bwhat (?:is|was|were) my.*(?:spend|expense|outflow)|\bshow\s+my\s+spending\b",
            lower,
        )
    )

    # Do NOT hijack simple write requests into read plans unless clearly mixed read+write
    write_clause_found: str | None = None
    for cl in clauses:
        cl_l = cl.lower()
        if re.search(r"\b(add|log|record|create|set|update|delete|remove|change)\b", cl_l) and any(
            w in cl_l for w in ("expense", "transaction", "income", "refund", "budget", "₹", "rs", "inr", "rupee")
        ):
            write_clause_found = cl
            break

    # Subtask: compare two months
    if has_compare_months:
        ma, mb = _extract_two_months_in_text(user_message, today_ist)
        if ma and mb:
            _add(
                "compare_months",
                f"compare_months:{ma}_vs_{mb}",
                "analytics__compare_monthly_expenses",
                {"month_a": ma, "month_b": mb},
            )

    # Subtask: top categories
    if has_top_cats:
        word_nums = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
        lim = 5
        m_num = re.search(r"\btop\s+(\d+|one|two|three|four|five)\b", lower)
        if m_num:
            raw_lim = m_num.group(1)
            lim = int(raw_lim) if raw_lim.isdigit() else word_nums.get(raw_lim, 5)
        cat_month = global_month
        if has_compare_months:
            _, mb = _extract_two_months_in_text(user_message, today_ist)
            if mb:
                cat_month = mb
        _add(
            "top_categories",
            "top_categories",
            "analytics__get_top_categories",
            {"month": cat_month, "limit": min(max(lim, 1), 15)},
        )

    # Subtask: total monthly spending
    if has_total_spending and not has_compare_months:
        # Check if user specifically asked about total (not just "spend on food and travel")
        spend_clause = next(
            (cl for cl in clauses if re.search(r"\b(total|overall|spend|spending|expenses?)\b", cl.lower())),
            user_message,
        )
        spend_cats = extract_categories_from_text(spend_clause, user_categories)
        spend_month = _resolve_month_in_clause(spend_clause, today_ist, global_month)
        if not spend_cats:
            _add(
                "total_spending",
                f"total_spending:{spend_month}",
                "analytics__get_monthly_expenses",
                {"month": spend_month},
            )

    # Subtask: multiple categories in one spending prompt (e.g. "How much did I spend on food and travel last month?")
    if len(all_cats) >= 2 and re.search(r"\b(spend|spent|expenses?|cost)\b", lower) and not has_budget_check and not has_compare_months:
        for cat in all_cats[:4]:
            _add(
                f"category_spend_{cat}",
                f"category_spending:{cat}",
                "transactions__filter_transactions",
                {"month": global_month, "category_slug": cat, "page": 1, "page_size": 100},
            )

    # Subtask: budget check per clause (preserves distinct category vs another clause's category!)
    if has_budget_check or has_remaining_monthly_budget:
        budget_clause = next(
            (cl for cl in clauses if "budget" in cl.lower()),
            user_message,
        )
        b_month = _resolve_month_in_clause(budget_clause, today_ist, global_month)
        b_cats = extract_categories_from_text(budget_clause, user_categories)
        if b_cats:
            for b_cat in b_cats[:3]:
                _add(
                    f"budget_{b_cat}",
                    f"budget_status:{b_cat}",
                    "budgets__check_budget_status",
                    {"month": b_month, "category_slug": b_cat},
                )
        elif has_remaining_monthly_budget:
            _add(
                "budget_summary",
                f"budget_summary:{b_month}",
                "budgets__get_budget_summary",
                {"month": b_month},
            )
        else:
            _add(
                "budget_check_all",
                f"budget_status:{b_month}",
                "budgets__check_budget_status",
                {"month": b_month},
            )

        # Also check non-budget clauses for distinct category spending (e.g. "over my grocery budget and how much did I spend on entertainment?")
        for cl in clauses:
            if "budget" in cl.lower():
                continue
            cl_cats = extract_categories_from_text(cl, user_categories)
            cl_month = _resolve_month_in_clause(cl, today_ist, global_month)
            if cl_cats and re.search(r"\b(spend|spent|expense|cost|how much)\b", cl.lower()):
                for c_slug in cl_cats[:3]:
                    _add(
                        f"category_spend_{c_slug}",
                        f"category_spending:{c_slug}",
                        "transactions__filter_transactions",
                        {"month": cl_month, "category_slug": c_slug, "page": 1, "page_size": 100},
                    )

    # Subtask: largest expense
    if has_largest_tx:
        l_clause = next((cl for cl in clauses if re.search(r"\b(largest|biggest|highest)\b", cl.lower())), user_message)
        l_month = _resolve_month_in_clause(l_clause, today_ist, global_month)
        l_args: dict[str, Any] = {
            "month": l_month,
            "tx_type": "expense",
            "sort_by": "amount_paise",
            "sort_order": "desc",
            "page": 1,
            "page_size": 5,
        }
        l_cats = extract_categories_from_text(l_clause, user_categories)
        if len(l_cats) == 1:
            l_args["category_slug"] = l_cats[0]
        _add("largest_expense", "largest_expense", "transactions__filter_transactions", l_args)

    # Subtask: recurring / subscriptions
    if has_recurring:
        if "subscription" in lower and _has("analytics__get_subscription_summary"):
            _add("subscriptions", "subscriptions", "analytics__get_subscription_summary", {})
        elif _has("analytics__detect_recurring_expenses"):
            _add("recurring_expenses", "recurring_expenses", "analytics__detect_recurring_expenses", {})

    # Subtask: unusual spending
    if has_unusual:
        _add("unusual_spending", "unusual_spending", "analytics__detect_unusual_transactions", {"month": global_month})

    # Subtask: budget alerts
    if has_alert and _has("budgets__get_budget_alerts"):
        _add(
            "budget_alerts",
            "budget_alerts",
            "budgets__get_budget_alerts",
            {"month": global_month, "unread_only": "unread" in lower},
        )

    # Only treat as multi-intent if we have >=2 independent subtasks (or read + write clause)
    if len(subtasks) >= 2 or (len(subtasks) >= 1 and write_clause_found is not None):
        return MultiIntentPlan(
            subtasks=subtasks[:6],
            is_multi_intent=True,
            unmatched_write_clause=write_clause_found,
        )
    return None


async def execute_multi_intent_plan(
    *,
    plan: MultiIntentPlan,
    orchestrator: HostOrchestrator,
    user_id: str,
    session_id: str,
) -> dict[str, Any]:
    """Execute independent read subtasks concurrently with bounded partial-failure handling."""

    async def _run_one(spec: SubtaskSpec) -> tuple[SubtaskSpec, dict[str, Any] | None, str | None]:
        try:
            out = await orchestrator.invoke_tool_or_propose(
                user_id=user_id,
                session_id=session_id,
                qualified_or_raw_name=spec.qualified_tool,
                arguments=spec.arguments,
            )
            return spec, out, None
        except (MCPServerUnavailableError, MCPHostError, Exception) as exc:
            return spec, None, str(exc)

    outcomes = await asyncio.gather(*(_run_one(s) for s in plan.subtasks))
    traces: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    fulfillment: list[dict[str, Any]] = []

    for idx, (spec, out, err) in enumerate(outcomes, start=1):
        if out is not None and out.get("kind") != "approval_required":
            out["step_order"] = idx
            out["subtask_id"] = spec.subtask_id
            out["intent_label"] = spec.intent_label
            if "transport" not in out and hasattr(orchestrator.mcp_manager, "get_server_transport"):
                out["transport"] = orchestrator.mcp_manager.get_server_transport(
                    str(out.get("server_name", ""))
                )
            out.setdefault("status", "completed")
            traces.append(out)
            fulfillment.append(
                {
                    "subtask_id": spec.subtask_id,
                    "intent_label": spec.intent_label,
                    "tool": spec.qualified_tool,
                    "status": "completed",
                }
            )
        else:
            errors[spec.subtask_id] = err or "unavailable"
            fulfillment.append(
                {
                    "subtask_id": spec.subtask_id,
                    "intent_label": spec.intent_label,
                    "tool": spec.qualified_tool,
                    "status": "failed",
                    "error": err or "unavailable",
                }
            )

    return {
        "traces": traces,
        "errors": errors,
        "fulfillment": fulfillment,
        "all_completed": len(errors) == 0,
    }
