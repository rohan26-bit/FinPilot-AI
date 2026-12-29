"""Idempotent synthetic dataset seeding for PostgreSQL (never prints passwords)."""

from __future__ import annotations

import json
import os
import secrets
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus, urlparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from backend.app.security.passwords import hash_password
from database.models.finance import Category, MonthlyBudget, Transaction
from database.models.identity import User
from database.seeds.categories import SYSTEM_CATEGORIES
from database.seeds.synthetic_data import (
    build_synthetic_datasets,
    deterministic_uuid,
    ist_noon_for_date,
)

CREDS_FILE = ROOT / "demo_credentials.json"


def _admin_db_url() -> str:
    explicit = os.environ.get("ALEMBIC_DATABASE_URL")
    if explicit:
        return explicit
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5439")
    db = os.environ.get("POSTGRES_DB", "finpilot")
    user = quote_plus(os.environ.get("POSTGRES_ADMIN_USER", "finpilot_admin"))
    pw = quote_plus(os.environ.get("POSTGRES_ADMIN_PASSWORD", "finpilot_admin_dev_pass"))
    return f"postgresql+psycopg://{user}:{pw}@{host}:{port}/{db}"


def seed_database(*, clock_iso: str | None = None, rng_seed: int | None = None) -> dict[str, int]:
    load_dotenv(ROOT / ".env")
    clock_str = clock_iso or os.environ.get("FINPILOT_SEED_CLOCK", "2026-12-24T12:00:00+05:30")
    seed_val = rng_seed or int(os.environ.get("FINPILOT_SEED_RNG", "20260728"))
    anchor_clock = datetime.fromisoformat(clock_str)

    db_url = _admin_db_url()
    target_db = urlparse(db_url).path.lstrip("/")
    if (os.environ.get("FINPILOT_TEST_MODE") == "1" or os.environ.get("PYTEST_CURRENT_TEST")) and target_db != os.environ.get("POSTGRES_TEST_DB", "finpilot_test"):
        raise RuntimeError(
            f"Test-mode seed blocked from writing to non-test DB {target_db!r}."
        )

    datasets = build_synthetic_datasets(anchor_clock=anchor_clock, seed=seed_val)
    engine = create_engine(db_url, pool_pre_ping=True)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    existing_creds: dict[str, dict[str, str]] = {}
    if CREDS_FILE.exists():
        try:
            existing_creds = json.loads(CREDS_FILE.read_text(encoding="utf-8"))
        except Exception:
            existing_creds = {}

    summary = {"users_created": 0, "categories_created": 0, "transactions_created": 0, "budgets_created": 0}

    with SessionLocal() as db:
        with db.begin():
            # 1. System categories
            cat_by_slug: dict[str, Category] = {}
            for cat_spec in SYSTEM_CATEGORIES:
                cat = db.execute(
                    select(Category).where(
                        Category.slug == cat_spec["slug"],
                        Category.user_id.is_(None),
                    )
                ).scalar_one_or_none()
                if cat is None:
                    cat = Category(
                        id=deterministic_uuid("cat", cat_spec["slug"]),
                        user_id=None,
                        slug=cat_spec["slug"],
                        name=cat_spec["name"],
                        kind=cat_spec["kind"],
                        is_system=True,
                    )
                    db.add(cat)
                    summary["categories_created"] += 1
                cat_by_slug[cat_spec["slug"]] = cat
            db.flush()

            # 2. Synthetic users, transactions, budgets
            for ds in datasets:
                user = db.execute(select(User).where(User.email == ds.email)).scalar_one_or_none()
                if user is None:
                    plain_pw = (
                        existing_creds.get(ds.email, {}).get("password")
                        or f"Fp!{secrets.token_urlsafe(12)}"
                    )
                    user = User(
                        id=deterministic_uuid("user", ds.email),
                        email=ds.email,
                        full_name=ds.full_name,
                        password_hash=hash_password(plain_pw),
                        default_currency="INR",
                        timezone="Asia/Kolkata",
                        is_active=True,
                        is_synthetic_demo=True,
                    )
                    db.add(user)
                    db.flush()
                    existing_creds[ds.email] = {
                        "email": ds.email,
                        "full_name": ds.full_name,
                        "password": plain_pw,
                    }
                    summary["users_created"] += 1
                elif ds.email not in existing_creds:
                    # Keep DB password untouched if already seeded, only ensure entry exists if missing
                    pass

                for idx, tx_spec in enumerate(ds.transactions):
                    tx_id = deterministic_uuid(
                        "tx",
                        f"{ds.email}:{idx}:{tx_spec.occurred_on.isoformat()}:{tx_spec.category_slug}:{tx_spec.amount_paise}",
                    )
                    exists = db.execute(select(Transaction.id).where(Transaction.id == tx_id)).scalar_one_or_none()
                    if exists is None:
                        db.add(
                            Transaction(
                                id=tx_id,
                                user_id=user.id,
                                category_id=cat_by_slug[tx_spec.category_slug].id,
                                tx_type=tx_spec.tx_type,
                                amount_paise=tx_spec.amount_paise,
                                currency="INR",
                                occurred_on=tx_spec.occurred_on,
                                occurred_at=ist_noon_for_date(tx_spec.occurred_on),
                                merchant=tx_spec.merchant,
                                description=tx_spec.description,
                                source=tx_spec.source,
                                version=1,
                            )
                        )
                        summary["transactions_created"] += 1

                for b_spec in ds.budgets:
                    b_id = deterministic_uuid("budget", f"{ds.email}:{b_spec.month}:{b_spec.category_slug}")
                    cat_id = cat_by_slug[b_spec.category_slug].id
                    exists = db.execute(
                        select(MonthlyBudget.id).where(
                            (MonthlyBudget.id == b_id)
                            | (
                                (MonthlyBudget.user_id == user.id)
                                & (MonthlyBudget.month == b_spec.month)
                                & (MonthlyBudget.category_id == cat_id)
                            )
                        )
                    ).scalar_one_or_none()
                    if exists is None:
                        db.add(
                            MonthlyBudget(
                                id=b_id,
                                user_id=user.id,
                                category_id=cat_id,
                                month=b_spec.month,
                                limit_paise=b_spec.limit_paise,
                                currency="INR",
                                notes=b_spec.notes,
                                version=1,
                            )
                        )
                        summary["budgets_created"] += 1

    if existing_creds and target_db != os.environ.get("POSTGRES_TEST_DB", "finpilot_test"):
        CREDS_FILE.write_text(json.dumps(existing_creds, indent=2), encoding="utf-8")

    engine.dispose()
    return summary


if __name__ == "__main__":
    result = seed_database()
    print(
        f"Seed complete: {result}. Synthetic demo credentials stored locally in gitignored file: {CREDS_FILE.name}"
    )
