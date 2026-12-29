"""Inspect PostgreSQL schema, constraints, indexes, roles, RLS, and synthetic record counts (no secrets)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib.parse import quote_plus

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from sqlalchemy import create_engine, text


def main() -> None:
    load_dotenv(ROOT / ".env")
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5439")
    db = os.environ.get("POSTGRES_DB", "finpilot")
    user = quote_plus(os.environ.get("POSTGRES_ADMIN_USER", "finpilot_admin"))
    pw = quote_plus(os.environ.get("POSTGRES_ADMIN_PASSWORD", ""))
    engine = create_engine(f"postgresql+psycopg://{user}:{pw}@{host}:{port}/{db}")

    with engine.connect() as conn:
        tables = conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1")
        ).scalars().all()
        fks = conn.execute(
            text(
                "SELECT conname, conrelid::regclass::text AS tbl FROM pg_constraint WHERE contype='f' ORDER BY 2, 1"
            )
        ).all()
        indexes = conn.execute(
            text("SELECT tablename, indexname FROM pg_indexes WHERE schemaname='public' ORDER BY 1, 2")
        ).all()
        rls = conn.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND relkind='r' ORDER BY 1"
            )
        ).all()
        policies = conn.execute(
            text("SELECT tablename, policyname FROM pg_policies WHERE schemaname='public' ORDER BY 1, 2")
        ).all()
        roles = conn.execute(
            text(
                "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname LIKE 'finpilot_%' ORDER BY 1"
            )
        ).all()
        counts = {
            t: conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one()
            for t in ("users", "categories", "transactions", "monthly_budgets", "pending_approvals", "audit_events")
        }
        by_user = conn.execute(
            text(
                """
                SELECT u.email, count(t.id) AS tx_count, min(t.occurred_on)::text, max(t.occurred_on)::text
                FROM users u
                LEFT JOIN transactions t ON t.user_id = u.id
                GROUP BY u.email
                ORDER BY u.email
                """
            )
        ).all()
        budgets_by_user = conn.execute(
            text(
                """
                SELECT u.email, count(b.id) AS budget_count
                FROM users u
                LEFT JOIN monthly_budgets b ON b.user_id = u.id
                GROUP BY u.email
                ORDER BY u.email
                """
            )
        ).all()

    engine.dispose()
    print(
        json.dumps(
            {
                "database": db,
                "tables": tables,
                "foreign_keys": [{"constraint": r[0], "table": r[1]} for r in fks],
                "indexes_count": len(indexes),
                "rls": [{"table": r[0], "enabled": r[1], "forced": r[2]} for r in rls],
                "policies": [{"table": r[0], "policy": r[1]} for r in policies],
                "roles": [{"role": r[0], "super": r[1], "bypassrls": r[2]} for r in roles],
                "counts": counts,
                "transactions_by_user": [
                    {"email": r[0], "tx_count": r[1], "min_date": r[2], "max_date": r[3]}
                    for r in by_user
                ],
                "budgets_by_user": [{"email": r[0], "budget_count": r[1]} for r in budgets_by_user],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
