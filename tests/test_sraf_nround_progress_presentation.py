"""N-round audit is count-only and identical in actual Word and Markdown."""
from __future__ import annotations

import copy
import json

import pytest

from api.core.presenters.evidence_usage import (
    evidence_usage_rows, safe_evidence_usage,
)
from api.core.presenters.nround_progress import (
    nround_progress_rows, safe_nround_progress,
)
from api.core.presenters.retrieval_execution import safe_retrieval_execution, retrieval_execution_rows
from test_sraf_evidence_usage_presentation import _usage, _output, _render_both


def sample():
    return {
        "schema": "sraf_nround_coordinator_progress_v1",
        "phase": "TERMINAL", "termination": "SUFFICIENT",
        "round": 2, "completed_rounds": 2,
        "es_calls_admitted_this_round": 1,
        "ready_for_external_report_generation": True,
        "live_es": "NOT_EXECUTED_BY_COORDINATOR",
        "report_job": "NOT_INTEGRATED",
        "checkpoint_resume": "NOT_IMPLEMENTED",
        "canonical_evidence_history": [
            {
                "round": 1, "candidate_sources": 3,
                "parser_output": 4, "validated_rows": 3, "fallback": 1,
                "verified_in_round": 2, "new_verified": 2,
                "new_sources": 1, "cumulative_verified": 2,
                "cumulative_sources": 1, "complete": True,
                "request_wide_attested": True,
            },
            {
                "round": 2, "candidate_sources": 2,
                "parser_output": 3, "validated_rows": 2, "fallback": 1,
                "verified_in_round": 2, "new_verified": 1,
                "new_sources": 1, "cumulative_verified": 3,
                "cumulative_sources": 2, "complete": True,
                "request_wide_attested": True,
            },
        ],
    }


def test_sanitized_nround_audit_in_word_and_openwebui_markdown():
    usage = {**_usage(), "nround_progress": sample()}
    md, paragraphs = _render_both(_output(usage))
    rendered = "\n".join(paragraphs)
    clean = safe_nround_progress(sample())
    assert clean["completed_rounds"] == 2
    assert clean["canonical_evidence_history"][1]["new_verified"] == 1
    rows = nround_progress_rows(sample())
    assert len(rows) >= 6
    assert ("第 2 輪 Evidence", rows[2][1]) in rows
    assert any("真正新增 1 段／新增來源 1 篇" in value
               for _, value in rows)
    assert "Word 已產出或通過驗收" in str(rows)
    assert "不是實際 ES 召回率" in str(rows)
    assert not any("私人" in value for _, value in rows)
    for label, value in evidence_usage_rows(usage):
        assert f"{label}：{value}" in md
        assert f"{label}：{value}" in rendered
    assert "多輪智慧檢索歷程" in rendered
    assert "多輪智慧檢索歷程" in md


def test_real_offline_coordinator_progress_passes_shared_word_contract():
    from test_sraf_nround_coordinator import coordinator, finish
    from test_sraf_shared_evidence_budget import _hit
    c, _, _ = coordinator()
    assert c.start() and c.admit_es_call()
    finish(c, [_hit(2, "PRIVATE-SOURCE", inner=False)], sufficient=True)
    progress = c.safe_progress()
    cleaned = safe_nround_progress(progress)
    assert cleaned["ready_for_external_report_generation"]
    assert cleaned["canonical_evidence_history"][0]["new_verified"] == 2
    usage = {**_usage(), "nround_progress": progress}
    md, doc = _render_both(_output(usage))
    text = md + "\n".join(doc)
    assert "第 1 輪 Evidence" in text
    for private in ("PRIVATE-SOURCE", "2023-08-24", "甲軸", "E1"):
        assert private not in text.split("多輪智慧檢索歷程", 1)[-1]


def test_private_unknown_values_are_never_copied_to_word_or_markdown():
    raw = sample()
    raw["original_question"] = "PRIVATE-QUESTION"
    raw["source_id"] = "PRIVATE-ES-ID"
    raw["canonical_evidence_history"][0]["raw_text"] = "PRIVATE-RAW-EVIDENCE"
    raw["canonical_evidence_history"][1]["event_ids"] = ["PRIVATE-EVENT"]
    usage = {**_usage(), "nround_progress": raw,
             "private_extra": "PRIVATE-META"}
    sanitized = safe_evidence_usage(usage)
    serialized = json.dumps(sanitized, ensure_ascii=False)
    assert "PRIVATE" not in serialized
    assert set(sanitized["nround_progress"]) == set(sample())
    source_output = _output(usage)
    unchanged = copy.deepcopy(source_output)
    md, doc = _render_both(source_output)
    assert source_output == unchanged  # rendering must not mutate caller JSON
    assert "PRIVATE" not in md + "\n".join(doc)
    assert len(nround_progress_rows(raw)) > 0


def test_no_nround_payload_preserves_existing_word_and_markdown():
    md, paragraphs = _render_both(_output(_usage()))
    assert "多輪智慧檢索歷程" not in md
    assert "多輪智慧檢索歷程" not in "\n".join(paragraphs)
    assert "Evidence 選取模式" in md
    assert "Evidence 選取模式" in "\n".join(paragraphs)


@pytest.mark.parametrize("change", [
    lambda p: p.update({"phase": ["TERMINAL"]}),
    lambda p: p.update({"termination": {"private": "SECRET"}}),
    lambda p: p.update({"phase": "PRIVATE-ROLE"}),
    lambda p: p.update({"round": True}),
    lambda p: p.update({"completed_rounds": 3}),
    lambda p: p.update({"ready_for_external_report_generation": "yes"}),
    lambda p: p.update({"live_es": "LIVE_PASSED"}),
    lambda p: p.update({"checkpoint_resume": "YES"}),
    lambda p: p["canonical_evidence_history"][0].update(
        {"parser_output": 2}),
    lambda p: p["canonical_evidence_history"][1].update(
        {"new_verified": 8}),
    lambda p: p["canonical_evidence_history"][1].update(
        {"new_verified": 0, "cumulative_verified": 2}),

    lambda p: p["canonical_evidence_history"][0].update(
        {"new_verified": 1, "cumulative_verified": 1}),
    lambda p: [
        row.update({"candidate_sources": 0, "new_sources": 0,
                    "cumulative_sources": 0})
        for row in p["canonical_evidence_history"]
    ],
    lambda p: p["canonical_evidence_history"][1].update(
        {"candidate_sources": True}),
    lambda p: p["canonical_evidence_history"][1].update(
        {"fallback": 3}),
    lambda p: p["canonical_evidence_history"][1].update(
        {"cumulative_verified": 5}),
    lambda p: p["canonical_evidence_history"][1].update(
        {"cumulative_sources": 3}),
    lambda p: p["canonical_evidence_history"][1].update(
        {"request_wide_attested": False}),
    lambda p: p["canonical_evidence_history"][0].update(
        {"complete": False}),
    lambda p: p["canonical_evidence_history"].append(
        copy.deepcopy(p["canonical_evidence_history"][1])),
])
def test_untrusted_counts_fail_closed_without_echoing_raw_data(change):
    data = sample()
    change(data)
    assert safe_nround_progress(data) == {}
    assert nround_progress_rows(data) == []
    usage = {**_usage(), "nround_progress": data}
    clean = safe_evidence_usage(usage)
    assert "nround_progress" not in clean
    md, doc = _render_both(_output(usage))
    text = md + "\n".join(doc)
    assert "多輪智慧檢索歷程" not in text
    assert "Evidence 選取模式" in text


def test_source_growth_requires_at_least_one_new_verified_evidence_per_new_source():
    raw = sample()
    raw["canonical_evidence_history"][1].update({
        "new_verified": 0, "cumulative_verified": 2,
        # new_sources=1, cumulative_sources=2 already in the fixture.
    })
    assert safe_nround_progress(raw) == {}
    usage = {**_usage(), "nround_progress": raw}
    md, word = _render_both(_output(usage))
    assert "多輪智慧檢索歷程" not in md + "\n".join(word)


def test_round_verified_union_and_source_provenance_never_fake_word_readiness():
    union = sample()
    union["canonical_evidence_history"][0].update({
        "new_verified": 1, "cumulative_verified": 1,
        # verified_in_round still 2; impossible under set union.
    })
    union["canonical_evidence_history"][1]["cumulative_verified"] = 2
    no_sources = sample()
    for row in no_sources["canonical_evidence_history"]:
        row.update({
            "candidate_sources": 0, "new_sources": 0,
            "cumulative_sources": 0,
        })
    for invalid in (union, no_sources):
        assert safe_nround_progress(invalid) == {}
        assert nround_progress_rows(invalid) == []
        usage = {**_usage(), "nround_progress": invalid}
        md, paragraphs = _render_both(_output(usage))
        assert "多輪智慧檢索歷程" not in md + "\\n".join(paragraphs)


def test_terminal_incomplete_snapshot_is_visible_but_never_report_ready():
    data = sample()
    data["phase"] = "TERMINAL"
    data["termination"] = "SAME_PLAN_SEARCH_INCOMPLETE"
    data["ready_for_external_report_generation"] = False
    data["canonical_evidence_history"][1]["complete"] = False
    safe = safe_nround_progress(data)
    assert safe["completed_rounds"] == 2
    rows = nround_progress_rows(data)
    assert "尚未確認整輪完整性" in str(rows)
    assert "不代表 Word 已產出" in str(rows)


def test_sanitizer_is_no_side_effect_and_does_not_reflect_ids():
    raw = sample()
    copy_before = copy.deepcopy(raw)
    one = safe_nround_progress(raw)
    two = safe_nround_progress(raw)
    assert raw == copy_before
    assert one == two
    assert one is not raw
    assert one["canonical_evidence_history"] is not raw[
        "canonical_evidence_history"
    ]
    assert json.dumps(one, ensure_ascii=False).count("PRIVATE") == 0


# Unified execution receipt tests: collected by the existing report CI lane.


def _execution_sample(mode="batch"):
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
    receipt, progress, usage = _execution_sample(mode)
    receipt["private"] = "PRIVATE_SECRET"
    receipt["rounds"][0]["prompt"] = "PRIVATE_SECRET"
    receipt["report_selection"]["source_id"] = "PRIVATE_SECRET"
    original = copy.deepcopy(receipt)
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
    receipt, progress, usage = _execution_sample()
    receipt["rounds"][0].update(change)
    assert not safe_retrieval_execution(receipt, progress, usage)


def test_receipt_never_implies_completion_from_partial_or_wrong_selection():
    receipt, progress, usage = _execution_sample()
    assert not safe_retrieval_execution(receipt, {**progress, "termination": "CANCELLED"}, usage)
    assert not safe_retrieval_execution(receipt, {**progress, "completed_rounds": 2}, usage)
    assert not safe_retrieval_execution(receipt, progress, {**usage, "llm_input": 1})
    assert not safe_retrieval_execution(None, progress, usage)


@pytest.mark.parametrize("mode", ["scalar", "batch"])
def test_execution_receipt_shared_word_markdown_and_raw_json(mode):
    receipt, _, _ = _execution_sample(mode)
    progress = sample()
    progress.update(round=1, completed_rounds=1)
    progress["canonical_evidence_history"] = [{
        "round": 1, "candidate_sources": 3, "parser_output": 4,
        "validated_rows": 3, "fallback": 1, "verified_in_round": 3,
        "new_verified": 3, "new_sources": 2, "cumulative_verified": 3,
        "cumulative_sources": 2, "complete": True, "request_wide_attested": True,
    }]
    usage = {**_usage(), "incoming": 2, "strong": 2, "weak": 0,
             "picked": 2, "compressed": 2, "incoming_identified_sources": 2,
             "nround_progress": progress, "retrieval_execution": receipt}
    receipt["rounds"][0]["secret"] = "PRIVATE_RECEIPT_SECRET"
    output = _output(usage)
    original = copy.deepcopy(output)
    clean = safe_evidence_usage(usage)
    assert "retrieval_execution" in clean
    md, paragraphs = _render_both(output)
    assert output == original
    for label, value in retrieval_execution_rows(clean["retrieval_execution"],
                                                  clean["nround_progress"], clean):
        assert f"{label}：{value}" in md
        assert f"{label}：{value}" in paragraphs
    assert "PRIVATE_RECEIPT_SECRET" not in md + "\n".join(paragraphs)
    receipt["rounds"][0]["new_canonical"] = 5
    md, paragraphs = _render_both(output)
    assert "未取得完整資源回執" in md + "\n".join(paragraphs)
    assert "智慧檢索資源觀測：" not in md + "\n".join(paragraphs)


@pytest.mark.parametrize("case", ["valid", "missing", "invalid_elapsed", "invalid_claims", "invalid_selection"])
def test_optional_stage_receipt_preserves_retrieval_and_never_fabricates_export_time(case):
    receipt, progress, usage = _execution_sample()
    if case != "missing":
        receipt["stages"] = {
            "scope": "claimed_runner_before_word_export",
            "preparation_status": "completed", "preparation_claims": 2,
            "preparation_elapsed_ms": 10, "generation_elapsed_ms": 20,
            "report_callbacks": 1, "report_callback_elapsed_ms": 12,
            "pre_export_elapsed_ms": 60, "selection_outcome": "unchanged",
            "word_build_elapsed_ms": 900, "private": "PRIVATE_STAGE_SECRET",
        }
        if case == "invalid_elapsed":
            receipt["stages"]["pre_export_elapsed_ms"] = 1
        elif case == "invalid_claims":
            receipt["stages"]["preparation_claims"] = 3
        elif case == "invalid_selection":
            receipt["stages"]["selection_outcome"] = "reduced"
    clean = safe_retrieval_execution(receipt, progress, usage)
    assert clean
    assert ("stages" in clean) is (case == "valid")
    rendered = repr(retrieval_execution_rows(clean, progress, usage))
    assert "智慧檢索資源觀測" in rendered
    assert ("匯出前任務耗時" in rendered) is (case == "valid")
    assert "PRIVATE_STAGE_SECRET" not in rendered and "900" not in rendered


@pytest.mark.parametrize("case", ["valid", "bad_rank", "bad_recovery", "secret", "missing"])
def test_batch_dispatch_detail_is_bounded_and_optional(case):
    receipt, progress, usage = _execution_sample()
    row = receipt["rounds"][0]
    row.update(batch_callbacks=3, batch_planned=1, batch_recovery=2)
    if case != "missing":
        row["batch_dispatch"] = {
            "rank_status": "permutation_available", "ranked_initial_dispatches": 1,
            "rank_fallback_waves": 1, "split_events": 1, "singleton_retries": 0,
            "invalid_responses": 1, "transient_transport_errors": 0,
            "private": "PRIVATE_DISPATCH"}
        if case == "bad_rank":
            row["batch_dispatch"]["ranked_initial_dispatches"] = 2
        elif case == "bad_recovery":
            row["batch_dispatch"]["split_events"] = 0
        elif case == "secret":
            row["batch_dispatch"]["rank_status"] = "PRIVATE_DISPATCH"
    clean = safe_retrieval_execution(receipt, progress, usage)
    assert clean
    assert ("batch_dispatch" in clean["rounds"][0]) is (case == "valid")
    rendered = repr(retrieval_execution_rows(clean, progress, usage))
    assert ("排序優先派送 1 批" in rendered) is (case == "valid")
    assert "PRIVATE_DISPATCH" not in rendered
