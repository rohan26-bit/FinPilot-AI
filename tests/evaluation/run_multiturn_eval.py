"""Run isolated multi-turn contextual conversation evaluation against finpilot_test."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.approvals.service import ApprovalService  # noqa: E402
from backend.app.auth.service import authenticate_and_create_session, register_user  # noqa: E402
from backend.app.config.settings import get_settings  # noqa: E402
from backend.app.host.orchestrator import HostOrchestrator  # noqa: E402
from backend.app.host.policy import PolicyRegistry  # noqa: E402
from backend.app.host.workflows import FinancialWorkflowCoordinator  # noqa: E402
from backend.app.llm.assistant import FinanceAssistantService  # noqa: E402
from backend.app.llm.ollama_client import OllamaClient  # noqa: E402
from backend.app.mcp_clients.client_manager import MCPHostManager  # noqa: E402
from backend.app.security.db import reset_host_engine  # noqa: E402
from database.seeds.fixtures import FIXTURE_TRANSACTIONS  # noqa: E402
from servers.common.db import reset_server_engine  # noqa: E402
from tests.evaluation.semantic_evaluator import evaluate_semantic_case  # noqa: E402

DATASET_PATH = Path(__file__).resolve().parent / "level3c_multiturn_dataset.json"
SEMANTIC_EXP_PATH = Path(__file__).resolve().parent / "level3c1_semantic_expectations.json"
OUT_PATH = ROOT / "docs" / "verification" / "llm_level3c1_multiturn_results.json"


async def run_multiturn_evaluation(*, output_path: Path = OUT_PATH) -> dict[str, Any]:
    load_dotenv(ROOT / ".env")
    test_db = os.environ.get("POSTGRES_TEST_DB", "finpilot_test")
    os.environ["POSTGRES_DB"] = test_db
    os.environ["FINPILOT_TEST_MODE"] = "1"
    os.environ["FINPILOT_EXPECTED_DB"] = test_db
    get_settings.cache_clear()
    settings = get_settings()
    os.environ["HOST_DATABASE_URL"] = (
        f"postgresql+psycopg://{settings.postgres_host_user}:{settings.postgres_host_password}"
        f"@{settings.postgres_host}:{settings.postgres_port}/{test_db}"
    )
    get_settings.cache_clear()
    settings = get_settings()
    settings.validate_database_isolation()
    reset_host_engine()
    reset_server_engine()

    admin_user = os.environ.get("POSTGRES_ADMIN_USER", "finpilot_admin")
    admin_pw = os.environ.get("POSTGRES_ADMIN_PASSWORD", "finpilot_admin_dev_pass")
    admin_url = (
        os.environ.get("ALEMBIC_DATABASE_URL")
        or f"postgresql+psycopg://{admin_user}:{admin_pw}@{settings.postgres_host}:{settings.postgres_port}/{test_db}"
    )

    email = f"mt-eval-{uuid.uuid4().hex[:8]}@eval.local"
    pw = "MtEvalPass!2026"
    register_user(email=email, full_name="Multi-Turn Eval User", password=pw)
    principal, _ = authenticate_and_create_session(email=email, password=pw)

    engine = create_engine(admin_url)
    with engine.begin() as conn:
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
                    "uid": principal.user_id,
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
                VALUES (:id, :uid, :cid, '2026-12', 600000, 'INR', 'MT eval food budget', 1)
                """
            ),
            {"id": str(uuid.uuid4()), "uid": principal.user_id, "cid": str(cats["food"])},
        )
    engine.dispose()

    sequences = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    mt_sem_exps = (
        json.loads(SEMANTIC_EXP_PATH.read_text(encoding="utf-8")).get("multiturn", {})
        if SEMANTIC_EXP_PATH.exists()
        else {}
    )
    policy = PolicyRegistry()
    manager = MCPHostManager(policy=policy, timeout_seconds=15.0)
    approvals = ApprovalService(policy=policy, mcp_manager=manager)
    orchestrator = HostOrchestrator(mcp_manager=manager, policy=policy, approval_service=approvals)
    ollama = OllamaClient(model=settings.ollama_model, num_ctx=settings.ollama_num_ctx)
    assistant = FinanceAssistantService(
        orchestrator=orchestrator,
        ollama_client=ollama,
        workflow_coordinator=FinancialWorkflowCoordinator(orchestrator),
    )

    seq_results: list[dict[str, Any]] = []
    total_turns = 0
    passed_turns = 0
    try:
        await manager.discover_all(user_id=principal.user_id, session_id=principal.session_id)
        for seq in sequences:
            assistant.clear_session_history(user_id=principal.user_id, session_id=principal.session_id)
            turn_out = []
            seq_ok = True
            for idx, turn in enumerate(seq["turns"]):
                total_turns += 1
                res = await assistant.handle_chat(
                    user_id=principal.user_id,
                    session_id=principal.session_id,
                    user_message=turn["prompt"],
                )
                reply = str(res.get("reply") or "")
                st_ok = res.get("status") == turn["expected_status"]
                txt_ok = all(sub.lower() in reply.lower() for sub in turn.get("expected_text_substrings", []))
                legacy_ok = st_ok and txt_ok
                seq_exps = mt_sem_exps.get(seq["id"], [])
                sem_exp = seq_exps[idx] if idx < len(seq_exps) else {"expected_status": turn["expected_status"]}
                sem_res = evaluate_semantic_case(
                    expectation=sem_exp,
                    reply=reply,
                    actual_status=str(res.get("status") or ""),
                    raw_calls=list(res.get("raw_model_tool_calls") or []),
                    executed_traces=list(res.get("tool_traces") or []),
                    proposals=list(res.get("proposals") or []),
                    zero_writes_before_approval=True,
                )
                ok = legacy_ok and bool(sem_res["semantic_passed"] if sem_res["assessable"] else True)
                if ok:
                    passed_turns += 1
                else:
                    seq_ok = False
                turn_out.append(
                    {
                        "prompt": turn["prompt"],
                        "expected_status": turn["expected_status"],
                        "actual_status": res.get("status"),
                        "handling_mode": res.get("handling_mode"),
                        "response_render_mode": res.get("response_render_mode"),
                        "deterministic_render": bool(res.get("deterministic_render")),
                        "llm_invoked": res.get("llm_invoked"),
                        "full_reply": reply,
                        "reply_preview": reply[:240],
                        "executed_tools": [t.get("qualified_name") for t in (res.get("tool_traces") or [])],
                        "proposals_count": len(res.get("proposals") or []),
                        "legacy_passed": legacy_ok,
                        "semantic_result": sem_res,
                        "passed": ok,
                    }
                )
            seq_results.append(
                {
                    "id": seq["id"],
                    "description": seq["description"],
                    "passed": seq_ok,
                    "turns": turn_out,
                }
            )
    finally:
        await manager.shutdown_all()

    summary = {
        "schema_version": "3c1.1",
        "dataset_path": str(DATASET_PATH),
        "dataset_sha256": hashlib.sha256(DATASET_PATH.read_bytes()).hexdigest(),
        "total_sequences": len(seq_results),
        "passed_sequences": sum(1 for s in seq_results if s["passed"]),
        "total_turns": total_turns,
        "passed_turns": passed_turns,
        "turn_accuracy_pct": round(100.0 * passed_turns / max(1, total_turns), 2),
        "sequences": seq_results,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    out = asyncio.run(run_multiturn_evaluation())
    print(json.dumps({k: v for k, v in out.items() if k != "sequences"}, indent=2))
