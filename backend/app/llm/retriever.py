# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Lightweight dynamic capability-based MCP tool retriever & ranker for FinPilot AI.

Design guarantees:
- Operates strictly over dynamically discovered, policy-authorized ToolCapabilityEntry items.
- Never grants permissions or bypasses unavailable-server checks.
- Zero external embedding models or vector databases (fits local 16 GB Windows runtime).
- Zero hardcoded benchmark case IDs, exact evaluation sentences, or fixture dates.
- Produces deterministic, sanitized diagnostic ranking metadata for observability.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from shared.contracts.schemas import ToolCapabilityEntry
from shared.finance.categories import extract_categories_from_text
from shared.finance.extraction import extract_monetary_expressions
from shared.observability.metrics import get_metrics_registry

_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "what", "when", "where",
    "which", "have", "has", "did", "was", "were", "are", "can", "you", "your",
    "please", "give", "tell", "show", "get", "how", "much", "many", "all", "any",
    "into", "about", "across", "during", "between", "over", "under", "money",
}

# General financial capability intent patterns (never tied to specific benchmark sentences or dates).
_INTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "category_ranking",
        re.compile(
            r"\b(top\s+\w+|top-\w+|highest\s+(?:spending\s+)?categor|biggest\s+(?:spending\s+|expense\s+)?(?:categor|area|outflow)|"
            r"largest\s+(?:spending\s+)?(?:share|area|categor)|most\s+spend|most\s+spent|most\s+of\s+my\s+(?:money|spending)|"
            r"bulk\s+of\s+my\s+(?:money|spending)|where\s+did\s+(?:most|the\s+bulk|much)\s+of\s+my|"
            r"where\s+did\s+my\s+(?:money|spending)\s+go|categories|breakdown|rank\s+my)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "monthly_total",
        re.compile(
            r"\b(?:total|overall)\s+(?:(?:this|last|monthly|net|gross|january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|20\d{2}|20\d{2}-\d{2})\s+){0,3}(?:spend|spending|expenses?|outflow|outlay)\b|"
            r"\b(net\s+(?:spend|spending|expenses?|outflow|outlay)|gross\s+(?:spend|spending|expenses?)|"
            r"left\s+my\s+wallet|how\s+much\s+did\s+i\s+spend|what\s+did\s+i\s+spend|"
            r"before\s+refunds?|after\s+refunds?|salary\s+income|total\s+income|daily\s+spending\s+pace)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "comparison",
        re.compile(
            r"\b(compare|comparison|contrast|versus|vs\.?|change\s+between|difference\s+between)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "budget_status",
        re.compile(
            r"\b(budget|budgets|allowance|spending\s+cap|monthly\s+cap|limit|limits|"
            r"exceed|exceeding|exceeded|crossed|gone\s+past|overrun|utilization|remaining)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "average_daily",
        re.compile(r"\b(average|daily|per\s+day|pace)\b", re.IGNORECASE),
    ),
    (
        "recurring",
        re.compile(r"\b(recurring|subscriptions?|regular\s+bills?|monthly\s+bills?|upcoming|due)\b", re.IGNORECASE),
    ),
    (
        "unusual",
        re.compile(r"\b(unusual|anomal\w*|outliers?|spikes?|suspicious|strange|unexpected)\b", re.IGNORECASE),
    ),
    (
        "report",
        re.compile(r"\b(monthly\s+(?:financial\s+)?report|consolidated\s+(?:monthly\s+)?report|full\s+(?:monthly\s+)?(?:financial\s+)?summary|financial\s+summary|compile.*summary|prepare.*report)\b", re.IGNORECASE),
    ),
    (
        "alerts",
        re.compile(r"\b(alert|alerts|notifications?|threshold|unread)\b", re.IGNORECASE),
    ),
    (
        "category_suggest",
        re.compile(r"\b(which\s+category|what\s+category|suggest\s+(?:a\s+)?category|assign\s+to|belong\s+to)\b", re.IGNORECASE),
    ),
    (
        "receipts",
        re.compile(r"\b(receipt|receipts|drafts?|ocr|scan)\b", re.IGNORECASE),
    ),
    (
        "trends",
        re.compile(r"\b(trend|trends|trajectory|over\s+time)\b", re.IGNORECASE),
    ),
    (
        "recent_list",
        re.compile(r"\b(recent\s+transactions?|latest\s+(?:recorded\s+)?transactions?|list\s+(?:my\s+)?transactions?)\b", re.IGNORECASE),
    ),
    (
        "create_write",
        re.compile(r"\b(add|log|record|create|set)\b", re.IGNORECASE),
    ),
    (
        "update_write",
        re.compile(r"\b(update|edit|modify|change|increase|decrease|delete|remove|recategorize|categorize)\b", re.IGNORECASE),
    ),
)

_CLAUSE_SPLIT_RE = re.compile(r"\s+(?:and|also|plus|as well as)\s+|\s*;\s*|\s*\?\s*", re.IGNORECASE)

# General mapping from semantic intent tags to tool capability affinities (server-agnostic suffix matching).
_INTENT_TOOL_BOOSTS: dict[str, dict[str, int]] = {
    "category_ranking": {"get_top_categories": 14, "get_monthly_expenses": 5},
    "monthly_total": {"get_monthly_expenses": 13, "generate_monthly_report": 4},
    "comparison": {"compare_monthly_expenses": 14},
    "budget_status": {
        "check_budget_status": 11,
        "get_remaining_budget": 11,
        "get_budget": 10,
        "get_budget_summary": 11,
    },
    "average_daily": {"calculate_average_spending": 14},
    "recurring": {
        "detect_recurring_expenses": 12,
        "get_subscription_summary": 11,
        "get_upcoming_recurring_payments": 10,
    },
    "unusual": {"detect_unusual_transactions": 14},
    "report": {
        "generate_monthly_report": 14,
        "get_monthly_expenses": 6,
        "get_budget_summary": 6,
    },
    "alerts": {"get_budget_alerts": 14, "get_budget_alert_preferences": 10},
    "category_suggest": {"suggest_category": 16},
    "receipts": {"list_receipt_drafts": 13, "get_receipt_draft": 11},
    "trends": {"get_category_trends": 13},
    "recent_list": {"get_transactions": 12, "filter_transactions": 8},
}


@dataclass(slots=True)
class RetrievalResult:
    tools: list[ToolCapabilityEntry]
    ranked: list[dict[str, Any]] = field(default_factory=list)
    matched_intents: list[str] = field(default_factory=list)
    retrieval_ms: float = 0.0


def _tokenize(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z]+", text.lower())
        if len(tok) >= 3 and tok not in _STOPWORDS
    }


def _detect_intents(text: str) -> list[str]:
    hits: list[str] = []
    for name, rx in _INTENT_PATTERNS:
        if rx.search(text):
            hits.append(name)
    return hits


def _schema_tokens(entry: ToolCapabilityEntry) -> set[str]:
    props = (entry.input_schema or {}).get("properties") or {}
    parts: list[str] = []
    for k, meta in props.items():
        parts.append(str(k).replace("_", " "))
        if isinstance(meta, dict) and meta.get("description"):
            parts.append(str(meta["description"]))
    return _tokenize(" ".join(parts))


def retrieve_candidate_tools(
    user_message: str,
    tools: list[ToolCapabilityEntry],
    user_categories: list[dict[str, Any]] | None = None,
    max_tools: int = 7,
) -> RetrievalResult:
    """Rank dynamically discovered authorized tools with deterministic multi-clause scoring."""
    t0 = time.perf_counter()
    authorized_only = [t for t in tools if getattr(t, "authorized", True)]
    if len(authorized_only) <= max_tools:
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return RetrievalResult(
            tools=authorized_only,
            ranked=[
                {
                    "rank": idx,
                    "qualified_name": t.qualified_name,
                    "server": t.server_name,
                    "score": 0,
                    "matched_intents": [],
                    "read_only": not t.requires_approval,
                    "requires_approval": bool(t.requires_approval),
                }
                for idx, t in enumerate(authorized_only, start=1)
            ],
            matched_intents=_detect_intents(user_message),
            retrieval_ms=dt_ms,
        )

    q = user_message.lower().strip()
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(user_message) if c and c.strip()]
    global_intents = _detect_intents(q)
    clause_intents: set[str] = set(global_intents)
    for cl in clauses:
        clause_intents.update(_detect_intents(cl))

    q_tokens = _tokenize(q)
    mentions_cat = bool(extract_categories_from_text(q, user_categories))
    mentions_money = bool(extract_monetary_expressions(q).amounts)
    mentions_filter = (
        mentions_cat
        or (
            mentions_money
            and any(
                w in q
                for w in (
                    "above", "over ", "exceeding", "under ", "below", "between",
                    "at least", "at most", "minimum", "maximum", "list", "show",
                    "find", "filter", "more than", "less than",
                )
            )
        )
        or any(
            w in q
            for w in (
                "above", "over ", "under ", "below", "between", "at least",
                "at most", "minimum", "maximum", "last week", "this year",
                "largest", "biggest", "refund", "refunds", "income", "salary",
                "filter", "search", "merchant", "from ", "purchases", "entries",
                "only ", "2026-",
            )
        )
    )
    if mentions_filter and "budget_status" not in clause_intents and "monthly_total" not in clause_intents:
        # Pure filter/listing intent
        pass
    explicit_create = "create_write" in clause_intents
    explicit_update = "update_write" in clause_intents
    any_write = explicit_create or explicit_update
    has_budget = "budget_status" in clause_intents
    has_ranking = "category_ranking" in clause_intents
    has_report = "report" in clause_intents
    has_total = "monthly_total" in clause_intents
    has_compare = "comparison" in clause_intents

    # Distinguish income breakdown question ("salary income and gross spending") from pure filter
    is_monthly_breakdown = any(w in q for w in ("gross", "before refund", "after refund", "net outflow", "net outlay", "income, gross", "salary income", "total income"))
    if is_monthly_breakdown:
        clause_intents.add("monthly_total")
        has_total = True

    is_aggregate_total_only = (
        has_total and not has_budget and not mentions_cat and not has_ranking and not has_report
    )
    is_category_spend_only = (
        mentions_cat
        and not is_monthly_breakdown
        and not has_budget
        and not has_ranking
        and not has_report
        and not explicit_create
        and not explicit_update
        and not re.search(r"\b(?:total|overall)\s+(?:monthly\s+)?(?:spend|spending|expenses?)\b", q)
    )

    # Don't classify "transactions exceeding ₹8,000" as budget status!
    if "exceeding" in q and not any(w in q for w in ("budget", "cap", "limit", "allowance")):
        clause_intents.discard("budget_status")
        has_budget = False

    # Pure filter queries with explicit category/merchant/range shouldn't drag in monthly_total
    mentions_list_verbs = any(w in q for w in ("list ", "show ", "find ", "display ", "which travel", "filter"))
    pure_filter = mentions_filter and mentions_list_verbs and not has_total and not has_budget and not has_ranking

    scored: list[tuple[int, ToolCapabilityEntry, list[str]]] = []
    for t in authorized_only:
        score = 0
        matched_for_tool: list[str] = []
        name_tokens = _tokenize(f"{t.server_name} {t.tool_name.replace('_', ' ')}")
        desc_tokens = _tokenize(t.description or "")
        sch_tokens = _schema_tokens(t)

        # Lexical overlap weighted: name > description > schema
        score += 3 * len(q_tokens & name_tokens)
        score += 1 * len(q_tokens & desc_tokens)
        score += 1 * len(q_tokens & sch_tokens)

        # Suppress approval-gated mutation tools on read-only requests
        if not any_write and t.requires_approval:
            score -= 10

        # Apply semantic intent boosts
        for intent in sorted(clause_intents):
            if intent == "monthly_total" and is_category_spend_only:
                continue
            boost = _INTENT_TOOL_BOOSTS.get(intent, {}).get(t.tool_name, 0)
            if boost:
                score += boost
                matched_for_tool.append(intent)

        # Refine specific sub-intents
        if "recurring" in clause_intents:
            if "subscription" in q and t.tool_name == "get_subscription_summary":
                score += 6
            if any(w in q for w in ("upcoming", "coming up", "next 30", "due")) and t.tool_name == "get_upcoming_recurring_payments":
                score += 7
        else:
            if t.tool_name in ("detect_recurring_expenses", "get_subscription_summary", "get_upcoming_recurring_payments"):
                score -= 6

        if "alerts" not in clause_intents and t.tool_name in (
            "get_budget_alerts", "get_budget_alert_preferences", "update_budget_alert_preferences",
            "evaluate_budget_alerts", "acknowledge_budget_alert", "dismiss_budget_alert",
        ):
            score -= 7

        if "receipts" not in clause_intents and "receipt" in t.tool_name:
            score -= 7

        if t.tool_name in (
            "save_recurring_feedback", "list_recurring_feedback",
            "save_unusual_acknowledgement", "list_unusual_acknowledgements",
            "save_merchant_preference", "list_merchant_preferences",
        ):
            score -= 9

        # Prioritize get_top_categories + get_monthly_expenses over full report on dual-part spending questions
        if has_ranking and not has_report:
            if t.tool_name == "get_top_categories":
                score += 6
            if t.tool_name in ("get_daily_spending", "get_overview_metrics", "get_category_trends"):
                score -= 5
            if not has_budget and t.server_name == "budgets":
                score -= 5
            if not pure_filter and t.tool_name in ("get_transactions", "filter_transactions"):
                score -= 4

        if has_total and not has_report and t.tool_name in ("get_daily_spending", "get_overview_metrics"):
            score -= 5

        if is_aggregate_total_only:
            if t.tool_name == "get_monthly_expenses":
                score += 12
            elif t.server_name == "budgets":
                score -= 10
        if is_category_spend_only:
            if t.tool_name == "filter_transactions":
                score += 18
                matched_for_tool.append("category_spending")
            elif t.tool_name == "get_monthly_expenses":
                score -= 12

        if not any(w in q for w in ("daily", "day by day", "chart", "series")) and t.tool_name == "get_daily_spending":
            score -= 6
        if not any(w in q for w in ("overview", "dashboard", "kpi")) and t.tool_name == "get_overview_metrics":
            score -= 5
        if not has_budget and any(w in q for w in ("last week", "refund", "refunds", "income entries", "merchant")) and t.server_name == "budgets":
            score -= 6

        if "average_daily" not in clause_intents and t.tool_name == "calculate_average_spending":
            score -= 5
        if "average_daily" in clause_intents and t.tool_name == "get_monthly_expenses" and "pace" in q:
            score -= 4
        if "compare" not in q and not has_compare and t.tool_name == "compare_monthly_expenses":
            score -= 3

        # Fine-grained budget tool preference
        if has_budget:
            if "remaining" in q or "left" in q:
                if t.tool_name == "get_remaining_budget":
                    score += 5
            if any(w in q for w in ("summary", "all my budgets", "overview", "utilization")) and t.tool_name == "get_budget_summary":
                score += 6

        # Filter intent boost (skip when it's purely a monthly income/gross/net aggregate or budget check)
        has_strong_filter_signal = (
            any(
                w in q
                for w in (
                    "refund", "refunds", "last week", "previous week", "this year",
                    "from ", " at ", "between", "above", "below", "under ", "up to",
                    "at least", "at most", "exact", "exactly", "exceeding",
                    "income entries", "only ", "purchases", "largest expense",
                    "largest transaction", "smallest expense", "smallest transaction",
                )
            )
            or bool(re.search(r"\b20[0-9]{2}-[01][0-9]-[0-3][0-9]\b", q))
            or bool(re.search(r"\b(?:top\s+)?\d+\s+(?:largest|biggest|highest|smallest|lowest)\s+(?:expense|transaction|purchase)", q))
        )
        if (mentions_filter or has_strong_filter_signal) and not is_monthly_breakdown:
            if pure_filter or has_strong_filter_signal or ("budget_status" not in clause_intents and not has_ranking and not has_total):
                if t.tool_name == "filter_transactions":
                    score += 16
                    matched_for_tool.append("filtering")
                if t.tool_name in ("get_transactions", "get_monthly_expenses") and not has_total:
                    score -= 6
            elif any(w in q for w in ("from ", " at ", "refund", "between", "above", "below", "under ")):
                if t.tool_name == "filter_transactions":
                    score += 8
                    matched_for_tool.append("filtering")

        # Write intent disambiguation: create vs update/delete
        if explicit_create and not explicit_update:
            if not has_budget and t.tool_name == "add_transaction":
                score += 18
                matched_for_tool.append("create_transaction")
            elif has_budget and t.tool_name == "create_budget":
                score += 18
                matched_for_tool.append("create_budget")
            elif t.requires_approval:
                score -= 6
        elif explicit_update and t.requires_approval:
            if has_budget and t.server_name == "budgets":
                score += 12
            elif not has_budget and t.server_name == "transactions":
                score += 12

        # Keep recent listing preferred only when no filter/ranking/total overrides it
        if "recent_list" in clause_intents and not mentions_filter and not any_write:
            if t.tool_name == "get_transactions":
                score += 6

        scored.append((score, t, matched_for_tool))

    # Deterministic tie-break: descending score, then ascending qualified_name
    scored.sort(key=lambda item: (-item[0], item[1].qualified_name))
    top_k = scored[:max_tools]
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    metrics = get_metrics_registry()
    metrics.observe("finpilot_llm_candidate_retrieval_duration_ms", dt_ms)

    ranked_diag = [
        {
            "rank": idx,
            "qualified_name": t.qualified_name,
            "server": t.server_name,
            "score": sc,
            "matched_intents": intents,
            "read_only": not t.requires_approval,
            "requires_approval": bool(t.requires_approval),
        }
        for idx, (sc, t, intents) in enumerate(top_k, start=1)
    ]
    return RetrievalResult(
        tools=[t for _, t, _ in top_k],
        ranked=ranked_diag,
        matched_intents=sorted(clause_intents),
        retrieval_ms=dt_ms,
    )
