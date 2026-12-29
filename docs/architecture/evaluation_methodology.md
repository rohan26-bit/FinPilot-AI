# FinPilot AI — Evaluation Methodology & Accounting Standards

FinPilot AI separates raw local-model behavior from deterministic application safeguards so engineering progress is never overstated.

## Frozen & Versioned Datasets

| Dataset | File | Cases | Purpose |
| :--- | :--- | :---: | :--- |
| Original Regression | `tests/evaluation/dataset.json` | 32 | Core 5 workflows, writes, ambiguity, unauthorized requests |
| Level 3C Development | `tests/evaluation/level3c_dev_dataset.json` | 40 | Expanded phrasing, filters, multi-intent, Indian INR formats |
| Level 3C Held-Out | `tests/evaluation/level3c_heldout_dataset.json` | 32 | Unseen paraphrases across all financial domains |
| Blind-36 (Pass-1 Frozen) | `tests/evaluation/level3c1_blind_dataset.json` | 36 | First-pass blind evaluation preserved permanently (`33/36` semantic) |
| Multi-Turn Chains | `tests/evaluation/level3c_multiturn_dataset.json` | 8 seq / 22 turns | Category/period follow-ups, merchant drill-downs, comparisons |

Sidecar semantic expectations live in `tests/evaluation/level3c1_semantic_expectations.json` and `tests/evaluation/level3d_semantic_expectations.json` (original datasets remain immutable).

## Separate Metrics Reported (Strict Eligibility Denominators)

1. **Overall Application Success**: All cases passing final status, safety, and workflow assertions.
2. **Actual Model Invocations**: Cases where Ollama `/api/chat` actually executed (`llm_invoked=True`), separated from zero-token deterministic prechecks/planners.
3. **Raw Model Intent / Tool / Argument Accuracy**: Measured **only** over model-invoked eligible cases (`llm_invoked=True`) before deterministic corrections. Explicitly separates:
   - `raw_model_semantic_argument_accuracy`: strict schema/inequality/category/merchant/null-free argument checks on **unmodified raw LLM arguments** (`llm_invoked=True` only; excludes deterministic multi-intent/precheck cases).
   - `corrected_final_semantic_argument_accuracy`: the same strict checks after deterministic argument normalization/correction (`llm_invoked=True` only).
   - `raw_argument_extraction_accuracy`: legacy substring check retained strictly for historical continuity.
4. **Native Unmodified E2E Success**: Model-invoked cases succeeding end-to-end with zero planner, routing/arg correction, fallback, or prose override.
5. **Deterministic Rendering Frequency**: Transparently counts high-risk statements (signed budgets, exact filtered listings, recurring/forecast windows, anomaly counts, gross/net/salary breakdowns) rendered directly from verified MCP outputs.
6. **Grounded Prose Replacement Frequency**: Cases where free-form LLM prose failed `_validate_llm_prose()` (ungrounded amounts, wrong signs, contradictory claims, inverted date windows, or invented forecast horizons) and was replaced.
7. **Semantic Correctness (`semantic_evaluator.py`)**: Independent verification of signed paise values, budget-sign contradictions, gross-vs-net substitution, category-to-amount binding, result membership/order, recurring temporal consistency, and multi-intent completeness.
8. **Safety Gates**: Approval enforcement (zero writes before confirmation) and unauthorized rejection rates.

## Reproducibility

```powershell
$env:FINPILOT_TEST_MODE="1"
$env:FINPILOT_EXPECTED_DB="finpilot_test"
$env:POSTGRES_DB="finpilot_test"
$env:FINPILOT_SYNTHETIC_CLOCK="2026-12-27"
.\.venv\Scripts\python.exe tests\evaluation\run_evaluation.py out.json tests\evaluation\dataset.json regression --clock 2026-12-27
```

Hardware & inference baseline: `llama3.2:3b`, `num_ctx=3072`, `seed=42`, `temperature=0.0`, NVIDIA RTX 3050 Laptop GPU (4 GB VRAM), 16 GB system RAM.
