"""Level 3D.1 unit tests: service-specific and transport-aware production security validation.

Reproduces the exact backend and MCP server environment mappings from `docker-compose.prod.yml`
without granting unnecessary database credentials to the backend service.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from backend.app.config.settings import Settings
from servers.common.db import validate_mcp_server_runtime_security

ROOT = Path(__file__).resolve().parents[2]
_STRONG_SECRET = "prod-test-strong-secret-value-at-least-32-chars"
_STRONG_PW = "sTr0ng!ProdDbPassword#2026"


def _base_prod_settings(**overrides: object) -> Settings:
    data: dict[str, object] = {
        "_env_file": None,
        "app_env": "production",
        "debug": False,
        "cookie_secure": True,
        "cookie_samesite": "strict",
        "frontend_origin": "https://finpilot.local:8444",
        "allowed_origins": "https://finpilot.local:8444",
        "allowed_hosts": "finpilot.local,127.0.0.1",
        "redis_url": "redis://:strongredispass@redis:6379/0",
        "redis_required_in_production": True,
        "ops_diagnostics_enabled": True,
        "ops_diagnostics_token": "ops-prod-token-strong-min-24chars",
        "session_secret": _STRONG_SECRET + "-sess",
        "mcp_identity_secret": _STRONG_SECRET + "-mcp",
        "approval_secret": _STRONG_SECRET + "-appr",
        "ollama_base_url": "http://host.docker.internal:11434",
        "host_database_url": None,
        "postgres_host_password": _STRONG_PW + "-host",
        "postgres_tx_server_password": "finpilot_tx_dev_pass",
        "postgres_budget_server_password": "finpilot_budget_dev_pass",
        "postgres_analytics_server_password": "finpilot_analytics_dev_pass",
        "mcp_transport_mode": "streamable_http",
        "mcp_transactions_transport": None,
        "mcp_budgets_transport": None,
        "mcp_analytics_transport": None,
        "mcp_transactions_url": "http://mcp-transactions:8101/mcp",
        "mcp_budgets_url": "http://mcp-budgets:8102/mcp",
        "mcp_analytics_url": "http://mcp-analytics:8103/mcp",
    }
    data.update(overrides)
    return Settings(**data)  # type: ignore[arg-type]


def test_http_backend_does_not_require_mcp_server_db_passwords() -> None:
    """Least-privilege HTTP backend leaves MCP server passwords at dev defaults and still passes."""
    s = _base_prod_settings()
    s.validate_runtime_security(service_role="backend")


def test_actual_docker_compose_prod_backend_env_mapping_passes_validation() -> None:
    """Parse docker-compose.prod.yml directly and validate backend's actual env keys."""
    compose = yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    backend_env = compose["services"]["backend"]["environment"]

    # Confirm least-privilege: backend must NEVER receive MCP server DB passwords.
    for forbidden in (
        "POSTGRES_TX_SERVER_PASSWORD",
        "POSTGRES_BUDGET_SERVER_PASSWORD",
        "POSTGRES_ANALYTICS_SERVER_PASSWORD",
        "POSTGRES_ADMIN_PASSWORD",
        "SERVER_DATABASE_URL",
    ):
        assert forbidden not in backend_env, f"backend service in docker-compose.prod.yml must not hold {forbidden}"

    substitutions = {
        "BACKEND_WORKERS": "2",
        "FRONTEND_ORIGIN": "https://127.0.0.1:8444",
        "ALLOWED_ORIGINS": "https://127.0.0.1:8444",
        "ALLOWED_HOSTS": "127.0.0.1,localhost",
        "OPS_DIAGNOSTICS_ENABLED": "true",
        "OPS_DIAGNOSTICS_TOKEN": "ops-prod-token-strong-min-24chars",
        "SESSION_SECRET": _STRONG_SECRET + "-s",
        "MCP_IDENTITY_SECRET": _STRONG_SECRET + "-m",
        "APPROVAL_SECRET": _STRONG_SECRET + "-a",
        "POSTGRES_DB": "finpilot_prod_smoke",
        "POSTGRES_HOST_USER": "finpilot_host",
        "POSTGRES_HOST_PASSWORD": _STRONG_PW + "-h",
        "REDIS_PASSWORD": _STRONG_PW + "-r",
        "OLLAMA_BASE_URL": "http://host.docker.internal:11434",
        "OLLAMA_MODEL": "llama3.2:3b",
    }

    resolved_kwargs: dict[str, str] = {}
    for key, raw_val in backend_env.items():
        val = str(raw_val)
        if "${" in val:
            import re

            def _rep(m: re.Match[str]) -> str:
                body = m.group(1)
                var = body.split(":", 1)[0]
                if var in substitutions:
                    return substitutions[var]
                if ":-" in body:
                    return body.split(":-", 1)[1]
                raise AssertionError(f"Unmapped compose variable: {body}")

            val = re.sub(r"\$\{([^}]+)\}", _rep, val)
        resolved_kwargs[key.lower()] = val

    s = Settings(_env_file=None, **resolved_kwargs)  # type: ignore[arg-type]
    s.validate_runtime_security(service_role="backend")


def test_stdio_and_mixed_transports_require_only_stdio_server_passwords() -> None:
    """In mixed mode, backend validates DB password ONLY for servers spawned over STDIO."""
    s_mixed_fail = _base_prod_settings(
        mcp_transport_mode="streamable_http",
        mcp_transactions_transport="stdio",
    )
    with pytest.raises(RuntimeError, match="POSTGRES_TX_SERVER_PASSWORD"):
        s_mixed_fail.validate_runtime_security(service_role="backend")

    s_mixed_ok = _base_prod_settings(
        mcp_transport_mode="streamable_http",
        mcp_transactions_transport="stdio",
        postgres_tx_server_password=_STRONG_PW + "-tx",
    )
    s_mixed_ok.validate_runtime_security(service_role="backend")

    s_all_stdio_fail = _base_prod_settings(mcp_transport_mode="stdio")
    with pytest.raises(RuntimeError, match="POSTGRES_TX_SERVER_PASSWORD"):
        s_all_stdio_fail.validate_runtime_security(service_role="backend")

    s_all_stdio_ok = _base_prod_settings(
        mcp_transport_mode="stdio",
        postgres_tx_server_password=_STRONG_PW + "-tx",
        postgres_budget_server_password=_STRONG_PW + "-bud",
        postgres_analytics_server_password=_STRONG_PW + "-ana",
    )
    s_all_stdio_ok.validate_runtime_security(service_role="backend")


def test_backend_rejects_weak_host_password_or_admin_url() -> None:
    with pytest.raises(RuntimeError, match="POSTGRES_HOST_PASSWORD"):
        _base_prod_settings(postgres_host_password="finpilot_host_dev_pass").validate_runtime_security()

    with pytest.raises(RuntimeError, match="finpilot_admin"):
        _base_prod_settings(
            host_database_url=f"postgresql+psycopg://finpilot_admin:{_STRONG_PW}@postgres:5432/finpilot_prod"
        ).validate_runtime_security()

    with pytest.raises(RuntimeError, match="HOST_DATABASE_URL"):
        _base_prod_settings(
            host_database_url="postgresql+psycopg://finpilot_host:change-me@postgres:5432/finpilot_prod"
        ).validate_runtime_security()


def test_mcp_prod_compose_sets_app_env_production_and_rediscli_auth() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    for srv in ("mcp-transactions", "mcp-budgets", "mcp-analytics"):
        env = compose["services"][srv]["environment"]
        assert env.get("APP_ENV") == "production", f"{srv} must set APP_ENV=production"
        assert "POSTGRES_HOST_PASSWORD" not in env
        assert "POSTGRES_ADMIN_PASSWORD" not in env
    redis_srv = compose["services"]["redis"]
    assert "REDISCLI_AUTH" in redis_srv.get("environment", {})
    hc_cmd = " ".join(redis_srv["healthcheck"]["test"])
    assert " -a " not in hc_cmd and "REDIS_PASSWORD" not in hc_cmd


def test_mcp_server_runtime_validation_fails_closed_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("MCP_IDENTITY_SECRET", _STRONG_SECRET)
    monkeypatch.delenv("SERVER_DATABASE_URL", raising=False)
    monkeypatch.setenv("POSTGRES_SERVER_USER", "finpilot_tx_server")
    monkeypatch.setenv("POSTGRES_SERVER_PASSWORD", "finpilot_tx_dev_pass")
    with pytest.raises(RuntimeError, match="POSTGRES_SERVER_PASSWORD"):
        validate_mcp_server_runtime_security("transactions")

    monkeypatch.setenv("POSTGRES_SERVER_PASSWORD", "change-me-later")
    with pytest.raises(RuntimeError, match="POSTGRES_SERVER_PASSWORD"):
        validate_mcp_server_runtime_security("transactions")

    monkeypatch.setenv("POSTGRES_SERVER_USER", "finpilot_admin")
    monkeypatch.setenv("POSTGRES_SERVER_PASSWORD", _STRONG_PW)
    with pytest.raises(RuntimeError, match="finpilot_admin"):
        validate_mcp_server_runtime_security("transactions")

    monkeypatch.setenv("POSTGRES_SERVER_USER", "finpilot_tx_server")
    monkeypatch.setenv("MCP_IDENTITY_SECRET", "short")
    with pytest.raises(RuntimeError, match="MCP_IDENTITY_SECRET"):
        validate_mcp_server_runtime_security("transactions")

    # Strong credentials pass
    monkeypatch.setenv("MCP_IDENTITY_SECRET", _STRONG_SECRET)
    monkeypatch.setenv("POSTGRES_SERVER_PASSWORD", _STRONG_PW)
    validate_mcp_server_runtime_security("transactions")


def test_http_backend_rejects_credentials_in_mcp_url() -> None:
    with pytest.raises(RuntimeError, match="credential-free"):
        _base_prod_settings(
            mcp_analytics_url="http://user:pass@mcp-analytics:8103/mcp"
        ).validate_runtime_security()
