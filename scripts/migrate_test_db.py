"""Apply Alembic migrations to the isolated test database without exposing secrets."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    load_dotenv(ROOT / ".env")
    env = dict(os.environ)
    test_db = env.get("POSTGRES_TEST_DB", "finpilot_test")
    env["POSTGRES_DB"] = test_db
    env["ALEMBIC_DATABASE_URL"] = (
        f"postgresql+psycopg://{env['POSTGRES_ADMIN_USER']}:{env['POSTGRES_ADMIN_PASSWORD']}"
        f"@{env.get('POSTGRES_HOST', '127.0.0.1')}:{env.get('POSTGRES_PORT', '5439')}/{test_db}"
    )
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(ROOT),
        env=env,
    )
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
