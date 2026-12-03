"""Offline A/B report generation for zero-strict legacy fallback."""
from __future__ import annotations

import json


QUESTION = "主題：美國\n請分析政策及出口管制"


def _case():
    from test_sraf_bounded_evidence_rescue import _hit as hit
    rows = [
        hit(["美國 政策"], uuid="PRIVATE-A", docid="1"),
        hit(["美國 出口管制"], uuid="PRIVATE-B", docid="2"),
        hit(["政策 出口管制 UNANCHORED"], uuid="PRIVATE-C", docid="3"),
    ]
    return {
        "question": QUESTION, "query": "美國 政策 出口管制",
        "groups": [["美國"], ["政策"], ["出口管制"]],
        "date_from": "2023-08-24", "date_to": "2023-08-24",
        "response": {"timed_out": False,
                     "_shards": {"total": 1, "successful": 1, "failed": 0},
                     "hits": {"total": {"relation": "eq", "value": len(rows)},
                              "hits": rows}},
    }


def _pair_fixture(monkeypatch):
    import time
    from agent.es.evidence_core import arc_a9_zero_strict_report_pair as pair
    import agent.report_agent as report

    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "120")
    monkeypatch.setenv("REPORT_EV_FIELD_SELECTOR_MODE", "llm")
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "on")

    def forbidden(*args, **kwargs):
        raise AssertionError("ambient report provider must not be called")
    monkeypatch.setattr(report, "call_llm", forbidden)
    return pair, time.monotonic() + 180


def test_zero_strict_pair_replays_legacy_and_synthesizes_both_reports(monkeypatch):
    pair, deadline = _pair_fixture(monkeypatch)
    calls, semantic_calls, semantic_grants, report_grants = [], [], [], []

    def authorize(**grant):
        report_grants.append(grant)
        return True

    def authorize_a6(**grant):
        semantic_grants.append(grant)
        return True

    def assess(batch):
        semantic_calls.append(batch)
        return tuple((row.ordinal, True, True) for row in batch.passages)

    def report_call(prompt, **kwargs):
        calls.append((json.loads(prompt), kwargs))
        return "合成測試報告 [1]"

    result = pair.run_zero_strict_report_pair(
        _case(), authorize=authorize, report_call=report_call,
        authorize_a6=authorize_a6, assess_a6=assess, deadline=deadline)
    assert result is not None
    assert result["candidate_status"] == "coverage_sufficient"
    assert result["baseline_rows"] == 3
    assert result["candidate_rows"] > 0
    assert len(semantic_calls) == 1
    assert len(semantic_grants) >= 4
    assert all(g["batch"] is semantic_calls[0] for g in semantic_grants)
    assert all(g["fixture_digest"] == result["fixture_digest"]
               for g in semantic_grants)
    assert [len(prompt["ev"]) for prompt, _ in calls] == [
        result["baseline_rows"], result["candidate_rows"]]
    assert len(result["reports"]["baseline"]["citations"]) > 0
    assert result["synthesis_observations"]["baseline"]["report_callback_attempts"] == 1
    assert result["synthesis_observations"]["candidate"]["report_callback_attempts"] == 1
    assert result["synthesis_observations"]["candidate"]["report_mode"] == "synthesized"
    assert result["semantic_provider_calls"] is None
    assert result["live_retrieval"] is False
    assert result["production_authorized"] is False


def test_zero_strict_pair_negative_coverage_is_a_valid_abstention(monkeypatch):
    pair, deadline = _pair_fixture(monkeypatch)
    calls = []

    def assess(batch):
        return tuple((row.ordinal, False, False) for row in batch.passages)

    def report_call(prompt, **kwargs):
        calls.append(json.loads(prompt))
        return "合成測試報告 [1]"

    result = pair.run_zero_strict_report_pair(
        _case(), authorize=lambda **kw: True, report_call=report_call,
        authorize_a6=lambda **kw: True, assess_a6=assess, deadline=deadline)
    assert result is not None
    assert result["candidate_status"] == "coverage_insufficient"
    assert result["candidate_rows"] == 0
    assert len(calls) == 1
    assert len(calls[0]["ev"]) == result["baseline_rows"]
    assert result["reports"]["candidate"]["evidence_usage"]["llm_skipped_no_evidence"] is True
    assert result["synthesis_observations"]["candidate"]["report_callback_attempts"] == 0
    assert result["synthesis_observations"]["candidate"]["report_mode"] == "evidence_abstention"


def test_zero_strict_pair_revocation_never_returns_partial_reports(monkeypatch):
    pair, deadline = _pair_fixture(monkeypatch)
    report_calls, semantic_grants = [], []

    def authorize_a6(**grant):
        semantic_grants.append(grant)
        return len(report_calls) < 2 or len(semantic_grants) < 4

    def report_call(prompt, **kwargs):
        report_calls.append(prompt)
        return "合成測試報告 [1]"

    result = pair.run_zero_strict_report_pair(
        _case(), authorize=lambda **kw: True, report_call=report_call,
        authorize_a6=authorize_a6,
        assess_a6=lambda batch: tuple((r.ordinal, True, True)
                                      for r in batch.passages),
        deadline=deadline)
    assert result is None
    assert len(report_calls) == 2
    assert len(semantic_grants) >= 4


def test_zero_strict_report_pair_feeds_existing_quality_and_factuality_reviews(monkeypatch):
    from agent.es.evidence_core.arc_a9_frozen_review import (
        prepare_frozen_review, project_factuality_source,
    )
    from agent.es.evidence_core.arc_report_factuality_review import prepare_factuality_packet

    policy = {
        "minimum_cases": 1,
        "min_full_precision_delta_bps": -10000,
        "min_top20_precision_delta_bps": -10000,
        "min_net_relevant_gain": 0,
        "max_elapsed_increase_ms": 10**12,
        "max_es_call_increase": 10**12,
        "max_llm_call_increase": 10**12,
        "max_prompt_token_increase": 10**12,
        "max_completion_token_increase": 10**12,
    }
    for sufficient in (True, False):
        pair, deadline = _pair_fixture(monkeypatch)

        def assess(batch):
            return tuple((row.ordinal, sufficient, sufficient)
                         for row in batch.passages)

        result = pair.run_zero_strict_report_pair(
            _case(), authorize=lambda **kw: True, report_call=lambda *a, **kw: "A/B [1]",
            authorize_a6=lambda **kw: True, assess_a6=assess, deadline=deadline)
        assert result is not None
        data = {
            "policy": policy,
            "cases": [{
                "pair": result, "facet_names": ["政策", "出口管制"],
                "min_evidence": 1, "min_sources": 1,
            }],
        }
        assert prepare_frozen_review(data) is not None
        source = project_factuality_source(data)
        assert source is not None
        packet = prepare_factuality_packet(source)
        assert packet is not None
        if not sufficient:
            assert any(not report["citations"]
                       for report in packet["cases"][0]["reports"])
