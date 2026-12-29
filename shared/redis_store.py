# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Lightweight optional Redis shared-state client with bounded circuit breaker.

Used across multiple backend workers for:
- Atomic distributed sliding-window rate limiting
- Shared operational metrics aggregation (counters, gauges, histogram buckets, bounded event ring)
- Multi-worker session-scoped AI conversation context persistence
- Shared pending budget-alert reconciliation queue

When REDIS_URL is unset or Redis is temporarily unreachable, callers automatically degrade
gracefully to in-process state without crashing core financial workflows.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

logger = logging.getLogger("finpilot.redis")

_LOCK = threading.Lock()
_CLIENT: Any | None = None
_CLIENT_URL: str = ""
_RETRY_AFTER_MONO: float = 0.0
_CIRCUIT_COOLDOWN_S = 10.0
_LAST_ERROR_CLASS: str | None = None


def get_redis_url() -> str:
    return os.environ.get("REDIS_URL", "").strip()


def get_redis_prefix() -> str:
    raw = os.environ.get("REDIS_KEY_PREFIX", "finpilot:").strip()
    return raw if raw.endswith(":") else f"{raw}:"


def reset_redis_client() -> None:
    """Reset cached Redis client (primarily for isolated tests and env reloads)."""
    global _CLIENT, _CLIENT_URL, _RETRY_AFTER_MONO, _LAST_ERROR_CLASS
    with _LOCK:
        old = _CLIENT
        _CLIENT = None
        _CLIENT_URL = ""
        _RETRY_AFTER_MONO = 0.0
        _LAST_ERROR_CLASS = None
    if old is not None:
        try:
            old.close()
        except Exception:
            pass


def mark_redis_failure(exc: BaseException) -> None:
    """Trip the short reconnect cooldown when Redis drops so requests never stall."""
    global _RETRY_AFTER_MONO, _LAST_ERROR_CLASS
    with _LOCK:
        _LAST_ERROR_CLASS = type(exc).__name__
        _RETRY_AFTER_MONO = time.monotonic() + _CIRCUIT_COOLDOWN_S
    logger.warning("Redis unavailable (%s); falling back to in-process state for %.0fs.", type(exc).__name__, _CIRCUIT_COOLDOWN_S)


def get_redis_client() -> Any | None:
    """Return a connected redis.Redis client if REDIS_URL is configured and healthy, else None."""
    global _CLIENT, _CLIENT_URL, _LAST_ERROR_CLASS
    url = get_redis_url()
    if not url:
        return None

    now = time.monotonic()
    with _LOCK:
        if _CLIENT is not None and _CLIENT_URL == url:
            if now < _RETRY_AFTER_MONO:
                return None
            return _CLIENT
        if now < _RETRY_AFTER_MONO and _CLIENT_URL == url:
            return None

    try:
        import redis

        client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=1.5,
            socket_timeout=1.5,
            retry_on_timeout=False,
            health_check_interval=30,
        )
        client.ping()
    except Exception as exc:
        with _LOCK:
            _CLIENT_URL = url
        mark_redis_failure(exc)
        return None

    with _LOCK:
        _CLIENT = client
        _CLIENT_URL = url
        _LAST_ERROR_CLASS = None
    return client


def check_redis_health() -> dict[str, Any]:
    """Lightweight health check for /api/health/ready and /api/ops/status."""
    url = get_redis_url()
    if not url:
        return {"configured": False, "available": None, "mode": "in_process_only"}

    t0 = time.perf_counter()
    try:
        import redis

        client = _CLIENT if (_CLIENT is not None and _CLIENT_URL == url) else redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=1.5,
            socket_timeout=1.5,
            retry_on_timeout=False,
        )
        client.ping()
        # Reset circuit breaker immediately upon healthy ping
        global _RETRY_AFTER_MONO, _LAST_ERROR_CLASS
        with _LOCK:
            _RETRY_AFTER_MONO = 0.0
            _LAST_ERROR_CLASS = None
        return {
            "configured": True,
            "available": True,
            "mode": "redis_shared",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
    except Exception as exc:
        return {
            "configured": True,
            "available": False,
            "mode": "degraded_in_process_fallback",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "error_class": type(exc).__name__,
        }
