"""Offline synthetic A/B of low-count, original-subject-anchored 3->2."""
from __future__ import annotations

import json
import logging

from agent.es.evidence_core.builder import build_hits_and_evidence
from agent.es.evidence_core.models import Citation, HitDoc
from agent.es.evidence_core.question_anchor import derive_explicit_question_anchor
from agent.es.evidence_core.topic_adaptive import (
    MAX_SCAN, consider_low_count,
)

from test_sraf_topic_shadow import _build, _hit, GROUPS

QUESTION = "主題：加薩\n請分析2023年停火、醫療與人道援助"


def _clean(monkeypatch):
    for key in (
        "SRAF_TOPIC_MATCH_ADAPTIVE", "SRAF_EVIDENCE_RESCUE",
        "SRAF_EVIDENCE_SOURCE_REFILL", "SRAF_EVIDENCE_SHARED_SOURCE_BUDGET",
        "SRAF_EVIDENCE_VALID_FAIR_BUDGET", "SRAF_EVIDENCE_TRACE",
    ):
        monkeypatch.delenv(key, raising=False)


def test_default_exact_equivalence_no_adaptive_log(monkeypatch, caplog):
    _clean(monkeypatch)
    baseline = _build([_hit()], original_question=QUESTION)
    assert len(baseline[1]) == 1
    assert baseline[1][0]["match_policy"] == "strict"
    assert not any("SRAF_TOPIC_ADAPTIVE" in row.message for row in caplog.records)


def test_shadow_does_not_admit_but_audits_proposals(monkeypatch, caplog):
    _clean(monkeypatch)
    baseline = _build([_hit()], original_question=QUESTION)
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "shadow")
    monkeypatch.setenv("SRAF_EVIDENCE_TRACE", "1")
    with caplog.at_level(logging.WARNING):
        observed = _build([_hit()], original_question=QUESTION)
    assert observed == baseline
    audits = [r.message for r in caplog.records if
              r.name == "sraf.topic_adaptive" and "SRAF_TOPIC_ADAPTIVE" in r.message]
    assert len(audits) == 1
    assert "mode=shadow" in audits[0]
    assert "status=shadow" in audits[0]
    assert "proposed=2" in audits[0] and "selected=0" in audits[0]
    records = [json.loads(r.message.split("SRAF_EVIDENCE_TRACE=", 1)[1])
               for r in caplog.records if r.name == "sraf.evidence_trace"
               and r.message.startswith("SRAF_EVIDENCE_TRACE=")]
    assert len(records) == 1
    assert records[0]["counters"]["adaptive_3to2.proposed"] == 2
    assert records[0]["counters"]["adaptive_3to2.selected"] == 0
    private = json.dumps(records[0], ensure_ascii=False) + audits[0]
    for term in ("加薩", "PRIVATE", "STRONG-SECRET", "2023-08-24", "E1"):
        assert term not in private


def test_opt_in_promotes_only_two_bounded_weak_evidence(monkeypatch, caplog):
    _clean(monkeypatch)
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "on")
    with caplog.at_level(logging.WARNING):
        _, rows, _ = _build([_hit()], original_question=QUESTION)
    assert len(rows) == 3
    assert [e["match_policy"] for e in rows] == [
        "strict", "adaptive_two_axis", "adaptive_two_axis"
    ]
    assert [e.get("weak_evidence") for e in rows] == [None, True, True]
    assert rows[1]["text"].startswith("加薩 醫療")
    assert rows[2]["text"].startswith("聯合國 人道援助")
    assert all(e["date_iso"] == "2023-08-24" for e in rows)
    assert all("WRONG-DATE" not in e["text"] for e in rows)
    assert any("proposed=2 selected=2" in r.message for r in caplog.records
               if r.name == "sraf.topic_adaptive")


def test_absent_ambiguous_or_negated_question_fails_closed(monkeypatch):
    _clean(monkeypatch)
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "on")
    for q in (
        None, "分析加薩停火", "主題：加薩\n主題：蘇丹",
        "主題：加薩\n請排除加薩", "主題：蘇丹\n分析加薩",
    ):
        _, evidence, _ = _build([_hit()], original_question=q)
        assert len(evidence) == 1
        assert evidence[0]["match_policy"] == "strict"


def test_bounded_and_no_meta_only_or_cross_event_borrow(monkeypatch):
    _clean(monkeypatch)
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "on")
    rows = _hit()
    # Same source hit but different Event ID: cannot borrow the Gaza
    # context from Event E1 when the direct subject is missing.
    structured = rows["_source"]["multidim_event_json"][0]
    structured["Event"][1]["time_iso"] = "2023-08-24"
    structured["evidence_snippets"].append({
        "text": "聯合國 醫療 CROSS-EVENT-SECRET", "event_ids": ["E2"]
    })
    structured["evidence_snippets"].append({
        "text": "UNRELATED META-ONLY-SECRET", "event_ids": ["E1"]
    })
    _, evidence, _ = _build([rows], original_question=QUESTION)
    assert len(evidence) == 3
    assert all("CROSS-EVENT-SECRET" not in e["text"] for e in evidence)
    assert all("META-ONLY-SECRET" not in e["text"] for e in evidence)


def test_not_low_or_fewer_than_four_axes_never_promotes(monkeypatch):
    _clean(monkeypatch)
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "on")
    _, rows, _ = _build([_hit()], groups=GROUPS[:3], original_question=QUESTION)
    assert all(e["match_policy"] != "adaptive_two_axis" for e in rows)
    # Empty strict scope is handled by the existing zero-only fallback,
    # not by the new nonzero adaptive stage.
    empty = _hit()
    for row in empty["_source"]["multidim_event_json"][0]["evidence_snippets"]:
        row["text"] = "無關內文"
    _, rows, _ = _build([empty], original_question=QUESTION)
    assert all(e["match_policy"] != "adaptive_two_axis" for e in rows)


def test_only_one_slice_scan_is_bounded(monkeypatch):
    anchor = derive_explicit_question_anchor(QUESTION, GROUPS)
    assert anchor is not None
    hit = HitDoc(
        uuid="synthetic", subject=None, article_title=None, score=0.0,
        raw_content="", source_hit_ordinal=0, citations=[
            Citation(text="加薩 醫療", date_iso="2023-08-24")
            for _ in range(MAX_SCAN + 16)
        ],
    )
    strict = [
        # use canonical build path to create baseline strong evidence
        # (a synthetic strict passage with matching date and subject)
    ]
    from agent.es.evidence_core.snippet import build_evidence_snippet
    strong = build_evidence_snippet(
        hit, Citation(text="加薩 停火 人道援助", date_iso="2023-08-24"),
        date_from="2023-08-24", date_to="2023-08-24", allowed_years=None,
    )
    assert strong is not None
    strong.match_scope = "text"
    strong.match_policy = "strict"
    result = consider_low_count(
        [hit], [strong], date_from="2023-08-24", date_to="2023-08-24",
        allowed_years=None, groups=GROUPS, anchor=anchor, mode="on",
    )
    assert result.inspected == MAX_SCAN
    assert result.uninspected_by_cap == 16
    assert result.selected <= 2


def test_arc_decision_reports_actual_zero_only_relaxation_without_changing_output(monkeypatch, caplog):
    from agent.es.evidence_core.arc_tighten_shadow import CandidatePressure
    from agent.es.arc_request_budget import data_agent_arc_budget
    _clean(monkeypatch)
    hit = _hit()
    hit["_source"]["multidim_event_json"][0]["evidence_snippets"].pop(0)
    kwargs = dict(date_from="2023-08-24", date_to="2023-08-24",
                  effective_terms=["加薩", "停火", "人道援助"], term_groups=GROUPS,
                  query_for_snippet="PRIVATE-QUERY", original_question=QUESTION,
                  arc_candidate_pressure=CandidatePressure("eq", 1, 1))
    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    baseline = build_hits_and_evidence([hit], **kwargs)
    assert baseline[1] and all(e["match_policy"] == "relaxed" for e in baseline[1])
    assert not any("SRAF_ARC_EVIDENCE_DECISION=" in r.message for r in caplog.records)
    caplog.clear()
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    with data_agent_arc_budget(enabled=True):
        # A deep worker may also supply pressure and a budget; without the
        # actual ordinary tool opt-in it must never emit this record.
        assert build_hits_and_evidence([hit], **kwargs) == baseline
    assert not any("SRAF_ARC_EVIDENCE_DECISION=" in r.message for r in caplog.records)
    caplog.clear()
    with data_agent_arc_budget(enabled=True):
        observed = build_hits_and_evidence([hit], _arc_ordinary_decision_audit=True, **kwargs)
    assert observed == baseline
    records = [r.message for r in caplog.records if r.message.startswith("SRAF_ARC_EVIDENCE_DECISION=")]
    assert len(records) == 1
    assert "PRIVATE" not in records[0] and "加薩" not in records[0]
    decision = json.loads(records[0].split("=", 1)[1])
    assert decision["strict_count"] == 0
    assert decision["legacy_relax_attempted_thresholds"] == [2]
    assert decision["legacy_relax_selected_threshold"] == 2
    assert decision["legacy_relaxed_count_before_budget"] == len(observed[1])
    assert decision["final_builder_evidence_count"] == len(observed[1])
    assert decision["final_builder_relaxed_count"] == len(observed[1])


def _ordinary_a6_core_fixture():
    from agent.es.evidence_core.arc_relax_shadow import StrictSliceCounts
    from agent.es.evidence_core.arc_tighten_shadow import CandidatePressure
    from agent.es.evidence_core.builder import collect_snippets
    from agent.es.evidence_core.models import EvidenceBuildConfig
    from agent.es.evidence_core.parser import parse_es_hits
    hits, _ = parse_es_hits([_hit()], query_for_snippet="PRIVATE-QUERY",
                            config=EvidenceBuildConfig())
    counts = StrictSliceCounts()
    baseline = collect_snippets(hits, date_from="2023-08-24", date_to="2023-08-24",
                                term_groups=GROUPS, min_groups_required=None,
                                arc_counts=counts)
    return dict(hits=hits, baseline=baseline, groups=GROUPS, counts=counts,
                pressure=CandidatePressure("eq", 1, 1), question=QUESTION,
                date_from="2023-08-24", date_to="2023-08-24",
                index="news_test", source_ids=("PRIVATE-ES-ID",))


def test_ordinary_a6_same_round_actual_candidates_and_dual_verdict():
    import time
    from agent.es.arc_request_budget import ArcRequestBudget, bind_arc_budget
    from agent.es.evidence_core.arc_ordinary_a6_selection import select_same_round_a6
    fixture = _ordinary_a6_core_fixture()
    baseline = fixture["baseline"]
    assert len(baseline) == 1
    calls = []
    budget = ArcRequestBudget()

    def authorize(batch):
        calls.append("authorize")
        assert batch.index == "news_test"
        assert batch.question == QUESTION
        assert batch.entity_axis == 0
        assert len(batch.passages) == 1
        assert batch.passages[0].facet_axis == 3
        assert batch.passages[0].source_id == "PRIVATE-ES-ID"
        assert batch.passages[0].event_ids == ("E1",)
        return True

    def assess(batch):
        calls.append("assess")
        assert "RELEVANT-SECRET" in batch.passages[0].text
        return ((1, True, True),)

    with bind_arc_budget((budget, 1)):
        result = select_same_round_a6(**fixture, deadline=time.monotonic()+120,
                                      authorize=authorize, assess=assess)
    assert calls == ["authorize", "assess", "authorize"]
    assert result[:1] == baseline
    assert len(baseline) == 1 and len(result) == 2
    assert result[1].match_policy == "adaptive_two_axis"
    assert result[1].weak_evidence is True
    assert budget.snapshot()[0].llm_calls == 1


def test_ordinary_a6_same_round_fail_closed():
    import time
    from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits, bind_arc_budget
    from agent.es.evidence_core.arc_ordinary_a6_selection import select_same_round_a6
    for kind in ("denied", "revoked", "entity_negative", "facet_negative",
                 "malformed", "duplicate", "exception", "deadline", "budget",
                 "sealed_after_assessment", "zero", "incomplete"):
        fixture = _ordinary_a6_core_fixture()
        baseline = fixture["baseline"]
        budget = ArcRequestBudget()
        calls = []

        def authorize(batch):
            calls.append("authorize")
            return kind != "denied" and not (kind == "revoked" and "assess" in calls)

        def assess(batch):
            calls.append("assess")
            if kind == "exception":
                raise RuntimeError("private error")
            if kind == "sealed_after_assessment":
                budget.seal()
            if kind == "malformed":
                return ((1, 1, True),)
            if kind == "duplicate":
                return ((1, True, True), (1, True, True))
            return ((1, kind != "entity_negative", kind != "facet_negative"),)

        if kind == "zero":
            fixture["baseline"] = baseline = []
        if kind == "incomplete":
            from agent.es.evidence_core.arc_tighten_shadow import CandidatePressure
            fixture["pressure"] = CandidatePressure("gte", 1, 1)
        if kind == "budget":
            assert budget.reserve(1, ArcUnits(llm_calls=1))
        with bind_arc_budget((budget, 1)):
            result = select_same_round_a6(**fixture,
                deadline=time.monotonic() + (1 if kind == "deadline" else 120),
                authorize=authorize, assess=assess)
        assert result is baseline, kind
        if kind in ("denied", "deadline", "budget", "zero", "incomplete"):
            assert "assess" not in calls, kind


def test_ordinary_a6_retained_source_filter_precedes_candidate_cap():
    import time
    from agent.es.arc_request_budget import ArcRequestBudget, bind_arc_budget
    from agent.es.evidence_core.arc_relax_shadow import StrictSliceCounts, prepare_low_volume_pilot
    from agent.es.evidence_core.arc_tighten_shadow import CandidatePressure
    from agent.es.evidence_core.builder import collect_snippets
    from agent.es.evidence_core.models import EvidenceBuildConfig
    from agent.es.evidence_core.parser import parse_es_hits
    from agent.es.evidence_core.arc_ordinary_a6_selection import select_same_round_a6

    excluded = _hit()
    excluded["_id"] = "EXCLUDED-SOURCE"
    excluded["_source"]["uuid"] = "EXCLUDED-UUID"
    excluded["_source"]["multidim_event_json"][0]["evidence_snippets"] = [
        {"text": "加薩 醫療 EXCLUDED-FIRST", "event_ids": ["E1"]},
        {"text": "加薩 醫療 EXCLUDED-SECOND", "event_ids": ["E1"]},
    ]
    hits, _ = parse_es_hits([excluded, _hit()], query_for_snippet="PRIVATE-QUERY",
                            config=EvidenceBuildConfig())
    counts = StrictSliceCounts()
    baseline = collect_snippets(hits, date_from="2023-08-24", date_to="2023-08-24",
                                term_groups=GROUPS, min_groups_required=None,
                                arc_counts=counts)
    assert len(baseline) == 1 and baseline[0].source_hit_ordinal == 1
    pressure = CandidatePressure("eq", 2, 2)
    with bind_arc_budget((ArcRequestBudget(), 1)):
        # The existing unfiltered pilot must keep its original selection.
        observation, _, candidates, status = prepare_low_volume_pilot(
            hits, baseline, GROUPS, counts=counts, pressure=pressure,
            original_question=QUESTION, date_from="2023-08-24",
            date_to="2023-08-24", allowed_years=None)
    assert status == "pilot_candidate_prepared"
    assert len(candidates) == 2
    assert all(row.source_hit_ordinal == 0 for row in candidates)
    calls = []

    def assess(batch):
        calls.append(batch)
        assert len(batch.passages) == 1
        assert batch.passages[0].source_id == "PRIVATE-ES-ID"
        assert "RELEVANT-SECRET" in batch.passages[0].text
        return ((1, True, True),)

    budget = ArcRequestBudget()
    with bind_arc_budget((budget, 1)):
        result = select_same_round_a6(
            hits=hits, baseline=baseline, groups=GROUPS, counts=counts,
            pressure=pressure, question=QUESTION, date_from="2023-08-24",
            date_to="2023-08-24", index="news_test",
            source_ids=("EXCLUDED-SOURCE", "PRIVATE-ES-ID"),
            deadline=time.monotonic()+120, authorize=lambda batch: True,
            assess=assess)
    assert len(calls) == 1 and len(result) == 2
    assert result[:1] == baseline
    assert result[1].source_hit_ordinal == 1
    assert budget.snapshot()[0].llm_calls == 1


def _ordinary_a6_final_fixture(monkeypatch):
    from agent.es.arc_request_budget import ArcRequestBudget, bind_arc_budget
    from agent.es.arc_review_scope import capture_primary_review, make_final_review_input
    from agent.es.date_refill import refill_date_filtered_evidence

    _clean(monkeypatch)
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    for flag in ("SRAF_ARC_RELAX", "SRAF_ARC_STRATEGY", "SRAF_ARC_REVIEW_SCOPE"):
        monkeypatch.setenv(flag, "shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW_VERIFIED_INDEX", "news_test")
    response = {"timed_out": False, "_shards": {"total": 1, "successful": 1, "failed": 0},
                "hits": {"total": {"relation": "eq", "value": 1}, "hits": [_hit()]}}
    body = {"size": 1, "query": {"match_all": {}}}
    receipts = []
    budget = ArcRequestBudget()
    with bind_arc_budget((budget, 1)):
        # Synthetic response exercises the private receipt contract, not ES IO.
        capture_primary_review(index="news_test", body=body, response=response,
                               real_client=True, sink=receipts)
    assert len(receipts) == 1
    scope = make_final_review_input(receipts[0], question=QUESTION, groups=GROUPS,
                date_from="2023-08-24", date_to="2023-08-24", manual=False)
    assert scope is not None
    captured = {}

    def build(raw):
        return build_hits_and_evidence(raw, date_from="2023-08-24", date_to="2023-08-24",
            effective_terms=["加薩", "停火", "人道援助"], term_groups=GROUPS,
            query_for_snippet="PRIVATE-QUERY", original_question=QUESTION,
            include_source_hit_ordinal=True)

    def unexpected_page(_):
        raise AssertionError("complete one-page fixture must not refill")

    refill_date_filtered_evidence(body=body, first_response=response, requested_size=1,
        search_next=unexpected_page, build_evidence=build,
        observe_final=lambda **kwargs: captured.update(kwargs))
    assert len(captured["selected_evidence"]) == 1
    return scope, budget, captured


def test_ordinary_a6_bound_to_exact_actual_refill_projection(monkeypatch):
    import time
    from agent.es.arc_request_budget import bind_arc_budget
    from agent.es.arc_ordinary_a6_binding import apply_bound_ordinary_a6

    scope, budget, captured = _ordinary_a6_final_fixture(monkeypatch)
    baseline = captured["selected_evidence"]
    calls = []

    def authorize(batch):
        calls.append("authorize")
        assert batch.question == QUESTION and batch.index == "news_test"
        assert batch.date_from == batch.date_to == "2023-08-24"
        assert batch.passages[0].source_id == "PRIVATE-ES-ID"
        return True

    def assess(batch):
        calls.append("assess")
        assert "RELEVANT-SECRET" in batch.passages[0].text
        return ((1, True, True),)

    with bind_arc_budget((budget, 1)):
        result = apply_bound_ordinary_a6(scope, **captured,
            query_for_snippet="PRIVATE-QUERY", deadline=time.monotonic()+120,
            authorize=authorize, assess=assess)
    assert calls == ["authorize", "assess", "authorize"]
    assert len(result) == 2 and len(baseline) == 1
    assert result[0] is baseline[0]
    assert result[1]["__sraf_source_hit_ordinal"] == 0
    assert result[1]["match_policy"] == "adaptive_two_axis"
    assert budget.snapshot()[0].slices == 2
    assert budget.snapshot()[0].llm_calls == 1


def test_ordinary_a6_final_binding_rejects_mismatches_before_assessment(monkeypatch):
    import copy
    import time
    from agent.es.arc_request_budget import ArcUnits, bind_arc_budget
    from agent.es.arc_ordinary_a6_binding import apply_bound_ordinary_a6

    for kind in ("body", "response", "raw_copy", "source", "ordinal",
                 "text", "event", "multi_page", "partial", "count",
                 "lower_bound", "budget", "off", "overlap"):
        scope, budget, captured = _ordinary_a6_final_fixture(monkeypatch)
        baseline = captured["selected_evidence"]
        if kind == "body":
            captured["body"] = copy.deepcopy(captured["body"])
        elif kind == "response":
            captured["first_response"] = copy.deepcopy(captured["first_response"])
        elif kind == "raw_copy":
            captured["raw"] = copy.deepcopy(captured["raw"])
        elif kind == "source":
            captured["raw"][0]["_id"] = "OTHER"
        elif kind == "ordinal":
            captured["selected"][0]["__sraf_source_hit_ordinal"] = 1
        elif kind == "text":
            baseline[0]["text"] += " TAMPERED"
        elif kind == "event":
            baseline[0]["event_ids"] = ["E2"]
        elif kind == "multi_page":
            captured["meta"]["pages_fetched"] = 2
        elif kind == "partial":
            captured["meta"]["incomplete_due_to_scan_limit"] = True
        elif kind == "count":
            captured["meta"]["candidates_unique"] = 2
        elif kind == "lower_bound":
            captured["first_response"]["hits"]["total"]["relation"] = "gte"
        elif kind == "budget":
            assert budget.reserve(1, ArcUnits(slices=4))
        elif kind == "off":
            monkeypatch.setenv("SRAF_ARC_MODE", "off")
        elif kind == "overlap":
            monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "1")

        def unexpected(_):
            raise AssertionError("invalid receipt must not reach callback")

        calls = []
        def callback(batch):
            calls.append(batch)
            return unexpected(batch)

        with bind_arc_budget((budget, 1)):
            result = apply_bound_ordinary_a6(scope, **captured,
                query_for_snippet="PRIVATE-QUERY", deadline=time.monotonic()+120,
                authorize=callback, assess=callback)
        assert result is baseline, kind
        assert not calls, kind


def test_ordinary_a6_final_binding_rechecks_after_assessment(monkeypatch):
    import time
    from agent.es.arc_request_budget import bind_arc_budget
    from agent.es.arc_ordinary_a6_binding import apply_bound_ordinary_a6

    for kind in ("receipt_mutated", "feature_revoked"):
        scope, budget, captured = _ordinary_a6_final_fixture(monkeypatch)
        baseline = captured["selected_evidence"]
        calls = []

        def assess(batch):
            calls.append(batch)
            if kind == "receipt_mutated":
                captured["body"]["query"] = {"term": {"other": "value"}}
            else:
                monkeypatch.setenv("SRAF_ARC_MODE", "off")
            return ((1, True, True),)

        with bind_arc_budget((budget, 1)):
            result = apply_bound_ordinary_a6(scope, **captured,
                query_for_snippet="PRIVATE-QUERY", deadline=time.monotonic()+120,
                authorize=lambda batch: True, assess=assess)
        assert len(calls) == 1 and result is baseline, kind


def test_ordinary_a6_https_dual_verdict_contract_and_single_call(monkeypatch):
    import time
    from agent.es.arc_request_budget import bind_arc_budget
    from agent.es import arc_semantic_review_transport as shared
    from agent.es.arc_ordinary_a6_transport import apply_bound_ordinary_a6_https

    scope, budget, captured = _ordinary_a6_final_fixture(monkeypatch)
    monkeypatch.setenv("SRAF_ARC_REVIEW", "shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW_EGRESS", "approved")
    monkeypatch.setenv("SRAF_ARC_REVIEW_ENDPOINT", "https://review.example.invalid/api/chat")
    monkeypatch.setenv("SRAF_ARC_REVIEW_MODEL", "synthetic-model")
    monkeypatch.delenv("SRAF_ARC_REVIEW_CA_FILE", raising=False)
    calls = []
    policy_calls = []

    class Response:
        status_code = 200
        headers = {"Content-Encoding": "identity"}
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def iter_content(self, chunk_size):
            yield json.dumps({"done": True, "message": {"role": "assistant",
                "content": '[{"ordinal":1,"entity":true,"facet":true}]'}}).encode()

    class Session:
        trust_env = True
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def post(self, url, **kw):
            calls.append((url, kw))
            assert self.trust_env is False
            return Response()

    monkeypatch.setattr(shared.requests, "Session", Session)

    def policy(**kw):
        policy_calls.append(kw)
        assert kw["task"] == "ordinary_a6_dual_verdict"
        assert kw["batch"].passages[0].source_id == "PRIVATE-ES-ID"
        assert kw["endpoint"] == "https://review.example.invalid/api/chat"
        assert kw["model"] == "synthetic-model"
        assert kw["verify"] is True
        return True

    with bind_arc_budget((budget, 1)):
        result = apply_bound_ordinary_a6_https(scope, **captured,
            query_for_snippet="PRIVATE-QUERY", deadline=time.monotonic()+120,
            check_a6_egress=policy)
    assert len(result) == 2 and result[0] is captured["selected_evidence"][0]
    assert len(calls) == 1 and len(policy_calls) == 3
    assert budget.snapshot()[0].llm_calls == 1
    _, kw = calls[0]
    assert kw["allow_redirects"] is False and kw["verify"] is True
    assert kw["stream"] is True and kw["timeout"] == (3, 15)
    assert kw["headers"] == {"Accept-Encoding": "identity"}
    data = json.loads(kw["json"]["messages"][1]["content"])
    assert data["entity"] == ["加薩"]
    assert data["passages"][0]["facet"] == ["醫療"]
    assert "RELEVANT-SECRET" in data["passages"][0]["text"]
    assert "PRIVATE-ES-ID" not in kw["json"]["messages"][1]["content"]


def test_ordinary_a6_https_abstains_on_transport_or_policy_failure(monkeypatch):
    import time
    from agent.es.arc_request_budget import bind_arc_budget
    from agent.es import arc_ordinary_a6_transport as transport

    for kind in ("missing_policy", "denied", "unapproved", "http", "endpoint_changed",
                 "revoked", "negative_entity", "negative_facet", "invalid", "timeout"):
        scope, budget, captured = _ordinary_a6_final_fixture(monkeypatch)
        monkeypatch.setenv("SRAF_ARC_REVIEW", "shadow")
        monkeypatch.setenv("SRAF_ARC_REVIEW_EGRESS",
                           "denied" if kind == "unapproved" else "approved")
        monkeypatch.setenv("SRAF_ARC_REVIEW_ENDPOINT",
            "http://review.example.invalid/api/chat" if kind == "http"
            else "https://review.example.invalid/api/chat")
        monkeypatch.setenv("SRAF_ARC_REVIEW_MODEL", "synthetic-model")
        calls = []

        def request(*args, **kwargs):
            calls.append(True)
            if kind == "endpoint_changed":
                monkeypatch.setenv("SRAF_ARC_REVIEW_MODEL", "changed")
            if kind == "timeout":
                raise TimeoutError("private exception")
            if kind == "invalid":
                return '[{"ordinal":1,"entity":1,"facet":true}]'
            return json.dumps([{"ordinal": 1, "entity": kind != "negative_entity",
                                "facet": kind != "negative_facet"}])

        monkeypatch.setattr(transport, "_request_review_content", request)

        def policy(**kw):
            return kind != "denied" and not (kind == "revoked" and calls)

        with bind_arc_budget((budget, 1)):
            result = transport.apply_bound_ordinary_a6_https(scope, **captured,
                query_for_snippet="PRIVATE-QUERY", deadline=time.monotonic()+120,
                check_a6_egress=None if kind == "missing_policy" else policy)
        assert result is captured["selected_evidence"], kind
        if kind in ("missing_policy", "denied", "unapproved", "http"):
            assert not calls and budget.snapshot()[0].llm_calls == 0, kind
        else:
            assert len(calls) == 1 and budget.snapshot()[0].llm_calls == 1, kind


def test_ordinary_a6_dual_verdict_parser_rejects_partial_duplicate_or_extra_fields():
    from agent.es.arc_ordinary_a6_transport import _verdicts
    assert _verdicts('[{"ordinal":1,"entity":true,"facet":false}]', 1) == ((1, True, False),)
    for raw in ('[]', '[{"ordinal":true,"entity":true,"facet":true}]',
                '[{"ordinal":1,"entity":true,"entity":false,"facet":true}]',
                '[{"ordinal":1,"entity":true,"facet":true,"reason":"extra"}]',
                '[{"ordinal":2,"entity":true,"facet":true}]',
                '[{"ordinal":1,"entity":"true","facet":true}]'):
        assert _verdicts(raw, 1) is None
    assert _verdicts('[{"ordinal":1,"entity":true,"facet":true}]', 2) is None
    assert _verdicts('[{"ordinal":1,"entity":true,"facet":true},'
                     '{"ordinal":1,"entity":true,"facet":true}]', 2) is None


def test_ordinary_a6_real_search_tool_refill_and_request_lifetime(monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor
    from agent.data_agent import runtime
    from agent.es.arc_request_budget import current_arc_budget
    from agent.es.arc_review_scope import capture_primary_review
    from agent.es import arc_ordinary_a6_transport as transport
    from agent.tools_es import search_news
    from agent.tools_es.common import bind_requirement_acceptance

    _clean(monkeypatch)
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    for name in ("SRAF_ARC_REVIEW_SCOPE", "SRAF_ARC_STRATEGY", "SRAF_ARC_REVIEW",
                 "SRAF_ARC_LLM_PRIORITY", "SRAF_ARC_BILINGUAL"):
        monkeypatch.setenv(name, "shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW_VERIFIED_INDEX", "news_test")
    monkeypatch.setenv("SRAF_ARC_REVIEW_EGRESS", "approved")
    monkeypatch.setenv("SRAF_ARC_REVIEW_ENDPOINT", "https://review.example.invalid/api/chat")
    monkeypatch.setenv("SRAF_ARC_REVIEW_MODEL", "synthetic-model")
    monkeypatch.delenv("SRAF_ARC_REVIEW_CA_FILE", raising=False)
    monkeypatch.setattr(search_news, "resolve_index", lambda _: "news_test")
    monkeypatch.setattr(search_news, "compute_effective_terms",
        lambda _: (["加薩", "停火", "人道援助"], {}, False, [],
                   ["加薩", "停火", "人道援助"], GROUPS))
    monkeypatch.setattr(search_news, "build_main_query_body",
                        lambda *a, **kw: {"size": 1, "query": {"match_all": {}}})
    monkeypatch.setattr(search_news, "native_frequency_enabled", lambda: False)
    requests = []
    policies = []
    saved_tools = []
    scopes = []

    def search(body, *, index, **kw):
        response = {"timed_out": False,
                    "_shards": {"total": 1, "successful": 1, "failed": 0},
                    "hits": {"total": {"relation": "eq", "value": 1}, "hits": [_hit()]}}
        if "arc_review_receipts" in kw:
            capture_primary_review(index=index, body=body, response=response,
                                   real_client=True, sink=kw["arc_review_receipts"])
        return response

    def request(*a, **kw):
        requests.append(kw)
        return '[{"ordinal":1,"entity":true,"facet":true}]'

    def policy(**kw):
        policies.append(kw)
        assert kw["task"] == "ordinary_a6_dual_verdict"
        assert kw["batch"].question == QUESTION
        assert kw["batch"].passages[0].source_id == "PRIVATE-ES-ID"
        return True

    def forbidden(*a, **kw):
        raise AssertionError("A6 must not fall back to another model task")

    monkeypatch.setattr(search_news, "_safe_es_search", search)
    monkeypatch.setattr(transport, "_request_review_content", request)
    monkeypatch.setattr(search_news, "observe_allocated_llm", forbidden)
    monkeypatch.setattr(search_news, "observe_bilingual_proposal", forbidden)

    def make_agent(mode):
        tool = bind_requirement_acceptance(search_news.ESSearchNews())
        saved_tools.append(tool)
        scopes.append(current_arc_budget())

        class Agent:
            def run(self, _):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    result = pool.submit(tool.forward, query="PRIVATE-QUERY", size=1,
                        date_from="2023-08-24", date_to="2023-08-24").result()
                    assert pool.submit(current_arc_budget).result() is None
                return {"payload": result}
        return Agent()

    monkeypatch.setattr(runtime, "build_agent", make_agent)
    result = runtime.run_data_agent("rewritten", mode="report", question_raw=QUESTION,
        trace={}, _arc_a6_policy=policy, _arc_review_policy=forbidden,
        _arc_review_deadline_monotonic=time.monotonic()+120)
    assert len(requests) == 1 and len(policies) == 3
    assert len(result["hits"]) == 1 and len(result["evidence_snippets"]) == 2
    assert result["evidence_snippets"][-1]["match_policy"] == "adaptive_two_axis"
    assert result["evidence_snippets"][-1]["weak_evidence"] is True
    assert len(result["evidence_snippets_strong"]) == 1
    assert len(result["evidence_snippets_weak"]) == 1
    assert "__sraf_source_hit_ordinal" not in result["evidence_snippets"][-1]
    assert "__sraf_block_index" not in result["evidence_snippets"][-1]
    assert scopes[0][0].snapshot()[0].llm_calls == 1
    assert scopes[0][0].snapshot()[0].slices == 2

    # A stale tool instance retains no active grant after Data Agent exit.
    with ThreadPoolExecutor(max_workers=1) as pool:
        stale = pool.submit(saved_tools[0].forward, query="PRIVATE-QUERY", size=1,
            date_from="2023-08-24", date_to="2023-08-24").result()
    assert len(stale["evidence_snippets"]) == 1
    assert len(requests) == 1 and len(policies) == 3


def test_ordinary_a6_refill_private_opt_in_and_denial_preserve_baseline(monkeypatch):
    import time
    from agent.es.arc_request_budget import bind_arc_budget
    from agent.es import arc_ordinary_a6_transport as transport
    from agent.tools_es.date_refill import refill_date_filtered_evidence

    for kind in ("absent", "denied", "approved"):
        scope, budget, captured = _ordinary_a6_final_fixture(monkeypatch)
        monkeypatch.setenv("SRAF_ARC_REVIEW", "shadow")
        monkeypatch.setenv("SRAF_ARC_REVIEW_EGRESS", "approved")
        monkeypatch.setenv("SRAF_ARC_REVIEW_ENDPOINT", "https://review.example.invalid/api/chat")
        monkeypatch.setenv("SRAF_ARC_REVIEW_MODEL", "synthetic-model")
        requests = []
        def request(*a, **kw):
            requests.append(kw)
            return '[{"ordinal":1,"entity":true,"facet":true}]'
        monkeypatch.setattr(transport, "_request_review_content", request)

        def build(raw):
            return build_hits_and_evidence(raw, date_from="2023-08-24",
                date_to="2023-08-24", effective_terms=["加薩", "停火", "人道援助"],
                term_groups=GROUPS, query_for_snippet="PRIVATE-QUERY",
                original_question=QUESTION, include_source_hit_ordinal=True)
        def no_page(_):
            raise AssertionError("complete first response")
        args = dict(body=captured["body"], first_response=captured["first_response"],
                    requested_size=1, search_next=no_page, build_evidence=build)
        baseline = refill_date_filtered_evidence(**args)
        # Keep diagnostic scans out of the replay's bounded allowance, as
        # the actual ESSearchNews private A6 path does.
        def build_baseline(raw):
            with bind_arc_budget(None):
                return build(raw)
        args["build_evidence"] = build_baseline
        with bind_arc_budget((budget, 1)):
            result = refill_date_filtered_evidence(**args, arc_review_scope=scope,
                _arc_a6_policy=None if kind == "absent" else lambda **kw: kind == "approved",
                _arc_a6_query_for_snippet="PRIVATE-QUERY",
                _arc_review_deadline_monotonic=time.monotonic()+120)
        if kind != "approved":
            assert result == baseline, kind
            assert not requests, kind
        else:
            assert len(requests) == 1
            assert result[0] == baseline[0] and result[3] == baseline[3]
            assert result[1][:-1] == baseline[1]
            assert result[1][-1]["match_policy"] == "adaptive_two_axis"
            assert result[2] == sum(bool(e.get("synonym_hits")) for e in result[1])


def test_optional_https_actual_attempt_and_usage_observation(monkeypatch):
    from agent.arc_ordinary_resource_metrics import OrdinaryResourceMeasurement, bind_measurement
    from agent.es import arc_semantic_review_transport as shared
    import pytest

    approved = shared._ApprovedEndpoint("https://review.example.invalid/api/chat",
        "synthetic-model", "news_test", True)
    for kind in ("a6_semantic_https", "a8_semantic_https"):
        for scenario in ("valid", "invalid_message", "missing_usage", "bad_counts", "timeout"):
            calls = []
            envelope = {"done": True, "message": {"role": "assistant", "content": "ok"}}
            if scenario != "missing_usage":
                envelope.update(prompt_eval_count=12, eval_count=3)
            if scenario == "bad_counts":
                envelope.update(prompt_eval_count=True, eval_count=-1)
            if scenario == "invalid_message":
                envelope["message"]["role"] = "user"

            class Response:
                status_code = 200
                headers = {"Content-Encoding": "identity"}
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    return False
                def iter_content(self, chunk_size):
                    yield json.dumps(envelope).encode()

            class Session:
                trust_env = True
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    return False
                def post(self, *args, **kwargs):
                    calls.append(True)
                    if scenario == "timeout":
                        raise shared.requests.Timeout("synthetic")
                    return Response()

            monkeypatch.setattr(shared.requests, "Session", Session)
            collector = OrdinaryResourceMeasurement()
            with bind_measurement(collector):
                if scenario == "timeout":
                    with pytest.raises(shared.requests.Timeout):
                        shared._request_review_content(approved, system_prompt="system",
                            user_payload="synthetic", adapter_kind=kind)
                else:
                    result = shared._request_review_content(approved, system_prompt="system",
                        user_payload="synthetic", adapter_kind=kind)
                    assert result == (None if scenario == "invalid_message" else "ok")
            record = collector.seal("returned")
            assert record["schema"] == "sraf_arc_ordinary_resource_v2"
            assert len(calls) == 1 and record["adapter_attempts"][kind] == 1
            assert sum(record["adapter_attempts"].values()) == 1
            known = scenario in ("valid", "invalid_message")
            for key, value in (("prompt_eval_count", 12), ("eval_count", 3)):
                assert record["ollama_reported_usage"][key] == {
                    "known_attempts": int(known), "observed_sum": value if known else None}
            assert record["complete_transport_totals"] is False


def test_a6_denied_policy_does_not_increment_transport_observation(monkeypatch):
    import time
    from agent.arc_ordinary_resource_metrics import OrdinaryResourceMeasurement, bind_measurement
    from agent.es.arc_request_budget import bind_arc_budget
    from agent.es import arc_ordinary_a6_transport as transport
    scope, budget, captured = _ordinary_a6_final_fixture(monkeypatch)
    monkeypatch.setenv("SRAF_ARC_REVIEW", "shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW_EGRESS", "approved")
    monkeypatch.setenv("SRAF_ARC_REVIEW_ENDPOINT", "https://review.example.invalid/api/chat")
    monkeypatch.setenv("SRAF_ARC_REVIEW_MODEL", "synthetic-model")
    collector = OrdinaryResourceMeasurement()
    calls = []

    def forbidden(*args, **kwargs):
        calls.append(True)
        raise AssertionError("denied policy must not reach transport")

    monkeypatch.setattr(transport, "_request_review_content", forbidden)
    with bind_measurement(collector), bind_arc_budget((budget, 1)):
        result = transport.apply_bound_ordinary_a6_https(scope, **captured,
            query_for_snippet="PRIVATE-QUERY", deadline=time.monotonic()+120,
            check_a6_egress=lambda **kw: False)
    assert result is captured["selected_evidence"] and not calls
    assert sum(collector.seal("returned")["adapter_attempts"].values()) == 0


def _a9_frozen_report_fixture(monkeypatch):
    import time
    from agent.es.evidence_core import arc_a9_frozen_report_pair as pair
    from agent.es.evidence_core.arc_a9_isolated_replay import _run_child
    import agent.report_agent as report

    _clean(monkeypatch)
    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "120")
    monkeypatch.setenv("REPORT_EV_FIELD_SELECTOR_MODE", "llm")
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "on")
    # Use the actual sanitized child process boundary, not an in-process
    # imitation that inherits unrelated pytest/request-local state.
    monkeypatch.setattr(pair, "_run_child", _run_child)

    def forbidden(*a, **kw):
        raise AssertionError("ambient report provider must not be used")
    monkeypatch.setattr(report, "call_llm", forbidden)
    case = {"question": QUESTION, "query": "PRIVATE-QUERY",
            "groups": [sorted(g) for g in GROUPS],
            "date_from": "2023-08-24", "date_to": "2023-08-24",
            "response": {"timed_out": False,
                         "_shards": {"total": 1, "successful": 1, "failed": 0},
                         "hits": {"total": {"relation": "eq", "value": 1},
                                  "hits": [_hit()]}}}
    return pair, case, time.monotonic() + 120


def test_a9_frozen_report_pair_real_synthesis_with_explicit_callback(monkeypatch):
    pair, case, deadline = _a9_frozen_report_fixture(monkeypatch)
    calls, grants, workers = [], [], []
    actual_worker = pair._run_child

    def capture_worker(frozen, pilot, *, timeout):
        workers.append((pilot, frozen == case, 0 < timeout <= 60))
        return actual_worker(frozen, pilot, timeout=timeout)

    monkeypatch.setattr(pair, "_run_child", capture_worker)

    def authorize(**kw):
        grants.append(kw)
        return True

    def generate(prompt, **kw):
        calls.append((json.loads(prompt), kw))
        return "合成測試報告 [1]"

    result = pair.run_frozen_report_pair(case, authorize=authorize,
                                         report_call=generate, deadline=deadline)
    assert result is not None
    assert workers == [(False, True, True), (True, True, True)]
    assert len(calls) == 2 and len(grants) == 6
    assert [g["arm"] for g in grants] == [
        "baseline", "baseline", "candidate", "candidate", "baseline", "candidate"]
    assert all(g["fixture_digest"] == result["fixture_digest"] for g in grants)
    assert all("agg" not in prompt and prompt["q"] == prompt["q0"] == QUESTION
               for prompt, kw in calls)
    assert all("固定證據離線策略比較" in kw["system_prompt"] for prompt, kw in calls)
    assert all("PRIVATE-QUERY" not in json.dumps(prompt) for prompt, kw in calls)
    assert [len(prompt["ev"]) for prompt, kw in calls] == [1, 2]
    for arm, count in (("baseline", 1), ("candidate", 2)):
        report = result["reports"][arm]
        assert len(report["citations"]) == count
        assert report["answer"].startswith("⚠️ 固定證據離線策略比較")
        usage = result["synthesis_observations"][arm]
        assert usage["report_callback_attempts"] == 1
        assert usage["provider_calls"] is None and usage["prompt_tokens"] is None
    assert result["candidate_policy"] == "offline_heuristic_not_live_semantic_a6"
    assert result["live_retrieval"] is False and result["production_authorized"] is False


def test_a9_frozen_report_pair_fails_closed_without_partial_reports(monkeypatch):
    for kind in ("denied", "revoked", "late_revocation", "bad_answer",
                 "config_changed", "expired", "worker_failure", "enabled"):
        pair, case, deadline = _a9_frozen_report_fixture(monkeypatch)
        calls, grants = [], []

        def authorize(**kw):
            grants.append(kw["arm"])
            if kind == "denied":
                return False
            if kind == "revoked" and kw["arm"] == "candidate":
                return False
            if kind == "late_revocation" and len(grants) >= 5:
                return False
            return True

        def generate(prompt, **kw):
            calls.append(prompt)
            if kind == "config_changed":
                monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "1")
            return "" if kind == "bad_answer" else "合成測試報告 [1]"

        if kind == "expired":
            deadline = 0
        elif kind == "worker_failure":
            monkeypatch.setattr(pair, "_run_child",
                                lambda *a, **kw: (None, "isolated_worker_failed"))
        elif kind == "enabled":
            monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
        result = pair.run_frozen_report_pair(case, authorize=authorize,
                                             report_call=generate, deadline=deadline)
        assert result is None, kind
        expected = (2 if kind == "late_revocation" else
                    1 if kind in ("revoked", "bad_answer", "config_changed") else 0)
        assert len(calls) == expected, kind


def test_a9_frozen_semantic_report_pair_uses_actual_selection_core(monkeypatch):
    for verdict, expected in (((1, True, True), 2), ((1, True, False), 1),
                              ((1, False, True), 1), ((1, False, False), 1)):
        pair, case, deadline = _a9_frozen_report_fixture(monkeypatch)
        semantic_calls, grants, report_calls = [], [], []

        def authorize_a6(**kw):
            grants.append(kw)
            batch = kw["batch"]
            assert batch.question == QUESTION
            assert batch.index == "news_test"
            assert batch.passages[0].source_id == "PRIVATE-ES-ID"
            assert "RELEVANT-SECRET" in batch.passages[0].text
            return True

        def assess(batch):
            semantic_calls.append(batch)
            return (verdict,)

        def generate(prompt, **kw):
            report_calls.append(json.loads(prompt))
            return "合成測試報告 [1]"

        result = pair.run_frozen_report_pair(case, authorize=lambda **kw: True,
            report_call=generate, deadline=deadline,
            authorize_a6=authorize_a6, assess_a6=assess)
        assert result is not None
        assert len(semantic_calls) == 1 and len(grants) >= 3
        assert all(g["batch"] is semantic_calls[0] for g in grants)
        assert all(g["fixture_digest"] == result["fixture_digest"] for g in grants)
        assert [len(r["ev"]) for r in report_calls] == [1, expected]
        assert len(result["reports"]["candidate"]["citations"]) == expected
        assert result["candidate_policy"] == "frozen_ordinary_a6_dual_verdict_callback"
        assert result["semantic_callback_attempts"] == 1
        assert result["semantic_provider_calls"] is None
        assert result["production_authorized"] is False


def test_a9_frozen_semantic_report_pair_distinguishes_invalid_experiment(monkeypatch):
    for kind in ("denied", "revoked", "invalid", "exception", "missing_callback",
                 "late_revoke", "mixed_index", "bad_baseline"):
        pair, case, deadline = _a9_frozen_report_fixture(monkeypatch)
        policy_calls, semantic_calls, report_calls = [], [], []

        def authorize_a6(**kw):
            policy_calls.append(True)
            if kind == "denied":
                return False
            if kind == "revoked" and len(policy_calls) >= 2:
                return False
            if kind == "late_revoke" and report_calls:
                return False
            return True

        def assess(batch):
            semantic_calls.append(batch)
            if kind == "exception":
                raise RuntimeError("PRIVATE-FAILURE")
            return ((1, True, 1),) if kind == "invalid" else ((1, True, True),)

        def generate(prompt, **kw):
            report_calls.append(prompt)
            return "合成測試報告 [1]"

        if kind == "mixed_index":
            import copy
            extra = copy.deepcopy(case["response"]["hits"]["hits"][0])
            extra["_index"] = "other"
            extra["_id"] = "other-id"
            case["response"]["hits"]["hits"].append(extra)
            case["response"]["hits"]["total"]["value"] = 2
        if kind == "bad_baseline":
            actual_worker = pair._run_child
            def worker(*a, **kw):
                rows, status = actual_worker(*a, **kw)
                if rows:
                    rows[0]["subject"] = "TAMPERED"
                return rows, status
            monkeypatch.setattr(pair, "_run_child", worker)
        result = pair.run_frozen_report_pair(case, authorize=lambda **kw: True,
            report_call=generate, deadline=deadline,
            authorize_a6=authorize_a6, assess_a6=None if kind == "missing_callback" else assess)
        assert result is None, kind
        assert len(report_calls) == (1 if kind == "late_revoke" else 0), kind
        assert len(semantic_calls) == (1 if kind in ("revoked", "invalid", "exception",
                                                     "late_revoke") else 0), kind


def test_a9_frozen_semantic_pair_https_adapter_contract_and_usage(monkeypatch):
    """Exercise real payload/envelope/verdict code at a synthetic Session boundary.

    No actual remote service or production endpoint grant is created here.
    The trusted callback is deliberately test-only.
    """
    from agent.es.evidence_core.arc_a9_attempt_observation import observe_frozen_attempt_with_adapters
    from agent.es import arc_semantic_review_transport as shared
    from agent.es import arc_ordinary_a6_transport as a6

    for kind in ("approved", "negative", "malformed", "timeout", "encoded",
                 "denied", "revoked", "missing_usage"):
        pair, case, deadline = _a9_frozen_report_fixture(monkeypatch)
        posts, reports, grants = [], [], []
        endpoint = shared._ApprovedEndpoint("https://review.example.invalid/api/chat",
                                            "synthetic-model", "news_test", True)
        verdict = [{"ordinal": 1, "entity": True, "facet": kind != "negative"}]
        if kind == "malformed":
            verdict[0]["entity"] = 1
        envelope = {"done": True, "message": {"role": "assistant",
                    "content": json.dumps(verdict)}}
        if kind != "missing_usage":
            envelope.update(prompt_eval_count=21, eval_count=8)

        class Response:
            status_code = 200
            headers = {"Content-Encoding": "gzip" if kind == "encoded" else "identity"}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def iter_content(self, chunk_size):
                if kind == "encoded":
                    raise AssertionError("encoded response must not be read")
                yield json.dumps(envelope).encode("utf-8")

        class Session:
            trust_env = True
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def post(self, url, **kwargs):
                assert self.trust_env is False
                assert url == endpoint.url
                assert kwargs["allow_redirects"] is False and kwargs["verify"] is True
                assert kwargs["stream"] is True and kwargs["timeout"] == (3, 15)
                assert kwargs["headers"] == {"Accept-Encoding": "identity"}
                payload = kwargs["json"]
                assert payload["model"] == endpoint.model and payload["stream"] is False
                assert payload["messages"][0]["content"] == a6._SYSTEM
                user = json.loads(payload["messages"][1]["content"])
                assert user["question"] == QUESTION
                assert set(user) == {"question", "entity", "date_from", "date_to", "passages"}
                assert len(user["passages"]) == 1
                assert set(user["passages"][0]) == {"ordinal", "text", "facet"}
                assert "RELEVANT-SECRET" in user["passages"][0]["text"]
                assert "PRIVATE-ES-ID" not in json.dumps(payload)
                posts.append(True)
                if kind == "timeout":
                    raise shared.requests.Timeout("synthetic")
                return Response()

        monkeypatch.setattr(shared.requests, "Session", Session)

        def authorize_a6(**kw):
            grants.append(kw)
            return kind != "denied" and not (kind == "revoked" and posts)

        def assess(batch):
            # A real transport/parser composition with no external network.
            assert batch is grants[0]["batch"]
            payload = a6._payload(batch)
            assert payload is not None
            raw = shared._request_review_content(endpoint, system_prompt=a6._SYSTEM,
                user_payload=payload, adapter_kind="a6_semantic_https")
            return a6._verdicts(raw, len(batch.passages))

        def generate(prompt, **kw):
            reports.append(json.loads(prompt))
            return "合成測試報告 [1]"

        observed = observe_frozen_attempt_with_adapters(
            case, mode="nonzero", authorize=lambda **kw: True,
            report_call=generate, deadline=deadline,
            authorize_a6=authorize_a6, assess_a6=assess)
        assert observed is not None
        result = observed["pair"]
        adapters = observed["adapter_observation"]
        record = adapters["callbacks"]["semantic"]
        expected_posts = int(kind != "denied")
        assert len(posts) == expected_posts
        if kind == "denied":
            assert record is None
        else:
            assert record["adapter_attempts"]["a6_semantic_https"] == expected_posts
            assert sum(record["adapter_attempts"].values()) == expected_posts
            known = kind in ("approved", "negative", "malformed", "revoked")
            for key, amount in (("prompt_eval_count", 21), ("eval_count", 8)):
                assert record["ollama_reported_usage"][key] == {
                    "known_attempts": int(known), "observed_sum": amount if known else None}
        assert "RELEVANT-SECRET" not in json.dumps(adapters)
        assert adapters["complete_transport_totals"] is False
        if kind in ("approved", "negative", "missing_usage"):
            assert result is not None
            assert [len(r["ev"]) for r in reports] == [1, 1 if kind == "negative" else 2]
            assert result["semantic_provider_calls"] is None
            assert result["production_authorized"] is False
        else:
            assert result is None and reports == [], kind


def _zero_baseline_fixture():
    from test_sraf_bounded_evidence_rescue import _hit as hit
    rows = [hit(["美國 政策"], uuid="PRIVATE-A", docid="1"),
            hit(["美國 出口管制"], uuid="PRIVATE-B", docid="2"),
            hit(["政策 出口管制 UNANCHORED"], uuid="PRIVATE-C", docid="3")]
    return {"question": "主題：美國\n請分析政策及出口管制",
            "query": "美國 政策 出口管制",
            "groups": [["美國"], ["政策"], ["出口管制"]],
            "date_from": "2023-08-24", "date_to": "2023-08-24",
            "response": {"timed_out": False,
                         "_shards": {"total": 1, "successful": 1, "failed": 0},
                         "hits": {"total": {"relation": "eq", "value": len(rows)},
                                  "hits": rows}}}


def test_a9_zero_baseline_replays_actual_legacy_fallback_in_isolated_worker(monkeypatch):
    import time
    from agent.es.evidence_core.arc_a9_zero_baseline import replay_zero_baseline
    from agent.es.evidence_core.arc_ordinary_zero_review import prepare_zero_review
    # Parent deployment flags must not affect the sanitized child.
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "on")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "1")
    case = _zero_baseline_fixture()
    packet = prepare_zero_review(case)
    assert packet is not None
    result = replay_zero_baseline(case, deadline=time.monotonic() + 120)
    assert result is not None
    assert result["fixture_digest"] == packet["input_digest"]
    assert result["strict_count"] == 0 and result["baseline_rows"] == 3
    rows = result["baseline_evidence"]
    assert [r["text"] for r in rows] == [
        "美國 政策", "美國 出口管制", "政策 出口管制 UNANCHORED"]
    assert all(r["match_policy"] == "relaxed" and r["group_hits"] == 2 for r in rows)
    assert [r["__sraf_source_hit_ordinal"] for r in rows] == [0, 1, 2]
    assert result["es_calls"] == result["llm_calls"] == 0
    assert result["live_retrieval"] is result["production_authorized"] is False
    assert result["worker_elapsed_ms"] >= 0


def test_a9_zero_baseline_rejects_ineligible_expired_or_invalid_worker(monkeypatch):
    import time
    from agent.es.evidence_core import arc_a9_zero_baseline as zero
    case = _zero_baseline_fixture()
    calls = []
    def worker(*args, **kwargs):
        calls.append(args)
        return [{"text": "PRIVATE", "match_policy": "strict",
                 "__sraf_source_hit_ordinal": 0}], "prepared"
    monkeypatch.setattr(zero, "_run_worker", worker)
    assert zero.replay_zero_baseline(case, deadline=0) is None
    case["response"]["timed_out"] = True
    assert zero.replay_zero_baseline(case, deadline=time.monotonic() + 120) is None
    assert calls == []
    case["response"]["timed_out"] = False
    assert zero.replay_zero_baseline(case, deadline=time.monotonic() + 120) is None
    assert len(calls) == 1 and calls[0][1] == "zero-baseline"


def test_a9_zero_baseline_rejects_active_scope_and_acceptance(monkeypatch):
    import time
    from agent.es.evidence_core import arc_a9_zero_baseline as zero
    from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits, bind_arc_budget
    def forbidden(*args, **kwargs):
        raise AssertionError("worker must not be called")
    monkeypatch.setattr(zero, "_run_worker", forbidden)
    budget = ArcRequestBudget()
    with bind_arc_budget((budget, 1)):
        assert zero.replay_zero_baseline(_zero_baseline_fixture(),
                                         deadline=time.monotonic() + 120) is None
        assert budget.snapshot()[0] == ArcUnits()
    monkeypatch.setattr(zero, "requirement_acceptance_active", lambda: True)
    assert zero.replay_zero_baseline(_zero_baseline_fixture(),
                                     deadline=time.monotonic() + 120) is None

def test_a9_zero_pair_factuality_cli_binds_saved_batch(monkeypatch, tmp_path, capsys):
    from pathlib import Path

    from agent.es.evidence_core import arc_report_factuality_review as factuality
    from agent.es.evidence_core.arc_a9_frozen_review import project_factuality_source
    from agent.es.evidence_core.arc_a9_zero_strict_report_pair import run_zero_strict_report_pair

    _, _, deadline = _a9_frozen_report_fixture(monkeypatch)
    fixture = _zero_baseline_fixture()
    pair = run_zero_strict_report_pair(
        fixture, authorize=lambda **kw: True,
        report_call=lambda *args, **kw: "合成測試報告 [1]",
        authorize_a6=lambda **kw: True,
        assess_a6=lambda batch: tuple((r.ordinal, False, False) for r in batch.passages),
        deadline=deadline)
    assert pair is not None
    assert pair["candidate_status"] == "coverage_insufficient"
    data = {
        "policy": {
            "minimum_cases": 1,
            "min_full_precision_delta_bps": 0,
            "min_top20_precision_delta_bps": 0,
            "min_net_relevant_gain": 0,
            "max_elapsed_increase_ms": 0,
            "max_es_call_increase": 0,
            "max_llm_call_increase": 0,
            "max_prompt_token_increase": 0,
            "max_completion_token_increase": 0,
        },
        "cases": [{"pair": pair, "facet_names": ["政策", "出口管制"],
                   "min_evidence": 1, "min_sources": 1}],
    }
    batch_path, packet_path, legacy_path = (
        str(tmp_path / name) for name in ("batch.json", "packet.json", "legacy.json"))

    def save(path, body):
        Path(path).write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")

    save(batch_path, data)
    assert factuality.main(["prepare", batch_path, packet_path]) == 0
    packet = json.loads(Path(packet_path).read_text(encoding="utf-8"))
    source = project_factuality_source(data)
    assert source is not None
    save(legacy_path, source)
    legacy_packet = factuality.prepare_factuality_packet(source)
    assert legacy_packet is not None
    assert packet["cases"] == legacy_packet["cases"]
    assert packet["input_digest"] != legacy_packet["input_digest"]
    for row in packet["cases"][0]["reports"]:
        row["review_complete"] = True
        if row["citations"]:
            row["claims"] = [{"quote": "合成測試報告", "verdict": "supported",
                              "refs": [row["citations"][0]["ref_no"]]}]
            row["facet_adequacy"] = ["adequate", "adequate"]
        else:
            row["claims"] = []
            row["facet_adequacy"] = ["missing", "missing"]
    save(packet_path, packet)
    capsys.readouterr()
    assert factuality.main(["evaluate", batch_path, packet_path]) == 0
    result = json.loads(capsys.readouterr().out)["result"]
    assert result["status"] == "BLOCKED"
    assert result["incomplete"]["candidate_no_claims_enumerated"] == 1
    assert result["blockers"]["candidate_missing_facet"] == 2
    assert factuality.main(["evaluate", legacy_path, packet_path]) == 2

    pair["baseline_worker_elapsed_ms"] += 1
    save(batch_path, data)
    assert factuality.main(["evaluate", batch_path, packet_path]) == 2


def test_a9_zero_pair_rechecks_semantic_grant_before_candidate_model(monkeypatch):
    from agent.es.evidence_core.arc_a9_zero_strict_report_pair import run_zero_strict_report_pair

    for revoke_during in (None, "baseline_report", "candidate_prompt_grant"):
        _, _, deadline = _a9_frozen_report_fixture(monkeypatch)
        revoked = False
        report_calls, prompt_grants, semantic_grants = [], [], []

        def authorize_report(**grant):
            nonlocal revoked
            prompt_grants.append(grant["arm"])
            if revoke_during == "candidate_prompt_grant" and grant["arm"] == "candidate":
                revoked = True
            return True

        def authorize_semantic(**grant):
            semantic_grants.append(grant)
            return not revoked

        def report_call(prompt, **kwargs):
            nonlocal revoked
            report_calls.append(prompt)
            if revoke_during == "baseline_report":
                revoked = True
            return "合成測試報告 [1]"

        result = run_zero_strict_report_pair(
            _zero_baseline_fixture(), authorize=authorize_report, report_call=report_call,
            authorize_a6=authorize_semantic,
            assess_a6=lambda batch: tuple((r.ordinal, True, True) for r in batch.passages),
            deadline=deadline)
        assert prompt_grants[:3] == ["baseline", "baseline", "candidate"]
        if revoke_during is None:
            assert result is not None
            assert result["candidate_status"] == "coverage_sufficient"
            assert len(report_calls) == 2
        else:
            assert result is None
            assert prompt_grants == ["baseline", "baseline", "candidate"]
            assert len(report_calls) == 1
        assert len(semantic_grants) >= 2
        first = semantic_grants[0]
        assert all(grant["batch"] is first["batch"]
                   and grant["fixture_digest"] == first["fixture_digest"]
                   and grant["task"] == first["task"] for grant in semantic_grants)


def test_a9_nonzero_pair_rechecks_semantic_grant_before_candidate_model(monkeypatch):
    for revoke_during in (None, "baseline_report", "candidate_prompt_grant"):
        pair, case, deadline = _a9_frozen_report_fixture(monkeypatch)
        revoked = False
        report_calls, prompt_grants, semantic_grants = [], [], []

        def authorize_report(**grant):
            nonlocal revoked
            prompt_grants.append(grant["arm"])
            if revoke_during == "candidate_prompt_grant" and grant["arm"] == "candidate":
                revoked = True
            return True

        def authorize_semantic(**grant):
            semantic_grants.append(grant)
            return not revoked

        def report_call(prompt, **kwargs):
            nonlocal revoked
            report_calls.append(prompt)
            if revoke_during == "baseline_report":
                revoked = True
            return "合成測試報告 [1]"

        result = pair.run_frozen_report_pair(
            case, authorize=authorize_report, report_call=report_call,
            authorize_a6=authorize_semantic,
            assess_a6=lambda batch: tuple((r.ordinal, True, True) for r in batch.passages),
            deadline=deadline)
        assert prompt_grants[:3] == ["baseline", "baseline", "candidate"]
        if revoke_during is None:
            assert result is not None
            assert len(report_calls) == 2
            assert len(result["reports"]["candidate"]["citations"]) == 2
        else:
            assert result is None
            assert prompt_grants == ["baseline", "baseline", "candidate"]
            assert len(report_calls) == 1
        first = semantic_grants[0]
        assert all(grant["batch"] is first["batch"]
                   and grant["fixture_digest"] == first["fixture_digest"]
                   for grant in semantic_grants)


def test_a9_frozen_attempt_inventory_keeps_incomplete_attempts_visible(monkeypatch):
    import copy
    from agent.es.evidence_core import arc_a9_frozen_review as review
    from agent.es.evidence_core import arc_report_factuality_review as factuality

    pair_module, fixture, deadline = _a9_frozen_report_fixture(monkeypatch)
    pair = pair_module.run_frozen_report_pair(
        fixture, authorize=lambda **kw: True,
        report_call=lambda *a, **kw: "合成測試報告 [1]", deadline=deadline)
    assert pair is not None
    completed = {"fixture_digest": pair["fixture_digest"], "status": "completed"}
    failed = {"fixture_digest": "0" * 64, "status": "incomplete"}
    assert completed["fixture_digest"] != failed["fixture_digest"]
    data = {
        "policy": {"minimum_cases": 1, "min_full_precision_delta_bps": 0,
                   "min_top20_precision_delta_bps": 0, "min_net_relevant_gain": 0,
                   "max_elapsed_increase_ms": 0, "max_es_call_increase": 0,
                   "max_llm_call_increase": 0, "max_prompt_token_increase": 0,
                   "max_completion_token_increase": 0},
        "cases": [{"pair": pair, "facet_names": ["政策"], "min_evidence": 1, "min_sources": 1}],
        "attempts": [completed, failed],
    }
    packet = review.prepare_frozen_review(data)
    assert packet is not None
    for row in packet["cases"][0]["rows"]:
        row.update(gold="relevant", direct_anchor=True, strong=False, facet_gold=["supports"])
    result = review.evaluate_frozen_review(data, packet)
    assert result is not None
    assert result["acceptance"]["status"] == "BLOCKED"
    expected = {"status": "incomplete_attempts", "completed": 1, "attempted": 2,
                "incomplete": 1, "inventory_completeness_proven": False}
    assert result["attempt_inventory"] == expected
    factual = factuality.prepare_factuality_packet(data)
    assert factual is not None
    for row in factual["cases"][0]["reports"]:
        row.update(review_complete=True, facet_adequacy=["adequate"],
                   claims=[{"quote": "合成測試報告", "verdict": "supported",
                            "refs": [row["citations"][0]["ref_no"]]}])
    result = factuality.evaluate_factuality_packet(data, factual)
    assert result["status"] == "BLOCKED"
    assert result["blockers"]["declared_attempt_not_completed"] == 1
    assert result["attempt_inventory"] == expected
    # Bound inventory to labels; dropping a failed attempt cannot reuse them.
    only_completed = {**data, "attempts": [completed]}
    assert review.prepare_frozen_review(only_completed) is not None
    assert review.evaluate_frozen_review(only_completed, packet) is None
    assert factuality.evaluate_factuality_packet(only_completed, factual) is None
    for attempts in ([failed], [completed, completed],
                     [completed, {**failed, "status": "completed"}],
                     [{**completed, "status": "incomplete"}],
                     [completed, {**failed, "status": "timeout"}]):
        invalid = {**data, "attempts": attempts}
        assert review.prepare_frozen_review(invalid) is None
        assert factuality.prepare_factuality_packet(invalid) is None
    legacy = copy.copy(data)
    del legacy["attempts"]
    assert review.prepare_frozen_review(legacy) is not None
    assert review._attempt_summary(legacy, {pair["fixture_digest"]})["attempted"] is None

def test_a9_observed_frozen_attempt_counts_completed_and_incomplete(monkeypatch):
    from agent.es.evidence_core.arc_a9_attempt_observation import observe_frozen_attempt

    for mode, scenario, expected_reports, expected_semantic, completed in (
            ("nonzero", "approved", 2, 1, True),
            ("nonzero", "denied", 0, 0, False),
            ("nonzero", "revoked", 1, 1, False),
            ("zero", "approved", 2, 1, True),
            ("zero", "negative", 1, 1, True),
            ("zero", "revoked", 1, 1, False),
            ("zero", "exception", 1, 1, False),
            ("nonzero", "expired", 0, 0, False),
            ("nonzero", "heuristic", 2, 0, True)):
        _, case, deadline = _a9_frozen_report_fixture(monkeypatch)
        if mode == "zero":
            case = _zero_baseline_fixture()
        report_calls, semantic_calls = [], []
        revoked = False

        def assess(batch):
            semantic_calls.append(batch)
            return tuple((p.ordinal, scenario != "negative", scenario != "negative")
                         for p in batch.passages)

        def report_call(*args, **kwargs):
            nonlocal revoked
            report_calls.append(args)
            if scenario == "exception":
                raise ValueError("PRIVATE-EXCEPTION")
            if scenario == "revoked":
                revoked = True
            return "合成測試報告 [1]"

        def authorize_a6(**kwargs):
            return scenario != "denied" and not revoked

        result = observe_frozen_attempt(
            case, mode=mode, authorize=lambda **kw: True, report_call=report_call,
            deadline=0 if scenario == "expired" else deadline,
            authorize_a6=None if scenario == "heuristic" else authorize_a6,
            assess_a6=None if scenario == "heuristic" else assess)
        assert result is not None, (mode, scenario)
        attempt, obs = result["attempt"], result["observation"]
        assert attempt["status"] == ("completed" if completed else "incomplete")
        assert (result["pair"] is not None) == completed
        if completed:
            assert attempt["fixture_digest"] == result["pair"]["fixture_digest"]
        assert obs["report_callback_attempts"] == len(report_calls) == expected_reports
        assert obs["semantic_callback_attempts"] == len(semantic_calls) == expected_semantic
        assert obs["elapsed_ms"] >= 0
        assert all(obs[k] is None for k in ("provider_calls", "prompt_tokens", "completion_tokens"))
        assert obs["complete_transport_totals"] is obs["production_authorized"] is False
        assert "PRIVATE-EXCEPTION" not in json.dumps(obs)
        if scenario == "negative":
            assert result["pair"]["candidate_status"] == "coverage_insufficient"


def test_a9_observed_attempt_rejects_invalid_inputs_without_callbacks():
    from agent.es.evidence_core.arc_a9_attempt_observation import observe_frozen_attempt

    def forbidden(*args, **kwargs):
        raise AssertionError("callback must not run")

    for case, mode in (({}, "unknown"), ({"bad": float("nan")}, "nonzero"),
                       ({"bad": "x" * (2 * 1024 * 1024)}, "nonzero"),
                       ({}, "zero")):
        assert observe_frozen_attempt(
            case, mode=mode, authorize=forbidden, report_call=forbidden,
            deadline=0) is None

def test_a9_attempt_summary_preserves_failed_costs_and_strata(tmp_path, capsys):
    import copy
    from agent.es.evidence_core import arc_a9_attempt_summary as summary

    def row(i, status, mode, enabled, elapsed, reports, semantic):
        return {"attempt": {"fixture_digest": format(i, "064x"), "status": status},
                "observation": {
                    "schema": "sraf_arc_a9_frozen_attempt_observation_v1",
                    "scope": "entire_frozen_pair_parent_wall_clock_and_callback_attempts",
                    "mode": mode, "semantic_enabled": enabled,
                    "elapsed_ms": elapsed, "report_callback_attempts": reports,
                    "semantic_callback_attempts": semantic, "provider_calls": None,
                    "prompt_tokens": None, "completion_tokens": None,
                    "complete_transport_totals": False, "production_authorized": False}}

    rows = [row(1, "completed", "zero", True, 10, 1, 1),
            row(2, "incomplete", "zero", True, 100, 1, 1),
            row(3, "completed", "nonzero", True, 30, 2, 1),
            row(4, "completed", "nonzero", False, 20, 2, 0),
            row(5, "incomplete", "nonzero", True, 40, 0, 0)]
    data = {"attempts": [r["attempt"] for r in rows], "observations": rows}
    out = summary.summarize_attempt_observations(data)
    assert out is not None
    overall = out["overall"]
    assert (overall["attempted"], overall["completed"], overall["incomplete"]) == (5, 3, 2)
    assert overall["incomplete_ratio"] == {"numerator": 2, "denominator": 5, "value": 0.4}
    assert overall["all_attempts"]["elapsed_ms"] == {"total": 200, "p50": 30, "p95": 100}
    assert overall["completed_attempts"]["elapsed_ms"] == {"total": 60, "p50": 20, "p95": 30}
    assert overall["incomplete_attempts"]["elapsed_ms"] == {"total": 140, "p50": 40, "p95": 100}
    assert overall["all_attempts"]["report_callback_attempts"]["total"] == 6
    assert overall["all_attempts"]["semantic_callback_attempts"]["total"] == 3
    assert out["by_mode"]["zero_semantic"]["attempted"] == 2
    assert out["by_mode"]["nonzero_heuristic"]["incomplete_attempts"]["elapsed_ms"] == {
        "total": None, "p50": None, "p95": None}
    assert out["inventory_completeness_proven"] is out["complete_transport_totals"] is False
    assert out["provider_calls"] is out["prompt_tokens"] is out["completion_tokens"] is None
    assert rows[0]["attempt"]["fixture_digest"] not in json.dumps(out)
    # Even entirely failed batches remain measurable.
    failed = [rows[1], rows[4]]
    only_failed = {"attempts": [r["attempt"] for r in failed], "observations": failed}
    result = summary.summarize_attempt_observations(only_failed)
    assert result["overall"]["completed"] == 0
    assert result["overall"]["completed_attempts"]["elapsed_ms"]["total"] is None
    assert result["overall"]["all_attempts"]["elapsed_ms"]["total"] == 140

    for bad in (
            {**data, "observations": rows[:-1]},
            {**data, "observations": rows[:-1] + rows[:1]},
            {**data, "attempts": data["attempts"][:-1] + data["attempts"][:1]}):
        assert summary.summarize_attempt_observations(bad) is None
    for key, value in (("elapsed_ms", True), ("provider_calls", 0),
                       ("report_callback_attempts", 3), ("semantic_callback_attempts", 0),
                       ("mode", "unknown"), ("semantic_enabled", False),
                       ("production_authorized", True), ("scope", "per_arm")):
        bad = copy.deepcopy(data)
        bad["observations"][0]["observation"][key] = value
        assert summary.summarize_attempt_observations(bad) is None
    bad = copy.deepcopy(data)
    bad["observations"][0]["attempt"] = {**bad["observations"][0]["attempt"], "status": "incomplete"}
    assert summary.summarize_attempt_observations(bad) is None

    path = tmp_path / "private.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert summary.main([str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["result"] == out
    path.write_text('{"private":"PRIVATE-INPUT"}', encoding="utf-8")
    assert summary.main([str(path)]) == 2
    captured = capsys.readouterr()
    assert not captured.out and "PRIVATE-INPUT" not in captured.err

def test_a9_callback_adapter_slots_preserve_partial_provider_usage(monkeypatch):
    import requests
    from agent.arc_ordinary_resource_metrics import (
        OrdinaryResourceMeasurement, bind_measurement, current_measurement, observed_ollama_json)
    from agent.es.evidence_core.arc_a9_attempt_observation import observe_frozen_attempt_with_adapters

    for mode, scenario in (("nonzero", "complete"), ("zero", "abstain"),
                           ("nonzero", "missing"), ("zero", "timeout"),
                           ("nonzero", "revoked"), ("nonzero", "denied")):
        _, case, deadline = _a9_frozen_report_fixture(monkeypatch)
        if mode == "zero":
            case = _zero_baseline_fixture()
        posts = []
        revoked = False

        class Response:
            def raise_for_status(self):
                return None
            def json(self):
                envelope = {"done": True, "response": "合成測試報告 [1]"}
                if not (scenario == "missing" and len(posts) == 2):
                    envelope.update(prompt_eval_count=12, eval_count=5)
                return envelope

        def post(url, **kwargs):
            posts.append(url)
            if scenario == "timeout":
                raise requests.Timeout("PRIVATE-EXCEPTION")
            return Response()

        monkeypatch.setattr(requests, "post", post)

        def authorize(**grant):
            # Authorization callbacks are intentionally outside the slots.
            assert current_measurement() is None
            return scenario != "denied" and not revoked

        def assess(batch):
            assert current_measurement() is not None
            return tuple((r.ordinal, scenario != "abstain", scenario != "abstain")
                         for r in batch.passages)

        def generate(prompt, **kwargs):
            nonlocal revoked
            answer = observed_ollama_json("ollama_generate", "https://private.invalid/generate",
                                          json={"prompt": prompt})["response"]
            if scenario == "revoked":
                revoked = True
            return answer

        result = observe_frozen_attempt_with_adapters(
            case, mode=mode, authorize=authorize, report_call=generate, deadline=deadline,
            authorize_a6=lambda **kw: True, assess_a6=assess)
        assert current_measurement() is None
        assert result is not None
        slots = result["adapter_observation"]["callbacks"]
        assert slots["semantic"]["outcome"] == "returned"
        assert sum(slots["semantic"]["adapter_attempts"].values()) == 0
        expected_posts = 0 if scenario == "denied" else 2 if scenario in ("complete", "missing") else 1
        assert len(posts) == expected_posts
        for i, slot in enumerate(("baseline_report", "candidate_report"), 1):
            record = slots[slot]
            if i > expected_posts:
                assert record is None
                continue
            assert record["adapter_attempts"]["ollama_generate"] == 1
            assert sum(record["adapter_attempts"].values()) == 1
            known = scenario != "timeout" and not (scenario == "missing" and i == 2)
            assert record["outcome"] == ("raised" if scenario == "timeout" else "returned")
            assert record["ollama_reported_usage"]["prompt_eval_count"] == {
                "known_attempts": int(known), "observed_sum": 12 if known else None}
            assert record["ollama_reported_usage"]["eval_count"] == {
                "known_attempts": int(known), "observed_sum": 5 if known else None}
        assert (result["pair"] is not None) == (scenario in ("complete", "missing", "abstain"))
        assert result["observation"]["provider_calls"] is None
        assert result["adapter_observation"]["complete_transport_totals"] is False
        assert "private.invalid" not in json.dumps(result["adapter_observation"])
        assert "PRIVATE-EXCEPTION" not in json.dumps(result["adapter_observation"])

    outer = OrdinaryResourceMeasurement()
    with bind_measurement(outer):
        assert observe_frozen_attempt_with_adapters(
            case, mode="nonzero", authorize=authorize, report_call=generate,
            deadline=deadline) is None
        assert current_measurement() is outer

def test_a9_adapter_summary_keeps_partial_usage_and_failure_costs(tmp_path, capsys):
    import copy
    from agent.arc_ordinary_resource_metrics import OrdinaryResourceMeasurement
    from agent.es.evidence_core import arc_a9_adapter_summary as summary

    def slot(n, known, amount, outcome="returned"):
        measurement = OrdinaryResourceMeasurement()
        for i in range(n):
            assert measurement.attempt("ollama_generate")
            if i < known:
                measurement.usage({"done": True, "prompt_eval_count": amount})
        return measurement.seal(outcome)

    def record(i, status, mode, enabled, sem, baseline, candidate):
        return {"attempt": {"fixture_digest": format(i, "064x"), "status": status},
                "observation": {
                    "schema": "sraf_arc_a9_frozen_attempt_observation_v1",
                    "scope": "entire_frozen_pair_parent_wall_clock_and_callback_attempts",
                    "mode": mode, "semantic_enabled": enabled, "elapsed_ms": i * 10,
                    "report_callback_attempts": int(baseline is not None) + int(candidate is not None),
                    "semantic_callback_attempts": int(sem is not None),
                    "provider_calls": None, "prompt_tokens": None, "completion_tokens": None,
                    "complete_transport_totals": False, "production_authorized": False},
                "adapter_observation": {
                    "schema": "sraf_arc_a9_callback_adapter_observation_v1",
                    "scope": "entered_callback_adapter_observation_not_full_arm_or_transport_totals",
                    "callbacks": {"semantic": sem, "baseline_report": baseline,
                                  "candidate_report": candidate},
                    "complete_transport_totals": False, "production_authorized": False}}

    records = [
        record(1, "completed", "zero", True, slot(1, 1, 20), slot(1, 1, 10), None),
        record(2, "incomplete", "zero", True, slot(1, 0, 0),
               slot(2, 1, 30, "raised"), None),
        record(3, "incomplete", "nonzero", True, None, None, None),
        record(4, "completed", "nonzero", False, None, slot(1, 1, 0), slot(0, 0, 0)),
    ]
    data = {"attempts": [r["attempt"] for r in records], "observations": records}
    result = summary.summarize_adapter_observations(data)
    assert result is not None
    baseline = result["overall"]["all_attempts"]["callbacks"]["baseline_report"]
    assert baseline["entered_callbacks"] == 3 and baseline["unentered_callbacks"] == 1
    assert baseline["llm_adapter_attempts"] == 4 and baseline["raised_callbacks"] == 1
    usage = baseline["usage"]["prompt_eval_count"]
    assert usage["known_adapter_attempts"] == 3 and usage["missing_adapter_attempts"] == 1
    assert usage["observed_adapter_coverage"]["value"] == 0.75
    assert usage["observed_sum_including_partial"] == 40
    assert usage["fully_observed_callback_sum"] == 10
    assert usage["fully_observed_callback_p50"] == 0
    assert usage["fully_observed_callback_p95"] == 10
    assert usage["partially_observed_callback_records"] == 1
    assert baseline["usage"]["eval_count"]["observed_sum_including_partial"] is None
    failed = result["overall"]["incomplete_attempts"]["callbacks"]["baseline_report"]
    assert failed["usage"]["prompt_eval_count"]["observed_sum_including_partial"] == 30
    assert failed["usage"]["prompt_eval_count"]["fully_observed_callback_p95"] is None
    candidate = result["overall"]["all_attempts"]["callbacks"]["candidate_report"]
    assert candidate["entered_callbacks"] == 1
    assert candidate["callbacks_without_observed_llm_adapter"] == 1
    assert candidate["usage"]["prompt_eval_count"]["observed_adapter_coverage"]["value"] is None
    assert result["by_mode"]["zero_semantic"]["all_attempts"]["attempts"] == 2
    assert result["capture_identity_proven"] is result["complete_transport_totals"] is False
    assert records[0]["attempt"]["fixture_digest"] not in json.dumps(result)

    # A fully failed batch still reports observed partial costs.
    failed_records = records[1:3]
    failed_data = {"attempts": [r["attempt"] for r in failed_records],
                   "observations": failed_records}
    assert summary.summarize_adapter_observations(failed_data)["overall"]["completed_attempts"]["attempts"] == 0
    for key, replacement in (("semantic", None), ("candidate_report", slot(1, 1, 1)),
                             ("baseline_report", slot(1, 1, 1, "raised"))):
        bad = copy.deepcopy(data)
        bad["observations"][0]["adapter_observation"]["callbacks"][key] = replacement
        assert summary.summarize_adapter_observations(bad) is None
    bad = copy.deepcopy(data)
    bad["observations"][0]["adapter_observation"]["callbacks"]["baseline_report"]["schema"] = "sraf_arc_ordinary_resource_v1"
    assert summary.summarize_adapter_observations(bad) is None
    bad = copy.deepcopy(data)
    bad["observations"][0]["adapter_observation"]["callbacks"]["baseline_report"]["ollama_reported_usage"]["prompt_eval_count"]["known_attempts"] = 2
    assert summary.summarize_adapter_observations(bad) is None
    bad = copy.deepcopy(data)
    bad["observations"][1]["adapter_observation"]["callbacks"]["semantic"]["outcome"] = "raised"
    assert summary.summarize_adapter_observations(bad) is None

    path = tmp_path / "private.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert summary.main([str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["result"] == result
    path.write_text('{"private":"PRIVATE-INPUT"}', encoding="utf-8")
    assert summary.main([str(path)]) == 2
    captured = capsys.readouterr()
    assert not captured.out and "PRIVATE-INPUT" not in captured.err

def test_a9_paired_adapter_comparison_adds_semantic_and_excludes_partial(tmp_path, capsys):
    import copy
    from agent.arc_ordinary_resource_metrics import OrdinaryResourceMeasurement
    from agent.es.evidence_core import arc_a9_paired_adapter_comparison as comparison

    def slot(n, known, tokens, elapsed):
        measurement = OrdinaryResourceMeasurement()
        for i in range(n):
            assert measurement.attempt("ollama_generate")
            if i < known:
                measurement.usage({"done": True, "prompt_eval_count": tokens,
                                   "eval_count": tokens * 2})
        return {**measurement.seal("returned"), "elapsed_ms": elapsed}

    def record(i, mode, status, sem, baseline, candidate):
        return {"attempt": {"fixture_digest": format(i, "064x"), "status": status},
                "observation": {
                    "schema": "sraf_arc_a9_frozen_attempt_observation_v1",
                    "scope": "entire_frozen_pair_parent_wall_clock_and_callback_attempts",
                    "mode": mode, "semantic_enabled": True, "elapsed_ms": 100,
                    "report_callback_attempts": int(baseline is not None) + int(candidate is not None),
                    "semantic_callback_attempts": int(sem is not None),
                    "provider_calls": None, "prompt_tokens": None, "completion_tokens": None,
                    "complete_transport_totals": False, "production_authorized": False},
                "adapter_observation": {
                    "schema": "sraf_arc_a9_callback_adapter_observation_v1",
                    "scope": "entered_callback_adapter_observation_not_full_arm_or_transport_totals",
                    "callbacks": {"semantic": sem, "baseline_report": baseline,
                                  "candidate_report": candidate},
                    "complete_transport_totals": False, "production_authorized": False}}

    rows = [
        record(1, "nonzero", "completed", slot(1, 1, 5, 10),
               slot(1, 1, 20, 30), slot(1, 1, 15, 25)),
        record(2, "nonzero", "completed", slot(2, 1, 10, 12),
               slot(1, 1, 30, 40), slot(1, 1, 20, 35)),
        record(3, "nonzero", "incomplete", slot(1, 1, 100, 15),
               slot(1, 1, 200, 40), None),
        record(4, "zero", "completed", slot(1, 1, 5, 10),
               slot(1, 1, 20, 30), None),
        record(5, "nonzero", "completed", slot(0, 0, 0, 1),
               slot(1, 1, 0, 30), slot(1, 1, 0, 25)),
    ]
    data = {"attempts": [r["attempt"] for r in rows], "observations": rows}
    out = comparison.compare_paired_adapter_observations(data)
    assert out is not None
    nonzero = out["by_mode"]["nonzero_semantic"]
    assert nonzero["declared_attempts"] == 4
    assert nonzero["completed_pairs"] == 3
    assert nonzero["incomplete_excluded_from_paired_comparison"] == 1
    report = nonzero["report_callbacks_only"]["metrics"]["observed_prompt_tokens"]
    assert report["paired_cases"] == 3
    assert report["baseline_total"] == 50 and report["candidate_total"] == 35
    assert report["delta_total"] == -15
    adjusted = nonzero["candidate_semantic_plus_report_callbacks"]["metrics"]
    tokens = adjusted["observed_prompt_tokens"]
    assert tokens["paired_cases"] == 1 and tokens["missing_candidate"] == 2
    assert tokens["baseline_total"] == tokens["candidate_total"] == 20
    assert tokens["delta_total"] == 0
    assert adjusted["callback_elapsed_ms"]["paired_cases"] == 3
    assert adjusted["callback_elapsed_ms"]["candidate_total"] == 108
    zero = out["by_mode"]["zero_semantic"]
    assert zero["completed_candidate_abstentions"] == 1
    assert zero["report_callbacks_only"]["cases"] == 0
    assert zero["report_callbacks_only"]["metrics"]["observed_prompt_tokens"]["delta_total"] is None
    assert zero["candidate_semantic_plus_report_callbacks"]["metrics"]["observed_prompt_tokens"]["delta_total"] == -15
    assert out["by_mode"]["nonzero_heuristic"]["completed_pairs"] == 0
    failed = out["attempt_and_adapter_summary"]["overall"]["incomplete_attempts"]
    assert failed["callbacks"]["baseline_report"]["usage"]["prompt_eval_count"]["observed_sum_including_partial"] == 200
    assert out["complete_transport_totals"] is out["production_authorized"] is False
    assert rows[0]["attempt"]["fixture_digest"] not in json.dumps(out)
    bad = copy.deepcopy(data)
    bad["observations"][0]["adapter_observation"]["callbacks"]["semantic"] = None
    assert comparison.compare_paired_adapter_observations(bad) is None

    path = tmp_path / "private.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert comparison.main([str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["result"] == out

def test_a9_joint_review_matches_human_packets_and_adapter_inventory(monkeypatch, tmp_path, capsys):
    import copy
    from agent.es.evidence_core import arc_a9_frozen_review as selection
    from agent.es.evidence_core import arc_report_factuality_review as factuality
    from agent.es.evidence_core import arc_a9_joint_review as joint
    from agent.es.evidence_core.arc_a9_attempt_observation import observe_frozen_attempt_with_adapters

    _, fixture, deadline = _a9_frozen_report_fixture(monkeypatch)
    run = observe_frozen_attempt_with_adapters(
        fixture, mode="nonzero", authorize=lambda **kw: True,
        report_call=lambda *a, **kw: "合成測試報告 [1]", deadline=deadline)
    assert run is not None and run["pair"] is not None
    data = {
        "policy": {"minimum_cases": 1, "min_full_precision_delta_bps": 0,
                   "min_top20_precision_delta_bps": 0, "min_net_relevant_gain": 0,
                   "max_elapsed_increase_ms": 0, "max_es_call_increase": 0,
                   "max_llm_call_increase": 0, "max_prompt_token_increase": 0,
                   "max_completion_token_increase": 0},
        "cases": [{"pair": run["pair"], "facet_names": ["政策"],
                   "min_evidence": 1, "min_sources": 1}],
        "attempts": [run["attempt"]],
    }
    sidecars = {"attempts": data["attempts"],
                "observations": [{k: v for k, v in run.items() if k != "pair"}]}

    def labels(batch):
        selected = selection.prepare_frozen_review(batch)
        factual = factuality.prepare_factuality_packet(batch)
        assert selected is not None and factual is not None
        for row in selected["cases"][0]["rows"]:
            row.update(gold="relevant", direct_anchor=True, strong=False,
                       facet_gold=["supports"])
        for row in factual["cases"][0]["reports"]:
            row.update(review_complete=True, facet_adequacy=["adequate"],
                       claims=[{"quote": "合成測試報告", "verdict": "supported",
                                "refs": [row["citations"][0]["ref_no"]]}])
        return selected, factual

    selected, factual = labels(data)
    result = joint.evaluate_joint_review(data, selected, factual, sidecars)
    assert result is not None
    assert result["status"] == "INCOMPLETE"
    assert result["blockers"] == []
    assert result["candidate_mode"] == "nonzero_heuristic"
    assert result["report_factuality_review"]["status"] == "NO_FLAGGED_REGRESSION"
    assert result["complete_transport_totals"] is result["production_authorized"] is False
    assert result["same_snapshot_proven"] is result["capture_identity_proven"] is False
    assert run["attempt"]["fixture_digest"] not in json.dumps(result)
    bad = copy.deepcopy(factual)
    bad["cases"][0]["reports"][0]["facet_adequacy"] = ["missing"]
    # Both reports are reviewed; explicitly mark both missing for deterministic blocker.
    bad["cases"][0]["reports"][1]["facet_adequacy"] = ["missing"]
    blocked = joint.evaluate_joint_review(data, selected, bad, sidecars)
    assert blocked["status"] == "BLOCKED"
    assert "factuality_screen_blocked" in blocked["blockers"]

    for key in ("selection", "factuality"):
        a, b = copy.deepcopy(selected), copy.deepcopy(factual)
        (a if key == "selection" else b)["input_digest"] = "0" * 64
        assert joint.evaluate_joint_review(data, a, b, sidecars) is None
    bad = copy.deepcopy(sidecars)
    bad["observations"][0]["observation"]["semantic_enabled"] = True
    assert joint.evaluate_joint_review(data, selected, factual, bad) is None

    # A separate declared failed attempt remains a blocker and is never lost
    # from resource summary. Both human packets bind to the changed batch.
    failed = observe_frozen_attempt_with_adapters(
        {**fixture, "question": fixture["question"] + " 測試"},
        mode="nonzero", authorize=lambda **kw: True,
        report_call=lambda *a, **kw: "合成測試報告 [1]", deadline=0)
    assert failed is not None and failed["pair"] is None
    batch = {**data, "attempts": data["attempts"] + [failed["attempt"]]}
    observations = {"attempts": batch["attempts"], "observations": sidecars["observations"] +
                    [{k: v for k, v in failed.items() if k != "pair"}]}
    a, b = labels(batch)
    blocked = joint.evaluate_joint_review(batch, a, b, observations)
    assert blocked["status"] == "BLOCKED"
    assert "declared_attempt_not_completed" in blocked["blockers"]
    assert joint.evaluate_joint_review(batch, a, b, sidecars) is None
    assert joint.evaluate_joint_review(batch, selected, factual, observations) is None
    bad = copy.deepcopy(observations)
    bad["observations"][1]["observation"]["semantic_enabled"] = True
    assert joint.evaluate_joint_review(batch, a, b, bad) is None

    files = []
    for i, payload in enumerate((data, selected, factual, sidecars)):
        path = tmp_path / (str(i) + ".json")
        path.write_text(json.dumps(payload), encoding="utf-8")
        files.append(str(path))
    # Discard earlier report-generation diagnostics; the CLI itself must
    # still emit exactly one JSON document, not a filtered log line.
    capsys.readouterr()
    assert joint.main(files) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"status": "EVALUATED_OFFLINE", "result": result}
    assert not captured.err
    # Invalid input must not echo private content or emit a partial result.
    (tmp_path / "3.json").write_text('{"private":"PRIVATE-JOINT-INPUT"}', encoding="utf-8")
    assert joint.main(files) == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert json.loads(captured.err) == {"status": "INVALID_OR_UNREADABLE_JOINT_REVIEW"}
    assert "PRIVATE-JOINT-INPUT" not in captured.err

def test_a9_private_bundle_prepares_and_evaluates_saved_attempts(monkeypatch, tmp_path, capsys):
    import copy
    import os
    import pytest
    from agent.es.evidence_core import arc_a9_review_bundle as bundle
    from agent.es.evidence_core.arc_a9_attempt_observation import observe_frozen_attempt_with_adapters

    _, fixture, deadline = _a9_frozen_report_fixture(monkeypatch)
    run = observe_frozen_attempt_with_adapters(
        fixture, mode="nonzero", authorize=lambda **kw: True,
        report_call=lambda *a, **kw: "合成測試報告 [1]", deadline=deadline)
    failed = observe_frozen_attempt_with_adapters(
        {**fixture, "question": fixture["question"] + " 測試"},
        mode="nonzero", authorize=lambda **kw: True,
        report_call=lambda *a, **kw: "合成測試報告 [1]", deadline=0)
    assert run["pair"] is not None and failed["pair"] is None
    manifest = {
        "policy": {"minimum_cases": 1, "min_full_precision_delta_bps": 0,
                   "min_top20_precision_delta_bps": 0, "min_net_relevant_gain": 0,
                   "max_elapsed_increase_ms": 0, "max_es_call_increase": 0,
                   "max_llm_call_increase": 0, "max_prompt_token_increase": 0,
                   "max_completion_token_increase": 0},
        "attempts": [run["attempt"], failed["attempt"]],
        "cases": [{"result": r, "facet_names": ["政策"], "min_evidence": 1,
                   "min_sources": 1} for r in (run, failed)]}
    files = bundle.prepare_review_bundle(manifest)
    assert files is not None and len(files["pairs.json"]["cases"]) == 1
    assert files["pairs.json"]["attempts"] == files["adapter_observations.json"]["attempts"]
    assert len(files["adapter_observations.json"]["observations"]) == 2
    assert bundle.evaluate_bundle(files) is None  # No invented human labels.
    selection = files["selection_labels.json"]
    factuality = files["factuality_labels.json"]
    for row in selection["cases"][0]["rows"]:
        row.update(gold="relevant", direct_anchor=True, strong=False, facet_gold=["supports"])
    for row in factuality["cases"][0]["reports"]:
        row.update(review_complete=True, facet_adequacy=["adequate"],
                   claims=[{"quote": "合成測試報告", "verdict": "supported",
                            "refs": [row["citations"][0]["ref_no"]]}])
    evaluated = bundle.evaluate_bundle(files)
    assert evaluated["status"] == "BLOCKED"
    assert "declared_attempt_not_completed" in evaluated["blockers"]
    assert evaluated["production_authorized"] is False
    for bad in ({**manifest, "cases": manifest["cases"][:1]},
                {**manifest, "cases": [manifest["cases"][0]] * 2},
                {**manifest, "attempts": [run["attempt"], run["attempt"]]}):
        assert bundle.prepare_review_bundle(bad) is None
    bad = copy.deepcopy(manifest)
    bad["cases"][1]["result"]["pair"] = run["pair"]
    assert bundle.prepare_review_bundle(bad) is None
    bad = copy.deepcopy(manifest)
    bad["cases"][1]["result"]["observation"]["semantic_enabled"] = True
    assert bundle.prepare_review_bundle(bad) is None
    all_failed = {**manifest, "attempts": [failed["attempt"]], "cases": manifest["cases"][1:]}
    empty = bundle.prepare_review_bundle(all_failed)
    assert empty["selection_labels.json"] is empty["factuality_labels.json"] is None
    rejected = bundle.evaluate_bundle(empty)
    assert rejected["status"] == "BLOCKED" and "no_completed_pairs" in rejected["blockers"]
    assert rejected["selection_and_facet_review"] is None
    if os.name != "posix":
        pytest.skip("private POSIX file boundary")
    source = tmp_path / "manifest.json"
    source.write_text(json.dumps(manifest), encoding="utf-8")
    source.chmod(0o600)
    target = tmp_path / "review"
    capsys.readouterr()
    assert bundle.main(["prepare", str(source), str(target)]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"status": "PRIVATE_REVIEW_BUNDLE_CREATED",
        "attempts": 2, "completed": 1, "human_review_required": True}
    assert not captured.err and target.stat().st_mode & 0o077 == 0
    for key in bundle._FILES:
        assert (target / key).stat().st_mode & 0o077 == 0
    assert bundle.main(["prepare", str(source), str(target)]) == 2
    assert not capsys.readouterr().out
    for key in ("selection_labels.json", "factuality_labels.json"):
        (target / key).write_text(json.dumps(files[key]), encoding="utf-8")
    assert bundle.main(["evaluate", str(target)]) == 0
    assert json.loads(capsys.readouterr().out)["result"] == evaluated
    source.chmod(0o644)
    assert bundle.main(["prepare", str(source), str(tmp_path / "forbidden")]) == 2
    assert not (tmp_path / "forbidden").exists()
    assert not capsys.readouterr().out
    source.chmod(0o600)
    link = tmp_path / "link.json"
    link.symlink_to(source)
    assert bundle.main(["prepare", str(link), str(tmp_path / "linked")]) == 2
    assert not (tmp_path / "linked").exists()

def test_a9_private_batch_runner_preserves_entered_and_unentered(monkeypatch, tmp_path):
    import copy
    import os
    import pytest
    from agent.es.evidence_core import arc_a9_batch_runner as batch
    from agent.es.evidence_core.arc_a9_review_bundle import _FILES
    from agent.es.evidence_core.arc_a9_isolated_replay import _read_private

    if os.name != "posix":
        pytest.skip("private POSIX file boundary")
    _, fixture, deadline = _a9_frozen_report_fixture(monkeypatch)
    policy = {"minimum_cases": 1, "min_full_precision_delta_bps": 0,
              "min_top20_precision_delta_bps": 0, "min_net_relevant_gain": 0,
              "max_elapsed_increase_ms": 0, "max_es_call_increase": 0,
              "max_llm_call_increase": 0, "max_prompt_token_increase": 0,
              "max_completion_token_increase": 0}
    entry = {"fixture": fixture, "facet_names": ["政策"],
             "min_evidence": 1, "min_sources": 1}
    second = {**entry, "fixture": {**fixture, "query": "PRIVATE-QUERY-2"}}
    third = {**entry, "fixture": {**fixture, "query": "PRIVATE-QUERY-3"}}
    plan = {"policy": policy, "mode": "nonzero", "cases": [entry, second, third]}
    calls = []

    def generate(*a, **kw):
        calls.append(kw)
        return "合成測試報告 [1]"

    def execute(spec, folder, auth, report=generate):
        return batch.run_private_batch(spec, tmp_path / folder, authorize=auth,
                                       report_call=report, deadline=deadline)

    # Every result is generated through the existing real isolated pair path.
    successful = execute({**plan, "cases": [entry, second]}, "complete", lambda **kw: True)
    assert successful["status"] == "REVIEW_BUNDLE_CREATED"
    assert successful["planned"] == successful["saved_results"] == successful["completed"] == 2
    assert len(calls) == 4
    root = tmp_path / "complete"
    manifest = _read_private(root / "manifest.json")
    assert len(manifest["attempts"]) == 2
    assert all((root / "review" / name).is_file() for name in _FILES)
    assert (root / "plan.json").stat().st_mode & 0o077 == 0
    assert execute(plan, "complete", lambda **kw: True) is None
    assert len(calls) == 4

    calls.clear()
    first_digest = batch._freeze_case(fixture, "nonzero")[1]
    stopped = execute(plan, "stopped", lambda **kw: kw["fixture_digest"] == first_digest)
    assert stopped["status"] == "STOPPED_INCOMPLETE_ATTEMPT"
    assert stopped["completed"] == stopped["saved_incomplete"] == stopped["unentered"] == 1
    assert len(calls) == 2
    root = tmp_path / "stopped"
    assert _read_private(root / "result-002.json")["pair"] is None
    assert not (root / "entered-003.json").exists()
    assert not (root / "review").exists()
    assert len(_read_private(root / "plan.json")["cases"]) == 3

    def interrupt(*a, **kw):
        raise KeyboardInterrupt

    unknown = execute(plan, "interrupted", lambda **kw: True, interrupt)
    assert unknown["status"] == "INTERRUPTED"
    assert unknown["entered_without_saved_result"] == 1 and unknown["unentered"] == 2
    root = tmp_path / "interrupted"
    assert (root / "entered-001.json").is_file() and not (root / "result-001.json").exists()

    for i, invalid in enumerate(({**plan, "cases": [entry, entry]},
                                 {**plan, "cases": [entry, {**second, "facet_names": []}]},
                                 {**plan, "mode": "zero"})):
        assert execute(invalid, "bad-%s" % i, lambda **kw: True) is None
        assert not (tmp_path / ("bad-%s" % i)).exists()

    calls.clear()
    last_failed = execute({**plan, "cases": [entry]}, "all_failed", lambda **kw: False)
    assert last_failed["status"] == "REVIEW_BUNDLE_CREATED"
    assert last_failed["saved_incomplete"] == 1 and not calls
    assert _read_private(tmp_path / "all_failed" / "review" / "selection_labels.json") is None

    # Inspect real saved runner outputs without invoking another provider.
    import shutil
    from agent.es.evidence_core import arc_a9_batch_inspection as inspection

    calls.clear()
    all_saved = inspection.inspect_private_batch(tmp_path / "complete")
    assert all_saved["status"] == "ALL_RESULTS_SAVED"
    assert all_saved["planned"] == all_saved["completed"] == all_saved["saved_results"] == 2
    assert all_saved["manifest_present_and_matched"] and all_saved["review_directory_present"]
    partial = inspection.inspect_private_batch(tmp_path / "stopped")
    assert partial["status"] == "BLOCKED_PARTIAL_BATCH"
    assert partial["completed"] == partial["incomplete"] == partial["unentered"] == 1
    assert partial["entered_unknown"] == 0
    assert partial["saved_results_only_resources"]["by_mode"]["nonzero_heuristic"]["declared_attempts"] == 2
    unknown = inspection.inspect_private_batch(tmp_path / "interrupted")
    assert unknown["entered_unknown"] == 1 and unknown["unentered"] == 2
    assert unknown["saved_results_only_resources"] is None
    failed = inspection.inspect_private_batch(tmp_path / "all_failed")
    assert failed["all_planned_results_saved"] and failed["incomplete"] == 1
    assert failed["completed"] == 0
    assert all_saved["production_authorized"] is False
    assert first_digest not in json.dumps(all_saved)

    # Simulate loss of the final manifest/review assembly, not of case results.
    recovered = tmp_path / "recover_source"
    shutil.copytree(tmp_path / "complete", recovered)
    (recovered / "manifest.json").unlink()
    shutil.rmtree(recovered / "review")
    assert inspection.inspect_private_batch(recovered)["all_planned_results_saved"]
    new_review = tmp_path / "rebuilt"
    assert inspection.main(["rebuild", str(recovered), str(new_review)]) == 0
    for name in _FILES:
        assert _read_private(new_review / name) == _read_private(tmp_path / "complete" / "review" / name)
    assert not (recovered / "review").exists()
    assert inspection.main(["rebuild", str(recovered), str(new_review)]) == 2
    assert inspection.main(["rebuild", str(recovered), str(recovered / "new")]) == 2
    assert inspection.main(["rebuild", str(tmp_path / "stopped"), str(tmp_path / "partial")]) == 2
    assert not (tmp_path / "partial").exists()

    # Corrupt, orphaned, out-of-order, or substituted private records fail closed.
    for scenario in ("orphan", "wrong_digest", "bad_json", "unexpected",
                     "wrong_manifest", "symlink", "public", "later_after_failure"):
        root = tmp_path / ("invalid-" + scenario)
        shutil.copytree(tmp_path / ("stopped" if scenario == "later_after_failure" else "complete"), root)
        if scenario == "orphan":
            (root / "entered-001.json").unlink()
        elif scenario == "wrong_digest":
            marker = root / "entered-001.json"
            marker.write_text(json.dumps({"fixture_digest": "0" * 64, "state": "dispatch_intent"}))
        elif scenario == "bad_json":
            (root / "result-001.json").write_text("{")
        elif scenario == "unexpected":
            (root / "result-003.json").touch()
        elif scenario == "wrong_manifest":
            (root / "manifest.json").write_text("{}")
        elif scenario == "symlink":
            (root / "result-001.json").unlink()
            (root / "result-001.json").symlink_to(tmp_path / "complete" / "result-001.json")
        elif scenario == "public":
            (root / "result-001.json").chmod(0o644)
        else:
            (root / "entered-003.json").write_text("{}")
        assert inspection.inspect_private_batch(root) is None, scenario
    assert not calls

def test_a9_capture_plan_from_saved_primary_capture(monkeypatch, tmp_path, capsys):
    import copy
    import os
    import pytest
    from agent.es.evidence_core import arc_a9_capture_plan as capture_plan
    from agent.es.evidence_core.arc_a9_isolated_replay import _read_private

    if os.name != "posix":
        pytest.skip("private POSIX file boundary")
    tmp_path.chmod(0o700)
    _, fixture, _ = _a9_frozen_report_fixture(monkeypatch)
    policy = {"minimum_cases": 1, "min_full_precision_delta_bps": 0,
              "min_top20_precision_delta_bps": 0, "min_net_relevant_gain": 0,
              "max_elapsed_increase_ms": 0, "max_es_call_increase": 0,
              "max_llm_call_increase": 0, "max_prompt_token_increase": 0,
              "max_completion_token_increase": 0}

    def save(name, value):
        path = tmp_path / name
        path.write_text(json.dumps(value), encoding="utf-8")
        path.chmod(0o600)
        return path

    def entry(name):
        return {"capture": name, "facet_names": ["政策"],
                "min_evidence": 1, "min_sources": 1}

    save("capture.json", [fixture])
    manifest = {"policy": policy, "mode": "nonzero", "cases": [entry("capture.json")]}
    source = save("manifest.json", manifest)
    target = tmp_path / "plan.json"
    capsys.readouterr()
    assert capture_plan.main([str(source), str(target)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "READY_FOR_PRIVATE_REPLAY" and result["eligible"] == 1
    assert result["replay_parity_proven"] is result["production_authorized"] is False
    assert "PRIVATE-QUERY" not in json.dumps(result)
    assert _read_private(target) == {"policy": policy, "mode": "nonzero",
        "cases": [{"fixture": fixture, "facet_names": ["政策"],
                   "min_evidence": 1, "min_sources": 1}]}
    assert target.stat().st_mode & 0o077 == 0
    assert capture_plan.main([str(source), str(target)]) == 2
    assert not capsys.readouterr().out

    # An eligible zero pool is separately prepared, not mixed into nonzero.
    zero = _zero_baseline_fixture()
    save("zero.json", [zero])
    zero_manifest = {**manifest, "mode": "zero", "cases": [entry("zero.json")]}
    plan, result = capture_plan.prepare_capture_plan(zero_manifest, tmp_path)
    assert plan is not None and result["eligible"] == 1
    assert plan["cases"][0]["fixture"] == zero

    # Truncated response blocks the entire plan, without silently dropping it.
    truncated = copy.deepcopy(fixture)
    truncated["response"]["hits"]["total"]["value"] = 2
    save("truncated.json", [truncated])
    blocked = {**manifest, "cases": [entry("capture.json"), entry("truncated.json")]}
    source = save("blocked.json", blocked)
    capsys.readouterr()
    assert capture_plan.main([str(source), str(tmp_path / "blocked-plan.json")]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "BLOCKED" and result["eligible"] == result["ineligible"] == 1
    assert not (tmp_path / "blocked-plan.json").exists()
    save("duplicate.json", [fixture])
    assert capture_plan.prepare_capture_plan(
        {**manifest, "cases": [entry("capture.json"), entry("duplicate.json")]}, tmp_path) is None
    assert capture_plan.prepare_capture_plan(
        {**manifest, "cases": [entry("../capture.json")]}, tmp_path) is None
    link = tmp_path / "link.json"
    link.symlink_to(tmp_path / "capture.json")
    source = save("link-manifest.json", {**manifest, "cases": [entry("link.json")]})
    assert capture_plan.main([str(source), str(tmp_path / "link-plan.json")]) == 2
    assert not (tmp_path / "link-plan.json").exists()
    (tmp_path / "capture.json").chmod(0o644)
    source = save("public-manifest.json", manifest)
    assert capture_plan.main([str(source), str(tmp_path / "public-plan.json")]) == 2
    assert not (tmp_path / "public-plan.json").exists()

def test_a9_private_https_candidate_uses_real_frozen_runner_with_synthetic_transport(monkeypatch, tmp_path):
    import io
    import os
    import ssl
    import time
    import pytest
    from agent.es.evidence_core import arc_a9_private_https as private
    from agent.es.evidence_core.arc_a9_isolated_replay import _read_private

    if os.name != "posix":
        pytest.skip("private POSIX boundary")
    _, fixture, deadline = _a9_frozen_report_fixture(monkeypatch)
    policy = {"minimum_cases": 1, "min_full_precision_delta_bps": 0,
              "min_top20_precision_delta_bps": 0, "min_net_relevant_gain": 0,
              "max_elapsed_increase_ms": 0, "max_es_call_increase": 0,
              "max_llm_call_increase": 0, "max_prompt_token_increase": 0,
              "max_completion_token_increase": 0}
    report = private.PrivateA9Destination("https://127.0.0.1:11443/api/chat",
                                         private.REPORT_MODEL_ID, "synthetic-ca")
    semantic = private.PrivateA9Destination("https://127.0.0.1:11444/api/chat",
                                           "synthetic-semantic", "synthetic-ca")
    context = ssl.create_default_context()
    contexts, calls, grants = [], [], []
    behavior = {"status": 200, "encoding": "identity", "done": True}

    def build_context(*, cadata):
        assert cadata == "synthetic-ca"
        contexts.append(cadata)
        return context

    class Response:
        def __init__(self, data):
            self.raw = io.BytesIO(data)
            self.status = behavior["status"]
        def getheader(self, name, default=None):
            return behavior["encoding"] if name == "Content-Encoding" else default
        def read(self, size):
            assert self.status == 200 and behavior["encoding"] == "identity"
            return self.raw.read(size)

    class Connection:
        def __init__(self, host, port, *, timeout, context):
            assert host == "127.0.0.1" and port in (11443, 11444)
            assert 0 < timeout <= 8 and context.check_hostname
            self.port = port
        def request(self, method, path, *, body, headers):
            assert method == "POST" and path == "/api/chat"
            assert headers["Accept-Encoding"] == "identity"
            assert (self.port, body) in [(g["destination"].endpoint.endswith(":11444/api/chat")
                                        and 11444 or 11443, g["request_body"]) for g in grants]
            data = json.loads(body)
            calls.append((self.port, data))
            assert data["stream"] is False
            if self.port == 11444:
                assert data["options"]["num_predict"] == 512
                passages = json.loads(data["messages"][1]["content"])["passages"]
                content = json.dumps([{"ordinal": p["ordinal"], "entity": True, "facet": True}
                                      for p in passages])
            else:
                assert data["model"] == private.REPORT_MODEL_ID
                assert data["options"]["num_predict"] == 4096
                content = "合成測試報告 [1]"
            self.response = Response(json.dumps({"done": behavior["done"],
                "message": {"role": "assistant", "content": content},
                "prompt_eval_count": 12, "eval_count": 7}).encode())
        def getresponse(self):
            return self.response
        def close(self):
            pass

    monkeypatch.setattr(private.ssl, "create_default_context", build_context)
    monkeypatch.setattr(private.http.client, "HTTPSConnection", Connection)

    def grant(**kw):
        grants.append(kw)
        return True

    def run(folder, mode="nonzero", case=fixture, sem_grant=grant, rep_grant=grant):
        plan = {"policy": policy, "mode": mode, "cases": [
            {"fixture": case, "facet_names": ["政策"], "min_evidence": 1, "min_sources": 1}]}
        return private.run_private_https_batch(plan, tmp_path / folder,
            report_destination=report, semantic_destination=semantic,
            check_report_egress=rep_grant, check_semantic_egress=sem_grant,
            deadline=time.monotonic() + 120)

    for mode, case in (("nonzero", fixture), ("zero", _zero_baseline_fixture())):
        calls.clear()
        grants.clear()
        result = run(mode, mode, case)
        assert result["status"] == "REVIEW_BUNDLE_CREATED" and result["completed"] == 1
        assert [port for port, _ in calls] == [11444, 11443, 11443]
        observed = _read_private(tmp_path / mode / "result-001.json")
        slots = observed["adapter_observation"]["callbacks"]
        for slot in slots.values():
            assert slot["ollama_reported_usage"]["prompt_eval_count"]["observed_sum"] == 12
            assert slot["ollama_reported_usage"]["eval_count"]["observed_sum"] == 7
        assert slots["semantic"]["adapter_attempts"]["a6_semantic_https"] == 1
        assert slots["baseline_report"]["adapter_attempts"]["ollama_chat"] == 1
        assert observed["pair"]["production_authorized"] is False
        assert all("source_id" not in json.loads(data["messages"][1]["content"])
                   for port, data in calls if port == 11444)

    calls.clear()
    denied = run("denied", sem_grant=lambda **kw: False)
    assert denied["completed"] == 0 and not calls
    calls.clear()
    denied = run("report-denied", rep_grant=lambda **kw: False)
    assert denied["completed"] == 0 and [port for port, _ in calls] == [11444]

    # Refuse a redirect without consuming its body or attempting another call.
    calls.clear()
    behavior["status"] = 302
    invalid = run("redirect")
    assert invalid["completed"] == 0 and len(calls) == 1
    behavior["status"] = 200
    calls.clear()
    behavior["encoding"] = "gzip"
    invalid = run("compressed")
    assert invalid["completed"] == 0 and len(calls) == 1
    behavior["encoding"] = "identity"
    calls.clear()
    behavior["done"] = False
    invalid = run("not-done")
    assert invalid["completed"] == 0 and len(calls) == 1
    behavior["done"] = True

    calls.clear()
    def revoked(**kw):
        grants.append(kw)
        return not calls
    invalid = run("revoked-after-dispatch", sem_grant=revoked)
    assert invalid["completed"] == 0 and len(calls) == 1

    # P1: the last report-policy callback can revoke semantic permission
    # after the pair runner checked it. Assert no candidate POST.
    for mode, case in (("nonzero", fixture), ("zero", _zero_baseline_fixture())):
        calls.clear()
        grants.clear()
        state = {"semantic_live": True, "candidate_checks": 0}

        def semantic_live(**kw):
            grants.append(kw)
            return state["semantic_live"]

        def report_revokes_semantic(**kw):
            grants.append(kw)
            if kw["arm"] == "candidate":
                state["candidate_checks"] += 1
                if state["candidate_checks"] == 2:
                    state["semantic_live"] = False
            return True

        invalid = run("candidate-revoked-" + mode, mode, case,
                      sem_grant=semantic_live, rep_grant=report_revokes_semantic)
        assert state["candidate_checks"] == 2 and not state["semantic_live"]
        assert invalid["completed"] == 0 and invalid["saved_incomplete"] == 1
        assert [port for port, _ in calls] == [11444, 11443]
        saved = _read_private(tmp_path / ("candidate-revoked-" + mode) / "result-001.json")
        assert saved["pair"] is None
        slots = saved["adapter_observation"]["callbacks"]
        assert slots["candidate_report"]["adapter_attempts"]["ollama_chat"] == 0
        assert slots["candidate_report"]["outcome"] == "raised"
        assert slots["baseline_report"]["adapter_attempts"]["ollama_chat"] == 1
        assert slots["semantic"]["adapter_attempts"]["a6_semantic_https"] == 1

    for endpoint in ("http://127.0.0.1:11443/api/chat",
                     "https://example.invalid:11443/api/chat",
                     "https://8.8.8.8:11443/api/chat",
                     "https://127.0.0.1:11443/api/chat?x=1",
                     "https://user@127.0.0.1:11443/api/chat"):
        with pytest.raises(ValueError):
            private.PrivateA9Destination(endpoint, "model", "synthetic-ca")
