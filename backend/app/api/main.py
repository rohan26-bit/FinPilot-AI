# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""FastAPI application entrypoint with strict CORS, size limits, and MCP lifecycle management."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse

from backend.app.api.deps import build_app_services
from backend.app.api.routes_account import router as account_router
from backend.app.api.routes_approvals import router as approvals_router
from backend.app.api.routes_assistant import router as assistant_router
from backend.app.api.routes_auth import router as auth_router
from backend.app.api.routes_finance import router as finance_router
from backend.app.api.routes_level2b import router as level2b_router
from backend.app.api.routes_ops import router as ops_router
from backend.app.api.routes_reports import router as reports_router
from backend.app.config.settings import get_settings
from shared.observability.logging import (
    bind_context,
    configure_logging,
    generate_opaque_id,
    log_event,
    reset_context,
    validate_correlation_id,
)
from shared.observability.metrics import get_metrics_registry
from shared.ocr.processor import MAX_RECEIPT_BYTES, shutdown_ocr_worker

logger = configure_logging("finpilot.host.api")


def create_app() -> FastAPI:
    settings = get_settings()
    settings.validate_runtime_security()
    configure_logging(
        "finpilot",
        level=settings.log_level,
        log_format=settings.log_format,
        log_file_path=settings.log_file_path,
        max_bytes=settings.log_max_bytes,
        backup_count=settings.log_backup_count,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.services = build_app_services()
        try:
            yield
        finally:
            await app.state.services.mcp_manager.shutdown_all()
            await app.state.services.ollama_client.aclose()
            shutdown_ocr_worker(wait=False)

    expose_docs = settings.debug or not settings.is_production
    app = FastAPI(
        title=settings.app_name,
        version="3.0.0",
        lifespan=lifespan,
        docs_url="/docs" if expose_docs else None,
        redoc_url="/redoc" if expose_docs else None,
        openapi_url="/openapi.json" if expose_docs else None,
    )

    allowed_origins = settings.get_allowed_origins(include_backend_loopback=False)
    allowed_hosts = settings.get_allowed_hosts()
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
        expose_headers=["X-Request-ID", "X-Correlation-ID"],
    )

    @app.exception_handler(RequestValidationError)
    async def sanitized_validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Never echo raw `input` values (e.g. rejected passwords or malformed tokens).
        safe_errors = [
            {
                "field": ".".join(str(part) for part in err.get("loc", ()) if part != "body"),
                "message": str(err.get("msg", "Invalid value.")),
            }
            for err in exc.errors()
        ]
        summary = "; ".join(
            f"{e['field']}: {e['message']}" if e["field"] else e["message"]
            for e in safe_errors[:3]
        ) or "Invalid request parameters."
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": summary, "errors": safe_errors},
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "Unhandled API error on %s %s: %s",
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An unexpected server error occurred."},
        )

    @app.middleware("http")
    async def security_and_size_middleware(request: Request, call_next):
        req_id = validate_correlation_id(request.headers.get("x-request-id")) or generate_opaque_id("req")
        corr_id = (
            validate_correlation_id(request.headers.get("x-correlation-id"))
            or generate_opaque_id("fp")
        )
        ctx_tokens = bind_context(request_id=req_id, correlation_id=corr_id, operation="http_request")
        metrics = get_metrics_registry()
        metrics.inc_gauge("finpilot_http_active_requests", 1.0)
        t0 = time.perf_counter()

        content_length = request.headers.get("content-length")
        is_receipt_upload = (
            request.method == "POST" and request.url.path == "/api/receipts/upload"
        )
        # Preserve strict 1 MiB limit everywhere except the dedicated receipt upload route (8 MiB + multipart overhead)
        limit_bytes = (
            MAX_RECEIPT_BYTES + 256 * 1024
            if is_receipt_upload
            else settings.max_request_body_bytes
        )
        response = None
        try:
            if content_length:
                try:
                    if int(content_length) > limit_bytes:
                        msg = (
                            "Receipt upload exceeds 8 MiB limit."
                            if is_receipt_upload
                            else "Request payload exceeds 1 MiB limit."
                        )
                        response = JSONResponse(status_code=413, content={"detail": msg})
                except ValueError:
                    response = JSONResponse(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        content={"detail": "Invalid Content-Length header."},
                    )

            if response is None:
                response = await call_next(request)

            response.headers["X-Request-ID"] = req_id
            response.headers["X-Correlation-ID"] = corr_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
            response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
            if request.url.path.startswith("/api/"):
                response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
                if "cache-control" not in response.headers:
                    response.headers["Cache-Control"] = "no-store, private"
            if settings.cookie_secure:
                response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
            return response
        finally:
            dt_ms = (time.perf_counter() - t0) * 1000.0
            metrics.inc_gauge("finpilot_http_active_requests", -1.0)
            route_obj = request.scope.get("route")
            route_tpl = getattr(route_obj, "path", None) or "unmatched"
            status_code = response.status_code if response is not None else 500
            status_cls = f"{status_code // 100}xx"
            # Exclude noisy metrics/health scrape probes from HTTP traffic counters
            if not route_tpl.startswith("/api/ops/"):
                metrics.inc_counter(
                    "finpilot_http_requests_total",
                    method=request.method,
                    route=route_tpl,
                    status_class=status_cls,
                )
                metrics.observe(
                    "finpilot_http_request_duration_ms",
                    dt_ms,
                    method=request.method,
                    route=route_tpl,
                )
                if status_code >= 400:
                    metrics.inc_counter(
                        "finpilot_http_errors_total",
                        method=request.method,
                        route=route_tpl,
                        status_class=status_cls,
                    )
                log_event(
                    logger,
                    "http.request",
                    component="api",
                    http_method=request.method,
                    http_route=route_tpl,
                    status_code=status_code,
                    status_class=status_cls,
                    duration_ms=dt_ms,
                    outcome="ok" if status_code < 400 else "error",
                )
            reset_context(ctx_tokens)

    @app.get("/api/health")
    async def health(request: Request) -> dict[str, object]:
        ollama = await request.app.state.services.ollama_client.health_check()
        return {
            "status": "ok",
            "app": settings.app_name,
            "configured_mcp_servers": request.app.state.services.mcp_manager.list_configured_servers(),
            "ollama": ollama,
        }

    app.include_router(auth_router)
    app.include_router(finance_router)
    app.include_router(approvals_router)
    app.include_router(assistant_router)
    app.include_router(level2b_router)
    app.include_router(reports_router)
    app.include_router(account_router)
    app.include_router(ops_router)
    return app


app = create_app()
