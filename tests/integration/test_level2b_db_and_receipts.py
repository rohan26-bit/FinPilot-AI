"""Integration tests for Level 2B PostgreSQL workflows: receipts, duplicates, prefs, alerts, and fresh migrations."""

from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from backend.app.approvals.service import ApprovalService
from backend.app.auth.service import authenticate_and_create_session, register_user
from backend.app.host.policy import PolicyRegistry
from backend.app.mcp_clients.client_manager import MCPHostError, MCPHostManager
from backend.app.security.db import reset_host_engine
from servers.common.db import reset_server_engine

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parent.parent.parent


def _setup_user(admin_url: str, suffix: str) -> tuple[str, str, dict[str, str]]:
    email = f"l2b-{suffix}-{uuid.uuid4().hex[:6]}@test.local"
    register_user(email=email, full_name=f"L2B {suffix}", password="StrongPass!2026")
    principal, _ = authenticate_and_create_session(email=email, password="StrongPass!2026")
    eng = create_engine(admin_url)
    with eng.begin() as conn:
        cats = {
            r[0]: str(r[1])
            for r in conn.execute(text("SELECT slug, id FROM categories WHERE user_id IS NULL")).all()
        }
    eng.dispose()
    return principal.user_id, principal.session_id, cats


@pytest.mark.asyncio
async def test_receipt_draft_edit_duplicate_and_concurrent_confirm_once(
    pg_test_env: dict[str, str],
) -> None:
    reset_host_engine()
    reset_server_engine()
    uid, sid, _ = _setup_user(pg_test_env["admin_url"], "receipt")

    policy = PolicyRegistry()
    mgr = MCPHostManager(policy=policy, timeout_seconds=15.0)
    approvals = ApprovalService(policy=policy, mcp_manager=mgr)

    file_hash = hashlib.sha256(f"receipt-{uuid.uuid4().hex}".encode()).hexdigest()
    try:
        # 1. Create draft
        created = await mgr.call_tool(
            user_id=uid,
            session_id=sid,
            server_name="transactions",
            tool_name="create_receipt_draft",
            arguments={
                "content_sha256": file_hash,
                "file_kind": "png",
                "page_count": 1,
                "merchant": "Swiggy Food",
                "occurred_on": "2026-12-20",
                "amount_inr": "450.50",
                "invoice_id": f"INV-{uuid.uuid4().hex[:6]}",
                "suggested_category_slug": "food",
            },
        )
        draft = created["draft"]
        assert draft["status"] == "draft"
        assert draft["version"] == 1

        # 2. Edit draft -> increments version to 2 (invalidating any approval bound to v1!)
        stale_prop = approvals.create_pending_approval(
            user_id=uid,
            session_id=sid,
            server_name="transactions",
            tool_name="commit_receipt_transaction",
            raw_params={
                "draft_id": draft["id"],
                "expected_version": 1,
                "amount_inr": "450.50",
                "category_slug": "food",
                "occurred_on": "2026-12-20",
                "merchant": "Swiggy Food",
            },
        )
        updated = await mgr.call_tool(
            user_id=uid,
            session_id=sid,
            server_name="transactions",
            tool_name="update_receipt_draft",
            arguments={
                "draft_id": draft["id"],
                "expected_version": 1,
                "amount_inr": "480.25",
            },
        )
        assert updated["draft"]["version"] == 2

        # Old approval bound to v1 MUST fail!
        with pytest.raises(Exception):
            await approvals.confirm_and_execute(
                user_id=uid, session_id=sid, approval_id=stale_prop.approval_id
            )

        # 3. Valid approval for v2 + concurrent duplicate confirmations execute EXACTLY ONCE
        valid_prop = approvals.create_pending_approval(
            user_id=uid,
            session_id=sid,
            server_name="transactions",
            tool_name="commit_receipt_transaction",
            raw_params={
                "draft_id": draft["id"],
                "expected_version": 2,
                "amount_inr": "480.25",
                "category_slug": "food",
                "occurred_on": "2026-12-20",
                "merchant": "Swiggy Food",
                "invoice_id": draft["invoice_id"],
                "remember_merchant_preference": True,
            },
        )
        r1, r2 = await asyncio.gather(
            approvals.confirm_and_execute(user_id=uid, session_id=sid, approval_id=valid_prop.approval_id),
            approvals.confirm_and_execute(user_id=uid, session_id=sid, approval_id=valid_prop.approval_id),
        )
        tx1 = r1["execution_result"]["transaction"]
        tx2 = r2["execution_result"]["transaction"]
        assert tx1["id"] == tx2["id"]
        assert tx1["amount_paise"] == 48025
        assert tx1["source"] == "receipt"

        # 4. Duplicate check now detects exact file hash for this user
        dup = await mgr.call_tool(
            user_id=uid,
            session_id=sid,
            server_name="transactions",
            tool_name="check_receipt_duplicate",
            arguments={"content_sha256": file_hash},
        )
        assert dup["has_exact_duplicate"] is True

        # 5. Saved merchant preference applies to future suggest_category calls
        sug = await mgr.call_tool(
            user_id=uid,
            session_id=sid,
            server_name="transactions",
            tool_name="suggest_category",
            arguments={"merchant": "Swiggy Food"},
        )
        assert sug["source"] == "user_preference"
        assert sug["category_slug"] == "food"
    finally:
        await mgr.shutdown_all()


@pytest.mark.asyncio
async def test_budget_alert_thresholds_dedup_and_refund_cycle_reactivation(
    pg_test_env: dict[str, str],
) -> None:
    reset_host_engine()
    reset_server_engine()
    uid, sid, cats = _setup_user(pg_test_env["admin_url"], "alerts")
    policy = PolicyRegistry()
    mgr = MCPHostManager(policy=policy, timeout_seconds=15.0)
    approvals = ApprovalService(policy=policy, mcp_manager=mgr)

    try:
        # Create ₹1,000 food budget for 2026-12
        b_prop = approvals.create_pending_approval(
            user_id=uid,
            session_id=sid,
            server_name="budgets",
            tool_name="create_budget",
            raw_params={"category_slug": "food", "limit_inr": "1000.00", "month": "2026-12", "notes": "Alert test"},
        )
        await approvals.confirm_and_execute(user_id=uid, session_id=sid, approval_id=b_prop.approval_id)

        # Spend ₹850 -> warning alert (85%)
        tx1_p = approvals.create_pending_approval(
            user_id=uid,
            session_id=sid,
            server_name="transactions",
            tool_name="add_transaction",
            raw_params={"tx_type": "expense", "amount_inr": "850.00", "category_slug": "food", "occurred_on": "2026-12-05", "merchant": "Swiggy"},
        )
        await approvals.confirm_and_execute(user_id=uid, session_id=sid, approval_id=tx1_p.approval_id)

        # Concurrent evaluations must NOT duplicate alert
        await asyncio.gather(
            mgr.call_tool(user_id=uid, session_id=sid, server_name="budgets", tool_name="evaluate_budget_alerts", arguments={"month": "2026-12"}),
            mgr.call_tool(user_id=uid, session_id=sid, server_name="budgets", tool_name="evaluate_budget_alerts", arguments={"month": "2026-12"}),
        )
        a1 = await mgr.call_tool(user_id=uid, session_id=sid, server_name="budgets", tool_name="get_budget_alerts", arguments={"month": "2026-12"})
        assert len(a1["alerts"]) == 1
        assert a1["alerts"][0]["threshold_type"] == "warning"
        assert a1["alerts"][0]["cycle_epoch"] == 1

        # Refund ₹300 -> net ₹550 (below 80%) -> resolves alert!
        ref_p = approvals.create_pending_approval(
            user_id=uid,
            session_id=sid,
            server_name="transactions",
            tool_name="add_transaction",
            raw_params={"tx_type": "refund", "amount_inr": "300.00", "category_slug": "food", "occurred_on": "2026-12-06", "merchant": "Swiggy"},
        )
        await approvals.confirm_and_execute(user_id=uid, session_id=sid, approval_id=ref_p.approval_id)
        a2 = await mgr.call_tool(user_id=uid, session_id=sid, server_name="budgets", tool_name="get_budget_alerts", arguments={"month": "2026-12", "include_resolved": True})
        assert a2["alerts"][0]["status"] == "resolved"

        # Spend ₹300 again -> net ₹850 -> REACTIVATES with cycle_epoch == 2!
        tx2_p = approvals.create_pending_approval(
            user_id=uid,
            session_id=sid,
            server_name="transactions",
            tool_name="add_transaction",
            raw_params={"tx_type": "expense", "amount_inr": "300.00", "category_slug": "food", "occurred_on": "2026-12-07", "merchant": "Zomato"},
        )
        await approvals.confirm_and_execute(user_id=uid, session_id=sid, approval_id=tx2_p.approval_id)
        a3 = await mgr.call_tool(user_id=uid, session_id=sid, server_name="budgets", tool_name="get_budget_alerts", arguments={"month": "2026-12"})
        active_warnings = [a for a in a3["alerts"] if a["threshold_type"] == "warning" and a["status"] == "active"]
        assert len(active_warnings) == 1
        assert active_warnings[0]["cycle_epoch"] == 2
        assert a3["unread_count"] == 1
    finally:
        await mgr.shutdown_all()


def test_fresh_database_migration_to_20261225_0004(pg_test_env: dict[str, str]) -> None:
    """Verify full Alembic migration chain applies cleanly on a brand-new empty PostgreSQL database."""
    admin_url = pg_test_env["admin_url"]
    base_url = admin_url.rsplit("/", 1)[0]
    fresh_db = f"finpilot_fresh_{uuid.uuid4().hex[:6]}"
    maint_eng = create_engine(f"{base_url}/postgres", isolation_level="AUTOCOMMIT")
    try:
        with maint_eng.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{fresh_db}"'))
        env = dict(os.environ)
        env["POSTGRES_DB"] = fresh_db
        env["ALEMBIC_DATABASE_URL"] = f"{base_url}/{fresh_db}"
        proc = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"Fresh migration failed: {proc.stderr}"
    finally:
        with maint_eng.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": fresh_db},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{fresh_db}"'))
        maint_eng.dispose()


@pytest.mark.asyncio
async def test_receipt_tool_rejects_unapproved_commit(pg_test_env: dict[str, str]) -> None:
    reset_host_engine()
    reset_server_engine()
    uid, sid, _ = _setup_user(pg_test_env["admin_url"], "unapproved")
    mgr = MCPHostManager(policy=PolicyRegistry(), timeout_seconds=15.0)
    try:
        with pytest.raises(MCPHostError):
            await mgr.call_tool(
                user_id=uid,
                session_id=sid,
                server_name="transactions",
                tool_name="commit_receipt_transaction",
                arguments={
                    "draft_id": str(uuid.uuid4()),
                    "expected_version": 1,
                    "amount_inr": "100.00",
                    "category_slug": "food",
                    "occurred_on": "2026-12-20",
                },
            )
    finally:
        await mgr.shutdown_all()
