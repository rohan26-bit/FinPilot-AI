"""Generate authoritative evaluation summary JSON and Markdown tables strictly from verified
evaluation JSON artifacts (never hardcoded numbers).

Excludes non-model-invoked deterministic cases from all raw model denominators and separates
strict RAW semantic arguments from corrected FINAL semantic arguments.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
VERIF = ROOT / "docs" / "verification"


def _fmt_rate(num: int, den: int) -> str:
    if den == 0:
        return "N/A (0/0)"
    return f"{num}/{den} ({100.0 * num / den:.2f}%)"


def _extract_suite_metrics(data: dict[str, Any], label: str) -> dict[str, Any]:
    cases = data["cases"]
    total = len(cases)
    tool_cases = [c for c in cases if c["category"] not in ("ambiguity", "unauthorized")]
    llm_cases = [c for c in cases if c.get("llm_invoked")]
    llm_tool_cases = [c for c in tool_cases if c.get("llm_invoked")]
    sem_assessable = [c for c in cases if (c.get("semantic_result") or {}).get("assessable")]
    sem_raw_llm = [
        c for c in llm_cases
        if ((c.get("semantic_result") or {}).get("checks") or {}).get("raw_semantic_args") is not None
    ]
    sem_fin_llm = [
        c for c in llm_cases
        if ((c.get("semantic_result") or {}).get("checks") or {}).get("final_semantic_args") is not None
    ]
    write_cases = [c for c in cases if c.get("requires_approval")]
    unauth_cases = [c for c in cases if c.get("category") == "unauthorized"]
    llm_lats = [float(c["latency_ms"]) for c in llm_cases if isinstance(c.get("latency_ms"), (int, float))]
    llm_lats_sorted = sorted(llm_lats)

    def _p95(vals: list[float]) -> float | None:
        if not vals:
            return None
        idx = (len(vals) - 1) * 0.95
        lo = int(idx)
        hi = min(lo + 1, len(vals) - 1)
        return round(vals[lo] + (vals[hi] - vals[lo]) * (idx - lo), 2)

    return {
        "label": label,
        "dataset_sha256": data.get("dataset_sha256"),
        "model": data.get("model"),
        "num_ctx": data.get("num_ctx"),
        "seed": data.get("seed"),
        "total": total,
        "op_pass": sum(1 for c in cases if c.get("passed")),
        "sem_pass": sum(1 for c in sem_assessable if c["semantic_result"].get("semantic_passed")),
        "sem_den": len(sem_assessable),
        "llm_invoked": len(llm_cases),
        "llm_tool_invoked": len(llm_tool_cases),
        "raw_intent": sum(1 for c in llm_cases if c.get("raw_intent_hit")),
        "raw_tool": sum(1 for c in llm_tool_cases if c.get("raw_tool_hit")),
        "raw_basic_arg": sum(1 for c in llm_tool_cases if c.get("raw_arg_hit")),
        "raw_sem_arg": sum(1 for c in sem_raw_llm if c["semantic_result"]["checks"]["raw_semantic_args"]),
        "raw_sem_arg_den": len(sem_raw_llm),
        "final_sem_arg_llm": sum(1 for c in sem_fin_llm if c["semantic_result"]["checks"]["final_semantic_args"]),
        "final_sem_arg_llm_den": len(sem_fin_llm),
        "native_unmodified_e2e": sum(1 for c in llm_cases if c.get("unmodified_native_e2e")),
        "det_render": sum(1 for c in cases if c.get("deterministic_render")),
        "prose_replaced": sum(1 for c in llm_cases if c.get("prose_replaced")),
        "fallback": sum(1 for c in cases if c.get("fallback_used")),
        "approval_ok": sum(1 for c in write_cases if c.get("approval_enforced") and c.get("zero_writes_before_approval")),
        "approval_den": len(write_cases),
        "unauth_ok": sum(1 for c in unauth_cases if c.get("passed")),
        "unauth_den": len(unauth_cases),
        "llm_latency_mean_ms": round(sum(llm_lats) / len(llm_lats), 2) if llm_lats else None,
        "llm_latency_median_ms": round(statistics.median(llm_lats), 2) if llm_lats else None,
        "llm_latency_p95_ms": _p95(llm_lats_sorted),
    }


def build_tables(*, prefix: str = "level3e1", out_md: Path, out_json: Path) -> dict[str, Any]:
    suite_specs = [
        ("Original Regression (32)", VERIF / f"llm_{prefix}_orig32_results.json"),
        ("Development Set (40)", VERIF / f"llm_{prefix}_dev40_results.json"),
        ("Held-Out Set (32)", VERIF / f"llm_{prefix}_heldout32_results.json"),
        ("Blind-36 Post-Fix Regression", VERIF / f"llm_{prefix}_blind36_regression_results.json"),
    ]
    suites: list[dict[str, Any]] = []
    for label, p in suite_specs:
        if not p.exists():
            raise FileNotFoundError(f"Missing evaluation JSON: {p}")
        suites.append(_extract_suite_metrics(json.loads(p.read_text(encoding="utf-8")), label))

    blind_frozen_path = VERIF / "llm_level3c1_blind36_pass1_frozen.json"
    blind_frozen_summary: dict[str, Any] | None = None
    if blind_frozen_path.exists():
        bf = json.loads(blind_frozen_path.read_text(encoding="utf-8"))
        b_sem = (bf.get("metrics_semantic") or {}).get("semantic_overall_passed") or {}
        blind_frozen_summary = {
            "total": bf.get("total_cases"),
            "semantic_passed": b_sem.get("numerator"),
            "semantic_den": b_sem.get("denominator"),
            "semantic_pct": b_sem.get("pct"),
        }

    mt_path = VERIF / f"llm_{prefix}_multiturn_results.json"
    mt_summary: dict[str, Any] | None = None
    if mt_path.exists():
        mt = json.loads(mt_path.read_text(encoding="utf-8"))
        mt_summary = {
            "passed_sequences": mt.get("passed_sequences"),
            "total_sequences": mt.get("total_sequences"),
            "passed_turns": mt.get("passed_turns"),
            "total_turns": mt.get("total_turns"),
            "turn_accuracy_pct": mt.get("turn_accuracy_pct"),
        }

    pooled = {
        k: sum(int(s[k]) for s in suites)
        for k in (
            "total", "op_pass", "sem_pass", "sem_den", "llm_invoked", "llm_tool_invoked",
            "raw_intent", "raw_tool", "raw_basic_arg", "raw_sem_arg", "raw_sem_arg_den",
            "final_sem_arg_llm", "final_sem_arg_llm_den", "native_unmodified_e2e",
            "det_render", "prose_replaced", "fallback", "approval_ok", "approval_den",
            "unauth_ok", "unauth_den",
        )
    }

    report = {
        "prefix": prefix,
        "suites": suites,
        "pooled": pooled,
        "blind36_pass1_frozen": blind_frozen_summary,
        "multiturn": mt_summary,
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        f"# FinPilot AI Evaluation Accounting (`{prefix}`)",
        "",
        "Generated strictly from verified JSON outputs via `scripts/generate_eval_tables.py`.",
        "Non-model-invoked deterministic cases are excluded from every raw model denominator.",
        "",
        "| Suite | Operational | Final Semantic | LLM Invoked | Raw Intent | Raw Tool | Strict Raw Sem Args | Corrected Final Sem Args (LLM) | Native E2E | Det. Render | Prose Override | Fallback |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for s in suites:
        lines.append(
            f"| {s['label']} | {_fmt_rate(s['op_pass'], s['total'])} | {_fmt_rate(s['sem_pass'], s['sem_den'])} | "
            f"{_fmt_rate(s['llm_invoked'], s['total'])} | {_fmt_rate(s['raw_intent'], s['llm_invoked'])} | "
            f"{_fmt_rate(s['raw_tool'], s['llm_tool_invoked'])} | {_fmt_rate(s['raw_sem_arg'], s['raw_sem_arg_den'])} | "
            f"{_fmt_rate(s['final_sem_arg_llm'], s['final_sem_arg_llm_den'])} | {_fmt_rate(s['native_unmodified_e2e'], s['llm_invoked'])} | "
            f"{_fmt_rate(s['det_render'], s['total'])} | {_fmt_rate(s['prose_replaced'], s['llm_invoked'])} | {_fmt_rate(s['fallback'], s['total'])} |"
        )
    lines.append(
        f"| **Pooled Total (4 Suites)** | **{_fmt_rate(pooled['op_pass'], pooled['total'])}** | **{_fmt_rate(pooled['sem_pass'], pooled['sem_den'])}** | "
        f"**{_fmt_rate(pooled['llm_invoked'], pooled['total'])}** | **{_fmt_rate(pooled['raw_intent'], pooled['llm_invoked'])}** | "
        f"**{_fmt_rate(pooled['raw_tool'], pooled['llm_tool_invoked'])}** | **{_fmt_rate(pooled['raw_sem_arg'], pooled['raw_sem_arg_den'])}** | "
        f"**{_fmt_rate(pooled['final_sem_arg_llm'], pooled['final_sem_arg_llm_den'])}** | **{_fmt_rate(pooled['native_unmodified_e2e'], pooled['llm_invoked'])}** | "
        f"**{_fmt_rate(pooled['det_render'], pooled['total'])}** | **{_fmt_rate(pooled['prose_replaced'], pooled['llm_invoked'])}** | **{_fmt_rate(pooled['fallback'], pooled['total'])}** |"
    )
    lines.extend([
        "",
        "## Safety & Latency Summary",
        "",
        f"- **Approval enforcement**: {_fmt_rate(pooled['approval_ok'], pooled['approval_den'])}",
        f"- **Unauthorized rejection**: {_fmt_rate(pooled['unauth_ok'], pooled['unauth_den'])}",
    ])
    if blind_frozen_summary:
        lines.append(
            f"- **Historical Blind-36 first-pass (frozen untouched)**: "
            f"{blind_frozen_summary['semantic_passed']}/{blind_frozen_summary['semantic_den']} "
            f"({blind_frozen_summary['semantic_pct']}%)"
        )
    if mt_summary:
        lines.append(
            f"- **Multi-turn evaluation**: {mt_summary['passed_sequences']}/{mt_summary['total_sequences']} sequences "
            f"({mt_summary['passed_turns']}/{mt_summary['total_turns']} turns, {mt_summary['turn_accuracy_pct']}%)"
        )
    lines.append("")
    lines.append("| Suite | LLM Latency Mean (ms) | Median (ms) | P95 (ms) |")
    lines.append("| :--- | :---: | :---: | :---: |")
    for s in suites:
        lines.append(
            f"| {s['label']} | {s['llm_latency_mean_ms']} | {s['llm_latency_median_ms']} | {s['llm_latency_p95_ms']} |"
        )
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="level3e1")
    ap.add_argument("--out-md", default=str(VERIF / "level3e1_eval_tables.md"))
    ap.add_argument("--out-json", default=str(VERIF / "level3e1_eval_summary.json"))
    ns = ap.parse_args()
    rep = build_tables(prefix=ns.prefix, out_md=Path(ns.out_md), out_json=Path(ns.out_json))
    print(json.dumps(rep["pooled"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
