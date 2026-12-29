# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Argon2id password hashing and verification."""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
)


def hash_password(plain_password: str) -> str:
    if len(plain_password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    return _HASHER.hash(plain_password)


_DUMMY_HASH: str | None = None


def verify_password(password_hash: str, plain_password: str) -> bool:
    try:
        return _HASHER.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def verify_dummy_password(plain_password: str) -> None:
    """Run constant-cost Argon2id verify for missing/inactive accounts to dampen timing differences."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = _HASHER.hash("finpilot-dummy-timing-guard-2026!")
    verify_password(_DUMMY_HASH, plain_password)
