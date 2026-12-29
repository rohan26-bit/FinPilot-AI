"""Real PostgreSQL integration tests: migrations, roles, RLS, constraints, and idempotency."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from backend.app.security.passwords import hash_password
from database.models.finance import MonthlyBudget, Transaction
from database.models.identity import User
from scripts.seed_demo_data import seed_database

pytestmark = pytest.mark.integration


def test_alembic_tables_and_seeded_synthetic_users(pg_test_env: dict[str, str]) -> None:
    engine = create_engine(pg_test_env["admin_url"])
    with engine.connect() as conn:
        user_count = conn.execute(
            text("SELECT count(*) FROM users WHERE is_synthetic_demo = true")
        ).scalar_one()
        tx_count = conn.execute(text("SELECT count(*) FROM transactions")).scalar_one()
        budget_count = conn.execute(text("SELECT count(*) FROM monthly_budgets")).scalar_one()
        assert user_count >= 3
        assert tx_count >= 200
        assert budget_count >= 30
    engine.dispose()


def test_least_privilege_host_role_blocked_from_financial_tables(pg_test_env: dict[str, str]) -> None:
    host_engine = create_engine(pg_test_env["host_url"])
    with host_engine.connect() as conn:
        for table_name in ("transactions", "monthly_budgets", "categories", "idempotency_records"):
            with pytest.raises(ProgrammingError):
                conn.execute(text(f"SELECT count(*) FROM {table_name}"))
            conn.rollback()
    host_engine.dispose()


def test_least_privilege_server_role_blocked_from_passwords_and_tokens(pg_test_env: dict[str, str]) -> None:
    server_engine = create_engine(pg_test_env["server_url"])
    with server_engine.connect() as conn:
        with pytest.raises(ProgrammingError):
            conn.execute(text("SELECT password_hash FROM users LIMIT 1"))
        conn.rollback()
        with pytest.raises(ProgrammingError):
            conn.execute(text("SELECT token_hash, csrf_secret FROM sessions LIMIT 1"))
        conn.rollback()
    server_engine.dispose()


def test_row_level_security_prevents_cross_user_leakage_on_pooled_connections(
    pg_test_env: dict[str, str],
) -> None:
    server_engine = create_engine(pg_test_env["server_url"], pool_size=1, max_overflow=0)
    admin_engine = create_engine(pg_test_env["admin_url"])

    with admin_engine.connect() as aconn:
        aarav_id = str(
            aconn.execute(
                text("SELECT id FROM users WHERE email = 'aarav.sharma@finpilot.demo'")
            ).scalar_one()
        )
        priya_id = str(
            aconn.execute(
                text("SELECT id FROM users WHERE email = 'priya.nair@finpilot.demo'")
            ).scalar_one()
        )

    # Without app.current_user_id set, RLS returns zero rows
    with server_engine.begin() as conn:
        count_unset = conn.execute(text("SELECT count(*) FROM transactions")).scalar_one()
        assert count_unset == 0

    # Set LOCAL for Aarav, then reuse same pooled connection without setting -> must revert to 0!
    with server_engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.current_user_id', :u, true)"), {"u": aarav_id})
        aarav_rows = conn.execute(text("SELECT count(*) FROM transactions")).scalar_one()
        assert aarav_rows > 100
        # Trying to query Priya's user_id while scoped to Aarav returns 0
        priya_leak = conn.execute(
            text("SELECT count(*) FROM transactions WHERE user_id = :p"), {"p": priya_id}
        ).scalar_one()
        assert priya_leak == 0

    with server_engine.begin() as conn:
        after_tx_count = conn.execute(text("SELECT count(*) FROM transactions")).scalar_one()
        assert after_tx_count == 0

    server_engine.dispose()
    admin_engine.dispose()


def test_constraints_prevent_non_positive_amounts_and_duplicate_budgets(
    pg_test_env: dict[str, str],
) -> None:
    from sqlalchemy.orm import sessionmaker

    admin_engine = create_engine(pg_test_env["admin_url"])
    SessionLocal = sessionmaker(bind=admin_engine)

    with SessionLocal() as db:
        with db.begin():
            user = User(
                email=f"constraint-{uuid.uuid4().hex[:8]}@test.local",
                full_name="Constraint Tester",
                password_hash=hash_password("StrongPass123!"),
            )
            db.add(user)
            db.flush()
            cat_id = db.execute(
                text("SELECT id FROM categories WHERE slug = 'food' AND user_id IS NULL")
            ).scalar_one()

            # Negative transaction amount rejected by CHECK constraint
            db.add(
                Transaction(
                    user_id=user.id,
                    category_id=cat_id,
                    tx_type="expense",
                    amount_paise=-100,
                    occurred_on=date(2026, 12, 1),
                    occurred_at=datetime.now(timezone.utc),
                )
            )
            with pytest.raises(IntegrityError):
                db.flush()
            db.rollback()

    with SessionLocal() as db:
        with db.begin():
            user = User(
                email=f"dupbudget-{uuid.uuid4().hex[:8]}@test.local",
                full_name="Dup Budget Tester",
                password_hash=hash_password("StrongPass123!"),
            )
            db.add(user)
            db.flush()
            cat_id = db.execute(
                text("SELECT id FROM categories WHERE slug = 'groceries' AND user_id IS NULL")
            ).scalar_one()
            db.add(
                MonthlyBudget(
                    user_id=user.id, category_id=cat_id, month="2026-12", limit_paise=500_000
                )
            )
            db.flush()
            db.add(
                MonthlyBudget(
                    user_id=user.id, category_id=cat_id, month="2026-12", limit_paise=600_000
                )
            )
            with pytest.raises(IntegrityError):
                db.flush()
            db.rollback()

    admin_engine.dispose()


def test_per_server_least_privilege_roles_and_non_bypassrls(pg_test_env: dict[str, str]) -> None:
    admin_engine = create_engine(pg_test_env["admin_url"])
    with admin_engine.connect() as conn:
        roles = conn.execute(
            text(
                """
                SELECT rolname, rolsuper, rolbypassrls
                FROM pg_roles
                WHERE rolname IN (
                    'finpilot_host',
                    'finpilot_server',
                    'finpilot_tx_server',
                    'finpilot_budget_server',
                    'finpilot_analytics_server'
                )
                """
            )
        ).all()
        assert len(roles) == 5
        for rolname, rolsuper, rolbypassrls in roles:
            assert rolsuper is False, f"{rolname} must not be superuser"
            assert rolbypassrls is False, f"{rolname} must have NOBYPASSRLS"
    admin_engine.dispose()

    # Analytics role is strictly read-only on financial tables
    analytics_engine = create_engine(pg_test_env["analytics_url"])
    with analytics_engine.connect() as conn:
        for stmt in (
            "DELETE FROM transactions",
            "DELETE FROM monthly_budgets",
            "UPDATE pending_approvals SET status = 'executed'",
            "INSERT INTO idempotency_records (id, user_id, idempotency_key, operation_id, approval_id, server_name, tool_name, params_hash, status, response_json) VALUES (gen_random_uuid(), gen_random_uuid(), 'k', gen_random_uuid(), gen_random_uuid(), 'analytics', 'x', 'h', 'completed', '{}'::jsonb)",
        ):
            with pytest.raises(ProgrammingError):
                conn.execute(text(stmt))
            conn.rollback()
    analytics_engine.dispose()

    # Budget server cannot write to transactions; Transaction server cannot write to monthly_budgets
    budget_engine = create_engine(pg_test_env["budget_url"])
    with budget_engine.connect() as conn:
        with pytest.raises(ProgrammingError):
            conn.execute(text("DELETE FROM transactions"))
        conn.rollback()
    budget_engine.dispose()

    tx_engine = create_engine(pg_test_env["tx_url"])
    with tx_engine.connect() as conn:
        with pytest.raises(ProgrammingError):
            conn.execute(text("DELETE FROM monthly_budgets"))
        conn.rollback()
    tx_engine.dispose()


def test_seeding_is_strictly_idempotent(pg_test_env: dict[str, str]) -> None:
    second = seed_database(clock_iso="2026-12-24T12:00:00+05:30", rng_seed=20260728)
    assert second == {
        "users_created": 0,
        "categories_created": 0,
        "transactions_created": 0,
        "budgets_created": 0,
    }
