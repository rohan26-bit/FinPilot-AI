# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Least-privilege PostgreSQL connection and RLS-enforced transaction helper for MCP servers."""

from __future__ import annotations

import os
import time
import uuid
from contextlib import contextmanager
from typing import Iterator
from urllib.parse import quote_plus, urlparse

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import sessionmaker

from shared.observability.metrics import get_metrics_registry


def _is_weak_secret_or_password(value: str) -> bool:
    low = (value or "").strip().lower()
    return not low or low.endswith("_dev_pass") or low.startswith("change-me")


def validate_mcp_server_runtime_security(server_name: str) -> None:
    """Enforce least-privilege production credential checks inside each independent MCP server."""
    if os.environ.get("APP_ENV", "").strip().lower() != "production":
        return

    identity_secret = os.environ.get("MCP_IDENTITY_SECRET", "").strip()
    if len(identity_secret) < 32 or identity_secret.lower().startswith("change-me"):
        raise RuntimeError(
            f"MCP server {server_name!r}: MCP_IDENTITY_SECRET must be a strong non-placeholder secret (>=32 chars) in production."
        )

    explicit_url = os.environ.get("SERVER_DATABASE_URL", "").strip()
    if explicit_url:
        parsed = urlparse(explicit_url)
        if (parsed.username or "").lower() == "finpilot_admin" or "finpilot_admin" in explicit_url:
            raise RuntimeError(
                f"MCP server {server_name!r}: SERVER_DATABASE_URL must never use the finpilot_admin role."
            )
        if _is_weak_secret_or_password(parsed.password or ""):
            raise RuntimeError(
                f"MCP server {server_name!r}: SERVER_DATABASE_URL must not use a development or placeholder password in production."
            )
        return

    srv_user = os.environ.get("POSTGRES_SERVER_USER", "").strip().lower()
    if srv_user == "finpilot_admin":
        raise RuntimeError(
            f"MCP server {server_name!r}: POSTGRES_SERVER_USER must never be finpilot_admin."
        )
    srv_password = os.environ.get("POSTGRES_SERVER_PASSWORD", "")
    if _is_weak_secret_or_password(srv_password):
        raise RuntimeError(
            f"MCP server {server_name!r}: POSTGRES_SERVER_PASSWORD must not use a development or placeholder password in production."
        )


def build_server_database_url() -> str:
    explicit = os.environ.get("SERVER_DATABASE_URL")
    if os.environ.get("APP_ENV", "").strip().lower() == "production":
        validate_mcp_server_runtime_security(os.environ.get("POSTGRES_SERVER_USER", "mcp_server"))
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5439")
    db = os.environ.get("POSTGRES_DB", "finpilot")
    user = quote_plus(os.environ.get("POSTGRES_SERVER_USER", "finpilot_server"))
    password = quote_plus(os.environ.get("POSTGRES_SERVER_PASSWORD", "finpilot_server_dev_pass"))
    url = explicit or f"postgresql+psycopg://{user}:{password}@{host}:{port}/{db}"

    expected_db = os.environ.get("FINPILOT_EXPECTED_DB")
    if not expected_db and os.environ.get("FINPILOT_TEST_MODE") == "1":
        expected_db = os.environ.get("POSTGRES_TEST_DB", "finpilot_test")
    if expected_db:
        actual_db = urlparse(url).path.lstrip("/")
        if actual_db != expected_db:
            raise RuntimeError(
                f"Server DB isolation violation: attempted connection to {actual_db!r}, expected {expected_db!r}."
            )
    return url


_ENGINE: Engine | None = None
_SESSION_FACTORY: sessionmaker[OrmSession] | None = None


def _sql_verb(statement: str) -> str:
    head = (statement or "").lstrip().split(None, 1)
    if not head:
        return "OTHER"
    verb = head[0].upper()
    return verb if verb in ("SELECT", "INSERT", "UPDATE", "DELETE") else "OTHER"


def _attach_server_telemetry(engine: Engine, role_label: str) -> None:
    metrics = get_metrics_registry()

    @event.listens_for(engine, "before_cursor_execute")
    def _before_exec(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
        conn.info.setdefault("_fp_q_start", []).append((time.perf_counter(), _sql_verb(statement)))

    @event.listens_for(engine, "after_cursor_execute")
    def _after_exec(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
        stack = conn.info.get("_fp_q_start")
        if stack:
            t0, op = stack.pop()
            metrics.observe(
                "finpilot_db_query_duration_ms",
                (time.perf_counter() - t0) * 1000.0,
                role=role_label,
                op=op,
            )

    @event.listens_for(engine, "handle_error")
    def _on_error(exc_ctx):  # type: ignore[no-untyped-def]
        stack = exc_ctx.connection.info.get("_fp_q_start") if exc_ctx.connection is not None else None
        if stack:
            stack.pop()

    @event.listens_for(engine, "rollback")
    def _on_rollback(conn):  # type: ignore[no-untyped-def]
        metrics.inc_counter("finpilot_db_rollbacks_total", role=role_label)


def get_server_engine() -> Engine:
    global _ENGINE, _SESSION_FACTORY
    if _ENGINE is None:
        connect_timeout = int(os.environ.get("DB_CONNECT_TIMEOUT_SECONDS", "10"))
        pool_timeout = int(os.environ.get("DB_POOL_TIMEOUT_SECONDS", "10"))
        role_label = os.environ.get("POSTGRES_SERVER_USER", "finpilot_server")
        _ENGINE = create_engine(
            build_server_database_url(),
            pool_pre_ping=True,
            pool_size=4,
            max_overflow=4,
            pool_timeout=pool_timeout,
            connect_args={"connect_timeout": connect_timeout},
        )
        _attach_server_telemetry(_ENGINE, role_label)
        _SESSION_FACTORY = sessionmaker(bind=_ENGINE, expire_on_commit=False)
    return _ENGINE


@contextmanager
def open_server_transaction(user_id: str) -> Iterator[OrmSession]:
    """Open a DB transaction scoped strictly to `user_id` via PostgreSQL SET LOCAL RLS."""
    validated_uid = str(uuid.UUID(str(user_id)))
    get_server_engine()
    assert _SESSION_FACTORY is not None
    role_label = os.environ.get("POSTGRES_SERVER_USER", "finpilot_server")
    t_acq = time.perf_counter()
    session = _SESSION_FACTORY()
    try:
        with session.begin():
            # SET LOCAL ensures pooled connections never leak identity across requests.
            session.execute(
                text("SELECT set_config('app.current_user_id', :uid, true)"),
                {"uid": validated_uid},
            )
            get_metrics_registry().observe(
                "finpilot_db_pool_acquire_ms",
                (time.perf_counter() - t_acq) * 1000.0,
                role=role_label,
            )
            yield session
    except Exception:
        get_metrics_registry().inc_counter("finpilot_db_rollbacks_total", role=role_label)
        raise
    finally:
        session.close()


def reset_server_engine() -> None:
    """Dispose cached engine (used when test suite switches DB URL)."""
    global _ENGINE, _SESSION_FACTORY
    if _ENGINE is not None:
        _ENGINE.dispose()
    _ENGINE = None
    _SESSION_FACTORY = None
