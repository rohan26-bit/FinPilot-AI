# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Least-privilege Host PostgreSQL session manager (identity, sessions, approvals, audit ONLY)."""

from __future__ import annotations

import time
import uuid
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import sessionmaker

from backend.app.config.settings import get_settings
from shared.observability.metrics import get_metrics_registry

_HOST_ENGINE: Engine | None = None
_HOST_SESSION_FACTORY: sessionmaker[OrmSession] | None = None


def _sql_verb(statement: str) -> str:
    head = (statement or "").lstrip().split(None, 1)
    if not head:
        return "OTHER"
    verb = head[0].upper()
    return verb if verb in ("SELECT", "INSERT", "UPDATE", "DELETE") else "OTHER"


def _attach_db_telemetry(engine: Engine, role_label: str) -> None:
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

    @event.listens_for(engine, "checkout")
    def _on_checkout(dbapi_conn, conn_record, conn_proxy):  # type: ignore[no-untyped-def]
        pool = engine.pool
        if hasattr(pool, "size") and hasattr(pool, "checkedout"):
            metrics.set_gauge("finpilot_db_pool_size", float(pool.size()), role=role_label)
            metrics.set_gauge("finpilot_db_pool_checked_out", float(pool.checkedout()), role=role_label)

    @event.listens_for(engine, "checkin")
    def _on_checkin(dbapi_conn, conn_record):  # type: ignore[no-untyped-def]
        pool = engine.pool
        if hasattr(pool, "checkedout"):
            metrics.set_gauge("finpilot_db_pool_checked_out", float(pool.checkedout()), role=role_label)

    @event.listens_for(engine, "rollback")
    def _on_rollback(conn):  # type: ignore[no-untyped-def]
        metrics.inc_counter("finpilot_db_rollbacks_total", role=role_label)


def get_host_engine() -> Engine:
    global _HOST_ENGINE, _HOST_SESSION_FACTORY
    if _HOST_ENGINE is None:
        settings = get_settings()
        settings.validate_database_isolation()
        _HOST_ENGINE = create_engine(
            settings.get_host_database_url(),
            pool_pre_ping=True,
            pool_size=6,
            max_overflow=6,
            pool_timeout=settings.db_pool_timeout_seconds,
            connect_args={"connect_timeout": settings.db_connect_timeout_seconds},
        )
        _attach_db_telemetry(_HOST_ENGINE, "host")
        _HOST_SESSION_FACTORY = sessionmaker(bind=_HOST_ENGINE, expire_on_commit=False)
    return _HOST_ENGINE


@contextmanager
def open_host_db() -> Iterator[OrmSession]:
    """Open a Host DB transaction for identity/session lookup (pre-user-context)."""
    get_host_engine()
    assert _HOST_SESSION_FACTORY is not None
    t_acq = time.perf_counter()
    session = _HOST_SESSION_FACTORY()
    try:
        with session.begin():
            get_metrics_registry().observe(
                "finpilot_db_pool_acquire_ms",
                (time.perf_counter() - t_acq) * 1000.0,
                role="host",
            )
            yield session
    except Exception:
        get_metrics_registry().inc_counter("finpilot_db_rollbacks_total", role="host")
        raise
    finally:
        session.close()


@contextmanager
def open_host_user_db(user_id: str) -> Iterator[OrmSession]:
    """Open a Host DB transaction scoped to `user_id` via PostgreSQL SET LOCAL RLS."""
    validated_uid = str(uuid.UUID(str(user_id)))
    get_host_engine()
    assert _HOST_SESSION_FACTORY is not None
    t_acq = time.perf_counter()
    session = _HOST_SESSION_FACTORY()
    try:
        with session.begin():
            session.execute(
                text("SELECT set_config('app.current_user_id', :uid, true)"),
                {"uid": validated_uid},
            )
            get_metrics_registry().observe(
                "finpilot_db_pool_acquire_ms",
                (time.perf_counter() - t_acq) * 1000.0,
                role="host",
            )
            yield session
    except Exception:
        get_metrics_registry().inc_counter("finpilot_db_rollbacks_total", role="host")
        raise
    finally:
        session.close()


def reset_host_engine() -> None:
    global _HOST_ENGINE, _HOST_SESSION_FACTORY
    if _HOST_ENGINE is not None:
        _HOST_ENGINE.dispose()
    _HOST_ENGINE = None
    _HOST_SESSION_FACTORY = None
