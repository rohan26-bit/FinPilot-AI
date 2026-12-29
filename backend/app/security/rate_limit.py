# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Distributed Redis-backed sliding-window rate limiter with in-memory fallback.

Uses an atomic Redis Lua script over sorted sets so multiple backend workers enforce
a single shared request quota per key. If REDIS_URL is unset or Redis is temporarily
unreachable, requests gracefully fall back to the bounded thread-safe local limiter.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import deque

from fastapi import HTTPException, status

from shared.redis_store import get_redis_client, get_redis_prefix, mark_redis_failure

# Atomic sliding-window Lua script:
# KEYS[1] = sorted set key
# ARGV[1] = now_ms, ARGV[2] = window_ms, ARGV[3] = max_requests, ARGV[4] = unique member
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local max_req = tonumber(ARGV[3])
local member = ARGV[4]
local cutoff = now_ms - window_ms
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count >= max_req then
    return 0
end
redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms + 1000)
return 1
"""


class SlidingWindowRateLimiter:
    """Thread-safe bounded per-key sliding-window rate limiter (Redis-shared when configured)."""

    def __init__(self, *, max_buckets: int = 4096) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = {}
        self._max_buckets = max_buckets
        self.last_backend: str = "in_memory"

    def _evict_stale_locked(self, cutoff: float) -> None:
        stale_keys = [k for k, dq in self._events.items() if not dq or dq[-1] <= cutoff]
        for k in stale_keys:
            self._events.pop(k, None)
        while len(self._events) >= self._max_buckets:
            oldest_key = next(iter(self._events))
            self._events.pop(oldest_key, None)

    def _check_redis(self, key: str, *, max_requests: int, window_seconds: int) -> bool | None:
        client = get_redis_client()
        if client is None:
            return None
        redis_key = f"{get_redis_prefix()}rl:{key}"
        now_ms = int(time.time() * 1000)
        window_ms = int(window_seconds * 1000)
        member = f"{now_ms}:{uuid.uuid4().hex}"
        try:
            allowed = client.eval(
                _SLIDING_WINDOW_LUA, 1, redis_key, now_ms, window_ms, max_requests, member
            )
            self.last_backend = "redis"
            return bool(int(allowed) == 1)
        except Exception as exc:
            mark_redis_failure(exc)
            return None

    def check(self, key: str, *, max_requests: int, window_seconds: int) -> None:
        redis_res = self._check_redis(
            key, max_requests=max_requests, window_seconds=window_seconds
        )
        if redis_res is not None:
            if not redis_res:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many requests; please wait a moment before retrying.",
                )
            return

        self.last_backend = "in_memory"
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            if key not in self._events and len(self._events) >= self._max_buckets:
                self._evict_stale_locked(cutoff)
            bucket = self._events.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many requests; please wait a moment before retrying.",
                )
            bucket.append(now)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
        client = get_redis_client()
        if client is not None:
            try:
                prefix = f"{get_redis_prefix()}rl:*"
                keys = list(client.scan_iter(match=prefix, count=200))
                if keys:
                    client.delete(*keys)
            except Exception:
                pass


rate_limiter = SlidingWindowRateLimiter()
