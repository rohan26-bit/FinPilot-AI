# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Redacted host logging and database audit event helper."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from backend.app.security.db import open_host_db
from database.models.identity import AuditEvent
from shared.security.tokens import redact_sensitive_dict

logger = logging.getLogger("finpilot.host")


def write_audit_event(
    *,
    actor_type: str,
    component: str,
    event_type: str,
    outcome: str,
    user_id: str | None = None,
    session_id: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Persist a redacted audit event to PostgreSQL."""
    redacted = redact_sensitive_dict(details or {})
    try:
        with open_host_db() as db:
            db.add(
                AuditEvent(
                    user_id=uuid.UUID(user_id) if user_id else None,
                    session_id=uuid.UUID(session_id) if session_id else None,
                    actor_type=actor_type,
                    component=component,
                    event_type=event_type,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    outcome=outcome,
                    details_json=redacted,
                )
            )
    except Exception as exc:
        logger.warning("Failed to persist audit event %s: %s", event_type, exc)
