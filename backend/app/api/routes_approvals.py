# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Human approval endpoints: list, confirm, and cancel pending financial mutations."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from backend.app.api.deps import AppServices, get_services
from backend.app.auth.service import AuthenticatedPrincipal, get_current_principal, require_csrf
from backend.app.security.rate_limit import rate_limiter

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


class ConfirmApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str | None = None


@router.get("")
async def list_approvals(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    items = services.approval_service.list_approvals(user_id=principal.user_id)
    return {"items": [item.model_dump(mode="json") for item in items]}


@router.post("/{approval_id}/confirm")
async def confirm_approval(
    approval_id: str,
    body: ConfirmApprovalRequest | None = None,
    principal: AuthenticatedPrincipal = Depends(require_csrf),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    rate_limiter.check(f"confirm:{principal.user_id}", max_requests=30, window_seconds=60)
    res = await services.approval_service.confirm_and_execute(
        user_id=principal.user_id,
        session_id=principal.session_id,
        approval_id=approval_id,
        idempotency_key=body.idempotency_key if body else None,
    )
    if isinstance(res.get("approval"), dict):
        res["approval"]["transport"] = services.mcp_manager.get_server_transport(
            str(res["approval"].get("server_name", ""))
        )
    return res


@router.post("/{approval_id}/cancel")
async def cancel_approval(
    approval_id: str,
    principal: AuthenticatedPrincipal = Depends(require_csrf),
    services: AppServices = Depends(get_services),
) -> dict[str, object]:
    dto = services.approval_service.cancel_approval(
        user_id=principal.user_id,
        session_id=principal.session_id,
        approval_id=approval_id,
    )
    payload = dto.model_dump(mode="json")
    payload["transport"] = services.mcp_manager.get_server_transport(dto.server_name)
    return {"approval": payload}
