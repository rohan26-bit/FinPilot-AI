# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""AI Finance Assistant and live MCP capability discovery endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.app.api.deps import AppServices, get_services
from backend.app.auth.service import AuthenticatedPrincipal, get_current_principal, require_csrf
from backend.app.security.rate_limit import rate_limiter

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(..., min_length=1, max_length=2000)


@router.post("/chat")
async def assistant_chat(
    body: ChatRequest,
    principal: AuthenticatedPrincipal = Depends(require_csrf),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    rate_limiter.check(f"chat:{principal.user_id}", max_requests=25, window_seconds=60)
    return await services.assistant_service.handle_chat(
        user_id=principal.user_id,
        session_id=principal.session_id,
        user_message=body.message,
    )


@router.get("/history")
async def assistant_history(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    return {
        "messages": services.assistant_service.get_history(
            user_id=principal.user_id, session_id=principal.session_id
        )
    }


@router.get("/capabilities")
async def assistant_capabilities(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    discovery = await services.mcp_manager.discover_all(
        user_id=principal.user_id,
        session_id=principal.session_id,
        tolerate_unavailable=True,
    )
    ollama_status = await services.ollama_client.health_check()
    return {
        "ollama": ollama_status,
        "mcp": discovery,
    }
