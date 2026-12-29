# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Local privacy-preserving observability package (logging, correlation, metrics, resilience)."""

from shared.observability.logging import (
    bind_context,
    configure_logging,
    generate_opaque_id,
    get_correlation_id,
    get_operation,
    get_request_id,
    log_event,
    redact_sensitive_text,
    reset_context,
    validate_correlation_id,
)
from shared.observability.metrics import (
    BoundedMetricsRegistry,
    get_metrics_registry,
    sample_process_resources,
)
from shared.observability.resilience import (
    async_retry_safe_read,
    compute_backoff_seconds,
)

__all__ = [
    "BoundedMetricsRegistry",
    "async_retry_safe_read",
    "bind_context",
    "compute_backoff_seconds",
    "configure_logging",
    "generate_opaque_id",
    "get_correlation_id",
    "get_metrics_registry",
    "get_operation",
    "get_request_id",
    "log_event",
    "redact_sensitive_text",
    "reset_context",
    "sample_process_resources",
    "validate_correlation_id",
]
