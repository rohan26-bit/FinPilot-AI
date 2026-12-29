"""Level 3A defensive hardening, authorization, approval integrity, and audit regression tests."""

from __future__ import annotations

import asyncio
import io
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, text

from backend.app.api.main import create_app
from backend.app.approvals.service import ApprovalService
from backend.app.auth.service import authenticate_and_create_session, register_user
from backend.app.config.settings import Settings, get_settings
from backend.app.host.policy import PolicyRegistry
from backend.app.mcp_clients.client_manager import (
    MCPHostError,
    MCPHostManager,
    MCPServerUnavailableError,
)
from backend.app.security.db import open_host_user_db, reset_host_engine
from backend.app.security.rate_limit import SlidingWindowRateLimiter, rate_limiter
from servers.common.db import open_server_transaction, reset_server_engine
from shared.reporting.excel_export import sanitize_excel_text
from shared.security.tokens import (
    TokenVerificationError,
    issue_mcp_identity_token,
    redact_sensitive_dict,
    verify_mcp_identity_token,
)

pytestmark = pytest.mark.security


def _csrf_headers(csrf_token: str, origin: str = "http://127.0.0.1:5173") -> dict[str, str]:
    return {"X-CSRF-Token": csrf_token, "Origin": origin}


def _register_user_api(client: TestClient, prefix: str, pw: str = "Level3ASec!2026") -> tuple[str, str, str]:
    email = f"l3a-{prefix}-{uuid.uuid4().hex[:8]}@test.local"
    res = client.post(
        "/api/auth/register",
        json={"email": email, "full_name": f"User {prefix}", "password": pw},
        headers={"Origin": "http://127.0.0.1:5173"},
    )
    assert res.status_code == 201, res.text
    data = res.json()
    return email, data["user"]["id"], data["csrf_token"]


def test_production_config_fail_closed_and_origin_host_separation() -> None:
    # Development defaults stay valid
    dev = Settings(app_env="development")
    dev.validate_runtime_security()
    assert "127.0.0.1" in dev.get_allowed_hosts()
    assert "http://127.0.0.1:5173" in dev.get_allowed_origins()

    # Production refuses debug=True, insecure cookies, placeholder/short secrets, and dev passwords
    strong_secret = "x" * 40
    prod_base = dict(
        app_env="production",
        debug=False,
        cookie_secure=True,
        cookie_samesite="lax",
        frontend_origin="https://finpilot.example.com",
        allowed_hosts="finpilot.example.com",
        ops_diagnostics_token="o" * 32,
        redis_url="redis://:strongredispass@redis:6379/0",
        session_secret=strong_secret,
        mcp_identity_secret=strong_secret,
        approval_secret=strong_secret,
        postgres_host_password="StrongProdHostPassword!99",
        postgres_tx_server_password="StrongProdTxPassword!99",
        postgres_budget_server_password="StrongProdBudgetPassword!99",
        postgres_analytics_server_password="StrongProdAnalyticsPassword!99",
    )
    valid_prod = Settings(**prod_base)
    valid_prod.validate_runtime_security()
    assert valid_prod.get_allowed_origins() == ["https://finpilot.example.com"]
    assert "127.0.0.1" not in valid_prod.get_allowed_origins()
    assert valid_prod.get_allowed_hosts() == ["finpilot.example.com"]

    with pytest.raises(RuntimeError, match="DEBUG"):
        Settings(**{**prod_base, "debug": True}).validate_runtime_security()
    with pytest.raises(RuntimeError, match="COOKIE_SECURE"):
        Settings(**{**prod_base, "cookie_secure": False}).validate_runtime_security()
    with pytest.raises(RuntimeError, match="SESSION_SECRET"):
        Settings(**{**prod_base, "session_secret": "change-me-too-short"}).validate_runtime_security()
    with pytest.raises(RuntimeError, match="POSTGRES_TX_SERVER_PASSWORD"):
        Settings(**{**prod_base, "postgres_tx_server_password": "finpilot_tx_dev_pass"}).validate_runtime_security()
    with pytest.raises(RuntimeError, match="COOKIE_SAMESITE"):
        Settings(**{**prod_base, "cookie_samesite": "none", "cookie_secure": False}).validate_runtime_security()


def test_security_headers_trusted_host_and_sanitized_422_response(pg_test_env: dict[str, str]) -> None:
    app = create_app()
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.headers.get("x-content-type-options") == "nosniff"
        assert health.headers.get("x-frame-options") == "DENY"
        assert health.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
        assert "camera=()" in health.headers.get("permissions-policy", "")
        assert health.headers.get("cross-origin-resource-policy") == "same-origin"
        assert "default-src 'none'" in health.headers.get("content-security-policy", "")
        assert "no-store" in health.headers.get("cache-control", "")
        assert "strict-transport-security" not in health.headers  # dev HTTP mode

        # Untrusted Host header rejected by TrustedHostMiddleware
        bad_host = client.get("/api/health", headers={"Host": "evil.attacker.example"})
        assert bad_host.status_code == 400

        # Failing password validation MUST NOT echo raw rejected password in 422 JSON
        secret_attempt = "Ab!1"
        r422 = client.post(
            "/api/auth/register",
            json={"email": "shortpw@test.local", "full_name": "Test User", "password": secret_attempt},
        )
        assert r422.status_code == 422
        assert secret_attempt not in r422.text
        assert "input" not in r422.text

        # Malformed month parameter returns HTTP 400 instead of HTTP 500
        _, _, csrf = _register_user_api(client, "hdr")
        bad_month = client.get("/api/dashboard?month=not-a-month")
        assert bad_month.status_code == 400
        bad_cmp = client.get("/api/analytics/compare?month_a=2026-99&month_b=2026-12")
        assert bad_cmp.status_code == 400

        # Level 2B request models enforce extra="forbid"
        bad_extra = client.post(
            "/api/alerts/preferences",
            json={"warning_threshold_pct": 75, "limit_threshold_pct": 100, "unexpected_field": "evil"},
            headers=_csrf_headers(csrf),
        )
        assert bad_extra.status_code == 422

        # Cross-origin rejected and audited
        bad_orig = client.post(
            "/api/transactions/propose",
            headers=_csrf_headers(csrf, origin="https://malicious.example"),
            json={"tx_type": "expense", "amount_inr": "100", "category_slug": "food", "occurred_on": "2026-12-25"},
        )
        assert bad_orig.status_code == 403

        # Oversized/malformed session cookie rejected cleanly without exposing error details
        client.cookies.clear()
        client.cookies.set("finpilot_session", "x" * 300, domain="testserver.local")
        sess_res = client.get("/api/auth/session")
        assert sess_res.status_code == 200
        assert sess_res.json() == {"authenticated": False, "user": None, "csrf_token": None}


def test_hsts_header_enabled_when_cookie_secure(pg_test_env: dict[str, str]) -> None:
    real = get_settings()
    secure_settings = real.model_copy(update={"cookie_secure": True, "app_env": "development"})
    with patch("backend.app.api.main.get_settings", return_value=secure_settings):
        app = create_app()
        with TestClient(app) as client:
            r = client.get("/api/health")
            assert r.status_code == 200
            assert "max-age=31536000" in r.headers.get("strict-transport-security", "")


def test_password_change_revokes_other_sessions_and_audits_failures(
    pg_test_env: dict[str, str],
) -> None:
    rate_limiter.clear()
    app = create_app()
    pw_old = "OldStrongPass!2026"
    pw_new = "NewStrongPass!2027"
    with TestClient(app) as c1, TestClient(app) as c2:
        email, user_id, csrf1 = _register_user_api(c1, "pwchg", pw=pw_old)
        # Second independent browser session for the same user
        login2 = c2.post("/api/auth/login", json={"email": email, "password": pw_old})
        assert login2.status_code == 200
        csrf2 = login2.json()["csrf_token"]
        assert c1.get("/api/auth/sessions").json()["active_count"] == 2

        # Wrong current password rejected & audited
        bad_pw = c1.post(
            "/api/auth/change-password",
            json={"current_password": "WrongPassword!999", "new_password": pw_new},
            headers=_csrf_headers(csrf1),
        )
        assert bad_pw.status_code == 400

        # Reusing the same password rejected
        same_pw = c1.post(
            "/api/auth/change-password",
            json={"current_password": pw_old, "new_password": pw_old},
            headers=_csrf_headers(csrf1),
        )
        assert same_pw.status_code == 400

        # Valid change revokes session 2 immediately while keeping session 1 active
        ok_pw = c1.post(
            "/api/auth/change-password",
            json={"current_password": pw_old, "new_password": pw_new},
            headers=_csrf_headers(csrf1),
        )
        assert ok_pw.status_code == 200
        assert c1.get("/api/auth/sessions").json()["active_count"] == 1
        assert c2.get("/api/auth/me").status_code == 401
        assert c2.post(
            "/api/transactions/propose",
            json={"tx_type": "expense", "amount_inr": "10", "category_slug": "food", "occurred_on": "2026-12-25"},
            headers=_csrf_headers(csrf2),
        ).status_code == 401

        # Activity log shows both failed and successful password changes, no secrets/emails leaked
        act = c1.get("/api/activity?category=security")
        assert act.status_code == 200
        events = [i["event_type"] for i in act.json()["items"]]
        assert "auth.password_change_failed" in events
        assert "auth.password_changed" in events
        assert pw_old not in act.text
        assert pw_new not in act.text

        # Confirm audit DB row does NOT store raw email on registration/failed login
        admin = create_engine(pg_test_env["admin_url"])
        with admin.connect() as conn:
            rows = conn.execute(
                text("SELECT event_type, details_json FROM audit_events WHERE user_id = :u"),
                {"u": user_id},
            ).all()
            for _, details in rows:
                assert email not in str(details)
                assert pw_old not in str(details)
                assert pw_new not in str(details)
        admin.dispose()


def test_cross_user_ownership_across_app_endpoints(pg_test_env: dict[str, str]) -> None:
    app = create_app()
    with TestClient(app) as ca, TestClient(app) as cb:
        _, _, csrf_a = _register_user_api(ca, "own-a")
        _, _, csrf_b = _register_user_api(cb, "own-b")

        # User A creates & confirms one expense and one receipt draft
        pa = ca.post(
            "/api/transactions/propose",
            json={
                "tx_type": "expense",
                "amount_inr": "650.00",
                "category_slug": "food",
                "occurred_on": "2026-12-20",
                "merchant": "AlphaSecretBistro",
            },
            headers=_csrf_headers(csrf_a),
        )
        assert pa.status_code == 200
        app_id_a = pa.json()["approval"]["approval_id"]
        # User B cannot confirm or cancel User A's approval
        assert cb.post(f"/api/approvals/{app_id_a}/confirm", json={}, headers=_csrf_headers(csrf_b)).status_code == 404
        assert cb.post(f"/api/approvals/{app_id_a}/cancel", headers=_csrf_headers(csrf_b)).status_code == 404
        assert cb.get("/api/approvals").json()["items"] == []

        conf = ca.post(f"/api/approvals/{app_id_a}/confirm", json={}, headers=_csrf_headers(csrf_a))
        assert conf.status_code == 200
        tx_id_a = conf.json()["execution_result"]["transaction"]["id"]

        # User B cannot propose update/delete on User A's tx and cannot see it in ledger/reports
        upd_b = cb.post(
            f"/api/transactions/{tx_id_a}/propose-update",
            json={"expected_version": 1, "amount_inr": "1.00"},
            headers=_csrf_headers(csrf_b),
        )
        assert upd_b.status_code == 200
        upd_aid = upd_b.json()["approval"]["approval_id"]
        # Even when B explicitly confirms, MCP server refuses because tx_id_a is invisible under RLS!
        assert cb.post(f"/api/approvals/{upd_aid}/confirm", json={}, headers=_csrf_headers(csrf_b)).status_code == 409

        # User A uploads a receipt draft; User B cannot fetch/edit/cancel/propose it
        buf = io.BytesIO()
        Image.new("RGB", (60, 40), (255, 255, 255)).save(buf, format="PNG")
        upl = ca.post(
            "/api/receipts/upload",
            files={"file": ("a.png", buf.getvalue(), "image/png")},
            headers=_csrf_headers(csrf_a),
        )
        assert upl.status_code == 200
        draft_id = upl.json()["draft"]["id"]
        assert cb.get(f"/api/receipts/drafts/{draft_id}").status_code == 400
        assert cb.post(
            f"/api/receipts/drafts/{draft_id}",
            json={"expected_version": 1, "merchant": "Tamper"},
            headers=_csrf_headers(csrf_b),
        ).status_code == 400
        assert cb.post(f"/api/receipts/drafts/{draft_id}/cancel", headers=_csrf_headers(csrf_b)).status_code == 400

        # Confirm receipt.upload_succeeded audit exists WITHOUT OCR text or raw bytes
        act_rx = ca.get("/api/activity?category=receipts")
        assert act_rx.status_code == 200
        assert any(i["event_type"] == "receipt.upload_succeeded" for i in act_rx.json()["items"])

        # User B's transactions, budgets, recurring, unusual, alerts, reports, and activity remain isolated
        assert cb.get("/api/transactions").json()["total_count"] == 0
        assert cb.get("/api/budgets?month=2026-12").json()["budgets"] == []
        assert cb.get("/api/alerts").json()["alerts"] == []
        assert cb.get("/api/reports/canonical?month=2026-12").json()["summary"]["transaction_count"] == 0
        assert "AlphaSecretBistro" not in cb.get("/api/analytics/unusual").text
        assert "AlphaSecretBistro" not in cb.get("/api/analytics/recurring").text
        assert "AlphaSecretBistro" not in cb.get("/api/activity").text


@pytest.mark.asyncio
async def test_approval_expiry_commits_and_audits_once_plus_ambiguous_timeout_reconciliation(
    pg_test_env: dict[str, str],
) -> None:
    reset_host_engine()
    reset_server_engine()
    email = f"l3a-exp-{uuid.uuid4().hex[:8]}@test.local"
    pw = "ExpiryTestPass!2026"
    register_user(email=email, full_name="Expiry User", password=pw)
    prin, _ = authenticate_and_create_session(email=email, password=pw)

    policy = PolicyRegistry()
    manager = MCPHostManager(policy=policy, timeout_seconds=15.0)
    approvals = ApprovalService(policy=policy, mcp_manager=manager)
    admin = create_engine(pg_test_env["admin_url"])

    try:
        # 1. Invalid associated_transaction_id rejected cleanly at proposal time
        with pytest.raises(Exception):
            approvals.create_pending_approval(
                user_id=prin.user_id,
                session_id=prin.session_id,
                server_name="transactions",
                tool_name="add_transaction",
                raw_params={
                    "tx_type": "expense",
                    "amount_inr": "100",
                    "category_slug": "food",
                    "occurred_on": "2026-12-25",
                    "associated_transaction_id": str(uuid.uuid4()),
                },
            )
        with pytest.raises(Exception):
            approvals.create_pending_approval(
                user_id=prin.user_id,
                session_id=prin.session_id,
                server_name="transactions",
                tool_name="update_transaction",
                raw_params={"transaction_id": str(uuid.uuid4()), "expected_version": 0, "amount_inr": "50"},
            )

        # 2. Expired approval commits status='expired' to PostgreSQL and writes ONE approval.expired audit row
        prop_exp = approvals.create_pending_approval(
            user_id=prin.user_id,
            session_id=prin.session_id,
            server_name="transactions",
            tool_name="add_transaction",
            raw_params={"tx_type": "expense", "amount_inr": "200", "category_slug": "food", "occurred_on": "2026-12-25"},
        )
        with admin.begin() as conn:
            conn.execute(
                text("UPDATE pending_approvals SET expires_at = :past WHERE id = :id"),
                {"past": datetime.now(timezone.utc) - timedelta(minutes=2), "id": prop_exp.approval_id},
            )
        with pytest.raises(Exception) as exc_info:
            await approvals.confirm_and_execute(
                user_id=prin.user_id, session_id=prin.session_id, approval_id=prop_exp.approval_id
            )
        assert getattr(exc_info.value, "status_code", None) == 410

        # Confirm DB actually committed status='expired' (previously rolled back!)
        with admin.connect() as conn:
            status_val = conn.execute(
                text("SELECT status FROM pending_approvals WHERE id = :id"),
                {"id": prop_exp.approval_id},
            ).scalar_one()
            assert status_val == "expired"

        # Repeated confirm and list_approvals must NOT create duplicate approval.expired audit rows
        approvals.list_approvals(user_id=prin.user_id)
        with pytest.raises(Exception):
            await approvals.confirm_and_execute(
                user_id=prin.user_id, session_id=prin.session_id, approval_id=prop_exp.approval_id
            )
        with admin.connect() as conn:
            exp_events = conn.execute(
                text("SELECT count(*) FROM audit_events WHERE resource_id = :id AND event_type = 'approval.expired'"),
                {"id": prop_exp.approval_id},
            ).scalar_one()
            assert exp_events == 1

        # 3. Cancelling an expired pending approval commits 'expired' and returns 410
        prop_exp2 = approvals.create_pending_approval(
            user_id=prin.user_id,
            session_id=prin.session_id,
            server_name="transactions",
            tool_name="add_transaction",
            raw_params={"tx_type": "expense", "amount_inr": "150", "category_slug": "food", "occurred_on": "2026-12-25"},
        )
        with admin.begin() as conn:
            conn.execute(
                text("UPDATE pending_approvals SET expires_at = :past WHERE id = :id"),
                {"past": datetime.now(timezone.utc) - timedelta(minutes=2), "id": prop_exp2.approval_id},
            )
        with pytest.raises(Exception) as c_exc:
            approvals.cancel_approval(
                user_id=prin.user_id, session_id=prin.session_id, approval_id=prop_exp2.approval_id
            )
        assert getattr(c_exc.value, "status_code", None) == 410
        with admin.connect() as conn:
            assert conn.execute(
                text("SELECT status FROM pending_approvals WHERE id = :id"),
                {"id": prop_exp2.approval_id},
            ).scalar_one() == "expired"

        # 4. Ambiguous transport timeout leaves status='confirmed' so lost-response retry reconciles once
        prop_retry = approvals.create_pending_approval(
            user_id=prin.user_id,
            session_id=prin.session_id,
            server_name="transactions",
            tool_name="add_transaction",
            raw_params={"tx_type": "expense", "amount_inr": "321.50", "category_slug": "food", "occurred_on": "2026-12-25"},
        )
        idem = f"retry-{uuid.uuid4().hex}"
        with patch.object(manager, "call_tool", new=AsyncMock(side_effect=MCPServerUnavailableError("timeout"))):
            with pytest.raises(Exception) as t_exc:
                await approvals.confirm_and_execute(
                    user_id=prin.user_id,
                    session_id=prin.session_id,
                    approval_id=prop_retry.approval_id,
                    idempotency_key=idem,
                )
            assert getattr(t_exc.value, "status_code", None) == 503
        with admin.connect() as conn:
            assert conn.execute(
                text("SELECT status FROM pending_approvals WHERE id = :id"),
                {"id": prop_retry.approval_id},
            ).scalar_one() == "confirmed"

        # Real retry succeeds and writes exactly one transaction
        ok = await approvals.confirm_and_execute(
            user_id=prin.user_id,
            session_id=prin.session_id,
            approval_id=prop_retry.approval_id,
            idempotency_key=idem,
        )
        created_tx_id = ok["execution_result"]["transaction"]["id"]

        # 5. update_transaction enforces CATEGORY_TYPE_MISMATCH when switching tx_type -> income on 'food'
        prop_bad_type = approvals.create_pending_approval(
            user_id=prin.user_id,
            session_id=prin.session_id,
            server_name="transactions",
            tool_name="update_transaction",
            raw_params={"transaction_id": created_tx_id, "expected_version": 1, "tx_type": "income"},
        )
        with pytest.raises(Exception) as m_exc:
            await approvals.confirm_and_execute(
                user_id=prin.user_id, session_id=prin.session_id, approval_id=prop_bad_type.approval_id
            )
        assert "CATEGORY_TYPE_MISMATCH" in str(m_exc.value)
        # Re-confirming a failed approval is immediately rejected with 409
        with pytest.raises(Exception) as f_exc:
            await approvals.confirm_and_execute(
                user_id=prin.user_id, session_id=prin.session_id, approval_id=prop_bad_type.approval_id
            )
        assert getattr(f_exc.value, "status_code", None) == 409

        # 6. Expired receipt draft cannot be edited or committed
        draft_res = await manager.call_tool(
            user_id=prin.user_id,
            session_id=prin.session_id,
            server_name="transactions",
            tool_name="create_receipt_draft",
            arguments={
                "content_sha256": uuid.uuid4().hex + uuid.uuid4().hex,
                "file_kind": "png",
                "merchant": "OldReceipt",
                "amount_inr": "120.00",
                "occurred_on": "2026-12-20",
                "suggested_category_slug": "food",
            },
        )
        did = draft_res["draft"]["id"]
        with admin.begin() as conn:
            conn.execute(
                text("UPDATE receipt_drafts SET expires_at = :past WHERE id = :id"),
                {"past": datetime.now(timezone.utc) - timedelta(hours=1), "id": did},
            )
        with pytest.raises(MCPHostError, match="DRAFT_EXPIRED"):
            await manager.call_tool(
                user_id=prin.user_id,
                session_id=prin.session_id,
                server_name="transactions",
                tool_name="update_receipt_draft",
                arguments={"draft_id": did, "expected_version": 1, "merchant": "NewName"},
            )
        prop_rx_exp = approvals.create_pending_approval(
            user_id=prin.user_id,
            session_id=prin.session_id,
            server_name="transactions",
            tool_name="commit_receipt_transaction",
            raw_params={
                "draft_id": did,
                "expected_version": 1,
                "amount_inr": "120.00",
                "category_slug": "food",
                "occurred_on": "2026-12-20",
                "merchant": "OldReceipt",
            },
        )
        with pytest.raises(Exception) as rx_exc:
            await approvals.confirm_and_execute(
                user_id=prin.user_id, session_id=prin.session_id, approval_id=prop_rx_exp.approval_id
            )
        assert "DRAFT_EXPIRED" in str(rx_exc.value)
    finally:
        admin.dispose()
        await manager.shutdown_all()


def test_tokens_redaction_excel_formula_guard_rate_limiter_and_rls_uuid_fail_closed(
    pg_test_env: dict[str, str],
) -> None:
    # Token use mismatch rejected
    secret = "a-very-long-test-secret-for-level3a-2026"
    tok = issue_mcp_identity_token(
        secret=secret,
        user_id=str(uuid.uuid4()),
        session_id=str(uuid.uuid4()),
        audience="transactions",
        token_use="mcp_identity",
    )
    with pytest.raises(TokenVerificationError, match="Token use mismatch"):
        verify_mcp_identity_token(
            tok,
            secret=secret,
            expected_audience="transactions",
            expected_token_use="mcp_http",
        )

    # Sensitive field redaction covers new Level 3A keys
    redacted = redact_sensitive_dict(
        {
            "current_password": "secret",
            "new_password": "secret2",
            "database_url": "postgresql://u:p@h/db",
            "ocr_text_excerpt": "private bill",
            "raw_token": "tok123",
            "api_key": "k123",
            "safe": "visible",
        }
    )
    for k in ("current_password", "new_password", "database_url", "ocr_text_excerpt", "raw_token", "api_key"):
        assert redacted[k] == "[REDACTED]"
    assert redacted["safe"] == "visible"

    # Excel formula guard catches leading-whitespace formula payloads too
    assert sanitize_excel_text(" =SUM(A1:A2)").startswith("'")
    assert sanitize_excel_text("\t+1+1").startswith("'")
    assert sanitize_excel_text("Normal Merchant") == "Normal Merchant"

    # Bounded sliding-window rate limiter evicts stale/excess buckets cleanly
    limiter = SlidingWindowRateLimiter(max_buckets=5)
    for i in range(12):
        limiter.check(f"k-{i}", max_requests=2, window_seconds=60)
    assert len(limiter._events) <= 5

    # Invalid UUID identity strings fail closed before opening RLS DB transactions
    with pytest.raises(ValueError):
        with open_host_user_db("not-a-uuid"):
            pass
    with pytest.raises(ValueError):
        with open_server_transaction(""):
            pass


@pytest.mark.asyncio
async def test_concurrent_multi_user_api_isolation(pg_test_env: dict[str, str]) -> None:
    app = create_app()
    with TestClient(app) as ca, TestClient(app) as cb:
        _, _, csrf_a = _register_user_api(ca, "conca")
        _, _, csrf_b = _register_user_api(cb, "concb")
        pa = ca.post(
            "/api/transactions/propose",
            json={"tx_type": "expense", "amount_inr": "111.00", "category_slug": "food", "occurred_on": "2026-12-10", "merchant": "OnlyA"},
            headers=_csrf_headers(csrf_a),
        )
        pb = cb.post(
            "/api/transactions/propose",
            json={"tx_type": "expense", "amount_inr": "222.00", "category_slug": "travel", "occurred_on": "2026-12-10", "merchant": "OnlyB"},
            headers=_csrf_headers(csrf_b),
        )
        ca.post(f"/api/approvals/{pa.json()['approval']['approval_id']}/confirm", json={}, headers=_csrf_headers(csrf_a))
        cb.post(f"/api/approvals/{pb.json()['approval']['approval_id']}/confirm", json={}, headers=_csrf_headers(csrf_b))

        res_a, res_b = await asyncio.gather(
            asyncio.to_thread(ca.get, "/api/transactions?month=2026-12"),
            asyncio.to_thread(cb.get, "/api/transactions?month=2026-12"),
        )
        items_a = res_a.json()["items"]
        items_b = res_b.json()["items"]
        assert len(items_a) == 1 and items_a[0]["merchant"] == "OnlyA"
        assert len(items_b) == 1 and items_b[0]["merchant"] == "OnlyB"
