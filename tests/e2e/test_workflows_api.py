"""End-to-end FastAPI workflow tests verifying all 5 mandatory workflows, isolation, and unavailability."""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from backend.app.api.main import create_app
from backend.app.llm.ollama_client import OllamaClient
from backend.app.mcp_clients.transport import ServerTransportConfig
from database.seeds.fixtures import (
    EXPECTED_DEC_2026,
    EXPECTED_DEC_2026_FOOD_BUDGET,
    EXPECTED_NOV_2026,
    FIXTURE_TRANSACTIONS,
)

pytestmark = pytest.mark.e2e


def _seed_user_fixtures(admin_url: str, email: str) -> None:
    engine = create_engine(admin_url)
    with engine.begin() as conn:
        user_id = conn.execute(text("SELECT id FROM users WHERE email = :e"), {"e": email}).scalar_one()
        cats = {
            r[0]: r[1]
            for r in conn.execute(text("SELECT slug, id FROM categories WHERE user_id IS NULL")).all()
        }
        for tx in FIXTURE_TRANSACTIONS:
            conn.execute(
                text(
                    """
                    INSERT INTO transactions
                    (id, user_id, category_id, tx_type, amount_paise, currency, occurred_on, occurred_at, merchant, description, source, version)
                    VALUES (:id, :uid, :cid, :ttype, :amt, 'INR', :dt, now(), :merch, :desc, 'seed', 1)
                    """
                ),
                {
                    "id": str(uuid.uuid4()),
                    "uid": str(user_id),
                    "cid": str(cats[str(tx["category_slug"])]),
                    "ttype": tx["tx_type"],
                    "amt": tx["amount_paise"],
                    "dt": tx["occurred_on"],
                    "merch": tx["merchant"],
                    "desc": tx["description"],
                },
            )
        conn.execute(
            text(
                """
                INSERT INTO monthly_budgets (id, user_id, category_id, month, limit_paise, currency, notes, version)
                VALUES (:id, :uid, :cid, '2026-12', 600000, 'INR', 'Food cap', 1)
                """
            ),
            {"id": str(uuid.uuid4()), "uid": str(user_id), "cid": str(cats["food"])},
        )
    engine.dispose()


def test_all_five_mandatory_workflows_and_cross_user_isolation(pg_test_env: dict[str, str]) -> None:
    app = create_app()
    email_1 = f"wf1-{uuid.uuid4().hex[:8]}@e2e.local"
    email_2 = f"wf2-{uuid.uuid4().hex[:8]}@e2e.local"
    pw = "WorkflowPass!2026"

    with TestClient(app) as client:
        # Register User 1 & seed fixtures
        r1 = client.post(
            "/api/auth/register",
            json={"email": email_1, "full_name": "Workflow User One", "password": pw},
        )
        assert r1.status_code == 201
        csrf_1 = r1.json()["csrf_token"]
        _seed_user_fixtures(pg_test_env["admin_url"], email_1)

        # Workflow 1 & 2 & 3 & 5 via authenticated dashboard / analytics / budgets MCP endpoints
        dash = client.get("/api/dashboard?month=2026-12")
        assert dash.status_code == 200
        d_json = dash.json()
        assert d_json["monthly_summary"]["net_expense_paise"] == EXPECTED_DEC_2026["net_expense_paise"]
        assert d_json["monthly_summary"]["highest_category"]["category_slug"] == "rent"
        assert d_json["comparison"]["month_a_net_expense_paise"] == EXPECTED_NOV_2026["net_expense_paise"]
        assert d_json["comparison"]["difference_paise"] == EXPECTED_DEC_2026["nov_to_dec_net_diff_paise"]

        food_budget = next(
            b for b in d_json["budget_summary"]["budgets"] if b["category_slug"] == "food"
        )
        assert food_budget["status"] == EXPECTED_DEC_2026_FOOD_BUDGET["status"]
        assert food_budget["remaining_paise"] == EXPECTED_DEC_2026_FOOD_BUDGET["remaining_paise"]

        report = client.get("/api/analytics/report?month=2026-12")
        assert report.status_code == 200
        assert report.json()["summary"]["total_income_paise"] == EXPECTED_DEC_2026["total_income_paise"]

        # Workflow 4: Propose ₹1,500 food expense -> verify NO write before confirm -> test cancel AND confirm
        prop_cancel = client.post(
            "/api/transactions/propose",
            headers={"X-CSRF-Token": csrf_1},
            json={
                "tx_type": "expense",
                "amount_inr": "1500",
                "category_slug": "food",
                "occurred_on": "2026-12-24",
                "merchant": "Cancelled Cafe",
                "description": "Should not persist",
            },
        )
        assert prop_cancel.status_code == 200
        app_cancel_id = prop_cancel.json()["approval"]["approval_id"]

        before_cnt = client.get("/api/transactions?month=2026-12").json()["total_count"]
        cancel_res = client.post(
            f"/api/approvals/{app_cancel_id}/cancel",
            headers={"X-CSRF-Token": csrf_1},
        )
        assert cancel_res.status_code == 200
        assert cancel_res.json()["approval"]["status"] == "cancelled"
        assert client.get("/api/transactions?month=2026-12").json()["total_count"] == before_cnt

        # Now propose and CONFIRM -> exactly +1 transaction persisted
        prop_ok = client.post(
            "/api/transactions/propose",
            headers={"X-CSRF-Token": csrf_1},
            json={
                "tx_type": "expense",
                "amount_inr": "1500",
                "category_slug": "food",
                "occurred_on": "2026-12-24",
                "merchant": "Confirmed Cafe",
                "description": "Workflow 4 expense",
            },
        )
        app_ok_id = prop_ok.json()["approval"]["approval_id"]
        assert client.get("/api/transactions?month=2026-12").json()["total_count"] == before_cnt

        conf_res = client.post(
            f"/api/approvals/{app_ok_id}/confirm",
            headers={"X-CSRF-Token": csrf_1},
            json={"idempotency_key": "wf4-once"},
        )
        assert conf_res.status_code == 200
        assert conf_res.json()["approval"]["status"] == "executed"
        assert client.get("/api/transactions?month=2026-12").json()["total_count"] == before_cnt + 1

        # Logout User 1, Register User 2 -> verify User 2 sees ZERO transactions & ZERO budgets!
        client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_1})
        r2 = client.post(
            "/api/auth/register",
            json={"email": email_2, "full_name": "Isolated User Two", "password": pw},
        )
        assert r2.status_code == 201
        dash_2 = client.get("/api/dashboard?month=2026-12").json()
        assert dash_2["monthly_summary"]["transaction_count"] == 0
        assert dash_2["budget_summary"]["budgets"] == []


def test_resilience_ollama_down_mcp_down_and_concurrent_multi_user(
    pg_test_env: dict[str, str],
) -> None:
    app = create_app()
    email_a = f"res-a-{uuid.uuid4().hex[:8]}@e2e.local"
    email_b = f"res-b-{uuid.uuid4().hex[:8]}@e2e.local"
    pw = "ResiliencePass!2026"

    with TestClient(app) as client:
        r_a = client.post(
            "/api/auth/register",
            json={"email": email_a, "full_name": "Resilience User A", "password": pw},
        )
        csrf_a = r_a.json()["csrf_token"]
        _seed_user_fixtures(pg_test_env["admin_url"], email_a)

        # 1. Simulate Ollama unavailable -> returns clean llm_unavailable status without fabricating numbers
        orig_ollama = app.state.services.assistant_service._ollama
        app.state.services.assistant_service._ollama = OllamaClient(
            base_url="http://127.0.0.1:59999", timeout_seconds=4.0
        )
        try:
            chat_res = client.post(
                "/api/assistant/chat",
                headers={"X-CSRF-Token": csrf_a},
                json={"message": "How much did I spend this month?"},
            )
            assert chat_res.status_code == 200
            body = chat_res.json()
            assert body["status"] == "llm_unavailable"
            assert "unavailable" in body["reply"].lower()
            assert body["tool_traces"] == []
        finally:
            app.state.services.assistant_service._ollama = orig_ollama

        # 2. Simulate an MCP server unavailable -> FastAPI returns 503 gracefully without crashing
        orig_cfg = app.state.services.mcp_manager._configs["analytics"]
        app.state.services.mcp_manager.register_server_config(
            ServerTransportConfig(server_name="analytics", module="servers.nonexistent_analytics")
        )
        try:
            # Logout cleanly closes active MCP actors on TestClient's own loop; logging back in triggers broken discovery
            client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_a})
            client.post("/api/auth/login", json={"email": email_a, "password": pw})

            broken_dash = client.get("/api/dashboard?month=2026-12")
            assert broken_dash.status_code == 503
        finally:
            app.state.services.mcp_manager.register_server_config(orig_cfg)

    # 3. Concurrent requests from two authenticated users sharing ONE app/MCPHostManager remain strictly isolated
    awaitable_test = _verify_concurrent_isolation(email_a=email_a, email_b=email_b, pw=pw)
    asyncio.run(awaitable_test)


async def _verify_concurrent_isolation(*, email_a: str, email_b: str, pw: str) -> None:
    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with (
            httpx.AsyncClient(
                transport=transport,
                base_url="http://127.0.0.1:8000",
                headers={"Origin": "http://127.0.0.1:5173"},
            ) as client_a,
            httpx.AsyncClient(
                transport=transport,
                base_url="http://127.0.0.1:8000",
                headers={"Origin": "http://127.0.0.1:5173"},
            ) as client_b,
        ):
            login_a = await client_a.post(
                "/api/auth/login", json={"email": email_a, "password": pw}
            )
            assert login_a.status_code == 200
            reg_b = await client_b.post(
                "/api/auth/register",
                json={"email": email_b, "full_name": "Resilience User B", "password": pw},
            )
            assert reg_b.status_code == 201

            res_a, res_b = await asyncio.gather(
                client_a.get("/api/dashboard?month=2026-12"),
                client_b.get("/api/dashboard?month=2026-12"),
            )
            assert res_a.status_code == 200
            assert res_b.status_code == 200
            assert (
                res_a.json()["monthly_summary"]["net_expense_paise"]
                == EXPECTED_DEC_2026["net_expense_paise"]
            )
            assert res_b.json()["monthly_summary"]["net_expense_paise"] == 0
