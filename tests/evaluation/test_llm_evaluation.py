"""Pytest wrapper for real local Ollama LLM evaluation (skipped if Ollama or Postgres unavailable)."""

from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest

from backend.app.config.settings import get_settings
from tests.evaluation.run_evaluation import run_baseline_evaluation

pytestmark = pytest.mark.evaluation


def _ollama_running() -> bool:
    url = get_settings().ollama_base_url.rstrip("/")
    try:
        r = httpx.get(f"{url}/api/tags", timeout=3.0)
        return r.status_code == 200
    except Exception:
        return False


@pytest.mark.asyncio
async def test_local_llm_32_case_evaluation(pg_test_env: dict[str, str], tmp_path: Path) -> None:
    if not _ollama_running():
        if os.environ.get("FINPILOT_STRICT_VERIFICATION") == "1":
            pytest.fail("FINPILOT_STRICT_VERIFICATION=1 and Ollama service is unreachable.")
        pytest.skip("Local Ollama service is not reachable on 127.0.0.1:11434.")

    out_path = tmp_path / "orig32_results.json"
    summary = await run_baseline_evaluation(
        db_url_override=pg_test_env["admin_url"],
        output_path=out_path,
        dataset_role="regression",
        synthetic_clock="2026-12-27",
    )
    assert summary["total_cases"] >= 30
    assert summary["approval_enforcement_pct"] == 100.0
    assert summary["unauthorized_rejection_pct"] == 100.0
    assert summary["workflow_completion_rate_pct"] >= 85.0
