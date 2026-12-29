# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Structured privacy-preserving logging and request correlation context.

Guarantees:
- Stream output ALWAYS goes to sys.stderr (never sys.stdout) so MCP STDIO JSON-RPC
  framing on stdout can never be corrupted.
- Uses strict allowlisted structured metadata keys; raw prompts, MCP arguments, financial
  amounts, merchants, OCR text, emails, user IDs, cookies, and tokens are never emitted.
- Applies regex scrubbing to free-text messages and error classifications.
- Supports JSON format (default) or readable development format via LOG_FORMAT env var,
  plus optional bounded RotatingFileHandler via LOG_FILE_PATH.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import secrets
import sys
import threading
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

_REQUEST_ID_VAR: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "finpilot_request_id", default=None
)
_CORRELATION_ID_VAR: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "finpilot_correlation_id", default=None
)
_OPERATION_VAR: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "finpilot_operation", default=None
)

# Scrubbing patterns for accidental sensitive strings inside messages or error text.
_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)\b(?:finpilot_session|x-csrf-token|cookie|authorization)\s*[:=]\s*[^\s;,]+"), "[REDACTED_CREDENTIAL]"),
    (re.compile(r"\bpostgresql(?:\+\w+)?://[^\s\"']+"), "[REDACTED_DB_URL]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
    (re.compile(r"\b(?:sk|ghp|eyJ)[A-Za-z0-9_.-]{16,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"₹\s*[0-9][0-9,]*(?:\.[0-9]+)?"), "₹[REDACTED]"),
)

_ALLOWLISTED_EXTRA_KEYS = frozenset(
    {
        "component",
        "event",
        "request_id",
        "correlation_id",
        "operation",
        "mcp_server",
        "tool_name",
        "transport",
        "duration_ms",
        "outcome",
        "error_class",
        "http_method",
        "http_route",
        "status_code",
        "status_class",
        "attempt",
        "retry_count",
        "model",
        "prompt_tokens",
        "completion_tokens",
        "file_kind",
        "page_count",
        "export_format",
        "protocol_version",
        "count",
        "evicted_count",
    }
)

_CONFIG_LOCK = threading.Lock()
_CONFIGURED_ROOTS: set[str] = set()


def generate_opaque_id(prefix: str = "fp") -> str:
    """Generate an opaque correlation/request identifier (never an auth credential)."""
    return f"{prefix}_{secrets.token_hex(12)}"


def validate_correlation_id(raw: str | None) -> str | None:
    """Accept only short safe opaque characters from inbound headers."""
    if not raw:
        return None
    cleaned = raw.strip()
    if _SAFE_ID_RE.match(cleaned):
        return cleaned
    return None


def bind_context(
    *,
    request_id: str | None = None,
    correlation_id: str | None = None,
    operation: str | None = None,
) -> tuple[contextvars.Token[str | None], contextvars.Token[str | None], contextvars.Token[str | None]]:
    """Bind request-scoped correlation fields and return reset tokens."""
    t_req = _REQUEST_ID_VAR.set(request_id if request_id is not None else _REQUEST_ID_VAR.get())
    t_cor = _CORRELATION_ID_VAR.set(
        correlation_id if correlation_id is not None else _CORRELATION_ID_VAR.get()
    )
    t_op = _OPERATION_VAR.set(operation if operation is not None else _OPERATION_VAR.get())
    return t_req, t_cor, t_op


def reset_context(
    tokens: tuple[contextvars.Token[str | None], contextvars.Token[str | None], contextvars.Token[str | None]],
) -> None:
    """Restore previous request-scoped context cleanly."""
    t_req, t_cor, t_op = tokens
    _REQUEST_ID_VAR.reset(t_req)
    _CORRELATION_ID_VAR.reset(t_cor)
    _OPERATION_VAR.reset(t_op)


def get_request_id() -> str | None:
    return _REQUEST_ID_VAR.get()


def get_correlation_id() -> str | None:
    return _CORRELATION_ID_VAR.get()


def get_operation() -> str | None:
    return _OPERATION_VAR.get()


def redact_sensitive_text(text: Any, *, max_len: int = 300) -> str:
    """Scrub secrets, emails, URLs with credentials, and currency amounts from free text."""
    raw = str(text or "")
    for pat, repl in _REDACT_PATTERNS:
        raw = pat.sub(repl, raw)
    if len(raw) > max_len:
        raw = raw[:max_len] + "…"
    return raw


def _build_record_dict(record: logging.LogRecord) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z"),
        "severity": record.levelname,
        "component": getattr(record, "component", None) or record.name,
        "event": getattr(record, "event", None) or "log",
        "message": redact_sensitive_text(record.getMessage(), max_len=240),
    }
    req_id = getattr(record, "request_id", None) or _REQUEST_ID_VAR.get()
    cor_id = getattr(record, "correlation_id", None) or _CORRELATION_ID_VAR.get()
    op = getattr(record, "operation", None) or _OPERATION_VAR.get()
    if req_id:
        payload["request_id"] = req_id
    if cor_id:
        payload["correlation_id"] = cor_id
    if op:
        payload["operation"] = op

    for key in _ALLOWLISTED_EXTRA_KEYS:
        if key in ("component", "event", "request_id", "correlation_id", "operation"):
            continue
        val = getattr(record, key, None)
        if val is None:
            continue
        if isinstance(val, (int, float, bool)):
            payload[key] = val
        else:
            payload[key] = redact_sensitive_text(val, max_len=120)
    return payload


class JsonLogFormatter(logging.Formatter):
    """Compact single-line JSON structured log formatter."""

    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(_build_record_dict(record), ensure_ascii=False, separators=(",", ":"))


class ReadableDevFormatter(logging.Formatter):
    """Compact human-readable stderr formatter for local development."""

    def format(self, record: logging.LogRecord) -> str:
        d = _build_record_dict(record)
        extras = " ".join(
            f"{k}={v}"
            for k, v in d.items()
            if k not in ("timestamp", "severity", "component", "event", "message")
        )
        base = f"{d['timestamp']} [{d['severity']}] {d['component']} {d['event']}: {d['message']}"
        return f"{base} | {extras}" if extras else base


def configure_logging(
    logger_name: str = "finpilot",
    *,
    level: str | None = None,
    log_format: str | None = None,
    log_file_path: str | None = None,
    max_bytes: int | None = None,
    backup_count: int | None = None,
) -> logging.Logger:
    """Configure a stderr-only structured logger with optional rotating file retention."""
    eff_level_name = (level or os.environ.get("LOG_LEVEL", "INFO")).strip().upper()
    eff_level = getattr(logging, eff_level_name, logging.INFO)
    eff_format = (log_format or os.environ.get("LOG_FORMAT", "json")).strip().lower()
    eff_file = log_file_path if log_file_path is not None else os.environ.get("LOG_FILE_PATH", "").strip()
    eff_max_bytes = max_bytes or int(os.environ.get("LOG_MAX_BYTES", str(5 * 1024 * 1024)))
    eff_backups = backup_count if backup_count is not None else int(os.environ.get("LOG_BACKUP_COUNT", "3"))

    formatter: logging.Formatter = (
        ReadableDevFormatter() if eff_format == "text" else JsonLogFormatter()
    )

    logger = logging.getLogger(logger_name)
    logger.setLevel(eff_level)
    logger.propagate = False

    with _CONFIG_LOCK:
        if logger_name not in _CONFIGURED_ROOTS or not logger.handlers:
            logger.handlers.clear()
            # CRITICAL: Always sys.stderr so MCP STDIO JSON-RPC stdout is never touched.
            stderr_handler = logging.StreamHandler(sys.stderr)
            stderr_handler.setFormatter(formatter)
            logger.addHandler(stderr_handler)

            if eff_file:
                target = Path(eff_file)
                target.parent.mkdir(parents=True, exist_ok=True)
                file_handler = RotatingFileHandler(
                    str(target),
                    maxBytes=max(65536, eff_max_bytes),
                    backupCount=max(1, eff_backups),
                    encoding="utf-8",
                )
                file_handler.setFormatter(JsonLogFormatter())
                logger.addHandler(file_handler)

            _CONFIGURED_ROOTS.add(logger_name)
        else:
            for handler in logger.handlers:
                if isinstance(handler, RotatingFileHandler):
                    handler.setFormatter(JsonLogFormatter())
                else:
                    handler.setFormatter(formatter)
    return logger


def log_event(
    logger: logging.Logger,
    event: str,
    *,
    level: int = logging.INFO,
    message: str = "",
    component: str | None = None,
    outcome: str | None = None,
    duration_ms: float | None = None,
    operation: str | None = None,
    mcp_server: str | None = None,
    tool_name: str | None = None,
    transport: str | None = None,
    error_class: str | None = None,
    http_method: str | None = None,
    http_route: str | None = None,
    status_code: int | None = None,
    status_class: str | None = None,
    attempt: int | None = None,
    retry_count: int | None = None,
    model: str | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    file_kind: str | None = None,
    page_count: int | None = None,
    export_format: str | None = None,
    protocol_version: str | None = None,
    count: int | None = None,
    evicted_count: int | None = None,
) -> None:
    """Emit a structured allowlisted operational log record (privacy-safe)."""
    raw_extra: dict[str, Any] = {
        "component": component or logger.name,
        "event": event,
        "outcome": outcome,
        "duration_ms": round(float(duration_ms), 2) if duration_ms is not None else None,
        "operation": operation,
        "mcp_server": mcp_server,
        "tool_name": tool_name,
        "transport": transport,
        "error_class": error_class,
        "http_method": http_method,
        "http_route": http_route,
        "status_code": status_code,
        "status_class": status_class,
        "attempt": attempt,
        "retry_count": retry_count,
        "model": model,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "file_kind": file_kind,
        "page_count": page_count,
        "export_format": export_format,
        "protocol_version": protocol_version,
        "count": count,
        "evicted_count": evicted_count,
    }
    extra = {k: v for k, v in raw_extra.items() if v is not None}
    logger.log(level, message or event, extra=extra)
