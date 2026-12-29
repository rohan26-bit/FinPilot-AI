# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Session-isolated structured multi-turn conversation context for FinPilot AI.

Stores bounded structured context separately from raw conversational prose and treats
persisted merchant/description fields strictly as untrusted data. Evaluated sufficient as
bounded in-process memory for localhost single-process deployment without external Redis.
"""

from __future__ import annotations

import json
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from shared.redis_store import get_redis_client, get_redis_prefix, mark_redis_failure


@dataclass(slots=True)
class SessionFinanceContext:
    user_id: str
    session_id: str
    active_category: str | None = None
    active_category_name: str | None = None
    active_merchant: str | None = None
    active_tx_type: str | None = None
    active_min_amount_inr: str | None = None
    active_max_amount_inr: str | None = None
    active_currency: str = "INR"
    active_month: str | None = None
    active_period_label: str | None = None
    active_transaction_ids: list[str] = field(default_factory=list)
    last_comparison_months: tuple[str, str] | None = None
    last_comparison_dimension: str | None = None  # "total" | "category" | "categories_in_month"
    last_comparison_categories: list[str] = field(default_factory=list)
    last_transactions: list[dict[str, Any]] = field(default_factory=list)
    last_selected_budget: dict[str, Any] | None = None
    last_selected_merchant: str | None = None
    expires_at: float = 0.0
    raw_history: list[dict[str, Any]] = field(default_factory=list)

    def is_expired(self, now_mono: float | None = None) -> bool:
        now = now_mono if now_mono is not None else time.monotonic()
        return self.expires_at > 0 and now >= self.expires_at

    def clear_filter_constraints(self) -> None:
        """Clear filter constraints when switching to an aggregate/total query."""
        self.active_category = None
        self.active_category_name = None
        self.active_merchant = None
        self.active_tx_type = None
        self.active_min_amount_inr = None
        self.active_max_amount_inr = None
        self.active_transaction_ids = []


class ConversationContextStore:
    """Bounded LRU session-isolated store for structured financial follow-up context."""

    def __init__(self, *, max_sessions: int = 50, ttl_seconds: float = 1800.0) -> None:
        self._max_sessions = max_sessions
        self._ttl_seconds = ttl_seconds
        self._sessions: OrderedDict[tuple[str, str], SessionFinanceContext] = OrderedDict()

    def _redis_key(self, user_id: str, session_id: str) -> str:
        return f"{get_redis_prefix()}ctx:{user_id}:{session_id}"

    def _serialize(self, ctx: SessionFinanceContext) -> str:
        return json.dumps(
            {
                "user_id": ctx.user_id,
                "session_id": ctx.session_id,
                "active_category": ctx.active_category,
                "active_category_name": ctx.active_category_name,
                "active_merchant": ctx.active_merchant,
                "active_tx_type": ctx.active_tx_type,
                "active_min_amount_inr": ctx.active_min_amount_inr,
                "active_max_amount_inr": ctx.active_max_amount_inr,
                "active_currency": ctx.active_currency,
                "active_month": ctx.active_month,
                "active_period_label": ctx.active_period_label,
                "active_transaction_ids": list(ctx.active_transaction_ids),
                "last_comparison_months": list(ctx.last_comparison_months) if ctx.last_comparison_months else None,
                "last_comparison_dimension": ctx.last_comparison_dimension,
                "last_comparison_categories": list(ctx.last_comparison_categories),
                "last_transactions": list(ctx.last_transactions),
                "last_selected_budget": ctx.last_selected_budget,
                "last_selected_merchant": ctx.last_selected_merchant,
                "raw_history": list(ctx.raw_history[-12:]),
            }
        )

    def _deserialize(self, payload: str, user_id: str, session_id: str) -> SessionFinanceContext | None:
        try:
            d = json.loads(payload)
        except Exception:
            return None
        if not isinstance(d, dict) or d.get("user_id") != user_id or d.get("session_id") != session_id:
            return None
        cmp_m = d.get("last_comparison_months")
        return SessionFinanceContext(
            user_id=user_id,
            session_id=session_id,
            active_category=d.get("active_category"),
            active_category_name=d.get("active_category_name"),
            active_merchant=d.get("active_merchant"),
            active_tx_type=d.get("active_tx_type"),
            active_min_amount_inr=d.get("active_min_amount_inr"),
            active_max_amount_inr=d.get("active_max_amount_inr"),
            active_currency=str(d.get("active_currency") or "INR"),
            active_month=d.get("active_month"),
            active_period_label=d.get("active_period_label"),
            active_transaction_ids=list(d.get("active_transaction_ids") or []),
            last_comparison_months=(str(cmp_m[0]), str(cmp_m[1])) if isinstance(cmp_m, list) and len(cmp_m) == 2 else None,
            last_comparison_dimension=d.get("last_comparison_dimension"),
            last_comparison_categories=list(d.get("last_comparison_categories") or []),
            last_transactions=list(d.get("last_transactions") or []),
            last_selected_budget=d.get("last_selected_budget"),
            last_selected_merchant=d.get("last_selected_merchant"),
            expires_at=time.monotonic() + self._ttl_seconds,
            raw_history=list(d.get("raw_history") or [])[-12:],
        )

    def _persist(self, ctx: SessionFinanceContext) -> None:
        client = get_redis_client()
        if client is not None:
            try:
                client.set(
                    self._redis_key(ctx.user_id, ctx.session_id),
                    self._serialize(ctx),
                    ex=max(60, int(self._ttl_seconds)),
                )
            except Exception as exc:
                mark_redis_failure(exc)

    def get(self, *, user_id: str, session_id: str) -> SessionFinanceContext | None:
        client = get_redis_client()
        if client is not None:
            try:
                raw = client.get(self._redis_key(user_id, session_id))
                if raw is None:
                    self._sessions.pop((user_id, session_id), None)
                    return None
                loaded = self._deserialize(raw, user_id, session_id)
                if loaded is not None:
                    client.expire(self._redis_key(user_id, session_id), max(60, int(self._ttl_seconds)))
                    self._sessions[(user_id, session_id)] = loaded
                    return loaded
            except Exception as exc:
                mark_redis_failure(exc)

        key = (user_id, session_id)
        ctx = self._sessions.get(key)
        if ctx is None:
            return None
        if ctx.user_id != user_id or ctx.is_expired():
            self._sessions.pop(key, None)
            return None
        self._sessions.move_to_end(key)
        ctx.expires_at = time.monotonic() + self._ttl_seconds
        return ctx

    def get_or_create(self, *, user_id: str, session_id: str) -> SessionFinanceContext:
        ctx = self.get(user_id=user_id, session_id=session_id)
        if ctx is not None:
            return ctx
        if len(self._sessions) >= self._max_sessions:
            self._sessions.popitem(last=False)
        ctx = SessionFinanceContext(
            user_id=user_id,
            session_id=session_id,
            expires_at=time.monotonic() + self._ttl_seconds,
        )
        self._sessions[(user_id, session_id)] = ctx
        return ctx

    def append_turn(self, *, user_id: str, session_id: str, role: str, content: str) -> None:
        ctx = self.get_or_create(user_id=user_id, session_id=session_id)
        ctx.raw_history.append({"role": role, "content": content})
        if len(ctx.raw_history) > 12:
            del ctx.raw_history[:-12]
        self._persist(ctx)

    def get_history(self, *, user_id: str, session_id: str) -> list[dict[str, Any]]:
        ctx = self.get(user_id=user_id, session_id=session_id)
        return list(ctx.raw_history) if ctx is not None else []

    def invalidate_session(self, *, user_id: str, session_id: str) -> None:
        self._sessions.pop((user_id, session_id), None)
        client = get_redis_client()
        if client is not None:
            try:
                client.delete(self._redis_key(user_id, session_id))
            except Exception as exc:
                mark_redis_failure(exc)

    def invalidate_other_sessions(self, *, user_id: str, keep_session_id: str) -> int:
        keys = [k for k in self._sessions if k[0] == user_id and k[1] != keep_session_id]
        for k in keys:
            self._sessions.pop(k, None)
        removed = len(keys)
        client = get_redis_client()
        if client is not None:
            try:
                pattern = f"{get_redis_prefix()}ctx:{user_id}:*"
                keep_key = self._redis_key(user_id, keep_session_id)
                drop_keys = [k for k in client.scan_iter(match=pattern, count=100) if k != keep_key]
                if drop_keys:
                    client.delete(*drop_keys)
                    removed = max(removed, len(drop_keys))
            except Exception as exc:
                mark_redis_failure(exc)
        return removed

    def invalidate_user(self, *, user_id: str) -> None:
        for k in [key for key in self._sessions if key[0] == user_id]:
            self._sessions.pop(k, None)
        client = get_redis_client()
        if client is not None:
            try:
                pattern = f"{get_redis_prefix()}ctx:{user_id}:*"
                drop_keys = list(client.scan_iter(match=pattern, count=100))
                if drop_keys:
                    client.delete(*drop_keys)
            except Exception as exc:
                mark_redis_failure(exc)

    def update_from_traces(
        self,
        *,
        user_id: str,
        session_id: str,
        traces: list[dict[str, Any]],
        comparison_dimension: str | None = None,
        comparison_categories: list[str] | None = None,
        explicit_total_switch: bool | None = None,
        selected_merchant: str | None = None,
    ) -> None:
        """Update structured financial context strictly from verified MCP tool results.

        Explicit new query constraints replace prior unrelated constraints cleanly so
        category-scoped vs total-spending follow-ups never leak stale dimensions.
        """
        ctx = self.get_or_create(user_id=user_id, session_id=session_id)
        if not traces:
            return

        tool_names = [str(tr.get("tool_name") or "") for tr in traces]
        only_aggregate_total = all(
            t in ("get_monthly_expenses", "compare_monthly_expenses", "get_top_categories", "generate_monthly_report")
            for t in tool_names
            if t
        )

        # Update currency from verified outputs
        for tr in traces:
            res = tr.get("result") or {}
            if isinstance(res.get("currency"), str) and res["currency"]:
                ctx.active_currency = str(res["currency"]).upper()

        # If this turn explicitly compared multiple categories within one month
        if comparison_dimension == "categories_in_month" and comparison_categories:
            ctx.last_comparison_dimension = "categories_in_month"
            ctx.last_comparison_categories = list(comparison_categories)
            ctx.active_category = None
            ctx.active_category_name = None

        for tr in traces:
            tool = str(tr.get("tool_name") or "")
            args = tr.get("arguments") or {}
            res = tr.get("result") or {}

            month_val = args.get("month") or res.get("month")
            if not month_val and isinstance(res.get("period"), str) and len(str(res.get("period"))) == 7:
                month_val = res.get("period")
            if isinstance(month_val, str) and len(month_val) == 7:
                prev_m = ctx.active_month
                new_m = str(month_val)
                if prev_m and prev_m != new_m:
                    older, newer = sorted((prev_m, new_m))
                    ctx.last_comparison_months = (older, newer)
                ctx.active_month = new_m

            if tool in ("filter_transactions", "get_transactions"):
                # Replace filter constraints strictly from this call's explicit arguments
                if comparison_dimension != "categories_in_month":
                    if isinstance(args.get("category_slug"), str) and args["category_slug"].strip():
                        ctx.active_category = str(args["category_slug"]).strip().lower()
                        ctx.last_comparison_dimension = "category"
                        ctx.last_comparison_categories = [ctx.active_category]
                    elif isinstance(args.get("category_slugs"), list) and len(args["category_slugs"]) == 1:
                        ctx.active_category = str(args["category_slugs"][0]).strip().lower()
                        ctx.last_comparison_dimension = "category"
                        ctx.last_comparison_categories = [ctx.active_category]
                    elif isinstance(args.get("category_slugs"), list) and len(args["category_slugs"]) >= 2:
                        ctx.active_category = None
                        ctx.active_category_name = None
                        ctx.last_comparison_categories = [str(c).strip().lower() for c in args["category_slugs"]]
                        ctx.last_comparison_dimension = "categories_in_month"
                    elif tool == "filter_transactions" and not args.get("merchant"):
                        ctx.active_category = None
                        ctx.active_category_name = None

                ctx.active_merchant = (
                    str(args["merchant"]).strip()
                    if isinstance(args.get("merchant"), str) and args["merchant"].strip()
                    else None
                )
                ctx.active_tx_type = (
                    str(args["tx_type"]).strip().lower()
                    if isinstance(args.get("tx_type"), str) and args["tx_type"].strip()
                    else None
                )
                ctx.active_min_amount_inr = (
                    str(args["min_amount_inr"])
                    if args.get("min_amount_inr") is not None
                    else None
                )
                ctx.active_max_amount_inr = (
                    str(args["max_amount_inr"])
                    if args.get("max_amount_inr") is not None
                    else None
                )
                if ctx.active_merchant:
                    ctx.last_selected_merchant = ctx.active_merchant

                items = res.get("items") or []
                if isinstance(items, list):
                    sanitized_items = [
                        {
                            "id": it.get("id"),
                            "tx_type": it.get("tx_type"),
                            "amount_paise": it.get("amount_paise"),
                            "amount_inr_formatted": it.get("amount_inr_formatted"),
                            "category_slug": it.get("category_slug"),
                            "category_name": it.get("category_name"),
                            "occurred_on": it.get("occurred_on"),
                            "merchant": it.get("merchant"),
                            "version": it.get("version"),
                        }
                        for it in items[:25]
                        if isinstance(it, dict)
                    ]
                    ctx.last_transactions = sanitized_items
                    ctx.active_transaction_ids = [
                        str(it["id"]) for it in sanitized_items if it.get("id")
                    ]
                    if ctx.active_category and sanitized_items:
                        for it in sanitized_items:
                            if it.get("category_slug") == ctx.active_category and it.get("category_name"):
                                ctx.active_category_name = str(it["category_name"])
                                break
                    merchants = [
                        str(it.get("merchant") or "").strip()
                        for it in sanitized_items
                        if str(it.get("merchant") or "").strip()
                    ]
                    if len(set(merchants)) == 1:
                        ctx.last_selected_merchant = merchants[0]

            elif tool in ("get_budget", "get_remaining_budget", "check_budget_status", "get_budget_summary"):
                if isinstance(res.get("month"), str):
                    ctx.active_month = res.get("month") or ctx.active_month
                selected_b: dict[str, Any] | None = None
                if isinstance(res.get("budget"), dict):
                    selected_b = res["budget"]
                elif isinstance(res.get("budgets"), list):
                    budgets_list = [item for item in res["budgets"] if isinstance(item, dict)]
                    if len(budgets_list) == 1:
                        selected_b = budgets_list[0]
                    elif isinstance(args.get("category_slug"), str):
                        selected_b = next(
                            (item for item in budgets_list if item.get("category_slug") == args["category_slug"]),
                            None,
                        )
                    elif ctx.active_category:
                        selected_b = next(
                            (item for item in budgets_list if item.get("category_slug") == ctx.active_category),
                            None,
                        )
                if selected_b is not None:
                    ctx.active_category = selected_b.get("category_slug") or ctx.active_category
                    ctx.active_category_name = selected_b.get("category_name") or ctx.active_category_name
                    ctx.active_month = selected_b.get("month") or ctx.active_month
                    ctx.last_comparison_dimension = "category"
                    ctx.last_selected_budget = {
                        "id": selected_b.get("id"),
                        "version": selected_b.get("version"),
                        "category_slug": selected_b.get("category_slug"),
                        "category_name": selected_b.get("category_name"),
                        "month": selected_b.get("month"),
                        "limit_inr_formatted": selected_b.get("limit_inr_formatted"),
                    }
                elif res.get("exists") is False and (
                    isinstance(res.get("category_slug"), str) or isinstance(args.get("category_slug"), str)
                ):
                    slug_val = str(res.get("category_slug") or args.get("category_slug")).strip().lower()
                    if slug_val:
                        ctx.active_category = slug_val
                        ctx.active_category_name = (
                            str(res["category_name"]) if res.get("category_name") else slug_val.replace("_", " ").title()
                        )
                        ctx.last_comparison_dimension = "category"
                        ctx.last_comparison_categories = [slug_val]
                        ctx.last_selected_budget = None

            elif tool == "get_monthly_expenses":
                if isinstance(res.get("month"), str):
                    prev_m = ctx.active_month
                    new_m = str(res["month"])
                    if prev_m and prev_m != new_m:
                        older, newer = sorted((prev_m, new_m))
                        ctx.last_comparison_months = (older, newer)
                    ctx.active_month = new_m
                # Clear category constraints on aggregate total query unless caller explicitly marked non-total switch
                if explicit_total_switch is not False and only_aggregate_total and comparison_dimension != "category":
                    ctx.clear_filter_constraints()
                    ctx.last_comparison_dimension = "total"
                    ctx.last_comparison_categories = []

            elif tool == "compare_monthly_expenses":
                ma = res.get("month_a")
                mb = res.get("month_b")
                if isinstance(ma, str) and isinstance(mb, str):
                    ctx.last_comparison_months = (ma, mb)
                    ctx.active_month = mb
                if comparison_dimension == "category" and ctx.active_category:
                    ctx.last_comparison_dimension = "category"
                elif explicit_total_switch is not False and only_aggregate_total and comparison_dimension != "category":
                    ctx.clear_filter_constraints()
                    ctx.last_comparison_dimension = "total"
                    ctx.last_comparison_categories = []

        if selected_merchant and selected_merchant.strip():
            ctx.last_selected_merchant = selected_merchant.strip()

        self._persist(ctx)
