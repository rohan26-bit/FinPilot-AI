# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Human-in-the-loop approval lifecycle, parameter canonicalization, and idempotent execution."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select

from backend.app.config.settings import get_settings
from backend.app.host.policy import PolicyRegistry
from backend.app.mcp_clients.client_manager import (
    MCPHostError,
    MCPHostManager,
    MCPServerUnavailableError,
)
from backend.app.security.audit import write_audit_event
from backend.app.security.db import open_host_user_db
from database.models.identity import PendingApproval
from shared.contracts.schemas import ProposedActionDTO
from shared.finance.dates import current_ist_date, parse_iso_date, parse_month_string
from shared.finance.money import (
    MoneyValidationError,
    format_inr,
    format_paise_plain,
    parse_inr_to_paise,
)
from shared.observability.metrics import get_metrics_registry
from shared.redis_store import get_redis_client, get_redis_prefix, mark_redis_failure
from shared.security.tokens import compute_params_hash


def _canonicalize_and_summarize(
    server_name: str,
    tool_name: str,
    raw_params: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], str, uuid.UUID | None, int | None]:
    """Validate and canonicalize parameters to match exact MCP server expectations.

    Returns (tool_call_args, canonical_hash_params, human_summary, target_record_id, target_version).
    """
    if server_name == "transactions" and tool_name == "add_transaction":
        tx_type = str(raw_params.get("tx_type", "expense")).strip().lower()
        if tx_type not in ("income", "expense", "refund"):
            raise HTTPException(status_code=400, detail="tx_type must be income, expense, or refund.")
        try:
            amount_paise = parse_inr_to_paise(raw_params["amount_inr"])
        except (KeyError, MoneyValidationError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid amount_inr: {exc}") from exc
        category_slug = str(raw_params.get("category_slug", "")).strip().lower()
        if not category_slug:
            raise HTTPException(status_code=400, detail="category_slug is required.")
        try:
            occ_date = parse_iso_date(str(raw_params.get("occurred_on") or current_ist_date().isoformat()))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        merchant = str(raw_params.get("merchant") or "").strip()[:160]
        description = str(raw_params.get("description") or "").strip()[:500]
        raw_assoc_id = raw_params.get("associated_transaction_id")
        assoc_id: str | None = None
        if raw_assoc_id is not None and str(raw_assoc_id).strip():
            if tx_type != "refund":
                raise HTTPException(
                    status_code=400,
                    detail="associated_transaction_id is only supported for refunds.",
                )
            try:
                assoc_id = str(uuid.UUID(str(raw_assoc_id).strip()))
            except ValueError as exc:
                raise HTTPException(
                    status_code=400, detail="Invalid associated_transaction_id."
                ) from exc
        source = str(raw_params.get("source") or "assistant")
        if source not in ("manual", "assistant"):
            source = "assistant"

        tool_args = {
            "tx_type": tx_type,
            "amount_inr": format_paise_plain(amount_paise),
            "category_slug": category_slug,
            "occurred_on": occ_date.isoformat(),
            "merchant": merchant,
            "description": description,
            "associated_transaction_id": assoc_id,
            "source": source,
        }
        canonical = {
            "tx_type": tx_type,
            "amount_paise": amount_paise,
            "category_slug": category_slug,
            "occurred_on": occ_date.isoformat(),
            "merchant": merchant,
            "description": description,
            "associated_transaction_id": assoc_id,
            "source": source,
        }
        summary = (
            f"Add {tx_type} of {format_inr(amount_paise)} in '{category_slug}' "
            f"on {occ_date.isoformat()}"
            + (f" ({merchant})" if merchant else "")
        )
        return tool_args, canonical, summary, None, None

    if server_name == "transactions" and tool_name == "update_transaction":
        try:
            tx_uuid = uuid.UUID(str(raw_params["transaction_id"]))
            expected_version = int(raw_params["expected_version"])
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail="Valid transaction_id and expected_version are required.") from exc
        if expected_version < 1:
            raise HTTPException(status_code=400, detail="expected_version must be at least 1.")

        tool_args: dict[str, Any] = {
            "transaction_id": str(tx_uuid),
            "expected_version": expected_version,
        }
        canonical: dict[str, Any] = {
            "transaction_id": str(tx_uuid),
            "expected_version": expected_version,
        }
        parts = []
        if raw_params.get("amount_inr") is not None:
            try:
                amount_paise = parse_inr_to_paise(raw_params["amount_inr"])
            except MoneyValidationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            tool_args["amount_inr"] = format_paise_plain(amount_paise)
            canonical["amount_paise"] = amount_paise
            parts.append(f"amount={format_inr(amount_paise)}")
        if raw_params.get("category_slug") is not None:
            cat = str(raw_params["category_slug"]).strip().lower()
            tool_args["category_slug"] = cat
            canonical["category_slug"] = cat
            parts.append(f"category={cat}")
        if raw_params.get("occurred_on") is not None:
            try:
                d = parse_iso_date(str(raw_params["occurred_on"]))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            tool_args["occurred_on"] = d.isoformat()
            canonical["occurred_on"] = d.isoformat()
            parts.append(f"date={d.isoformat()}")
        if raw_params.get("merchant") is not None:
            m = str(raw_params["merchant"]).strip()[:160]
            tool_args["merchant"] = m
            canonical["merchant"] = m
            parts.append(f"merchant={m}")
        if raw_params.get("description") is not None:
            desc = str(raw_params["description"]).strip()[:500]
            tool_args["description"] = desc
            canonical["description"] = desc
        if raw_params.get("tx_type") is not None:
            t_type = str(raw_params["tx_type"]).strip().lower()
            if t_type not in ("income", "expense", "refund"):
                raise HTTPException(status_code=400, detail="Invalid tx_type.")
            tool_args["tx_type"] = t_type
            canonical["tx_type"] = t_type
            parts.append(f"type={t_type}")

        summary = f"Update transaction {str(tx_uuid)[:8]}… ({', '.join(parts) or 'details'})"
        return tool_args, canonical, summary, tx_uuid, expected_version

    if server_name == "transactions" and tool_name == "categorize_transaction":
        try:
            tx_uuid = uuid.UUID(str(raw_params["transaction_id"]))
            expected_version = int(raw_params["expected_version"])
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail="Valid transaction_id and expected_version are required.") from exc
        if expected_version < 1:
            raise HTTPException(status_code=400, detail="expected_version must be at least 1.")
        cat = str(raw_params.get("category_slug", "")).strip().lower()
        if not cat:
            raise HTTPException(status_code=400, detail="category_slug is required.")
        tool_args = {
            "transaction_id": str(tx_uuid),
            "category_slug": cat,
            "expected_version": expected_version,
        }
        return (
            tool_args,
            dict(tool_args),
            f"Recategorize transaction {str(tx_uuid)[:8]}… to '{cat}'",
            tx_uuid,
            expected_version,
        )

    if server_name == "transactions" and tool_name == "delete_transaction":
        try:
            tx_uuid = uuid.UUID(str(raw_params["transaction_id"]))
            expected_version = int(raw_params["expected_version"])
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail="Valid transaction_id and expected_version are required.") from exc
        if expected_version < 1:
            raise HTTPException(status_code=400, detail="expected_version must be at least 1.")
        tool_args = {
            "transaction_id": str(tx_uuid),
            "expected_version": expected_version,
        }
        return (
            tool_args,
            dict(tool_args),
            f"Delete transaction {str(tx_uuid)[:8]}… (version {expected_version})",
            tx_uuid,
            expected_version,
        )

    if server_name == "transactions" and tool_name == "commit_receipt_transaction":
        try:
            draft_uuid = uuid.UUID(str(raw_params["draft_id"]))
            expected_version = int(raw_params["expected_version"])
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=400, detail="Valid draft_id and expected_version are required."
            ) from exc
        if expected_version < 1:
            raise HTTPException(status_code=400, detail="expected_version must be at least 1.")
        try:
            amount_paise = parse_inr_to_paise(raw_params["amount_inr"])
        except (KeyError, MoneyValidationError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid amount_inr: {exc}") from exc
        cat = str(raw_params.get("category_slug", "")).strip().lower()
        if not cat:
            raise HTTPException(status_code=400, detail="category_slug is required.")
        try:
            occ_date = parse_iso_date(str(raw_params["occurred_on"]))
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid occurred_on: {exc}") from exc
        merchant = str(raw_params.get("merchant") or "").strip()[:160]
        description = str(raw_params.get("description") or "").strip()[:500]
        invoice_id = str(raw_params.get("invoice_id") or "").strip()[:120]
        remember_pref = bool(raw_params.get("remember_merchant_preference", False))

        tool_args = {
            "draft_id": str(draft_uuid),
            "expected_version": expected_version,
            "amount_inr": format_paise_plain(amount_paise),
            "category_slug": cat,
            "occurred_on": occ_date.isoformat(),
            "merchant": merchant,
            "description": description,
            "invoice_id": invoice_id,
            "remember_merchant_preference": remember_pref,
        }
        canonical = {
            "draft_id": str(draft_uuid),
            "expected_version": expected_version,
            "amount_paise": amount_paise,
            "category_slug": cat,
            "occurred_on": occ_date.isoformat(),
            "merchant": merchant,
            "description": description,
            "invoice_id": invoice_id,
            "remember_merchant_preference": remember_pref,
        }
        summary = (
            f"Record receipt expense of {format_inr(amount_paise)} "
            f"({cat}) on {occ_date.isoformat()}"
            + (f" at {merchant}" if merchant else "")
        )
        return tool_args, canonical, summary, draft_uuid, expected_version

    if server_name == "budgets" and tool_name == "create_budget":
        cat = str(raw_params.get("category_slug", "")).strip().lower()
        if not cat:
            raise HTTPException(status_code=400, detail="category_slug is required.")
        try:
            limit_paise = parse_inr_to_paise(raw_params["limit_inr"])
        except (KeyError, MoneyValidationError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid limit_inr: {exc}") from exc
        today = current_ist_date()
        raw_month = str(raw_params.get("month") or f"{today.year:04d}-{today.month:02d}")
        try:
            y, m = parse_month_string(raw_month)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        month_str = f"{y:04d}-{m:02d}"
        notes = str(raw_params.get("notes") or "").strip()[:300]

        tool_args = {
            "category_slug": cat,
            "limit_inr": format_paise_plain(limit_paise),
            "month": month_str,
            "notes": notes,
        }
        canonical = {
            "month": month_str,
            "category_slug": cat,
            "limit_paise": limit_paise,
            "notes": notes,
        }
        summary = f"Create {month_str} budget of {format_inr(limit_paise)} for '{cat}'"
        return tool_args, canonical, summary, None, None

    if server_name == "budgets" and tool_name == "update_budget":
        try:
            budget_uuid = uuid.UUID(str(raw_params["budget_id"]))
            expected_version = int(raw_params["expected_version"])
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail="Valid budget_id and expected_version are required.") from exc
        if expected_version < 1:
            raise HTTPException(status_code=400, detail="expected_version must be at least 1.")
        tool_args = {
            "budget_id": str(budget_uuid),
            "expected_version": expected_version,
        }
        canonical = {
            "budget_id": str(budget_uuid),
            "expected_version": expected_version,
        }
        parts = []
        if raw_params.get("limit_inr") is not None:
            try:
                limit_paise = parse_inr_to_paise(raw_params["limit_inr"])
            except MoneyValidationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            tool_args["limit_inr"] = format_paise_plain(limit_paise)
            canonical["limit_paise"] = limit_paise
            parts.append(f"limit={format_inr(limit_paise)}")
        if raw_params.get("notes") is not None:
            n = str(raw_params["notes"]).strip()[:300]
            tool_args["notes"] = n
            canonical["notes"] = n
        summary = f"Update budget {str(budget_uuid)[:8]}… ({', '.join(parts) or 'notes'})"
        return tool_args, canonical, summary, budget_uuid, expected_version

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"Unsupported mutating action {server_name}.{tool_name}.",
    )


def _to_dto(row: PendingApproval) -> ProposedActionDTO:
    return ProposedActionDTO(
        approval_id=str(row.id),
        operation_id=str(row.operation_id),
        server_name=row.server_name,
        tool_name=row.tool_name,
        action_type=row.action_type,
        summary=row.summary,
        parameters=dict(row.parameters_json.get("tool_args", row.parameters_json)),
        target_record_id=str(row.target_record_id) if row.target_record_id else None,
        target_version=row.target_version,
        status=row.status,  # type: ignore[arg-type]
        expires_at=row.expires_at,
        created_at=row.created_at,
    )


class ApprovalService:
    """Creates, lists, cancels, and executes human-approved financial mutations."""

    def __init__(self, *, policy: PolicyRegistry, mcp_manager: MCPHostManager) -> None:
        self._policy = policy
        self._mcp_manager = mcp_manager
        self._pending_alert_syncs: set[tuple[str, str]] = set()

    def _alert_sync_key(self, user_id: str) -> str:
        return f"{get_redis_prefix()}pending_alert_sync:{user_id}"

    def _queue_alert_sync(self, user_id: str, month_str: str) -> None:
        self._pending_alert_syncs.add((user_id, month_str))
        client = get_redis_client()
        if client is not None:
            try:
                client.sadd(self._alert_sync_key(user_id), month_str)
                client.expire(self._alert_sync_key(user_id), 86400)
            except Exception as exc:
                mark_redis_failure(exc)

    def _clear_alert_sync(self, user_id: str, month_str: str) -> None:
        self._pending_alert_syncs.discard((user_id, month_str))
        client = get_redis_client()
        if client is not None:
            try:
                client.srem(self._alert_sync_key(user_id), month_str)
            except Exception as exc:
                mark_redis_failure(exc)

    def get_pending_alert_syncs(self, user_id: str) -> list[str]:
        months = {m for uid, m in self._pending_alert_syncs if uid == user_id}
        client = get_redis_client()
        if client is not None:
            try:
                members = client.smembers(self._alert_sync_key(user_id))
                months.update(str(m) for m in members)
            except Exception as exc:
                mark_redis_failure(exc)
        return sorted(months)

    async def reconcile_pending_alerts(self, *, user_id: str, session_id: str) -> int:
        """Retry deferred budget alert evaluations after transient Budget MCP server unavailability."""
        months = self.get_pending_alert_syncs(user_id)
        reconciled = 0
        for m_str in months:
            try:
                await self._mcp_manager.call_tool(
                    user_id=user_id,
                    session_id=session_id,
                    server_name="budgets",
                    tool_name="evaluate_budget_alerts",
                    arguments={"month": m_str},
                )
                self._clear_alert_sync(user_id, m_str)
                reconciled += 1
            except Exception:
                pass
        return reconciled

    def create_pending_approval(
        self,
        *,
        user_id: str,
        session_id: str,
        server_name: str,
        tool_name: str,
        raw_params: dict[str, Any],
    ) -> ProposedActionDTO:
        rule = self._policy.get_rule(server_name, tool_name)
        if rule is None or not rule.requires_approval:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{server_name}.{tool_name} is not an approval-gated mutation.",
            )

        tool_args, canonical, summary, target_id, target_version = _canonicalize_and_summarize(
            server_name, tool_name, raw_params
        )
        params_hash = compute_params_hash(canonical)
        settings = get_settings()
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(seconds=settings.approval_ttl_seconds)

        with open_host_user_db(user_id) as db:
            row = PendingApproval(
                user_id=uuid.UUID(user_id),
                session_id=uuid.UUID(session_id),
                server_name=server_name,
                tool_name=tool_name,
                action_type=rule.action_type,
                summary=summary,
                parameters_json={"tool_args": tool_args, "canonical": canonical},
                params_hash=params_hash,
                target_record_id=target_id,
                target_version=target_version,
                status="pending",
                expires_at=expires_at,
            )
            db.add(row)
            db.flush()
            db.refresh(row)
            dto = _to_dto(row)

        write_audit_event(
            actor_type="host",
            component="approvals",
            event_type="approval.created",
            outcome="success",
            user_id=user_id,
            session_id=session_id,
            resource_type="pending_approval",
            resource_id=dto.approval_id,
            details={"server": server_name, "tool": tool_name, "summary": summary},
        )
        get_metrics_registry().inc_counter("finpilot_approvals_total", action="proposed")
        return dto

    def list_approvals(self, *, user_id: str, limit: int = 30) -> list[ProposedActionDTO]:
        now = datetime.now(timezone.utc)
        newly_expired: list[tuple[str, str, str, str]] = []
        with open_host_user_db(user_id) as db:
            rows = (
                db.execute(
                    select(PendingApproval)
                    .where(PendingApproval.user_id == uuid.UUID(user_id))
                    .order_by(PendingApproval.created_at.desc())
                    .limit(limit)
                )
                .scalars()
                .all()
            )
            for row in rows:
                if row.status == "pending" and row.expires_at <= now:
                    row.status = "expired"
                    row.version += 1
                    newly_expired.append(
                        (str(row.id), str(row.session_id), row.server_name, row.tool_name)
                    )
            dtos = [_to_dto(r) for r in rows]

        for app_id, sid, srv, tool in newly_expired:
            get_metrics_registry().inc_counter("finpilot_approvals_total", action="expired")
            write_audit_event(
                actor_type="system",
                component="approvals",
                event_type="approval.expired",
                outcome="cancelled",
                user_id=user_id,
                session_id=sid,
                resource_type="pending_approval",
                resource_id=app_id,
                details={"server": srv, "tool": tool},
            )
        return dtos

    def cancel_approval(self, *, user_id: str, session_id: str, approval_id: str) -> ProposedActionDTO:
        try:
            app_uuid = uuid.UUID(approval_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid approval_id.") from exc

        now = datetime.now(timezone.utc)
        expired_now: tuple[str, str] | None = None
        dto: ProposedActionDTO | None = None
        already_cancelled = False
        with open_host_user_db(user_id) as db:
            row = db.execute(
                select(PendingApproval)
                .where(
                    PendingApproval.id == app_uuid,
                    PendingApproval.user_id == uuid.UUID(user_id),
                )
                .with_for_update()
            ).scalar_one_or_none()
            if row is None:
                raise HTTPException(status_code=404, detail="Approval request not found.")
            if row.status == "executed":
                raise HTTPException(status_code=409, detail="Already executed; cannot cancel.")
            if row.status == "cancelled":
                already_cancelled = True
                dto = _to_dto(row)
            elif row.status == "pending" and row.expires_at <= now:
                row.status = "expired"
                row.version += 1
                expired_now = (row.server_name, row.tool_name)
            elif row.status != "pending":
                raise HTTPException(status_code=409, detail=f"Cannot cancel approval in state {row.status!r}.")
            else:
                row.status = "cancelled"
                row.cancelled_at = now
                row.version += 1
                dto = _to_dto(row)

        if expired_now is not None:
            get_metrics_registry().inc_counter("finpilot_approvals_total", action="expired")
            write_audit_event(
                actor_type="system",
                component="approvals",
                event_type="approval.expired",
                outcome="cancelled",
                user_id=user_id,
                session_id=session_id,
                resource_type="pending_approval",
                resource_id=approval_id,
                details={"server": expired_now[0], "tool": expired_now[1]},
            )
            raise HTTPException(
                status_code=410, detail="Approval has already expired; no change was made."
            )

        assert dto is not None
        if not already_cancelled:
            get_metrics_registry().inc_counter("finpilot_approvals_total", action="cancelled")
            write_audit_event(
                actor_type="user",
                component="approvals",
                event_type="approval.cancelled",
                outcome="cancelled",
                user_id=user_id,
                session_id=session_id,
                resource_type="pending_approval",
                resource_id=approval_id,
                details={"server": dto.server_name, "tool": dto.tool_name},
            )
        return dto

    async def confirm_and_execute(
        self,
        *,
        user_id: str,
        session_id: str,
        approval_id: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        try:
            app_uuid = uuid.UUID(approval_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid approval_id.") from exc

        now = datetime.now(timezone.utc)
        denied_reason: tuple[int, str, str] | None = None
        newly_expired: tuple[str, str] | None = None
        already_expired = False
        already_confirmed_now = False
        effective_idem_key = ""
        server_name = ""
        tool_name = ""
        tool_args: dict[str, Any] = {}

        with open_host_user_db(user_id) as db:
            row = db.execute(
                select(PendingApproval)
                .where(
                    PendingApproval.id == app_uuid,
                    PendingApproval.user_id == uuid.UUID(user_id),
                )
                .with_for_update()
            ).scalar_one_or_none()
            if row is None:
                denied_reason = (404, "Approval request not found.", "not_found_or_unauthorized")
            elif str(row.session_id) != session_id:
                denied_reason = (
                    403,
                    "Approval is bound to a different session and cannot be confirmed here.",
                    "session_mismatch",
                )
            elif row.status == "cancelled":
                raise HTTPException(status_code=409, detail="Approval was cancelled.")
            elif row.status == "failed":
                raise HTTPException(
                    status_code=409,
                    detail="Approval execution previously failed; create a new request.",
                )
            elif row.status == "expired":
                already_expired = True
            elif row.status == "pending" and row.expires_at <= now:
                # Commit expiration state instead of rolling it back via HTTPException!
                row.status = "expired"
                row.version += 1
                newly_expired = (row.server_name, row.tool_name)
            else:
                if row.status == "pending":
                    row.status = "confirmed"
                    row.confirmed_at = now
                    row.version += 1
                    already_confirmed_now = True
                effective_idem_key = idempotency_key or f"op-{row.operation_id}"
                server_name = row.server_name
                tool_name = row.tool_name
                tool_args = dict(row.parameters_json.get("tool_args", {}))

        if denied_reason is not None:
            code, msg, reason = denied_reason
            write_audit_event(
                actor_type="user",
                component="approvals",
                event_type="approval.confirm_denied",
                outcome="denied",
                user_id=user_id,
                session_id=session_id,
                resource_type="pending_approval",
                resource_id=approval_id,
                details={"reason": reason},
            )
            raise HTTPException(status_code=code, detail=msg)

        if newly_expired is not None:
            get_metrics_registry().inc_counter("finpilot_approvals_total", action="expired")
            write_audit_event(
                actor_type="system",
                component="approvals",
                event_type="approval.expired",
                outcome="cancelled",
                user_id=user_id,
                session_id=session_id,
                resource_type="pending_approval",
                resource_id=approval_id,
                details={"server": newly_expired[0], "tool": newly_expired[1]},
            )
            raise HTTPException(
                status_code=410, detail="Approval has expired; create a new request."
            )
        if already_expired:
            raise HTTPException(
                status_code=410, detail="Approval has expired; create a new request."
            )

        if already_confirmed_now:
            get_metrics_registry().inc_counter("finpilot_approvals_total", action="confirmed")
            write_audit_event(
                actor_type="user",
                component="approvals",
                event_type="approval.confirmed",
                outcome="success",
                user_id=user_id,
                session_id=session_id,
                resource_type="pending_approval",
                resource_id=approval_id,
                details={"server": server_name, "tool": tool_name},
            )

        # Execute through genuine MCP client; server independently validates approval & idempotency.
        try:
            result = await self._mcp_manager.call_tool(
                user_id=user_id,
                session_id=session_id,
                server_name=server_name,
                tool_name=tool_name,
                arguments=tool_args,
                meta={
                    "finpilot_approval_id": approval_id,
                    "finpilot_idempotency_key": effective_idem_key,
                },
            )
        except MCPServerUnavailableError as exc:
            # Ambiguous transport failure/timeout: leave status='confirmed' so a retry with the
            # same idempotency_key can safely reconcile against IdempotencyRecord.
            get_metrics_registry().inc_counter("finpilot_approvals_total", action="failed")
            write_audit_event(
                actor_type="host",
                component="approvals",
                event_type="approval.execution_failed",
                outcome="error",
                user_id=user_id,
                session_id=session_id,
                resource_type="pending_approval",
                resource_id=approval_id,
                details={"server": server_name, "tool": tool_name, "reason": "server_unavailable"},
            )
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except MCPHostError as exc:
            get_metrics_registry().inc_counter("finpilot_approvals_total", action="failed")
            with open_host_user_db(user_id) as db:
                failed_row = db.execute(
                    select(PendingApproval)
                    .where(PendingApproval.id == app_uuid)
                    .with_for_update()
                ).scalar_one_or_none()
                if failed_row is not None and failed_row.status == "confirmed":
                    failed_row.status = "failed"
                    failed_row.version += 1
            write_audit_event(
                actor_type="host",
                component="approvals",
                event_type="approval.execution_failed",
                outcome="error",
                user_id=user_id,
                session_id=session_id,
                resource_type="pending_approval",
                resource_id=approval_id,
                details={"server": server_name, "tool": tool_name, "error": str(exc)[:240]},
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        if already_confirmed_now:
            get_metrics_registry().inc_counter("finpilot_approvals_total", action="executed")
        else:
            get_metrics_registry().inc_counter("finpilot_approvals_total", action="reconciled")
        with open_host_user_db(user_id) as db:
            refreshed = db.execute(
                select(PendingApproval).where(PendingApproval.id == app_uuid)
            ).scalar_one()
            dto = _to_dto(refreshed)

        # Keep budget alerts synchronized after any confirmed transaction/refund mutation.
        # If the Budgets server is temporarily unreachable, queue (user_id, month) for automatic
        # idempotent reconciliation on recovery instead of dropping the alert silently.
        if server_name == "transactions":
            tx_obj = result.get("transaction") if isinstance(result, dict) else None
            target_months: set[str] = set()
            tx_month = (
                str(tx_obj.get("occurred_on", ""))[:7]
                if isinstance(tx_obj, dict) and tx_obj.get("occurred_on")
                else str(tool_args.get("occurred_on", ""))[:7]
            )
            if len(tx_month) == 7:
                target_months.add(tx_month)
            if not target_months:
                today = current_ist_date()
                target_months.add(f"{today.year:04d}-{today.month:02d}")

            for m_str in target_months:
                self._queue_alert_sync(user_id, m_str)
            await self.reconcile_pending_alerts(user_id=user_id, session_id=session_id)

        return {
            "approval": dto.model_dump(mode="json"),
            "execution_result": result,
            "idempotency_key": effective_idem_key,
        }
