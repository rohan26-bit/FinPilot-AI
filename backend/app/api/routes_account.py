# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Authenticated account activity history and security management endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from backend.app.api.deps import AppServices, get_services
from backend.app.auth.service import AuthenticatedPrincipal, get_current_principal, require_csrf
from backend.app.security.audit import write_audit_event
from backend.app.security.db import open_host_db
from backend.app.security.passwords import hash_password, verify_password
from backend.app.security.rate_limit import rate_limiter
from database.models.identity import AuditEvent, User
from database.models.identity import Session as DbSession
from shared.security.tokens import redact_sensitive_dict

router = APIRouter(prefix="/api", tags=["account"])

_CATEGORY_TO_COMPONENTS = {
    "transactions": ("transactions",),
    "budgets": ("budgets",),
    "receipts": ("receipts",),
    "reports": ("reports",),
    "approvals": ("approvals",),
    "security": ("auth", "security"),
}


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


def _parse_user_agent(ua: str | None) -> tuple[str, str]:
    """Turn a raw User-Agent string into concise readable (browser, os) labels."""
    raw = (ua or "").strip()
    if not raw:
        return "Web browser", "Unknown device"
    low = raw.lower()
    if "edg/" in low or "edge/" in low:
        browser = "Microsoft Edge"
    elif "chrome/" in low and "edg/" not in low:
        browser = "Chrome"
    elif "firefox/" in low:
        browser = "Firefox"
    elif "safari/" in low and "chrome/" not in low:
        browser = "Safari"
    elif "testclient" in low or "python" in low or "httpx" in low:
        browser = "API client"
    else:
        browser = "Web browser"

    if "windows nt" in low or "windows" in low:
        os_name = "Windows"
    elif "mac os x" in low or "macintosh" in low:
        os_name = "macOS"
    elif "iphone" in low or "ipad" in low:
        os_name = "iOS"
    elif "android" in low:
        os_name = "Android"
    elif "linux" in low:
        os_name = "Linux"
    else:
        os_name = "Unknown OS"
    return browser, os_name


def _human_label(event_type: str) -> str:
    mapping = {
        "user.registered": "Account created",
        "auth.login": "Sign-in attempt",
        "auth.logout": "Signed out",
        "auth.password_changed": "Password updated",
        "auth.sessions_revoked": "Other sessions revoked",
        "security.csrf_rejected": "Request security check rejected",
        "security.origin_rejected": "Cross-origin request rejected",
        "report.exported_pdf": "Monthly PDF report downloaded",
        "report.exported_xlsx": "Monthly Excel report downloaded",
        "report.export_failed": "Monthly report export failed",
        "receipt.upload_succeeded": "Receipt scanned to draft",
        "receipt.upload_rejected": "Receipt upload rejected",
        "receipt.upload_failed": "Receipt processing failed",
        "approval.created": "Financial action awaiting approval",
        "approval.confirmed": "Financial action approved",
        "approval.cancelled": "Financial action cancelled",
        "approval.expired": "Approval request expired",
        "approval.execution_failed": "Financial action failed",
        "approval.confirm_denied": "Approval confirmation denied",
        "auth.password_change_failed": "Password update denied",
    }
    if event_type in mapping:
        return mapping[event_type]
    return event_type.replace(".", " · ").replace("_", " ").title()


_INTERNAL_DETAIL_KEYS = (
    "email",
    "ip_address",
    "user_agent",
    "token",
    "password",
    "operation_id",
    "approval_id",
    "session_id",
    "user_id",
    "request_id",
    "idempotency_key",
    "fallback_used",
    "fallback_reason",
    "grounded_override",
    "correlation_id",
    "params",
)


def _readable_summary(event_type: str, component: str, details: dict[str, Any]) -> str:
    if event_type == "report.exported_pdf":
        return f"PDF report for {details.get('month', 'selected month')}"
    if event_type == "report.exported_xlsx":
        return f"Excel workbook for {details.get('month', 'selected month')}"
    if event_type == "report.export_failed":
        return f"Export failed for {details.get('month', 'selected month')}"
    if event_type == "auth.sessions_revoked":
        cnt = int(details.get("revoked_count", 0) or 0)
        noun = "session" if cnt == 1 else "sessions"
        return f"Signed out {cnt} other {noun}"
    if event_type in ("approval.created", "approval.confirmed", "approval.cancelled", "approval.expired", "approval.execution_failed"):
        tool = str(details.get("tool_name") or details.get("tool") or "").replace("_", " ").strip()
        if tool:
            return tool.capitalize()
    if event_type == "approval.confirm_denied":
        return "Confirmation blocked by authorization policy"
    if event_type == "auth.login":
        return "Browser session sign-in"
    if event_type == "auth.logout":
        return "Session closed"
    if event_type == "auth.password_changed":
        return "Other sessions signed out automatically"
    if event_type == "auth.password_change_failed":
        return "Current password verification failed"
    if event_type == "receipt.upload_succeeded":
        return f"Scanned {str(details.get('file_kind') or 'file').upper()} draft"
    if event_type == "receipt.upload_rejected":
        reason = str(details.get("reason") or details.get("error") or "Unsupported or invalid file")
        return reason[:90]
    if event_type == "receipt.upload_failed":
        return "Local receipt processing did not complete"
    if component == "security" or event_type.startswith("security."):
        return "Blocked request failed security check"
    return ""


@router.get("/activity")
async def list_user_activity(
    category: str = Query(default="all", pattern="^(all|transactions|budgets|receipts|reports|approvals|security)$"),
    outcome: str = Query(default="all", pattern="^(all|success|denied|error|cancelled)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    user_uuid = uuid.UUID(principal.user_id)
    filters = [AuditEvent.user_id == user_uuid]
    if category != "all":
        comps = _CATEGORY_TO_COMPONENTS.get(category, ())
        if comps:
            filters.append(AuditEvent.component.in_(comps))
    if outcome != "all":
        filters.append(AuditEvent.outcome == outcome)

    with open_host_db() as db:
        total = int(
            db.execute(select(func.count(AuditEvent.id)).where(*filters)).scalar_one()
        )
        rows = (
            db.execute(
                select(AuditEvent)
                .where(*filters)
                .order_by(AuditEvent.created_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            .scalars()
            .all()
        )
        items = []
        for r in rows:
            safe_details = redact_sensitive_dict(r.details_json or {})
            for drop_k in _INTERNAL_DETAIL_KEYS:
                safe_details.pop(drop_k, None)
            items.append(
                {
                    "id": str(r.id),
                    "created_at": r.created_at.isoformat(),
                    "component": r.component,
                    "event_type": r.event_type,
                    "label": _human_label(r.event_type),
                    "summary": _readable_summary(r.event_type, r.component, safe_details),
                    "resource_type": r.resource_type,
                    "outcome": r.outcome,
                    "details": safe_details,
                }
            )
    return {
        "items": items,
        "total_count": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    }


@router.get("/auth/sessions")
async def list_active_sessions(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    user_uuid = uuid.UUID(principal.user_id)
    with open_host_db() as db:
        rows = (
            db.execute(
                select(DbSession)
                .where(
                    DbSession.user_id == user_uuid,
                    DbSession.revoked_at.is_(None),
                    DbSession.expires_at > now,
                )
                .order_by(DbSession.created_at.desc())
            )
            .scalars()
            .all()
        )
        sessions = []
        for s in rows:
            browser, os_name = _parse_user_agent(s.user_agent)
            sessions.append(
                {
                    "id": str(s.id),
                    "is_current": str(s.id) == principal.session_id,
                    "created_at": s.created_at.isoformat(),
                    "expires_at": s.expires_at.isoformat(),
                    "browser": browser,
                    "os": os_name,
                    "device_label": f"{browser} on {os_name}",
                    "user_agent": f"{browser} on {os_name}",
                }
            )
    return {"sessions": sessions, "active_count": len(sessions)}


@router.post("/auth/sessions/revoke-others")
async def revoke_other_sessions(
    principal: AuthenticatedPrincipal = Depends(require_csrf),
    services: AppServices = Depends(get_services),
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    user_uuid = uuid.UUID(principal.user_id)
    current_sid = uuid.UUID(principal.session_id)
    revoked_count = 0
    with open_host_db() as db:
        rows = (
            db.execute(
                select(DbSession).where(
                    DbSession.user_id == user_uuid,
                    DbSession.id != current_sid,
                    DbSession.revoked_at.is_(None),
                )
            )
            .scalars()
            .all()
        )
        for s in rows:
            s.revoked_at = now
            revoked_count += 1
    services.assistant_service.clear_other_session_histories(
        user_id=principal.user_id, keep_session_id=principal.session_id
    )
    await services.mcp_manager.close_other_user_sessions(
        principal.user_id, principal.session_id
    )
    write_audit_event(
        actor_type="user",
        component="auth",
        event_type="auth.sessions_revoked",
        outcome="success",
        user_id=principal.user_id,
        session_id=principal.session_id,
        details={"revoked_count": revoked_count},
    )
    return {"revoked_count": revoked_count}


@router.post("/auth/change-password")
async def change_password(
    body: ChangePasswordRequest,
    principal: AuthenticatedPrincipal = Depends(require_csrf),
    services: AppServices = Depends(get_services),
) -> dict[str, str]:
    rate_limiter.check(f"change-pw:{principal.user_id}", max_requests=10, window_seconds=60)
    if body.new_password == body.current_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must differ from your current password.",
        )
    user_uuid = uuid.UUID(principal.user_id)
    current_sid = uuid.UUID(principal.session_id)
    now = datetime.now(timezone.utc)
    revoked_count = 0
    wrong_current = False
    new_hash_error: str | None = None
    with open_host_db() as db:
        user = db.execute(select(User).where(User.id == user_uuid)).scalar_one_or_none()
        if user is None or not verify_password(user.password_hash, body.current_password):
            wrong_current = True
        else:
            try:
                user.password_hash = hash_password(body.new_password)
            except ValueError as exc:
                new_hash_error = str(exc)
            else:
                # Revoke all other active sessions on password change
                others = (
                    db.execute(
                        select(DbSession).where(
                            DbSession.user_id == user_uuid,
                            DbSession.id != current_sid,
                            DbSession.revoked_at.is_(None),
                        )
                    )
                    .scalars()
                    .all()
                )
                for s in others:
                    s.revoked_at = now
                    revoked_count += 1

    if wrong_current:
        write_audit_event(
            actor_type="user",
            component="auth",
            event_type="auth.password_change_failed",
            outcome="denied",
            user_id=principal.user_id,
            session_id=principal.session_id,
            details={"reason": "incorrect_current_password"},
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect.",
        )
    if new_hash_error is not None:
        raise HTTPException(status_code=400, detail=new_hash_error)

    services.assistant_service.clear_other_session_histories(
        user_id=principal.user_id, keep_session_id=principal.session_id
    )
    await services.mcp_manager.close_other_user_sessions(
        principal.user_id, principal.session_id
    )
    write_audit_event(
        actor_type="user",
        component="auth",
        event_type="auth.password_changed",
        outcome="success",
        user_id=principal.user_id,
        session_id=principal.session_id,
        details={"revoked_other_sessions": revoked_count},
    )
    return {"status": "password_updated"}
