"""Run Playwright E2E browser tests against an isolated test DB (`finpilot_test`) stack,
asserting zero unintended mutations in the persistent `finpilot` demonstration database.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote_plus

import httpx
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.seed_demo_data import seed_database


def _db_url(db_name: str) -> str:
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5439")
    user = quote_plus(os.environ.get("POSTGRES_ADMIN_USER", "finpilot_admin"))
    pw = quote_plus(os.environ.get("POSTGRES_ADMIN_PASSWORD", "finpilot_admin_dev_pass"))
    return f"postgresql+psycopg://{user}:{pw}@{host}:{port}/{db_name}"


def _snapshot_demo_counts(demo_db: str) -> dict[str, int]:
    engine = create_engine(_db_url(demo_db), pool_pre_ping=True)
    with engine.connect() as conn:
        counts = {
            "users": int(conn.execute(text("SELECT count(*) FROM users")).scalar_one()),
            "transactions": int(conn.execute(text("SELECT count(*) FROM transactions")).scalar_one()),
            "monthly_budgets": int(conn.execute(text("SELECT count(*) FROM monthly_budgets")).scalar_one()),
        }
    engine.dispose()
    return counts


def _wait_ready(url: str, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(url, timeout=2.0)
            if resp.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.5)
    raise TimeoutError(f"Service did not become ready at {url}")


def _wait_for_port(host: str, port: int, proc: subprocess.Popen[bytes] | subprocess.Popen[str], timeout_s: float = 15.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"MCP HTTP server on {host}:{port} exited early with {proc.returncode}")
        try:
            with socket.create_connection((host, port), timeout=0.4):
                return
        except OSError:
            time.sleep(0.2)
    raise TimeoutError(f"MCP HTTP server failed to listen on {host}:{port}")


def _run_mode(mode: str, base_env: dict[str, str], logs_dir: Path) -> int:
    print(f"\n=== Running isolated Playwright E2E in MCP_TRANSPORT_MODE={mode} ===")
    py_exe = str(ROOT / ".venv" / "Scripts" / "python.exe")
    node_exe = shutil.which("node") or "node"
    uvicorn_exe = str(ROOT / ".venv" / "Scripts" / "uvicorn.exe")
    vite_js = str(ROOT / "frontend" / "node_modules" / "vite" / "bin" / "vite.js")

    mode_env = dict(base_env)
    mode_env["MCP_TRANSPORT_MODE"] = mode
    mcp_procs: list[subprocess.Popen[str]] = []
    mcp_logs = []

    if mode == "streamable_http":
        http_ports = {"transactions": 8111, "budgets": 8112, "analytics": 8113}
        mode_env["MCP_TRANSACTIONS_URL"] = "http://127.0.0.1:8111/mcp"
        mode_env["MCP_BUDGETS_URL"] = "http://127.0.0.1:8112/mcp"
        mode_env["MCP_ANALYTICS_URL"] = "http://127.0.0.1:8113/mcp"
        role_creds = {
            "transactions": (
                mode_env.get("POSTGRES_TX_SERVER_USER", "finpilot_tx_server"),
                mode_env.get("POSTGRES_TX_SERVER_PASSWORD", "finpilot_tx_dev_pass"),
            ),
            "budgets": (
                mode_env.get("POSTGRES_BUDGET_SERVER_USER", "finpilot_budget_server"),
                mode_env.get("POSTGRES_BUDGET_SERVER_PASSWORD", "finpilot_budget_dev_pass"),
            ),
            "analytics": (
                mode_env.get("POSTGRES_ANALYTICS_SERVER_USER", "finpilot_analytics_server"),
                mode_env.get("POSTGRES_ANALYTICS_SERVER_PASSWORD", "finpilot_analytics_dev_pass"),
            ),
        }
        for srv, port in http_ports.items():
            srv_env = dict(mode_env)
            srv_env["MCP_TRANSPORT"] = "streamable_http"
            srv_env["MCP_SERVER_HOST"] = "127.0.0.1"
            srv_env["MCP_SERVER_PORT"] = str(port)
            srv_env["MCP_HTTP_PATH"] = "/mcp"
            u, pw = role_creds[srv]
            srv_env["SERVER_DATABASE_URL"] = (
                f"postgresql+psycopg://{quote_plus(u)}:{quote_plus(pw)}"
                f"@{srv_env.get('POSTGRES_HOST', '127.0.0.1')}:{srv_env.get('POSTGRES_PORT', '5439')}"
                f"/{srv_env.get('POSTGRES_DB', 'finpilot_test')}"
            )
            lf = open(logs_dir / f"playwright_mcp_{srv}_{port}.log", "w", encoding="utf-8")
            mcp_logs.append(lf)
            p = subprocess.Popen(
                [py_exe, "-m", f"servers.{srv}"],
                cwd=str(ROOT),
                env=srv_env,
                stdout=lf,
                stderr=subprocess.STDOUT,
            )
            mcp_procs.append(p)
            _wait_for_port("127.0.0.1", port, p)

    be_log = open(logs_dir / f"playwright_backend_{mode}.log", "w", encoding="utf-8")
    fe_log = open(logs_dir / f"playwright_frontend_{mode}.log", "w", encoding="utf-8")

    backend_proc = subprocess.Popen(
        [uvicorn_exe, "backend.app.api.main:app", "--host", "127.0.0.1", "--port", "8011"],
        cwd=str(ROOT),
        env=mode_env,
        stdout=be_log,
        stderr=subprocess.STDOUT,
    )

    fe_env = dict(mode_env)
    fe_env["VITE_PORT"] = "5174"
    fe_env["VITE_API_PROXY_TARGET"] = "http://127.0.0.1:8011"
    frontend_proc = subprocess.Popen(
        [node_exe, vite_js, "--host", "127.0.0.1", "--port", "5174"],
        cwd=str(ROOT / "frontend"),
        env=fe_env,
        stdout=fe_log,
        stderr=subprocess.STDOUT,
    )

    try:
        _wait_ready("http://127.0.0.1:8011/api/health", timeout=30.0)
        _wait_ready("http://127.0.0.1:5174/", timeout=30.0)

        pw_env = dict(mode_env)
        pw_env["FINPILOT_UI_URL"] = "http://127.0.0.1:5174"
        pw_env["FINPILOT_TEST_ISOLATED"] = "1"
        pw_env["FINPILOT_EXPECTED_TRANSPORT"] = mode
        pw_cmd = [
            node_exe,
            str(ROOT / "frontend" / "node_modules" / "playwright" / "cli.js"),
            "test",
            "--grep-invert",
            "Level 3D (Containerized|CI Smoke)|Level 3E Showcase|Level 3E Demo Video",
            "--reporter=list",
        ]
        pw_proc = subprocess.run(pw_cmd, cwd=str(ROOT / "frontend"), env=pw_env)
        return pw_proc.returncode
    finally:
        for p in (frontend_proc, backend_proc, *mcp_procs):
            if p.poll() is None:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
                else:
                    p.terminate()
                    try:
                        p.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        p.kill()
        be_log.close()
        fe_log.close()
        for lf in mcp_logs:
            lf.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable_http", "both"),
        default="both",
    )
    args = parser.parse_args()

    load_dotenv(ROOT / ".env")
    demo_db = os.environ.get("POSTGRES_DB", "finpilot")
    test_db = os.environ.get("POSTGRES_TEST_DB", "finpilot_test")
    if test_db == demo_db:
        raise RuntimeError("POSTGRES_TEST_DB must differ from demo database.")

    before_demo = _snapshot_demo_counts(demo_db)

    test_env = dict(os.environ)
    test_env["POSTGRES_DB"] = test_db
    test_env["FINPILOT_TEST_MODE"] = "1"
    test_env["FINPILOT_EXPECTED_DB"] = test_db
    test_env["ALEMBIC_DATABASE_URL"] = _db_url(test_db)
    test_env["FRONTEND_ORIGIN"] = "http://127.0.0.1:5174"
    test_env["BACKEND_PORT"] = "8011"
    test_env.pop("HOST_DATABASE_URL", None)
    test_env.pop("SERVER_DATABASE_URL", None)

    os.environ.update(
        {
            "POSTGRES_DB": test_db,
            "FINPILOT_TEST_MODE": "1",
            "FINPILOT_EXPECTED_DB": test_db,
            "ALEMBIC_DATABASE_URL": _db_url(test_db),
        }
    )

    py_exe = str(ROOT / ".venv" / "Scripts" / "python.exe")
    subprocess.run([py_exe, "-m", "alembic", "upgrade", "head"], cwd=str(ROOT), env=test_env, check=True)
    seed_database(clock_iso="2026-12-24T12:00:00+05:30", rng_seed=20260728)

    logs_dir = ROOT / "logs"
    logs_dir.mkdir(exist_ok=True)

    modes = ("stdio", "streamable_http") if args.transport == "both" else (args.transport,)
    final_code = 0
    for mode in modes:
        rc = _run_mode(mode, test_env, logs_dir)
        if rc != 0:
            final_code = rc
            break

    after_demo = _snapshot_demo_counts(demo_db)
    print("DEMO_DB_BEFORE:", before_demo)
    print("DEMO_DB_AFTER:", after_demo)
    if before_demo != after_demo:
        raise RuntimeError(
            f"Demo database '{demo_db}' was modified during Playwright run: before={before_demo}, after={after_demo}"
        )
    return final_code


if __name__ == "__main__":
    raise SystemExit(main())
