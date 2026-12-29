# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Bounded thread-safe local operational metrics registry with Prometheus 0.0.4 export.

Design guarantees:
- Zero external telemetry transmission; strictly in-process local metrics.
- Fixed finite histogram buckets (no unbounded sample arrays).
- Bounded label series per metric (max_series cap with '__other__' overflow bucket).
- Fixed-size ring buffer (deque maxlen=100) for sanitized recent operational events.
- Zero user-specific, email, prompt, merchant, or raw-URL metric labels.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from shared.observability.logging import get_correlation_id, redact_sensitive_text
from shared.redis_store import get_redis_client, get_redis_prefix, mark_redis_failure

DEFAULT_MS_BUCKETS: tuple[float, ...] = (
    5.0,
    10.0,
    25.0,
    50.0,
    100.0,
    250.0,
    500.0,
    1000.0,
    2500.0,
    5000.0,
    10000.0,
    30000.0,
)

_MAX_SERIES = 128
_OVERFLOW_LABEL = "__other__"


def _escape_prom_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", " ").replace('"', '\\"')


def _format_labels(label_names: tuple[str, ...], values: tuple[str, ...]) -> str:
    if not label_names:
        return ""
    pairs = [f'{k}="{_escape_prom_label(v)}"' for k, v in zip(label_names, values)]
    return "{" + ",".join(pairs) + "}"


def _canonical_key(label_names: tuple[str, ...], labels: dict[str, str]) -> tuple[str, ...]:
    return tuple(redact_sensitive_text(labels.get(k, ""), max_len=64) for k in label_names)


@dataclass
class _HistogramState:
    bucket_counts: list[int]
    count: int = 0
    total: float = 0.0
    minimum: float = float("inf")
    maximum: float = 0.0


@dataclass
class _MetricDef:
    name: str
    kind: str  # "counter" | "gauge" | "histogram"
    help_text: str
    label_names: tuple[str, ...]
    buckets: tuple[float, ...] = DEFAULT_MS_BUCKETS
    values: dict[tuple[str, ...], float] = field(default_factory=dict)
    histograms: dict[tuple[str, ...], _HistogramState] = field(default_factory=dict)


def sample_process_resources() -> dict[str, Any]:
    """Sample lightweight local process RSS memory, CPU seconds, and active asyncio tasks."""
    rss_mib: float | None = None
    cpu_seconds: float | None = None
    if os.name == "nt":
        try:
            import ctypes.wintypes as wt

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wt.DWORD),
                    ("PageFaultCount", wt.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = wt.HANDLE
            proc = k32.GetCurrentProcess()

            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(pmc)
            get_mem = getattr(k32, "K32GetProcessMemoryInfo", None) or ctypes.windll.psapi.GetProcessMemoryInfo
            get_mem.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wt.DWORD]
            get_mem.restype = wt.BOOL
            if get_mem(proc, ctypes.byref(pmc), pmc.cb):
                rss_mib = round(pmc.WorkingSetSize / (1024 * 1024), 2)

            k32.GetProcessTimes.argtypes = [
                wt.HANDLE,
                ctypes.POINTER(wt.FILETIME),
                ctypes.POINTER(wt.FILETIME),
                ctypes.POINTER(wt.FILETIME),
                ctypes.POINTER(wt.FILETIME),
            ]
            k32.GetProcessTimes.restype = wt.BOOL
            ct, et, kt, ut = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
            if k32.GetProcessTimes(proc, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                kernel_100ns = (kt.dwHighDateTime << 32) | kt.dwLowDateTime
                user_100ns = (ut.dwHighDateTime << 32) | ut.dwLowDateTime
                cpu_seconds = round((kernel_100ns + user_100ns) / 10_000_000.0, 3)
        except Exception:
            pass
    else:
        try:
            import resource

            ru = resource.getrusage(resource.RUSAGE_SELF)
            rss_mib = round(ru.ru_maxrss / 1024.0, 2)
            cpu_seconds = round(ru.ru_utime + ru.ru_stime, 3)
        except Exception:
            pass

    active_tasks = 0
    try:
        loop = asyncio.get_running_loop()
        active_tasks = len(asyncio.all_tasks(loop))
    except RuntimeError:
        active_tasks = 0

    return {
        "pid": os.getpid(),
        "rss_mib": rss_mib,
        "cpu_seconds_total": cpu_seconds,
        "active_tasks": active_tasks,
    }


def estimate_percentile_from_buckets(
    bucket_counts: list[int],
    buckets: tuple[float, ...],
    count: int,
    minimum: float,
    maximum: float,
    pct: float,
) -> float | None:
    """Estimate a percentile via linear interpolation over cumulative histogram buckets, clamped to observed bounds."""
    if count == 0:
        return None
    target = count * pct
    prev_bound = 0.0
    prev_count = 0
    for bound, c in zip(buckets, bucket_counts):
        if c >= target:
            span = max(c - prev_count, 1)
            frac = (target - prev_count) / span
            est = prev_bound + frac * (bound - prev_bound)
            return round(max(minimum, min(maximum, est)), 2)
        prev_bound = bound
        prev_count = c
    return round(maximum, 2)


def _estimate_percentile(state: _HistogramState, buckets: tuple[float, ...], pct: float) -> float | None:
    return estimate_percentile_from_buckets(
        state.bucket_counts,
        buckets,
        state.count,
        state.minimum,
        state.maximum,
        pct,
    )


def pool_histogram_states(
    states: list[_HistogramState],
    buckets: tuple[float, ...],
) -> dict[str, Any]:
    """Pool compatible histogram series by summing bucket counts element-wise across the same population."""
    pooled_counts = [0] * len(buckets)
    total_count = 0
    total_sum = 0.0
    g_min = float("inf")
    g_max = 0.0
    for st in states:
        if st.count <= 0:
            continue
        if len(st.bucket_counts) != len(buckets):
            raise ValueError("Incompatible histogram bucket definitions cannot be pooled.")
        total_count += st.count
        total_sum += st.total
        if st.minimum < g_min:
            g_min = st.minimum
        if st.maximum > g_max:
            g_max = st.maximum
        for idx, c in enumerate(st.bucket_counts):
            pooled_counts[idx] += c

    if total_count == 0:
        return {
            "count": 0,
            "sum_ms": 0.0,
            "mean_ms": None,
            "min_ms": None,
            "p50_ms": None,
            "p95_ms": None,
            "max_ms": None,
            "bucket_counts": pooled_counts,
            "percentile_method": "pooled_histogram_linear_interpolation",
        }
    return {
        "count": total_count,
        "sum_ms": round(total_sum, 2),
        "mean_ms": round(total_sum / total_count, 2),
        "min_ms": round(g_min, 2),
        "p50_ms": estimate_percentile_from_buckets(pooled_counts, buckets, total_count, g_min, g_max, 0.50),
        "p95_ms": estimate_percentile_from_buckets(pooled_counts, buckets, total_count, g_min, g_max, 0.95),
        "max_ms": round(g_max, 2),
        "bucket_counts": pooled_counts,
        "percentile_method": "pooled_histogram_linear_interpolation",
    }


class BoundedMetricsRegistry:
    """Thread-safe bounded metrics collector supporting JSON snapshots and Prometheus text output."""

    def __init__(self, *, max_series: int = _MAX_SERIES, max_recent_events: int = 100) -> None:
        self._lock = threading.Lock()
        self._max_series = max_series
        self._started_at_mono = time.monotonic()
        self._started_at_utc = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        self._metrics: dict[str, _MetricDef] = {}
        self._recent_events: deque[dict[str, Any]] = deque(maxlen=max_recent_events)
        self._register_defaults()

    def _register_defaults(self) -> None:
        # HTTP API
        self._def_counter("finpilot_http_requests_total", "Total HTTP API requests.", ("method", "route", "status_class"))
        self._def_counter("finpilot_http_errors_total", "Total HTTP API error responses (4xx/5xx).", ("method", "route", "status_class"))
        self._def_gauge("finpilot_http_active_requests", "Currently active HTTP API requests.", ())
        self._def_histogram("finpilot_http_request_duration_ms", "HTTP API request duration in milliseconds.", ("method", "route"))

        # MCP
        self._def_gauge("finpilot_mcp_server_available", "MCP server availability (1=up, 0=down).", ("server", "transport"))
        self._def_histogram("finpilot_mcp_init_duration_ms", "MCP server initialization duration in ms.", ("server", "transport"))
        self._def_histogram("finpilot_mcp_discovery_duration_ms", "MCP capability discovery duration in ms.", ("server", "transport"))
        self._def_counter("finpilot_mcp_tool_calls_total", "Total MCP tool invocations.", ("server", "tool", "transport", "outcome"))
        self._def_histogram("finpilot_mcp_tool_duration_ms", "MCP tool execution duration in ms.", ("server", "tool", "transport"))
        self._def_counter("finpilot_mcp_tool_failures_total", "Total MCP tool failures.", ("server", "tool", "transport", "error_class"))
        self._def_counter("finpilot_mcp_transport_failures_total", "Total MCP transport errors.", ("server", "transport"))
        self._def_counter("finpilot_mcp_auth_rejections_total", "Total MCP HTTP 401/403 authorization rejections (e.g. revoked sessions).", ("server", "transport"))
        self._def_counter("finpilot_mcp_reconnects_total", "Total MCP reconnect attempts.", ("server", "transport"))
        self._def_counter("finpilot_mcp_timeouts_total", "Total MCP request timeouts.", ("server", "transport"))

        # LLM (Ollama)
        self._def_counter("finpilot_llm_requests_total", "Total local LLM inference requests.", ("model", "outcome"))
        self._def_histogram("finpilot_llm_inference_duration_ms", "Local LLM inference duration in ms.", ("model",))
        self._def_counter("finpilot_llm_tokens_total", "Total LLM prompt/completion tokens reported by Ollama.", ("model", "kind"))
        self._def_histogram("finpilot_llm_tool_selection_duration_ms", "LLM tool selection phase duration in ms.", ())
        self._def_histogram("finpilot_llm_candidate_retrieval_duration_ms", "Candidate tool retrieval & ranking duration in ms.", ())
        self._def_counter("finpilot_llm_model_invoked_total", "Total assistant turns invoking local Ollama.", ())
        self._def_counter("finpilot_llm_deterministic_total", "Total assistant turns handled deterministically without calling Ollama.", ("mode",))
        self._def_counter("finpilot_llm_clarifications_total", "Total clarification responses returned by assistant.", ())
        self._def_counter("finpilot_llm_multi_intent_total", "Total multi-intent planner executions by outcome.", ("outcome",))
        self._def_counter("finpilot_llm_grounding_reasons_total", "Total grounding validator override reasons by category.", ("category",))
        self._def_counter("finpilot_llm_fallbacks_total", "Total deterministic routing fallbacks.", ())
        self._def_counter("finpilot_llm_prose_overrides_total", "Total grounded prose overrides.", ())
        self._def_counter("finpilot_llm_invalid_structured_total", "Total invalid structured LLM outputs.", ())

        # Database
        self._def_histogram("finpilot_db_query_duration_ms", "Database statement duration by SQL verb in ms.", ("role", "op"))
        self._def_gauge("finpilot_db_pool_checked_out", "Checked-out SQLAlchemy pool connections.", ("role",))
        self._def_gauge("finpilot_db_pool_size", "Configured SQLAlchemy pool size.", ("role",))
        self._def_histogram("finpilot_db_pool_acquire_ms", "SQLAlchemy connection pool acquire delay in ms.", ("role",))
        self._def_counter("finpilot_db_rollbacks_total", "Database transaction rollback count.", ("role",))

        # OCR
        self._def_histogram("finpilot_ocr_processing_duration_ms", "Receipt OCR processing duration in ms.", ())
        self._def_counter("finpilot_ocr_jobs_total", "Total receipt OCR jobs by outcome.", ("outcome",))
        self._def_gauge("finpilot_ocr_active_jobs", "Currently running OCR jobs.", ())
        self._def_gauge("finpilot_ocr_queue_depth", "Queued OCR jobs waiting for a worker.", ())

        # Reports
        self._def_histogram("finpilot_report_generation_duration_ms", "Report generation duration in ms.", ("format",))
        self._def_counter("finpilot_report_exports_total", "Total report exports by format and outcome.", ("format", "outcome"))

        # Approvals
        self._def_counter("finpilot_approvals_total", "Financial approval lifecycle events by action.", ("action",))

    def _def_counter(self, name: str, help_text: str, label_names: tuple[str, ...]) -> None:
        self._metrics[name] = _MetricDef(name, "counter", help_text, label_names)

    def _def_gauge(self, name: str, help_text: str, label_names: tuple[str, ...]) -> None:
        self._metrics[name] = _MetricDef(name, "gauge", help_text, label_names)

    def _def_histogram(
        self,
        name: str,
        help_text: str,
        label_names: tuple[str, ...],
        buckets: tuple[float, ...] = DEFAULT_MS_BUCKETS,
    ) -> None:
        self._metrics[name] = _MetricDef(name, "histogram", help_text, label_names, buckets=buckets)

    def _resolve_key(self, m: _MetricDef, labels: dict[str, str] | None) -> tuple[str, ...]:
        key = _canonical_key(m.label_names, labels or {})
        store = m.histograms if m.kind == "histogram" else m.values
        if key not in store and len(store) >= self._max_series:
            return tuple(_OVERFLOW_LABEL for _ in m.label_names)
        return key

    def _redis_metric_key(self, kind: str, name: str) -> str:
        return f"{get_redis_prefix()}m:{kind}:{name}"

    def _redis_events_key(self) -> str:
        return f"{get_redis_prefix()}m:events"

    def _encode_key(self, key: tuple[str, ...]) -> str:
        import json

        return json.dumps(list(key), separators=(",", ":"))

    def _decode_key(self, raw: str) -> tuple[str, ...]:
        import json

        try:
            vals = json.loads(raw)
            return tuple(str(v) for v in vals)
        except Exception:
            return ()

    def inc_counter(self, name: str, value: float = 1.0, **labels: str) -> None:
        with self._lock:
            m = self._metrics.get(name)
            if m is None or m.kind != "counter":
                return
            key = self._resolve_key(m, labels)
            m.values[key] = m.values.get(key, 0.0) + float(value)
        client = get_redis_client()
        if client is not None:
            try:
                client.hincrbyfloat(self._redis_metric_key("c", name), self._encode_key(key), float(value))
            except Exception as exc:
                mark_redis_failure(exc)

    def set_gauge(self, name: str, value: float, **labels: str) -> None:
        with self._lock:
            m = self._metrics.get(name)
            if m is None or m.kind != "gauge":
                return
            key = self._resolve_key(m, labels)
            m.values[key] = float(value)
        client = get_redis_client()
        if client is not None:
            try:
                client.hset(self._redis_metric_key("g", name), self._encode_key(key), float(value))
            except Exception as exc:
                mark_redis_failure(exc)

    def inc_gauge(self, name: str, delta: float = 1.0, **labels: str) -> None:
        with self._lock:
            m = self._metrics.get(name)
            if m is None or m.kind != "gauge":
                return
            key = self._resolve_key(m, labels)
            m.values[key] = m.values.get(key, 0.0) + float(delta)
        client = get_redis_client()
        if client is not None:
            try:
                client.hincrbyfloat(self._redis_metric_key("g", name), self._encode_key(key), float(delta))
            except Exception as exc:
                mark_redis_failure(exc)

    def observe(self, name: str, value: float, **labels: str) -> None:
        val = max(0.0, float(value))
        buckets: tuple[float, ...] = ()
        with self._lock:
            m = self._metrics.get(name)
            if m is None or m.kind != "histogram":
                return
            key = self._resolve_key(m, labels)
            buckets = m.buckets
            st = m.histograms.get(key)
            if st is None:
                st = _HistogramState(bucket_counts=[0] * len(m.buckets))
                m.histograms[key] = st
            st.count += 1
            st.total += val
            if val < st.minimum:
                st.minimum = val
            if val > st.maximum:
                st.maximum = val
            for idx, bound in enumerate(m.buckets):
                if val <= bound:
                    st.bucket_counts[idx] += 1
        client = get_redis_client()
        if client is not None:
            try:
                ekey = self._encode_key(key)
                hkey = self._redis_metric_key("h", name)
                pipe = client.pipeline(transaction=False)
                pipe.hincrby(hkey, f"{ekey}|cnt", 1)
                pipe.hincrbyfloat(hkey, f"{ekey}|sum", val)
                for idx, bound in enumerate(buckets):
                    if val <= bound:
                        pipe.hincrby(hkey, f"{ekey}|b{idx}", 1)
                pipe.execute()
                # Track exact min/max bounds best-effort without Lua overhead
                cur_min = client.hget(hkey, f"{ekey}|min")
                if cur_min is None or val < float(cur_min):
                    client.hset(hkey, f"{ekey}|min", val)
                cur_max = client.hget(hkey, f"{ekey}|max")
                if cur_max is None or val > float(cur_max):
                    client.hset(hkey, f"{ekey}|max", val)
            except Exception as exc:
                mark_redis_failure(exc)

    def record_event(
        self,
        *,
        component: str,
        event: str,
        outcome: str,
        duration_ms: float | None = None,
        mcp_server: str | None = None,
        tool_name: str | None = None,
        transport: str | None = None,
        error_class: str | None = None,
    ) -> None:
        """Append a sanitized allowlisted operational event to the bounded ring buffer."""
        entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "component": redact_sensitive_text(component, max_len=48),
            "event": redact_sensitive_text(event, max_len=64),
            "outcome": redact_sensitive_text(outcome, max_len=24),
        }
        cid = get_correlation_id()
        if cid:
            entry["correlation_id"] = cid
        if duration_ms is not None:
            entry["duration_ms"] = round(float(duration_ms), 2)
        if mcp_server:
            entry["mcp_server"] = redact_sensitive_text(mcp_server, max_len=32)
        if tool_name:
            entry["tool_name"] = redact_sensitive_text(tool_name, max_len=64)
        if transport:
            entry["transport"] = redact_sensitive_text(transport, max_len=24)
        if error_class:
            entry["error_class"] = redact_sensitive_text(error_class, max_len=64)
        with self._lock:
            self._recent_events.appendleft(entry)
        client = get_redis_client()
        if client is not None:
            try:
                import json

                ek = self._redis_events_key()
                pipe = client.pipeline(transaction=False)
                pipe.lpush(ek, json.dumps(entry))
                pipe.ltrim(ek, 0, 99)
                pipe.execute()
            except Exception as exc:
                mark_redis_failure(exc)

    def reset(self) -> None:
        """Clear metric values and event buffer (intended for isolated tests)."""
        with self._lock:
            self._metrics.clear()
            self._recent_events.clear()
            self._started_at_mono = time.monotonic()
            self._started_at_utc = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            self._register_defaults()
        client = get_redis_client()
        if client is not None:
            try:
                prefix = f"{get_redis_prefix()}m:*"
                keys = list(client.scan_iter(match=prefix, count=200))
                if keys:
                    client.delete(*keys)
            except Exception:
                pass

    def _load_shared_snapshot_defs(self) -> tuple[dict[str, _MetricDef], list[dict[str, Any]], str] | None:
        """Hydrate metrics across workers from Redis when configured and reachable."""
        client = get_redis_client()
        if client is None:
            return None
        import json

        try:
            with self._lock:
                templates = [
                    (m.name, m.kind, m.help_text, m.label_names, m.buckets)
                    for m in self._metrics.values()
                ]
            hydrated: dict[str, _MetricDef] = {}
            for name, kind, help_txt, label_names, buckets in templates:
                md = _MetricDef(name, kind, help_txt, label_names, buckets=buckets)
                if kind in ("counter", "gauge"):
                    raw_map = client.hgetall(self._redis_metric_key("c" if kind == "counter" else "g", name))
                    for ek, rv in raw_map.items():
                        md.values[self._decode_key(ek)] = float(rv)
                else:
                    raw_map = client.hgetall(self._redis_metric_key("h", name))
                    grouped: dict[str, _HistogramState] = {}
                    for field_k, rv in raw_map.items():
                        if "|" not in field_k:
                            continue
                        ek, suf = field_k.rsplit("|", 1)
                        st = grouped.setdefault(ek, _HistogramState(bucket_counts=[0] * len(buckets)))
                        if suf == "cnt":
                            st.count = int(float(rv))
                        elif suf == "sum":
                            st.total = float(rv)
                        elif suf == "min":
                            st.minimum = float(rv)
                        elif suf == "max":
                            st.maximum = float(rv)
                        elif suf.startswith("b") and suf[1:].isdigit():
                            idx = int(suf[1:])
                            if 0 <= idx < len(buckets):
                                st.bucket_counts[idx] = int(float(rv))
                    for ek, st in grouped.items():
                        if st.count > 0:
                            if st.minimum == float("inf"):
                                st.minimum = 0.0
                            md.histograms[self._decode_key(ek)] = st
                hydrated[name] = md
            raw_events = client.lrange(self._redis_events_key(), 0, 99)
            events: list[dict[str, Any]] = []
            for item in raw_events:
                try:
                    obj = json.loads(item)
                    if isinstance(obj, dict):
                        events.append(obj)
                except Exception:
                    continue
            return hydrated, events, "redis_shared_multi_worker"
        except Exception as exc:
            mark_redis_failure(exc)
            return None

    def _serialize_metric(self, m: _MetricDef) -> dict[str, Any]:
        if m.kind in ("counter", "gauge"):
            return {
                "kind": m.kind,
                "help": m.help_text,
                "series": [
                    {
                        "labels": dict(zip(m.label_names, key)),
                        "value": round(val, 4),
                    }
                    for key, val in sorted(m.values.items())
                ],
            }
        serialized_series = [
            {
                "labels": dict(zip(m.label_names, key)),
                "count": st.count,
                "sum_ms": round(st.total, 2),
                "mean_ms": round(st.total / st.count, 2) if st.count else None,
                "min_ms": round(st.minimum, 2) if st.count else None,
                "p50_ms": _estimate_percentile(st, m.buckets, 0.50),
                "p95_ms": _estimate_percentile(st, m.buckets, 0.95),
                "max_ms": round(st.maximum, 2) if st.count else None,
                "bucket_counts": list(st.bucket_counts),
                "percentile_method": "histogram_linear_interpolation",
            }
            for key, st in sorted(m.histograms.items())
        ]
        pooled = pool_histogram_states(list(m.histograms.values()), m.buckets)
        slowest: dict[str, Any] | None = None
        non_empty = [s for s in serialized_series if s["count"] > 0 and s["p95_ms"] is not None]
        if non_empty:
            top = max(non_empty, key=lambda s: (float(s["p95_ms"]), float(s["max_ms"] or 0.0)))
            slowest = {
                "labels": top["labels"],
                "count": top["count"],
                "p95_ms": top["p95_ms"],
                "max_ms": top["max_ms"],
            }
        return {
            "kind": "histogram",
            "help": m.help_text,
            "buckets_ms": list(m.buckets),
            "percentile_method": "pooled_histogram_linear_interpolation",
            "pooled": pooled,
            "slowest_series": slowest,
            "series": serialized_series,
        }

    def snapshot_dict(self) -> dict[str, Any]:
        """Return a bounded sanitized JSON snapshot of all metrics and recent events."""
        proc = sample_process_resources()
        shared = self._load_shared_snapshot_defs()
        if shared is not None:
            hydrated, recent, scope = shared
            metrics_out = {name: self._serialize_metric(m) for name, m in hydrated.items()}
            with self._lock:
                uptime_s = round(time.monotonic() - self._started_at_mono, 2)
                started_utc = self._started_at_utc
            reset_note = "Counters and histograms persist in Redis across worker restarts until flushed."
        else:
            with self._lock:
                metrics_out = {name: self._serialize_metric(m) for name, m in self._metrics.items()}
                recent = list(self._recent_events)
                uptime_s = round(time.monotonic() - self._started_at_mono, 2)
                started_utc = self._started_at_utc
            scope = "in_process_local_only"
            reset_note = "Counters and histograms reset on process restart."
        return {
            "schema_version": "3b.1",
            "started_at_utc": started_utc,
            "uptime_seconds": uptime_s,
            "scope": scope,
            "units": {"duration": "milliseconds", "memory": "MiB", "cpu": "seconds"},
            "reset_behavior": reset_note,
            "process": proc,
            "metrics": metrics_out,
            "recent_events": recent,
        }

    def render_prometheus(self) -> str:
        """Render all registered metrics plus process gauges in Prometheus 0.0.4 text format."""
        proc = sample_process_resources()
        shared = self._load_shared_snapshot_defs()
        lines: list[str] = []
        source_metrics = shared[0] if shared is not None else None
        with self._lock:
            items = list((source_metrics if source_metrics is not None else self._metrics).items())
            for name, m in items:
                lines.append(f"# HELP {name} {m.help_text}")
                lines.append(f"# TYPE {name} {m.kind}")
                if m.kind in ("counter", "gauge"):
                    for key, val in sorted(m.values.items()):
                        lbl = _format_labels(m.label_names, key)
                        lines.append(f"{name}{lbl} {val}")
                else:
                    for key, st in sorted(m.histograms.items()):
                        base_pairs = list(zip(m.label_names, key))
                        for bound, c in zip(m.buckets, st.bucket_counts):
                            b_lbl = _format_labels(
                                tuple(k for k, _ in base_pairs) + ("le",),
                                tuple(v for _, v in base_pairs) + (str(bound),),
                            )
                            lines.append(f"{name}_bucket{b_lbl} {c}")
                        inf_lbl = _format_labels(
                            tuple(k for k, _ in base_pairs) + ("le",),
                            tuple(v for _, v in base_pairs) + ("+Inf",),
                        )
                        lines.append(f"{name}_bucket{inf_lbl} {st.count}")
                        sum_lbl = _format_labels(m.label_names, key)
                        lines.append(f"{name}_sum{sum_lbl} {round(st.total, 4)}")
                        lines.append(f"{name}_count{sum_lbl} {st.count}")

        if proc.get("rss_mib") is not None:
            lines.append("# HELP finpilot_process_rss_mib Current process working-set memory in MiB.")
            lines.append("# TYPE finpilot_process_rss_mib gauge")
            lines.append(f"finpilot_process_rss_mib {proc['rss_mib']}")
        if proc.get("cpu_seconds_total") is not None:
            lines.append("# HELP finpilot_process_cpu_seconds_total Total CPU time consumed in seconds.")
            lines.append("# TYPE finpilot_process_cpu_seconds_total counter")
            lines.append(f"finpilot_process_cpu_seconds_total {proc['cpu_seconds_total']}")
        lines.append("# HELP finpilot_process_active_tasks Active asyncio tasks on the event loop.")
        lines.append("# TYPE finpilot_process_active_tasks gauge")
        lines.append(f"finpilot_process_active_tasks {proc['active_tasks']}")
        return "\n".join(lines) + "\n"


_REGISTRY = BoundedMetricsRegistry()


def get_metrics_registry() -> BoundedMetricsRegistry:
    return _REGISTRY
