"""Shared pytest fixtures for PostgreSQL integration, MCP STDIO, security, and API tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote_plus

import pytest
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

from backend.app.config.settings import get_settings
from backend.app.security.db import reset_host_engine
from backend.app.security.rate_limit import rate_limiter
from scripts.seed_demo_data import seed_database
from servers.common.db import reset_server_engine

ROOT = Path(__file__).resolve().parent.parent


def _test_admin_url() -> str:
    load_dotenv(ROOT / ".env")
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5439")
    db = os.environ.get("POSTGRES_TEST_DB", "finpilot_test")
    user = quote_plus(os.environ.get("POSTGRES_ADMIN_USER", "finpilot_admin"))
    pw = quote_plus(os.environ.get("POSTGRES_ADMIN_PASSWORD", "finpilot_admin_dev_pass"))
    return f"postgresql+psycopg://{user}:{pw}@{host}:{port}/{db}"


def _role_test_url(user_env: str, default_user: str, pw_env: str, default_pw: str) -> str:
    load_dotenv(ROOT / ".env")
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5439")
    db = os.environ.get("POSTGRES_TEST_DB", "finpilot_test")
    user = quote_plus(os.environ.get(user_env, default_user))
    pw = quote_plus(os.environ.get(pw_env, default_pw))
    return f"postgresql+psycopg://{user}:{pw}@{host}:{port}/{db}"


def postgres_is_reachable() -> bool:
    try:
        engine = create_engine(_test_admin_url(), connect_args={"connect_timeout": 2})
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        engine.dispose()
        return True
    except Exception:
        return False


@pytest.fixture(scope="session")
def pg_test_env() -> dict[str, str]:
    """Ensure finpilot_test PostgreSQL database is migrated and seeded for integration tests."""
    load_dotenv(ROOT / ".env")
    if not postgres_is_reachable():
        if os.environ.get("FINPILOT_STRICT_VERIFICATION") == "1":
            pytest.fail("FINPILOT_STRICT_VERIFICATION=1 and PostgreSQL test DB is unreachable.")
        pytest.skip("PostgreSQL test instance is not reachable (start Docker Compose postgres first).")

    test_db = os.environ.get("POSTGRES_TEST_DB", "finpilot_test")
    admin_url = _test_admin_url()
    host_url = _role_test_url(
        "POSTGRES_HOST_USER", "finpilot_host", "POSTGRES_HOST_PASSWORD", "finpilot_host_dev_pass"
    )
    server_url = _role_test_url(
        "POSTGRES_SERVER_USER", "finpilot_server", "POSTGRES_SERVER_PASSWORD", "finpilot_server_dev_pass"
    )
    tx_url = _role_test_url(
        "POSTGRES_TX_SERVER_USER",
        "finpilot_tx_server",
        "POSTGRES_TX_SERVER_PASSWORD",
        "finpilot_tx_dev_pass",
    )
    budget_url = _role_test_url(
        "POSTGRES_BUDGET_SERVER_USER",
        "finpilot_budget_server",
        "POSTGRES_BUDGET_SERVER_PASSWORD",
        "finpilot_budget_dev_pass",
    )
    analytics_url = _role_test_url(
        "POSTGRES_ANALYTICS_SERVER_USER",
        "finpilot_analytics_server",
        "POSTGRES_ANALYTICS_SERVER_PASSWORD",
        "finpilot_analytics_dev_pass",
    )

    os.environ["POSTGRES_DB"] = test_db
    os.environ["FINPILOT_TEST_MODE"] = "1"
    os.environ["FINPILOT_EXPECTED_DB"] = test_db
    os.environ["HOST_DATABASE_URL"] = host_url
    os.environ["SERVER_DATABASE_URL"] = server_url
    os.environ["ALEMBIC_DATABASE_URL"] = admin_url

    get_settings.cache_clear()
    settings = get_settings()
    settings.validate_database_isolation()
    assert settings.postgres_db == test_db, "Integration tests must target finpilot_test, never demo DB!"
    reset_host_engine()
    reset_server_engine()

    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(ROOT),
        env=dict(os.environ),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Alembic upgrade failed on test DB:\n{proc.stdout}\n{proc.stderr}")

    seed_database(clock_iso="2026-12-24T12:00:00+05:30", rng_seed=20260728)
    return {
        "admin_url": admin_url,
        "host_url": host_url,
        "server_url": server_url,
        "tx_url": tx_url,
        "budget_url": budget_url,
        "analytics_url": analytics_url,
        "test_db": test_db,
    }


@pytest.fixture(autouse=True)
def _reset_rate_limiter_per_test() -> None:
    rate_limiter.clear()
