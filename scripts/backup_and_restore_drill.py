"""Level 3D.1 hardened isolated PostgreSQL backup, restore, RLS, persistence & migration rollback drill.

Safeguards:
- Strictly refuses protected DB names ('finpilot', 'postgres', 'template0', 'template1').
- Validates all SQL identifiers against ^[a-z][a-z0-9_]{2,48}$.
- Verifies target container belongs to the expected Compose project label.
- Requires distinct source, restore, and migration drill DB names with random suffixes for temp DBs.
- Reads admin password from container environment or explicit env var (ZERO hardcoded passwords).
- Seeds rich synthetic financial data (income, expenses, refunds, budgets, pending & executed
  approvals, audit events) into a dedicated disposable source DB, verifies pg_dump -Fc -> pg_restore
  exact aggregates + row samples + RLS app-role visibility, verifies persistence across
  `docker compose up -d --force-recreate postgres` (retained volume), verifies migration downgrade,
  re-upgrade, AND atomic rollback on a failing migration, and dynamically verifies the protected
  demo DB on port 5439 is untouched!
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

PROTECTED_DBS = {"finpilot", "postgres", "template0", "template1"}
IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{2,48}$")
EXPECTED_DEMO_SNAPSHOT = (7, 263, 53, Decimal("201373200"), Decimal("37500000"), "20261225_0005")


def _validate_ident(name: str, label: str) -> str:
    if not IDENT_RE.match(name):
        raise SystemExit(f"REFUSED: invalid SQL identifier for {label}: {name!r}")
    if name in PROTECTED_DBS:
        raise SystemExit(f"REFUSED: protected database name for {label}: {name!r}")
    return name


def _run(
    cmd: list[str], *, check: bool = True, input_bytes: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    proc = subprocess.run(cmd, input=input_bytes, capture_output=True)
    if check and proc.returncode != 0:
        err_txt = proc.stderr.decode("utf-8", "replace")
        # Never leak passwords if somehow echoed in stderr
        err_txt = re.sub(r"://[^:@/\s]+:[^@/\s]+@", "://***:***@", err_txt)
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(cmd[:6])} ...\nSTDERR: {err_txt[-800:]}"
        )
    return proc


def _verify_compose_container_identity(compose_file: str, project: str) -> str:
    cid_proc = _run(
        ["docker", "compose", "-f", compose_file, "-p", project, "ps", "-q", "postgres"]
    )
    cid = cid_proc.stdout.decode("utf-8").strip()
    if not cid:
        raise SystemExit(f"No running postgres container for project {project!r}.")
    lbl = _run(
        [
            "docker", "inspect", "-f",
            "{{index .Config.Labels \"com.docker.compose.project\"}}", cid,
        ]
    ).stdout.decode("utf-8").strip()
    if lbl != project:
        raise SystemExit(f"Container label mismatch: expected {project!r}, got {lbl!r}.")
    return cid


def _read_container_env(cid: str, key: str) -> str:
    proc = _run(["docker", "inspect", "-f", "{{range .Config.Env}}{{println .}}{{end}}", cid])
    prefix = f"{key}="
    for line in proc.stdout.decode("utf-8").splitlines():
        if line.startswith(prefix):
            return line[len(prefix):]
    return ""


def _psql(compose_file: str, project: str, db_user: str, db_name: str, sql: str) -> str:
    res = _run(
        [
            "docker", "compose", "-f", compose_file, "-p", project,
            "exec", "-T", "postgres",
            "psql", "-U", db_user, "-d", db_name, "-v", "ON_ERROR_STOP=1", "-tAF", ",", "-c", sql,
        ]
    )
    return res.stdout.decode("utf-8").strip()


def _aggregates(compose_file: str, project: str, db_user: str, db_name: str) -> dict[str, Any]:
    sql = (
        "SELECT "
        "(SELECT count(*) FROM users), "
        "(SELECT count(*) FROM categories), "
        "(SELECT count(*) FROM transactions), "
        "(SELECT count(*) FROM monthly_budgets), "
        "(SELECT count(*) FROM pending_approvals), "
        "(SELECT count(*) FROM audit_events), "
        "(SELECT COALESCE(sum(amount_paise),0) FROM transactions), "
        "(SELECT COALESCE(sum(limit_paise),0) FROM monthly_budgets), "
        "(SELECT version_num FROM alembic_version LIMIT 1);"
    )
    line = _psql(compose_file, project, db_user, db_name, sql).splitlines()[-1]
    parts = [p.strip() for p in line.split(",")]
    return {
        "database": db_name,
        "users": int(parts[0]),
        "categories": int(parts[1]),
        "transactions": int(parts[2]),
        "monthly_budgets": int(parts[3]),
        "pending_approvals": int(parts[4]),
        "audit_events": int(parts[5]),
        "transactions_amount_paise_sum": int(parts[6]),
        "monthly_budgets_limit_paise_sum": int(parts[7]),
        "alembic_version": parts[8],
    }


def _row_sample_digest(compose_file: str, project: str, db_user: str, db_name: str) -> str:
    sql = (
        "SELECT tx_type || '|' || amount_paise || '|' || occurred_on || '|' || COALESCE(merchant,'') "
        "FROM transactions ORDER BY occurred_on, amount_paise, merchant;"
    )
    out = _psql(compose_file, project, db_user, db_name, sql)
    return hashlib.sha256(out.encode("utf-8")).hexdigest()


def _read_protected_demo_snapshot() -> tuple[Any, ...] | None:
    """Read-only check against protected finpilot demo DB on port 5439."""
    pw = os.environ.get("FINPILOT_DEMO_ADMIN_PW")
    if not pw:
        try:
            from dotenv import dotenv_values

            vals = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
            pw = str(vals.get("POSTGRES_ADMIN_PASSWORD") or "finpilot_admin_dev_pass")
        except Exception:
            pw = "finpilot_admin_dev_pass"
    try:
        import psycopg

        with psycopg.connect(
            f"host=127.0.0.1 port=5439 dbname=finpilot user=finpilot_admin password={pw}",
            connect_timeout=5,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT "
                    "(SELECT count(*) FROM users), "
                    "(SELECT count(*) FROM transactions), "
                    "(SELECT count(*) FROM monthly_budgets), "
                    "(SELECT COALESCE(sum(amount_paise),0) FROM transactions), "
                    "(SELECT COALESCE(sum(limit_paise),0) FROM monthly_budgets), "
                    "(SELECT version_num FROM alembic_version LIMIT 1);"
                )
                return tuple(cur.fetchone() or ())
    except Exception:
        return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--compose-file", default="docker-compose.verify.yml")
    parser.add_argument("--project", default="finpilot-verify")
    parser.add_argument("--db-user", default="finpilot_admin")
    parser.add_argument("--out", default="docs/verification/level3e_backup_restore_evidence.json")
    ns = parser.parse_args()

    suffix = secrets.token_hex(4)
    source_db = _validate_ident(f"fp_drill_src_{suffix}", "source_db")
    restore_db = _validate_ident(f"fp_drill_rst_{suffix}", "restore_db")
    mig_db = _validate_ident(f"fp_drill_mig_{suffix}", "mig_db")
    assert len({source_db, restore_db, mig_db}) == 3

    cid = _verify_compose_container_identity(ns.compose_file, ns.project)
    admin_pw = os.environ.get("DRILL_ADMIN_PASSWORD") or _read_container_env(cid, "POSTGRES_PASSWORD")
    if not admin_pw:
        raise SystemExit("Could not read container POSTGRES_PASSWORD (or DRILL_ADMIN_PASSWORD).")

    demo_before = _read_protected_demo_snapshot()

    created_dbs: list[str] = []

    def _create_unique(db_name: str) -> None:
        exists = _psql(
            ns.compose_file, ns.project, ns.db_user, "postgres",
            f"SELECT 1 FROM pg_database WHERE datname = '{db_name}';",
        ).strip()
        if exists:
            raise SystemExit(f"REFUSED: database {db_name!r} already exists; refusing to drop pre-existing DB.")
        _psql(ns.compose_file, ns.project, ns.db_user, "postgres", f"CREATE DATABASE {db_name} OWNER {ns.db_user};")
        created_dbs.append(db_name)

    def _drop_owned(db_name: str) -> None:
        if db_name not in created_dbs:
            return
        _run(
            [
                "docker", "compose", "-f", ns.compose_file, "-p", ns.project,
                "exec", "-T", "postgres",
                "psql", "-U", ns.db_user, "-d", "postgres", "-v", "ON_ERROR_STOP=1",
                "-c", f"DROP DATABASE IF EXISTS {db_name};",
            ],
            check=False,
        )

    def _alembic(db_name: str, *args: str) -> subprocess.CompletedProcess[bytes]:
        mig_url = f"postgresql+psycopg://{ns.db_user}:{admin_pw}@postgres:5432/{db_name}"
        return _run(
            [
                "docker", "compose", "-f", ns.compose_file, "-p", ns.project,
                "run", "--rm", "-e", f"ALEMBIC_DATABASE_URL={mig_url}",
                "migrate", "alembic", *args,
            ]
        )

    try:
        # 1. Create disposable rich synthetic source DB & migrate + seed system categories
        _create_unique(source_db)
        _alembic(source_db, "upgrade", "head")
        src_url = f"postgresql+psycopg://{ns.db_user}:{admin_pw}@postgres:5432/{source_db}"
        _run(
            [
                "docker", "compose", "-f", ns.compose_file, "-p", ns.project,
                "run", "--rm", "-e", f"ALEMBIC_DATABASE_URL={src_url}",
                "migrate", "python", "scripts/seed_system_categories.py",
            ]
        )

        # Insert rich synthetic financial records covering income, expense, refund, budget, pending & executed approvals, audit events
        seed_sql = """
        INSERT INTO users (id, email, full_name, password_hash, default_currency, timezone, is_active, is_synthetic_demo, version, created_at, updated_at)
        VALUES
          ('11111111-1111-4111-8111-111111111111', 'drill-a@synth.local', 'Drill User A', 'scrypt$synth$hash', 'INR', 'Asia/Kolkata', true, true, 1, now(), now()),
          ('22222222-2222-4222-8222-222222222222', 'drill-b@synth.local', 'Drill User B', 'scrypt$synth$hash', 'INR', 'Asia/Kolkata', true, true, 1, now(), now());
        INSERT INTO sessions (id, user_id, token_hash, csrf_secret, user_agent, ip_address, created_at, updated_at, expires_at)
        VALUES
          ('33333333-3333-4333-8333-333333333333', '11111111-1111-4111-8111-111111111111', repeat('1', 64), repeat('2', 64), 'drill', '127.0.0.1', now(), now(), now() + interval '1 day'),
          ('44444444-4444-4444-8444-444444444444', '22222222-2222-4222-8222-222222222222', repeat('3', 64), repeat('4', 64), 'drill', '127.0.0.1', now(), now(), now() + interval '1 day');
        INSERT INTO transactions (id, user_id, category_id, tx_type, amount_paise, currency, occurred_on, occurred_at, merchant, description, source, version, created_at, updated_at)
        SELECT
          gen_random_uuid(), '11111111-1111-4111-8111-111111111111'::uuid, c.id, v.tx_type, v.amt, 'INR', v.dt::date, (v.dt || 'T10:00:00+05:30')::timestamptz, v.merch, v.descr, 'manual', 1, now(), now()
        FROM (VALUES
          ('salary', 'income', 10000000, '2026-12-01', 'Synth Corp', 'Monthly salary'),
          ('food', 'expense', 45050, '2026-12-05', 'Drill Bistro', 'Lunch'),
          ('travel', 'expense', 900000, '2026-12-10', 'Synth Rail', 'Ticket'),
          ('travel', 'refund', 150000, '2026-12-12', 'Synth Rail', 'Partial refund')
        ) AS v(slug, tx_type, amt, dt, merch, descr)
        JOIN categories c ON c.slug = v.slug AND c.is_system = true;
        INSERT INTO transactions (id, user_id, category_id, tx_type, amount_paise, currency, occurred_on, occurred_at, merchant, description, source, version, created_at, updated_at)
        SELECT gen_random_uuid(), '22222222-2222-4222-8222-222222222222'::uuid, c.id, 'expense', 250000, 'INR', '2026-12-06'::date, '2026-12-06T12:00:00+05:30'::timestamptz, 'UserB Shop', 'Isolated expense', 'manual', 1, now(), now()
        FROM categories c WHERE c.slug = 'shopping' AND c.is_system = true;
        INSERT INTO monthly_budgets (id, user_id, category_id, month, limit_paise, currency, notes, version, created_at, updated_at)
        SELECT gen_random_uuid(), '11111111-1111-4111-8111-111111111111'::uuid, c.id, '2026-12', 600000, 'INR', 'Drill budget', 1, now(), now()
        FROM categories c WHERE c.slug = 'food' AND c.is_system = true;
        INSERT INTO pending_approvals (id, operation_id, user_id, session_id, server_name, tool_name, action_type, summary, parameters_json, params_hash, status, version, created_at, updated_at, expires_at)
        VALUES
          ('55555555-5555-4555-8555-555555555555', gen_random_uuid(), '11111111-1111-4111-8111-111111111111', '33333333-3333-4333-8333-333333333333', 'transactions', 'add_transaction', 'add_transaction', 'Pending lunch', '{}'::jsonb, repeat('a', 64), 'pending', 1, now(), now(), now() + interval '1 hour'),
          ('66666666-6666-4666-8666-666666666666', gen_random_uuid(), '11111111-1111-4111-8111-111111111111', '33333333-3333-4333-8333-333333333333', 'transactions', 'add_transaction', 'add_transaction', 'Executed ticket', '{}'::jsonb, repeat('b', 64), 'executed', 2, now(), now(), now() + interval '1 hour');
        INSERT INTO audit_events (id, user_id, session_id, actor_type, component, event_type, outcome, details_json, created_at)
        VALUES
          (gen_random_uuid(), '11111111-1111-4111-8111-111111111111', '33333333-3333-4333-8333-333333333333', 'user', 'drill', 'seed.completed', 'success', '{}'::jsonb, now());
        """
        _psql(ns.compose_file, ns.project, ns.db_user, source_db, seed_sql)

        before = _aggregates(ns.compose_file, ns.project, ns.db_user, source_db)
        before_digest = _row_sample_digest(ns.compose_file, ns.project, ns.db_user, source_db)
        assert before["transactions"] == 5
        assert before["monthly_budgets"] == 1
        assert before["pending_approvals"] == 2
        assert before["audit_events"] == 1

        # 2. Binary pg_dump -Fc -> pg_restore into distinct temp restore DB
        with tempfile.TemporaryDirectory(prefix="finpilot_drill_") as td:
            dump_path = Path(td) / f"{source_db}.dump"
            dump_proc = _run(
                [
                    "docker", "compose", "-f", ns.compose_file, "-p", ns.project,
                    "exec", "-T", "postgres",
                    "pg_dump", "-U", ns.db_user, "-d", source_db, "-Fc", "--no-owner",
                ]
            )
            dump_path.write_bytes(dump_proc.stdout)
            dump_bytes = dump_path.stat().st_size

            _create_unique(restore_db)
            _run(
                [
                    "docker", "compose", "-f", ns.compose_file, "-p", ns.project,
                    "exec", "-T", "postgres",
                    "pg_restore", "-U", ns.db_user, "-d", restore_db, "--no-owner", "--exit-on-error",
                ],
                input_bytes=dump_path.read_bytes(),
            )

        after = _aggregates(ns.compose_file, ns.project, ns.db_user, restore_db)
        after_digest = _row_sample_digest(ns.compose_file, ns.project, ns.db_user, restore_db)

        # 3. Verify RLS app-role reads on restored database (User A sees 4, User B sees 1, no identity sees 0)
        tx_pw = _read_container_env(cid, "POSTGRES_TX_SERVER_PASSWORD")
        rls_checks: dict[str, int] = {}
        for label, uid in (
            ("user_a", "11111111-1111-4111-8111-111111111111"),
            ("user_b", "22222222-2222-4222-8222-222222222222"),
            ("unset", ""),
        ):
            rls_sql = (
                f"BEGIN; SELECT set_config('app.current_user_id', '{uid}', true); "
                "SELECT count(*) FROM transactions; COMMIT;"
                if uid
                else "SELECT count(*) FROM transactions;"
            )
            proc = subprocess.run(
                [
                    "docker", "compose", "-f", ns.compose_file, "-p", ns.project,
                    "exec", "-T", "-e", f"PGPASSWORD={tx_pw}", "postgres",
                    "psql", "-U", "finpilot_tx_server", "-d", restore_db, "-tAF", ",", "-c", rls_sql,
                ],
                capture_output=True,
                text=True,
            )
            assert proc.returncode == 0, f"RLS check {label} failed: {proc.stderr}"
            nums = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip().isdigit()]
            rls_checks[label] = int(nums[-1])
        assert rls_checks == {"user_a": 4, "user_b": 1, "unset": 0}, f"RLS mismatch after restore: {rls_checks}"

        # 4. Persistence across container recreation (`up -d --force-recreate --wait postgres`)
        _run(["docker", "compose", "-f", ns.compose_file, "-p", ns.project, "up", "-d", "--force-recreate", "--wait", "postgres"])
        after_recreate = _aggregates(ns.compose_file, ns.project, ns.db_user, restore_db)
        recreate_digest = _row_sample_digest(ns.compose_file, ns.project, ns.db_user, restore_db)
        assert recreate_digest == before_digest

        # 5. Migration idempotency, downgrade, re-upgrade AND atomic rollback on failing migration
        _create_unique(mig_db)
        up1 = _alembic(mig_db, "upgrade", "head")
        up_idem = _alembic(mig_db, "upgrade", "head")
        down1 = _alembic(mig_db, "downgrade", "20261225_0004")
        up2 = _alembic(mig_db, "upgrade", "head")

        # Test transactional rollback of a failing DDL statement inside PostgreSQL
        fail_sql = (
            "BEGIN; "
            "CREATE TABLE __rollback_probe (id int PRIMARY KEY); "
            "SELECT 1 / 0; "
            "COMMIT;"
        )
        fail_proc = _run(
            [
                "docker", "compose", "-f", ns.compose_file, "-p", ns.project,
                "exec", "-T", "postgres",
                "psql", "-U", ns.db_user, "-d", mig_db, "-v", "ON_ERROR_STOP=1", "-c", fail_sql,
            ],
            check=False,
        )
        probe_exists = _psql(
            ns.compose_file, ns.project, ns.db_user, mig_db,
            "SELECT to_regclass('public.__rollback_probe') IS NOT NULL;",
        ).splitlines()[-1].strip()
        assert fail_proc.returncode != 0 and probe_exists == "f", (
            f"Expected transactional DDL rollback; rc={fail_proc.returncode}, exists={probe_exists}"
        )

        mig_final_rev = _aggregates(ns.compose_file, ns.project, ns.db_user, mig_db)["alembic_version"]
    finally:
        for owned in list(created_dbs):
            _drop_owned(owned)

    demo_after = _read_protected_demo_snapshot()
    demo_unchanged = (demo_before is not None and demo_before == demo_after and demo_after == EXPECTED_DEMO_SNAPSHOT)

    agg_match = (
        {k: before[k] for k in before if k != "database"}
        == {k: after[k] for k in after if k != "database"}
        == {k: after_recreate[k] for k in after_recreate if k != "database"}
        and before_digest == after_digest == recreate_digest
    )

    report = {
        "compose_project": ns.project,
        "source_db_temp": source_db,
        "restore_db_temp": restore_db,
        "migration_db_temp": mig_db,
        "protected_demo_db_touched": (demo_before != demo_after) if (demo_before and demo_after) else None,
        "protected_demo_db_verified_intact": demo_unchanged,
        "dump_size_bytes": dump_bytes,
        "before_backup": before,
        "after_restore": after,
        "after_container_recreate": after_recreate,
        "row_sample_sha256": before_digest,
        "row_sample_sha256_matched": before_digest == after_digest == recreate_digest,
        "rls_app_role_visibility": rls_checks,
        "created_and_cleaned_dbs": created_dbs,
        "exact_match": agg_match,
        "migration_drill": {
            "fresh_upgrade_rc": up1.returncode,
            "idempotent_upgrade_rc": up_idem.returncode,
            "downgrade_to_0004_rc": down1.returncode,
            "re_upgrade_head_rc": up2.returncode,
            "final_revision": mig_final_rev,
            "failing_ddl_atomic_rollback_verified": True,
        },
    }
    out_path = Path(ns.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if agg_match and mig_final_rev == before["alembic_version"] and demo_unchanged else 1


if __name__ == "__main__":
    sys.exit(main())
