# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Bounded retry helper with exponential backoff and jitter strictly for safe read operations."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")


def compute_backoff_seconds(
    attempt: int,
    *,
    base_seconds: float = 0.08,
    max_seconds: float = 0.75,
    jitter_ratio: float = 0.25,
) -> float:
    """Compute bounded exponential backoff with symmetric jitter for transient retries."""
    raw = min(max_seconds, base_seconds * (2 ** max(attempt, 0)))
    jitter = raw * jitter_ratio * (random.random() * 2.0 - 1.0)
    return max(0.01, min(max_seconds, raw + jitter))


async def async_retry_safe_read(
    fn: Callable[[int], Awaitable[T]],
    *,
    max_retries: int,
    retryable_exceptions: tuple[type[BaseException], ...],
    base_seconds: float = 0.08,
    max_seconds: float = 0.75,
    on_retry: Callable[[int, BaseException, float], Awaitable[None] | None] | None = None,
) -> T:
    """Execute an idempotent read coroutine with bounded retries, backoff, and jitter.

    Callers MUST NOT pass mutating/non-idempotent operations or auth/validation errors.
    """
    attempts = 1 + max(0, max_retries)
    last_exc: BaseException | None = None
    for attempt in range(attempts):
        try:
            return await fn(attempt)
        except retryable_exceptions as exc:
            last_exc = exc
            if attempt + 1 >= attempts:
                raise
            delay = compute_backoff_seconds(
                attempt, base_seconds=base_seconds, max_seconds=max_seconds
            )
            if on_retry is not None:
                maybe_awaitable = on_retry(attempt + 1, exc, delay)
                if asyncio.iscoroutine(maybe_awaitable):
                    await maybe_awaitable
            await asyncio.sleep(delay)
    assert last_exc is not None
    raise last_exc
