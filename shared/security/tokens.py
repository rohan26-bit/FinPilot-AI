# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Shared security primitives: canonical hashing and scoped MCP identity/approval tokens."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any


class TokenVerificationError(ValueError):
    """Raised when a scoped identity or approval token is invalid, expired, or mis-scoped."""


def canonical_json_dumps(data: Any) -> str:
    """Serialize arbitrary JSON-compatible data deterministically for hashing."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_params_hash(params: dict[str, Any]) -> str:
    """Compute SHA-256 hex digest of canonicalized tool parameters."""
    payload = canonical_json_dumps(params).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


@dataclass(frozen=True, slots=True)
class ScopedIdentityClaims:
    """Verified identity claims bound to a specific user, session, and MCP server audience."""

    user_id: str
    session_id: str
    audience: str
    issued_at: int
    expires_at: int
    jti: str
    token_use: str = "mcp_identity"
    scopes: tuple[str, ...] = ()
    resource: str | None = None


def issue_mcp_identity_token(
    *,
    secret: str,
    user_id: str,
    session_id: str,
    audience: str,
    ttl_seconds: int = 900,
    token_use: str = "mcp_identity",
    scopes: list[str] | tuple[str, ...] | None = None,
    resource: str | None = None,
) -> str:
    """Issue an HMAC-SHA256 signed identity assertion scoped to user, session, server audience, and optional HTTP resource."""
    if not secret or len(secret) < 16:
        raise ValueError("MCP identity secret must be at least 16 characters.")
    now = int(time.time())
    payload: dict[str, Any] = {
        "sub": user_id,
        "sid": session_id,
        "aud": audience,
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": secrets.token_hex(12),
        "use": token_use,
    }
    if scopes is not None:
        payload["scp"] = list(scopes)
    if resource is not None:
        payload["res"] = resource
    encoded_payload = _b64u_encode(canonical_json_dumps(payload).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), encoded_payload.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded_payload}.{_b64u_encode(sig)}"


def verify_mcp_identity_token(
    token: str,
    *,
    secret: str,
    expected_audience: str,
    expected_resource: str | None = None,
    required_scope: str | None = None,
    expected_token_use: str | None = None,
) -> ScopedIdentityClaims:
    """Verify signature, expiration, audience, token use, resource, and scope on an MCP identity assertion."""
    if not token or "." not in token:
        raise TokenVerificationError("Missing or malformed MCP identity token.")
    try:
        encoded_payload, encoded_sig = token.split(".", 1)
        expected_sig = hmac.new(
            secret.encode("utf-8"), encoded_payload.encode("ascii"), hashlib.sha256
        ).digest()
        provided_sig = _b64u_decode(encoded_sig)
        if not hmac.compare_digest(expected_sig, provided_sig):
            raise TokenVerificationError("Invalid MCP identity token signature.")
        payload = json.loads(_b64u_decode(encoded_payload).decode("utf-8"))
    except TokenVerificationError:
        raise
    except Exception as exc:
        raise TokenVerificationError("Corrupted MCP identity token.") from exc

    if payload.get("aud") != expected_audience:
        raise TokenVerificationError(
            f"Token audience mismatch: expected {expected_audience!r}, got {payload.get('aud')!r}."
        )
    token_use = str(payload.get("use") or "mcp_identity")
    if expected_token_use is not None and token_use != expected_token_use:
        raise TokenVerificationError(
            f"Token use mismatch: expected {expected_token_use!r}, got {token_use!r}."
        )
    if expected_resource is not None:
        token_res = str(payload.get("res") or "").rstrip("/")
        if token_res != expected_resource.rstrip("/"):
            raise TokenVerificationError(
                f"Token resource mismatch: expected {expected_resource!r}, got {token_res!r}."
            )
    raw_scopes = tuple(str(s) for s in (payload.get("scp") or []))
    if required_scope is not None and required_scope not in raw_scopes:
        raise TokenVerificationError(f"Missing required scope {required_scope!r}.")

    now = int(time.time())
    exp = int(payload.get("exp", 0))
    if exp <= now:
        raise TokenVerificationError("MCP identity token has expired.")

    user_id = str(payload.get("sub") or "")
    session_id = str(payload.get("sid") or "")
    jti = str(payload.get("jti") or "")
    if not user_id or not session_id or not jti:
        raise TokenVerificationError("Incomplete claims in MCP identity token.")

    return ScopedIdentityClaims(
        user_id=user_id,
        session_id=session_id,
        audience=expected_audience,
        issued_at=int(payload.get("iat", 0)),
        expires_at=exp,
        jti=jti,
        token_use=token_use,
        scopes=raw_scopes,
        resource=payload.get("res"),
    )


def redact_sensitive_dict(data: Any) -> Any:
    """Recursively redact sensitive keys from dictionaries before logging or tracing."""
    sensitive_keys = {
        "password",
        "current_password",
        "new_password",
        "password_hash",
        "token",
        "raw_token",
        "access_token",
        "refresh_token",
        "token_hash",
        "session_token",
        "csrf_token",
        "csrf_secret",
        "secret",
        "api_key",
        "cookie",
        "authorization",
        "finpilot_identity_token",
        "mcp_identity_secret",
        "session_secret",
        "approval_secret",
        "database_url",
        "host_database_url",
        "server_database_url",
        "alembic_database_url",
        "postgres_password",
        "postgres_admin_password",
        "postgres_host_password",
        "postgres_server_password",
        "ocr_text_excerpt",
        "raw_text",
    }
    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            if str(k).lower() in sensitive_keys:
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = redact_sensitive_dict(v)
        return cleaned
    if isinstance(data, list):
        return [redact_sensitive_dict(item) for item in data]
    return data
