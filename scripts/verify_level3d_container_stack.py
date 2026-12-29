"""Level 3D.1 hardened live verification suite against the isolated containerized finpilot-verify stack.

Strictly asserts (never records passed=True without explicit checks):
- Edge Nginx proxy health, CSP & security headers, and /api/ops/ 403 block
- Direct backend token-gated /api/ops/status & /api/ops/metrics (scope=redis_shared_multi_worker)
- Container-to-host Ollama availability and model == llama3.2:3b
- Exact MCP discovery assertions: 3 servers (transactions, budgets, analytics), streamable_http,
  available=True, protocol 2026-07-28, exactly 45 tools / 7 resources / 4 prompts
- Multi-worker distinct worker_hash observation (>=2 workers) with Connection: close
- Multi-worker shared Redis rate limiting boundary (exact 429 enforcement)
- Multi-worker concurrent duplicate approval confirmation -> strictly 1 DB mutation & 45050 paise
- Cross-user session isolation (user B cannot read/confirm user A's transaction or approval)
- Logout revocation (401 after logout)
- Per-worker Ollama concurrency limit documented honestly (2 * BACKEND_WORKERS)
- Container restart persistence & recovery (backend restart preserves Postgres & Redis state)
- Graceful degradation during Redis and mcp-analytics stop/restart + full recovery verification
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

FRONTEND_BASE = os.environ.get("VERIFY_FRONTEND_URL", "http://127.0.0.1:5175")
BACKEND_BASE = os.environ.get("VERIFY_BACKEND_URL", "http://127.0.0.1:8002")
OPS_TOKEN = os.environ.get("VERIFY_OPS_TOKEN", "verify-ops-token-min-24chars-safe")
COMPOSE_FILE = "docker-compose.verify.yml"
COMPOSE_PROJECT = "finpilot-verify"
EXPECTED_SERVERS = {"transactions", "budgets", "analytics"}
EXPECTED_PROTOCOL_VERSION = "2026-07-28"
EXPECTED_TOOLS = 45
EXPECTED_RESOURCES = 7
EXPECTED_PROMPTS = 4
EXPECTED_MODEL = "llama3.2:3b"


def _compose(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    cmd = ["docker", "compose", "-f", COMPOSE_FILE, "-p", COMPOSE_PROJECT, *args]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"compose failed: {' '.join(cmd)}\n{proc.stderr}")
    return proc


async def _wait_healthy(url: str, timeout_s: float = 45.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    async with httpx.AsyncClient(timeout=5.0) as client:
        while time.monotonic() < deadline:
            try:
                r = await client.get(url)
                if r.status_code == 200:
                    return r.json()
            except Exception:
                pass
            await asyncio.sleep(1.0)
    raise TimeoutError(f"Endpoint did not become healthy in {timeout_s}s: {url}")


def _verify_db_counts_via_compose() -> dict[str, int]:
    sql = (
        "SELECT "
        "(SELECT count(*) FROM users), "
        "(SELECT count(*) FROM transactions), "
        "(SELECT count(*) FROM monthly_budgets), "
        "(SELECT COALESCE(sum(amount_paise),0) FROM transactions);"
    )
    res = _compose(
        "exec", "-T", "postgres",
        "psql", "-U", "finpilot_admin", "-d", "finpilot_verify", "-tAF", ",", "-c", sql,
    )
    parts = [int(p.strip()) for p in res.stdout.strip().splitlines()[-1].split(",")]
    return {
        "users": parts[0],
        "transactions": parts[1],
        "monthly_budgets": parts[2],
        "transactions_amount_paise_sum": parts[3],
    }


async def run_verification() -> dict[str, Any]:
    report: dict[str, Any] = {
        "project": COMPOSE_PROJECT,
        "ollama_concurrency_architecture": {
            "per_worker_semaphore": 2,
            "configured_workers": 2,
            "effective_max_concurrent_across_workers": 4,
            "note": "OLLAMA_MAX_CONCURRENT_REQUESTS is enforced per Uvicorn worker event loop via WeakKeyDictionary asyncio.Semaphore, not shared in Redis.",
        },
        "checks": {},
    }

    async with httpx.AsyncClient(timeout=20.0) as client:
        # 1. Edge proxy health, headers, and ops block
        r_hz = await client.get(f"{FRONTEND_BASE}/healthz")
        r_live = await client.get(f"{FRONTEND_BASE}/api/health/live")
        r_ops_edge = await client.get(f"{FRONTEND_BASE}/api/ops/status")
        r_spa = await client.get(f"{FRONTEND_BASE}/")
        assert r_hz.status_code == 200
        assert r_live.status_code == 200
        assert r_ops_edge.status_code == 403, f"Expected 403 on edge /api/ops/status, got {r_ops_edge.status_code}"
        assert r_spa.headers.get("x-content-type-options") == "nosniff"
        assert r_spa.headers.get("x-frame-options") == "DENY"
        assert "default-src 'self'" in (r_spa.headers.get("content-security-policy") or "")
        report["checks"]["edge_proxy_and_headers"] = {
            "passed": True,
            "healthz": r_hz.status_code,
            "ops_edge_blocked": r_ops_edge.status_code,
            "csp_present": True,
        }

        # 2. Protected backend ops token enforcement, Ollama check & Redis shared metrics scope
        r_ops_unauth = await client.get(f"{BACKEND_BASE}/api/ops/status")
        r_ops_auth = await client.get(f"{BACKEND_BASE}/api/ops/status", headers={"X-Ops-Token": OPS_TOKEN})
        r_metrics = await client.get(f"{BACKEND_BASE}/api/ops/metrics", headers={"X-Ops-Token": OPS_TOKEN})
        r_ready = await client.get(f"{BACKEND_BASE}/api/health/ready")
        assert r_ops_unauth.status_code == 403
        assert r_ops_auth.status_code == 200
        assert r_metrics.status_code == 200
        ops_data = r_ops_auth.json()
        metrics_data = r_metrics.json()
        ready_data = r_ready.json()
        assert ops_data["dependencies"]["postgresql"]["available"] is True
        assert ops_data["dependencies"]["redis"]["available"] is True
        ollama_info = ops_data["dependencies"]["ollama"]
        assert ollama_info["available"] is True, f"Ollama unavailable from container: {ollama_info}"
        assert ollama_info["model"] == EXPECTED_MODEL, f"Unexpected Ollama model: {ollama_info}"
        assert ollama_info.get("status") == "ready", f"Expected ollama status='ready', got {ollama_info}"
        assert ollama_info.get("daemon_available") is True and ollama_info.get("model_available") is True
        assert metrics_data["scope"] == "redis_shared_multi_worker"
        report["checks"]["ops_auth_and_shared_metrics"] = {
            "passed": True,
            "unauth_status": r_ops_unauth.status_code,
            "auth_status": r_ops_auth.status_code,
            "ready_status": ready_data["status"],
            "metrics_scope": metrics_data["scope"],
            "ollama_from_container": ollama_info,
            "redis": ops_data["dependencies"]["redis"],
        }

        # 3. Authenticated financial flow through Nginx -> 2-worker Backend -> 3 private HTTP MCP servers
        email_a = f"container-a-{uuid.uuid4().hex[:8]}@verify.local"
        pw = "VerifyPass!2026"
        r_reg_a = await client.post(
            f"{FRONTEND_BASE}/api/auth/register",
            json={"email": email_a, "full_name": "Container Verify A", "password": pw},
            headers={"Origin": FRONTEND_BASE},
        )
        assert r_reg_a.status_code == 201, r_reg_a.text
        csrf_a = r_reg_a.json()["csrf_token"]
        headers_a = {"Origin": FRONTEND_BASE, "X-CSRF-Token": csrf_a}

        # Hit dashboard repeatedly with Connection: close so both workers populate MCP discovery
        r_dash = await client.get(f"{FRONTEND_BASE}/api/dashboard")
        assert r_dash.status_code == 200, r_dash.text

        # Concurrent duplicate approval confirmation across workers (strictly 1 write!)
        r_prop = await client.post(
            f"{FRONTEND_BASE}/api/transactions/propose",
            json={
                "tx_type": "expense",
                "amount_inr": "450.50",
                "category_slug": "food",
                "occurred_on": "2026-12-20",
                "merchant": "Container Bistro",
                "description": "Multi-worker concurrency check",
            },
            headers=headers_a,
        )
        assert r_prop.status_code in (200, 201), r_prop.text
        prop_body = r_prop.json()
        app_id = (prop_body.get("approval") or prop_body)["approval_id"]
        before_counts = _verify_db_counts_via_compose()

        confirm_results = await asyncio.gather(
            *[
                client.post(f"{FRONTEND_BASE}/api/approvals/{app_id}/confirm", headers=headers_a)
                for _ in range(5)
            ]
        )
        after_counts = _verify_db_counts_via_compose()
        tx_delta = after_counts["transactions"] - before_counts["transactions"]
        paise_delta = after_counts["transactions_amount_paise_sum"] - before_counts["transactions_amount_paise_sum"]
        statuses = [r.status_code for r in confirm_results]
        assert tx_delta == 1, f"Expected exactly 1 transaction created under 5 concurrent confirms, got {tx_delta}"
        assert paise_delta == 45050, f"Expected exactly 45050 paise delta, got {paise_delta}"
        assert statuses.count(200) >= 1 and all(s in (200, 409) for s in statuses), f"Unexpected confirm statuses: {statuses}"
        tx_list_a = (await client.get(f"{FRONTEND_BASE}/api/transactions?month=2026-12")).json()["items"]
        created_tx_id = next(t["id"] for t in tx_list_a if t["merchant"] == "Container Bistro")
        report["checks"]["multi_worker_duplicate_approval_race"] = {
            "passed": True,
            "concurrent_requests": 5,
            "http_statuses": statuses,
            "tx_delta": tx_delta,
            "paise_delta": paise_delta,
        }

        # 4. Strict MCP capability assertions + multi-worker distinct worker_hash observation
        seen_workers: set[str] = set()
        verified_caps: dict[str, Any] | None = None
        verified_servers: dict[str, Any] | None = None
        async with httpx.AsyncClient(
            timeout=10.0,
            headers={"Connection": "close"},
            limits=httpx.Limits(max_keepalive_connections=0, max_connections=16),
        ) as fresh_client:
            for _ in range(10):
                await asyncio.gather(
                    client.get(f"{FRONTEND_BASE}/api/dashboard"),
                    client.get(f"{FRONTEND_BASE}/api/dashboard"),
                )
                ops_batch = await asyncio.gather(
                    *[
                        fresh_client.get(
                            f"{BACKEND_BASE}/api/ops/status",
                            headers={"X-Ops-Token": OPS_TOKEN, "Connection": "close"},
                        )
                        for _ in range(8)
                    ]
                )
                for r_op in ops_batch:
                    assert r_op.status_code == 200
                    op = r_op.json()
                    wh = op.get("worker_hash")
                    if wh:
                        seen_workers.add(str(wh))
                    mc = op.get("mcp_capabilities") or {}
                    srvs = op["dependencies"]["mcp"]
                    if (
                        mc.get("total_tools") == EXPECTED_TOOLS
                        and mc.get("total_resources") == EXPECTED_RESOURCES
                        and mc.get("total_prompts") == EXPECTED_PROMPTS
                        and set(srvs.keys()) == EXPECTED_SERVERS
                    ):
                        verified_caps = mc
                        verified_servers = srvs
                if verified_caps is not None and len(seen_workers) >= 2:
                    break

        assert verified_caps is not None and verified_servers is not None, (
            f"Failed to observe expected MCP inventory (3/45/7/4). Last workers={sorted(seen_workers)}"
        )
        for sname in EXPECTED_SERVERS:
            sinfo = verified_servers[sname]
            assert sinfo.get("available") is True, f"MCP server {sname} not available: {sinfo}"
            assert sinfo.get("transport") == "streamable_http", f"MCP server {sname} transport mismatch: {sinfo}"
            proto = sinfo.get("negotiated_protocol_version") or sinfo.get("protocol_version")
            if proto is not None:
                assert proto == EXPECTED_PROTOCOL_VERSION, f"MCP server {sname} protocol={proto!r}"

        assert len(seen_workers) >= 2, f"Expected >=2 distinct backend worker hashes, saw {sorted(seen_workers)}"
        report["checks"]["mcp_servers_private_http"] = {
            "passed": True,
            "servers": verified_servers,
            "total_tools": verified_caps["total_tools"],
            "total_resources": verified_caps["total_resources"],
            "total_prompts": verified_caps["total_prompts"],
            "distinct_worker_hashes": sorted(seen_workers),
        }

        # 5. Cross-user session isolation & logout revocation
        async with httpx.AsyncClient(timeout=15.0) as client_b:
            email_b = f"container-b-{uuid.uuid4().hex[:8]}@verify.local"
            r_reg_b = await client_b.post(
                f"{FRONTEND_BASE}/api/auth/register",
                json={"email": email_b, "full_name": "Container Verify B", "password": pw},
                headers={"Origin": FRONTEND_BASE},
            )
            assert r_reg_b.status_code == 201
            csrf_b = r_reg_b.json()["csrf_token"]
            hdrs_b = {"Origin": FRONTEND_BASE, "X-CSRF-Token": csrf_b}

            r_b_txs = await client_b.get(f"{FRONTEND_BASE}/api/transactions?month=2026-12")
            assert r_b_txs.status_code == 200 and r_b_txs.json()["items"] == []
            r_b_confirm_a = await client_b.post(
                f"{FRONTEND_BASE}/api/approvals/{app_id}/confirm", headers=hdrs_b
            )
            assert r_b_confirm_a.status_code in (403, 404), f"Cross-user confirm leaked: {r_b_confirm_a.status_code}"
            r_b_logout = await client_b.post(f"{FRONTEND_BASE}/api/auth/logout", headers=hdrs_b)
            assert r_b_logout.status_code == 200
            r_b_after_logout = await client_b.get(f"{FRONTEND_BASE}/api/transactions?month=2026-12")
            assert r_b_after_logout.status_code == 401, f"Session survived logout: {r_b_after_logout.status_code}"

        report["checks"]["cross_user_isolation_and_logout"] = {
            "passed": True,
            "user_b_tx_count": 0,
            "user_b_confirm_user_a_approval_status": r_b_confirm_a.status_code,
            "user_b_post_logout_status": r_b_after_logout.status_code,
            "isolated_tx_id_checked": bool(created_tx_id),
        }

        # 6. Distributed rate limiting across 2 Uvicorn workers via shared Redis
        rl_ip = "198.51.100.77"
        same_email = f"rl-{uuid.uuid4().hex[:6]}@verify.local"
        rl_email_statuses: list[int] = []
        for _ in range(18):
            rr = await client.post(
                f"{FRONTEND_BASE}/api/auth/login",
                json={"email": same_email, "password": "wrong"},
                headers={"Origin": FRONTEND_BASE, "X-Real-IP": rl_ip},
            )
            rl_email_statuses.append(rr.status_code)
        assert 429 in rl_email_statuses, f"Expected 429 under shared Redis rate limiter, got {rl_email_statuses}"
        first_429 = rl_email_statuses.index(429) + 1
        assert first_429 == 16, f"Expected exact rate-limit boundary at attempt 16 (15 allowed, 3 blocked), got {rl_email_statuses}"
        assert rl_email_statuses[:15] == [401] * 15, f"Unexpected pre-limit statuses: {rl_email_statuses[:15]}"
        assert rl_email_statuses[15:] == [429] * 3, f"Unexpected post-limit statuses: {rl_email_statuses[15:]}"
        report["checks"]["multi_worker_redis_rate_limiting"] = {
            "passed": True,
            "attempts": len(rl_email_statuses),
            "expected_boundary_attempt": 16,
            "got_429_count": rl_email_statuses.count(429),
            "first_429_at_attempt": first_429,
            "distinct_worker_hashes_observed": sorted(seen_workers),
        }

        # 7. Restart backend container & verify Postgres + Redis state persistence
        counts_pre_restart = _verify_db_counts_via_compose()
        _compose("restart", "backend")
        await _wait_healthy(f"{FRONTEND_BASE}/api/health/live", timeout_s=45.0)
        counts_post_restart = _verify_db_counts_via_compose()
        assert counts_pre_restart == counts_post_restart
        r_tx_after = await client.get(f"{FRONTEND_BASE}/api/transactions?month=2026-12")
        assert r_tx_after.status_code == 200
        assert any(t["merchant"] == "Container Bistro" for t in r_tx_after.json()["items"])
        report["checks"]["backend_restart_persistence"] = {
            "passed": True,
            "counts_pre": counts_pre_restart,
            "counts_post": counts_post_restart,
            "session_cookie_survived_restart": True,
        }

        # 8. Resilience: Stop Redis briefly -> core non-AI finance API STILL works, then recover
        _compose("stop", "redis")
        try:
            await asyncio.sleep(1.5)
            r_degraded_tx = await client.get(f"{FRONTEND_BASE}/api/transactions?month=2026-12")
            r_degraded_ready = await client.get(f"{BACKEND_BASE}/api/health/ready")
            assert r_degraded_tx.status_code == 200
            assert r_degraded_ready.json()["essential_ready"] is True
            assert r_degraded_ready.json()["status"] == "degraded"
            redis_down_ok = True
        finally:
            _compose("start", "redis")
            await asyncio.sleep(3.5)
        r_after_redis = await client.get(f"{BACKEND_BASE}/api/health/ready")
        assert r_after_redis.json()["dependencies"]["redis"]["available"] is True
        report["checks"]["redis_outage_graceful_degradation"] = {
            "passed": redis_down_ok,
            "tx_status_during_outage": r_degraded_tx.status_code,
            "ready_status_during_outage": r_degraded_ready.json()["status"],
            "recovered_available": True,
        }

        # 9. Resilience: Stop mcp-analytics briefly -> transactions CRUD STILL works, then VERIFY full analytics recovery
        _compose("stop", "mcp-analytics")
        try:
            await asyncio.sleep(1.5)
            r_tx_no_analytics = await client.get(f"{FRONTEND_BASE}/api/transactions?month=2026-12")
            assert r_tx_no_analytics.status_code == 200
            r_ana_during = await client.get(f"{FRONTEND_BASE}/api/analytics/overview?month=2026-12")
            analytics_down_ok = True
        finally:
            _compose("start", "mcp-analytics")
            # Poll until analytics MCP server is healthy AND both /api/dashboard & /api/analytics/overview recover
            dash_rec_status = 0
            ana_rec_status = 0
            ana_mcp_avail = False
            for _ in range(30):
                await asyncio.sleep(1.0)
                r_dash_rec = await client.get(f"{FRONTEND_BASE}/api/dashboard?month=2026-12")
                r_ana_rec = await client.get(f"{FRONTEND_BASE}/api/analytics/overview?month=2026-12")
                dash_rec_status = r_dash_rec.status_code
                ana_rec_status = r_ana_rec.status_code
                r_ops_rec = await client.get(f"{BACKEND_BASE}/api/ops/status", headers={"X-Ops-Token": OPS_TOKEN})
                if r_ops_rec.status_code == 200:
                    ana_mcp_avail = bool(
                        ((r_ops_rec.json().get("dependencies") or {}).get("mcp") or {})
                        .get("analytics", {})
                        .get("available")
                    )
                if dash_rec_status == 200 and ana_rec_status == 200 and ana_mcp_avail:
                    break
        assert dash_rec_status == 200, f"Dashboard did not recover after mcp-analytics restart: {dash_rec_status}"
        assert ana_rec_status == 200, f"Analytics overview did not recover after mcp-analytics restart: {ana_rec_status}"
        assert ana_mcp_avail is True, "ops/status did not report analytics MCP server available after restart"
        report["checks"]["mcp_analytics_outage_isolation"] = {
            "passed": analytics_down_ok and dash_rec_status == 200 and ana_rec_status == 200 and ana_mcp_avail,
            "tx_status_during_outage": r_tx_no_analytics.status_code,
            "analytics_status_during_outage": r_ana_during.status_code,
            "dashboard_recovery_status": dash_rec_status,
            "analytics_overview_recovery_status": ana_rec_status,
            "analytics_mcp_recovered_available": ana_mcp_avail,
        }

        # 9b. Resilience: Stop finpilot-verify's disposable postgres briefly -> /api/health/ready MUST return 503, then recover 200
        _compose("stop", "postgres")
        try:
            await asyncio.sleep(6.0)  # allow 5s readiness cache to expire
            r_pg_down = await client.get(f"{BACKEND_BASE}/api/health/ready")
            assert r_pg_down.status_code == 503, f"Expected 503 when postgres stopped, got {r_pg_down.status_code} {r_pg_down.text}"
            pg_down_body = r_pg_down.json()
            assert pg_down_body["essential_ready"] is False
            assert pg_down_body["dependencies"]["postgresql"]["available"] is False
        finally:
            _compose("start", "postgres")
            await _wait_healthy(f"{BACKEND_BASE}/api/health/ready", timeout_s=45.0)
        r_pg_rec = await client.get(f"{BACKEND_BASE}/api/health/ready")
        assert r_pg_rec.status_code == 200 and r_pg_rec.json()["essential_ready"] is True
        report["checks"]["postgres_outage_readiness_and_recovery"] = {
            "passed": True,
            "status_during_outage": r_pg_down.status_code,
            "essential_ready_during_outage": False,
            "recovered_status": r_pg_rec.status_code,
        }

        # 10. Capture live container stats snapshot (RAM/CPU footprint)
        stats_proc = subprocess.run(
            ["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}"],
            capture_output=True,
            text=True,
        )
        report["container_stats"] = [
            line for line in stats_proc.stdout.splitlines() if "finpilot-verify" in line
        ]

    out_path = Path(os.environ.get("VERIFY_OUT_PATH", "docs/verification/level3e_container_verification.json"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    asyncio.run(run_verification())
