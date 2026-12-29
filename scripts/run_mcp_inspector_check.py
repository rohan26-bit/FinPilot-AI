"""Run MCP Inspector CLI (--cli) against all three FinPilot STDIO servers with synthetic identity."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

from backend.app.auth.service import authenticate_and_create_session, register_user
from backend.app.config.settings import get_settings
from shared.security.tokens import issue_mcp_identity_token


def main() -> None:
    load_dotenv(ROOT / ".env")
    test_db = os.environ.get("POSTGRES_TEST_DB", "finpilot_test")
    os.environ["POSTGRES_DB"] = test_db
    settings = get_settings()
    os.environ["HOST_DATABASE_URL"] = (
        f"postgresql+psycopg://{settings.postgres_host_user}:{settings.postgres_host_password}"
        f"@{settings.postgres_host}:{settings.postgres_port}/{test_db}"
    )

    email = f"insp-{uuid.uuid4().hex[:8]}@insp.local"
    pw = "InspectorPass!2026"
    register_user(email=email, full_name="Inspector Synthetic User", password=pw)
    principal, _ = authenticate_and_create_session(email=email, password=pw)

    npx_cmd = "npx.cmd" if os.name == "nt" else "npx"
    py_exe = settings.resolve_python_executable()
    summary: dict[str, dict[str, object]] = {}

    for srv in ("transactions", "budgets", "analytics"):
        token = issue_mcp_identity_token(
            secret=settings.mcp_identity_secret,
            user_id=principal.user_id,
            session_id=principal.session_id,
            audience=srv,
        )
        srv_user, srv_pw = settings.get_server_db_credentials(srv)
        env = dict(os.environ)
        env.update(
            {
                "PYTHONPATH": str(ROOT),
                "FINPILOT_IDENTITY_TOKEN": token,
                "MCP_IDENTITY_SECRET": settings.mcp_identity_secret,
                "POSTGRES_HOST": settings.postgres_host,
                "POSTGRES_PORT": str(settings.postgres_port),
                "POSTGRES_DB": test_db,
                "POSTGRES_SERVER_USER": srv_user,
                "POSTGRES_SERVER_PASSWORD": srv_pw,
                "MCP_TRANSPORT": "stdio",
            }
        )
        proc = subprocess.run(
            [
                npx_cmd,
                "--no-install",
                "@modelcontextprotocol/inspector",
                "--cli",
                py_exe,
                "-m",
                f"servers.{srv}",
                "--method",
                "tools/list",
            ],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0:
            summary[srv] = {"ok": False, "error": (proc.stderr or proc.stdout)[:400]}
        else:
            parsed = json.loads(proc.stdout)
            summary[srv] = {
                "ok": True,
                "tools": [t["name"] for t in parsed.get("tools", [])],
            }

    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
