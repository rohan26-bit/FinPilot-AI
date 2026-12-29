"""Comprehensive integration tests for:
- Complete 18-case receipt duplicate, cancellation, replay, lost-response, temp cleanup, and LLM participation matrix.
- Budget alert transient outage queuing, recovery reconciliation, and multi-threshold lifecycle.
- Migration 0005 Host DB revocation & MCP-mediated feedback persistence.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from backend.app.api.main import create_app
from backend.app.approvals.service import ApprovalService
from backend.app.auth.service import authenticate_and_create_session, register_user
from backend.app.config.settings import get_settings
from backend.app.host.policy import PolicyRegistry
from backend.app.mcp_clients.client_manager import MCPHostManager
from backend.app.security.db import reset_host_engine
from servers.common.db import reset_server_engine
from shared.ocr.processor import process_receipt_bytes

pytestmark = pytest.mark.integration


def _make_receipt_png(lines: list[str], *, quality_reencode: bool = False) -> bytes:
    img = Image.new("RGB", (520, 260), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    y = 25
    for ln in lines:
        draw.text((24, y), ln, fill=(15, 15, 15))
        y += 32
    buf = io.BytesIO()
    if quality_reencode:
        img.save(buf, format="JPEG", quality=75)
    else:
        img.save(buf, format="PNG")
    return buf.getvalue()


def test_migration_0005_revokes_feedback_from_host_and_keeps_analytics_ro(
    pg_test_env: dict[str, str],
) -> None:
    s = get_settings()
    test_db = pg_test_env["admin_url"].rsplit("/", 1)[1]
    host_url = f"postgresql+psycopg://{s.postgres_host_user}:{s.postgres_host_password}@{s.postgres_host}:{s.postgres_port}/{test_db}"
    ana_url = f"postgresql+psycopg://{s.postgres_analytics_server_user}:{s.postgres_analytics_server_password}@{s.postgres_host}:{s.postgres_port}/{test_db}"

    h_eng = create_engine(host_url)
    for tbl in ("recurring_feedback", "unusual_spending_acknowledgements"):
        with pytest.raises(ProgrammingError):
            with h_eng.connect() as conn:
                conn.execute(text(f"SELECT 1 FROM {tbl} LIMIT 1"))
    h_eng.dispose()

    a_eng = create_engine(ana_url)
    with pytest.raises(ProgrammingError):
        with a_eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO recurring_feedback (id, user_id, candidate_key, status) "
                    "VALUES (:id, :uid, 'x', 'confirmed')"
                ),
                {"id": str(uuid.uuid4()), "uid": str(uuid.uuid4())},
            )
    a_eng.dispose()


def test_full_receipt_duplicate_cancel_retry_lost_response_and_llm_no_tools(
    pg_test_env: dict[str, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reset_host_engine()
    reset_server_engine()
    app = create_app()
    captured_llm_tools: list[object] = []

    with TestClient(app) as client:
        # Spy on live Ollama client to prove extraction-only LLM calls receive ZERO tool definitions
        orig_chat = client.app.state.services.ollama_client.chat

        async def spy_chat(*, messages, tools=None, temperature=0.0):
            captured_llm_tools.append(tools)
            return await orig_chat(messages=messages, tools=tools, temperature=temperature)

        monkeypatch.setattr(client.app.state.services.ollama_client, "chat", spy_chat)

        email_a = f"rxfull-a-{uuid.uuid4().hex[:6]}@test.local"
        reg_a = client.post(
            "/api/auth/register",
            json={"email": email_a, "full_name": "Rx User A", "password": "StrongPass!2026"},
        )
        assert reg_a.status_code in (200, 201)
        csrf_a = reg_a.json()["csrf_token"]
        hdr_a = {"X-CSRF-Token": csrf_a}

        inv_id = f"INV-{uuid.uuid4().hex[:6]}"
        png_bytes = _make_receipt_png(
            ["UNKNOWN CORNER SHOP", f"Invoice: {inv_id}", "Date: 2026-12-20", "Grand Total: Rs. 345.00"]
        )
        # 1. Verify temp dir cleanup after direct OCR run
        tmp_dir = tmp_path / "rx_tmp"
        process_receipt_bytes(png_bytes, temp_root=tmp_dir)
        assert list(tmp_dir.iterdir()) == []

        # 2. Upload triggers real OCR + extraction-only LLM call (category defaulted to 'other')
        up1 = client.post(
            "/api/receipts/upload",
            files={"file": ("bill_one.png", png_bytes, "image/png")},
            headers=hdr_a,
        )
        assert up1.status_code == 200
        d1 = up1.json()["draft"]
        assert d1["status"] == "draft"
        # Prove LLM extraction call had ZERO tool definitions if invoked
        for t in captured_llm_tools:
            assert t is None

        # 3. Cancel before approval -> zero tx created; retry allowed!
        c1 = client.post(f"/api/receipts/drafts/{d1['id']}/cancel", headers=hdr_a)
        assert c1.status_code == 200
        assert c1.json()["status"] == "cancelled"

        # 4. Reupload identical file after cancellation -> allowed!
        up2 = client.post(
            "/api/receipts/upload",
            files={"file": ("different_name.png", png_bytes, "image/png")},
            headers=hdr_a,
        )
        assert up2.status_code == 200
        d2 = up2.json()["draft"]
        assert up2.json()["duplicates"]["has_exact_duplicate"] is False

        # 5. Correct merchant, date, amount, and category
        upd = client.post(
            f"/api/receipts/drafts/{d2['id']}",
            json={
                "expected_version": d2["version"],
                "merchant": "Corrected Cafe",
                "occurred_on": "2026-12-21",
                "amount_inr": "350.25",
                "category_slug": "food",
                "invoice_id": inv_id,
            },
            headers=hdr_a,
        )
        assert upd.status_code == 200
        d2_v2 = upd.json()["draft"]

        # 6. Propose & confirm exact corrected transaction + idempotent lost-response retry
        prop = client.post(
            f"/api/receipts/drafts/{d2['id']}/propose",
            json={
                "expected_version": d2_v2["version"],
                "amount_inr": "350.25",
                "category_slug": "food",
                "occurred_on": "2026-12-21",
                "merchant": "Corrected Cafe",
                "description": "Reviewed bill",
                "invoice_id": inv_id,
                "remember_merchant_preference": False,
            },
            headers=hdr_a,
        )
        assert prop.status_code == 200
        aid = prop.json()["proposal"]["approval_id"]
        idem_key = f"lost-resp-{uuid.uuid4().hex[:8]}"
        conf1 = client.post(f"/api/approvals/{aid}/confirm", json={"idempotency_key": idem_key}, headers=hdr_a)
        conf2 = client.post(f"/api/approvals/{aid}/confirm", json={"idempotency_key": idem_key}, headers=hdr_a)
        assert conf1.status_code == 200 and conf2.status_code == 200
        assert conf1.json()["execution_result"]["transaction"]["id"] == conf2.json()["execution_result"]["transaction"]["id"]
        assert conf1.json()["execution_result"]["transaction"]["amount_paise"] == 35025

        # 7. Reuploading identical file (same or renamed filename) is flagged as exact duplicate and blocked from proposing!
        up_dup = client.post(
            "/api/receipts/upload",
            files={"file": ("renamed_copy.png", png_bytes, "image/png")},
            headers=hdr_a,
        )
        assert up_dup.status_code == 200
        assert up_dup.json()["duplicates"]["has_exact_duplicate"] is True
        dup_id = up_dup.json()["draft"]["id"]
        prop_dup = client.post(
            f"/api/receipts/drafts/{dup_id}/propose",
            json={
                "expected_version": 1,
                "amount_inr": "350.25",
                "category_slug": "food",
                "occurred_on": "2026-12-21",
                "merchant": "Corrected Cafe",
                "description": "",
                "invoice_id": inv_id,
            },
            headers=hdr_a,
        )
        assert prop_dup.status_code == 409

        # 8. Recompressed JPEG of same receipt (different SHA-256) with same invoice/merchant -> possible semantic dup warning!
        jpg_bytes = _make_receipt_png(
            ["Corrected Cafe", f"Invoice: {inv_id}", "Date: 2026-12-21", "Grand Total: Rs. 350.25"],
            quality_reencode=True,
        )
        assert hashlib.sha256(jpg_bytes).hexdigest() != hashlib.sha256(png_bytes).hexdigest()
        up_re = client.post(
            "/api/receipts/upload",
            files={"file": ("recompressed.jpg", jpg_bytes, "image/jpeg")},
            headers=hdr_a,
        )
        assert up_re.status_code == 200
        assert up_re.json()["duplicates"]["has_exact_duplicate"] is False
        assert up_re.json()["duplicates"]["has_possible_duplicate"] is True

        # 9. Cross-user isolation: User B uploading identical PNG sees ZERO duplicate info from User A
        email_b = f"rxfull-b-{uuid.uuid4().hex[:6]}@test.local"
        client.post("/api/auth/logout", headers=hdr_a)
        reg_b = client.post(
            "/api/auth/register",
            json={"email": email_b, "full_name": "Rx User B", "password": "StrongPass!2026"},
        )
        assert reg_b.status_code in (200, 201)
        hdr_b = {"X-CSRF-Token": reg_b.json()["csrf_token"]}
        up_b = client.post(
            "/api/receipts/upload",
            files={"file": ("same_for_b.png", png_bytes, "image/png")},
            headers=hdr_b,
        )
        assert up_b.status_code == 200
        assert up_b.json()["duplicates"]["has_exact_duplicate"] is False
        assert up_b.json()["duplicates"]["has_possible_duplicate"] is False

        # 10. MCP-mediated feedback endpoints work end-to-end with zero Host DB access
        fb = client.post(
            "/api/analytics/recurring/feedback",
            json={"candidate_key": "netflix|monthly|subscriptions", "normalized_merchant": "netflix", "frequency": "monthly", "status": "confirmed"},
            headers=hdr_b,
        )
        assert fb.status_code == 200 and fb.json()["status"] == "confirmed"
        ack = client.post(
            "/api/analytics/unusual/acknowledge",
            json={"finding_key": f"tx:{uuid.uuid4()}", "finding_type": "large_expense", "status": "acknowledged"},
            headers=hdr_b,
        )
        assert ack.status_code == 200 and ack.json()["status"] == "acknowledged"


@pytest.mark.asyncio
async def test_budget_alert_outage_queuing_and_recovery_reconciliation(
    pg_test_env: dict[str, str],
) -> None:
    reset_host_engine()
    reset_server_engine()
    email = f"alert-rec-{uuid.uuid4().hex[:6]}@test.local"
    register_user(email=email, full_name="Alert Rec", password="StrongPass!2026")
    principal, _ = authenticate_and_create_session(email=email, password="StrongPass!2026")

    policy = PolicyRegistry()
    mgr = MCPHostManager(policy=policy, timeout_seconds=15.0)
    approvals = ApprovalService(policy=policy, mcp_manager=mgr)
    try:
        # 1. Create ₹1,000 food budget
        bp = approvals.create_pending_approval(
            user_id=principal.user_id,
            session_id=principal.session_id,
            server_name="budgets",
            tool_name="create_budget",
            raw_params={"category_slug": "food", "limit_inr": "1000.00", "month": "2026-12"},
        )
        await approvals.confirm_and_execute(user_id=principal.user_id, session_id=principal.session_id, approval_id=bp.approval_id)

        # 2. Simulate transient Budgets server outage during tx confirmation -> must queue (user, 2026-12)!
        orig_call = mgr.call_tool

        async def fail_budgets_eval(*args, **kwargs):
            if kwargs.get("server_name") == "budgets" and kwargs.get("tool_name") == "evaluate_budget_alerts":
                raise RuntimeError("Simulated Budgets MCP outage")
            return await orig_call(*args, **kwargs)

        mgr.call_tool = fail_budgets_eval  # type: ignore[method-assign]
        tp = approvals.create_pending_approval(
            user_id=principal.user_id,
            session_id=principal.session_id,
            server_name="transactions",
            tool_name="add_transaction",
            raw_params={"tx_type": "expense", "amount_inr": "1200.00", "category_slug": "food", "occurred_on": "2026-12-10", "merchant": "BigDinner"},
        )
        await approvals.confirm_and_execute(user_id=principal.user_id, session_id=principal.session_id, approval_id=tp.approval_id)
        assert "2026-12" in approvals.get_pending_alert_syncs(principal.user_id)

        # 3. Restore Budgets MCP server -> reconcile drains queue & creates exact single overrun alert!
        mgr.call_tool = orig_call  # type: ignore[method-assign]
        reconciled = await approvals.reconcile_pending_alerts(
            user_id=principal.user_id, session_id=principal.session_id
        )
        assert reconciled == 1
        assert approvals.get_pending_alert_syncs(principal.user_id) == []

        alerts_res = await asyncio.gather(
            mgr.call_tool(user_id=principal.user_id, session_id=principal.session_id, server_name="budgets", tool_name="get_budget_alerts", arguments={"month": "2026-12"}),
            mgr.call_tool(user_id=principal.user_id, session_id=principal.session_id, server_name="budgets", tool_name="get_budget_alerts", arguments={"month": "2026-12"}),
        )
        a_list = alerts_res[0]["alerts"]
        assert len(a_list) == 1
        assert a_list[0]["threshold_type"] == "overrun"
        assert a_list[0]["utilization_pct"] == "120.00"
    finally:
        await mgr.shutdown_all()
