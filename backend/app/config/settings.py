# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Application settings loaded from environment with safe localhost defaults."""

from __future__ import annotations

import os
import secrets
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "FinPilot AI"
    app_env: str = "development"
    debug: bool = False
    finpilot_test_mode: bool = False
    finpilot_expected_db: str | None = None
    host_bind: str = "127.0.0.1"
    backend_port: int = 8000
    frontend_origin: str = "http://127.0.0.1:5173"
    allowed_origins: str = ""
    allowed_hosts: str = ""
    log_level: str = "INFO"
    log_format: str = "json"
    log_file_path: str = ""
    log_max_bytes: int = 5_242_880
    log_backup_count: int = 3
    ops_diagnostics_enabled: bool = True
    ops_diagnostics_token: str = ""
    ops_allow_private_clients: bool = False
    trusted_proxy_headers: bool = False
    backend_workers: int = 1
    redis_url: str = ""
    redis_key_prefix: str = "finpilot:"
    redis_required_in_production: bool = True
    db_connect_timeout_seconds: int = 10
    db_pool_timeout_seconds: int = 10
    ocr_timeout_seconds: float = 35.0
    ocr_max_workers: int = 2
    ocr_max_queued: int = 4
    report_timeout_seconds: float = 30.0
    mcp_idle_session_seconds: float = 900.0
    mcp_http_rate_limit_per_min: int = 240

    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5439
    postgres_db: str = "finpilot"
    postgres_test_db: str = "finpilot_test"
    postgres_host_user: str = "finpilot_host"
    postgres_host_password: str = "finpilot_host_dev_pass"
    postgres_server_user: str = "finpilot_server"
    postgres_server_password: str = "finpilot_server_dev_pass"
    postgres_tx_server_user: str = "finpilot_tx_server"
    postgres_tx_server_password: str = "finpilot_tx_dev_pass"
    postgres_budget_server_user: str = "finpilot_budget_server"
    postgres_budget_server_password: str = "finpilot_budget_dev_pass"
    postgres_analytics_server_user: str = "finpilot_analytics_server"
    postgres_analytics_server_password: str = "finpilot_analytics_dev_pass"
    host_database_url: str | None = None

    session_secret: str = Field(default_factory=lambda: secrets.token_urlsafe(32))
    mcp_identity_secret: str = Field(default_factory=lambda: secrets.token_urlsafe(32))
    approval_secret: str = Field(default_factory=lambda: secrets.token_urlsafe(32))
    session_ttl_minutes: int = 720
    approval_ttl_seconds: int = 300
    cookie_secure: bool = False
    cookie_samesite: str = "lax"

    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.2:3b"
    ollama_timeout_seconds: float = 35.0
    assistant_request_timeout_seconds: float = 45.0
    ollama_max_concurrent_requests: int = 2
    ollama_num_ctx: int = 3072
    ollama_max_tool_rounds: int = 4

    mcp_transport_mode: str = "stdio"  # 'stdio' | 'streamable_http'
    mcp_transactions_transport: str | None = None
    mcp_budgets_transport: str | None = None
    mcp_analytics_transport: str | None = None
    mcp_transactions_url: str = "http://127.0.0.1:8101/mcp"
    mcp_budgets_url: str = "http://127.0.0.1:8102/mcp"
    mcp_analytics_url: str = "http://127.0.0.1:8103/mcp"
    mcp_allow_private_network: bool = False
    mcp_allowed_hosts: str = ""
    mcp_allowed_origins: str = ""
    mcp_issuer_url: str = "http://127.0.0.1:8000"
    mcp_host_origin: str = ""
    mcp_request_timeout_seconds: float = 15.0
    mcp_read_max_retries: int = 1
    mcp_max_active_user_sessions: int = 6
    python_executable: str = ".venv/Scripts/python.exe"

    max_request_body_bytes: int = 1_048_576  # 1 MiB

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() == "production"

    def get_allowed_origins(self, *, include_backend_loopback: bool = False) -> list[str]:
        origins: set[str] = set()
        if self.frontend_origin.strip():
            origins.add(self.frontend_origin.strip().rstrip("/"))
        for item in self.allowed_origins.split(","):
            cleaned = item.strip().rstrip("/")
            if cleaned:
                origins.add(cleaned)
        if not self.is_production:
            origins.add("http://127.0.0.1:5173")
            origins.add("http://localhost:5173")
            if include_backend_loopback:
                origins.add(f"http://127.0.0.1:{self.backend_port}")
                origins.add(f"http://localhost:{self.backend_port}")
        elif include_backend_loopback and self.host_bind in ("127.0.0.1", "localhost"):
            scheme = "https" if self.cookie_secure else "http"
            origins.add(f"{scheme}://{self.host_bind}:{self.backend_port}")
        return sorted(origins)

    def get_allowed_hosts(self) -> list[str]:
        hosts: set[str] = set()
        for item in self.allowed_hosts.split(","):
            cleaned = item.strip().lower()
            if cleaned:
                hosts.add(cleaned)
        parsed_fe = urlparse(self.frontend_origin)
        if parsed_fe.hostname:
            hosts.add(parsed_fe.hostname.lower())
        if not self.is_production:
            if self.host_bind.strip():
                hosts.add(self.host_bind.strip().lower())
            hosts.update({"127.0.0.1", "localhost", "[::1]", "testserver"})
        elif not hosts and self.host_bind.strip():
            hosts.add(self.host_bind.strip().lower())
        return sorted(h for h in hosts if h)

    def get_effective_server_transports(self) -> dict[str, str]:
        """Resolve each MCP server's effective transport ('stdio' or 'streamable_http')."""
        base = self.mcp_transport_mode.strip().lower()
        return {
            "transactions": (self.mcp_transactions_transport or base).strip().lower(),
            "budgets": (self.mcp_budgets_transport or base).strip().lower(),
            "analytics": (self.mcp_analytics_transport or base).strip().lower(),
        }

    def validate_runtime_security(self, *, service_role: str | None = None) -> None:
        """Fail closed on unsafe deployment configurations with service- and transport-aware scope.

        In production:
        - The backend validates its own host DB credential and ONLY the MCP server DB passwords
          for servers configured with transport='stdio' (which it spawns locally).
        - For servers configured with transport='streamable_http', the backend does NOT receive
          or validate their DB passwords; each independent MCP server validates its own credential
          via `servers.common.db.validate_mcp_server_runtime_security`.
        """
        samesite = self.cookie_samesite.strip().lower()
        if samesite not in ("lax", "strict", "none"):
            raise RuntimeError(
                f"Invalid COOKIE_SAMESITE={self.cookie_samesite!r}; expected lax, strict, or none."
            )
        if samesite == "none" and not self.cookie_secure:
            raise RuntimeError("COOKIE_SAMESITE='none' requires COOKIE_SECURE=true.")

        if not self.is_production:
            return

        role = (service_role or os.environ.get("FINPILOT_SERVICE_ROLE", "backend")).strip().lower()

        def _is_weak_password(pw: str) -> bool:
            low = pw.strip().lower()
            return not low or low.endswith("_dev_pass") or low.startswith("change-me")

        if self.ops_diagnostics_enabled and not (
            self.ops_diagnostics_token and len(self.ops_diagnostics_token) >= 24
        ):
            raise RuntimeError(
                "OPS_DIAGNOSTICS_TOKEN (>=24 chars) is required when OPS_DIAGNOSTICS_ENABLED=true in production."
            )
        if self.debug:
            raise RuntimeError("DEBUG must be false when APP_ENV=production.")
        if not self.cookie_secure:
            raise RuntimeError("COOKIE_SECURE must be true when APP_ENV=production.")
        origins = self.get_allowed_origins(include_backend_loopback=False)
        if not origins or any("*" in o for o in origins):
            raise RuntimeError(
                "ALLOWED_ORIGINS / FRONTEND_ORIGIN must specify explicit non-wildcard origins in production."
            )
        hosts = self.get_allowed_hosts()
        if not hosts or any("*" in h for h in hosts):
            raise RuntimeError(
                "ALLOWED_HOSTS must specify explicit non-wildcard hostnames in production."
            )
        if self.redis_required_in_production and not self.redis_url.strip():
            raise RuntimeError("REDIS_URL is required in production for shared rate limiting and state.")
        parsed_ollama = urlparse(self.ollama_base_url)
        if parsed_ollama.scheme not in ("http", "https") or parsed_ollama.username or parsed_ollama.password:
            raise RuntimeError("OLLAMA_BASE_URL must be a valid credential-free http(s) URL.")
        for name, val in (
            ("SESSION_SECRET", self.session_secret),
            ("MCP_IDENTITY_SECRET", self.mcp_identity_secret),
            ("APPROVAL_SECRET", self.approval_secret),
        ):
            if len(val) < 32 or val.lower().startswith("change-me"):
                raise RuntimeError(
                    f"{name} must be a strong non-placeholder secret (>=32 chars) in production."
                )

        if role in ("backend", "host"):
            if self.host_database_url:
                parsed_db = urlparse(self.host_database_url)
                if (parsed_db.username or "").lower() == "finpilot_admin" or "finpilot_admin" in self.host_database_url:
                    raise RuntimeError("HOST_DATABASE_URL must never use the finpilot_admin role.")
                if _is_weak_password(parsed_db.password or ""):
                    raise RuntimeError(
                        "HOST_DATABASE_URL must not use an empty, development, or placeholder password in production."
                    )
            elif _is_weak_password(self.postgres_host_password):
                raise RuntimeError(
                    "POSTGRES_HOST_PASSWORD must not use a development or placeholder password in production."
                )

            server_specs = {
                "transactions": ("POSTGRES_TX_SERVER_PASSWORD", self.postgres_tx_server_password, self.mcp_transactions_url),
                "budgets": ("POSTGRES_BUDGET_SERVER_PASSWORD", self.postgres_budget_server_password, self.mcp_budgets_url),
                "analytics": ("POSTGRES_ANALYTICS_SERVER_PASSWORD", self.postgres_analytics_server_password, self.mcp_analytics_url),
            }
            for srv_name, transport in self.get_effective_server_transports().items():
                pw_env_name, pw_val, srv_url = server_specs[srv_name]
                if transport == "stdio":
                    if _is_weak_password(pw_val):
                        raise RuntimeError(
                            f"{pw_env_name} must not use a development or placeholder password in production "
                            f"(required because {srv_name} uses stdio transport)."
                        )
                elif transport == "streamable_http":
                    parsed_srv = urlparse(srv_url)
                    if parsed_srv.scheme not in ("http", "https") or not parsed_srv.hostname or parsed_srv.username or parsed_srv.password:
                        raise RuntimeError(
                            f"MCP URL for {srv_name} must be a valid credential-free http(s) URL in production."
                        )
                else:
                    raise RuntimeError(
                        f"Invalid transport {transport!r} for MCP server {srv_name!r}; expected 'stdio' or 'streamable_http'."
                    )
        elif role in ("mcp_transactions", "mcp_budgets", "mcp_analytics"):
            srv_pw_map = {
                "mcp_transactions": ("POSTGRES_TX_SERVER_PASSWORD", self.postgres_tx_server_password),
                "mcp_budgets": ("POSTGRES_BUDGET_SERVER_PASSWORD", self.postgres_budget_server_password),
                "mcp_analytics": ("POSTGRES_ANALYTICS_SERVER_PASSWORD", self.postgres_analytics_server_password),
            }
            pw_env_name, pw_val = srv_pw_map[role]
            if _is_weak_password(pw_val):
                raise RuntimeError(
                    f"{pw_env_name} must not use a development or placeholder password in production."
                )
        else:
            raise RuntimeError(f"Unknown FINPILOT_SERVICE_ROLE={role!r}.")

    def validate_database_isolation(self) -> None:
        """Enforce explicit separation between demonstration DB and automated test DB."""
        running_tests = (
            self.finpilot_test_mode
            or os.environ.get("FINPILOT_TEST_MODE") == "1"
            or bool(os.environ.get("PYTEST_CURRENT_TEST"))
        )
        expected_db = self.finpilot_expected_db or os.environ.get("FINPILOT_EXPECTED_DB")
        if running_tests and not expected_db:
            expected_db = self.postgres_test_db

        if expected_db:
            if self.postgres_db != expected_db:
                raise RuntimeError(
                    f"Database isolation violation: active POSTGRES_DB={self.postgres_db!r}, "
                    f"expected {expected_db!r}."
                )
            for label, raw_url in (
                ("HOST_DATABASE_URL", self.get_host_database_url()),
                ("SERVER_DATABASE_URL", os.environ.get("SERVER_DATABASE_URL")),
                ("ALEMBIC_DATABASE_URL", os.environ.get("ALEMBIC_DATABASE_URL")),
            ):
                if raw_url:
                    url_db = urlparse(raw_url).path.lstrip("/")
                    if url_db != expected_db:
                        raise RuntimeError(
                            f"Database isolation violation: {label} targets {url_db!r}, "
                            f"expected {expected_db!r}."
                        )

    def get_host_database_url(self) -> str:
        if self.host_database_url:
            return self.host_database_url
        user = quote_plus(self.postgres_host_user)
        pw = quote_plus(self.postgres_host_password)
        return (
            f"postgresql+psycopg://{user}:{pw}@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    def get_server_db_credentials(self, server_name: str) -> tuple[str, str]:
        mapping = {
            "transactions": (self.postgres_tx_server_user, self.postgres_tx_server_password),
            "budgets": (self.postgres_budget_server_user, self.postgres_budget_server_password),
            "analytics": (
                self.postgres_analytics_server_user,
                self.postgres_analytics_server_password,
            ),
        }
        return mapping.get(server_name, (self.postgres_server_user, self.postgres_server_password))

    def resolve_python_executable(self) -> str:
        candidate = Path(self.python_executable)
        if candidate.exists():
            return str(candidate.resolve())
        import sys

        return sys.executable


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
