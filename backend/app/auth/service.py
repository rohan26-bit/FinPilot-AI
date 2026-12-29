# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Authentication service: registration, Argon2id login, HttpOnly sessions, CSRF, and revocation."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Cookie, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import select

from backend.app.config.settings import get_settings
from backend.app.security.audit import write_audit_event
from backend.app.security.csrf import compute_csrf_token, enforce_allowed_origin, verify_csrf_token
from backend.app.security.db import open_host_db
from backend.app.security.passwords import (
    hash_password,
    verify_dummy_password,
    verify_password,
)
from database.models.identity import Session as DbSession
from database.models.identity import User

SESSION_COOKIE_NAME = "finpilot_session"


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    user_id: str
    session_id: str
    email: str
    full_name: str
    default_currency: str
    timezone: str
    csrf_secret: str
    csrf_token: str


def _hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def register_user(
    *,
    email: str,
    full_name: str,
    password: str,
    is_synthetic_demo: bool = False,
) -> User:
    normalized_email = email.strip().lower()
    cleaned_name = full_name.strip()
    if "@" not in normalized_email or len(normalized_email) < 5:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid email address.")
    if len(cleaned_name) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Full name must be at least 2 characters."
        )
    try:
        pw_hash = hash_password(password)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    with open_host_db() as db:
        existing = db.execute(select(User).where(User.email == normalized_email)).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists."
            )
        user = User(
            email=normalized_email,
            full_name=cleaned_name,
            password_hash=pw_hash,
            default_currency="INR",
            timezone="Asia/Kolkata",
            is_active=True,
            is_synthetic_demo=is_synthetic_demo,
        )
        db.add(user)
        db.flush()
        db.refresh(user)
        user_id = str(user.id)

    write_audit_event(
        actor_type="user",
        component="auth",
        event_type="user.registered",
        outcome="success",
        user_id=user_id,
        resource_type="user",
        resource_id=user_id,
        details={"synthetic": is_synthetic_demo},
    )
    return user


def authenticate_and_create_session(
    *,
    email: str,
    password: str,
    user_agent: str = "",
    ip_address: str = "",
) -> tuple[AuthenticatedPrincipal, str]:
    normalized_email = email.strip().lower()
    settings = get_settings()

    with open_host_db() as db:
        user = db.execute(select(User).where(User.email == normalized_email)).scalar_one_or_none()
        if user is None or not user.is_active:
            verify_dummy_password(password)
            write_audit_event(
                actor_type="user",
                component="auth",
                event_type="auth.login",
                outcome="denied",
                user_id=str(user.id) if user else None,
                details={"reason": "invalid_credentials"},
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )
        if not verify_password(user.password_hash, password):
            write_audit_event(
                actor_type="user",
                component="auth",
                event_type="auth.login",
                outcome="denied",
                user_id=str(user.id),
                details={"reason": "invalid_credentials"},
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )

        raw_token = secrets.token_urlsafe(32)
        csrf_secret = secrets.token_hex(32)
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(minutes=settings.session_ttl_minutes)

        db_session = DbSession(
            user_id=user.id,
            token_hash=_hash_session_token(raw_token),
            csrf_secret=csrf_secret,
            user_agent=user_agent[:300],
            ip_address=ip_address[:64],
            expires_at=expires_at,
        )
        db.add(db_session)
        db.flush()
        db.refresh(db_session)

        sid = str(db_session.id)
        uid = str(user.id)
        principal = AuthenticatedPrincipal(
            user_id=uid,
            session_id=sid,
            email=user.email,
            full_name=user.full_name,
            default_currency=user.default_currency,
            timezone=user.timezone,
            csrf_secret=csrf_secret,
            csrf_token=compute_csrf_token(sid, csrf_secret),
        )

    write_audit_event(
        actor_type="user",
        component="auth",
        event_type="auth.login",
        outcome="success",
        user_id=principal.user_id,
        session_id=principal.session_id,
        resource_type="session",
        resource_id=principal.session_id,
    )
    return principal, raw_token


def set_session_cookie(response: Response, raw_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite=settings.cookie_samesite,  # type: ignore[arg-type]
        secure=settings.cookie_secure,
        max_age=settings.session_ttl_minutes * 60,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite=settings.cookie_samesite,  # type: ignore[arg-type]
        secure=settings.cookie_secure,
    )


def revoke_session(session_id: str, user_id: str) -> None:
    now = datetime.now(timezone.utc)
    with open_host_db() as db:
        sess = db.execute(
            select(DbSession).where(
                DbSession.id == uuid.UUID(session_id),
                DbSession.user_id == uuid.UUID(user_id),
            )
        ).scalar_one_or_none()
        if sess is not None and sess.revoked_at is None:
            sess.revoked_at = now

    write_audit_event(
        actor_type="user",
        component="auth",
        event_type="auth.logout",
        outcome="success",
        user_id=user_id,
        session_id=session_id,
        resource_type="session",
        resource_id=session_id,
    )


def get_current_principal(
    finpilot_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> AuthenticatedPrincipal:
    if not finpilot_session or len(finpilot_session) > 256:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    token_hash = _hash_session_token(finpilot_session)
    now = datetime.now(timezone.utc)

    with open_host_db() as db:
        row = db.execute(
            select(DbSession, User)
            .join(User, User.id == DbSession.user_id)
            .where(DbSession.token_hash == token_hash)
        ).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session."
            )
        sess, user = row
        if sess.revoked_at is not None or sess.expires_at <= now or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Session is expired or revoked."
            )
        sid = str(sess.id)
        return AuthenticatedPrincipal(
            user_id=str(user.id),
            session_id=sid,
            email=user.email,
            full_name=user.full_name,
            default_currency=user.default_currency,
            timezone=user.timezone,
            csrf_secret=sess.csrf_secret,
            csrf_token=compute_csrf_token(sid, sess.csrf_secret),
        )


def require_csrf(
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
) -> AuthenticatedPrincipal:
    """Enforce origin check and session-bound CSRF token on state-changing requests."""
    enforce_allowed_origin(request)
    if not verify_csrf_token(principal.session_id, principal.csrf_secret, x_csrf_token):
        write_audit_event(
            actor_type="user",
            component="auth",
            event_type="security.csrf_rejected",
            outcome="denied",
            user_id=principal.user_id,
            session_id=principal.session_id,
            details={"path": str(request.url.path)},
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing or invalid CSRF token.",
        )
    return principal
