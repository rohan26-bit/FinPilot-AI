"""Idempotently ensure the 13 system-wide financial categories exist in a fresh database.

Safe for production initialization: inserts ZERO demo users, transactions, or budgets.
Requires ALEMBIC_DATABASE_URL pointing to the target schema owner.
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, text

from database.seeds.categories import SYSTEM_CATEGORIES


def seed_system_categories(db_url: str) -> dict[str, int]:
    engine = create_engine(db_url, pool_pre_ping=True)
    inserted = 0
    existing = 0
    with engine.begin() as conn:
        for cat in SYSTEM_CATEGORIES:
            found = conn.execute(
                text(
                    "SELECT id FROM categories WHERE user_id IS NULL AND slug = :slug"
                ),
                {"slug": cat["slug"]},
            ).scalar_one_or_none()
            if found is not None:
                existing += 1
                continue
            conn.execute(
                text(
                    """
                    INSERT INTO categories (id, user_id, slug, name, kind, is_system)
                    VALUES (:id, NULL, :slug, :name, :kind, true)
                    """
                ),
                {
                    "id": str(uuid.uuid5(uuid.NAMESPACE_DNS, f"finpilot.system.category.{cat['slug']}")),
                    "slug": cat["slug"],
                    "name": cat["name"],
                    "kind": cat["kind"],
                },
            )
            inserted += 1
    engine.dispose()
    return {"inserted": inserted, "existing": existing, "total": len(SYSTEM_CATEGORIES)}


def main() -> int:
    url = os.environ.get("ALEMBIC_DATABASE_URL", "").strip()
    if not url:
        raise SystemExit("ALEMBIC_DATABASE_URL is required.")
    res = seed_system_categories(url)
    print(f"SYSTEM_CATEGORIES={res}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
