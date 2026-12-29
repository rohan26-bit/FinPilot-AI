# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Independent server-side identity, session revocation, approval, and idempotency verification."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.mcpserver import Context
from sqlalchemy import select, text
from sqlalchemy.orm import Session as OrmSession

from database.models.finance import IdempotencyRecord
from database.models.identity import AuditEvent, PendingApproval
from servers.common.db import open_server_transaction
from servers.common.errors import ServerApplicationError
from shared.observability.logging import bind_context, validate_correlation_id
from shared.security.tokens import (
    ScopedIdentityClaims,
    TokenVerificationError,
    compute_params_hash,
    redact_sensitive_dict,
    verify_mcp_identity_token,
)


def _verify_active_db_session(user_id: str, session_id: str) -> None:
    """Verify active user & non-revoked, non-expired session in PostgreSQL."""
    with open_server_transaction(user_id) as db:
        row = db.execute(
            text(
                """
                SELECT s.id, s.user_id, s.expires_at, s.revoked_at, u.is_active
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.id = :sid AND s.user_id = :uid
                """
            ),
            {"sid": uuid.UUID(session_id), "uid": uuid.UUID(user_id)},
        ).mappings().first()

    if row is None:
        raise ServerApplicationError("UNAUTHORIZED", "Session not found for authenticated principal.")
    if not row["is_active"]:
        raise ServerApplicationError("UNAUTHORIZED", "User account is inactive.")
    if row["revoked_at"] is not None:
        raise ServerApplicationError("SESSION_REVOKED", "Session has been revoked.")
    now = datetime.now(timezone.utc)
    if row["expires_at"] <= now:
        raise ServerApplicationError("SESSION_EXPIRED", "Session has expired.")


class FinPilotBearerTokenVerifier(TokenVerifier):
    """Official MCP SDK TokenVerifier validating audience-bound HTTP bearer tokens & active DB sessions."""

    def __init__(self, *, server_name: str, resource_url: str) -> None:
        self.server_name = server_name
        self.resource_url = resource_url.rstrip("/")
        self.required_scope = f"finpilot:mcp:{server_name}"

    async def verify_token(self, token: str) -> AccessToken | None:
        secret = os.environ.get("MCP_IDENTITY_SECRET", "").strip()
        if not secret:
            return None
        try:
            claims = verify_mcp_identity_token(
                token,
                secret=secret,
                expected_audience=self.server_name,
                expected_resource=self.resource_url,
                required_scope=self.required_scope,
                expected_token_use="mcp_http",
            )
            _verify_active_db_session(claims.user_id, claims.session_id)
        except (TokenVerificationError, ServerApplicationError, ValueError):
            return None

        return AccessToken(
            token=token,
            client_id="finpilot-host",
            scopes=list(claims.scopes),
            expires_at=claims.expires_at,
            resource=claims.resource,
            subject=claims.user_id,
            claims={
                "session_id": claims.session_id,
                "audience": claims.audience,
                "iat": claims.issued_at,
                "jti": claims.jti,
                "token_use": claims.token_use,
            },
        )


def authenticate_server_context(expected_audience: str) -> ScopedIdentityClaims:
    """Verify request-scoped HTTP Bearer AccessToken (Streamable HTTP) or process-bound STDIO token."""
    access_token = get_access_token()
    if access_token is not None:
        claims_dict = access_token.claims or {}
        if claims_dict.get("audience") != expected_audience:
            raise ServerApplicationError("UNAUTHORIZED", "Bearer token audience mismatch.")
        user_id = str(access_token.subject or "")
        session_id = str(claims_dict.get("session_id") or "")
        if not user_id or not session_id:
            raise ServerApplicationError("UNAUTHORIZED", "Bearer token missing user/session claims.")
        if access_token.expires_at is not None and access_token.expires_at <= int(datetime.now(timezone.utc).timestamp()):
            raise ServerApplicationError("SESSION_EXPIRED", "Bearer token has expired.")
        _verify_active_db_session(user_id, session_id)
        return ScopedIdentityClaims(
            user_id=user_id,
            session_id=session_id,
            audience=expected_audience,
            issued_at=int(claims_dict.get("iat") or 0),
            expires_at=int(access_token.expires_at or 0),
            jti=str(claims_dict.get("jti") or ""),
            token_use=str(claims_dict.get("token_use") or "mcp_http"),
            scopes=tuple(access_token.scopes),
            resource=access_token.resource,
        )

    transport = os.environ.get("MCP_TRANSPORT", "stdio").strip().lower()
    if transport == "streamable_http":
        raise ServerApplicationError(
            "UNAUTHORIZED", "Missing request-scoped Bearer AccessToken on Streamable HTTP request."
        )

    token = os.environ.get("FINPILOT_IDENTITY_TOKEN", "").strip()
    secret = os.environ.get("MCP_IDENTITY_SECRET", "").strip()
    if not secret:
        raise ServerApplicationError("SERVER_MISCONFIGURED", "MCP_IDENTITY_SECRET is not configured.")
    try:
        claims = verify_mcp_identity_token(
            token,
            secret=secret,
            expected_audience=expected_audience,
            expected_token_use="mcp_identity",
        )
    except TokenVerificationError as exc:
        raise ServerApplicationError("UNAUTHORIZED", str(exc)) from exc

    _verify_active_db_session(claims.user_id, claims.session_id)
    return claims


def bind_mcp_correlation(ctx: Context[Any, Any] | None, *, operation: str | None = None):
    """Extract optional opaque correlation ID from MCP _meta (never used as auth)."""
    cid: str | None = None
    if ctx is not None:
        try:
            meta = ctx.request_context.meta
            if hasattr(meta, "model_dump"):
                meta = meta.model_dump()
            if isinstance(meta, dict):
                cid = validate_correlation_id(str(meta.get("finpilot_correlation_id") or ""))
        except Exception:
            cid = None
    return bind_context(correlation_id=cid, operation=operation)


def extract_approval_metadata(ctx: Context[Any, Any] | None) -> tuple[str, str]:
    """Extract approval_id and idempotency_key exclusively from trusted request _meta."""
    if ctx is None:
        raise ServerApplicationError(
            "APPROVAL_REQUIRED", "Financial modification requires confirmed human approval."
        )
    try:
        meta = ctx.request_context.meta
    except ValueError as exc:
        raise ServerApplicationError(
            "APPROVAL_REQUIRED", "Missing request context for approval verification."
        ) from exc

    if hasattr(meta, "model_dump"):
        meta = meta.model_dump()
    if not isinstance(meta, dict):
        raise ServerApplicationError(
            "APPROVAL_REQUIRED", "Financial modification requires confirmed human approval metadata."
        )

    approval_id = str(meta.get("finpilot_approval_id") or "").strip()
    idempotency_key = str(meta.get("finpilot_idempotency_key") or "").strip()
    if not approval_id or not idempotency_key:
        raise ServerApplicationError(
            "APPROVAL_REQUIRED",
            "Missing approval_id or idempotency_key; financial mutations require explicit human confirmation.",
        )
    return approval_id, idempotency_key


def consume_confirmed_approval(
    db: OrmSession,
    *,
    claims: ScopedIdentityClaims,
    server_name: str,
    tool_name: str,
    canonical_params: dict[str, Any],
    approval_id_str: str,
    idempotency_key: str,
    target_record_id: uuid.UUID | None = None,
    target_version: int | None = None,
) -> tuple[PendingApproval | None, dict[str, Any] | None]:
    """Atomically verify & consume a confirmed approval, or return a cached idempotent result.

    Returns (approval_row, cached_response_if_idempotent_replay).
    """
    try:
        approval_uuid = uuid.UUID(approval_id_str)
    except ValueError as exc:
        raise ServerApplicationError("APPROVAL_INVALID", "Invalid approval_id format.") from exc

    user_uuid = uuid.UUID(claims.user_id)
    params_hash = compute_params_hash(canonical_params)

    # 1. Check existing idempotency record first (e.g., lost-response reconciliation)
    existing_idem = db.execute(
        select(IdempotencyRecord).where(
            IdempotencyRecord.user_id == user_uuid,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
    ).scalar_one_or_none()
    if existing_idem is not None:
        if (
            existing_idem.params_hash != params_hash
            or existing_idem.tool_name != tool_name
            or existing_idem.server_name != server_name
        ):
            raise ServerApplicationError(
                "IDEMPOTENCY_CONFLICT",
                "Idempotency key already used with different operation parameters.",
            )
        return None, dict(existing_idem.response_json)

    # 2. Lock pending_approvals row FOR UPDATE
    approval = db.execute(
        select(PendingApproval)
        .where(PendingApproval.id == approval_uuid)
        .with_for_update()
    ).scalar_one_or_none()

    if approval is None:
        raise ServerApplicationError("APPROVAL_NOT_FOUND", "Approval record not found for user.")
    if str(approval.user_id) != claims.user_id:
        raise ServerApplicationError("UNAUTHORIZED", "Approval belongs to a different user.")
    if str(approval.session_id) != claims.session_id:
        raise ServerApplicationError("APPROVAL_SESSION_MISMATCH", "Approval is bound to another session.")
    if approval.server_name != server_name or approval.tool_name != tool_name:
        raise ServerApplicationError(
            "APPROVAL_TOOL_MISMATCH",
            f"Approval is bound to {approval.server_name}.{approval.tool_name}, not {server_name}.{tool_name}.",
        )
    if approval.params_hash != params_hash:
        raise ServerApplicationError(
            "APPROVAL_PARAM_MISMATCH",
            "Proposed parameters were altered after approval; re-approval is required.",
        )

    now = datetime.now(timezone.utc)
    if approval.status == "cancelled":
        raise ServerApplicationError("APPROVAL_CANCELLED", "Approval was cancelled by the user.")
    if approval.status == "executed":
        concurrent_idem = db.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == user_uuid,
                IdempotencyRecord.idempotency_key == idempotency_key,
                IdempotencyRecord.approval_id == approval.id,
            )
        ).scalar_one_or_none()
        if concurrent_idem is not None and concurrent_idem.params_hash == params_hash:
            return None, dict(concurrent_idem.response_json)
        raise ServerApplicationError("APPROVAL_REPLAYED", "Approval has already been executed.")
    if approval.status == "expired" or approval.expires_at <= now:
        if approval.status != "expired":
            approval.status = "expired"
        raise ServerApplicationError("APPROVAL_EXPIRED", "Approval has expired; request a new approval.")
    if approval.status != "confirmed":
        raise ServerApplicationError(
            "APPROVAL_NOT_CONFIRMED",
            f"Approval is in state {approval.status!r}; explicit user confirmation is required.",
        )

    if target_record_id is not None and approval.target_record_id is not None:
        if approval.target_record_id != target_record_id:
            raise ServerApplicationError("APPROVAL_TARGET_MISMATCH", "Target record mismatch.")
    if target_version is not None and approval.target_version is not None:
        if approval.target_version != target_version:
            raise ServerApplicationError(
                "STALE_RECORD_VERSION",
                f"Record version changed ({approval.target_version} -> {target_version}); refresh and re-approve.",
            )

    approval.status = "executed"
    approval.executed_at = now
    approval.version += 1
    return approval, None


def record_idempotency_and_audit(
    db: OrmSession,
    *,
    claims: ScopedIdentityClaims,
    approval: PendingApproval,
    idempotency_key: str,
    server_name: str,
    tool_name: str,
    canonical_params: dict[str, Any],
    response_payload: dict[str, Any],
    resource_type: str,
    resource_id: str,
) -> None:
    """Persist idempotency record and audit event inside the same financial transaction."""
    db.add(
        IdempotencyRecord(
            user_id=uuid.UUID(claims.user_id),
            idempotency_key=idempotency_key,
            operation_id=approval.operation_id,
            approval_id=approval.id,
            server_name=server_name,
            tool_name=tool_name,
            params_hash=compute_params_hash(canonical_params),
            status="completed",
            response_json=response_payload,
        )
    )
    db.add(
        AuditEvent(
            user_id=uuid.UUID(claims.user_id),
            session_id=uuid.UUID(claims.session_id),
            actor_type="mcp_server",
            component=f"mcp.{server_name}",
            event_type=f"tool.{tool_name}.executed",
            resource_type=resource_type,
            resource_id=resource_id,
            outcome="success",
            details_json=redact_sensitive_dict(
                {
                    "approval_id": str(approval.id),
                    "operation_id": str(approval.operation_id),
                    "idempotency_key": idempotency_key,
                    "params": canonical_params,
                }
            ),
        )
    )
