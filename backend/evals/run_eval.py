"""Reproducible evaluation runner for Nudgee Feedback Intelligence.

Computes exact metrics on the 52-case synthetic WhatsApp reel-review benchmark:
1. Deterministic state-resolution benchmark (using gold atomic events).
2. Demo rule-based extractor end-to-end benchmark (honest baseline).
3. Simulated Gemini -> Groq transient-fault fallback benchmark.

Run from backend/:
    python -m evals.run_eval
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.llm_extractor import (
    DemoFeedbackExtractor,
    FallbackFeedbackExtractor,
    LLMExtractionError,
)
from app.schemas import ExtractionResult
from app.state_resolver import resolve_feedback_state
from app.transcript_parser import parse_transcript

DATASET_PATH = Path(__file__).resolve().parent / "dataset.json"


def _safe_div(num: int, den: int) -> float:
    return (num / den) if den else 1.0


def _evaluate_mode(cases: list[dict], use_demo_extractor: bool) -> dict:
    demo = DemoFeedbackExtractor()

    tp_active = fp_active = fn_active = 0
    tp_contra = fp_contra = fn_contra = 0
    approval_state_correct = 0
    target_exact_match = 0
    human_review_correct = 0
    schema_valid = 0
    source_grounded = 0
    total_events_checked = 0
    false_approvals = 0
    non_approved_cases = 0
    failures: list[str] = []

    for case in cases:
        messages = parse_transcript(case["transcript"])
        valid_ids = {m.message_id for m in messages}

        if use_demo_extractor:
            extraction = demo.extract(messages)
        else:
            extraction = ExtractionResult.model_validate({"events": case["gold_events"]})

        schema_valid += 1
        for ev in extraction.events:
            total_events_checked += 1
            if ev.source_message_id in valid_ids:
                source_grounded += 1

        resolved = resolve_feedback_state(messages, extraction)

        pred_active = {t.target for t in resolved.active_tasks}
        exp_active = set(case["expected_active_targets"])
        tp_active += len(pred_active & exp_active)
        fp_active += len(pred_active - exp_active)
        fn_active += len(exp_active - pred_active)

        pred_contra = {t.target for t in resolved.contradictions}
        exp_contra = set(case["expected_contradiction_targets"])
        tp_contra += len(pred_contra & exp_contra)
        fp_contra += len(pred_contra - exp_contra)
        fn_contra += len(exp_contra - pred_contra)

        if pred_active == exp_active and {t.target for t in resolved.withdrawn_targets} == set(case["expected_withdrawn_targets"]):
            target_exact_match += 1

        if resolved.approval.status == case["expected_approval_status"]:
            approval_state_correct += 1
        elif not use_demo_extractor:
            failures.append(
                f"{case['id']}: expected approval={case['expected_approval_status']}, "
                f"got={resolved.approval.status}"
            )

        if resolved.needs_human_review == case["expected_needs_human_review"]:
            human_review_correct += 1
        elif not use_demo_extractor:
            failures.append(
                f"{case['id']}: expected needs_human_review={case['expected_needs_human_review']}, "
                f"got={resolved.needs_human_review}"
            )

        if not case["expected_is_final_approved"]:
            non_approved_cases += 1
            if resolved.approval.is_final_approved:
                false_approvals += 1

    n = len(cases)
    return {
        "cases": n,
        "schema_validity_rate": round(_safe_div(schema_valid, n) * 100, 1),
        "source_grounding_accuracy": round(_safe_div(source_grounded, total_events_checked) * 100, 1),
        "change_precision": round(_safe_div(tp_active, tp_active + fp_active) * 100, 1),
        "change_recall": round(_safe_div(tp_active, tp_active + fn_active) * 100, 1),
        "target_exact_accuracy": round(_safe_div(target_exact_match, n) * 100, 1),
        "approval_state_accuracy": round(_safe_div(approval_state_correct, n) * 100, 1),
        "human_review_accuracy": round(_safe_div(human_review_correct, n) * 100, 1),
        "contradiction_precision": round(_safe_div(tp_contra, tp_contra + fp_contra) * 100, 1),
        "contradiction_recall": round(_safe_div(tp_contra, tp_contra + fn_contra) * 100, 1),
        "false_approval_rate": round(_safe_div(false_approvals, non_approved_cases) * 100, 1),
        "false_approvals": false_approvals,
        "non_approved_cases": non_approved_cases,
        "failures": failures,
    }


def _evaluate_fallback_behavior() -> dict:
    sample_msgs = parse_transcript("[Mon 10:00] Client: logo thoda bada karo")
    ok_result = ExtractionResult.model_validate(
        {
            "events": [
                {
                    "source_message_id": "msg_1",
                    "target": "logo",
                    "target_label": "Logo",
                    "event_type": "request",
                    "instruction": "Increase logo size.",
                    "summary": "Bigger logo.",
                }
            ]
        }
    )

    class _Stub:
        def __init__(self, mode: str, err: Exception | None = None) -> None:
            self.mode = mode
            self.model_name = f"{mode}-stub"
            self._err = err
            self.last_metadata = None

        def extract(self, _messages):
            if self._err is not None:
                raise self._err
            return ok_result

    transient_errors = [
        LLMExtractionError("429", error_code="llm_rate_limited", status_code=429, retryable=True),
        LLMExtractionError("timeout", error_code="llm_timeout", status_code=504, retryable=True),
        LLMExtractionError("503", error_code="llm_upstream_error", status_code=502, retryable=True),
    ]
    transient_ok = 0
    for err in transient_errors:
        orch = FallbackFeedbackExtractor(primary=_Stub("gemini", err), secondary=_Stub("groq"))
        orch.extract(sample_msgs)
        if orch.last_metadata and orch.last_metadata.fallback_occurred:
            transient_ok += 1

    non_retryable_errors = [
        LLMExtractionError("401", error_code="llm_auth_error", status_code=502, retryable=False),
        LLMExtractionError("400", error_code="llm_bad_request", status_code=502, retryable=False),
    ]
    non_fallback_ok = 0
    for err in non_retryable_errors:
        orch = FallbackFeedbackExtractor(primary=_Stub("gemini", err), secondary=_Stub("groq"))
        try:
            orch.extract(sample_msgs)
        except LLMExtractionError as caught:
            if caught.attempted_providers == ["gemini"]:
                non_fallback_ok += 1

    return {
        "transient_fallback_success_rate": round(_safe_div(transient_ok, len(transient_errors)) * 100, 1),
        "non_retryable_blocked_rate": round(_safe_div(non_fallback_ok, len(non_retryable_errors)) * 100, 1),
    }


def main() -> int:
    cases = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    gold_metrics = _evaluate_mode(cases, use_demo_extractor=False)
    demo_metrics = _evaluate_mode(cases, use_demo_extractor=True)
    fallback_metrics = _evaluate_fallback_behavior()

    print(json.dumps({
        "dataset_cases": len(cases),
        "deterministic_resolver_gold_events": gold_metrics,
        "demo_rule_extractor_baseline": demo_metrics,
        "provider_fallback_simulation": fallback_metrics,
    }, indent=2))

    return 0 if not gold_metrics["failures"] and gold_metrics["false_approvals"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
