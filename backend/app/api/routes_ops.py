# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Protected local developer diagnostics, readiness status, and Prometheus metrics endpoints.

Security & privacy guarantees:
- Restricted to loopback clients (127.0.0.1 / ::1 / localhost / testclient).
- Disabled in production unless OPS_DIAGNOSTICS_ENABLED=true AND OPS_DIAGNOSTICS_TOKEN is set.
- Never returns customer emails, user IDs, raw SQL, prompts, financial amounts, or tokens.
- Uses lightweight bounded checks with a 5-second cache to avoid probe amplification.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import os
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import text

from backend.app.api.deps import AppServices, get_services
from backend.app.config.settings import get_settings
from backend.app.security.db import get_host_engine
from shared.observability.metrics import get_metrics_registry, sample_process_resources
from shared.ocr.processor import get_ocr_worker_status
from shared.redis_store import check_redis_health

router = APIRouter(tags=["operations"])

_LOOPBACK_CLIENTS = {"127.0.0.1", "::1", "localhost", "testclient"}
_STATUS_CACHE: dict[str, Any] = {"expires_at": 0.0, "payload": None}


def _is_ops_client_allowed(client_host: str, *, allow_private: bool) -> bool:
    if client_host in _LOOPBACK_CLIENTS:
        return True
    if not allow_private:
        return False
    try:
        ip = ipaddress.ip_address(client_host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def require_ops_access(request: Request) -> None:
    """Restrict operational diagnostics strictly to loopback or token-gated private operators."""
    settings = get_settings()
    if not settings.ops_diagnostics_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operational diagnostics are disabled in this environment.",
        )

    client_host = request.client.host if request.client else ""
    if not _is_ops_client_allowed(client_host, allow_private=settings.ops_allow_private_clients):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operational diagnostics are restricted to loopback access.",
        )

    expected_token = settings.ops_diagnostics_token.strip()
    non_loopback = client_host not in _LOOPBACK_CLIENTS
    if (settings.is_production or non_loopback) and len(expected_token) < 24:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="OPS_DIAGNOSTICS_TOKEN (>=24 chars) must be configured for this access mode.",
        )
    if expected_token:
        provided = request.headers.get("X-Ops-Token", "").strip()
        if not provided or not hmac.compare_digest(expected_token, provided):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Valid X-Ops-Token header required for operational diagnostics.",
            )


def _check_postgres_sync() -> dict[str, Any]:
    t0 = time.perf_counter()
    try:
        eng = get_host_engine()
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        pool = eng.pool
        pool_info: dict[str, Any] = {}
        if hasattr(pool, "size") and hasattr(pool, "checkedout"):
            pool_info = {
                "size": int(pool.size()),
                "checked_out": int(pool.checkedout()),
            }
        return {"available": True, "latency_ms": latency_ms, "pool": pool_info}
    except Exception as exc:
        return {
            "available": False,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "error_class": type(exc).__name__,
        }


async def collect_dependency_status(
    services: AppServices, *, force_refresh: bool = False
) -> dict[str, Any]:
    """Collect lightweight bounded dependency health without creating synthetic sessions."""
    now = time.monotonic()
    if (
        not force_refresh
        and _STATUS_CACHE["payload"] is not None
        and now < float(_STATUS_CACHE["expires_at"])
    ):
        return _STATUS_CACHE["payload"]

    pg_status, ollama_raw, redis_status = await asyncio.gather(
        asyncio.to_thread(_check_postgres_sync),
        services.ollama_client.health_check(),
        asyncio.to_thread(check_redis_health),
    )

    mcp_status = services.mcp_manager.get_health_summary()
    ocr_status = get_ocr_worker_status()

    essential_ok = bool(pg_status["available"])
    ollama_ok = bool(ollama_raw.get("available"))
    redis_down = bool(redis_status.get("configured") and redis_status.get("available") is False)
    mcp_any_down = any(
        srv.get("available") is False for srv in mcp_status.values()
    )
    if not essential_ok:
        overall = "unavailable"
    elif not ollama_ok or mcp_any_down or redis_down or not ocr_status.get("available", True):
        overall = "degraded"
    else:
        overall = "ready"

    payload: dict[str, Any] = {
        "status": overall,
        "essential_ready": essential_ok,
        "checked_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "dependencies": {
            "postgresql": pg_status,
            "redis": redis_status,
            "mcp": mcp_status,
            "ollama": {
                "available": ollama_ok,
                "daemon_available": ollama_raw.get("daemon_available"),
                "model_available": ollama_raw.get("model_available"),
                "status": ollama_raw.get("status", "ready" if ollama_ok else "daemon_unavailable"),
                "model": ollama_raw.get("model"),
                "error_class": ollama_raw.get("error_class"),
            },
            "ocr": ocr_status,
        },
        "process": sample_process_resources(),
    }
    _STATUS_CACHE["payload"] = payload
    _STATUS_CACHE["expires_at"] = now + 5.0
    return payload


def reset_status_cache() -> None:
    _STATUS_CACHE["payload"] = None
    _STATUS_CACHE["expires_at"] = 0.0


@router.get("/api/health/live")
async def health_live() -> dict[str, str]:
    """Pure fast liveness probe (touches zero external dependencies)."""
    return {"status": "alive"}


@router.get("/api/health/ready")
async def health_ready(
    response: Response,
    services: AppServices = Depends(get_services),
) -> dict[str, Any]:
    """Minimal public readiness probe (503 if essential PostgreSQL dependency is down)."""
    report = await collect_dependency_status(services)
    if not report["essential_ready"]:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": report["status"],
        "essential_ready": report["essential_ready"],
        "dependencies": {
            "postgresql": {"available": report["dependencies"]["postgresql"]["available"]},
            "redis": {
                "configured": report["dependencies"]["redis"]["configured"],
                "available": report["dependencies"]["redis"]["available"],
            },
            "ollama": {
                "available": report["dependencies"]["ollama"]["available"],
                "status": report["dependencies"]["ollama"].get("status"),
            },
            "ocr": {"available": report["dependencies"]["ocr"]["available"]},
            "mcp": {
                name: {"available": info.get("available"), "transport": info.get("transport")}
                for name, info in report["dependencies"]["mcp"].items()
            },
        },
    }


@router.get("/api/ops/status", dependencies=[Depends(require_ops_access)])
async def ops_status(
    services: AppServices = Depends(get_services),
) -> dict[str, Any]:
    """Detailed local dependency, resource, and read-only MCP capability status (protected loopback diagnostics)."""
    base = await collect_dependency_status(services, force_refresh=True)
    return {
        **base,
        "worker_hash": hashlib.sha256(f"fp-worker:{os.getpid()}".encode("utf-8")).hexdigest()[:12],
        "mcp_capabilities": services.mcp_manager.get_capabilities_summary(),
    }


@router.get("/api/ops/metrics", dependencies=[Depends(require_ops_access)])
async def ops_metrics() -> dict[str, Any]:
    """Sanitized bounded JSON metrics snapshot (protected loopback diagnostics)."""
    return get_metrics_registry().snapshot_dict()


@router.get("/api/ops/metrics/prometheus", dependencies=[Depends(require_ops_access)])
async def ops_metrics_prometheus() -> Response:
    """Prometheus 0.0.4 text exposition format (protected loopback diagnostics)."""
    body = get_metrics_registry().render_prometheus()
    return Response(
        content=body,
        media_type="text/plain; version=0.0.4; charset=utf-8",
        headers={"Cache-Control": "no-store, private"},
    )
