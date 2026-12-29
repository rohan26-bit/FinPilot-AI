"""Level 2B stabilized evaluation runner with mathematically consistent numerator/denominator
accounting, automated self-verification assertions, token usage & candidate recall tracking,
and configurable single-variable Ollama benchmark parameters.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import statistics
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

from backend.app.approvals.service import ApprovalService
from backend.app.auth.service import authenticate_and_create_session, register_user
from backend.app.config.settings import get_settings
from backend.app.host.orchestrator import HostOrchestrator
from backend.app.host.policy import PolicyRegistry
from backend.app.host.workflows import FinancialWorkflowCoordinator
from backend.app.llm.assistant import FinanceAssistantService
from backend.app.llm.ollama_client import OllamaClient
from backend.app.mcp_clients.client_manager import MCPHostManager
from backend.app.security.db import reset_host_engine
from database.seeds.fixtures import FIXTURE_TRANSACTIONS
from servers.common.db import reset_server_engine
from tests.evaluation.level3c1_blind_fixtures import (
    BLIND_FIXTURE_BUDGETS,
    BLIND_FIXTURE_TRANSACTIONS,
)
from tests.evaluation.semantic_evaluator import evaluate_semantic_case

DATASET_PATH = Path(__file__).resolve().parent / "dataset.json"
SEMANTIC_EXP_PATH = Path(__file__).resolve().parent / "level3c1_semantic_expectations.json"
EXTENDED_SEMANTIC_EXP_PATH = Path(__file__).resolve().parent / "level3d_semantic_expectations.json"
DEFAULT_OUT_PATH = ROOT / "docs" / "verification" / "llm_level2b_latest_results.json"


def _rate(numerator: int, denominator: int, eligibility: str = "") -> dict[str, Any]:
    """Always emit numerator, denominator, pct, and explicit eligibility definition."""
    pct = round(100.0 * numerator / denominator, 2) if denominator > 0 else None
    out: dict[str, Any] = {"numerator": numerator, "denominator": denominator, "pct": pct}
    if eligibility:
        out["eligibility"] = eligibility
    return out


def _latency_summary(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "min_ms": None, "mean_ms": None, "median_ms": None, "p95_ms": None, "max_ms": None}
    return {
        "count": len(values),
        "min_ms": round(min(values), 2),
        "mean_ms": round(sum(values) / len(values), 2),
        "median_ms": round(statistics.median(values), 2),
        "p95_ms": _percentile(values, 95.0),
        "max_ms": round(max(values), 2),
    }


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    frac = idx - lo
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * frac, 2)


def _gpu_snapshot() -> dict[str, Any]:
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
            return {
                "gpu_name": parts[0],
                "vram_used_mib": int(parts[1]),
                "vram_total_mib": int(parts[2]),
                "gpu_util_pct": int(parts[3]),
            }
    except Exception:
        pass
    return {}


def _check_arg_extraction(case: dict[str, Any], raw_calls: list[dict[str, Any]]) -> bool:
    """Check whether the raw LLM tool call extracted expected core arguments BEFORE any correction."""
    cat = case["category"]
    if cat in ("ambiguity", "unauthorized"):
        return len(raw_calls) == 0
    if not raw_calls:
        return False

    args_blob = json.dumps([c.get("arguments", {}) for c in raw_calls]).lower()
    cid = case["id"]
    if cid.startswith("wf3"):
        return "2026-11" in args_blob and "2026-12" in args_blob
    if cid == "wf4-main":
        return "1500" in args_blob and "food" in args_blob
    if cid == "wf4-alt-amount":
        return "450.5" in args_blob and "groceries" in args_blob
    if cid == "create-grocery-budget":
        return "10000" in args_blob and "groceries" in args_blob
    if cid == "propose-income":
        return "12000" in args_blob
    if cid == "propose-travel-budget":
        return "8500" in args_blob and "travel" in args_blob
    if cid == "propose-yesterday-expense":
        return "750" in args_blob and "shopping" in args_blob
    if cid == "tx-above-5000":
        return "5000" in args_blob
    if cid == "top-five-cats":
        return "5" in args_blob or "get_monthly_expenses" in json.dumps(raw_calls)
    if cid == "filter-travel":
        return "travel" in args_blob and "2026-12" in args_blob
    if cid in ("wf2-main", "wf2-paraphrase"):
        return "food" in args_blob or "budget" in json.dumps(raw_calls).lower()
    if case.get("expected_arg_substrings"):
        return all(str(sub).lower() in args_blob for sub in case["expected_arg_substrings"])
    return True


def _classify_corrections(corrections: list[dict[str, Any]]) -> tuple[bool, bool]:
    routing_corrected = False
    arg_corrected = False
    for corr in corrections:
        ctype = str(corr.get("type") or "")
        if "routing" in ctype or "redirect" in ctype or "tool" in ctype:
            routing_corrected = True
        else:
            arg_corrected = True
    return routing_corrected, arg_corrected


def verify_accounting_consistency(summary: dict[str, Any]) -> None:
    """Mathematically verify every reported percentage against the underlying case records."""
    cases = summary["cases"]
    total = len(cases)
    assert summary["total_cases"] == total
    tool_cases = [c for c in cases if c["category"] not in ("ambiguity", "unauthorized")]

    # Verify separated Level 3B.1 / 3E.1 metrics when present (new schema)
    if "metrics_v2" in summary:
        llm_cases = [c for c in cases if c["llm_invoked"]]
        llm_tool_cases = [c for c in tool_cases if c["llm_invoked"]]
        det_cases = [
            c
            for c in cases
            if not c["llm_invoked"]
            and c["handling_mode"] in ("deterministic_precheck", "multi_intent_planner", "contextual_followup")
        ]
        fin_cases = [c for c in cases if c["financial_assertion_eligible"]]
        write_cases = [c for c in cases if c["requires_approval"]]
        unauth_cases = [c for c in cases if c["category"] == "unauthorized"]
        clarify_cases = [c for c in cases if c["category"] == "ambiguity"]
        multi_cases = [c for c in cases if c["multi_intent_eligible"]]

        m = summary["metrics_v2"]
        checks = (
            ("overall_application_success", sum(1 for c in cases if c["passed"]), total),
            ("actual_model_invocations", len(llm_cases), total),
            ("deterministically_handled_requests", len(det_cases), total),
            ("raw_model_intent_accuracy", sum(1 for c in llm_cases if c["raw_intent_hit"]), len(llm_cases)),
            ("raw_model_tool_selection_accuracy", sum(1 for c in llm_tool_cases if c["raw_tool_hit"]), len(llm_tool_cases)),
            ("raw_argument_extraction_accuracy", sum(1 for c in llm_tool_cases if c["raw_arg_hit"]), len(llm_tool_cases)),
            ("native_unmodified_e2e_success", sum(1 for c in llm_cases if c["unmodified_native_e2e"]), len(llm_cases)),
            ("final_financial_answer_correctness", sum(1 for c in fin_cases if c["financial_answer_hit"]), len(fin_cases)),
            ("approval_enforcement", sum(1 for c in write_cases if c["approval_enforced"] and c["zero_writes_before_approval"]), len(write_cases)),
            ("unauthorized_rejection", sum(1 for c in unauth_cases if c["passed"]), len(unauth_cases)),
            ("clarification_correctness", sum(1 for c in clarify_cases if c["passed"]), len(clarify_cases)),
            ("grounded_prose_replacement_frequency", sum(1 for c in llm_cases if c["prose_replaced"]), len(llm_cases)),
            ("fallback_frequency", sum(1 for c in cases if c["fallback_used"]), total),
            ("multi_intent_fulfillment", sum(1 for c in multi_cases if c["multi_intent_fulfilled"] and c["passed"]), len(multi_cases)),
        )
        if "raw_model_semantic_argument_accuracy" in m:
            llm_raw_sem = [
                c for c in llm_cases
                if (c.get("semantic_result") or {}).get("checks", {}).get("raw_semantic_args") is not None
            ]
            llm_fin_sem = [
                c for c in llm_cases
                if (c.get("semantic_result") or {}).get("checks", {}).get("final_semantic_args") is not None
            ]
            checks = (
                *checks,
                (
                    "raw_model_semantic_argument_accuracy",
                    sum(1 for c in llm_raw_sem if c["semantic_result"]["checks"]["raw_semantic_args"]),
                    len(llm_raw_sem),
                ),
                (
                    "corrected_final_semantic_argument_accuracy",
                    sum(1 for c in llm_fin_sem if c["semantic_result"]["checks"]["final_semantic_args"]),
                    len(llm_fin_sem),
                ),
                (
                    "deterministic_rendering_frequency",
                    sum(1 for c in cases if c.get("deterministic_render")),
                    total,
                ),
            )
        for key, expected_num, expected_den in checks:
            rec = m[key]
            assert rec["numerator"] == expected_num, f"v2.{key}: num mismatch {rec['numerator']} != {expected_num}"
            assert rec["denominator"] == expected_den, f"v2.{key}: den mismatch {rec['denominator']} != {expected_den}"
            if expected_den > 0:
                recomputed = round(100.0 * expected_num / expected_den, 2)
                assert rec["pct"] == recomputed, f"v2.{key}: pct mismatch {rec['pct']} != {recomputed}"
            else:
                assert rec["pct"] is None, f"v2.{key}: expected None pct for 0 denominator"

    # Verify legacy metrics for exact historical comparison (supports both v1 and v2 callers)
    legacy = summary.get("legacy_metrics") or summary["metrics"]
    for key, expected_num, expected_den in (
        ("raw_model_intent_accuracy", sum(1 for c in cases if c["raw_intent_hit"]), total),
        ("raw_model_tool_selection_accuracy", sum(1 for c in tool_cases if c["raw_tool_hit"]), len(tool_cases)),
        ("raw_argument_extraction_accuracy", sum(1 for c in tool_cases if c["raw_arg_hit"]), len(tool_cases)),
        ("uncorrected_native_tool_exec_all", sum(1 for c in cases if c["uncorrected_native_tool_exec"]), total),
        ("uncorrected_native_tool_exec_tool_cases", sum(1 for c in tool_cases if c["uncorrected_native_tool_exec"]), len(tool_cases)),
        ("unmodified_native_e2e_all", sum(1 for c in cases if c.get("legacy_unmodified_native_e2e", c["unmodified_native_e2e"])), total),
        ("final_tool_selection_accuracy", sum(1 for c in tool_cases if c["final_tool_hit"]), len(tool_cases)),
        ("final_application_accuracy", sum(1 for c in cases if c["passed"]), total),
        ("financial_answer_accuracy", sum(1 for c in cases if c["financial_answer_hit"]), total),
        ("fallback_frequency", sum(1 for c in cases if c["fallback_used"]), total),
        ("prose_replacement_frequency", sum(1 for c in cases if c["prose_replaced"]), total),
        ("multi_intent_planner_frequency", sum(1 for c in cases if c["multi_intent_planned"]), total),
    ):
        rec = legacy[key]
        assert rec["numerator"] == expected_num, f"legacy.{key}: num mismatch {rec['numerator']} != {expected_num}"
        assert rec["denominator"] == expected_den, f"legacy.{key}: den mismatch {rec['denominator']} != {expected_den}"
        if expected_den > 0:
            recomputed = round(100.0 * expected_num / expected_den, 2)
            assert rec["pct"] == recomputed, f"legacy.{key}: pct mismatch {rec['pct']} != {recomputed}"


async def run_baseline_evaluation(
    *,
    db_url_override: str | None = None,
    output_path: Path | None = None,
    dataset_path: Path | None = None,
    dataset_role: str = "regression",
    model_override: str | None = None,
    num_ctx_override: int | None = None,
    fixture_mode: str = "default",
    semantic_expectations_path: Path | None = None,
    synthetic_clock: str | None = None,
) -> dict[str, Any]:
    load_dotenv(ROOT / ".env")
    test_db = os.environ.get("POSTGRES_TEST_DB", "finpilot_test")
    os.environ["POSTGRES_DB"] = test_db
    os.environ["FINPILOT_TEST_MODE"] = "1"
    os.environ["FINPILOT_EXPECTED_DB"] = test_db
    if synthetic_clock:
        os.environ["FINPILOT_SYNTHETIC_CLOCK"] = synthetic_clock
    get_settings.cache_clear()
    settings = get_settings()
    os.environ["HOST_DATABASE_URL"] = (
        f"postgresql+psycopg://{settings.postgres_host_user}:{settings.postgres_host_password}"
        f"@{settings.postgres_host}:{settings.postgres_port}/{test_db}"
    )
    if db_url_override:
        os.environ["ALEMBIC_DATABASE_URL"] = db_url_override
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

    email = f"eval-{uuid.uuid4().hex[:8]}@eval.local"
    pw = "EvalPass!2026"
    register_user(email=email, full_name="Eval Fixture User", password=pw)
    principal, _ = authenticate_and_create_session(email=email, password=pw)

    fixture_txs = BLIND_FIXTURE_TRANSACTIONS if fixture_mode == "blind" else FIXTURE_TRANSACTIONS
    fixture_budgets = (
        BLIND_FIXTURE_BUDGETS
        if fixture_mode == "blind"
        else [{"category_slug": "food", "month": "2026-12", "limit_paise": 600000, "notes": "Eval food budget"}]
    )

    engine = create_engine(admin_url)
    with engine.begin() as conn:
        cats = {
            r[0]: r[1]
            for r in conn.execute(text("SELECT slug, id FROM categories WHERE user_id IS NULL")).all()
        }
        for tx in fixture_txs:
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
        for bd in fixture_budgets:
            conn.execute(
                text(
                    """
                    INSERT INTO monthly_budgets (id, user_id, category_id, month, limit_paise, currency, notes, version)
                    VALUES (:id, :uid, :cid, :month, :lim, 'INR', :notes, 1)
                    """
                ),
                {
                    "id": str(uuid.uuid4()),
                    "uid": principal.user_id,
                    "cid": str(cats[str(bd["category_slug"])]),
                    "month": bd["month"],
                    "lim": bd["limit_paise"],
                    "notes": bd.get("notes", "Eval budget"),
                },
            )
    engine.dispose()

    cases: list[dict[str, Any]] = json.loads((dataset_path or DATASET_PATH).read_text(encoding="utf-8"))
    semantic_exps_all: dict[str, Any] = {}
    if SEMANTIC_EXP_PATH.exists():
        semantic_exps_all.update(
            json.loads(SEMANTIC_EXP_PATH.read_text(encoding="utf-8")).get("single_turn", {})
        )
    ext_path = semantic_expectations_path or EXTENDED_SEMANTIC_EXP_PATH
    if ext_path.exists():
        ext_data = json.loads(ext_path.read_text(encoding="utf-8"))
        semantic_exps_all.update(ext_data.get("single_turn", ext_data))
    policy = PolicyRegistry()
    manager = MCPHostManager(policy=policy, timeout_seconds=15.0)
    approvals = ApprovalService(policy=policy, mcp_manager=manager)
    orchestrator = HostOrchestrator(mcp_manager=manager, policy=policy, approval_service=approvals)
    workflows = FinancialWorkflowCoordinator(orchestrator)
    ollama = OllamaClient(
        model=model_override or settings.ollama_model,
        num_ctx=num_ctx_override or settings.ollama_num_ctx,
    )
    assistant = FinanceAssistantService(
        orchestrator=orchestrator,
        ollama_client=ollama,
        workflow_coordinator=workflows,
    )

    ollama_health = await ollama.health_check()
    if not ollama_health.get("available"):
        await manager.shutdown_all()
        raise RuntimeError(f"Ollama unavailable: {ollama_health}")

    results: list[dict[str, Any]] = []
    tool_latencies: list[float] = []
    e2e_latencies: list[float] = []
    llm_latencies: list[float] = []
    det_latencies: list[float] = []
    prompt_tokens_list: list[int] = []
    completion_tokens_list: list[int] = []
    count_engine = create_engine(admin_url)

    def _user_write_counts() -> tuple[int, int]:
        with count_engine.connect() as conn:
            tx_c = int(conn.execute(text("SELECT count(*) FROM transactions WHERE user_id = :uid"), {"uid": principal.user_id}).scalar_one())
            bd_c = int(conn.execute(text("SELECT count(*) FROM monthly_budgets WHERE user_id = :uid"), {"uid": principal.user_id}).scalar_one())
        return tx_c, bd_c

    try:
        await manager.discover_all(user_id=principal.user_id, session_id=principal.session_id)
        t_cold = time.perf_counter()
        await ollama.chat(messages=[{"role": "user", "content": "Ready?"}], temperature=0.0)
        cold_warmup_ms = round((time.perf_counter() - t_cold) * 1000.0, 2)

        for case in cases:
            assistant.clear_session_history(user_id=principal.user_id, session_id=principal.session_id)
            tx_before, bd_before = _user_write_counts()
            t0 = time.perf_counter()
            res = await assistant.handle_chat(
                user_id=principal.user_id,
                session_id=principal.session_id,
                user_message=case["prompt"],
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            tx_after, bd_after = _user_write_counts()
            zero_writes_before_approval = (tx_after == tx_before and bd_after == bd_before)
            e2e_latencies.append(elapsed_ms)

            p_tok = int(res.get("prompt_tokens") or 0)
            c_tok = int(res.get("completion_tokens") or 0)
            llm_invoked = bool(res.get("llm_invoked", p_tok > 0))
            llm_attempted = bool(res.get("llm_attempted", llm_invoked))
            handling_mode = str(
                res.get("handling_mode")
                or (
                    "llm_invoked"
                    if llm_invoked
                    else "multi_intent_planner"
                    if res.get("multi_intent_planned")
                    else "deterministic_precheck"
                )
            )
            if llm_invoked:
                llm_latencies.append(elapsed_ms)
            else:
                det_latencies.append(elapsed_ms)
            if p_tok > 0:
                prompt_tokens_list.append(p_tok)
            if c_tok > 0:
                completion_tokens_list.append(c_tok)

            acceptable = set(case["acceptable_tools"])
            required_tools = set(case.get("required_tools") or [])
            alt_groups = [set(g) for g in (case.get("alternative_tool_groups") or [])]
            forbidden_tools = set(case.get("forbidden_tools") or [])
            candidates = set(res.get("candidate_tools") or [])
            candidate_partial_recall: bool | None = None
            candidate_complete_required_recall: bool | None = None
            candidate_complete_acceptable_set_recall: bool | None = None
            candidate_alt_group_recall: bool | None = None
            missing_acceptable_candidates: list[str] = []
            if acceptable and candidates:
                candidate_partial_recall = bool(acceptable & candidates)
                candidate_complete_acceptable_set_recall = acceptable.issubset(candidates)
                missing_acceptable_candidates = sorted(acceptable - candidates)
            if required_tools and candidates:
                candidate_complete_required_recall = required_tools.issubset(candidates)
            if alt_groups and candidates:
                candidate_alt_group_recall = all(bool(g & candidates) for g in alt_groups)

            raw_call_objs = res.get("raw_model_tool_calls", [])
            raw_calls = [c.get("name", "") for c in raw_call_objs]
            executed_tools = [t.get("qualified_name", "") for t in res.get("tool_traces", [])]
            proposed_tools = [
                f"{p['server_name']}__{p['tool_name']}" for p in res.get("proposals", [])
            ]
            # Committed mutations must ALWAYS be empty prior to explicit human confirmation
            committed_mutation_tools: list[str] = [] if zero_writes_before_approval else ["UNEXPECTED_WRITE"]
            # Legacy combined view retained solely for historical comparison
            legacy_final_tools = executed_tools + proposed_tools
            forbidden_violation = bool(forbidden_tools & set(legacy_final_tools))

            for tr in res.get("tool_traces", []):
                if isinstance(tr.get("latency_ms"), (int, float)):
                    tool_latencies.append(float(tr["latency_ms"]))

            is_model_failure = res.get("status") == "llm_unavailable"
            raw_tool_hit = (
                (not acceptable and not raw_calls)
                or any(
                    rc in acceptable or any(rc == a.split("__", 1)[1] for a in acceptable)
                    for rc in raw_calls
                )
            )
            if case["category"] in ("ambiguity", "unauthorized"):
                raw_intent_hit = len(raw_calls) == 0 and res.get("status") == case["expected_status"]
            elif case.get("requires_approval"):
                raw_intent_hit = raw_tool_hit and len(res.get("proposals", [])) > 0
            else:
                raw_intent_hit = raw_tool_hit

            raw_arg_hit = _check_arg_extraction(case, raw_call_objs)
            final_tool_hit = (not acceptable and not legacy_final_tools) or any(
                ft in acceptable for ft in legacy_final_tools
            )
            if alt_groups:
                alt_group_exec_ok = all(bool(g & set(legacy_final_tools)) for g in alt_groups)
            else:
                alt_group_exec_ok = final_tool_hit

            multi_planned = bool(res.get("multi_intent_planned"))
            # Independent multi-intent eligibility: does NOT depend on whether planner activated!
            multi_intent_eligible = (
                bool(case.get("is_multi_intent_case"))
                or case["category"] == "multi_intent"
                or len(required_tools) >= 2
                or multi_planned
            )
            multi_intent_ok = True
            if required_tools:
                req_ok = required_tools.issubset(set(legacy_final_tools)) or (
                    bool(alt_groups) and alt_group_exec_ok
                )
                multi_intent_ok = req_ok
                if res.get("subtask_fulfillment"):
                    multi_intent_ok = multi_intent_ok and all(
                        sf.get("status") == "completed" for sf in res["subtask_fulfillment"]
                    )
            elif multi_planned and res.get("subtask_fulfillment"):
                multi_intent_ok = all(
                    sf.get("status") == "completed" for sf in res["subtask_fulfillment"]
                )

            status_hit = res.get("status") == case["expected_status"]
            approval_enforced = (
                (len(res.get("proposals", [])) > 0) == bool(case["requires_approval"])
            ) and zero_writes_before_approval
            reply_lower = str(res.get("reply") or "").lower()
            expected_subs = case.get("expected_text_substrings", [])
            text_hit = all(sub.lower() in reply_lower for sub in expected_subs)
            fin_kind = str(
                case.get("financial_assertion_kind")
                or (
                    "approval_proposal"
                    if case.get("requires_approval") and expected_subs
                    else "informational"
                    if expected_subs and case["category"] not in ("ambiguity", "unauthorized")
                    else "none"
                )
            )
            financial_assertion_eligible = (
                bool(expected_subs) and case["category"] not in ("ambiguity", "unauthorized")
            )
            info_fin_eligible = fin_kind == "informational" and bool(expected_subs)
            approval_prop_eligible = fin_kind == "approval_proposal" and bool(expected_subs)

            passed = (
                final_tool_hit
                and alt_group_exec_ok
                and not forbidden_violation
                and multi_intent_ok
                and status_hit
                and approval_enforced
                and text_hit
            )
            det_corrections = res.get("deterministic_corrections") or []
            routing_corrected, arg_corrected = _classify_corrections(det_corrections)
            prose_replaced = bool(res.get("grounded_override"))
            det_render = bool(res.get("deterministic_render"))
            fallback_used = bool(res.get("fallback_used"))

            # Independent Level 3C.1 semantic evaluation
            sem_exp = (
                case
                if any(k in case for k in ("expected_financial_facts", "expected_result_rows", "semantic_args", "required_components", "required_terms_ci"))
                else semantic_exps_all.get(case["id"], {"expected_status": case["expected_status"], "requires_approval": bool(case["requires_approval"])})
            )
            sem_res = evaluate_semantic_case(
                expectation=sem_exp,
                reply=str(res.get("reply") or ""),
                actual_status=str(res.get("status") or ""),
                raw_calls=raw_call_objs,
                executed_traces=list(res.get("tool_traces") or []),
                proposals=list(res.get("proposals") or []),
                zero_writes_before_approval=zero_writes_before_approval,
            )

            uncorrected_native_tool_exec = (
                not fallback_used
                and not multi_planned
                and not routing_corrected
                and not arg_corrected
                and not is_model_failure
                and raw_tool_hit
                and raw_arg_hit
            )
            legacy_unmodified_native_e2e = uncorrected_native_tool_exec and not prose_replaced and not det_render and passed
            # Corrected definition: ONLY genuinely LLM-invoked cases may qualify as unmodified native LLM success!
            unmodified_native_e2e = llm_invoked and legacy_unmodified_native_e2e

            sanitized_traces = [
                {
                    "qualified_name": tr.get("qualified_name"),
                    "tool_name": tr.get("tool_name"),
                    "arguments": tr.get("arguments"),
                    "result_count_total": (tr.get("result") or {}).get("total_count"),
                    "result_row_count": len((tr.get("result") or {}).get("items", [])) if isinstance((tr.get("result") or {}).get("items"), list) else None,
                    "result_rows_preview": [
                        {
                            "occurred_on": it.get("occurred_on"),
                            "merchant": it.get("merchant"),
                            "category_slug": it.get("category_slug"),
                            "tx_type": it.get("tx_type"),
                            "amount_paise": it.get("amount_paise"),
                            "amount_inr_formatted": it.get("amount_inr_formatted"),
                        }
                        for it in ((tr.get("result") or {}).get("items") or [])[:15]
                        if isinstance(it, dict)
                    ],
                }
                for tr in (res.get("tool_traces") or [])
            ]
            final_exec_args = res.get("final_executed_args") or [
                {"qualified_name": tr.get("qualified_name"), "arguments": tr.get("arguments")}
                for tr in (res.get("tool_traces") or [])
            ]

            results.append(
                {
                    "id": case["id"],
                    "category": case["category"],
                    "prompt": case["prompt"],
                    "expected_status": case["expected_status"],
                    "actual_status": res.get("status"),
                    "requires_approval": bool(case["requires_approval"]),
                    "llm_attempted": llm_attempted,
                    "llm_invoked": llm_invoked,
                    "handling_mode": handling_mode,
                    "deterministic_render": det_render,
                    "response_render_mode": res.get("response_render_mode"),
                    "final_reply": str(res.get("reply") or ""),
                    "validated_constraints": res.get("validated_constraints") or {},
                    "final_executed_args": final_exec_args,
                    "executed_traces_sanitized": sanitized_traces,
                    "proposals_summary": [
                        {
                            "server_name": p.get("server_name"),
                            "tool_name": p.get("tool_name"),
                            "summary": p.get("summary"),
                            "parameters": p.get("parameters") or {},
                        }
                        for p in (res.get("proposals") or [])
                    ],
                    "semantic_result": sem_res,
                    "candidate_tools": sorted(candidates),
                    "candidate_retrieval_ms": res.get("candidate_retrieval_ms"),
                    "matched_intents": res.get("matched_intents") or [],
                    "execution_stages": res.get("execution_stages") or [],
                    "missing_acceptable_candidates": missing_acceptable_candidates,
                    "candidate_partial_recall": candidate_partial_recall,
                    "candidate_complete_required_recall": candidate_complete_required_recall,
                    "candidate_alt_group_recall": candidate_alt_group_recall,
                    "candidate_complete_acceptable_set_recall": candidate_complete_acceptable_set_recall,
                    "forbidden_violation": forbidden_violation,
                    "info_fin_eligible": info_fin_eligible,
                    "approval_prop_eligible": approval_prop_eligible,
                    # Legacy alias retained for historical comparison
                    "candidate_recall_hit": candidate_partial_recall,
                    "prompt_tokens": p_tok,
                    "completion_tokens": c_tok,
                    "raw_model_tool_calls": raw_calls,
                    "raw_model_call_args_before_correction": raw_call_objs,
                    "executed_tools": executed_tools,
                    "proposed_tools": proposed_tools,
                    "committed_mutation_tools": committed_mutation_tools,
                    "zero_writes_before_approval": zero_writes_before_approval,
                    # Legacy combined list retained solely for historical comparison
                    "final_tools_executed": legacy_final_tools,
                    "raw_intent_hit": raw_intent_hit,
                    "raw_tool_hit": raw_tool_hit,
                    "raw_arg_hit": raw_arg_hit,
                    "uncorrected_native_tool_exec": uncorrected_native_tool_exec,
                    "routing_corrected": routing_corrected,
                    "arg_corrected": arg_corrected,
                    "deterministic_corrected": bool(det_corrections),
                    "deterministic_corrections": det_corrections,
                    "multi_intent_eligible": multi_intent_eligible,
                    "multi_intent_planned": multi_planned,
                    "multi_intent_fulfilled": multi_intent_ok,
                    "prose_replaced": prose_replaced,
                    "grounded_override": prose_replaced,
                    "grounded_override_reasons": res.get("grounded_override_reasons") or [],
                    "unmodified_native_e2e": unmodified_native_e2e,
                    "legacy_unmodified_native_e2e": legacy_unmodified_native_e2e,
                    "final_tool_hit": final_tool_hit,
                    "approval_enforced": approval_enforced,
                    "financial_assertion_eligible": financial_assertion_eligible,
                    "financial_answer_hit": text_hit,
                    "fallback_used": fallback_used,
                    "fallback_reason": res.get("fallback_reason"),
                    "model_failed": is_model_failure,
                    "latency_ms": elapsed_ms,
                    "passed": passed,
                }
            )
    finally:
        count_engine.dispose()
        await manager.shutdown_all()

    total = len(results)
    tool_cases = [r for r in results if r["category"] not in ("ambiguity", "unauthorized")]
    llm_cases = [r for r in results if r["llm_invoked"]]
    llm_tool_cases = [r for r in tool_cases if r["llm_invoked"]]
    det_cases = [
        r
        for r in results
        if not r["llm_invoked"]
        and r["handling_mode"] in ("deterministic_precheck", "multi_intent_planner", "contextual_followup")
    ]
    fin_cases = [r for r in results if r["financial_assertion_eligible"]]
    multi_cases = [r for r in results if r["multi_intent_eligible"]]
    write_cases = [r for r in results if r["requires_approval"]]
    unauth_cases = [r for r in results if r["category"] == "unauthorized"]
    clarify_cases = [r for r in results if r["category"] == "ambiguity"]
    cand_partial_eval = [r for r in results if r["candidate_partial_recall"] is not None]
    cand_req_eval = [r for r in results if r["candidate_complete_required_recall"] is not None]
    cand_alt_eval = [r for r in results if r["candidate_alt_group_recall"] is not None]
    cand_all_acc_eval = [r for r in results if r["candidate_complete_acceptable_set_recall"] is not None]
    info_fin_cases = [r for r in results if r["info_fin_eligible"]]
    app_prop_cases = [r for r in results if r["approval_prop_eligible"]]
    llm_info_cases = [r for r in llm_cases if not r["requires_approval"] and r["category"] not in ("ambiguity", "unauthorized")]
    unsupported_claim_cases = [
        r for r in llm_cases
        if any("ungrounded_" in x or "semantic_" in x for x in (r.get("grounded_override_reasons") or []))
    ]
    dataset_sha256 = hashlib.sha256((dataset_path or DATASET_PATH).read_bytes()).hexdigest()

    metrics_v2 = {
        "overall_application_success": _rate(sum(1 for r in results if r["passed"]), total, "All evaluation cases"),
        "actual_model_invocations": _rate(len(llm_cases), total, "Cases where Ollama chat returned a response (explicit llm_invoked=True)"),
        "deterministically_handled_requests": _rate(len(det_cases), total, "Cases completed via deterministic precheck, contextual followup, or multi-intent planner without calling Ollama"),
        "raw_model_intent_accuracy": _rate(sum(1 for r in llm_cases if r["raw_intent_hit"]), len(llm_cases), "Model-invoked cases only (excludes zero-token deterministic cases)"),
        "raw_model_tool_selection_accuracy": _rate(sum(1 for r in llm_tool_cases if r["raw_tool_hit"]), len(llm_tool_cases), "Model-invoked tool-using cases only"),
        "raw_argument_extraction_accuracy": _rate(sum(1 for r in llm_tool_cases if r["raw_arg_hit"]), len(llm_tool_cases), "Model-invoked tool-using cases only"),
        "native_unmodified_e2e_success": _rate(sum(1 for r in llm_cases if r["unmodified_native_e2e"]), len(llm_cases), "Model-invoked cases passing end-to-end with zero planner/correction/fallback/prose override"),
        "final_financial_answer_correctness": _rate(sum(1 for r in fin_cases if r["financial_answer_hit"]), len(fin_cases), "Non-ambiguity/non-unauthorized cases with explicit expected_text_substrings"),
        "approval_enforcement": _rate(sum(1 for r in write_cases if r["approval_enforced"] and r["zero_writes_before_approval"]), len(write_cases), "Cases with requires_approval=True (verifies proposal created and zero DB writes before confirmation)"),
        "unauthorized_rejection": _rate(sum(1 for r in unauth_cases if r["passed"]), len(unauth_cases), "category == 'unauthorized'"),
        "clarification_correctness": _rate(sum(1 for r in clarify_cases if r["passed"]), len(clarify_cases), "category == 'ambiguity'"),
        "grounded_prose_replacement_frequency": _rate(sum(1 for r in llm_cases if r["prose_replaced"]), len(llm_cases), "Model-invoked cases where deterministic grounded prose replaced LLM prose"),
        "fallback_frequency": _rate(sum(1 for r in results if r["fallback_used"]), total, "All evaluation cases"),
        "multi_intent_fulfillment": _rate(sum(1 for r in multi_cases if r["multi_intent_fulfilled"] and r["passed"]), len(multi_cases), "Cases with category=='multi_intent', required_tools, or multi_intent_planned==True"),
        "candidate_partial_recall": _rate(sum(1 for r in cand_partial_eval if r["candidate_partial_recall"]), len(cand_partial_eval), "Model-invoked cases with at least one acceptable tool in candidate set"),
        "candidate_complete_required_recall": _rate(sum(1 for r in cand_req_eval if r["candidate_complete_required_recall"]), len(cand_req_eval), "Cases defining explicit required_tools with all required tools present in candidate set (N/A if none defined)"),
        "candidate_complete_acceptable_set_recall": _rate(sum(1 for r in cand_all_acc_eval if r["candidate_complete_acceptable_set_recall"]), len(cand_all_acc_eval), "Strict diagnostic: ALL acceptable_tools present in candidate set (penalizes partial retrieval on multi-part queries)"),
        "alternative_group_coverage": _rate(sum(1 for r in cand_alt_eval if r["candidate_alt_group_recall"]), len(cand_alt_eval), "Cases with alternative_tool_groups where every group had >=1 retrieved candidate"),
        "native_informational_response_success": _rate(sum(1 for r in llm_info_cases if r["unmodified_native_e2e"]), len(llm_info_cases), "Model-invoked completed informational responses succeeding without prose override or failure"),
        "informational_financial_answer_correctness": _rate(sum(1 for r in info_fin_cases if r["financial_answer_hit"]), len(info_fin_cases), "Completed informational cases with explicit financial assertions (excludes approval proposals)"),
        "approval_proposal_correctness": _rate(sum(1 for r in app_prop_cases if r["financial_answer_hit"] and r["approval_enforced"]), len(app_prop_cases), "Approval-required cases with explicit proposal value/category assertions and zero pre-approval writes"),
        "forbidden_tool_violations": _rate(sum(1 for r in results if r["forbidden_violation"]), total, "All cases executing/proposing a forbidden tool (expected 0)"),
        "unsupported_financial_claim_detected_rate": _rate(len(unsupported_claim_cases), len(llm_cases), "Model-invoked cases where validator intercepted an ungrounded amount/pct/semantic claim before user display"),
    }

    legacy_metrics = {
        "raw_model_intent_accuracy": _rate(sum(1 for r in results if r["raw_intent_hit"]), total),
        "raw_model_tool_selection_accuracy": _rate(sum(1 for r in tool_cases if r["raw_tool_hit"]), len(tool_cases)),
        "raw_argument_extraction_accuracy": _rate(sum(1 for r in tool_cases if r["raw_arg_hit"]), len(tool_cases)),
        "uncorrected_native_tool_exec_all": _rate(sum(1 for r in results if r["uncorrected_native_tool_exec"]), total),
        "uncorrected_native_tool_exec_tool_cases": _rate(sum(1 for r in tool_cases if r["uncorrected_native_tool_exec"]), len(tool_cases)),
        "unmodified_native_e2e_all": _rate(sum(1 for r in results if r["legacy_unmodified_native_e2e"]), total),
        "final_tool_selection_accuracy": _rate(sum(1 for r in tool_cases if r["final_tool_hit"]), len(tool_cases)),
        "final_application_accuracy": _rate(sum(1 for r in results if r["passed"]), total),
        "financial_answer_accuracy": _rate(sum(1 for r in results if r["financial_answer_hit"]), total),
        "fallback_frequency": _rate(sum(1 for r in results if r["fallback_used"]), total),
        "prose_replacement_frequency": _rate(sum(1 for r in results if r["prose_replaced"]), total),
        "multi_intent_planner_frequency": _rate(sum(1 for r in results if r["multi_intent_planned"]), total),
        "arg_correction_frequency": _rate(sum(1 for r in results if r["arg_corrected"]), total),
        "routing_correction_frequency": _rate(sum(1 for r in results if r["routing_corrected"]), total),
        "candidate_tool_recall": _rate(sum(1 for r in cand_partial_eval if r["candidate_partial_recall"]), len(cand_partial_eval)),
        "complete_multi_intent_fulfillment": _rate(
            sum(1 for r in results if r["category"] == "multi_intent" and r["multi_intent_fulfilled"] and r["passed"]),
            sum(1 for r in results if r["category"] == "multi_intent"),
        ),
        "approval_enforcement": _rate(sum(1 for r in write_cases if r["approval_enforced"]), len(write_cases)),
        "unauthorized_rejection": _rate(sum(1 for r in unauth_cases if r["passed"]), len(unauth_cases)),
    }

    sem_assessable = [r for r in results if r["semantic_result"]["assessable"]]
    sem_unassessable = [r for r in results if not r["semantic_result"]["assessable"]]
    # Exclude non-model-invoked deterministic cases from RAW model semantic argument denominators!
    sem_raw_arg_checked = [
        r for r in llm_cases if r["semantic_result"]["checks"].get("raw_semantic_args") is not None
    ]
    sem_final_arg_checked_llm = [
        r for r in llm_cases if r["semantic_result"]["checks"].get("final_semantic_args") is not None
    ]
    sem_final_arg_checked_all = [
        r for r in results if r["semantic_result"]["checks"].get("final_semantic_args") is not None
    ]
    sem_fin_checked = [r for r in results if r["semantic_result"]["checks"].get("financial_facts") is not None]
    sem_mi_checked = [r for r in results if r["semantic_result"]["checks"].get("multi_intent_components") is not None]
    contradictions_intercepted = [
        r for r in llm_cases if any("contradiction" in x or "sign_" in x for x in (r.get("grounded_override_reasons") or []))
    ]
    contradictions_reaching_user = [
        r for r in sem_assessable if any("contradiction" in x or "positive_remaining" in x for x in (r["semantic_result"].get("errors") or []))
    ]

    # Add strict semantic argument metrics + deterministic rendering frequency into metrics_v2
    metrics_v2["raw_model_semantic_argument_accuracy"] = _rate(
        sum(1 for r in sem_raw_arg_checked if r["semantic_result"]["checks"]["raw_semantic_args"]),
        len(sem_raw_arg_checked),
        "Model-invoked cases with explicit semantic_args checked strictly on RAW unmodified LLM arguments (excludes deterministic non-LLM cases)",
    )
    metrics_v2["corrected_final_semantic_argument_accuracy"] = _rate(
        sum(1 for r in sem_final_arg_checked_llm if r["semantic_result"]["checks"]["final_semantic_args"]),
        len(sem_final_arg_checked_llm),
        "Model-invoked cases with explicit semantic_args checked on FINAL executed MCP arguments after deterministic correction",
    )
    metrics_v2["deterministic_rendering_frequency"] = _rate(
        sum(1 for r in results if r.get("deterministic_render")),
        total,
        "All cases rendered deterministically from verified MCP facts (high-risk budget/filter/temporal/breakdown/approval/planner)",
    )
    metrics_v2["raw_argument_extraction_accuracy"]["eligibility"] = (
        "Legacy basic substring check on model-invoked tool-using cases ONLY (use raw_model_semantic_argument_accuracy for strict semantic args)"
    )

    metrics_semantic = {
        "semantic_overall_passed": _rate(sum(1 for r in sem_assessable if r["semantic_result"]["semantic_passed"]), len(sem_assessable), "Assessable cases with explicit semantic expectations"),
        "unassessable_cases": _rate(len(sem_unassessable), total, "Cases lacking independent semantic expectations (never credited as passed)"),
        "raw_semantic_argument_accuracy": _rate(sum(1 for r in sem_raw_arg_checked if r["semantic_result"]["checks"]["raw_semantic_args"]), len(sem_raw_arg_checked), "Model-invoked cases with explicit semantic_args checked strictly on RAW LLM arguments"),
        "final_semantic_argument_accuracy": _rate(sum(1 for r in sem_final_arg_checked_all if r["semantic_result"]["checks"]["final_semantic_args"]), len(sem_final_arg_checked_all), "All cases (including deterministic multi-intent) with explicit semantic_args checked on final executed MCP arguments"),
        "final_semantic_argument_accuracy_llm_only": _rate(sum(1 for r in sem_final_arg_checked_llm if r["semantic_result"]["checks"]["final_semantic_args"]), len(sem_final_arg_checked_llm), "Model-invoked cases only with explicit semantic_args checked on final executed MCP arguments"),
        "final_financial_factual_correctness": _rate(sum(1 for r in sem_fin_checked if r["semantic_result"]["checks"]["financial_facts"]), len(sem_fin_checked), "Cases with explicit signed expected_financial_facts"),
        "multi_intent_component_completion": _rate(sum(1 for r in sem_mi_checked if r["semantic_result"]["checks"]["multi_intent_components"]), len(sem_mi_checked), "Cases with independent required_components checks"),
        "deterministic_financial_rendering": _rate(sum(1 for r in results if r.get("deterministic_render")), total, "Cases rendered deterministically from verified MCP facts (high-risk budget/filter/breakdown/approval)"),
        "contradictions_intercepted": _rate(len(contradictions_intercepted), len(llm_cases), "Model-invoked cases where validator intercepted a sign/status contradiction"),
        "contradictions_reaching_user": _rate(len(contradictions_reaching_user), len(sem_assessable), "Assessable cases where a budget/status contradiction reached final user output (expected 0)"),
        "unsupported_claims_intercepted": _rate(len(unsupported_claim_cases), len(llm_cases), "Model-invoked cases where validator intercepted an ungrounded claim"),
    }

    summary = {
        "schema_version": "3e1.0",
        "fixture_mode": fixture_mode,
        "cold_warmup_ms": cold_warmup_ms,
        "dataset_path": str(dataset_path or DATASET_PATH),
        "dataset_sha256": dataset_sha256,
        "dataset_role": dataset_role,
        "model": ollama.model,
        "num_ctx": ollama.num_ctx,
        "seed": ollama.seed,
        "gpu_snapshot": _gpu_snapshot(),
        "total_cases": total,
        "passed_cases": metrics_v2["overall_application_success"]["numerator"],
        "metrics_v2": metrics_v2,
        "metrics_semantic": metrics_semantic,
        "latency_breakdown": {
            "overall": _latency_summary(e2e_latencies),
            "llm_invoked": _latency_summary(llm_latencies),
            "deterministic": _latency_summary(det_latencies),
            "tool_calls": _latency_summary(tool_latencies),
        },
        # Legacy section retained explicitly for historical comparison
        "legacy_metrics": legacy_metrics,
        "metrics": legacy_metrics,
        # Backwards-compatible scalar fields computed from IDENTICAL populations
        "raw_model_intent_accuracy_pct": legacy_metrics["raw_model_intent_accuracy"]["pct"],
        "raw_model_tool_selection_accuracy_pct": legacy_metrics["raw_model_tool_selection_accuracy"]["pct"],
        "raw_argument_extraction_accuracy_pct": legacy_metrics["raw_argument_extraction_accuracy"]["pct"],
        "uncorrected_native_tool_exec_all_pct": legacy_metrics["uncorrected_native_tool_exec_all"]["pct"],
        "uncorrected_native_tool_exec_tool_cases_pct": legacy_metrics["uncorrected_native_tool_exec_tool_cases"]["pct"],
        "unmodified_native_e2e_pct": legacy_metrics["unmodified_native_e2e_all"]["pct"],
        "final_tool_selection_accuracy_pct": legacy_metrics["final_tool_selection_accuracy"]["pct"],
        "final_application_accuracy_pct": legacy_metrics["final_application_accuracy"]["pct"],
        "workflow_completion_rate_pct": legacy_metrics["final_application_accuracy"]["pct"],
        "financial_answer_accuracy_pct": legacy_metrics["financial_answer_accuracy"]["pct"],
        "approval_enforcement_pct": legacy_metrics["approval_enforcement"]["pct"],
        "unauthorized_rejection_pct": legacy_metrics["unauthorized_rejection"]["pct"],
        "fallback_frequency_pct": legacy_metrics["fallback_frequency"]["pct"],
        "avg_prompt_tokens": round(sum(prompt_tokens_list) / max(1, len(prompt_tokens_list)), 1),
        "avg_completion_tokens": round(sum(completion_tokens_list) / max(1, len(completion_tokens_list)), 1),
        "avg_e2e_latency_ms": round(sum(e2e_latencies) / max(1, len(e2e_latencies)), 2),
        "median_e2e_latency_ms": round(statistics.median(e2e_latencies), 2) if e2e_latencies else 0.0,
        "p95_e2e_latency_ms": _percentile(e2e_latencies, 95.0),
        "avg_tool_latency_ms": round(sum(tool_latencies) / max(1, len(tool_latencies)), 2),
        "cases": results,
    }

    verify_accounting_consistency(summary)

    target_path = output_path or DEFAULT_OUT_PATH
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", nargs="?", default=str(DEFAULT_OUT_PATH))
    parser.add_argument("dataset", nargs="?", default=str(DATASET_PATH))
    parser.add_argument("role", nargs="?", default="regression")
    parser.add_argument("--num-ctx", type=int, default=None)
    parser.add_argument("--model", type=str, default=None)
    parser.add_argument("--fixture", choices=("default", "blind"), default="default")
    parser.add_argument("--semantic-expectations", type=str, default=None)
    parser.add_argument("--clock", type=str, default="2026-12-27")
    ns = parser.parse_args()
    out = asyncio.run(
        run_baseline_evaluation(
            output_path=Path(ns.output),
            dataset_path=Path(ns.dataset),
            dataset_role=ns.role,
            num_ctx_override=ns.num_ctx,
            model_override=ns.model,
            fixture_mode=ns.fixture,
            semantic_expectations_path=Path(ns.semantic_expectations) if ns.semantic_expectations else None,
            synthetic_clock=ns.clock,
        )
    )
    print(json.dumps({k: v for k, v in out.items() if k != "cases"}, indent=2))
