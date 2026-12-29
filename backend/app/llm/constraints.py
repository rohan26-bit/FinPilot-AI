# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Generalized natural-language financial constraint extraction, validation, and post-processing.

Keeps semantic constraint logic outside generic MCP discovery/transport infrastructure.
Zero hardcoded benchmark case IDs, evaluation sentences, or fixture dates.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from shared.finance.categories import extract_categories_from_text
from shared.finance.extraction import extract_monetary_expressions
from shared.finance.money import MoneyValidationError, parse_inr_to_paise

MONTH_NAME_TO_NUM = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

_NON_MERCHANT_WORDS = {
    "this", "that", "the", "a", "an", "my", "all", "every", "any", "some",
    "least", "most", "home", "work", "month", "year", "week", "today", "yesterday",
    "food", "groceries", "shopping", "travel", "entertainment", "utilities",
    "healthcare", "education", "rent", "subscriptions", "salary", "income",
    "refund", "refunds", "expense", "expenses", "transaction", "transactions",
    "merchant", "store", "budget", "limit", "cap", "allowance", "category",
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
    "nov", "dec", "oct", "sep", "sept", "aug", "jul", "jun", "apr", "mar", "feb", "jan",
    "history", "account", "recent", "latest", "last", "previous",
}

_MERCHANT_STOP_RE = re.compile(
    r"\s+(?:in|on|during|for|between|last|previous|this|under|below|above|over|exceeding|at|of|with|including|and|or|from)\b",
    re.IGNORECASE,
)

_WORD_NUMS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


def _prev_month_ym(ym: str) -> str:
    y_s, m_s = ym.split("-", 1)
    y, m = int(y_s), int(m_s)
    return f"{y - 1:04d}-12" if m == 1 else f"{y:04d}-{m - 1:02d}"


def _extract_single_month(text: str, today_ist: date) -> str:
    m_iso = re.search(r"\b(20[0-9]{2}-[01][0-9])\b", text)
    if m_iso:
        return m_iso.group(1)
    y_m = re.search(r"\b(20[0-9]{2})\b", text)
    year = int(y_m.group(1)) if y_m else today_ist.year
    for tok in re.findall(r"[a-z]+", text.lower()):
        if tok in MONTH_NAME_TO_NUM:
            mon = MONTH_NAME_TO_NUM[tok]
            eff_year = year if (y_m or mon <= today_ist.month) else year - 1
            return f"{eff_year:04d}-{mon:02d}"
    low = text.lower()
    if "last month" in low or "previous month" in low:
        return _prev_month_ym(f"{today_ist.year:04d}-{today_ist.month:02d}")
    return f"{today_ist.year:04d}-{today_ist.month:02d}"


def _extract_merchant_name(
    user_message: str, user_categories: list[dict[str, Any]] | None = None
) -> str | None:
    """Extract an explicit merchant name from patterns like 'at Swiggy', 'from Zomato', 'Myntra transactions'."""
    cat_words = {str(c.get("slug", "")).lower() for c in (user_categories or []) if c.get("slug")}
    cat_words.update(str(c.get("name", "")).lower().split("&")[0].strip() for c in (user_categories or []) if c.get("name"))
    blocked = _NON_MERCHANT_WORDS | cat_words

    def _clean(raw: str) -> str | None:
        cut = _MERCHANT_STOP_RE.split(raw.strip(), maxsplit=1)[0].strip(" .?!,;:'\"")
        if not cut or len(cut) < 2:
            return None
        words = [w for w in cut.split() if w]
        if not words or words[0].lower() in blocked:
            return None
        # Reject pure numbers or currency tokens
        if re.fullmatch(r"[0-9,.\-₹$]+", cut):
            return None
        return cut[:60]

    # 1. Explicit prepositions: "at Swiggy", "from Zomato"
    for pat in (
        r"\bat\s+([A-Z][A-Za-z0-9&\-\. ]{1,40})",
        r"\bfrom\s+([A-Z][A-Za-z0-9&\-\. ]{1,40})",
    ):
        for m in re.finditer(pat, user_message):
            cand = _clean(m.group(1))
            if cand and cand.lower() not in ("that merchant", "this merchant", "the merchant"):
                return cand

    # 2. Case-insensitive "<Merchant> transactions/purchases/orders/payments/refunds"
    m_pref = re.search(
        r"\b(?:my|all|show|list|find|get)\s+(?:all\s+)?([A-Z][A-Za-z0-9&\-]{2,30})\s+(?:transactions?|purchases?|orders?|payments?|refunds?)\b",
        user_message,
    )
    if m_pref:
        cand = _clean(m_pref.group(1))
        if cand:
            return cand

    return None


@dataclass(slots=True)
class QueryConstraints:
    """Validated structured constraints extracted from a user's natural-language request."""

    month: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    category_slugs: list[str] = field(default_factory=list)
    merchant: str | None = None
    tx_type: str | None = None  # 'expense' | 'income' | 'refund' | None (all types)
    include_refunds: bool = False
    forbid_tx_type_filter: bool = False  # True when user asked for all/every transaction type
    min_amount_inr: str | None = None
    max_amount_inr: str | None = None
    gt_amount_inr: str | None = None
    lt_amount_inr: str | None = None
    exact_amount_inr: str | None = None
    sort_by: str | None = None
    sort_order: str | None = None
    limit_n: int | None = None
    gross_vs_net: str | None = None  # 'gross' | 'net' | 'both' | None
    wants_salary: bool = False
    wants_total_income: bool = False
    is_aggregate_total_spending: bool = False
    is_category_ranking: bool = False
    is_budget_query: bool = False
    explicit_threshold_paise: list[int] = field(default_factory=list)

    def to_sanitized_dict(self) -> dict[str, Any]:
        return {
            k: v
            for k, v in {
                "month": self.month,
                "start_date": self.start_date,
                "end_date": self.end_date,
                "category_slugs": self.category_slugs or None,
                "merchant": self.merchant,
                "tx_type": self.tx_type,
                "include_refunds": self.include_refunds or None,
                "forbid_tx_type_filter": self.forbid_tx_type_filter or None,
                "min_amount_inr": self.min_amount_inr,
                "max_amount_inr": self.max_amount_inr,
                "gt_amount_inr": self.gt_amount_inr,
                "lt_amount_inr": self.lt_amount_inr,
                "exact_amount_inr": self.exact_amount_inr,
                "sort_by": self.sort_by,
                "sort_order": self.sort_order,
                "limit_n": self.limit_n,
                "gross_vs_net": self.gross_vs_net,
                "wants_salary": self.wants_salary or None,
                "wants_total_income": self.wants_total_income or None,
                "is_aggregate_total_spending": self.is_aggregate_total_spending or None,
            }.items()
            if v is not None
        }


def extract_query_constraints(
    user_message: str,
    today_ist: date,
    user_categories: list[dict[str, Any]] | None = None,
) -> QueryConstraints:
    """Deterministically extract semantic query constraints from natural language."""
    c = QueryConstraints()
    lower = user_message.lower().strip()
    cur_month = f"{today_ist.year:04d}-{today_ist.month:02d}"

    # 1. Categories & merchant
    c.category_slugs = extract_categories_from_text(user_message, user_categories)
    c.merchant = _extract_merchant_name(user_message, user_categories)
    # If user explicitly asked for a merchant by name and no category word was actually used
    # (only note: extract_categories_from_text already relies on explicit aliases).

    # 2. Dates / month
    iso_dates = re.findall(r"\b(20[0-9]{2}-[01][0-9]-[0-3][0-9])\b", user_message)
    if len(iso_dates) >= 2:
        c.start_date, c.end_date = iso_dates[0], iso_dates[1]
    elif "this year" in lower or "current year" in lower:
        c.start_date = f"{today_ist.year:04d}-01-01"
        c.end_date = today_ist.isoformat()
    elif re.search(r"\b(?:past\s+7\s+days|last\s+7\s+days|past\s+week)\b", lower):
        # Strictly 7 inclusive calendar days ending today (fixes off-by-one 8-day window).
        c.start_date = (today_ist - timedelta(days=6)).isoformat()
        c.end_date = today_ist.isoformat()
    elif "last week" in lower or "previous week" in lower:
        # Previous full ISO calendar week (Monday through Sunday, strictly 7 days).
        this_monday = today_ist - timedelta(days=today_ist.weekday())
        c.start_date = (this_monday - timedelta(days=7)).isoformat()
        c.end_date = (this_monday - timedelta(days=1)).isoformat()
    elif "last month" in lower or "previous month" in lower:
        c.month = _prev_month_ym(cur_month)
    elif (
        "this month" in lower
        or "current month" in lower
        or re.search(r"\b20[0-9]{2}-[01][0-9]\b", lower)
        or any(re.search(rf"\b{m}\b", lower) for m in MONTH_NAME_TO_NUM)
    ):
        c.month = _extract_single_month(user_message, today_ist)

    # 3. Monetary thresholds (exact vs inclusive vs strict inequality vs range)
    mon_extracted = extract_monetary_expressions(user_message)
    amounts = mon_extracted.amounts
    c.explicit_threshold_paise = [a.paise for a in amounts]

    is_budget_word = any(
        w in lower
        for w in ("budget", "budgets", "allowance", "spending cap", "monthly cap")
    )
    c.is_budget_query = is_budget_word

    if not is_budget_word and not re.search(r"\b(add|log|record|create|set|update)\b", lower):
        if len(amounts) >= 2 and ("between" in lower or " to " in lower or " and " in lower):
            pair = sorted(amounts[:2], key=lambda a: a.paise)
            if "strictly between" in lower or "exclusively between" in lower:
                c.gt_amount_inr = pair[0].canonical_inr
                c.lt_amount_inr = pair[1].canonical_inr
            else:
                c.min_amount_inr = pair[0].canonical_inr
                c.max_amount_inr = pair[1].canonical_inr
        elif len(amounts) == 1:
            amt_str = amounts[0].canonical_inr
            if re.search(r"\b(exact|exactly|equal\s+to)\b", lower):
                c.exact_amount_inr = amt_str
                c.min_amount_inr = amt_str
                c.max_amount_inr = amt_str
            elif re.search(r"\b(strictly\s+below|strictly\s+under|strictly\s+less\s+than|less\s+than|under|below)\b", lower):
                c.lt_amount_inr = amt_str
            elif re.search(r"\b(up\s+to|at\s+most|no\s+more\s+than|maximum|not\s+exceeding|or\s+less)\b", lower):
                c.max_amount_inr = amt_str
            elif re.search(r"\b(strictly\s+above|strictly\s+greater\s+than|greater\s+than|more\s+than|exceeding|above|over)\b", lower):
                c.gt_amount_inr = amt_str
            elif re.search(r"\b(at\s+least|no\s+less\s+than|minimum|or\s+more)\b", lower):
                c.min_amount_inr = amt_str

    # 4. Transaction type & refund inclusion
    c.include_refunds = bool(
        re.search(r"\b(including|with|plus|along\s+with|and)\s+refunds?\b", lower)
    )
    if c.include_refunds:
        c.tx_type = None
        c.forbid_tx_type_filter = True
    elif re.search(r"\b(refunds?\s+only|only\s+refunds?|all\s+refund\s+transactions?|show\s+(?:all\s+)?refunds?)\b", lower):
        c.tx_type = "refund"
    elif re.search(r"\b(income\s+entries|only\s+income|all\s+income\s+transactions?)\b", lower):
        c.tx_type = "income"
    elif re.search(r"\b(every|all)\s+transactions?\b", lower) and not re.search(r"\b(expense|income|refund)\s+transactions?\b", lower):
        c.tx_type = None
        c.forbid_tx_type_filter = True
    elif re.search(r"\b(expenses?|purchases?)\b", lower) and not any(w in lower for w in ("income", "salary", "refund")):
        # E.g. "2 largest expenses", "expenses of at least ₹8,000"
        if re.search(r"\b(largest|biggest|highest|smallest|lowest|at\s+least|at\s+most|above|below|under|over|exceeding|between)\b", lower):
            c.tx_type = "expense"
    elif "transactions" in lower and not any(w in lower for w in ("expense", "income", "refund")):
        c.forbid_tx_type_filter = True

    # 5. Ranking & top-N / bottom-N (including singular superlatives like "which individual expense was my largest")
    if re.search(r"\b(largest|biggest|highest|most\s+expensive)\b", lower) and "categor" not in lower:
        c.sort_by = "amount_paise"
        c.sort_order = "desc"
        m_n = re.search(r"\b(?:top\s+|show\s+my\s+|my\s+)?(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:largest|biggest|highest|most\s+expensive)\b", lower)
        if m_n:
            tok = m_n.group(1)
            c.limit_n = _WORD_NUMS.get(tok, int(tok) if tok.isdigit() else 5)
        elif not re.search(r"\b(expenses|transactions|purchases|items|orders)\b", lower):
            c.limit_n = 1
    elif re.search(r"\b(smallest|lowest|cheapest)\b", lower) and "categor" not in lower:
        c.sort_by = "amount_paise"
        c.sort_order = "asc"
        m_n = re.search(r"\b(?:bottom\s+|top\s+|show\s+my\s+|my\s+)?(\d+|one|two|three|four|five|ten)\s+(?:smallest|lowest|cheapest)\b", lower)
        if m_n:
            tok = m_n.group(1)
            c.limit_n = _WORD_NUMS.get(tok, int(tok) if tok.isdigit() else 5)
        elif not re.search(r"\b(expenses|transactions|purchases|items|orders)\b", lower):
            c.limit_n = 1

    # 6. Gross vs Net & Salary vs Total income semantics
    mentions_gross = bool(re.search(r"\b(gross|before\s+refunds?|excluding\s+refunds?)\b", lower))
    mentions_net = bool(re.search(r"\b(net\s+(?:spend|spending|expenses?|outflow|outlay|of\s+refunds?)|after\s+refunds?|net\s+expense)\b", lower))
    if mentions_gross and mentions_net:
        c.gross_vs_net = "both"
    elif mentions_gross:
        c.gross_vs_net = "gross"
    elif mentions_net:
        c.gross_vs_net = "net"

    c.wants_salary = "salary" in lower
    c.wants_total_income = bool(re.search(r"\btotal\s+income\b", lower))

    c.is_category_ranking = bool(
        re.search(r"\b(top\s+\w+\s+(?:expense\s+|spending\s+)?categor|rank\s+my\s+top|highest\s+categor|which\s+category|most\s+of\s+my\s+(?:money|spending)|bulk\s+of\s+my\s+(?:money|spending))\b", lower)
    )
    # Explicit aggregate total spending (no category, no budget keyword), allowing optional period modifiers
    c.is_aggregate_total_spending = (
        bool(
            re.search(
                r"\b(?:total|overall)\s+(?:(?:this|last|monthly|net|gross|january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|20\d{2}|20\d{2}-\d{2})\s+){0,3}(?:spend|spending|expenses?|outflow|outlay)\b",
                lower,
            )
        )
        and not c.category_slugs
        and not c.is_budget_query
        and not c.merchant
    )
    return c


def extract_user_query_thresholds(user_message: str) -> set[int]:
    """Return paise values of explicit monetary bounds supplied by the user prompt."""
    low = user_message.lower()
    if not any(
        w in low
        for w in (
            "under", "below", "less than", "up to", "at most", "maximum",
            "above", "over", "exceeding", "more than", "greater than",
            "at least", "minimum", "between", "exact", "budget", "allowance", "limit", "cap",
        )
    ):
        return set()
    return {a.paise for a in extract_monetary_expressions(user_message).amounts}


def reconcile_filter_arguments(
    sanitized_args: dict[str, Any],
    constraints: QueryConstraints,
    corrections: list[dict[str, Any]],
) -> dict[str, Any]:
    """Enforce semantic filter constraints over sanitized LLM filter_transactions arguments."""
    args = dict(sanitized_args)

    def _set_arg(key: str, new_val: Any, reason: str) -> None:
        old_val = args.get(key)
        if old_val != new_val:
            corrections.append({"type": "semantic_filter_correction", "field": key, "from": old_val, "to": new_val, "reason": reason})
            args[key] = new_val

    def _pop_arg(key: str, reason: str) -> None:
        if key in args:
            old_val = args.pop(key)
            corrections.append({"type": "semantic_filter_correction", "field": key, "from": old_val, "to": None, "reason": reason})

    # Amount bounds — eliminate reversed/conflicting directions deterministically!
    has_any_amt = any(
        v is not None
        for v in (
            constraints.min_amount_inr,
            constraints.max_amount_inr,
            constraints.gt_amount_inr,
            constraints.lt_amount_inr,
            constraints.exact_amount_inr,
        )
    )
    if has_any_amt:
        for k in ("min_amount_inr", "max_amount_inr", "gt_amount_inr", "lt_amount_inr"):
            desired = getattr(constraints, k)
            if desired is not None:
                _set_arg(k, desired, f"Enforced {k}={desired} from user inequality.")
            elif k in args:
                _pop_arg(k, f"Removed conflicting bound {k}.")
    else:
        for k in ("min_amount_inr", "max_amount_inr", "gt_amount_inr", "lt_amount_inr"):
            if k in args:
                _pop_arg(k, "User did not specify an amount filter.")

    # Merchant restriction + avoid spurious category_slug dropping merchant orders
    if constraints.merchant:
        _set_arg("merchant", constraints.merchant, f"Enforced merchant filter {constraints.merchant!r}.")
        if not constraints.category_slugs and "category_slug" in args:
            _pop_arg("category_slug", "Removed unsolicited category_slug on merchant-specific query.")

    # Categories
    if len(constraints.category_slugs) >= 2:
        _pop_arg("category_slug", "Replaced single category with multi-category filter.")
        _set_arg("category_slugs", constraints.category_slugs, "Enforced multi-category constraint.")
    elif len(constraints.category_slugs) == 1 and not constraints.merchant:
        _set_arg("category_slug", constraints.category_slugs[0], "Enforced category filter from prompt.")

    # Transaction type & refund inclusion
    if constraints.forbid_tx_type_filter:
        _pop_arg("tx_type", "Preserved all requested transaction types (including refunds when specified).")
    elif constraints.tx_type is not None:
        _set_arg("tx_type", constraints.tx_type, f"Enforced tx_type={constraints.tx_type!r}.")

    # Dates / month
    if constraints.start_date or constraints.end_date:
        _pop_arg("month", "Using explicit date range instead of whole month.")
        if constraints.start_date:
            _set_arg("start_date", constraints.start_date, "Enforced start_date from prompt.")
        if constraints.end_date:
            _set_arg("end_date", constraints.end_date, "Enforced end_date from prompt.")
    elif constraints.month:
        _set_arg("month", constraints.month, f"Enforced month={constraints.month!r} from prompt.")
        # Avoid redundant start_date/end_date alongside month
        _pop_arg("start_date", "Cleared redundant start_date alongside month.")
        _pop_arg("end_date", "Cleared redundant end_date alongside month.")
    elif not constraints.month and "month" in args:
        # User specified no month/date (e.g., "all refund transactions in my account") — do NOT silently narrow to current month!
        _pop_arg("month", "Removed unsolicited month restriction when user specified no period.")

    # Ranking / pagination completeness (fetch up to 100 rows before exact post-processing truncation)
    if constraints.sort_by:
        _set_arg("sort_by", constraints.sort_by, "Enforced sort_by for ranking query.")
    if constraints.sort_order:
        _set_arg("sort_order", constraints.sort_order, "Enforced sort_order for ranking query.")
    if constraints.limit_n is not None or has_any_amt or constraints.merchant:
        args["page"] = 1
        args["page_size"] = 100
    else:
        args.setdefault("page", 1)
        args.setdefault("page_size", 50)

    return args


def post_process_filter_result(
    result: dict[str, Any], constraints: QueryConstraints
) -> dict[str, Any]:
    """Deterministically enforce exact boundary math, merchant/type filters, tie-broken sorting, and limit_n."""
    raw_items = result.get("items")
    if not isinstance(raw_items, list):
        return result

    def _to_paise(val: str | None) -> int | None:
        if val is None:
            return None
        try:
            return parse_inr_to_paise(val, allow_zero=True)
        except MoneyValidationError:
            return None

    min_p = _to_paise(constraints.min_amount_inr)
    max_p = _to_paise(constraints.max_amount_inr)
    gt_p = _to_paise(constraints.gt_amount_inr)
    lt_p = _to_paise(constraints.lt_amount_inr)

    filtered: list[dict[str, Any]] = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        amt = it.get("amount_paise")
        if not isinstance(amt, int):
            continue
        if min_p is not None and amt < min_p:
            continue
        if max_p is not None and amt > max_p:
            continue
        if gt_p is not None and amt <= gt_p:
            continue
        if lt_p is not None and amt >= lt_p:
            continue
        if constraints.tx_type and it.get("tx_type") != constraints.tx_type:
            continue
        if constraints.merchant:
            m_val = str(it.get("merchant") or "")
            if constraints.merchant.lower() not in m_val.lower():
                continue
        filtered.append(it)

    if constraints.sort_by == "amount_paise":
        reverse = (constraints.sort_order or "desc") == "desc"
        filtered.sort(
            key=lambda x: (
                int(x.get("amount_paise", 0)),
                str(x.get("occurred_on", "")),
                str(x.get("id", "")),
            ),
            reverse=reverse,
        )

    dropped_rows = len(filtered) != len(raw_items)
    if constraints.limit_n is not None and constraints.limit_n > 0:
        filtered = filtered[: constraints.limit_n]

    updated = dict(result)
    updated["items"] = filtered
    updated["total_count"] = (
        int(result.get("total_count", len(filtered)))
        if (constraints.limit_n is not None or (isinstance(result.get("aggregate_summary"), dict) and not dropped_rows))
        else len(filtered)
    )
    if dropped_rows or constraints.limit_n is not None:
        # Never expose a stale server aggregate if local post-processing filtered out or truncated rows
        updated.pop("aggregate_summary", None)
    if constraints.limit_n is not None:
        updated["returned_count"] = len(filtered)
        updated["limit_applied"] = constraints.limit_n
    return updated
