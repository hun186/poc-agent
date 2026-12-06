"""Shared count-only presentation contract, no model or external IO."""
from copy import deepcopy

import pytest

from api.core.presenters.retrieval_execution import safe_retrieval_execution, retrieval_execution_rows


def _sample(mode="batch"):
    row = {
        "round": 1, "strategy": "baseline", "new_canonical": 3, "new_sources": 2,
        "new_semantic": 2, "new_semantic_sources": 2, "remaining_targets": 0,
        "newly_covered_targets": 2, "deficit_reduction": None,
        "es_sdk_attempts": 3, "planner_callbacks": 0, "scalar_callbacks": None,
        "batch_callbacks": 1, "batch_planned": 1, "batch_recovery": 0,
        "batch_input_bytes": 700, "batch_output_bytes": None,
        "semantic_reused": 0, "fresh_logical_checks": 4, "omitted_logical_checks": 2,
        "a6_candidates": 1, "a6_tested": 0, "a6_approved": 0, "a6_budget_skipped": 0,
        "elapsed_ms": 12,
    }
    if mode == "scalar":
        row.update(dict.fromkeys(("batch_callbacks", "batch_planned", "batch_recovery",
                                  "batch_input_bytes", "fresh_logical_checks")))
        row["scalar_callbacks"] = 4
    receipt = {"schema": "sraf_retrieval_execution_v1",
               "scope": "completed_retrieval_callback_observations", "mode": mode,
               "rounds": [row], "retrieval_elapsed_ms": 15,
               "report_selection": {"available_rows": 2, "selected_rows": 2,
                                    "llm_input_rows": 2, "status": "unchanged"}}
    progress = {"phase": "TERMINAL", "termination": "SUFFICIENT",
                "ready_for_external_report_generation": True, "completed_rounds": 1,
                "canonical_evidence_history": [{"round": 1, "complete": True,
                    "request_wide_attested": True, "new_verified": 3, "new_sources": 2,
                    "cumulative_verified": 3, "cumulative_sources": 2, "validated_rows": 3}]}
    return receipt, progress, {"incoming": 2, "llm_input": 2}


@pytest.mark.parametrize("mode", ["scalar", "batch"])
def test_receipt_projects_counts_and_drops_all_extra_content(mode):
    receipt, progress, usage = _sample(mode)
    receipt["private"] = "PRIVATE_SECRET"
    receipt["rounds"][0]["prompt"] = "PRIVATE_SECRET"
    receipt["report_selection"]["source_id"] = "PRIVATE_SECRET"
    original = deepcopy(receipt)
    clean = safe_retrieval_execution(receipt, progress, usage)
    assert clean and "PRIVATE_SECRET" not in repr(clean)
    assert receipt == original
    rendered = repr(retrieval_execution_rows(clean, progress, usage))
    assert "供應端 Token 未觀測" in rendered
    assert "PRIVATE_SECRET" not in rendered
    assert "A6 候選 1／覆核 0／准入 0" in rendered
    if mode == "batch":
        assert "輸出 未觀測" in rendered
        assert "批次回呼 1 次" in rendered
    else:
        assert "單筆語意回呼 4 次" in rendered


@pytest.mark.parametrize("change", [
    {"round": 2}, {"strategy": "PRIVATE_SECRET"}, {"new_canonical": 4},
    {"batch_callbacks": 2}, {"scalar_callbacks": 1}, {"a6_approved": 1},
    {"elapsed_ms": 16}, {"es_sdk_attempts": True}, {"new_semantic": 4},
    {"remaining_targets": 1},
])
def test_receipt_rejects_inconsistent_or_untrusted_round(change):
    receipt, progress, usage = _sample()
    receipt["rounds"][0].update(change)
    assert not safe_retrieval_execution(receipt, progress, usage)


def test_receipt_never_implies_completion_from_partial_or_wrong_selection():
    receipt, progress, usage = _sample()
    assert not safe_retrieval_execution(receipt, {**progress, "termination": "CANCELLED"}, usage)
    assert not safe_retrieval_execution(receipt, {**progress, "completed_rounds": 2}, usage)
    assert not safe_retrieval_execution(receipt, progress, {**usage, "llm_input": 1})
    assert not safe_retrieval_execution(None, progress, usage)
