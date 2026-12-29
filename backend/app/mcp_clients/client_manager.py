# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Generic MCP Host Client Manager managing user-bound STDIO and Streamable HTTP sessions via official MCP SDK v2."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx2
import jsonschema
from mcp import Client, MCPError, StdioServerParameters
from mcp.client.streamable_http import (
    ConnectionClosedError,
    SessionNotFoundError,
    StreamableHTTPError,
)
from mcp.types import RequestParamsMeta

from backend.app.config.settings import get_settings
from backend.app.mcp_clients.registry import CapabilityRegistry, ToolPolicyProvider
from backend.app.mcp_clients.transport import ProtocolMode, ServerTransportConfig, TransportType
from shared.observability.logging import (
    configure_logging,
    get_correlation_id,
    log_event,
)
from shared.observability.metrics import get_metrics_registry
from shared.observability.resilience import async_retry_safe_read
from shared.security.tokens import issue_mcp_identity_token, redact_sensitive_dict

logger = configure_logging("finpilot.host.mcp")


class MCPHostError(RuntimeError):
    """Base error raised by the MCP Host client infrastructure."""


class MCPServerUnavailableError(MCPHostError):
    """Raised when a target MCP server fails to start, disconnects, or times out."""


class MCPUnauthorizedToolError(MCPHostError):
    """Raised when an unknown or unauthorized tool is requested."""


class _FinPilotBearerOriginAuth(httpx2.Auth):
    """httpx2 Auth injecting audience-bound Bearer token and loopback Host Origin header."""

    def __init__(self, *, token: str, origin: str) -> None:
        self._token = token
        self._origin = origin
        self.last_auth_status_code: int | None = None

    def auth_flow(self, request: httpx2.Request) -> Iterator[httpx2.Request]:
        request.headers["Authorization"] = f"Bearer {self._token}"
        if self._origin and "origin" not in request.headers:
            request.headers["Origin"] = self._origin
        cid = get_correlation_id()
        if cid and "x-correlation-id" not in request.headers:
            request.headers["X-Correlation-ID"] = cid
        response = yield request
        if response is not None and response.status_code in (401, 403):
            self.last_auth_status_code = response.status_code


def default_server_configs() -> list[ServerTransportConfig]:
    settings = get_settings()
    base_mode = settings.mcp_transport_mode.strip().lower()
    if base_mode not in ("stdio", "streamable_http"):
        base_mode = "stdio"

    specs: list[tuple[str, str, str | None, str]] = [
        ("transactions", "servers.transactions", settings.mcp_transactions_transport, settings.mcp_transactions_url),
        ("budgets", "servers.budgets", settings.mcp_budgets_transport, settings.mcp_budgets_url),
        ("analytics", "servers.analytics", settings.mcp_analytics_transport, settings.mcp_analytics_url),
    ]
    configs: list[ServerTransportConfig] = []
    for srv_name, module_path, override_t, endpoint in specs:
        raw_t = (override_t or base_mode).strip().lower()
        t_val: TransportType = "streamable_http" if raw_t == "streamable_http" else "stdio"
        configs.append(
            ServerTransportConfig(
                server_name=srv_name,
                transport=t_val,
                module=module_path,
                endpoint_url=endpoint if t_val == "streamable_http" else None,
            )
        )
    return configs


@dataclass
class _ActorCommand:
    op: str  # 'call_tool' | 'read_resource' | 'get_prompt' | 'discover' | 'subscribe' | 'close'
    payload: dict[str, Any]
    future: asyncio.Future[Any]


def _unwrap_http_status_error(exc: BaseException) -> httpx2.HTTPStatusError | None:
    """Recursively unwrap ExceptionGroup / __cause__ / __context__ to surface HTTP 401/403 rejections."""
    seen: set[int] = set()
    stack: list[BaseException] = [exc]
    while stack:
        cur = stack.pop()
        cid = id(cur)
        if cid in seen:
            continue
        seen.add(cid)
        if isinstance(cur, httpx2.HTTPStatusError):
            return cur
        sub_excs = getattr(cur, "exceptions", None)
        if sub_excs:
            stack.extend(sub_excs)
        if cur.__cause__ is not None:
            stack.append(cur.__cause__)
        if cur.__context__ is not None:
            stack.append(cur.__context__)
    return None


class _UserServerActor:
    """Single-task owner for one user-bound MCP Client STDIO subprocess."""

    def __init__(
        self,
        *,
        user_id: str,
        session_id: str,
        config: ServerTransportConfig,
        timeout_seconds: float,
    ) -> None:
        self.user_id = user_id
        self.session_id = session_id
        self.config = config
        self.timeout_seconds = timeout_seconds
        self.queue: asyncio.Queue[_ActorCommand] = asyncio.Queue()
        self.ready_future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self.notifications: list[dict[str, Any]] = []
        self.logs: list[dict[str, Any]] = []
        self._task: asyncio.Task[None] | None = None
        self._http_auth: _FinPilotBearerOriginAuth | None = None
        self.last_used = time.monotonic()

    @property
    def last_auth_status_code(self) -> int | None:
        return self._http_auth.last_auth_status_code if self._http_auth is not None else None

    def start(self) -> None:
        self._task = asyncio.create_task(
            self._run(), name=f"mcp-actor-{self.config.server_name}-{self.user_id[:8]}"
        )

    def _build_stdio_params(self) -> StdioServerParameters:
        self.config.validate_supported()
        settings = get_settings()
        identity_token = issue_mcp_identity_token(
            secret=settings.mcp_identity_secret,
            user_id=self.user_id,
            session_id=self.session_id,
            audience=self.config.server_name,
            ttl_seconds=max(900, settings.session_ttl_minutes * 60),
        )

        project_root = str(Path(__file__).resolve().parents[3])
        existing_pp = os.environ.get("PYTHONPATH", "")
        python_path = f"{project_root}{os.pathsep}{existing_pp}" if existing_pp else project_root
        srv_db_user, srv_db_password = settings.get_server_db_credentials(self.config.server_name)

        # Minimal isolated environment: NEVER forward Host/Admin secrets into MCP child processes.
        safe_os_keys = (
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "PATHEXT",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
        )
        env: dict[str, str] = {k: os.environ[k] for k in safe_os_keys if k in os.environ}
        server_db_url_override = os.environ.get("SERVER_DATABASE_URL")
        env.update(
            {
                "PYTHONPATH": python_path,
                "FINPILOT_IDENTITY_TOKEN": identity_token,
                "MCP_IDENTITY_SECRET": settings.mcp_identity_secret,
                "POSTGRES_HOST": settings.postgres_host,
                "POSTGRES_PORT": str(settings.postgres_port),
                "POSTGRES_DB": settings.postgres_db,
                "POSTGRES_SERVER_USER": srv_db_user,
                "POSTGRES_SERVER_PASSWORD": srv_db_password,
                "LOG_LEVEL": settings.log_level,
                "LOG_FORMAT": settings.log_format,
                "DB_CONNECT_TIMEOUT_SECONDS": str(settings.db_connect_timeout_seconds),
                "DB_POOL_TIMEOUT_SECONDS": str(settings.db_pool_timeout_seconds),
                "MCP_TRANSPORT": "stdio",
                "PYTHONUNBUFFERED": "1",
            }
        )
        if settings.finpilot_test_mode or os.environ.get("FINPILOT_TEST_MODE") == "1":
            env["FINPILOT_TEST_MODE"] = "1"
            env["FINPILOT_EXPECTED_DB"] = (
                settings.finpilot_expected_db
                or os.environ.get("FINPILOT_EXPECTED_DB")
                or settings.postgres_test_db
            )
            syn_clock = os.environ.get("FINPILOT_SYNTHETIC_CLOCK", "").strip()
            if syn_clock:
                env["FINPILOT_SYNTHETIC_CLOCK"] = syn_clock
        if server_db_url_override and self.config.server_name not in (
            "transactions",
            "budgets",
            "analytics",
        ):
            env["SERVER_DATABASE_URL"] = server_db_url_override
        if self.config.extra_env:
            env.update(self.config.extra_env)

        if self.config.command:
            cmd = self.config.command
            args = list(self.config.args)
        else:
            cmd = settings.resolve_python_executable()
            args = ["-m", str(self.config.module), *self.config.args]

        return StdioServerParameters(command=cmd, args=args, env=env)

    async def _on_message(self, message: Any) -> None:
        self.notifications.append(
            {
                "timestamp": time.time(),
                "type": type(message).__name__,
                "summary": redact_sensitive_dict(
                    message.model_dump(exclude_none=True) if hasattr(message, "model_dump") else str(message)
                ),
            }
        )

    async def _on_log(self, params: Any) -> None:
        self.logs.append(
            {
                "timestamp": time.time(),
                "level": getattr(params, "level", "info"),
                "data": redact_sensitive_dict(getattr(params, "data", "")),
            }
        )

    async def _discover_paginated(self, client: Client) -> dict[str, Any]:
        tools: list[Any] = []
        cursor: str | None = None
        while True:
            res = await client.list_tools(cursor=cursor, cache_mode="refresh")
            tools.extend(res.tools)
            cursor = res.next_cursor
            if not cursor:
                break

        resources: list[Any] = []
        cursor = None
        if getattr(client.server_capabilities, "resources", None) is not None:
            while True:
                res_list = await client.list_resources(cursor=cursor, cache_mode="refresh")
                resources.extend(res_list.resources)
                cursor = res_list.next_cursor
                if not cursor:
                    break

        prompts: list[Any] = []
        cursor = None
        if getattr(client.server_capabilities, "prompts", None) is not None:
            while True:
                p_list = await client.list_prompts(cursor=cursor, cache_mode="refresh")
                prompts.extend(p_list.prompts)
                cursor = p_list.next_cursor
                if not cursor:
                    break

        return {
            "protocol_version": client.protocol_version,
            "server_info": client.server_info.model_dump(exclude_none=True)
            if client.server_info is not None
            else None,
            "capabilities": client.server_capabilities.model_dump(exclude_none=True)
            if client.server_capabilities is not None
            else None,
            "tools": tools,
            "resources": resources,
            "prompts": prompts,
        }

    async def _listen_subscriptions(
        self, client: Client, resource_uris: list[str], started_event: asyncio.Event
    ) -> None:
        try:
            async with client.listen(
                tools_list_changed=True,
                prompts_list_changed=True,
                resources_list_changed=True,
                resource_subscriptions=resource_uris,
            ) as sub:
                started_event.set()
                async for event in sub:
                    self.notifications.append(
                        {
                            "timestamp": time.time(),
                            "type": type(event).__name__,
                            "summary": redact_sensitive_dict(
                                event.model_dump(exclude_none=True)
                                if hasattr(event, "model_dump")
                                else str(event)
                            ),
                        }
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            started_event.set()
            logger.debug("Subscription listener ended for %s: %s", self.config.server_name, exc)

    def _build_client_target(self) -> tuple[Any, httpx2.Auth | None]:
        """Build STDIO parameters or authenticated Streamable HTTP target for this actor."""
        self.config.validate_supported()
        settings = get_settings()
        if self.config.transport == "streamable_http":
            assert self.config.endpoint_url is not None
            token = issue_mcp_identity_token(
                secret=settings.mcp_identity_secret,
                user_id=self.user_id,
                session_id=self.session_id,
                audience=self.config.server_name,
                ttl_seconds=max(900, settings.session_ttl_minutes * 60),
                token_use="mcp_http",
                scopes=[f"finpilot:mcp:{self.config.server_name}"],
                resource=self.config.endpoint_url,
            )
            host_origin = (
                settings.mcp_host_origin.strip()
                or f"http://127.0.0.1:{settings.backend_port}"
            )
            self._http_auth = _FinPilotBearerOriginAuth(
                token=token, origin=host_origin
            )
            return self.config.endpoint_url, self._http_auth
        return self._build_stdio_params(), None

    async def _run(self) -> None:
        target, http_auth = self._build_client_target()
        mode: ProtocolMode = self.config.protocol_mode
        listen_task: asyncio.Task[None] | None = None
        try:
            client_kwargs: dict[str, Any] = {
                "mode": mode,
                "read_timeout_seconds": self.timeout_seconds,
                "message_handler": self._on_message,
                "logging_callback": self._on_log,
            }
            if http_auth is not None:
                client_kwargs["auth"] = http_auth
            async with Client(target, **client_kwargs) as client:
                discovery = await self._discover_paginated(client)
                if client.protocol_version == "2026-07-28":
                    uris = [str(r.uri) for r in discovery["resources"]]
                    sub_ready = asyncio.Event()
                    listen_task = asyncio.create_task(
                        self._listen_subscriptions(client, uris, sub_ready),
                        name=f"mcp-sub-{self.config.server_name}",
                    )
                    try:
                        await asyncio.wait_for(sub_ready.wait(), timeout=2.0)
                    except asyncio.TimeoutError:
                        pass
                if not self.ready_future.done():
                    self.ready_future.set_result(discovery)

                while True:
                    cmd = await self.queue.get()
                    self.last_used = time.monotonic()
                    if cmd.op == "close":
                        if not cmd.future.done():
                            cmd.future.set_result(True)
                        break

                    try:
                        if cmd.op == "discover":
                            result = await self._discover_paginated(client)
                        elif cmd.op == "call_tool":
                            meta_dict = cmd.payload.get("meta")
                            meta = RequestParamsMeta(**meta_dict) if meta_dict else None
                            result = await client.call_tool(
                                cmd.payload["tool_name"],
                                cmd.payload.get("arguments") or {},
                                read_timeout_seconds=self.timeout_seconds,
                                meta=meta,
                            )
                        elif cmd.op == "read_resource":
                            result = await client.read_resource(cmd.payload["uri"])
                        elif cmd.op == "get_prompt":
                            result = await client.get_prompt(
                                cmd.payload["prompt_name"],
                                arguments=cmd.payload.get("arguments"),
                            )
                        elif cmd.op == "subscribe":
                            result = await client.subscribe_resource(cmd.payload["uri"])
                        else:
                            raise ValueError(f"Unknown actor operation {cmd.op!r}")
                        if not cmd.future.done():
                            cmd.future.set_result(result)
                    except Exception as exc:
                        if not cmd.future.done():
                            cmd.future.set_exception(exc)
        except Exception as exc:
            if not self.ready_future.done():
                self.ready_future.set_exception(exc)
            # Drain queued commands with failure
            while not self.queue.empty():
                pending = self.queue.get_nowait()
                if not pending.future.done():
                    pending.future.set_exception(exc)
        finally:
            if listen_task is not None and not listen_task.done():
                listen_task.cancel()
                try:
                    await listen_task
                except BaseException:
                    pass

    async def execute(self, op: str, payload: dict[str, Any]) -> Any:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        await self.queue.put(_ActorCommand(op=op, payload=payload, future=fut))
        return await asyncio.wait_for(fut, timeout=self.timeout_seconds + 2.0)

    async def close(self) -> None:
        if self._task is None or self._task.done():
            return
        loop = asyncio.get_running_loop()
        actor_loop = self._task.get_loop()
        if actor_loop is not loop:
            if not actor_loop.is_closed():
                actor_loop.call_soon_threadsafe(self._task.cancel)
            return
        fut: asyncio.Future[Any] = loop.create_future()
        await self.queue.put(_ActorCommand(op="close", payload={}, future=fut))
        try:
            await asyncio.wait_for(self._task, timeout=5.0)
        except asyncio.TimeoutError:
            self._task.cancel()
            try:
                await self._task
            except BaseException:
                pass


@dataclass
class _UserSessionBundle:
    user_id: str
    session_id: str
    registry: CapabilityRegistry
    actors: dict[str, _UserServerActor] = field(default_factory=dict)
    server_locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    last_accessed: float = field(default_factory=time.monotonic)

    def get_server_lock(self, server_name: str) -> asyncio.Lock:
        lock = self.server_locks.get(server_name)
        if lock is None:
            lock = asyncio.Lock()
            self.server_locks[server_name] = lock
        return lock


class MCPHostManager:
    """Manages user-isolated MCP STDIO subprocesses, discovery, retries, and lifecycle."""

    def __init__(
        self,
        *,
        policy: ToolPolicyProvider,
        configs: list[ServerTransportConfig] | None = None,
        max_active_sessions: int | None = None,
        timeout_seconds: float | None = None,
        read_max_retries: int | None = None,
    ) -> None:
        settings = get_settings()
        self._policy = policy
        self._configs: dict[str, ServerTransportConfig] = {
            c.server_name: c for c in (configs or default_server_configs())
        }
        self._max_active_sessions = max_active_sessions or settings.mcp_max_active_user_sessions
        self._timeout_seconds = timeout_seconds or settings.mcp_request_timeout_seconds
        self._read_max_retries = (
            read_max_retries if read_max_retries is not None else settings.mcp_read_max_retries
        )
        self._sessions: OrderedDict[tuple[str, str], _UserSessionBundle] = OrderedDict()
        self._lock = asyncio.Lock()
        self._server_health: dict[str, dict[str, Any]] = {
            c.server_name: {
                "transport": c.transport,
                "available": None,
                "protocol_version": None,
                "last_error_class": None,
            }
            for c in self._configs.values()
        }

    def get_health_summary(self) -> dict[str, dict[str, Any]]:
        """Return lightweight cached MCP server status without spawning synthetic sessions."""
        active_counts: dict[str, int] = {name: 0 for name in self._configs}
        for bundle in list(self._sessions.values()):
            for sname, actor in list(bundle.actors.items()):
                if actor._task is not None and not actor._task.done():
                    active_counts[sname] = active_counts.get(sname, 0) + 1
        out: dict[str, dict[str, Any]] = {}
        for name, cfg in self._configs.items():
            h = self._server_health.get(name, {})
            out[name] = {
                "transport": cfg.transport,
                "available": h.get("available"),
                "protocol_version": h.get("protocol_version"),
                "active_sessions": active_counts.get(name, 0),
                "last_error_class": h.get("last_error_class"),
            }
        return out

    def get_capabilities_summary(self) -> dict[str, Any]:
        """Return sanitized read-only MCP capability inventory from already-discovered registries.

        Never spawns synthetic sessions, never exposes user IDs, credentials, or raw payloads.
        """
        tools_by_name: dict[str, dict[str, Any]] = {}
        resources_by_uri: dict[str, dict[str, Any]] = {}
        prompts_by_name: dict[str, dict[str, Any]] = {}
        for bundle in list(self._sessions.values()):
            for t in bundle.registry.list_tools():
                if t.qualified_name not in tools_by_name:
                    props = sorted(((t.input_schema or {}).get("properties") or {}).keys())
                    tools_by_name[t.qualified_name] = {
                        "qualified_name": t.qualified_name,
                        "server": t.server_name,
                        "tool": t.tool_name,
                        "authorized": bool(t.authorized),
                        "requires_approval": bool(t.requires_approval),
                        "read_only": not bool(t.requires_approval),
                        "param_names": props[:12],
                    }
            for r in bundle.registry.list_resources():
                if r.uri not in resources_by_uri:
                    resources_by_uri[r.uri] = {"uri": r.uri, "server": r.server_name, "name": r.name}
            for p in bundle.registry.list_prompts():
                key = f"{p.server_name}:{p.prompt_name}"
                if key not in prompts_by_name:
                    prompts_by_name[key] = {"name": p.prompt_name, "server": p.server_name}

        tools_list = sorted(tools_by_name.values(), key=lambda x: x["qualified_name"])
        return {
            "discovered_from_active_sessions": len(tools_list) > 0,
            "total_tools": len(tools_list),
            "authorized_tools": sum(1 for t in tools_list if t["authorized"]),
            "read_only_tools": sum(1 for t in tools_list if t["read_only"]),
            "approval_required_tools": sum(1 for t in tools_list if t["requires_approval"]),
            "total_resources": len(resources_by_uri),
            "total_prompts": len(prompts_by_name),
            "tools": tools_list,
            "resources": sorted(resources_by_uri.values(), key=lambda x: x["uri"]),
            "prompts": sorted(prompts_by_name.values(), key=lambda x: (x["server"], x["name"])),
        }

    async def evict_idle_sessions(self, max_idle_seconds: float | None = None) -> int:
        """Close idle user-session MCP actors to prevent process/pipe accumulation."""
        settings = get_settings()
        ttl = max_idle_seconds if max_idle_seconds is not None else settings.mcp_idle_session_seconds
        cutoff = time.monotonic() - max(0.0, ttl)
        evicted: list[_UserSessionBundle] = []
        async with self._lock:
            stale_keys = [
                k for k, b in self._sessions.items() if b.last_accessed < cutoff
            ]
            for k in stale_keys:
                bundle = self._sessions.pop(k, None)
                if bundle is not None:
                    evicted.append(bundle)
        for bundle in evicted:
            await self._close_bundle(bundle)
        if evicted:
            log_event(
                logger,
                "mcp.idle_sessions_evicted",
                component="mcp_host",
                outcome="ok",
                evicted_count=len(evicted),
            )
        return len(evicted)

    def register_server_config(self, config: ServerTransportConfig) -> None:
        """Dynamically add a server config (used e.g. for dynamic discovery verification)."""
        self._configs[config.server_name] = config

    def list_configured_servers(self) -> list[str]:
        return list(self._configs.keys())

    def get_server_transport(self, server_name: str) -> str:
        cfg = self._configs.get(server_name)
        return cfg.transport if cfg is not None else "stdio"

    async def _ensure_bundle(self, user_id: str, session_id: str) -> _UserSessionBundle:
        key = (user_id, session_id)
        async with self._lock:
            bundle = self._sessions.get(key)
            if bundle is not None:
                self._sessions.move_to_end(key)
                bundle.last_accessed = time.monotonic()
                return bundle

            # Bound active user-session process groups to respect 16 GB RAM budget.
            while len(self._sessions) >= self._max_active_sessions:
                _, evicted = self._sessions.popitem(last=False)
                await self._close_bundle(evicted)

            bundle = _UserSessionBundle(
                user_id=user_id,
                session_id=session_id,
                registry=CapabilityRegistry(self._policy),
            )
            self._sessions[key] = bundle
            return bundle

    async def _close_bundle(self, bundle: _UserSessionBundle) -> None:
        for actor in list(bundle.actors.values()):
            await actor.close()
        bundle.actors.clear()

    async def close_user_session(self, user_id: str, session_id: str) -> None:
        async with self._lock:
            bundle = self._sessions.pop((user_id, session_id), None)
        if bundle is not None:
            await self._close_bundle(bundle)

    async def close_other_user_sessions(self, user_id: str, keep_session_id: str) -> int:
        evicted: list[_UserSessionBundle] = []
        async with self._lock:
            keys_to_drop = [
                k for k in self._sessions if k[0] == user_id and k[1] != keep_session_id
            ]
            for k in keys_to_drop:
                bundle = self._sessions.pop(k, None)
                if bundle is not None:
                    evicted.append(bundle)
        for bundle in evicted:
            await self._close_bundle(bundle)
        return len(evicted)

    async def shutdown_all(self) -> None:
        async with self._lock:
            bundles = list(self._sessions.values())
            self._sessions.clear()
        for bundle in bundles:
            await self._close_bundle(bundle)

    async def _get_or_start_actor(
        self, bundle: _UserSessionBundle, server_name: str
    ) -> _UserServerActor:
        config = self._configs.get(server_name)
        if config is None:
            raise MCPServerUnavailableError(f"Unknown MCP server {server_name!r}.")

        metrics = get_metrics_registry()
        actor = bundle.actors.get(server_name)
        if actor is not None and actor._task is not None and not actor._task.done():
            return actor

        async with bundle.get_server_lock(server_name):
            actor = bundle.actors.get(server_name)
            if actor is not None and actor._task is not None and not actor._task.done():
                return actor

            t_init = time.perf_counter()
            actor = _UserServerActor(
                user_id=bundle.user_id,
                session_id=bundle.session_id,
                config=config,
                timeout_seconds=self._timeout_seconds,
            )
            actor.start()
            startup_timeout = (
                max(self._timeout_seconds, 10.0)
                if config.transport == "stdio"
                else self._timeout_seconds
            )
            try:
                discovery = await asyncio.wait_for(
                    actor.ready_future, timeout=startup_timeout
                )
            except Exception as exc:
                dt_ms = (time.perf_counter() - t_init) * 1000.0
                await actor.close()
                http_err = _unwrap_http_status_error(exc)
                auth_status: int | None = None
                if http_err is not None and http_err.response is not None and http_err.response.status_code in (401, 403):
                    auth_status = http_err.response.status_code
                elif getattr(actor, "last_auth_status_code", None) in (401, 403):
                    auth_status = int(actor.last_auth_status_code)  # type: ignore[arg-type]
                if auth_status in (401, 403):
                    status_code = auth_status
                    # Expected auth rejection (e.g., session revoked mid-flight): NEVER mark healthy server down
                    # or misclassify as a transport failure!
                    metrics.inc_counter(
                        "finpilot_mcp_auth_rejections_total",
                        server=server_name,
                        transport=config.transport,
                    )
                    metrics.record_event(
                        component="mcp_host",
                        event="mcp.init_auth_rejected",
                        outcome="auth_rejected",
                        duration_ms=dt_ms,
                        mcp_server=server_name,
                        transport=config.transport,
                        error_class=f"HTTP{status_code}",
                    )
                    log_event(
                        logger,
                        "mcp.init_auth_rejected",
                        level=logging.INFO,
                        component="mcp_host",
                        mcp_server=server_name,
                        transport=config.transport,
                        status_code=status_code,
                        duration_ms=dt_ms,
                        outcome="auth_rejected",
                    )
                    raise MCPHostError(
                        f"MCP server {server_name!r} rejected HTTP authorization (HTTP {status_code})."
                    ) from exc

                err_cls = type(exc).__name__
                self._server_health[server_name] = {
                    "transport": config.transport,
                    "available": False,
                    "protocol_version": None,
                    "last_error_class": err_cls,
                }
                metrics.set_gauge("finpilot_mcp_server_available", 0.0, server=server_name, transport=config.transport)
                metrics.observe("finpilot_mcp_init_duration_ms", dt_ms, server=server_name, transport=config.transport)
                if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
                    metrics.inc_counter("finpilot_mcp_timeouts_total", server=server_name, transport=config.transport)
                else:
                    metrics.inc_counter("finpilot_mcp_transport_failures_total", server=server_name, transport=config.transport)
                metrics.record_event(
                    component="mcp_host",
                    event="mcp.init",
                    outcome="error",
                    duration_ms=dt_ms,
                    mcp_server=server_name,
                    transport=config.transport,
                    error_class=err_cls,
                )
                log_event(
                    logger,
                    "mcp.init_failed",
                    level=logging.WARNING,
                    component="mcp_host",
                    mcp_server=server_name,
                    transport=config.transport,
                    duration_ms=dt_ms,
                    outcome="error",
                    error_class=err_cls,
                )
                raise MCPServerUnavailableError(
                    f"MCP server {server_name!r} is unavailable: {exc}"
                ) from exc

            dt_ms = (time.perf_counter() - t_init) * 1000.0
            proto_v = discovery.get("protocol_version")
            self._server_health[server_name] = {
                "transport": config.transport,
                "available": True,
                "protocol_version": proto_v,
                "last_error_class": None,
            }
            metrics.set_gauge("finpilot_mcp_server_available", 1.0, server=server_name, transport=config.transport)
            metrics.observe("finpilot_mcp_init_duration_ms", dt_ms, server=server_name, transport=config.transport)
            metrics.observe("finpilot_mcp_discovery_duration_ms", dt_ms, server=server_name, transport=config.transport)
            metrics.record_event(
                component="mcp_host",
                event="mcp.init",
                outcome="ok",
                duration_ms=dt_ms,
                mcp_server=server_name,
                transport=config.transport,
            )
            log_event(
                logger,
                "mcp.init_ok",
                component="mcp_host",
                mcp_server=server_name,
                transport=config.transport,
                protocol_version=proto_v,
                duration_ms=dt_ms,
                outcome="ok",
            )
            bundle.actors[server_name] = actor
            bundle.registry.register_server_discovery(
                server_name=server_name,
                transport=config.transport,
                protocol_version=proto_v,
                server_info=discovery["server_info"],
                capabilities=discovery["capabilities"],
                tools=discovery["tools"],
                resources=discovery["resources"],
                prompts=discovery["prompts"],
            )
            return actor

    async def discover_all(
        self, *, user_id: str, session_id: str, tolerate_unavailable: bool = True
    ) -> dict[str, Any]:
        bundle = await self._ensure_bundle(user_id, session_id)
        errors: dict[str, str] = {}

        # Launch independent MCP servers concurrently to eliminate sequential cold-start latency.
        server_names = list(self._configs.keys())

        async def _init_one(srv_name: str) -> tuple[str, Exception | None]:
            try:
                await self._get_or_start_actor(bundle, srv_name)
                return srv_name, None
            except MCPServerUnavailableError as exc:
                return srv_name, exc

        results = await asyncio.gather(*(_init_one(n) for n in server_names))
        for srv_name, err in results:
            if err is not None:
                errors[srv_name] = str(err)
                if not tolerate_unavailable:
                    raise err
        return {
            "servers": bundle.registry.get_server_metadata(),
            "tools": [t.model_dump() for t in bundle.registry.list_tools()],
            "resources": [asdict(r) for r in bundle.registry.list_resources()],
            "prompts": [asdict(p) for p in bundle.registry.list_prompts()],
            "unavailable_servers": errors,
        }

    async def get_registry(self, *, user_id: str, session_id: str) -> CapabilityRegistry:
        bundle = await self._ensure_bundle(user_id, session_id)
        registered = set(bundle.registry.get_server_metadata().keys())
        missing = [s for s in self._configs if s not in registered]
        if missing:
            async def _safe_init(s: str) -> None:
                try:
                    await self._get_or_start_actor(bundle, s)
                except (MCPServerUnavailableError, MCPHostError):
                    pass

            await asyncio.gather(*(_safe_init(s) for s in missing))
        return bundle.registry

    async def call_tool(
        self,
        *,
        user_id: str,
        session_id: str,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any],
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        bundle = await self._ensure_bundle(user_id, session_id)
        qualified = CapabilityRegistry.qualify_tool(server_name, tool_name)
        entry = bundle.registry.get_tool(qualified)
        if entry is None:
            await self._get_or_start_actor(bundle, server_name)
            entry = bundle.registry.get_tool(qualified)
        if entry is None or not entry.authorized:
            raise MCPUnauthorizedToolError(
                f"Tool {qualified!r} is unknown or not authorized by host policy."
            )

        # Validate arguments strictly using cached compiled schema validator when available.
        validator = bundle.registry.get_tool_validator(qualified)
        if validator is not None:
            errors_iter = list(validator.iter_errors(arguments))
            if errors_iter:
                raise MCPHostError(f"Invalid arguments for {qualified}: {errors_iter[0].message}")
        else:
            schema = dict(entry.input_schema or {})
            if schema.get("type") == "object":
                schema.setdefault("additionalProperties", False)
            try:
                jsonschema.validate(instance=arguments, schema=schema)
            except jsonschema.ValidationError as exc:
                raise MCPHostError(f"Invalid arguments for {qualified}: {exc.message}") from exc

        # Propagate opaque correlation ID through _meta without changing tool schemas.
        effective_meta: dict[str, Any] = dict(meta) if meta else {}
        cid = get_correlation_id()
        if cid and "finpilot_correlation_id" not in effective_meta:
            effective_meta["finpilot_correlation_id"] = cid
        meta_to_send = effective_meta or None

        is_safe_read = (
            not entry.requires_approval
            and bool(entry.annotations and entry.annotations.get("readOnlyHint"))
        )
        transport_label = self.get_server_transport(server_name)
        metrics = get_metrics_registry()
        retryable_tuple = (
            MCPServerUnavailableError,
            asyncio.TimeoutError,
            ConnectionError,
            OSError,
            httpx2.HTTPError,
            ConnectionClosedError,
            SessionNotFoundError,
            StreamableHTTPError,
        )
        t_call0 = time.perf_counter()

        async def _execute_once(attempt_idx: int) -> dict[str, Any]:
            actor: _UserServerActor | None = None
            try:
                actor = await self._get_or_start_actor(bundle, server_name)
                result = await actor.execute(
                    "call_tool",
                    {"tool_name": tool_name, "arguments": arguments, "meta": meta_to_send},
                )
                return self._unwrap_call_tool_result(result, qualified)
            except httpx2.HTTPStatusError as exc:
                status_code = exc.response.status_code if exc.response is not None else 0
                if actor is not None and bundle.actors.get(server_name) is actor:
                    bundle.actors.pop(server_name, None)
                    await actor.close()
                if status_code in (401, 403):
                    metrics.inc_counter(
                        "finpilot_mcp_auth_rejections_total", server=server_name, transport=transport_label
                    )
                    raise MCPHostError(
                        f"MCP server {server_name!r} rejected HTTP authorization (HTTP {status_code})."
                    ) from exc
                metrics.inc_counter(
                    "finpilot_mcp_transport_failures_total", server=server_name, transport=transport_label
                )
                raise MCPServerUnavailableError(
                    f"MCP server {server_name!r} failed during {tool_name}: HTTP {status_code}"
                ) from exc
            except retryable_tuple as exc:
                if actor is not None and bundle.actors.get(server_name) is actor:
                    bundle.actors.pop(server_name, None)
                    await actor.close()
                if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
                    metrics.inc_counter(
                        "finpilot_mcp_timeouts_total", server=server_name, transport=transport_label
                    )
                else:
                    metrics.inc_counter(
                        "finpilot_mcp_transport_failures_total", server=server_name, transport=transport_label
                    )
                self._server_health[server_name] = {
                    "transport": transport_label,
                    "available": False,
                    "protocol_version": self._server_health.get(server_name, {}).get("protocol_version"),
                    "last_error_class": type(exc).__name__,
                }
                metrics.set_gauge("finpilot_mcp_server_available", 0.0, server=server_name, transport=transport_label)
                if isinstance(exc, MCPServerUnavailableError):
                    raise
                raise MCPServerUnavailableError(
                    f"MCP server {server_name!r} failed during {tool_name}: {exc}"
                ) from exc
            except MCPError as exc:
                auth_status = getattr(actor, "last_auth_status_code", None) if actor is not None else None
                if auth_status in (401, 403):
                    metrics.inc_counter(
                        "finpilot_mcp_auth_rejections_total", server=server_name, transport=transport_label
                    )
                    metrics.record_event(
                        component="mcp_host",
                        event="mcp.call_auth_rejected",
                        outcome="auth_rejected",
                        mcp_server=server_name,
                        tool_name=tool_name,
                        transport=transport_label,
                        error_class=f"HTTP{auth_status}",
                    )
                    if actor is not None and bundle.actors.get(server_name) is actor:
                        bundle.actors.pop(server_name, None)
                        await actor.close()
                    raise MCPHostError(
                        f"MCP server {server_name!r} rejected HTTP authorization (HTTP {auth_status})."
                    ) from exc
                raise MCPHostError(f"MCP protocol error calling {qualified}: {exc}") from exc

        def _on_retry(retry_num: int, exc: BaseException, delay_s: float) -> None:
            metrics.inc_counter("finpilot_mcp_reconnects_total", server=server_name, transport=transport_label)
            log_event(
                logger,
                "mcp.read_retry",
                level=logging.WARNING,
                component="mcp_host",
                mcp_server=server_name,
                tool_name=tool_name,
                transport=transport_label,
                attempt=retry_num,
                error_class=type(exc).__name__,
                duration_ms=delay_s * 1000.0,
                outcome="retrying",
            )

        try:
            if is_safe_read and self._read_max_retries > 0:
                out = await async_retry_safe_read(
                    _execute_once,
                    max_retries=self._read_max_retries,
                    retryable_exceptions=(MCPServerUnavailableError,),
                    on_retry=_on_retry,
                )
            else:
                out = await _execute_once(0)
        except Exception as exc:
            dt_ms = (time.perf_counter() - t_call0) * 1000.0
            err_cls = type(exc).__name__
            metrics.inc_counter(
                "finpilot_mcp_tool_calls_total",
                server=server_name,
                tool=tool_name,
                transport=transport_label,
                outcome="error",
            )
            metrics.inc_counter(
                "finpilot_mcp_tool_failures_total",
                server=server_name,
                tool=tool_name,
                transport=transport_label,
                error_class=err_cls,
            )
            metrics.observe(
                "finpilot_mcp_tool_duration_ms",
                dt_ms,
                server=server_name,
                tool=tool_name,
                transport=transport_label,
            )
            metrics.record_event(
                component="mcp_host",
                event="mcp.tool_call",
                outcome="error",
                duration_ms=dt_ms,
                mcp_server=server_name,
                tool_name=tool_name,
                transport=transport_label,
                error_class=err_cls,
            )
            log_event(
                logger,
                "mcp.tool_call_failed",
                level=logging.WARNING,
                component="mcp_host",
                mcp_server=server_name,
                tool_name=tool_name,
                transport=transport_label,
                duration_ms=dt_ms,
                outcome="error",
                error_class=err_cls,
            )
            raise

        dt_ms = (time.perf_counter() - t_call0) * 1000.0
        metrics.inc_counter(
            "finpilot_mcp_tool_calls_total",
            server=server_name,
            tool=tool_name,
            transport=transport_label,
            outcome="ok",
        )
        metrics.observe(
            "finpilot_mcp_tool_duration_ms",
            dt_ms,
            server=server_name,
            tool=tool_name,
            transport=transport_label,
        )
        metrics.record_event(
            component="mcp_host",
            event="mcp.tool_call",
            outcome="ok",
            duration_ms=dt_ms,
            mcp_server=server_name,
            tool_name=tool_name,
            transport=transport_label,
        )
        log_event(
            logger,
            "mcp.tool_call_completed",
            component="mcp_host",
            mcp_server=server_name,
            tool_name=tool_name,
            transport=transport_label,
            duration_ms=dt_ms,
            outcome="ok",
        )
        return out

    @staticmethod
    def _unwrap_call_tool_result(result: Any, qualified_name: str) -> dict[str, Any]:
        is_error = bool(getattr(result, "is_error", False))
        structured = getattr(result, "structured_content", None)
        text_parts: list[str] = []
        for item in getattr(result, "content", None) or []:
            if hasattr(item, "text"):
                text_parts.append(str(item.text))
        combined_text = "\n".join(text_parts).strip()

        if is_error:
            raise MCPHostError(combined_text or f"Tool {qualified_name} returned an application error.")

        if isinstance(structured, dict):
            # MCPServer wraps non-object or raw returns in {'result': ...} when needed
            if set(structured.keys()) == {"result"} and isinstance(structured["result"], dict):
                return dict(structured["result"])
            return dict(structured)

        if combined_text:
            try:
                parsed = json.loads(combined_text)
                if isinstance(parsed, dict):
                    return parsed
                return {"result": parsed}
            except json.JSONDecodeError:
                return {"text": combined_text}

        return {}

    async def read_resource(
        self, *, user_id: str, session_id: str, uri: str
    ) -> dict[str, Any]:
        bundle = await self._ensure_bundle(user_id, session_id)
        res = bundle.registry.find_resource_by_uri(uri)
        if res is None:
            await self.discover_all(user_id=user_id, session_id=session_id, tolerate_unavailable=True)
            res = bundle.registry.find_resource_by_uri(uri)
        if res is None:
            raise MCPHostError(f"Resource {uri!r} not found in discovered capabilities.")

        actor = await self._get_or_start_actor(bundle, res.server_name)
        read_res = await actor.execute("read_resource", {"uri": uri})
        contents = []
        for block in getattr(read_res, "contents", None) or []:
            text_val = getattr(block, "text", None)
            if text_val is not None:
                try:
                    contents.append(json.loads(text_val))
                except json.JSONDecodeError:
                    contents.append(text_val)
        return {
            "uri": uri,
            "server_name": res.server_name,
            "contents": contents,
        }

    async def get_prompt(
        self,
        *,
        user_id: str,
        session_id: str,
        prompt_name: str,
        arguments: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        bundle = await self._ensure_bundle(user_id, session_id)
        prompt = bundle.registry.find_prompt(prompt_name)
        if prompt is None:
            await self.discover_all(user_id=user_id, session_id=session_id, tolerate_unavailable=True)
            prompt = bundle.registry.find_prompt(prompt_name)
        if prompt is None:
            raise MCPHostError(f"Prompt {prompt_name!r} not found in discovered capabilities.")

        actor = await self._get_or_start_actor(bundle, prompt.server_name)
        prompt_res = await actor.execute(
            "get_prompt", {"prompt_name": prompt.prompt_name, "arguments": arguments}
        )
        messages = []
        for msg in getattr(prompt_res, "messages", None) or []:
            content = getattr(msg, "content", None)
            messages.append(
                {
                    "role": getattr(msg, "role", "user"),
                    "text": getattr(content, "text", str(content)),
                }
            )
        return {
            "prompt_name": prompt.prompt_name,
            "server_name": prompt.server_name,
            "description": getattr(prompt_res, "description", None),
            "messages": messages,
        }

    async def get_notifications(self, *, user_id: str, session_id: str) -> list[dict[str, Any]]:
        bundle = await self._ensure_bundle(user_id, session_id)
        items: list[dict[str, Any]] = []
        for server_name, actor in bundle.actors.items():
            for note in actor.notifications:
                items.append({"server_name": server_name, **note})
        return items
