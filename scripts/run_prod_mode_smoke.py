"""Level 3D.1 Phase 2 — Isolated HTTPS production-mode smoke test derived from docker-compose.prod.yml.

Generates ephemeral self-signed SAN TLS certificates and random strong secrets in memory / a
temporary directory OUTSIDE the repository, launches a disposable `finpilot-prod-smoke` stack
with unique volume names (`finpilot_prod_smoke_pgdata`, `finpilot_prod_smoke_redisdata`) and a
local loopback Nginx TLS terminator on `https://127.0.0.1:8444`, verifies full production
runtime behavior including secure cookies, negative MCP credential validation, Redis auth,
2-worker backend startup without MCP DB passwords, approval/cancellation flows, and restart
recovery, then tears down all temporary volumes, containers, and certificates.
"""

from __future__ import annotations

import datetime
import ipaddress
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "finpilot-prod-smoke"
COMPOSE_PROD = ROOT / "docker-compose.prod.yml"
TLS_PORT = 8444
BASE_HTTPS = f"https://127.0.0.1:{TLS_PORT}"
OUT_PATH = Path(
    os.environ.get(
        "PROD_SMOKE_OUT_PATH",
        str(ROOT / "docs" / "verification" / "level3e_prod_smoke_evidence.json"),
    )
)


def _gen_self_signed_tls(cert_path: Path, key_path: Path) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")]
    )
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
                    x509.DNSName("localhost"),
                ]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def _make_secrets_env() -> dict[str, str]:
    # Strong random secrets/passwords meeting every production check (>=32 chars for secrets).
    def _pw() -> str:
        return f"Sp!{secrets.token_urlsafe(18)}"

    ops_tok = f"ops-{secrets.token_urlsafe(24)}"
    return {
        "POSTGRES_DB": "finpilot_prod_smoke",
        "POSTGRES_ADMIN_USER": "finpilot_admin",
        "POSTGRES_ADMIN_PASSWORD": _pw(),
        "POSTGRES_HOST_USER": "finpilot_host",
        "POSTGRES_HOST_PASSWORD": _pw(),
        "POSTGRES_SERVER_USER": "finpilot_server",
        "POSTGRES_SERVER_PASSWORD": _pw(),
        "POSTGRES_TX_SERVER_USER": "finpilot_tx_server",
        "POSTGRES_TX_SERVER_PASSWORD": _pw(),
        "POSTGRES_BUDGET_SERVER_USER": "finpilot_budget_server",
        "POSTGRES_BUDGET_SERVER_PASSWORD": _pw(),
        "POSTGRES_ANALYTICS_SERVER_USER": "finpilot_analytics_server",
        "POSTGRES_ANALYTICS_SERVER_PASSWORD": _pw(),
        "REDIS_PASSWORD": _pw(),
        "SESSION_SECRET": secrets.token_urlsafe(36),
        "MCP_IDENTITY_SECRET": secrets.token_urlsafe(36),
        "APPROVAL_SECRET": secrets.token_urlsafe(36),
        "OPS_DIAGNOSTICS_ENABLED": "true",
        "OPS_DIAGNOSTICS_TOKEN": ops_tok,
        "BACKEND_WORKERS": "2",
        "FRONTEND_ORIGIN": BASE_HTTPS,
        "ALLOWED_ORIGINS": BASE_HTTPS,
        "ALLOWED_HOSTS": "127.0.0.1,localhost,backend",
        "OLLAMA_BASE_URL": "http://host.docker.internal:11434",
        "OLLAMA_MODEL": "llama3.2:3b",
    }


def _compose(
    override_path: Path,
    env: dict[str, str],
    *args: str,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    cmd = [
        "docker", "compose",
        "-f", str(COMPOSE_PROD),
        "-f", str(override_path),
        "-p", PROJECT,
        *args,
    ]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, cwd=str(ROOT))
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Compose command failed ({proc.returncode}): {' '.join(args)}\n"
            f"STDERR: {proc.stderr[-1500:]}"
        )
    return proc


def _wait_https(client: httpx.Client, path: str, timeout_s: float = 60.0) -> httpx.Response:
    deadline = time.monotonic() + timeout_s
    last_err = ""
    while time.monotonic() < deadline:
        try:
            r = client.get(f"{BASE_HTTPS}{path}")
            if r.status_code == 200:
                return r
            last_err = f"HTTP {r.status_code}"
        except Exception as exc:
            last_err = type(exc).__name__
        time.sleep(1.0)
    raise TimeoutError(f"Timed out waiting for {BASE_HTTPS}{path} ({last_err})")


def _exec_ops(override_path: Path, env: dict[str, str], path: str, with_token: bool) -> tuple[int, str]:
    tok = env["OPS_DIAGNOSTICS_TOKEN"] if with_token else ""
    py_code = (
        "import urllib.request, urllib.error, os; "
        f"hdrs={{'X-Ops-Token': {tok!r}}} if {with_token!r} else {{}}; "
        f"req=urllib.request.Request('http://127.0.0.1:8000{path}', headers=hdrs); "
        "\ntry:\n"
        "  r=urllib.request.urlopen(req, timeout=10); print(r.status); print(r.read().decode())\n"
        "except urllib.error.HTTPError as e:\n"
        "  print(e.code); print(e.read().decode())\n"
    )
    proc = _compose(override_path, env, "exec", "-T", "backend", "python", "-c", py_code, check=False)
    lines = proc.stdout.strip().splitlines()
    if not lines:
        return -1, proc.stderr[-500:]
    return int(lines[0]), "\n".join(lines[1:])


def main() -> int:
    report: dict[str, Any] = {
        "project": PROJECT,
        "compose_base": "docker-compose.prod.yml",
        "app_env": "production",
        "edge_url": BASE_HTTPS,
        "tls_mode": "disposable_self_signed_local_nginx_proxy_with_cert_pinning",
        "secrets_persisted": False,
        "checks": {},
    }

    with tempfile.TemporaryDirectory(prefix="finpilot_prod_smoke_") as td:
        tdir = Path(td)
        cert_path = tdir / "tls.crt"
        key_path = tdir / "tls.key"
        _gen_self_signed_tls(cert_path, key_path)

        nginx_conf = tdir / "nginx-tls.conf"
        nginx_conf.write_text(
            """events {}
http {
    server {
        listen 8444 ssl;
        server_name 127.0.0.1 localhost;
        ssl_certificate /etc/nginx/certs/tls.crt;
        ssl_certificate_key /etc/nginx/certs/tls.key;
        ssl_protocols TLSv1.2 TLSv1.3;
        client_max_body_size 10m;
        location / {
            proxy_pass http://frontend:8080;
            proxy_http_version 1.1;
            proxy_set_header Host $http_host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto https;
        }
    }
}
""",
            encoding="utf-8",
        )

        # Escape Windows backslashes for Docker volume mounts
        conf_posix = nginx_conf.resolve().as_posix()
        crt_posix = cert_path.resolve().as_posix()
        key_posix = key_path.resolve().as_posix()

        override_path = tdir / "docker-compose.prod-smoke.override.yml"
        override_path.write_text(
            f"""services:
  frontend:
    ports: !reset []
  tls-proxy:
    image: nginx:1.27-alpine
    restart: unless-stopped
    security_opt:
      - no-new-privileges:true
    ports:
      - "127.0.0.1:{TLS_PORT}:8444"
    volumes:
      - "{conf_posix}:/etc/nginx/nginx.conf:ro"
      - "{crt_posix}:/etc/nginx/certs/tls.crt:ro"
      - "{key_posix}:/etc/nginx/certs/tls.key:ro"
    networks:
      - prod_edge_net
    depends_on:
      frontend:
        condition: service_healthy
    healthcheck:
      test: ["CMD-SHELL", "wget --no-check-certificate -qO- https://127.0.0.1:8444/healthz >/dev/null || exit 1"]
      interval: 5s
      timeout: 5s
      retries: 10

volumes:
  finpilot_prod_pgdata:
    name: finpilot_prod_smoke_pgdata
  finpilot_prod_redisdata:
    name: finpilot_prod_smoke_redisdata
""",
            encoding="utf-8",
        )

        secrets_env = _make_secrets_env()
        full_env = {**os.environ, **secrets_env}

        try:
            # 0. Compose syntax validation
            _compose(override_path, full_env, "config", "--quiet")
            report["checks"]["compose_config_valid"] = {"passed": True}

            # 1. Build images from docker-compose.prod.yml
            _compose(override_path, full_env, "build")
            report["checks"]["image_build"] = {"passed": True}

            # 2. Negative startup check: MCP server in production MUST refuse *_dev_pass
            neg_mcp = _compose(
                override_path,
                full_env,
                "run", "--rm", "--no-deps",
                "-e", "APP_ENV=production",
                "-e", "POSTGRES_SERVER_PASSWORD=finpilot_tx_dev_pass",
                "mcp-transactions",
                check=False,
            )
            neg_out = (neg_mcp.stdout + neg_mcp.stderr)
            assert neg_mcp.returncode != 0, "Expected mcp-transactions to fail closed with *_dev_pass in production!"
            assert "POSTGRES_SERVER_PASSWORD" in neg_out, f"Unexpected failure reason: {neg_out[-400:]}"
            report["checks"]["negative_mcp_dev_password_rejected"] = {
                "passed": True,
                "exit_code": neg_mcp.returncode,
            }

            # 3. Start full production-mode stack & wait for all healthchecks
            _compose(override_path, full_env, "up", "-d", "--wait")
            report["checks"]["stack_started_healthy"] = {"passed": True}

            # 4. Verify Redis requires authentication (unauthenticated PING returns NOAUTH)
            r_unauth = _compose(
                override_path, full_env, "exec", "-T", "redis",
                "sh", "-c", "env -u REDISCLI_AUTH redis-cli ping",
                check=False,
            )
            unauth_txt = (r_unauth.stdout + r_unauth.stderr).strip()
            assert "NOAUTH" in unauth_txt or "Authentication required" in unauth_txt, f"Redis allowed unauth ping: {unauth_txt!r}"
            r_auth = _compose(
                override_path, full_env, "exec", "-T", "redis",
                "redis-cli", "--no-auth-warning", "ping",
            )
            assert "PONG" in r_auth.stdout
            report["checks"]["redis_auth_enforced"] = {"passed": True, "unauth_response": "NOAUTH"}

            # 5. Verify DB migration head & seeded system categories
            mig_res = _compose(
                override_path, full_env, "exec", "-T", "postgres",
                "psql", "-U", "finpilot_admin", "-d", "finpilot_prod_smoke",
                "-tAF", ",", "-c",
                "SELECT (SELECT version_num FROM alembic_version LIMIT 1), (SELECT count(*) FROM categories WHERE is_system = true);",
            )
            alembic_ver, sys_cats = [x.strip() for x in mig_res.stdout.strip().splitlines()[-1].split(",")]
            assert alembic_ver == "20261225_0005", alembic_ver
            assert int(sys_cats) >= 10, sys_cats
            report["checks"]["migrations_and_categories"] = {
                "passed": True,
                "alembic_version": alembic_ver,
                "system_categories": int(sys_cats),
            }

            # 6. Verify runtime container env isolation (backend lacks MCP server DB creds; MCP has APP_ENV=production)
            be_env_keys = _compose(
                override_path, full_env, "exec", "-T", "backend",
                "python", "-c", "import os; print(','.join(sorted(os.environ.keys())))",
            ).stdout.strip().split(",")
            forbidden = [
                k for k in (
                    "POSTGRES_TX_SERVER_PASSWORD",
                    "POSTGRES_BUDGET_SERVER_PASSWORD",
                    "POSTGRES_ANALYTICS_SERVER_PASSWORD",
                    "POSTGRES_ADMIN_PASSWORD",
                )
                if k in be_env_keys
            ]
            assert not forbidden, f"Backend leaked forbidden creds: {forbidden}"
            for srv in ("mcp-transactions", "mcp-budgets", "mcp-analytics"):
                srv_env = _compose(
                    override_path, full_env, "exec", "-T", srv,
                    "python", "-c", "import os; print(os.environ.get('APP_ENV',''))"
                ).stdout.strip()
                assert srv_env == "production", f"{srv} APP_ENV={srv_env!r}"
            report["checks"]["runtime_credential_isolation"] = {
                "passed": True,
                "backend_forbidden_keys_present": forbidden,
                "mcp_servers_app_env": "production",
            }

            # 7. HTTPS client checks with pinned self-signed cert
            with httpx.Client(verify=str(cert_path), timeout=20.0) as client:
                _wait_https(client, "/healthz", timeout_s=45.0)
                r_live = client.get(f"{BASE_HTTPS}/api/health/live")
                r_ready = client.get(f"{BASE_HTTPS}/api/health/ready")
                r_ops_edge = client.get(f"{BASE_HTTPS}/api/ops/status")
                r_spa = client.get(f"{BASE_HTTPS}/")
                assert r_live.status_code == 200
                assert r_ready.status_code == 200 and r_ready.json()["essential_ready"] is True
                assert r_ops_edge.status_code == 403
                assert r_spa.headers.get("x-content-type-options") == "nosniff"
                assert "default-src 'self'" in (r_spa.headers.get("content-security-policy") or "")

                # Register over HTTPS and verify Secure + HttpOnly + SameSite=strict cookie!
                email = f"prod-smoke-{uuid.uuid4().hex[:8]}@smoke.local"
                pw = f"Smoke!{secrets.token_urlsafe(8)}9"
                r_reg = client.post(
                    f"{BASE_HTTPS}/api/auth/register",
                    json={"email": email, "full_name": "Prod Smoke User", "password": pw},
                    headers={"Origin": BASE_HTTPS},
                )
                assert r_reg.status_code == 201, r_reg.text
                set_cookie_hdr = " ; ".join(r_reg.headers.get_list("set-cookie"))
                low_sc = set_cookie_hdr.lower()
                assert "secure" in low_sc, f"Missing Secure flag: {set_cookie_hdr}"
                assert "httponly" in low_sc, f"Missing HttpOnly flag: {set_cookie_hdr}"
                assert "samesite=strict" in low_sc, f"Missing SameSite=strict: {set_cookie_hdr}"
                csrf = r_reg.json()["csrf_token"]
                hdrs = {"Origin": BASE_HTTPS, "X-CSRF-Token": csrf}

                # Dashboard triggers genuine HTTP MCP discovery across all 3 private MCP servers
                r_dash = client.get(f"{BASE_HTTPS}/api/dashboard")
                assert r_dash.status_code == 200, r_dash.text

                # Manual transaction proposal -> confirm -> executed (32575 paise)
                r_txp = client.post(
                    f"{BASE_HTTPS}/api/transactions/propose",
                    json={
                        "tx_type": "expense",
                        "amount_inr": "325.75",
                        "category_slug": "food",
                        "occurred_on": "2026-12-20",
                        "merchant": "Smoke Cafe",
                        "description": "HTTPS prod smoke",
                    },
                    headers=hdrs,
                )
                assert r_txp.status_code in (200, 201), r_txp.text
                tx_app_id = (r_txp.json().get("approval") or r_txp.json())["approval_id"]
                assert len(client.get(f"{BASE_HTTPS}/api/transactions?month=2026-12").json()["items"]) == 0
                r_txc = client.post(f"{BASE_HTTPS}/api/approvals/{tx_app_id}/confirm", headers=hdrs)
                assert r_txc.status_code == 200, r_txc.text
                tx_items = client.get(f"{BASE_HTTPS}/api/transactions?month=2026-12").json()["items"]
                assert len(tx_items) == 1 and int(tx_items[0]["amount_paise"]) == 32575

                # Budget proposal -> cancel -> zero budgets
                r_bp = client.post(
                    f"{BASE_HTTPS}/api/budgets/propose",
                    json={"month": "2026-12", "category_slug": "food", "limit_inr": "5000.00"},
                    headers=hdrs,
                )
                assert r_bp.status_code in (200, 201), r_bp.text
                b_app_id = (r_bp.json().get("approval") or r_bp.json())["approval_id"]
                r_bc = client.post(f"{BASE_HTTPS}/api/approvals/{b_app_id}/cancel", headers=hdrs)
                assert r_bc.status_code == 200, r_bc.text
                assert len(client.get(f"{BASE_HTTPS}/api/budgets?month=2026-12").json()["budgets"]) == 0

                report["checks"]["https_auth_and_financial_flows"] = {
                    "passed": True,
                    "cookie_flags_verified": ["Secure", "HttpOnly", "SameSite=strict"],
                    "ops_edge_status": r_ops_edge.status_code,
                    "tx_persisted_paise": 32575,
                    "budget_cancelled_count": 0,
                }

                # 8. Internal ops diagnostics restriction & MCP discovery counts (poll workers until discovered)
                unauth_code, _ = _exec_ops(override_path, full_env, "/api/ops/status", with_token=False)
                assert unauth_code == 403, f"Expected 403 without X-Ops-Token, got {unauth_code}"
                caps_ok = None
                seen_workers: set[str] = set()
                for _ in range(24):
                    # Also hit dashboard so whichever worker receives ops has live MCP discovery populated
                    client.get(f"{BASE_HTTPS}/api/dashboard")
                    code, body = _exec_ops(override_path, full_env, "/api/ops/status", with_token=True)
                    assert code == 200, f"Ops status failed: {code} {body[:200]}"
                    data = json.loads(body)
                    if data.get("worker_hash"):
                        seen_workers.add(str(data["worker_hash"]))
                    mc = data.get("mcp_capabilities") or {}
                    if (
                        mc.get("total_tools") == 45
                        and mc.get("total_resources") == 7
                        and mc.get("total_prompts") == 4
                    ):
                        caps_ok = mc
                        if len(seen_workers) >= 2:
                            break
                assert caps_ok is not None, "Did not observe 45 tools / 7 resources / 4 prompts on backend"
                assert len(seen_workers) >= 2, (
                    f"Expected >=2 distinct backend workers observed when BACKEND_WORKERS=2, saw {sorted(seen_workers)}"
                )
                mcp_deps = data.get("dependencies", {}).get("mcp") or {}
                expected_srvs = {"transactions", "budgets", "analytics"}
                assert set(mcp_deps.keys()) == expected_srvs, f"Expected servers {expected_srvs}, got {set(mcp_deps.keys())}"
                for sname in expected_srvs:
                    assert mcp_deps[sname].get("available") is True, f"Server {sname} unavailable: {mcp_deps[sname]}"
                    assert mcp_deps[sname].get("transport") == "streamable_http", f"Server {sname} transport: {mcp_deps[sname]}"
                assert len(mcp_deps) == 3
                m_code, m_body = _exec_ops(override_path, full_env, "/api/ops/metrics", with_token=True)
                assert m_code == 200
                metrics_scope = json.loads(m_body).get("scope")
                assert metrics_scope == "redis_shared_multi_worker", metrics_scope
                report["checks"]["internal_ops_and_mcp_discovery"] = {
                    "passed": True,
                    "ops_unauth_internal": unauth_code,
                    "ops_auth_internal": 200,
                    "total_tools": caps_ok["total_tools"],
                    "total_resources": caps_ok["total_resources"],
                    "total_prompts": caps_ok["total_prompts"],
                    "server_count": len(mcp_deps),
                    "servers": sorted(mcp_deps.keys()),
                    "distinct_worker_hashes_observed": sorted(seen_workers),
                    "metrics_scope": metrics_scope,
                }

                # 9. Restart backend & verify HTTPS session cookie + persisted transaction survive
                _compose(override_path, full_env, "restart", "backend")
                _wait_https(client, "/api/health/live", timeout_s=45.0)
                r_tx_after = client.get(f"{BASE_HTTPS}/api/transactions?month=2026-12")
                assert r_tx_after.status_code == 200, r_tx_after.text
                items_after = r_tx_after.json()["items"]
                assert len(items_after) == 1 and int(items_after[0]["amount_paise"]) == 32575
                report["checks"]["backend_restart_recovery"] = {
                    "passed": True,
                    "session_survived_restart": True,
                    "tx_persisted_paise": 32575,
                }

            report["all_passed"] = True
        finally:
            _compose(override_path, full_env, "down", "-v", "--remove-orphans", check=False)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
