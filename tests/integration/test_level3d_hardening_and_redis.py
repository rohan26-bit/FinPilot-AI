"""Level 3D security hardening, private MCP networking, distributed Redis state, and timeout-safety tests."""

from __future__ import annotations

import asyncio
import os
import uuid
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from backend.app.config.settings import Settings
from backend.app.llm.assistant import FinanceAssistantService
from backend.app.llm.context import ConversationContextStore
from backend.app.llm.ollama_client import OllamaTimeoutError
from backend.app.mcp_clients.transport import ServerTransportConfig
from backend.app.security.rate_limit import SlidingWindowRateLimiter
from shared.observability.metrics import BoundedMetricsRegistry
from shared.redis_store import reset_redis_client


def _prod_base(**overrides) -> Settings:
    data = {
        "app_env": "production",
        "debug": False,
        "cookie_secure": True,
        "cookie_samesite": "strict",
        "frontend_origin": "https://finpilot.example.internal",
        "allowed_origins": "https://finpilot.example.internal",
        "allowed_hosts": "finpilot.example.internal,backend",
        "ops_diagnostics_enabled": True,
        "ops_diagnostics_token": "x" * 32,
        "redis_url": "redis://:strongpass@redis:6379/0",
        "session_secret": "s" * 40,
        "mcp_identity_secret": "m" * 40,
        "approval_secret": "a" * 40,
        "postgres_host_password": "prod-strong-host-password",
        "postgres_tx_server_password": "prod-strong-tx-password",
        "postgres_budget_server_password": "prod-strong-budget-password",
        "postgres_analytics_server_password": "prod-strong-analytics-password",
        "ollama_base_url": "http://host.docker.internal:11434",
    }
    data.update(overrides)
    return Settings(**data)


@pytest.mark.unit
def test_production_config_validation_passes_with_hardened_values() -> None:
    cfg = _prod_base()
    cfg.validate_runtime_security()


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_overrides",
    [
        {"debug": True},
        {"cookie_secure": False},
        {"allowed_origins": "*"},
        {"allowed_hosts": "*.example.com"},
        {"redis_url": ""},
        {"ops_diagnostics_token": ""},
        {"host_database_url": "postgresql+psycopg://finpilot_admin:pw@postgres:5432/finpilot"},
        {"ollama_base_url": "http://user:pass@ollama:11434"},
        {"session_secret": "change-me-session-secret-min-32-chars"},
        {"postgres_tx_server_password": "finpilot_tx_dev_pass"},
    ],
)
def test_production_config_validation_fails_closed(bad_overrides: dict) -> None:
    cfg = _prod_base(**bad_overrides)
    with pytest.raises(RuntimeError):
        cfg.validate_runtime_security()


@pytest.mark.unit
def test_mcp_transport_validation_loopback_vs_private_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MCP_ALLOW_PRIVATE_NETWORK", raising=False)
    monkeypatch.delenv("MCP_ALLOWED_HOSTS", raising=False)

    # Default loopback-only rejects Docker hostname & public URLs
    with pytest.raises(ValueError):
        ServerTransportConfig(
            server_name="transactions",
            transport="streamable_http",
            endpoint_url="http://mcp-transactions:8101/mcp",
        ).validate_supported()

    # Opt-in private network allows explicitly allowlisted Docker service hostnames ONLY
    monkeypatch.setenv("MCP_ALLOW_PRIVATE_NETWORK", "true")
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "mcp-transactions,mcp-budgets")
    ServerTransportConfig(
        server_name="transactions",
        transport="streamable_http",
        endpoint_url="http://mcp-transactions:8101/mcp",
    ).validate_supported()

    # Public domains and embedded credentials remain rejected even with private-network opt-in!
    with pytest.raises(ValueError):
        ServerTransportConfig(
            server_name="transactions",
            transport="streamable_http",
            endpoint_url="https://evil.example.com/mcp",
        ).validate_supported()
    with pytest.raises(ValueError):
        ServerTransportConfig(
            server_name="transactions",
            transport="streamable_http",
            endpoint_url="http://user:pass@mcp-transactions:8101/mcp",
        ).validate_supported()


@pytest.mark.unit
def test_rate_limiter_graceful_fallback_when_redis_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:59997/0")
    reset_redis_client()
    limiter = SlidingWindowRateLimiter()
    k = f"fallback-{uuid.uuid4().hex[:6]}"
    limiter.check(k, max_requests=2, window_seconds=60)
    limiter.check(k, max_requests=2, window_seconds=60)
    assert limiter.last_backend == "in_memory"
    with pytest.raises(HTTPException) as exc_info:
        limiter.check(k, max_requests=2, window_seconds=60)
    assert exc_info.value.status_code == 429
    reset_redis_client()


@pytest.mark.integration
def test_redis_shared_rate_limit_metrics_and_context_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    redis_url = os.environ.get("VERIFY_REDIS_URL") or "redis://127.0.0.1:6381/0"
    try:
        import redis

        r = redis.Redis.from_url(redis_url, socket_connect_timeout=1.0, socket_timeout=1.0)
        r.ping()
    except Exception:
        if os.environ.get("FINPILOT_REQUIRE_REDIS_TESTS") == "1":
            pytest.fail(f"Redis required at {redis_url} but unreachable.")
        pytest.skip(f"Disposable Redis not running on {redis_url}.")

    prefix = f"finpilot:pytest:{uuid.uuid4().hex[:8]}:"
    monkeypatch.setenv("REDIS_URL", redis_url)
    monkeypatch.setenv("REDIS_KEY_PREFIX", prefix)
    reset_redis_client()
    try:
        # 1. Two independent limiter instances (simulating 2 backend worker processes) share one quota!
        lim_a = SlidingWindowRateLimiter()
        lim_b = SlidingWindowRateLimiter()
        k = "shared-key"
        lim_a.check(k, max_requests=3, window_seconds=60)
        lim_b.check(k, max_requests=3, window_seconds=60)
        lim_a.check(k, max_requests=3, window_seconds=60)
        assert lim_a.last_backend == "redis"
        assert lim_b.last_backend == "redis"
        with pytest.raises(HTTPException) as exc:
            lim_b.check(k, max_requests=3, window_seconds=60)
        assert exc.value.status_code == 429

        # 2. Two independent metrics registries aggregate across workers via Redis
        reg_a = BoundedMetricsRegistry()
        reg_b = BoundedMetricsRegistry()
        reg_a.inc_counter("finpilot_approvals_total", action="proposed")
        reg_b.inc_counter("finpilot_approvals_total", action="proposed")
        reg_a.observe("finpilot_http_request_duration_ms", 120.0, method="GET", route="/api/transactions")
        reg_b.observe("finpilot_http_request_duration_ms", 240.0, method="GET", route="/api/transactions")
        snap = reg_a.snapshot_dict()
        assert snap["scope"] == "redis_shared_multi_worker"
        appr_series = snap["metrics"]["finpilot_approvals_total"]["series"]
        assert any(s["labels"]["action"] == "proposed" and s["value"] == 2.0 for s in appr_series)
        pooled = snap["metrics"]["finpilot_http_request_duration_ms"]["pooled"]
        assert pooled["count"] == 2

        # 3. Two independent conversation context stores share session state & invalidate cleanly
        store_a = ConversationContextStore()
        store_b = ConversationContextStore()
        uid, sid = str(uuid.uuid4()), str(uuid.uuid4())
        store_a.append_turn(user_id=uid, session_id=sid, role="user", content="How much on food?")
        assert store_b.get_history(user_id=uid, session_id=sid) == [{"role": "user", "content": "How much on food?"}]
        store_b.invalidate_session(user_id=uid, session_id=sid)
        assert store_a.get_history(user_id=uid, session_id=sid) == []
    finally:
        for key in list(r.scan_iter(match=f"{prefix}*")):
            r.delete(key)
        reset_redis_client()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_timed_out_ai_request_cannot_create_proposals_or_mutations() -> None:
    calls: list[str] = []

    class _FakeRegistry:
        def list_tools(self, authorized_only: bool = True):
            return []

    class _FakeMcp:
        async def get_registry(self, *, user_id: str, session_id: str):
            return _FakeRegistry()

    class _FakeOrch:
        mcp_manager = _FakeMcp()

        async def invoke_tool_or_propose(self, **kwargs):
            calls.append(kwargs.get("qualified_or_raw_name", ""))
            raise AssertionError("No tool or proposal may run after timeout!")

    class _SlowOllama:
        model = "llama3.2:3b"
        num_ctx = 3072

        async def chat(self, *args, **kwargs):
            await asyncio.sleep(0.05)
            raise OllamaTimeoutError("Deadline exceeded")

    svc = FinanceAssistantService(orchestrator=_FakeOrch(), ollama_client=_SlowOllama())  # type: ignore[arg-type]
    with patch("backend.app.llm.assistant.get_settings") as gs:
        cfg = gs.return_value
        cfg.assistant_request_timeout_seconds = 1.0
        cfg.ollama_timeout_seconds = 1.0
        cfg.ollama_max_tool_rounds = 2
        cfg.session_ttl_minutes = 60
        res = await svc.handle_chat(
            user_id=str(uuid.uuid4()),
            session_id=str(uuid.uuid4()),
            user_message="Add ₹500 as a food expense for today",
        )
    assert res["status"] in ("llm_timeout", "llm_unavailable")
    assert res["proposals"] == []
    assert calls == []
