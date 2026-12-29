# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Deterministic INR monetary extraction, ambiguity checks, and LLM proposal reconciliation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from shared.finance.money import (
    MoneyValidationError,
    format_inr,
    format_paise_plain,
    parse_inr_to_paise,
)

# Spans that look numeric but are NOT money (dates, percentages, quantities, IDs, UUIDs, years)
_NON_MONEY_SPANS: tuple[re.Pattern[str], ...] = (
    # UUIDs
    re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I),
    # ISO dates YYYY-MM-DD / YYYY-MM and slash dates DD/MM/YYYY
    re.compile(r"\b20[0-9]{2}-[01][0-9]-[0-3][0-9]\b"),
    re.compile(r"\b20[0-9]{2}-[01][0-9]\b"),
    re.compile(r"\b[0-3]?[0-9]/[0-1]?[0-9]/20[0-9]{2}\b"),
    re.compile(r"\b[0-3]?[0-9]-[0-1]?[0-9]-20[0-9]{2}\b"),
    # Day ordinals (e.g. 24th, 1st)
    re.compile(r"\b\d+(?:st|nd|rd|th)\b", re.I),
    # Explicit percentages
    re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?\s*(?:%|percent\b|pct\b)", re.I),
    # Transaction/record IDs & page numbers & quantities
    re.compile(r"(?:#|\b(?:tx|txn|ref|order|invoice)[-_#:\s]+|\bid[:\s#]+)[A-Za-z0-9-]+", re.I),
    re.compile(r"\b(?:top|last|past|first|next|page|limit)\s+[0-9]+\b", re.I),
    re.compile(
        r"\b[0-9]+\s+(?:items?|units?|pcs?|pieces?|qty|transactions?|txns?|categories|days?|weeks?|months?|years?)\b",
        re.I,
    ),
    # Standalone 4-digit calendar year
    re.compile(r"\b20[0-9]{2}\b"),
)

# Explicit unsupported currencies (with numeric amount attached)
_UNSUPPORTED_CURRENCY_EXPR = re.compile(
    r"(?:(?:\$|€|£|¥|\b(?:USD|EUR|GBP|JPY|AUD|CAD|SGD|AED))\s*[+-]?[0-9,]+(?:\.[0-9]+)?)"
    r"|(?:[+-]?[0-9,]+(?:\.[0-9]+)?\s*\b(?:USD|EUR|GBP|JPY|AUD|CAD|SGD|AED|dollars?|euros?|pounds?)\b)",
    re.I,
)

# Explicit INR money token: ₹450.50, -₹500, Rs. 450.50, INR 1,50,000.75, 1500 rupees
_EXPLICIT_INR_RE = re.compile(
    r"(?:(?<![A-Za-z0-9.])(?P<pre_sign>[+-]\s*)?(?P<sym>₹|Rs\.?|INR)\s*(?P<num1>[+-]?[0-9][0-9,]*(?:\.[0-9]+)?))"
    r"|(?:(?P<num2>[+-]?[0-9][0-9,]*(?:\.[0-9]+)?)\s*(?P<suf>rupees?|rs\.?|inr)\b)",
    re.I,
)

# Context-anchored bare numbers cleanly representing INR amounts in natural finance commands
_CONTEXT_AMOUNT_RE = re.compile(
    r"\b(?:budget|cap|limit|amount|expense|income|refund|spend|spent|paid|pay|cost|add|log|record|set|update|change|increase|decrease|to|of|above|over|under|below|between|and|for)\s+"
    r"(?:₹|Rs\.?|INR\s+)?(?P<num>[+-]?[0-9][0-9,]*(?:\.[0-9]+)?)\b",
    re.I,
)


def _mask_non_money(text: str) -> str:
    """Replace non-monetary numeric tokens with spaces while preserving string offsets."""
    chars = list(text)
    for pat in _NON_MONEY_SPANS:
        for m in pat.finditer(text):
            for idx in range(m.start(), m.end()):
                chars[idx] = " "
    return "".join(chars)


@dataclass(frozen=True, slots=True)
class ExtractedMoney:
    raw_text: str
    paise: int
    canonical_inr: str
    formatted_inr: str
    start: int
    end: int
    explicit_currency: bool


@dataclass(slots=True)
class MonetaryExtractionResult:
    amounts: list[ExtractedMoney] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class WriteAmountResolution:
    status: Literal["ok", "missing", "ambiguous", "invalid"]
    paise: int | None
    canonical_inr: str | None
    formatted_inr: str | None
    message: str | None = None
    candidates: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AmountReconciliation:
    status: Literal["matched", "corrected", "clarification_needed", "invalid"]
    canonical_inr: str | None
    paise: int | None
    proposed_paise: int | None
    reason: str | None = None


def extract_monetary_expressions(text: str) -> MonetaryExtractionResult:
    """Extract and strictly validate all INR monetary expressions in natural-language text."""
    result = MonetaryExtractionResult()
    if not text or not text.strip():
        return result

    masked = _mask_non_money(text)

    for bad_m in _UNSUPPORTED_CURRENCY_EXPR.finditer(masked):
        result.errors.append(
            f"Unsupported currency expression '{bad_m.group(0).strip()}'. FinPilot AI supports INR only."
        )

    consumed_ranges: list[tuple[int, int]] = []

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= cs or s >= ce) for cs, ce in consumed_ranges)

    # Pass 1: explicit currency markers (₹, Rs., INR, rupees)
    for m in _EXPLICIT_INR_RE.finditer(masked):
        s, e = m.span()
        consumed_ranges.append((s, e))
        pre_sign = (m.group("pre_sign") or "").strip()
        num_str = pre_sign + (m.group("num1") or m.group("num2") or "")
        try:
            paise = parse_inr_to_paise(num_str)
            result.amounts.append(
                ExtractedMoney(
                    raw_text=m.group(0).strip(),
                    paise=paise,
                    canonical_inr=format_paise_plain(paise),
                    formatted_inr=format_inr(paise),
                    start=s,
                    end=e,
                    explicit_currency=True,
                )
            )
        except MoneyValidationError as exc:
            result.errors.append(f"Invalid amount '{m.group(0).strip()}': {exc}")

    # Pass 2: bare numbers clearly anchored to financial action/filter prepositions
    for m in _CONTEXT_AMOUNT_RE.finditer(masked):
        s, e = m.span("num")
        if _overlaps(s, e):
            continue
        num_str = m.group("num")
        # Avoid capturing partial tokens adjacent to unsupported currency symbols
        if s > 0 and text[s - 1] in ("$", "€", "£", "¥"):
            continue
        consumed_ranges.append((s, e))
        try:
            paise = parse_inr_to_paise(num_str)
            result.amounts.append(
                ExtractedMoney(
                    raw_text=num_str,
                    paise=paise,
                    canonical_inr=format_paise_plain(paise),
                    formatted_inr=format_inr(paise),
                    start=s,
                    end=e,
                    explicit_currency=False,
                )
            )
        except MoneyValidationError as exc:
            result.errors.append(f"Invalid amount '{num_str}': {exc}")

    result.amounts.sort(key=lambda item: item.start)
    return result


def resolve_single_write_amount(text: str) -> WriteAmountResolution:
    """Resolve an unambiguous single monetary amount for a write/budget request."""
    extracted = extract_monetary_expressions(text)
    if extracted.errors:
        return WriteAmountResolution(
            status="invalid",
            paise=None,
            canonical_inr=None,
            formatted_inr=None,
            message=" ".join(extracted.errors),
        )
    if not extracted.amounts:
        return WriteAmountResolution(
            status="missing",
            paise=None,
            canonical_inr=None,
            formatted_inr=None,
            message="Missing unambiguous INR monetary amount.",
        )

    distinct_paise = sorted({a.paise for a in extracted.amounts})
    if len(distinct_paise) > 1:
        cands = tuple(a.formatted_inr for a in extracted.amounts)
        return WriteAmountResolution(
            status="ambiguous",
            paise=None,
            canonical_inr=None,
            formatted_inr=None,
            message=(
                f"Multiple different amounts detected ({', '.join(cands)}). "
                "Please clarify which single INR amount should be used."
            ),
            candidates=cands,
        )

    chosen = extracted.amounts[0]
    return WriteAmountResolution(
        status="ok",
        paise=chosen.paise,
        canonical_inr=chosen.canonical_inr,
        formatted_inr=chosen.formatted_inr,
    )


def reconcile_proposed_write_amount(
    *,
    user_text: str,
    proposed_amount_inr: Any,
    require_explicit_user_amount: bool = True,
) -> AmountReconciliation:
    """Independently compare LLM-proposed amount against deterministic extraction from user_text.

    Never allows an approval with an incorrect unit or guessed amount:
    - If user_text contains invalid/malformed/negative currency, rejects.
    - If user_text contains multiple conflicting amounts, asks for clarification.
    - If user_text has a single unambiguous amount U and model proposed M:
      - U == M -> matched (canonical plain decimal string)
      - U != M -> corrected to U (model arg was wrong, e.g., 45050 vs 450.50), never executes M.
    """
    proposed_paise: int | None = None
    proposed_err: str | None = None
    if proposed_amount_inr is not None:
        try:
            proposed_paise = parse_inr_to_paise(proposed_amount_inr)
        except MoneyValidationError as exc:
            proposed_err = str(exc)

    user_res = resolve_single_write_amount(user_text)
    if user_res.status == "invalid":
        return AmountReconciliation(
            status="invalid",
            canonical_inr=None,
            paise=None,
            proposed_paise=proposed_paise,
            reason=user_res.message,
        )
    if user_res.status == "ambiguous":
        return AmountReconciliation(
            status="clarification_needed",
            canonical_inr=None,
            paise=None,
            proposed_paise=proposed_paise,
            reason=user_res.message,
        )
    if user_res.status == "ok":
        assert user_res.paise is not None and user_res.canonical_inr is not None
        if proposed_paise == user_res.paise:
            return AmountReconciliation(
                status="matched",
                canonical_inr=user_res.canonical_inr,
                paise=user_res.paise,
                proposed_paise=proposed_paise,
            )
        return AmountReconciliation(
            status="corrected",
            canonical_inr=user_res.canonical_inr,
            paise=user_res.paise,
            proposed_paise=proposed_paise,
            reason=(
                f"Model proposed {proposed_amount_inr!r}"
                + (f" ({proposed_err})" if proposed_err else "")
                + f", which disagreed with unambiguous user amount {user_res.formatted_inr}; "
                f"rejected model value and normalized to canonical {user_res.canonical_inr} INR."
            ),
        )

    # User text had no amount (e.g. an explicit follow-up update?); fail safe if required
    if require_explicit_user_amount or proposed_paise is None:
        return AmountReconciliation(
            status="clarification_needed",
            canonical_inr=None,
            paise=None,
            proposed_paise=proposed_paise,
            reason=proposed_err or "Please specify the exact INR amount clearly.",
        )

    assert proposed_paise is not None
    return AmountReconciliation(
        status="matched",
        canonical_inr=format_paise_plain(proposed_paise),
        paise=proposed_paise,
        proposed_paise=proposed_paise,
    )
