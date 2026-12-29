# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""CSRF token generation/verification and strict Origin enforcement."""

from __future__ import annotations

import hashlib
import hmac
from urllib.parse import urlparse

from fastapi import HTTPException, Request, status

from backend.app.config.settings import get_settings
from backend.app.security.audit import write_audit_event


def compute_csrf_token(session_id: str, csrf_secret: str) -> str:
    """Derive a session-bound HMAC-SHA256 CSRF token."""
    settings = get_settings()
    msg = f"{session_id}:{csrf_secret}".encode("utf-8")
    return hmac.new(settings.session_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_csrf_token(session_id: str, csrf_secret: str, provided_token: str | None) -> bool:
    if not provided_token:
        return False
    expected = compute_csrf_token(session_id, csrf_secret)
    return hmac.compare_digest(expected, provided_token.strip())


def enforce_allowed_origin(request: Request) -> None:
    """Reject cross-origin state-changing browser requests."""
    settings = get_settings()
    allowed_origins = set(settings.get_allowed_origins(include_backend_loopback=True))
    origin = request.headers.get("origin")
    if origin:
        if origin.rstrip("/") not in allowed_origins:
            write_audit_event(
                actor_type="user",
                component="security",
                event_type="security.origin_rejected",
                outcome="denied",
                details={"path": str(request.url.path), "source": "origin_header"},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-origin request rejected.",
            )
        return

    referer = request.headers.get("referer")
    if referer:
        parsed = urlparse(referer)
        ref_origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        if ref_origin not in allowed_origins:
            write_audit_event(
                actor_type="user",
                component="security",
                event_type="security.origin_rejected",
                outcome="denied",
                details={"path": str(request.url.path), "source": "referer_header"},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-origin referer rejected.",
            )
