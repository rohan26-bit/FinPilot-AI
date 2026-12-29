# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Secure loopback Streamable HTTP ASGI builder for independent FinPilot MCP servers."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import time
from collections import defaultdict, deque
from urllib.parse import urlparse

import uvicorn
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from servers.common.auth import FinPilotBearerTokenVerifier
from servers.common.db import validate_mcp_server_runtime_security
from servers.common.mcp_base import FinPilotMCPServer
from shared.observability.logging import (
    bind_context,
    generate_opaque_id,
    log_event,
    reset_context,
    validate_correlation_id,
)

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _private_net_enabled() -> bool:
    return os.environ.get("MCP_ALLOW_PRIVATE_NETWORK", "").strip().lower() in ("1", "true", "yes")


def _is_trusted_client_ip(client_host: str) -> bool:
    if client_host in ("127.0.0.1", "::1", "testclient", "localhost"):
        return True
    if not _private_net_enabled():
        return False
    try:
        ip = ipaddress.ip_address(client_host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def _build_allowed_origins() -> list[str]:
    defaults = [
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:8011",
        "http://localhost:8011",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:5174",
        "http://localhost:5174",
        "http://127.0.0.1:6274",  # MCP Inspector local UI if permitted
        "http://localhost:6274",
    ]
    for env_key in ("FINPILOT_MCP_ALLOWED_ORIGINS", "MCP_ALLOWED_ORIGINS"):
        extra = os.environ.get(env_key, "")
        for item in extra.split(","):
            cleaned = item.strip().rstrip("/")
            if cleaned and cleaned not in defaults:
                defaults.append(cleaned)
    return defaults


def build_streamable_http_app(
    mcp: FinPilotMCPServer,
    *,
    server_name: str,
    host: str = "127.0.0.1",
    port: int,
    streamable_http_path: str = "/mcp",
    max_request_body_bytes: int = 1_048_576,
    rate_limit_per_min: int = 240,
) -> Starlette:
    """Configure official MCP SDK v2 Streamable HTTP app with loopback/private-net, Origin/Host/Bearer controls."""
    cleaned_host = host.strip()
    allow_private = _private_net_enabled()
    if cleaned_host not in LOOPBACK_HOSTS and not (allow_private and cleaned_host == "0.0.0.0"):
        raise ValueError(
            f"HTTP MCP servers must bind only to loopback interfaces (or 0.0.0.0 inside an opted-in private network), refused host {cleaned_host!r}."
        )
    env_rate = os.environ.get("MCP_HTTP_RATE_LIMIT_PER_MIN", "").strip()
    if env_rate:
        try:
            rate_limit_per_min = max(10, int(env_rate))
        except ValueError:
            pass
    http_logger = logging.getLogger(f"finpilot.mcp.{server_name}.http")

    public_host = os.environ.get("MCP_RESOURCE_HOST", cleaned_host if cleaned_host != "0.0.0.0" else "127.0.0.1").strip()
    endpoint_url = f"http://{public_host}:{port}{streamable_http_path}"
    issuer_url = os.environ.get("MCP_ISSUER_URL", "http://127.0.0.1:8000").strip()
    allowed_origins = _build_allowed_origins()
    allowed_hosts = [
        f"{public_host}:{port}",
        f"{cleaned_host}:{port}",
        f"127.0.0.1:{port}",
        f"localhost:{port}",
        "127.0.0.1:*",
        "localhost:*",
        "[::1]:*",
    ]
    allowed_host_only = {"127.0.0.1", "localhost", "[::1]", public_host.lower()}
    if allow_private:
        for item in os.environ.get("MCP_ALLOWED_HOSTS", "").split(","):
            h = item.strip().lower()
            if h:
                allowed_hosts.append(f"{h}:*" if ":" not in h else h)
                allowed_host_only.add(h.split(":", 1)[0])

    mcp.settings.auth = AuthSettings(
        issuer_url=AnyHttpUrl(issuer_url),
        resource_server_url=AnyHttpUrl(endpoint_url),
        validate_token_resource=True,
        required_scopes=[f"finpilot:mcp:{server_name}"],
    )
    mcp._token_verifier = FinPilotBearerTokenVerifier(  # type: ignore[attr-defined]
        server_name=server_name,
        resource_url=endpoint_url,
    )

    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        validate_host=True,
        validate_origin=True,
        allowed_hosts=list(dict.fromkeys(allowed_hosts)),
        allowed_origins=allowed_origins,
    )

    starlette_app = mcp.streamable_http_app(
        streamable_http_path=streamable_http_path,
        max_request_body_size=max_request_body_bytes,
        session_idle_timeout=1800,
        transport_security=transport_security,
        host=cleaned_host,
    )

    async def _healthz(_request) -> JSONResponse:  # type: ignore[no-untyped-def]
        return JSONResponse({"status": "alive", "server": server_name})

    starlette_app.routes.insert(0, Route("/healthz", _healthz, methods=["GET"]))

    rate_buckets: dict[str, deque[float]] = defaultdict(deque)
    allowed_origin_set = {o.lower() for o in allowed_origins}

    class _HttpSecurityMiddleware:
        """Pure ASGI HTTP security middleware preserving SSE streaming without buffering."""

        def __init__(self, app) -> None:  # type: ignore[no-untyped-def]
            self.app = app

        async def __call__(self, scope, receive, send) -> None:  # type: ignore[no-untyped-def]
            if scope.get("type") != "http":
                await self.app(scope, receive, send)
                return

            client = scope.get("client")
            client_host = client[0] if client else "127.0.0.1"
            if not _is_trusted_client_ip(client_host):
                resp = JSONResponse({"detail": "Non-loopback client rejected."}, status_code=403)
                await resp(scope, receive, send)
                return

            if scope.get("path") == "/healthz":
                await self.app(scope, receive, send)
                return

            headers = {
                k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in scope.get("headers", [])
            }

            origin = headers.get("origin")
            if origin:
                norm_origin = origin.rstrip("/").lower()
                if norm_origin not in allowed_origin_set:
                    resp = JSONResponse(
                        {"detail": "Disallowed Origin header rejected by MCP security policy."},
                        status_code=403,
                    )
                    await resp(scope, receive, send)
                    return

            raw_host_hdr = headers.get("host", "").strip().lower()
            host_only = "[::1]" if raw_host_hdr.startswith("[::1]") else raw_host_hdr.split(":", 1)[0]
            if host_only and host_only not in allowed_host_only:
                resp = JSONResponse(
                    {"detail": "Invalid Host header rejected (DNS rebinding protection)."},
                    status_code=403,
                )
                await resp(scope, receive, send)
                return

            content_len = headers.get("content-length")
            if content_len:
                try:
                    if int(content_len) > max_request_body_bytes:
                        resp = JSONResponse(
                            {"detail": "MCP HTTP payload exceeds 1 MiB limit."},
                            status_code=413,
                        )
                        await resp(scope, receive, send)
                        return
                except ValueError:
                    resp = JSONResponse({"detail": "Invalid Content-Length header."}, status_code=400)
                    await resp(scope, receive, send)
                    return

            now_mono = time.monotonic()
            bucket = rate_buckets[f"{server_name}:{client_host}"]
            while bucket and now_mono - bucket[0] > 60.0:
                bucket.popleft()
            if len(bucket) >= rate_limit_per_min:
                resp = JSONResponse({"detail": "MCP server rate limit exceeded."}, status_code=429)
                await resp(scope, receive, send)
                return
            bucket.append(now_mono)

            raw_corr = headers.get("x-correlation-id")
            corr_id = validate_correlation_id(raw_corr) or generate_opaque_id("mcp")
            req_id = generate_opaque_id("mreq")
            ctx_tokens = bind_context(request_id=req_id, correlation_id=corr_id, operation="mcp_http")
            t0 = time.perf_counter()
            status_holder = {"code": 500}

            async def send_with_security_headers(message) -> None:  # type: ignore[no-untyped-def]
                if message.get("type") == "http.response.start":
                    status_holder["code"] = int(message.get("status", 500))
                    raw_headers = list(message.get("headers", []))
                    raw_headers.extend(
                        [
                            (b"x-content-type-options", b"nosniff"),
                            (b"x-frame-options", b"DENY"),
                            (b"referrer-policy", b"no-referrer"),
                            (b"cache-control", b"no-store"),
                            (b"x-request-id", req_id.encode("ascii")),
                            (b"x-correlation-id", corr_id.encode("ascii")),
                        ]
                    )
                    message = {**message, "headers": raw_headers}
                await send(message)

            try:
                await self.app(scope, receive, send_with_security_headers)
            finally:
                dur_ms = (time.perf_counter() - t0) * 1000.0
                code = status_holder["code"]
                log_event(
                    http_logger,
                    "mcp.http_request",
                    component=f"mcp.{server_name}",
                    mcp_server=server_name,
                    transport="streamable_http",
                    http_method=str(scope.get("method", "POST")),
                    http_route=streamable_http_path,
                    status_code=code,
                    status_class=f"{code // 100}xx",
                    duration_ms=dur_ms,
                    outcome="ok" if code < 400 else "error",
                )
                reset_context(ctx_tokens)

    starlette_app.add_middleware(_HttpSecurityMiddleware)

    return starlette_app


def validate_loopback_mcp_url(url: str) -> str:
    """Validate that an HTTP MCP server URL strictly targets a loopback endpoint."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported MCP HTTP URL scheme: {url!r}")
    if (parsed.hostname or "").lower() not in LOOPBACK_HOSTS:
        raise ValueError(
            f"External MCP HTTP endpoint prohibited in Level 2A: {url!r} (loopback only)."
        )
    if parsed.username or parsed.password:
        raise ValueError("Credentials must never appear in MCP endpoint URLs.")
    return url


def run_mcp_server(
    mcp: FinPilotMCPServer,
    *,
    server_name: str,
    default_port: int,
    logger: logging.Logger,
) -> None:
    """Run an independent FinPilot MCP server in STDIO or Streamable HTTP mode."""
    validate_mcp_server_runtime_security(server_name)
    transport = os.environ.get("MCP_TRANSPORT", "stdio").strip().lower()
    if transport == "stdio":
        logger.info("Starting %s MCP STDIO server", server_name)
        mcp.run(transport="stdio")
        return

    if transport == "streamable_http":
        host = os.environ.get("MCP_SERVER_HOST", "127.0.0.1").strip()
        port_raw = os.environ.get("MCP_SERVER_PORT", str(default_port)).strip()
        path = os.environ.get("MCP_HTTP_PATH", "/mcp").strip() or "/mcp"
        port = int(port_raw)
        logger.info(
            "Starting %s MCP Streamable HTTP server on http://%s:%d%s",
            server_name,
            host,
            port,
            path,
        )
        app = build_streamable_http_app(
            mcp,
            server_name=server_name,
            host=host,
            port=port,
            streamable_http_path=path,
        )
        config = uvicorn.Config(
            app,
            host=host,
            port=port,
            log_level=os.environ.get("LOG_LEVEL", "info").lower(),
            access_log=False,
        )
        server = uvicorn.Server(config)
        asyncio.run(server.serve())
        return

    raise SystemExit(
        f"Unsupported MCP_TRANSPORT {transport!r}; expected 'stdio' or 'streamable_http'."
    )
