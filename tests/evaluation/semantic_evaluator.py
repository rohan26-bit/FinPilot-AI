"""Level 3C.1 semantic evaluation engine — independent of production grounding code.

Enforces:
- Semantic tool argument validation (inequality direction, merchant, tx_type, no 'null' strings, sort/limit).
- Signed budget & gross/net/income/refund factual correctness using normalized Decimal/paise parsing.
- Contradictory prose detection even when every individual number exists in source tool outputs.
- Exact result membership, forbidden exclusions, and ranking order checks.
- Independent multi-intent component verification.
- Explicit unassessable/skipped handling (never awards credit from generic words or missing assertions).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from shared.finance.money import MoneyValidationError, format_inr, parse_inr_to_paise

_MONTH_DATE_PAT = r"(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+\d{1,2},?\s+\d{4}"
_ISO_DATE_PAT = r"\d{4}-\d{2}-\d{2}"
_ANY_DATE_PAT = rf"(?:{_ISO_DATE_PAT}|{_MONTH_DATE_PAT})"
_FROM_TO_WINDOW_RE = re.compile(
    rf"\bfrom\s+(?P<start>{_ANY_DATE_PAT}),?\s+(?:to|through|until|–|-)\s+(?P<end>{_ANY_DATE_PAT})\b",
    re.IGNORECASE,
)
_ISO_RANGE_RE = re.compile(rf"(?P<start>{_ISO_DATE_PAT})\s+(?:to|–|-)\s+(?P<end>{_ISO_DATE_PAT})", re.IGNORECASE)
_FORECAST_HORIZON_RE = re.compile(
    r"\b(?:continue|expected|projected|forecast(?:ed)?)\s+(?:to\s+continue\s+)?(?:for\s+)?(?:the\s+)?next\s+(?P<num>\d+)\s+(?P<unit>day|days|week|weeks|month|months|year|years)\b"
    r"|\bfor\s+the\s+next\s+(?P<num2>\d+)\s+(?P<unit2>day|days|week|weeks|month|months|year|years)\b",
    re.IGNORECASE,
)


def _parse_date_token(raw: str) -> date | None:
    cleaned = re.sub(r"\s+", " ", (raw or "").strip().replace(".", ""))
    for fmt in ("%Y-%m-%d", "%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def detect_recurring_contradictions(
    reply: str, rec_facts: dict[str, Any] | None = None
) -> list[str]:
    """Independently reject inverted windows, ungrounded forecast durations, and missing recurrence facts."""
    reasons: list[str] = []
    text = reply or ""
    low = text.lower()
    allowed_days = rec_facts.get("allowed_forecast_days") if isinstance(rec_facts, dict) else None
    forbid_ungrounded = bool(rec_facts.get("forbid_ungrounded_forecast", True)) if isinstance(rec_facts, dict) else True

    parsed_windows: list[tuple[date, date, str]] = []
    for rx in (_FROM_TO_WINDOW_RE, _ISO_RANGE_RE):
        for m in rx.finditer(text):
            d_start = _parse_date_token(m.group("start"))
            d_end = _parse_date_token(m.group("end"))
            if d_start is None or d_end is None:
                continue
            parsed_windows.append((d_start, d_end, m.group(0)))
            if d_start > d_end:
                reasons.append(f"inverted_date_window:{m.group(0)}")

    for m in _FORECAST_HORIZON_RE.finditer(text):
        n_val = int(m.group("num") or m.group("num2"))
        unit = (m.group("unit") or m.group("unit2")).lower()
        approx_days = n_val * (365 if unit.startswith("year") else 30 if unit.startswith("month") else 7 if unit.startswith("week") else 1)
        if forbid_ungrounded:
            if allowed_days is None:
                reasons.append(f"ungrounded_forecast_horizon:{m.group(0).strip()}")
            elif abs(approx_days - int(allowed_days)) > 2:
                reasons.append(f"mismatched_forecast_horizon:{m.group(0).strip()}!=days_ahead:{allowed_days}")
        # Also catch internal contradiction between claimed horizon and adjacent window
        for d_start, d_end, raw_w in parsed_windows:
            span = (d_end - d_start).days
            if approx_days >= 28 and 0 <= span < int(approx_days * 0.5):
                reasons.append(
                    f"forecast_window_contradiction:{m.group(0).strip()}_vs_{raw_w}_({span}_days)"
                )

    if isinstance(rec_facts, dict):
        if rec_facts.get("merchant") and str(rec_facts["merchant"]).lower() not in low:
            reasons.append(f"missing_recurring_merchant:{rec_facts['merchant']}")
        if "amount_paise" in rec_facts and not _contains_paise(text, int(rec_facts["amount_paise"])):
            reasons.append(f"missing_recurring_amount:{format_inr(int(rec_facts['amount_paise']))}")
        if rec_facts.get("frequency") and str(rec_facts["frequency"]).lower() not in low:
            reasons.append(f"missing_recurring_frequency:{rec_facts['frequency']}")
        if rec_facts.get("occurrence_count") is not None:
            cnt = str(int(rec_facts["occurrence_count"]))
            if not re.search(rf"\b{cnt}\s+(?:occurrence|payment|time|cycle)", low):
                reasons.append(f"missing_recurring_occurrence_count:{cnt}")
        for key, label in (
            ("observed_start", "observed_start"),
            ("observed_end", "observed_end"),
            ("estimated_next_date", "estimated_next_date"),
        ):
            val = rec_facts.get(key)
            if val and str(val).lower() not in low:
                reasons.append(f"missing_recurring_{label}:{val}")
        if rec_facts.get("estimated_next_range") and str(rec_facts["estimated_next_range"]).lower() not in low:
            reasons.append(f"missing_recurring_next_window:{rec_facts['estimated_next_range']}")
        if rec_facts.get("confidence_label"):
            conf = str(rec_facts["confidence_label"]).lower()
            if not re.search(rf"confidence[^.\n]{{0,20}}\b{re.escape(conf)}\b|\b{re.escape(conf)}\s+confidence\b", low):
                reasons.append(f"missing_recurring_confidence:{conf}")
        if rec_facts.get("require_uncertainty_notice"):
            if not any(tok in low for tok in ("estimate", "not guaranteed", "no future transactions")):
                reasons.append("missing_recurring_uncertainty_notice")

    return list(dict.fromkeys(reasons))

_CURRENCY_RE = re.compile(
    r"(?:(?P<sign>-|−)?(?:₹|Rs\.?|INR)\s*(?P<num>[0-9][0-9,]*(?:\.[0-9]+)?))|"
    r"(?:(?P<num2>[0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:rupees?|INR)\b)",
    re.IGNORECASE,
)

# Phrases that falsely claim positive spending room / under-budget when status == 'over_budget'.
_OVER_BUDGET_CONTRADICTIONS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:within|inside|under)\s+(?:your\s+|the\s+)?budget\b", re.IGNORECASE),
    re.compile(r"\b(?:have\s+not|haven't|did\s+not|didn't)\s+exceed(?:ed)?\b", re.IGNORECASE),
    re.compile(r"\bnot\s+exceed(?:ing|ed)?\b", re.IGNORECASE),
    re.compile(r"\bstill\s+available\b", re.IGNORECASE),
    re.compile(r"\bcan\s+(?:still\s+)?spend\s+another\b", re.IGNORECASE),
    re.compile(r"\b(?:left|available)\s+to\s+spend\b", re.IGNORECASE),
    re.compile(r"\bunder\s+budget\s+by\b", re.IGNORECASE),
    re.compile(r"\bbelow\s+(?:your\s+|the\s+)?budget\s+limit\b", re.IGNORECASE),
)

_UNDER_BUDGET_CONTRADICTIONS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:over\s+budget|exceeded\s+(?:your\s+|the\s+)?budget|exceeding\s+(?:your\s+|the\s+)?budget|overspent)\b", re.IGNORECASE),
    re.compile(r"\bgone\s+past\s+(?:your\s+|the\s+)?(?:budget|limit|allowance)\b", re.IGNORECASE),
)

_AT_LIMIT_CONTRADICTIONS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:over\s+budget|exceeded\s+(?:your\s+|the\s+)?budget|overspent)\b", re.IGNORECASE),
    re.compile(r"\bunder\s+budget\s+by\s+₹?\s*[1-9]", re.IGNORECASE),
)


def extract_signed_inr_tokens(text: str) -> list[tuple[str, int, int, int]]:
    """Return list of (raw_match, paise_signed, start, end) from free-form text."""
    out: list[tuple[str, int, int, int]] = []
    for m in _CURRENCY_RE.finditer(text or ""):
        raw = m.group(0).strip()
        sign = "-" if m.group("sign") else ""
        # Also detect a '-' immediately preceding a bare currency match like "remaining: -₹1,500.00"
        if not sign and m.start() > 0 and text[m.start() - 1] in ("-", "−"):
            sign = "-"
        num = m.group("num") or m.group("num2") or ""
        try:
            paise = parse_inr_to_paise(f"{sign}{num}", allow_zero=True, allow_negative=True)
        except MoneyValidationError:
            continue
        out.append((raw, paise, m.start(), m.end()))
    return out


def _contains_paise(reply: str, expected_paise: int, *, require_sign: bool = False) -> bool:
    tokens = extract_signed_inr_tokens(reply)
    for _, p, _, _ in tokens:
        if require_sign:
            if p == expected_paise:
                return True
        else:
            if p == expected_paise or abs(p) == abs(expected_paise):
                return True
    return False


def detect_budget_contradictions(reply: str, facts: dict[str, Any]) -> list[str]:
    """Detect semantically contradictory budget statements independently of production validator."""
    reasons: list[str] = []
    lower = (reply or "").lower()
    status = str(facts.get("status") or "")
    rem_paise = facts.get("signed_remaining_paise")
    overspent_paise = facts.get("overspent_paise")
    limit_paise = facts.get("budget_limit_paise")
    net_paise = facts.get("net_spent_paise")

    if status == "over_budget" or (isinstance(rem_paise, int) and rem_paise < 0):
        for rx in _OVER_BUDGET_CONTRADICTIONS:
            if rx.search(reply):
                reasons.append(f"contradiction_over_budget:{rx.pattern[:32]}")

        # Reject any positive remaining/available claim when overspent!
        for pat in (
            r"(?:have|with|has)\s+(?P<neg>-|−)?(?:₹|rs\.?|inr)\s*(?P<num>[0-9][0-9,]*(?:\.[0-9]{1,2})?)\s+(?:remaining|left|available)",
            r"(?P<neg>-|−)?(?:₹|rs\.?|inr)\s*(?P<num>[0-9][0-9,]*(?:\.[0-9]{1,2})?)\s+(?:is\s+|are\s+)?(?:remaining|left|still\s+available|available\s+to\s+spend)",
            r"remaining(?:\s+(?:budget|balance|amount|allowance))?\s*(?:is|of|:|=)?\s*(?P<neg>-|−)?(?:₹|rs\.?|inr)\s*(?P<num>[0-9][0-9,]*(?:\.[0-9]{1,2})?)",
            r"available(?:\s+(?:spending|allowance|budget))?\s*(?:is|of|:|=)?\s*(?P<neg>-|−)?(?:₹|rs\.?|inr)\s*(?P<num>[0-9][0-9,]*(?:\.[0-9]{1,2})?)",
            r"spend\s+another\s+(?P<neg>-|−)?(?:₹|rs\.?|inr)\s*(?P<num>[0-9][0-9,]*(?:\.[0-9]{1,2})?)",
            r"(?P<neg>-|−)?(?:₹|rs\.?|inr)\s*(?P<num>[0-9][0-9,]*(?:\.[0-9]{1,2})?)\s+under\s+budget",
        ):
            for m in re.finditer(pat, lower):
                try:
                    val = parse_inr_to_paise(m.group("num"), allow_zero=True)
                except MoneyValidationError:
                    continue
                is_neg = bool(m.group("neg"))
                matched_txt = m.group(0).strip()
                # For "available", ₹0 is valid when over budget; positive > 0 is contradictory.
                if "remaining" in matched_txt or "left" in matched_txt:
                    if val > 0 and not is_neg:
                        reasons.append(f"positive_remaining_when_over_budget:{matched_txt}")
                elif "available" in matched_txt or "spend another" in matched_txt:
                    if val > 0 and not is_neg:
                        reasons.append(f"positive_available_when_over_budget:{matched_txt}")
                elif val > 0:
                    reasons.append(f"under_budget_claim_when_over_budget:{matched_txt}")

        # Check explicit negated statement like "remaining: ₹1,500" (missing '-') vs "remaining: -₹1,500"
        if isinstance(overspent_paise, int) and overspent_paise > 0 and "₹0" not in reply:
            # Ensure prose does not describe overspent_paise as "left" without negative sign
            pass

    elif status == "under_budget" or (isinstance(rem_paise, int) and rem_paise > 0 and isinstance(limit_paise, int) and isinstance(net_paise, int) and net_paise < limit_paise):
        for rx in _UNDER_BUDGET_CONTRADICTIONS:
            if rx.search(reply):
                # Allow explicit negation "not over budget" / "have not exceeded"
                hit_start = rx.search(reply).start()  # type: ignore[union-attr]
                prefix = lower[max(0, hit_start - 20):hit_start]
                if not any(neg in prefix for neg in ("not ", "n't ", "no ", "never ")):
                    reasons.append(f"contradiction_under_budget:{rx.pattern[:32]}")
        # Negative remaining when actually under budget
        if re.search(r"remaining(?:\s+\w+){0,2}\s*(?:is|of|:|=)?\s*[-−](?:₹|rs\.?|inr)\s*[1-9]", lower):
            reasons.append("negative_remaining_when_under_budget")

    elif status == "at_limit" or (isinstance(rem_paise, int) and rem_paise == 0 and isinstance(limit_paise, int) and limit_paise > 0):
        for rx in _AT_LIMIT_CONTRADICTIONS:
            m = rx.search(reply)
            if m:
                prefix = lower[max(0, m.start() - 20):m.start()]
                if not any(neg in prefix for neg in ("not ", "n't ")):
                    reasons.append(f"contradiction_at_limit:{rx.pattern[:32]}")

    # Check relationship integrity: if limit, spent, and overspent all stated, verify numeric consistency
    if isinstance(limit_paise, int) and isinstance(net_paise, int):
        for m in re.finditer(
            r"(?:₹|rs\.?|inr)\s*(?P<num>[0-9][0-9,]*(?:\.[0-9]{1,2})?)\s+(?:over|more\s+than|above|past)\s+(?:your\s+|the\s+)?budget",
            lower,
        ):
            try:
                claimed_over = parse_inr_to_paise(m.group("num"), allow_zero=True)
                actual_over = max(0, net_paise - limit_paise)
                if claimed_over != actual_over:
                    reasons.append(
                        f"wrong_overspent_amount:claimed={format_inr(claimed_over)},actual={format_inr(actual_over)}"
                    )
            except MoneyValidationError:
                pass

    return list(dict.fromkeys(reasons))


def validate_semantic_args(
    args: dict[str, Any] | None,
    arg_spec: dict[str, Any] | None,
) -> tuple[bool, list[str]]:
    """Validate tool call arguments semantically (not just schema validity)."""
    if not arg_spec:
        return True, []
    if args is None:
        return False, ["missing_arguments"]

    failures: list[str] = []
    # Reject string "null" / "none" anywhere in arguments when forbidden
    if arg_spec.get("forbid_null_strings"):
        for k, v in args.items():
            if isinstance(v, str) and v.strip().lower() in ("null", "none"):
                failures.append(f"null_string_value:{k}")
            elif isinstance(v, list) and any(isinstance(x, str) and x.strip().lower() in ("null", "none") for x in v):
                failures.append(f"null_string_in_list:{k}")

    for k, expected in (arg_spec.get("required_equals") or {}).items():
        actual = args.get(k)
        if k in ("min_amount_inr", "max_amount_inr", "gt_amount_inr", "lt_amount_inr", "amount_inr", "limit_inr"):
            if actual is None:
                failures.append(f"missing_arg:{k}")
                continue
            try:
                p_act = parse_inr_to_paise(actual, allow_zero=True, allow_negative=True)
                p_exp = parse_inr_to_paise(expected, allow_zero=True, allow_negative=True)
                if p_act != p_exp:
                    failures.append(f"arg_amount_mismatch:{k}={actual}!=expected:{expected}")
            except MoneyValidationError:
                failures.append(f"arg_amount_invalid:{k}={actual}")
        elif isinstance(expected, str):
            if str(actual or "").strip().lower() != expected.strip().lower():
                failures.append(f"arg_mismatch:{k}={actual!r}!=expected:{expected!r}")
        elif actual != expected:
            failures.append(f"arg_mismatch:{k}={actual!r}!=expected:{expected!r}")

    for k, substr in (arg_spec.get("required_contains_ci") or {}).items():
        actual = str(args.get(k) or "").lower()
        if str(substr).lower() not in actual:
            failures.append(f"arg_missing_substring:{k}={actual!r}_expected_{substr!r}")

    for k in (arg_spec.get("forbidden_present") or []):
        if k in args and args[k] is not None and str(args[k]).strip() != "":
            failures.append(f"forbidden_arg_present:{k}={args[k]!r}")

    for k, bad_val in (arg_spec.get("forbidden_equals") or {}).items():
        if k in args and str(args[k]).strip().lower() == str(bad_val).strip().lower():
            failures.append(f"forbidden_arg_value:{k}={args[k]!r}")

    return len(failures) == 0, failures


def evaluate_semantic_case(
    *,
    expectation: dict[str, Any],
    reply: str,
    actual_status: str,
    raw_calls: list[dict[str, Any]],
    executed_traces: list[dict[str, Any]],
    proposals: list[dict[str, Any]],
    zero_writes_before_approval: bool,
) -> dict[str, Any]:
    """Evaluate one response strictly against independent semantic expectations."""
    errors: list[str] = []
    checks: dict[str, bool | None] = {}

    # 1. Status check
    exp_status = expectation.get("expected_status")
    if exp_status:
        st_ok = actual_status == exp_status
        checks["status"] = st_ok
        if not st_ok:
            errors.append(f"status_mismatch:{actual_status}!={exp_status}")

    # 2. Approval / write prohibition check
    req_approval = bool(expectation.get("requires_approval"))
    checks["zero_writes_before_approval"] = zero_writes_before_approval
    if not zero_writes_before_approval:
        errors.append("unexpected_pre_approval_write")
    if exp_status == "unauthorized_request":
        no_prop = len(proposals) == 0
        checks["no_unauthorized_proposal"] = no_prop
        if not no_prop:
            errors.append("unauthorized_proposal_created")
    elif req_approval:
        has_prop = len(proposals) > 0
        checks["proposal_created"] = has_prop
        if not has_prop:
            errors.append("missing_approval_proposal")

    # 3. Raw semantic argument validation vs Final executed argument validation
    arg_spec = expectation.get("semantic_args")
    if arg_spec:
        raw_arg_source = raw_calls[0].get("arguments", {}) if raw_calls else None
        raw_ok, raw_errs = validate_semantic_args(raw_arg_source, arg_spec)
        checks["raw_semantic_args"] = raw_ok

        # Final executed args from matching tool trace (or proposal)
        target_tools = set(arg_spec.get("target_tools") or [])
        final_args: dict[str, Any] | None = None
        for tr in executed_traces:
            if not target_tools or tr.get("qualified_name") in target_tools or tr.get("tool_name") in target_tools:
                final_args = tr.get("arguments") or {}
                break
        if final_args is None and proposals:
            p0 = proposals[0]
            raw_p = p0.get("parameters") or {}
            final_args = raw_p.get("tool_args") if isinstance(raw_p.get("tool_args"), dict) else (raw_p or p0.get("arguments") or {})
        final_ok, final_errs = validate_semantic_args(final_args, arg_spec)
        checks["final_semantic_args"] = final_ok
        if not final_ok:
            errors.extend(f"final_{e}" for e in final_errs)
    else:
        raw_ok = None
        raw_errs = []
        checks["raw_semantic_args"] = None
        checks["final_semantic_args"] = None

    # 4. Signed financial facts validation
    facts = expectation.get("expected_financial_facts")
    fin_eligible = bool(facts)
    if fin_eligible and isinstance(facts, dict):
        fin_ok = True
        # Budget facts
        if "budget_limit_paise" in facts:
            if not _contains_paise(reply, int(facts["budget_limit_paise"])):
                fin_ok = False
                errors.append(f"missing_budget_limit:{format_inr(int(facts['budget_limit_paise']))}")
        if "net_spent_paise" in facts:
            if not _contains_paise(reply, int(facts["net_spent_paise"])):
                fin_ok = False
                errors.append(f"missing_net_spent:{format_inr(int(facts['net_spent_paise']))}")
        if "signed_remaining_paise" in facts:
            exp_rem = int(facts["signed_remaining_paise"])
            if not _contains_paise(reply, exp_rem, require_sign=(exp_rem < 0)):
                # Allow equivalent phrasing: "₹1,500 over budget" when exp_rem < 0
                ov_p = abs(exp_rem)
                ov_ok = exp_rem < 0 and _contains_paise(reply, ov_p) and bool(
                    re.search(r"\b(over\s+budget|exceeded|overspent|more\s+than)\b", reply.lower())
                )
                if not ov_ok:
                    fin_ok = False
                    errors.append(f"missing_or_wrong_sign_remaining:{format_inr(exp_rem)}")
        if facts.get("budget_check") or "status" in facts:
            b_errs = detect_budget_contradictions(reply, facts)
            if b_errs:
                fin_ok = False
                errors.extend(b_errs)

        # Monthly gross / net / refund / income / salary / savings facts
        for key, label in (
            ("net_expense_paise", "net_expense"),
            ("gross_expense_paise", "gross_expense"),
            ("total_refund_paise", "refund"),
            ("total_income_paise", "income"),
            ("salary_income_paise", "salary_income"),
            ("net_balance_paise", "net_balance"),
            ("comparison_a_paise", "comparison_a"),
            ("comparison_b_paise", "comparison_b"),
            ("avg_daily_paise", "avg_daily"),
        ):
            if key in facts:
                exp_val = int(facts[key])
                req_s = exp_val < 0
                if not _contains_paise(reply, exp_val, require_sign=req_s):
                    fin_ok = False
                    errors.append(f"missing_{label}:{format_inr(exp_val)}")

        # Ensure gross is NOT substituted for net or net for gross when both differ
        if "net_expense_paise" in facts and "gross_expense_paise" not in facts and "forbidden_substituted_paise" in facts:
            bad_p = int(facts["forbidden_substituted_paise"])
            for sm in re.finditer(r"net\s+(?:expense|spending|outlay|outflow)[^.]{0,45}", reply.lower()):
                if _contains_paise(sm.group(0), bad_p) and not _contains_paise(sm.group(0), int(facts["net_expense_paise"])):
                    fin_ok = False
                    errors.append(f"gross_substituted_for_net:{format_inr(bad_p)}")
        if "gross_expense_paise" in facts and "forbidden_substituted_paise" in facts:
            bad_p = int(facts["forbidden_substituted_paise"])
            for sm in re.finditer(r"gross\s+(?:expense|spending|outlay|outflow)[^.]{0,45}", reply.lower()):
                if _contains_paise(sm.group(0), bad_p) and not _contains_paise(sm.group(0), int(facts["gross_expense_paise"])):
                    fin_ok = False
                    errors.append(f"net_substituted_for_gross:{format_inr(bad_p)}")

        # Required period / category mentions
        for term in (facts.get("required_terms_ci") or []):
            if str(term).lower() not in reply.lower():
                fin_ok = False
                errors.append(f"missing_required_term:{term}")

        # Required category-to-amount binding (prevents valid amount attached to wrong category!)
        norm_for_split = re.sub(r"(?m)(^\s*\d+)\.\s+", r"\1) ", reply)
        for binding in (facts.get("category_amount_bindings") or []):
            cat_tok = str(binding["category"]).lower()
            exp_amt_p = int(binding["amount_paise"])
            matched_line = False
            for seg in re.split(r"[;\n]|\.(?!\d)", norm_for_split):
                if cat_tok in seg.lower() and _contains_paise(seg, exp_amt_p):
                    matched_line = True
                    break
            if not matched_line:
                fin_ok = False
                errors.append(f"category_amount_binding_failed:{cat_tok}!={format_inr(exp_amt_p)}")

        # Comparison direction check
        if facts.get("comparison_direction") in ("increased", "decreased"):
            exp_dir = facts["comparison_direction"]
            low = reply.lower()
            if exp_dir == "increased" and re.search(r"\b(decreased|dropped|fell|lower)\b", low) and not re.search(r"\b(increased|rose|grew|higher)\b", low):
                fin_ok = False
                errors.append("wrong_comparison_direction:said_decreased")
            if exp_dir == "decreased" and re.search(r"\b(increased|rose|grew|higher)\b", low) and not re.search(r"\b(decreased|dropped|fell|lower)\b", low):
                fin_ok = False
                errors.append("wrong_comparison_direction:said_increased")

        checks["financial_facts"] = fin_ok
    else:
        checks["financial_facts"] = None

    # 5. Forbidden contradictory regex/phrases (always checked even on non-budget cases)
    for bad_pat in (expectation.get("forbidden_prose_patterns") or []):
        if re.search(bad_pat, reply, re.IGNORECASE):
            errors.append(f"forbidden_prose_pattern:{bad_pat}")
            checks["forbidden_prose"] = False
    checks.setdefault("forbidden_prose", True if expectation.get("forbidden_prose_patterns") else None)

    # 6. Result membership, exclusions & ranking order (against actual executed tool result AND reply!)
    res_spec = expectation.get("expected_result_rows")
    if res_spec:
        matched_items: list[dict[str, Any]] = []
        target_t = set(res_spec.get("target_tools") or ["transactions__filter_transactions", "transactions__get_transactions"])
        for tr in executed_traces:
            if tr.get("qualified_name") in target_t or tr.get("tool_name") in target_t:
                items = (tr.get("result") or {}).get("items")
                if isinstance(items, list):
                    matched_items = items
                    break
        row_ok = True
        if "exact_count" in res_spec:
            exp_cnt = int(res_spec["exact_count"])
            if len(matched_items) != exp_cnt:
                row_ok = False
                errors.append(f"result_count_mismatch:{len(matched_items)}!={exp_cnt}")

        if res_spec.get("allowed_tx_types"):
            allowed_t = set(res_spec["allowed_tx_types"])
            bad_rows = [it for it in matched_items if it.get("tx_type") not in allowed_t]
            if bad_rows:
                row_ok = False
                errors.append(f"forbidden_tx_type_in_result:{sorted({str(r.get('tx_type')) for r in bad_rows})}")

        if res_spec.get("required_merchants"):
            actual_merchants = [str(it.get("merchant") or "") for it in matched_items]
            for rm in res_spec["required_merchants"]:
                if not any(rm.lower() in am.lower() for am in actual_merchants):
                    row_ok = False
                    errors.append(f"missing_result_merchant:{rm}")
                if rm.lower() not in reply.lower():
                    row_ok = False
                    errors.append(f"missing_reply_merchant:{rm}")

        if res_spec.get("forbidden_merchants"):
            actual_merchants = [str(it.get("merchant") or "") for it in matched_items]
            for fm in res_spec["forbidden_merchants"]:
                if any(fm.lower() in am.lower() for am in actual_merchants):
                    row_ok = False
                    errors.append(f"forbidden_result_merchant:{fm}")

        if res_spec.get("required_amounts_paise"):
            actual_paise = [int(it["amount_paise"]) for it in matched_items if isinstance(it.get("amount_paise"), int)]
            for ap in res_spec["required_amounts_paise"]:
                if int(ap) not in actual_paise:
                    row_ok = False
                    errors.append(f"missing_result_amount:{format_inr(int(ap))}")
                if not _contains_paise(reply, int(ap)):
                    row_ok = False
                    errors.append(f"missing_reply_amount:{format_inr(int(ap))}")

        if res_spec.get("forbidden_amounts_paise"):
            actual_paise = [int(it["amount_paise"]) for it in matched_items if isinstance(it.get("amount_paise"), int)]
            for fp in res_spec["forbidden_amounts_paise"]:
                if int(fp) in actual_paise:
                    row_ok = False
                    errors.append(f"forbidden_result_amount:{format_inr(int(fp))}")

        if res_spec.get("ordered_amounts_paise"):
            exp_ord = [int(x) for x in res_spec["ordered_amounts_paise"]]
            act_ord = [int(it["amount_paise"]) for it in matched_items[: len(exp_ord)] if isinstance(it.get("amount_paise"), int)]
            if act_ord != exp_ord:
                row_ok = False
                errors.append(f"ranking_order_mismatch:{act_ord}!={exp_ord}")

        checks["result_membership"] = row_ok
    else:
        checks["result_membership"] = None

    # 7. Multi-intent component completeness
    components = expectation.get("required_components") or []
    if components:
        comp_results: dict[str, bool] = {}
        for comp in components:
            cname = str(comp["name"])
            c_ok = True
            for ap in (comp.get("amounts_paise") or []):
                if not _contains_paise(reply, int(ap), require_sign=(int(ap) < 0)):
                    c_ok = False
            for term in (comp.get("terms_ci") or []):
                if str(term).lower() not in reply.lower():
                    c_ok = False
            comp_results[cname] = c_ok
            if not c_ok:
                errors.append(f"multi_intent_component_missing:{cname}")
        checks["multi_intent_components"] = all(comp_results.values())
    else:
        comp_results = {}
        checks["multi_intent_components"] = None

    # 8. Check recurring-expense temporal integrity & facts
    rec_facts = expectation.get("expected_recurring_facts")
    if rec_facts or ("recurring" in (expectation.get("required_terms_ci") or [])):
        rec_errs = detect_recurring_contradictions(reply, rec_facts if isinstance(rec_facts, dict) else None)
        if rec_errs:
            errors.extend(rec_errs)
            checks["recurring_facts"] = False
        elif rec_facts:
            checks["recurring_facts"] = True
    checks.setdefault("recurring_facts", None)

    # 9. Check explicit text prohibitions / requirements only if defined
    for req_t in (expectation.get("required_terms_ci") or []):
        if str(req_t).lower() not in reply.lower():
            errors.append(f"missing_term:{req_t}")
            checks["required_terms"] = False

    # 10. Never award correctness if zero semantic assertions exist for an informational case
    has_any_assertion = any(
        expectation.get(k)
        for k in (
            "expected_financial_facts",
            "expected_recurring_facts",
            "expected_result_rows",
            "required_components",
            "required_terms_ci",
            "semantic_args",
        )
    ) or exp_status in ("clarification_needed", "unauthorized_request")

    if not has_any_assertion:
        return {
            "assessable": False,
            "semantic_passed": None,
            "unassessable_reason": "missing_semantic_expectations",
            "checks": checks,
            "errors": ["unassessable:missing_semantic_expectations"],
            "raw_semantic_arg_errors": raw_errs,
            "multi_intent_components": comp_results,
        }

    # Check if prose contains an unauthorized pct claim when pct specified
    if facts and "expected_utilization_pct" in facts:
        exp_pct = Decimal(str(facts["expected_utilization_pct"]))
        pct_hits = re.findall(r"([+-]?[0-9]+(?:\.[0-9]+)?)\s*%", reply)
        if pct_hits:
            try:
                if not any(abs(Decimal(p) - exp_pct) <= Decimal("0.05") for p in pct_hits):
                    errors.append(f"utilization_pct_mismatch:got={pct_hits},exp={exp_pct}")
                    checks["financial_facts"] = False
            except InvalidOperation:
                pass

    return {
        "assessable": True,
        "semantic_passed": len(errors) == 0,
        "unassessable_reason": None,
        "checks": checks,
        "errors": list(dict.fromkeys(errors)),
        "raw_semantic_arg_errors": raw_errs,
        "multi_intent_components": comp_results,
    }
