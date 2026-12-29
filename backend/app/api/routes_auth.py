# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Authentication endpoints: register, login, logout, and current session profile."""

from __future__ import annotations

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from backend.app.api.deps import AppServices, get_services
from backend.app.auth.service import (
    SESSION_COOKIE_NAME,
    AuthenticatedPrincipal,
    authenticate_and_create_session,
    clear_session_cookie,
    get_current_principal,
    register_user,
    require_csrf,
    revoke_session,
    set_session_cookie,
)
from backend.app.config.settings import get_settings
from backend.app.security.csrf import enforce_allowed_origin
from backend.app.security.rate_limit import rate_limiter

router = APIRouter(prefix="/api/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    email: str = Field(..., min_length=5, max_length=255)
    full_name: str = Field(..., min_length=2, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)


def _client_ip(request: Request) -> str:
    settings = get_settings()
    if settings.trusted_proxy_headers:
        real_ip = (request.headers.get("x-real-ip") or "").strip()
        if real_ip:
            return real_ip[:64]
        fwd = (request.headers.get("x-forwarded-for") or "").strip()
        if fwd:
            return fwd.split(",", 1)[0].strip()[:64]
    return request.client.host if request.client else "127.0.0.1"


def _principal_payload(p: AuthenticatedPrincipal) -> dict[str, object]:
    return {
        "user": {
            "id": p.user_id,
            "email": p.email,
            "full_name": p.full_name,
            "default_currency": p.default_currency,
            "timezone": p.timezone,
        },
        "csrf_token": p.csrf_token,
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
) -> dict[str, object]:
    enforce_allowed_origin(request)
    rate_limiter.check(f"register:{_client_ip(request)}", max_requests=10, window_seconds=60)
    register_user(email=body.email, full_name=body.full_name, password=body.password)
    principal, raw_token = authenticate_and_create_session(
        email=body.email,
        password=body.password,
        user_agent=request.headers.get("user-agent", ""),
        ip_address=_client_ip(request),
    )
    set_session_cookie(response, raw_token)
    return _principal_payload(principal)


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
) -> dict[str, object]:
    enforce_allowed_origin(request)
    ip = _client_ip(request)
    rate_limiter.check(f"login-ip:{ip}", max_requests=60, window_seconds=60)
    rate_limiter.check(
        f"login:{ip}:{body.email.lower()}", max_requests=15, window_seconds=60
    )
    principal, raw_token = authenticate_and_create_session(
        email=body.email,
        password=body.password,
        user_agent=request.headers.get("user-agent", ""),
        ip_address=_client_ip(request),
    )
    set_session_cookie(response, raw_token)
    return _principal_payload(principal)


@router.post("/logout")
async def logout(
    response: Response,
    principal: AuthenticatedPrincipal = Depends(require_csrf),
    services: AppServices = Depends(get_services),
) -> dict[str, str]:
    revoke_session(principal.session_id, principal.user_id)
    services.assistant_service.clear_session_history(
        user_id=principal.user_id, session_id=principal.session_id
    )
    await services.mcp_manager.close_user_session(principal.user_id, principal.session_id)
    clear_session_cookie(response)
    return {"status": "logged_out"}


@router.get("/me")
async def me(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, object]:
    return _principal_payload(principal)


@router.get("/session")
async def check_session(
    finpilot_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> dict[str, object]:
    if not finpilot_session:
        return {"authenticated": False, "user": None, "csrf_token": None}
    try:
        principal = get_current_principal(finpilot_session=finpilot_session)
        return {"authenticated": True, **_principal_payload(principal)}
    except HTTPException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            return {"authenticated": False, "user": None, "csrf_token": None}
        raise
