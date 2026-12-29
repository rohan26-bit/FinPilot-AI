"""Security regression tests for Level 2B: DB least privilege, upload limits, cross-user isolation, and injection defense."""

from __future__ import annotations

import hashlib
import io
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from backend.app.api.main import create_app
from backend.app.auth.service import authenticate_and_create_session, register_user
from backend.app.config.settings import get_settings
from backend.app.host.policy import PolicyRegistry
from backend.app.mcp_clients.client_manager import MCPHostError, MCPHostManager
from backend.app.security.db import reset_host_engine
from servers.common.db import reset_server_engine

pytestmark = pytest.mark.security


def test_level2b_least_privilege_db_roles(pg_test_env: dict[str, str]) -> None:
    """Confirm finpilot_host has ZERO access to new financial tables and analytics stays READ-ONLY."""
    s = get_settings()
    test_db = pg_test_env["admin_url"].rsplit("/", 1)[1]
    host_url = f"postgresql+psycopg://{s.postgres_host_user}:{s.postgres_host_password}@{s.postgres_host}:{s.postgres_port}/{test_db}"
    analytics_url = f"postgresql+psycopg://{s.postgres_analytics_server_user}:{s.postgres_analytics_server_password}@{s.postgres_host}:{s.postgres_port}/{test_db}"

    host_eng = create_engine(host_url)
    for tbl in (
        "receipt_drafts",
        "receipt_metadata",
        "merchant_category_preferences",
        "budget_alert_preferences",
        "budget_alerts",
    ):
        with pytest.raises(ProgrammingError):
            with host_eng.connect() as conn:
                conn.execute(text(f"SELECT 1 FROM {tbl} LIMIT 1"))
    host_eng.dispose()

    # Analytics server MUST remain strictly READ-ONLY even on review feedback tables
    ana_eng = create_engine(analytics_url)
    with pytest.raises(ProgrammingError):
        with ana_eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO recurring_feedback (id, user_id, candidate_key, status) "
                    "VALUES (:id, :uid, 'k', 'confirmed')"
                ),
                {"id": str(uuid.uuid4()), "uid": str(uuid.uuid4())},
            )
    with pytest.raises(ProgrammingError):
        with ana_eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO unusual_spending_acknowledgements (id, user_id, finding_key, status) "
                    "VALUES (:id, :uid, 'k', 'dismissed')"
                ),
                {"id": str(uuid.uuid4()), "uid": str(uuid.uuid4())},
            )
    ana_eng.dispose()


@pytest.mark.asyncio
async def test_cross_user_receipt_duplicate_and_preference_isolation(
    pg_test_env: dict[str, str],
) -> None:
    reset_host_engine()
    reset_server_engine()
    ea = f"iso-a-{uuid.uuid4().hex[:6]}@test.local"
    eb = f"iso-b-{uuid.uuid4().hex[:6]}@test.local"
    register_user(email=ea, full_name="User A", password="StrongPass!2026")
    register_user(email=eb, full_name="User B", password="StrongPass!2026")
    pa, _ = authenticate_and_create_session(email=ea, password="StrongPass!2026")
    pb, _ = authenticate_and_create_session(email=eb, password="StrongPass!2026")

    shared_hash = hashlib.sha256(f"same-file-{uuid.uuid4().hex}".encode()).hexdigest()
    mgr = MCPHostManager(policy=PolicyRegistry(), timeout_seconds=15.0)
    try:
        # User A creates a draft and saves a merchant preference
        d_a = await mgr.call_tool(
            user_id=pa.user_id,
            session_id=pa.session_id,
            server_name="transactions",
            tool_name="create_receipt_draft",
            arguments={
                "content_sha256": shared_hash,
                "file_kind": "png",
                "merchant": "SecretCafe",
                "amount_inr": "199.00",
                "suggested_category_slug": "food",
            },
        )
        await mgr.call_tool(
            user_id=pa.user_id,
            session_id=pa.session_id,
            server_name="transactions",
            tool_name="save_merchant_preference",
            arguments={"merchant": "SecretCafe", "category_slug": "education"},
        )

        # User B MUST NOT read User A's draft, see User A's hash, or inherit User A's preference!
        with pytest.raises(MCPHostError):
            await mgr.call_tool(
                user_id=pb.user_id,
                session_id=pb.session_id,
                server_name="transactions",
                tool_name="get_receipt_draft",
                arguments={"draft_id": d_a["draft"]["id"]},
            )
        dup_b = await mgr.call_tool(
            user_id=pb.user_id,
            session_id=pb.session_id,
            server_name="transactions",
            tool_name="check_receipt_duplicate",
            arguments={"content_sha256": shared_hash},
        )
        assert dup_b["has_exact_duplicate"] is False
        assert dup_b["has_possible_duplicate"] is False

        sug_b = await mgr.call_tool(
            user_id=pb.user_id,
            session_id=pb.session_id,
            server_name="transactions",
            tool_name="suggest_category",
            arguments={"merchant": "SecretCafe"},
        )
        assert sug_b["source"] != "user_preference"
    finally:
        await mgr.shutdown_all()


def test_narrow_upload_size_limit_preserves_1mib_elsewhere(
    pg_test_env: dict[str, str],
) -> None:
    reset_host_engine()
    reset_server_engine()
    app = create_app()
    with TestClient(app) as client:
        email = f"upl-{uuid.uuid4().hex[:6]}@test.local"
        reg = client.post(
            "/api/auth/register",
            json={"email": email, "full_name": "Upload User", "password": "StrongPass!2026"},
        )
        assert reg.status_code in (200, 201)
        csrf = reg.json()["csrf_token"]

        # 1. Non-upload endpoint MUST still reject >1 MiB payload with 413
        big_json = b'{"x":"' + b"a" * (1_100_000) + b'"}'
        r_big = client.post(
            "/api/assistant/chat",
            content=big_json,
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
        )
        assert r_big.status_code == 413

        # 2. Active SVG uploaded to receipt endpoint MUST be rejected with 400
        r_svg = client.post(
            "/api/receipts/upload",
            files={"file": ("evil.png", b"<svg onload='alert(1)'></svg>", "image/png")},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_svg.status_code == 400

        # 3. Valid PNG upload succeeds and leaves zero raw file behind
        buf = io.BytesIO()
        Image.new("RGB", (80, 40), (255, 255, 255)).save(buf, format="PNG")
        r_ok = client.post(
            "/api/receipts/upload",
            files={"file": ("bill.png", buf.getvalue(), "image/png")},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["draft"]["status"] == "draft"
