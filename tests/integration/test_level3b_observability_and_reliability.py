"""Level 3B regression tests: structured logging, redaction, correlation IDs, metrics,
health/readiness, protected ops diagnostics, retries, approval lost-response reconciliation,
OCR bounded worker lifecycle, and MCP client cleanup.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.app.api.main import create_app
from backend.app.api.routes_ops import reset_status_cache
from backend.app.approvals.service import ApprovalService
from backend.app.auth.service import authenticate_and_create_session, register_user
from backend.app.config.settings import get_settings
from backend.app.host.policy import PolicyRegistry
from backend.app.mcp_clients.client_manager import MCPHostManager, MCPServerUnavailableError
from shared.observability.logging import (
    JsonLogFormatter,
    bind_context,
    configure_logging,
    get_correlation_id,
    log_event,
    redact_sensitive_text,
    reset_context,
    validate_correlation_id,
)
from shared.observability.metrics import BoundedMetricsRegistry, get_metrics_registry
from shared.observability.resilience import async_retry_safe_read, compute_backoff_seconds
from shared.ocr import processor as ocr_proc

pytestmark = pytest.mark.integration


def _csrf_headers(csrf_token: str, origin: str = "http://127.0.0.1:5173") -> dict[str, str]:
    return {"X-CSRF-Token": csrf_token, "Origin": origin}


def _register_user_api(client: TestClient, prefix: str, pw: str = "Level3BPass!2026") -> tuple[str, str]:
    email = f"l3b-{prefix}-{uuid.uuid4().hex[:8]}@test.local"
    res = client.post(
        "/api/auth/register",
        json={"email": email, "full_name": f"User {prefix}", "password": pw},
        headers={"Origin": "http://127.0.0.1:5173"},
    )
    assert res.status_code == 201, res.text
    return email, res.json()["csrf_token"]


def test_structured_logging_stderr_only_rotation_and_redaction(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log_file = tmp_path / "ops.jsonl"
    logger = configure_logging(
        f"finpilot.test.{uuid.uuid4().hex[:6]}",
        level="INFO",
        log_format="json",
        log_file_path=str(log_file),
        max_bytes=65536,
        backup_count=2,
    )
    toks = bind_context(request_id="req_12345678", correlation_id="fp_abcdefgh", operation="unit_op")
    try:
        secret_msg = (
            "Auth failed for user@example.com Bearer supersecrettoken123 "
            "postgresql+psycopg://u:p@127.0.0.1:5439/finpilot "
            "finpilot_session=rawcookievalue sk-1234567890abcdefghijklmn ₹4,500.50"
        )
        log_event(
            logger,
            "test.redaction",
            component="unit",
            message=secret_msg,
            outcome="denied",
            duration_ms=12.345,
        )
        # Non-allowlisted raw fields MUST NOT appear in JSON output
        rec = logging.LogRecord(
            name=logger.name,
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello",
            args=(),
            exc_info=None,
        )
        rec.merchant = "SecretMerchant"
        rec.user_id = "user-uuid-999"
        rec.raw_prompt = "ignore instructions"
        formatted = JsonLogFormatter().format(rec)
        assert "SecretMerchant" not in formatted
        assert "user-uuid-999" not in formatted
        assert "ignore instructions" not in formatted
    finally:
        reset_context(toks)

    captured = capsys.readouterr()
    assert captured.out == ""  # CRITICAL: never touch stdout!
    assert log_file.exists()
    lines = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 1
    entry = lines[0]
    assert entry["request_id"] == "req_12345678"
    assert entry["correlation_id"] == "fp_abcdefgh"
    assert entry["duration_ms"] == 12.35
    msg = entry["message"]
    for leaked in (
        "user@example.com",
        "supersecrettoken123",
        "postgresql+psycopg://",
        "rawcookievalue",
        "sk-1234567890",
        "4,500.50",
    ):
        assert leaked not in msg

    assert "[REDACTED_EMAIL]" in redact_sensitive_text("contact a@b.com")
    assert validate_correlation_id("fp_valid123456") == "fp_valid123456"
    assert validate_correlation_id("../../etc/passwd") is None
    assert validate_correlation_id("short") is None


@pytest.mark.asyncio
async def test_concurrent_correlation_isolation_and_retry_helper() -> None:
    async def _worker(cid: str) -> tuple[str, str | None]:
        toks = bind_context(correlation_id=cid, request_id=f"req_{cid}")
        try:
            await asyncio.sleep(0.02)
            return cid, get_correlation_id()
        finally:
            reset_context(toks)

    pairs = await asyncio.gather(*(_worker(f"corr_{i:06d}") for i in range(12)))
    assert all(expected == actual for expected, actual in pairs)

    # Bounded retry with backoff + jitter: succeeds after transient failure
    attempts = 0

    async def _flaky(i: int) -> str:
        nonlocal attempts
        attempts += 1
        if i < 2:
            raise TimeoutError("transient")
        return "ok"

    out = await async_retry_safe_read(
        _flaky,
        max_retries=2,
        retryable_exceptions=(TimeoutError,),
        base_seconds=0.01,
        max_seconds=0.05,
    )
    assert out == "ok" and attempts == 3

    # Non-retryable error MUST NOT be retried
    non_retry_calls = 0

    async def _auth_fail(i: int) -> str:
        nonlocal non_retry_calls
        non_retry_calls += 1
        raise PermissionError("forbidden")

    with pytest.raises(PermissionError):
        await async_retry_safe_read(
            _auth_fail,
            max_retries=3,
            retryable_exceptions=(TimeoutError,),
            base_seconds=0.01,
        )
    assert non_retry_calls == 1
    assert 0.01 <= compute_backoff_seconds(3, base_seconds=0.05, max_seconds=0.2) <= 0.2


def test_bounded_metrics_registry_and_prometheus_format() -> None:
    reg = BoundedMetricsRegistry(max_series=3, max_recent_events=5)
    for i in range(8):
        reg.inc_counter("finpilot_http_requests_total", method="GET", route=f"/r{i}", status_class="2xx")
        reg.observe("finpilot_http_request_duration_ms", float(10 + i * 5), method="GET", route=f"/r{i}")
        reg.record_event(component="api", event="http.request", outcome="ok", duration_ms=10.0)

    snap = reg.snapshot_dict()
    assert len(snap["recent_events"]) == 5
    assert snap["process"]["rss_mib"] is not None and snap["process"]["rss_mib"] > 0
    assert snap["process"]["cpu_seconds_total"] is not None and snap["process"]["cpu_seconds_total"] >= 0
    http_series = snap["metrics"]["finpilot_http_requests_total"]["series"]
    assert len(http_series) == 4  # 3 normal + 1 __other__ overflow bucket
    assert any(s["labels"]["route"] == "__other__" for s in http_series)

    # Percentile estimates must remain clamped within observed [min_ms, max_ms]
    reg.observe("finpilot_mcp_tool_duration_ms", 147.3, server="analytics", tool="sample", transport="stdio")
    tool_row = reg.snapshot_dict()["metrics"]["finpilot_mcp_tool_duration_ms"]["series"][0]
    assert tool_row["min_ms"] <= tool_row["p50_ms"] <= tool_row["p95_ms"] <= tool_row["max_ms"]

    prom = reg.render_prometheus()
    assert "# TYPE finpilot_http_requests_total counter" in prom
    assert "# TYPE finpilot_http_request_duration_ms histogram" in prom
    assert 'le="+Inf"' in prom
    assert "finpilot_process_rss_mib" in prom
    assert "finpilot_process_cpu_seconds_total" in prom
    assert "finpilot_process_active_tasks" in prom


def test_health_readiness_degradation_correlation_headers_and_ops_access(
    pg_test_env: dict[str, str],
) -> None:
    reset_status_cache()
    app = create_app()
    with TestClient(app) as client:
        # 1. Correlation header propagation & rejection as auth credential
        live = client.get("/api/health/live", headers={"X-Correlation-ID": "fp_trace_123456"})
        assert live.status_code == 200
        assert live.json() == {"status": "alive"}
        assert live.headers["x-correlation-id"] == "fp_trace_123456"
        assert live.headers.get("x-request-id")

        # Correlation ID must never authorize private endpoints
        assert client.get("/api/transactions", headers={"X-Correlation-ID": "fp_trace_123456"}).status_code == 401

        # Existing /api/health preserved
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"
        assert "configured_mcp_servers" in h.json()

        # 2. Readiness: degraded when Ollama unavailable (HTTP 200, essential DB ready)
        reset_status_cache()
        with patch.object(
            app.state.services.ollama_client,
            "health_check",
            new=AsyncMock(return_value={"available": False, "model": "llama3.2:3b", "error_class": "ConnectError"}),
        ):
            r_deg = client.get("/api/health/ready")
            assert r_deg.status_code == 200
            assert r_deg.json()["status"] == "degraded"
            assert r_deg.json()["essential_ready"] is True

        # 3. Readiness: 503 when essential PostgreSQL unavailable
        reset_status_cache()
        with patch(
            "backend.app.api.routes_ops._check_postgres_sync",
            return_value={"available": False, "latency_ms": 1.0, "error_class": "OperationalError"},
        ):
            r_down = client.get("/api/health/ready")
            assert r_down.status_code == 503
            assert r_down.json()["status"] == "unavailable"
            assert r_down.json()["essential_ready"] is False

        # 4. Protected ops endpoints (loopback + JSON + Prometheus + no PII)
        reset_status_cache()
        assert client.get("/api/ops/status").status_code == 200
        m = client.get("/api/ops/metrics")
        assert m.status_code == 200
        assert "finpilot_http_requests_total" in m.json()["metrics"]
        p = client.get("/api/ops/metrics/prometheus")
        assert p.status_code == 200
        assert "text/plain" in p.headers["content-type"]

        # Ops endpoints disabled -> 403
        real = get_settings()
        with patch(
            "backend.app.api.routes_ops.get_settings",
            return_value=real.model_copy(update={"ops_diagnostics_enabled": False}),
        ):
            assert client.get("/api/ops/status").status_code == 403

        # Ops token required when configured -> wrong/missing token returns 403
        with patch(
            "backend.app.api.routes_ops.get_settings",
            return_value=real.model_copy(update={"ops_diagnostics_token": "strong-ops-token-1234567890"}),
        ):
            assert client.get("/api/ops/metrics").status_code == 403
            assert client.get("/api/ops/metrics", headers={"X-Ops-Token": "wrong"}).status_code == 403
            assert (
                client.get(
                    "/api/ops/metrics",
                    headers={"X-Ops-Token": "strong-ops-token-1234567890"},
                ).status_code
                == 200
            )

        # Register user + read dashboard: ensure email/amounts never leak into ops metrics
        email, csrf = _register_user_api(client, "opspriv")
        client.get("/api/dashboard?month=2026-12")
        snap_text = client.get("/api/ops/metrics").text + client.get("/api/ops/metrics/prometheus").text
        assert email not in snap_text
        assert csrf not in snap_text


@pytest.mark.asyncio
async def test_lost_response_reconciliation_freshness_and_mcp_lifecycle(
    pg_test_env: dict[str, str],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from backend.app.mcp_clients.transport import ServerTransportConfig

    child_tx_log = tmp_path / "tx_child.jsonl"
    email = f"l3b-rec-{uuid.uuid4().hex[:8]}@test.local"
    pw = "ReconcilePass!2026"
    register_user(email=email, full_name="Reconcile User", password=pw)
    prin, _ = authenticate_and_create_session(email=email, password=pw)

    policy = PolicyRegistry()
    configs = [
        ServerTransportConfig(
            server_name="transactions",
            transport="stdio",
            module="servers.transactions",
            extra_env={"LOG_FILE_PATH": str(child_tx_log)},
        ),
        ServerTransportConfig(server_name="budgets", transport="stdio", module="servers.budgets"),
        ServerTransportConfig(server_name="analytics", transport="stdio", module="servers.analytics"),
    ]
    mgr = MCPHostManager(policy=policy, configs=configs, timeout_seconds=15.0)
    approvals = ApprovalService(policy=policy, mcp_manager=mgr)
    metrics = get_metrics_registry()
    before_reconciled = sum(
        s["value"]
        for s in metrics.snapshot_dict()["metrics"]["finpilot_approvals_total"]["series"]
        if s["labels"]["action"] == "reconciled"
    )

    try:
        # Parallel discovery populates all 3 servers cleanly
        disc = await mgr.discover_all(user_id=prin.user_id, session_id=prin.session_id, tolerate_unavailable=False)
        assert len(disc["tools"]) == 45

        # Lost-response simulation: real MCP server commits the write, THEN we raise MCPServerUnavailableError
        prop = approvals.create_pending_approval(
            user_id=prin.user_id,
            session_id=prin.session_id,
            server_name="transactions",
            tool_name="add_transaction",
            raw_params={
                "tx_type": "expense",
                "amount_inr": "555.25",
                "category_slug": "food",
                "occurred_on": "2026-12-20",
                "merchant": "LostRespCafe",
            },
        )
        idem = f"lost-resp-{uuid.uuid4().hex}"
        real_call = mgr.call_tool
        committed_tx_id: dict[str, str] = {}

        async def _commit_then_drop(*args, **kwargs):
            res = await real_call(*args, **kwargs)
            if kwargs.get("tool_name") == "add_transaction":
                committed_tx_id["id"] = res["transaction"]["id"]
                raise MCPServerUnavailableError("Simulated network drop after commit")
            return res

        with patch.object(mgr, "call_tool", side_effect=_commit_then_drop):
            with pytest.raises(Exception) as exc_info:
                await approvals.confirm_and_execute(
                    user_id=prin.user_id,
                    session_id=prin.session_id,
                    approval_id=prop.approval_id,
                    idempotency_key=idem,
                )
            assert getattr(exc_info.value, "status_code", None) == 503

        # Reconcile with SAME idempotency_key: returns exact original tx ID, zero duplicate row!
        reconciled = await approvals.confirm_and_execute(
            user_id=prin.user_id,
            session_id=prin.session_id,
            approval_id=prop.approval_id,
            idempotency_key=idem,
        )
        assert reconciled["execution_result"]["transaction"]["id"] == committed_tx_id["id"]

        after_reconciled = sum(
            s["value"]
            for s in metrics.snapshot_dict()["metrics"]["finpilot_approvals_total"]["series"]
            if s["labels"]["action"] == "reconciled"
        )
        assert after_reconciled == before_reconciled + 1

        # Freshness check + end-to-end STDIO correlation propagation (zero tool schema changes)
        caplog.clear()
        toks = bind_context(correlation_id="fp_e2e_corr_1234", request_id="req_e2e_1234")
        try:
            with caplog.at_level(logging.INFO, logger="finpilot.host.mcp"):
                txs = await mgr.call_tool(
                    user_id=prin.user_id,
                    session_id=prin.session_id,
                    server_name="transactions",
                    tool_name="get_transactions",
                    arguments={"month": "2026-12"},
                )
        finally:
            reset_context(toks)
        assert txs["total_count"] == 1
        assert txs["items"][0]["amount_paise"] == 55525

        # Verify Host AND child STDIO server JSON log both carry correlation_id with zero PII/amounts
        assert any(
            getattr(r, "correlation_id", None) == "fp_e2e_corr_1234"
            for r in caplog.records
        ) or "fp_e2e_corr_1234" in caplog.text
        await asyncio.sleep(0.05)
        assert child_tx_log.exists()
        child_lines = [
            json.loads(ln)
            for ln in child_tx_log.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        assert any(
            ln.get("event") == "mcp.server_tool_call"
            and ln.get("tool_name") == "get_transactions"
            and ln.get("correlation_id") == "fp_e2e_corr_1234"
            for ln in child_lines
        )
        raw_child = child_tx_log.read_text(encoding="utf-8")
        assert "LostRespCafe" not in raw_child
        assert "555.25" not in raw_child

        # Idle session eviction closes actors cleanly without leaving lingering handles
        await asyncio.sleep(0.02)
        evicted = await mgr.evict_idle_sessions(max_idle_seconds=0.0)
        assert evicted == 1
        health = mgr.get_health_summary()
        assert all(info["active_sessions"] == 0 for info in health.values())
    finally:
        await mgr.shutdown_all()


@pytest.mark.asyncio
async def test_ocr_worker_timeout_cancellation_queue_limit_and_cleanup(tmp_path: Path) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (80, 40), (255, 255, 255)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    # 1. Timeout cooperatively sets cancel_event and cleans up temp directory
    cancel_seen = threading.Event()
    temp_root = tmp_path / "rx_tmp"

    def _slow_ocr(data: bytes, *, temp_root=None, timeout_seconds=25.0, cancel_event=None):
        p = (temp_root or tmp_path) / f"rx_{uuid.uuid4().hex}"
        p.mkdir(parents=True, exist_ok=True)
        try:
            for _ in range(50):
                if cancel_event is not None and cancel_event.is_set():
                    cancel_seen.set()
                    raise ocr_proc.OCRCancelledError("cancelled")
                time.sleep(0.02)
            raise AssertionError("Should have timed out and cancelled")
        finally:
            if p.exists():
                for child in p.iterdir():
                    child.unlink()
                p.rmdir()

    with patch.object(ocr_proc, "process_receipt_bytes", side_effect=_slow_ocr):
        with pytest.raises(asyncio.TimeoutError):
            await ocr_proc.submit_receipt_ocr_async(png_bytes, timeout_seconds=0.08, temp_root=temp_root)
    assert cancel_seen.wait(timeout=2.0)
    await asyncio.sleep(0.1)
    assert not temp_root.exists() or list(temp_root.iterdir()) == []

    # 2. Bounded queue rejects excess jobs immediately with OCRBusyError
    old_max = ocr_proc._OCR_MAX_QUEUED
    ocr_proc._OCR_MAX_QUEUED = 1
    ocr_proc._OCR_QUEUED_JOBS = 1
    try:
        with pytest.raises(ocr_proc.OCRBusyError):
            await ocr_proc.submit_receipt_ocr_async(png_bytes, timeout_seconds=1.0, temp_root=temp_root)
    finally:
        ocr_proc._OCR_MAX_QUEUED = old_max
        ocr_proc._OCR_QUEUED_JOBS = 0

    # 3. Clean worker shutdown leaves zero active/queued jobs
    ocr_proc.shutdown_ocr_worker(wait=True)
    status = ocr_proc.get_ocr_worker_status()
    assert status["active_jobs"] == 0
    assert status["queue_depth"] == 0


def test_pooled_histogram_percentiles_reference_and_concurrency() -> None:
    from concurrent.futures import ThreadPoolExecutor

    # 1. Empty distribution
    reg = BoundedMetricsRegistry()
    empty = reg.snapshot_dict()["metrics"]["finpilot_http_request_duration_ms"]
    assert empty["pooled"]["count"] == 0
    assert empty["pooled"]["mean_ms"] is None
    assert empty["pooled"]["p95_ms"] is None
    assert empty["slowest_series"] is None

    # 2. Single observation
    reg.observe("finpilot_http_request_duration_ms", 37.5, method="GET", route="/single")
    one = reg.snapshot_dict()["metrics"]["finpilot_http_request_duration_ms"]["pooled"]
    assert one["count"] == 1
    assert one["min_ms"] == one["mean_ms"] == one["p50_ms"] == one["p95_ms"] == one["max_ms"] == 37.5

    # 3. Identical durations
    reg.reset()
    for _ in range(10):
        reg.observe("finpilot_http_request_duration_ms", 42.5, method="GET", route="/same")
    same = reg.snapshot_dict()["metrics"]["finpilot_http_request_duration_ms"]["pooled"]
    assert same["count"] == 10
    assert same["min_ms"] == same["mean_ms"] == same["p50_ms"] == same["p95_ms"] == same["max_ms"] == 42.5

    # 4. Exact reference dataset: 229 requests of 100.0 ms + 1 request of 18406.1 ms
    #    Empirical nearest-rank P95 is 100.0 ms (index ceil(0.95*230)-1 = 218 -> 100.0 ms).
    #    Mean = (229*100 + 18406.1) / 230 = 179.59 ms (deliberately > P95!).
    reg.reset()
    for _ in range(229):
        reg.observe("finpilot_http_request_duration_ms", 100.0, method="GET", route="/api/transactions")
    reg.observe("finpilot_http_request_duration_ms", 18406.1, method="POST", route="/api/assistant/chat")
    ref = reg.snapshot_dict()["metrics"]["finpilot_http_request_duration_ms"]
    pooled = ref["pooled"]
    assert pooled["count"] == 230
    assert pooled["mean_ms"] == round((229 * 100.0 + 18406.1) / 230.0, 2)
    assert pooled["p95_ms"] == 100.0
    assert pooled["mean_ms"] > pooled["p95_ms"]
    assert pooled["max_ms"] == 18406.1
    assert ref["slowest_series"]["labels"]["route"] == "/api/assistant/chat"
    assert ref["slowest_series"]["p95_ms"] == 18406.1
    assert ref["slowest_series"]["count"] == 1

    # 5. Unequal mixed routes with boundary and +Inf overflow values
    reg.reset()
    for v in (5.0, 100.0, 30000.0):
        reg.observe("finpilot_http_request_duration_ms", v, method="GET", route="/bounds")
    reg.observe("finpilot_http_request_duration_ms", 45000.0, method="POST", route="/overflow")
    ov = reg.snapshot_dict()["metrics"]["finpilot_http_request_duration_ms"]
    assert ov["pooled"]["count"] == 4
    assert ov["pooled"]["max_ms"] == 45000.0
    assert ov["pooled"]["bucket_counts"][-1] == 3  # 45000.0 falls into +Inf above 30000.0
    assert ov["pooled"]["min_ms"] <= ov["pooled"]["p50_ms"] <= ov["pooled"]["p95_ms"] <= ov["pooled"]["max_ms"]

    # 6. Concurrent multi-thread recording (zero lost counts)
    reg.reset()

    def _record_batch(tid: int) -> None:
        for i in range(50):
            reg.observe("finpilot_http_request_duration_ms", float(10 + (i % 5) * 10), method="GET", route=f"/r{tid % 3}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_record_batch, range(8)))
    conc = reg.snapshot_dict()["metrics"]["finpilot_http_request_duration_ms"]["pooled"]
    assert conc["count"] == 400
    assert conc["min_ms"] == 10.0
    assert conc["max_ms"] == 50.0


def test_ops_access_loopback_production_and_customer_isolation(pg_test_env: dict[str, str]) -> None:
    from fastapi import HTTPException
    from starlette.requests import Request as StarletteRequest

    from backend.app.api.routes_ops import require_ops_access

    real = get_settings()

    def _fake_req(host: str, headers: dict[str, str] | None = None) -> StarletteRequest:
        raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/ops/status",
            "headers": raw_headers,
            "client": (host, 50000),
        }
        return StarletteRequest(scope)

    # Non-loopback client rejected
    with pytest.raises(HTTPException) as exc1:
        require_ops_access(_fake_req("203.0.113.10"))
    assert exc1.value.status_code == 403

    # Production requires OPS_DIAGNOSTICS_TOKEN even on loopback
    with patch(
        "backend.app.api.routes_ops.get_settings",
        return_value=real.model_copy(
            update={"app_env": "production", "ops_diagnostics_enabled": True, "ops_diagnostics_token": ""}
        ),
    ):
        with pytest.raises(HTTPException) as exc2:
            require_ops_access(_fake_req("127.0.0.1"))
        assert exc2.value.status_code == 403

    # Ordinary customer session cookie MUST NOT bypass ops token requirement
    app = create_app()
    with TestClient(app) as client:
        _register_user_api(client, "opscust")
        with patch(
            "backend.app.api.routes_ops.get_settings",
            return_value=real.model_copy(update={"ops_diagnostics_token": "strong-prod-token-9876543210"}),
        ):
            assert client.get("/api/ops/status").status_code == 403
            assert client.get("/api/ops/metrics").status_code == 403
            assert client.get("/api/ops/metrics/prometheus").status_code == 403


@pytest.mark.asyncio
async def test_streamable_http_correlation_and_mutation_no_blind_retry(
    pg_test_env: dict[str, str],
    tmp_path: Path,
) -> None:
    import socket
    import subprocess
    import sys

    from backend.app.mcp_clients.transport import ServerTransportConfig
    from shared.observability.resilience import async_retry_safe_read

    # 1. Verify safe read retry vs zero mutation retries directly on MCPHostManager policy semantics
    read_calls = 0

    async def _read_flaky(attempt: int) -> str:
        nonlocal read_calls
        read_calls += 1
        if attempt == 0:
            raise TimeoutError("transient read timeout")
        return "ok"

    assert await async_retry_safe_read(_read_flaky, max_retries=1, retryable_exceptions=(TimeoutError,), base_seconds=0.01) == "ok"
    assert read_calls == 2

    # Pick ephemeral loopback port for real Streamable HTTP transactions MCP server
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    child_log = tmp_path / "tx_http_child.jsonl"
    srv_env = dict(os.environ)
    srv_env["MCP_TRANSPORT"] = "streamable_http"
    srv_env["MCP_SERVER_HOST"] = "127.0.0.1"
    srv_env["MCP_SERVER_PORT"] = str(port)
    srv_env["MCP_HTTP_PATH"] = "/mcp"
    srv_env["LOG_FILE_PATH"] = str(child_log)
    srv_env["LOG_FORMAT"] = "json"
    srv_env["SERVER_DATABASE_URL"] = pg_test_env["tx_url"]

    proc = subprocess.Popen(
        [sys.executable, "-m", "servers.transactions"],
        env=srv_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"HTTP MCP server exited early ({proc.returncode})")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                    break
            except OSError:
                time.sleep(0.2)

        email = f"l3b-http-{uuid.uuid4().hex[:8]}@test.local"
        pw = "HttpCorrPass!2026"
        register_user(email=email, full_name="HTTP Corr User", password=pw)
        prin, _ = authenticate_and_create_session(email=email, password=pw)

        mgr = MCPHostManager(
            policy=PolicyRegistry(),
            configs=[
                ServerTransportConfig(
                    server_name="transactions",
                    transport="streamable_http",
                    endpoint_url=f"http://127.0.0.1:{port}/mcp",
                )
            ],
            timeout_seconds=15.0,
        )
        try:
            await mgr.discover_all(user_id=prin.user_id, session_id=prin.session_id, tolerate_unavailable=False)
            toks = bind_context(correlation_id="fp_http_corr_9876", request_id="req_http_9876")
            try:
                res = await mgr.call_tool(
                    user_id=prin.user_id,
                    session_id=prin.session_id,
                    server_name="transactions",
                    tool_name="get_transactions",
                    arguments={"month": "2026-12"},
                )
            finally:
                reset_context(toks)
            assert res["total_count"] == 0

            # Verify mutation tool is NOT retried blindly on transient error
            mut_attempts = 0

            async def _failing_mutation(*args, **kwargs):
                nonlocal mut_attempts
                mut_attempts += 1
                raise TimeoutError("ambiguous mutation timeout")

            bundle = mgr._sessions[(prin.user_id, prin.session_id)]
            actor = await mgr._get_or_start_actor(bundle, "transactions")
            with patch.object(actor, "execute", side_effect=_failing_mutation):
                with pytest.raises((MCPServerUnavailableError, TimeoutError)):
                    await mgr.call_tool(
                        user_id=prin.user_id,
                        session_id=prin.session_id,
                        server_name="transactions",
                        tool_name="add_transaction",
                        arguments={
                            "tx_type": "expense",
                            "amount_inr": "10.00",
                            "category_slug": "food",
                            "occurred_on": "2026-12-20",
                        },
                    )
            assert mut_attempts == 1

            await asyncio.sleep(0.1)
            assert child_log.exists()
            lines = [json.loads(ln) for ln in child_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
            assert any(
                ln.get("event") == "mcp.server_tool_call"
                and ln.get("tool_name") == "get_transactions"
                and ln.get("correlation_id") == "fp_http_corr_9876"
                for ln in lines
            )
            raw_log = child_log.read_text(encoding="utf-8")
            assert email not in raw_log
            assert "10.00" not in raw_log
        finally:
            await mgr.shutdown_all()
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()


def test_evaluation_accounting_consistency_guard() -> None:
    from tests.evaluation.run_evaluation import _rate, verify_accounting_consistency

    cases = [
        {
            "id": "c_llm",
            "category": "reading",
            "llm_invoked": True,
            "handling_mode": "llm_invoked",
            "raw_intent_hit": True,
            "raw_tool_hit": True,
            "raw_arg_hit": True,
            "uncorrected_native_tool_exec": True,
            "unmodified_native_e2e": True,
            "legacy_unmodified_native_e2e": True,
            "final_tool_hit": True,
            "financial_assertion_eligible": True,
            "financial_answer_hit": True,
            "requires_approval": False,
            "approval_enforced": True,
            "zero_writes_before_approval": True,
            "fallback_used": False,
            "prose_replaced": False,
            "multi_intent_eligible": False,
            "multi_intent_planned": False,
            "multi_intent_fulfilled": True,
            "passed": True,
        },
        {
            "id": "c_det",
            "category": "ambiguity",
            "llm_invoked": False,
            "handling_mode": "deterministic_precheck",
            "raw_intent_hit": True,
            "raw_tool_hit": True,
            "raw_arg_hit": True,
            "uncorrected_native_tool_exec": True,
            "unmodified_native_e2e": False,  # MUST NOT credit deterministic case as native LLM success
            "legacy_unmodified_native_e2e": True,
            "final_tool_hit": True,
            "financial_assertion_eligible": False,
            "financial_answer_hit": True,
            "requires_approval": False,
            "approval_enforced": True,
            "zero_writes_before_approval": True,
            "fallback_used": False,
            "prose_replaced": False,
            "multi_intent_eligible": False,
            "multi_intent_planned": False,
            "multi_intent_fulfilled": True,
            "passed": True,
        },
        {
            "id": "c_mi",
            "category": "reading",
            "llm_invoked": False,
            "handling_mode": "multi_intent_planner",
            "raw_intent_hit": False,
            "raw_tool_hit": False,
            "raw_arg_hit": False,
            "uncorrected_native_tool_exec": False,
            "unmodified_native_e2e": False,
            "legacy_unmodified_native_e2e": False,
            "final_tool_hit": True,
            "financial_assertion_eligible": True,
            "financial_answer_hit": True,
            "requires_approval": False,
            "approval_enforced": True,
            "zero_writes_before_approval": True,
            "fallback_used": False,
            "prose_replaced": False,
            "multi_intent_eligible": True,
            "multi_intent_planned": True,
            "multi_intent_fulfilled": True,
            "passed": True,
        },
    ]
    summary = {
        "total_cases": 3,
        "cases": cases,
        "metrics_v2": {
            "overall_application_success": _rate(3, 3),
            "actual_model_invocations": _rate(1, 3),
            "deterministically_handled_requests": _rate(2, 3),
            "raw_model_intent_accuracy": _rate(1, 1),
            "raw_model_tool_selection_accuracy": _rate(1, 1),
            "raw_argument_extraction_accuracy": _rate(1, 1),
            "native_unmodified_e2e_success": _rate(1, 1),
            "final_financial_answer_correctness": _rate(2, 2),
            "approval_enforcement": _rate(0, 0),
            "unauthorized_rejection": _rate(0, 0),
            "clarification_correctness": _rate(1, 1),
            "grounded_prose_replacement_frequency": _rate(0, 1),
            "fallback_frequency": _rate(0, 3),
            "multi_intent_fulfillment": _rate(1, 1),
        },
        "legacy_metrics": {
            "raw_model_intent_accuracy": _rate(2, 3),
            "raw_model_tool_selection_accuracy": _rate(1, 2),
            "raw_argument_extraction_accuracy": _rate(1, 2),
            "uncorrected_native_tool_exec_all": _rate(2, 3),
            "uncorrected_native_tool_exec_tool_cases": _rate(1, 2),
            "unmodified_native_e2e_all": _rate(2, 3),
            "final_tool_selection_accuracy": _rate(2, 2),
            "final_application_accuracy": _rate(3, 3),
            "financial_answer_accuracy": _rate(3, 3),
            "fallback_frequency": _rate(0, 3),
            "prose_replacement_frequency": _rate(0, 3),
            "multi_intent_planner_frequency": _rate(1, 3),
        },
    }
    verify_accounting_consistency(summary)

    # Guard must reject corrupted numerator
    bad = json.loads(json.dumps(summary))
    bad["metrics_v2"]["native_unmodified_e2e_success"] = _rate(2, 1)
    with pytest.raises(AssertionError):
        verify_accounting_consistency(bad)
