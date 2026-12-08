"""Synthetic executable N-round loop, no real ES provider or Report Job."""
from __future__ import annotations

import json

import pytest

from agent.adaptive_retrieval.contracts import DateWindow, QueryConstraints
from agent.adaptive_retrieval.coordinator import AdaptiveRequestCoordinator
from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
from agent.adaptive_retrieval.planner import AdaptiveRetrievalPlanner
from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
from agent.adaptive_retrieval.trusted_execution_loop import (
    TrustedNroundExecutionError, run_trusted_nround,
)
from test_sraf_nround_es_pit_adapter import FakeES, _page
from test_sraf_shared_evidence_budget import _hit as canonical_hit, D0


def _setup(*, max_es_calls=24, max_rounds=8, cooperative=False, proposal_transform=None):
    clock = [0.0]
    constraints = QueryConstraints(
        question="PRIVATE_請分析2023年甲軸乙軸丙軸與外交影響",
        event_date=DateWindow(D0, D0, "day", "explicit_user", D0),
        analysis_date=DateWindow(),
        allowed_indexes=("news_test",),
        required_entities=("甲軸",),
        original_core_terms=("甲軸", "乙軸", "丙軸"),
    )
    planner_calls = []
    def fake_planner(prompt, *, system_prompt):
        planner_calls.append(1)
        proposal = {
            "action": "search", "reason_code": "COVERAGE_GAP",
            "optional_terms": ["聯合國聲明"],
            "target_aspects": ["外交回應"],
        }
        if cooperative:
            proposal.update(replacement_core_terms=["甲軸", "外交回應"],
                            replacement_term_groups=[["甲軸"], ["外交回應", "聯合國聲明"]])
        if proposal_transform is not None:
            proposal_transform(proposal)
        return json.dumps(proposal, ensure_ascii=False)
    budget = RequestAdmissionBudget(
        clock=lambda: clock[0], max_es_calls=max_es_calls, max_rounds=max_rounds)
    coordinator = AdaptiveRequestCoordinator(
        constraints=constraints,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸"),
        budget=budget, planner=AdaptiveRetrievalPlanner(
            fake_planner, _cooperative_lexical_enabled=cooperative),
    )
    evaluator = RequestWideCoverageEvaluator(
        constraints=constraints, target_aspects=("外交回應",),
        min_evidence_per_target=2, min_sources_per_target=2,
    )
    return coordinator, constraints, evaluator, budget, planner_calls, clock


def _verified_page(name, *, count=2):
    doc = canonical_hit(count, "PRIVATE_DOC_" + name, inner=False)
    doc["sort"] = [5.0, 100, name]
    return _page([doc])


def _run(c, scope, ev, es, *, assessor=None, attestor=None, **kwargs):
    return run_trusted_nround(
        coordinator=c,
        constraints=scope, evaluator=ev,
        authorized_indexes=("news_test",), es_client=es,
        semantic_assessor=(
            (lambda target, evidence: True) if assessor is None else assessor),
        attest_whole_query_scope=(
            (lambda plan, result: True) if attestor is None else attestor),
        query_for_snippet="甲軸乙軸丙軸",
        **kwargs,
    )


def test_full_two_round_synthetic_loop_uses_real_pit_bridge_and_semantic_coverage():
    c, scope, evaluator, budget, planner_calls, clock = _setup()
    es = FakeES(_verified_page("A"), _verified_page("B"))
    inspected = []
    def assess(target, private):
        inspected.append((target.kind, private.text, private.date_iso))
        return True
    attest_calls = []
    def attest(plan, result):
        attest_calls.append((
            plan.round_number, result.query_plan_complete,
            result.request_wide_attested))
        return True
    result = _run(c, scope, evaluator, es, assessor=assess, attestor=attest)
    assert len(result.rounds) == 2
    assert [r.round_number for r in result.rounds] == [1, 2]
    assert planner_calls == [1]
    assert attest_calls == [(1, True, False), (2, True, False)]
    assert len(inspected) == 8  # 2 passages x 2 facets x 2 rounds
    assert all(when == D0 for _, _, when in inspected)
    assert c.safe_progress()["termination"] == "SUFFICIENT"
    assert c.safe_progress()["completed_rounds"] == 2
    assert c.history[0].coverage_sufficient is False
    assert c.history[1].coverage_sufficient is True
    assert c.history[1].known_sources == 2
    assert c.history[1].newly_verified_evidence == 2
    assert len(es.searches) == 2
    assert [kind for kind, _ in es.calls] == [
        "open", "search", "close", "open", "search", "close"]
    assert budget.snapshot().remaining_es_calls == 20  # two PIT opens + two pages
    safe = json.dumps(result.safe_audit(), ensure_ascii=False)
    assert result.safe_audit()["report_job"] == "NOT_INTEGRATED"
    assert result.safe_audit()["word_generated"] is False
    for secret in ("PRIVATE_DOC", "news_test", "甲軸", D0):
        assert secret not in safe
    assert "PRIVATE_DOC" not in repr(result)


def test_external_request_wide_scope_proof_required_even_with_complete_pit():
    c, scope, ev, _, calls, _ = _setup()
    es = FakeES(_verified_page("A"))
    semantics = []
    with pytest.raises(TrustedNroundExecutionError, match="trusted_nround_execution_failed"):
        _run(c, scope, ev, es, assessor=lambda *a: semantics.append(1) or True,
             attestor=lambda *_: False)
    assert semantics == []
    assert len(es.searches) == 1
    assert c.history == ()
    assert c.safe_progress()["phase"] == "TERMINAL"
    assert c.safe_progress()["ready_for_external_report_generation"] is False
    assert calls == []


def test_caller_attestor_non_boolean_cannot_pretend_to_be_true():
    c, scope, ev, _, calls, _ = _setup()
    with pytest.raises(TrustedNroundExecutionError):
        _run(c, scope, ev, FakeES(_verified_page("A")),
             attestor=lambda *_: "true")
    assert c.history == ()
    assert calls == []


def test_semantic_verifier_failure_never_commits_coverage_or_plans_more_rounds():
    c, scope, ev, _, calls, _ = _setup()
    def invalid_semantics(*_):
        raise RuntimeError("PRIVATE_LLM_RESPONSE_URL")
    with pytest.raises(TrustedNroundExecutionError) as err:
        _run(c, scope, ev, FakeES(_verified_page("A")),
             assessor=invalid_semantics)
    assert "PRIVATE_" not in str(err.value)
    assert c.history == ()
    assert calls == []
    assert c.safe_progress()["termination"] == "CANCELLED"


def test_missing_semantic_assessor_rejected_before_first_es_io():
    c, scope, ev, _, calls, _ = _setup()
    es = FakeES(_verified_page("A"))
    with pytest.raises(TrustedNroundExecutionError, match="invalid_trusted_nround_context"):
        run_trusted_nround(
            coordinator=c, constraints=scope,
            evaluator=ev, authorized_indexes=("news_test",),
            es_client=es, semantic_assessor=None,
            attest_whole_query_scope=lambda *_: True,
            query_for_snippet="甲軸乙軸丙軸",
        )
    assert es.calls == []
    assert c.safe_progress()["phase"] == "CREATED"


def test_failed_pit_or_partial_shards_cannot_return_partial_rounds():
    c, scope, ev, _, calls, _ = _setup()
    es = FakeES(_page([canonical_hit(1, "PRIVATE")], successful=1))
    with pytest.raises(TrustedNroundExecutionError):
        _run(c, scope, ev, es)
    assert c.history == ()
    assert calls == []
    assert c.safe_progress()["phase"] == "TERMINAL"


def test_operator_cap_does_not_publish_incomplete_multi_round_result():
    c, scope, ev, budget, calls, _ = _setup()
    es = FakeES(_verified_page("A"))
    with pytest.raises(TrustedNroundExecutionError):
        _run(c, scope, ev, es, max_rounds=1)
    assert c.safe_progress()["phase"] == "TERMINAL"
    assert c.safe_progress()["ready_for_external_report_generation"] is False
    assert c.safe_progress()["completed_rounds"] == 1
    assert calls == []  # no unexecutable next strategy was purchased
    assert budget.rounds_started == 1


@pytest.mark.parametrize("cutoff_at", ["after_scope", "after_semantic"])
def test_expired_retrieval_budget_after_callbacks_fails_closed(cutoff_at):
    c, scope, ev, _, calls, clock = _setup()
    es = FakeES(_verified_page("A"))
    def attest(*_):
        if cutoff_at == "after_scope":
            clock[0] = 1900.0
        return True
    semantic_calls = []
    def assessor(*_):
        semantic_calls.append(1)
        if cutoff_at == "after_semantic":
            clock[0] = 1900.0
        return True
    with pytest.raises(TrustedNroundExecutionError):
        _run(c, scope, ev, es, attestor=attest, assessor=assessor)
    assert c.safe_progress()["phase"] == "TERMINAL"
    assert c.safe_progress()["completed_rounds"] == 0
    assert calls == []
    assert len(semantic_calls) == (0 if cutoff_at == "after_scope" else 1)


def test_cancel_during_semantic_callback_is_not_reversed():
    c, scope, ev, _, calls, clock = _setup()
    es = FakeES(_verified_page("A"))
    semantic_calls = []
    def cancel(*_):
        semantic_calls.append(1)
        c.cancel()
        return True
    with pytest.raises(TrustedNroundExecutionError):
        _run(c, scope, ev, es, assessor=cancel)
    assert c.safe_progress()["phase"] == "TERMINAL"
    assert c.history == ()
    assert calls == []
    assert semantic_calls == [1]


def test_arc_shadow_budget_is_shared_between_deep_rounds_and_sealed(monkeypatch, caplog):
    from agent.adaptive_retrieval import trusted_execution_loop as loop
    from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits, current_arc_budget
    # A one-round-sized request budget deliberately exhausts before round 2.
    monkeypatch.setenv("SRAF_ARC_GROUP_FREQUENCY", "shadow")
    created = []
    c, scope, evaluator, budget, planner_calls, _ = _setup()

    def factory(*, model_window_guard):
        assert model_window_guard == budget.optional_model_window_open
        child = ArcRequestBudget(
            request_limit=ArcUnits(slices=2, hits=256, rows=512, chars=262144),
            round_limit=ArcUnits(slices=2, hits=256, rows=512, chars=262144),
            model_window_guard=model_window_guard,
        )
        created.append(child)
        return child

    monkeypatch.setattr(loop, "ArcRequestBudget", factory)
    es = FakeES(_verified_page("A"), _verified_page("B"))
    result = _run(c, scope, evaluator, es)
    assert len(result.rounds) == 2
    assert c.safe_progress()["termination"] == "SUFFICIENT"
    assert len(es.searches) == 2 and planner_calls == [1]
    assert budget.snapshot().remaining_es_calls == 20
    prefix = "SRAF_ARC_GROUP_FREQUENCY="
    rows = [json.loads(r.getMessage().split(prefix, 1)[1])
            for r in caplog.records if r.getMessage().startswith(prefix)]
    assert len(rows) == 4
    assert all(r["status"] == "observed_sample" for r in rows[:2])
    assert all(r["status"] == "shared_budget_exhausted" for r in rows[2:])
    assert len(created) == 1
    owned = created[0]
    total, rounds = owned.snapshot()
    assert total == ArcUnits(slices=2, hits=256, rows=512, chars=262144)
    assert set(rounds) == {1}
    assert current_arc_budget() is None
    assert not owned.reserve(2, ArcUnits(slices=1))


def test_arc_deep_scope_restored_and_sealed_on_failed_attestation(monkeypatch):
    from agent.adaptive_retrieval import trusted_execution_loop as loop
    from agent.es.arc_request_budget import (
        ArcRequestBudget, ArcUnits, bind_arc_budget, current_arc_budget,
    )
    monkeypatch.setenv("SRAF_ARC_GROUP_FREQUENCY", "shadow")
    parent = ArcRequestBudget()
    created = []
    c, scope, ev, budget, _, _ = _setup()

    def factory(*, model_window_guard):
        assert model_window_guard == budget.optional_model_window_open
        child = ArcRequestBudget(model_window_guard=model_window_guard)
        created.append(child)
        return child

    monkeypatch.setattr(loop, "ArcRequestBudget", factory)
    with bind_arc_budget((parent, 3)):
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, FakeES(_verified_page("A")), attestor=lambda *_: False)
        assert current_arc_budget() == (parent, 3)
    assert parent.snapshot()[0] == ArcUnits()
    assert len(created) == 1
    owned = created[0]
    assert owned.snapshot()[0] == ArcUnits()
    assert not owned.reserve(1, ArcUnits(slices=1))
    assert current_arc_budget() is None


def test_arc_deep_time_fence_uses_parent_clock_and_shared_round_slots(monkeypatch):
    from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits
    _, _, _, parent, _, clock = _setup()
    arc = ArcRequestBudget(model_window_guard=parent.optional_model_window_open)
    assert not arc.reserve(1, ArcUnits(llm_calls=1))
    assert parent.admit("round")
    clock[0] = 1775
    assert arc.reserve(1, ArcUnits(llm_calls=1))
    assert not arc.reserve(1, ArcUnits(llm_calls=1))
    assert parent.admit("round")
    clock[0] = 1775.01
    assert not arc.reserve(2, ArcUnits(llm_calls=1))
    assert arc.model_window_open(admission=False)
    clock[0] = 1800
    assert not arc.model_window_open(admission=False)
    assert arc.snapshot()[0] == ArcUnits(llm_calls=1)
    assert arc.reserve(2, ArcUnits(slices=1))
    arc.seal()
    assert not arc.model_window_open(admission=False)


@pytest.mark.parametrize("bad", [False, None, "true", 1])
def test_arc_parent_time_fence_requires_literal_true(bad):
    from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits
    arc = ArcRequestBudget(model_window_guard=lambda **kw: bad)
    assert not arc.reserve(1, ArcUnits(llm_calls=1))
    assert arc.reserve(1, ArcUnits(slices=1))


def test_arc_parent_time_fence_clock_failure_and_generation_claim():
    from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits
    _, _, _, parent, _, clock = _setup()
    arc = ArcRequestBudget(model_window_guard=parent.optional_model_window_open)
    assert parent.admit("round")
    for value in (-1, float("nan"), float("inf"), None):
        clock[0] = value
        assert not arc.reserve(1, ArcUnits(llm_calls=1))
    clock[0] = 100
    assert parent.claim_report_generation(1) > 0
    assert not arc.reserve(1, ArcUnits(llm_calls=1))


def _callback_resource_records(caplog):
    return [json.loads(row.getMessage().split("SRAF_ARC_DEEP_CALLBACK_RESOURCE=", 1)[1])
            for row in caplog.records
            if row.getMessage().startswith("SRAF_ARC_DEEP_CALLBACK_RESOURCE=")]


@pytest.mark.parametrize("mode", ["shadow", "off"])
def test_arc_deep_callback_resource_counts_actual_planner_and_semantic_boundaries(monkeypatch, caplog, mode):
    from agent.adaptive_retrieval.arc_deep_resource_metrics import _SCOPE
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", mode)
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY", "off")
    monkeypatch.setenv("SRAF_ARC_REVIEW_DEEP", "off")
    c, scope, ev, _, planner_calls, _ = _setup()
    planner_lengths, semantic_lengths = [], []
    original = c._planner.llm_call
    def planner(prompt, *, system_prompt):
        result = original(prompt, system_prompt=system_prompt)
        planner_lengths.append((len(prompt) + len(system_prompt), len(result)))
        return result
    c._planner.llm_call = planner

    def assessor(target, evidence):
        semantic_lengths.append(len(target.label) + len(evidence.text))
        return True

    result = _run(c, scope, ev, FakeES(_verified_page("A"), _verified_page("B")),
                  assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert planner_calls == [1] and len(semantic_lengths) == 8
    rows = _callback_resource_records(caplog)
    if mode == "off":
        assert rows == []
    else:
        assert len(rows) == 1
        row = rows[0]
        assert row["status"] == "completed"
        assert row["provider_llm_calls"] is row["prompt_tokens"] is row["completion_tokens"] is None
        p, s = row["callbacks"]["planner"], row["callbacks"]["semantic_witness"]
        assert (p["attempted"], p["returned"], p["raised"]) == (1, 1, 0)
        assert (p["input_chars"], p["output_chars"]) == planner_lengths[0]
        assert (s["attempted"], s["returned"], s["raised"]) == (8, 8, 0)
        assert s["input_chars"] == sum(semantic_lengths) and s["output_chars"] == 0
        assert p["elapsed_ms"] >= 0 and s["elapsed_ms"] >= 0
        assert "PRIVATE" not in json.dumps(row) and "甲軸" not in json.dumps(row, ensure_ascii=False)
    assert _SCOPE.get() is None


@pytest.mark.parametrize("problem", ["semantic_error", "planner_error", "invalid_planner_return"])
def test_arc_deep_callback_resource_distinguishes_returns_from_raised(monkeypatch, caplog, problem):
    from agent.adaptive_retrieval.arc_deep_resource_metrics import _SCOPE
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY", "off")
    monkeypatch.setenv("SRAF_ARC_REVIEW_DEEP", "off")
    c, scope, ev, _, _, _ = _setup()
    def planner(*a, **k):
        if problem == "planner_error":
            raise RuntimeError("PRIVATE_PLANNER")
        return "PRIVATE_INVALID_JSON"
    c._planner.llm_call = planner
    def assessor(*args):
        if problem == "semantic_error":
            raise RuntimeError("PRIVATE_WITNESS")
        return True
    if problem == "semantic_error":
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, FakeES(_verified_page("A")), assessor=assessor)
    else:
        result = _run(c, scope, ev, FakeES(_verified_page("A")), assessor=assessor)
        assert result.progress["termination"] == "PLANNER_FAILED_CLOSED"
    row, = _callback_resource_records(caplog)
    assert row["status"] == "failed"
    p, s = row["callbacks"]["planner"], row["callbacks"]["semantic_witness"]
    if problem == "semantic_error":
        assert (s["attempted"], s["returned"], s["raised"]) == (1, 0, 1)
        assert p["attempted"] == 0
    else:
        assert (s["attempted"], s["returned"], s["raised"]) == (4, 4, 0)
        assert p["attempted"] == 1
        assert p["raised"] == int(problem == "planner_error")
        assert p["returned"] == int(problem == "invalid_planner_return")
    assert "PRIVATE" not in json.dumps(row)
    assert _SCOPE.get() is None


@pytest.mark.parametrize("case", ["default", "flag_off", "pilot", "revoked", "nonempty"])
def test_arc_deep_a2_candidate_expansion_requires_empty_attested_round(monkeypatch, caplog, case):
    from agent.adaptive_retrieval.es_pit_adapter import _query
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_BILINGUAL", "off" if case == "flag_off" else "shadow")
    for flag in ("DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    c, scope, ev, budget, _, _ = _setup()
    prompts, semantic = [], []
    term = "United Nations statement"
    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        if case == "revoked":
            monkeypatch.setenv("SRAF_ARC_BILINGUAL", "off")
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": [term], "target_aspects": ["外交回應"]})
    c._planner = AdaptiveRetrievalPlanner(planner, _arc_deep_hint_enabled=True,
        _arc_deep_candidate_expansion_enabled=case != "default")
    first = _verified_page("C") if case == "nonempty" else _page([])
    a, b = _verified_page("A"), _verified_page("B")
    second = _page(a["hits"]["hits"] + b["hits"]["hits"])
    es = FakeES(first, second)
    def assessor(*args):
        semantic.append(1)
        return True
    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(prompts) == 1 and len(es.searches) == 2
    assert len(semantic) == (12 if case == "nonempty" else 8)
    advisory = prompts[0]["arc_advisory_read_only"]
    assert ("candidate_expansion_guidance" in advisory) == (case in ("pilot", "revoked"))
    assert [kind for kind, _ in es.calls] == ["open", "search", "close"] * 2
    assert budget.snapshot().remaining_es_calls == 20
    first_body, second_body = (call["body"] for call in es.searches)
    base = _query(scope, optional_terms=(term,), page_size=50)
    actual = second_body["query"]["function_score"]["query"]["bool"]
    baseline = base["query"]["function_score"]["query"]["bool"]
    assert actual["filter"] == baseline["filter"] == first_body["query"]["function_score"]["query"]["bool"]["filter"]
    assert actual["minimum_should_match"] == baseline["minimum_should_match"]
    if case == "pilot":
        # Only the existing synonym OR candidate clause differs.
        from agent.es.reference_text import get_reference_text_field
        expected = {"match": {get_reference_text_field(): {"query": term, "operator": "or"}}}
        changed = [i for i, (left, right) in enumerate(zip(actual["should"], baseline["should"]))
                   if left != right]
        assert len(actual["should"]) == len(baseline["should"]) and len(changed) == 1
        i = changed[0]
        assert actual["should"][i]["bool"]["should"] == baseline["should"][i]["bool"]["should"] + [expected]
    else:
        assert actual == baseline
    assert "candidate_expansion_guidance" not in json.dumps(result.safe_audit())
    first, second = _round_outcomes(caplog)
    assert first["applied_strategy"] == "baseline"
    assert second["applied_strategy"] == ("a2_expand" if case == "pilot" else "baseline")
    assert second["new_semantically_supported_evidence"] == 4
    assert second["newly_covered_targets"] == 2
    assert second["planner_callback_attempts"] == 1
    assert second["semantic_callback_attempts"] == 8


@pytest.mark.parametrize("case", ["focus", "expand", "default", "revoked", "off"])
def test_arc_deep_pressure_query_pilot_changes_only_optional_candidate_strategy(monkeypatch, caplog, case):
    from dataclasses import replace
    from agent.adaptive_retrieval.es_pit_adapter import _query, _required_entity_filter
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_GROUP_FREQUENCY", "off")
    monkeypatch.setenv("SRAF_ARC_TIGHTEN", "shadow")
    monkeypatch.setenv("SRAF_ARC_RELAX", "off" if case == "off" else "shadow")
    for flag in ("DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    _, old, _, budget, _, _ = _setup()
    scope = replace(old, question="主題：甲軸\n" + old.question,
                    original_core_terms=("甲軸", "乙軸", "丙軸", "丁軸"))
    prompts, semantic = [], []
    term = "外交斡旋"
    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        if case == "revoked":
            monkeypatch.setenv("SRAF_ARC_RELAX", "off")
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": [term], "target_aspects": ["外交回應"]})
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",), ("丁軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸", "丁軸"),
        budget=budget, planner=AdaptiveRetrievalPlanner(planner,
            _arc_deep_hint_enabled=True, _arc_deep_pressure_query_enabled=case != "default"))
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=("外交回應",))
    if case == "focus":
        hits = []
        for i in range(24):
            hit = _verified_page("FIRST" + str(i))["hits"]["hits"][0]
            for j, row in enumerate(hit["_source"]["multidim_event_json"][0]["evidence_snippets"]):
                row["text"] = ("甲軸乙軸丙軸丁軸" if i < 12 else "甲軸乙軸丙軸") + f"資料{i}-{j}"
            hits.append(hit)
    else:
        hits = _verified_page("FIRST")["hits"]["hits"]
        hits[0]["_source"]["multidim_event_json"][0]["evidence_snippets"][1]["text"] = "甲軸乙軸其他候選"
    second = _verified_page("A")["hits"]["hits"] + _verified_page("B")["hits"]["hits"]
    es = FakeES(_page(hits), _page(second))
    def assessor(*args):
        semantic.append(1)
        return c.safe_progress()["round"] == 2
    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(prompts) == 1 and len(es.searches) == 2
    assert len(semantic) == (104 if case == "focus" else 10)
    mode = "focus" if case == "focus" else "expand" if case in ("expand", "revoked") else "none"
    guidance = prompts[0]["arc_advisory_read_only"].get("pressure_query_guidance")
    assert (guidance["mode"] if guidance else "none") == mode
    base = _query(scope, optional_terms=(term,), page_size=50)
    actual = es.searches[1]["body"]["query"]["function_score"]
    expected = base["query"]["function_score"]
    assert actual["query"]["bool"]["filter"] == expected["query"]["bool"]["filter"]
    assert actual["query"]["bool"]["minimum_should_match"] == expected["query"]["bool"]["minimum_should_match"]
    if case == "focus":
        assert actual["query"] == expected["query"]
        assert actual["functions"] == expected["functions"] + [{
            "filter": {"bool": {"should": [_required_entity_filter(term)], "minimum_should_match": 1}},
            "weight": 2.0}]
    elif case == "expand":
        assert actual == _query(scope, optional_terms=(term,), page_size=50,
                                _arc_candidate_expansion=True)["query"]["function_score"]
        assert actual != expected
    else:
        assert actual == expected
    assert budget.snapshot().remaining_es_calls == 20
    assert "pressure_query_guidance" not in json.dumps(result.safe_audit())
    first, second = _round_outcomes(caplog)
    assert first["applied_strategy"] == "baseline"
    assert second["applied_strategy"] == ({"focus": "a5_focus", "expand": "a6_expand"}.get(case, "baseline"))
    assert second["new_semantically_supported_evidence"] == 4
    assert second["newly_covered_targets"] == 2
    assert second["planner_callback_attempts"] == 1


@pytest.mark.parametrize("invalid", ["true", None, "force_relax", 1])
def test_arc_pressure_query_is_not_a_model_or_unvalidated_constructor_option(invalid):
    with pytest.raises(ValueError, match="invalid_arc_pressure_query_pilot"):
        AdaptiveRetrievalPlanner(lambda *a, **k: "", _arc_deep_hint_enabled=True,
                                 _arc_deep_pressure_query_enabled=invalid)


def test_arc_pressure_query_requires_explicit_a7_opt_in():
    with pytest.raises(ValueError, match="invalid_arc_pressure_query_pilot"):
        AdaptiveRetrievalPlanner(lambda *a, **k: "", _arc_deep_pressure_query_enabled=True)


def _round_outcomes(caplog):
    return [json.loads(row.getMessage().split("SRAF_ARC_DEEP_ROUND_OUTCOME=", 1)[1])
            for row in caplog.records
            if row.getMessage().startswith("SRAF_ARC_DEEP_ROUND_OUTCOME=")]


@pytest.mark.parametrize("case", ["gain", "repeat", "disabled", "checkpoint_denied"])
def test_arc_deep_round_outcome_uses_actual_cumulative_gain_and_callback_deltas(monkeypatch, caplog, case):
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off" if case == "disabled" else "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY", "off")
    monkeypatch.setenv("SRAF_ARC_REVIEW_DEEP", "off")
    c, scope, ev, _, _, _ = _setup()
    if case == "repeat":
        # A repeated exact passage/source is not a new verified gain.
        calls = [0]
        def planner(prompt, *, system_prompt):
            calls[0] += 1
            return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                    "optional_terms": ["聯合國聲明"], "target_aspects": ["外交回應"]} if calls[0] == 1 else
                    {"action": "stop", "reason_code": "NO_EXPECTED_GAIN",
                     "optional_terms": [], "target_aspects": []})
        c._planner.llm_call = planner
    es = FakeES(_verified_page("A"), _verified_page("A" if case == "repeat" else "B"))
    if case == "checkpoint_denied":
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, es, checkpoint_sink=lambda state: state["completed_rounds"] == 0)
        assert _round_outcomes(caplog) == []
        return
    result = _run(c, scope, ev, es)
    if case == "disabled":
        assert _round_outcomes(caplog) == []
        return
    first, second = _round_outcomes(caplog)
    assert first["round"] == 1 and second["round"] == 2
    assert first["new_canonical_evidence"] == 2 and first["new_canonical_sources"] == 1
    assert first["new_semantically_supported_evidence"] == 2
    assert first["newly_covered_targets"] == 0 and first["remaining_targets"] == 2
    assert first["planner_callback_attempts"] == 0
    assert second["new_canonical_evidence"] == (0 if case == "repeat" else 2)
    assert second["new_canonical_sources"] == (0 if case == "repeat" else 1)
    assert second["new_semantically_supported_evidence"] == (0 if case == "repeat" else 2)
    assert second["new_semantically_supported_sources"] == (0 if case == "repeat" else 1)
    assert second["newly_covered_targets"] == (0 if case == "repeat" else 2)
    assert second["remaining_targets"] == (2 if case == "repeat" else 0)
    assert second["planner_callback_attempts"] == 1
    for row in (first, second):
        assert row["semantic_callback_attempts"] == 4
        assert row["es_attempts_by_kind"] == {
            "pit_open": 1, "canonical_page": 1, "pit_close": 1, "optional_frequency": 0}
        assert row["provider_llm_calls"] is row["prompt_tokens"] is row["completion_tokens"] is None
        assert "PRIVATE" not in json.dumps(row)
    assert "applied_strategy" not in json.dumps(result.safe_audit())


@pytest.mark.parametrize("case", ["pilot", "default", "metrics_off", "revoked"])
def test_arc_feedback_avoids_immediate_repeat_of_actual_zero_gain_a2(monkeypatch, caplog, case):
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_BILINGUAL", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off" if case == "metrics_off" else "shadow")
    for flag in ("DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    c, scope, ev, budget, _, _ = _setup()
    prompts = []
    terms = ["United Nations statement", "diplomatic response"]
    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        if case == "revoked" and len(prompts) == 1:
            monkeypatch.setenv("SRAF_ARC_BILINGUAL", "off")
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": [terms[len(prompts)-1]], "target_aspects": ["外交回應"]})
    c._planner = AdaptiveRetrievalPlanner(planner, _arc_deep_hint_enabled=True,
        _arc_deep_candidate_expansion_enabled=True, _arc_deep_feedback_enabled=case != "default")
    second = _page([])
    third = _page(_verified_page("A")["hits"]["hits"] + _verified_page("B")["hits"]["hits"])
    es = FakeES(_page([]), second, third)
    result = _run(c, scope, ev, es)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(prompts) == 2 and len(es.searches) == 3
    second_advice = prompts[1]["arc_advisory_read_only"]
    if case in ("pilot", "revoked"):
        outcome = second_advice["previous_round_outcome"]
        assert outcome["applied_strategy"] == ("a2_expand" if case == "pilot" else "baseline")
        assert outcome["target_deficit_reduction"] == 0
        assert outcome["avoid_immediate_repeat"] is (case == "pilot")
    else:
        assert "previous_round_outcome" not in second_advice
    assert ("candidate_expansion_guidance" in second_advice) == (case in ("default", "metrics_off"))
    if case != "metrics_off":
        assert [r["applied_strategy"] for r in _round_outcomes(caplog)] == [
            "baseline", "baseline" if case == "revoked" else "a2_expand",
            "a2_expand" if case == "default" else "baseline"]
    assert budget.snapshot().remaining_es_calls == 18
    assert "previous_round_outcome" not in json.dumps(result.safe_audit())


@pytest.mark.parametrize("mode", ["a2_expand", "a5_focus", "a6_expand", "baseline"])
@pytest.mark.parametrize("reduction", [0, 1, None])
def test_arc_feedback_zero_global_gain_does_not_hide_partial_facet_progress(monkeypatch, mode, reduction):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepRoundFeedback
    from test_sraf_adaptive_planner_contract import make_scope, round1
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow")
    scope = make_scope()
    latest = replace(round1(new=0), number=2)
    feedback = DeepRoundFeedback(scope, latest, mode, (0, 0, 0, 0, 0), reduction)
    data = feedback.payload_for(scope, latest)
    assert data["avoid_immediate_repeat"] is (mode != "baseline" and reduction == 0)
    assert feedback.payload_for(replace(scope), latest) is None
    assert feedback.payload_for(scope, replace(latest)) is None


@pytest.mark.parametrize("mode", ["a2_expand", "a5_focus", "a6_expand", "baseline"])
@pytest.mark.parametrize("semantic,reduction,expected", [
    ((0, 0, 0), 0, True),
    ((0, 0, 0), None, False),
    ((0, 0, 0), 1, False),
    ((1, 0, 0), 0, False),
    ((1, 1, 0), 0, False),
    ((0, 0, 1), 0, False),
])
def test_arc_feedback_canonical_gain_is_not_semantic_marginal_gain(
        monkeypatch, mode, semantic, reduction, expected):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepRoundFeedback
    from test_sraf_adaptive_planner_contract import make_scope, round1
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow")
    scope = make_scope()
    latest = replace(round1(new=2), number=2, verified_evidence=4, known_sources=2)
    feedback = DeepRoundFeedback(scope, latest, mode, (2, 1, *semantic), reduction)
    data = feedback.payload_for(scope, latest)
    assert data["new_canonical_evidence"] == 2
    assert data["new_canonical_sources"] == 1
    assert data["avoid_immediate_repeat"] is (expected and mode != "baseline")
    assert feedback.payload_for(replace(scope), latest) is None
    assert feedback.payload_for(scope, replace(latest, result_incomplete=True)) is None


@pytest.mark.parametrize("feedback_enabled", [True, False])
def test_arc_deep_semantic_stall_switches_actual_next_query_without_extra_rounds(
        monkeypatch, caplog, feedback_enabled):
    from agent.adaptive_retrieval.es_pit_adapter import _query
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow")
    monkeypatch.setenv("SRAF_ARC_RELAX", "shadow")
    for flag in ("GROUP_FREQUENCY", "TIGHTEN", "BILINGUAL", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    _, scope, _, budget, _, _ = _setup()
    prompts = []
    terms = ["外交斡旋", "外交聲明"]

    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": [terms[len(prompts) - 1]],
                           "target_aspects": ["外交回應"]})

    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸"), budget=budget,
        planner=AdaptiveRetrievalPlanner(planner, _arc_deep_hint_enabled=True,
            _arc_deep_pressure_query_enabled=True,
            _arc_deep_feedback_enabled=feedback_enabled))
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=("外交回應",))
    first = _verified_page("FIRST1", count=4)["hits"]["hits"] + _verified_page("FIRST2", count=4)["hits"]["hits"]
    final = _verified_page("FINAL1")["hits"]["hits"] + _verified_page("FINAL2")["hits"]["hits"]
    es = FakeES(_page(first), _verified_page("IRRELEVANT"), _page(final))

    def assessor(target, private):
        number = c.safe_progress()["round"]
        return number == 3 or (number == 1 and target.kind == "entity")

    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(prompts) == 2 and len(es.searches) == 3
    assert prompts[0]["arc_advisory_read_only"]["pressure_query_guidance"]["mode"] == "expand"
    outcome = _round_outcomes(caplog)
    assert [r["applied_strategy"] for r in outcome] == [
        "baseline", "a6_expand", "baseline" if feedback_enabled else "a6_expand"]
    assert outcome[1]["new_canonical_evidence"] > 0
    assert outcome[1]["new_canonical_sources"] > 0
    assert outcome[1]["new_semantically_supported_evidence"] == 0
    assert outcome[1]["new_semantically_supported_sources"] == 0
    assert outcome[1]["newly_covered_targets"] == 0
    advisory = prompts[1]["arc_advisory_read_only"]
    if feedback_enabled:
        assert advisory["previous_round_outcome"]["target_deficit_reduction"] == 0
        assert advisory["previous_round_outcome"]["avoid_immediate_repeat"] is True
        assert "pressure_query_guidance" not in advisory
    else:
        assert "previous_round_outcome" not in advisory
        assert advisory["pressure_query_guidance"]["mode"] == "expand"
    expected = _query(scope, optional_terms=(terms[1],), page_size=50,
                      _arc_candidate_expansion=not feedback_enabled)
    assert es.searches[2]["body"]["query"]["function_score"] == expected["query"]["function_score"]
    assert budget.snapshot().remaining_es_calls == 18


def _reuse_records(caplog):
    return [json.loads(row.getMessage().split("SRAF_ARC_DEEP_SEMANTIC_REUSE=", 1)[1])
            for row in caplog.records
            if row.getMessage().startswith("SRAF_ARC_DEEP_SEMANTIC_REUSE=")]


@pytest.mark.parametrize("case", ["pilot", "default", "strategy_off", "revoked", "modified", "negative"])
def test_arc_semantic_reuse_preserves_current_canonical_and_facet_checks(monkeypatch, caplog, case):
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "off" if case == "strategy_off" else "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow")
    for flag in ("DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    c, scope, ev, budget, planner_calls, _ = _setup()
    c._arc_deep_semantic_reuse_enabled = case != "default"
    repeated = _verified_page("A")["hits"]["hits"][0]
    if case == "modified":
        repeated["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] += "新增資訊"
    es = FakeES(_verified_page("A"), _page([repeated, *_verified_page("B")["hits"]["hits"]]))
    semantic_calls = []
    def assessor(target, evidence):
        semantic_calls.append((target.kind, evidence.text))
        return not (case == "negative" and c.safe_progress()["round"] == 1
                    and target.kind == "aspect")
    def attestor(plan, result):
        if case == "revoked" and plan.round_number == 2:
            monkeypatch.setenv("SRAF_ARC_STRATEGY", "off")
        return True
    result = _run(c, scope, ev, es, assessor=assessor, attestor=attestor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(planner_calls) == 1 and len(es.searches) == 2
    expected_reuse = {"pilot": 4, "modified": 2, "negative": 2}.get(case, 0)
    assert len(semantic_calls) == 12 - expected_reuse
    assert budget.snapshot().remaining_es_calls == 20
    assert len(result._report_rows) == (5 if case == "modified" else 4)
    assert ev.safe_audit()["missing_targets"] == 0
    assert _round_outcomes(caplog)[1]["semantic_callback_attempts"] == 8 - expected_reuse
    if case == "default":
        assert _reuse_records(caplog) == []
    else:
        first, second = _reuse_records(caplog)
        assert first["positive_verdicts_reused"] == 0
        assert second["positive_verdicts_reused"] == expected_reuse
        assert second["semantic_callback_attempts"] == 8 - expected_reuse
        assert second["provider_llm_calls"] is None and second["prompt_tokens"] is None
        assert "PRIVATE" not in json.dumps(second)
    assert "semantic_reuse" not in json.dumps(result.safe_audit())


def test_arc_semantic_reuse_is_request_local(monkeypatch):
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    for flag in ("DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    calls = []
    for _ in range(2):
        c, scope, ev, *_ = _setup()
        c._arc_deep_semantic_reuse_enabled = True
        es = FakeES(_verified_page("A"), _page(_verified_page("A")["hits"]["hits"]
                                              + _verified_page("B")["hits"]["hits"]))
        result = _run(c, scope, ev, es, assessor=lambda *a: calls.append(1) or True)
        assert result.progress["termination"] == "SUFFICIENT"
    assert len(calls) == 16


@pytest.mark.parametrize("case", ["pilot", "rank_off", "strategy_off", "limited", "revoked"])
def test_deep_a4_actual_semantic_order_keeps_all_canonical_pairs_and_report_rows(monkeypatch, case):
    from dataclasses import replace
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "off" if case == "strategy_off" else "shadow")
    monkeypatch.setenv("SRAF_ARC_RANK", "off" if case == "rank_off" else "shadow")
    monkeypatch.setenv("SRAF_ARC_GROUP_FREQUENCY", "shadow")
    monkeypatch.setenv("SRAF_ARC_GROUP_FREQUENCY_MAX_HITS", "16" if case == "limited" else "128")
    for flag in ("DEEP_FREQUENCY", "REVIEW_DEEP", "TIGHTEN", "RELAX"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    def execute(enabled):
        _, old, _, budget, _, _ = _setup()
        scope = replace(old, original_core_terms=("甲軸", "乙軸", "丙軸", "丁軸"))
        c = AdaptiveRequestCoordinator(
            constraints=scope, term_groups=(("甲軸",), ("乙軸",), ("丙軸",), ("丁軸",)),
            effective_terms=("甲軸", "乙軸", "丙軸", "丁軸"),
            budget=budget, planner=AdaptiveRetrievalPlanner(lambda *a, **k: ""),
            _arc_deep_semantic_rank_enabled=enabled)
        ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=("外交回應",))
        hits = []
        for i in range(24):
            hit = _verified_page(f"A{i:02}", count=1)["hits"]["hits"][0]
            hit["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] = (
                ("甲軸乙軸丙軸" if i < 12 else "甲軸乙軸丙軸丁軸") + f"資訊{i:02}")
            hits.append(hit)
        calls = []
        def assess(target, passage):
            calls.append((target.kind, passage.text))
            if enabled and case == "revoked" and len(calls) == 2:
                monkeypatch.setenv("SRAF_ARC_RANK", "off")
            return True
        es = FakeES(_page(hits))
        result = _run(c, scope, ev, es, assessor=assess)
        assert result.progress["termination"] == "SUFFICIENT"
        assert len(es.searches) == 1 and len(calls) == 48
        assert len(result._report_rows) == 24
        return calls, result._report_rows, c.history
    baseline, baseline_rows, baseline_history = execute(False)
    actual, rows, history = execute(True)
    assert sorted(actual) == sorted(baseline)
    assert rows == baseline_rows and history == baseline_history
    if case == "pilot":
        assert all("丁軸" in text for _, text in actual[:24])
        assert all("丁軸" not in text for _, text in actual[24:])
    elif case == "revoked":
        assert all("丁軸" in text for _, text in actual[:2])
        assert actual[2:] == [x for x in baseline if x not in actual[:2]]
    else:
        assert actual == baseline


def test_deep_a4_semantic_order_does_not_bypass_all_pair_cap(monkeypatch):
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_RANK", "shadow")
    c, scope, ev, *_ = _setup()
    c._arc_deep_semantic_rank_enabled = True
    calls = []
    with pytest.raises(TrustedNroundExecutionError):
        _run(c, scope, ev, FakeES(_verified_page("A")),
             assessor=lambda *a: calls.append(1) or True, max_semantic_checks_per_round=3)
    assert not calls and not c.history


@pytest.mark.parametrize("count,case", [(0, "pilot"), (1, "pilot"), (2, "pilot"),
                                        (8, "pilot"), (8, "default"), (8, "off"),
                                        (8, "revoked"), (8, "wrong_target")])
def test_arc_deep_facet_deficit_drives_real_candidate_expansion(monkeypatch, caplog, count, case):
    from agent.adaptive_retrieval.es_pit_adapter import _query
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow")
    monkeypatch.setenv("SRAF_ARC_RELAX", "off" if case == "off" else "shadow")
    for flag in ("GROUP_FREQUENCY", "TIGHTEN", "BILINGUAL", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    _, scope, _, budget, _, _ = _setup()
    prompts = []
    term = "外交斡旋"
    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        if case == "revoked":
            monkeypatch.setenv("SRAF_ARC_RELAX", "off")
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": [term],
                           "target_aspects": ["甲軸" if case == "wrong_target" else "外交回應"]})
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸"),
        budget=budget, planner=AdaptiveRetrievalPlanner(planner,
            _arc_deep_hint_enabled=True, _arc_deep_pressure_query_enabled=case != "default"))
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=("外交回應",))
    # No explicit anchor and no local two-axis counterfactual. For eight
    # rows, the entity is already supported by two distinct sources while
    # the diplomatic aspect is missing; global volume must not prevent repair.
    first = (_verified_page("FIRST", count=max(1, count))["hits"]["hits"]
             if count < 8 else
             _verified_page("FIRST1", count=4)["hits"]["hits"]
             + _verified_page("FIRST2", count=4)["hits"]["hits"])
    if not count:
        first[0]["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] = "無關記錄"
    second = _verified_page("A")["hits"]["hits"] + _verified_page("B")["hits"]["hits"]
    es = FakeES(_page(first), _page(second))
    def assessor(target, private):
        return target.kind == "entity" or c.safe_progress()["round"] == 2
    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(prompts) == 1 and len(es.searches) == 2
    advisory = prompts[0]["arc_advisory_read_only"]
    assert advisory["canonical_evidence_this_round"] == count
    assert "local_relaxation_counterfactual" not in advisory
    assert advisory["missing_aspect_deficits"]
    if count == 8:
        assert prompts[0]["prior_rounds"][-1]["missing_aspects"] == ["外交回應"]
    should_apply = case == "pilot"
    if case in ("pilot", "revoked", "wrong_target"):
        assert advisory["pressure_query_guidance"]["mode"] == "expand"
    else:
        assert "pressure_query_guidance" not in advisory
    base = _query(scope, optional_terms=(term,), page_size=50)
    actual = es.searches[1]["body"]["query"]["function_score"]
    expected = base["query"]["function_score"]
    assert actual["query"]["bool"]["filter"] == expected["query"]["bool"]["filter"]
    assert actual["query"]["bool"]["minimum_should_match"] == expected["query"]["bool"]["minimum_should_match"]
    if should_apply:
        assert actual == _query(scope, optional_terms=(term,), page_size=50,
                                _arc_candidate_expansion=True)["query"]["function_score"]
        assert actual != expected
    else:
        assert actual == expected
    assert budget.snapshot().remaining_es_calls == 20
    first_record, second_record = _round_outcomes(caplog)
    assert first_record["applied_strategy"] == "baseline"
    assert second_record["applied_strategy"] == ("a6_expand" if should_apply else "baseline")
    assert second_record["planner_callback_attempts"] == 1
    assert second_record["new_semantically_supported_evidence"] == 4
    assert "pressure_query_guidance" not in json.dumps(result.safe_audit())


@pytest.mark.parametrize("case", ["pilot", "default", "off", "rejected_entity",
                                  "rejected_aspect", "wrong_date", "no_anchor",
                                  "revoked", "limited"])
def test_arc_deep_a6_actual_weak_evidence_needs_entity_and_facet_witness(monkeypatch, caplog, case):
    from dataclasses import replace
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_RELAX", "off" if case == "off" else "shadow")
    for flag in ("GROUP_FREQUENCY", "TIGHTEN", "BILINGUAL", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    _, old, _, budget, planners, _ = _setup()
    scope = old if case == "no_anchor" else replace(old, question="主題：甲軸\n" + old.question)
    def plan(*args, **kwargs):
        planners.append(1)
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": ["外交斡旋"], "target_aspects": ["外交回應"]})
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸"),
        budget=budget, planner=AdaptiveRetrievalPlanner(plan),
        _arc_deep_evidence_relax_enabled=case != "default")
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=("外交回應",))
    strict = _verified_page("FIRST", count=1)["hits"]["hits"][0]
    candidate = _verified_page("CANDIDATE", count=9 if case == "limited" else 1)["hits"]["hits"][0]
    for i, row in enumerate(candidate["_source"]["multidim_event_json"][0]["evidence_snippets"]):
        row["text"] = "甲軸乙軸補充資訊" + str(i)
        if case == "wrong_date":
            row["event_ids"] = ["E2"]
    second = _verified_page("NEXT")["hits"]["hits"]
    es = FakeES(_page([strict, candidate]), _page(second))
    seen = []
    def assessor(target, passage):
        seen.append((target.kind, passage.text))
        if "補充資訊" in passage.text:
            if case == "revoked":
                monkeypatch.setenv("SRAF_ARC_RELAX", "off")
            if case == "rejected_entity":
                return target.kind != "entity"
            if case == "rejected_aspect":
                return target.kind != "aspect"
        return True
    if case == "revoked":
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, es, assessor=assessor)
        assert not c.history and len(es.searches) == 1
        return
    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(es.searches) == (1 if case == "pilot" else 2)
    assert len(planners) == (0 if case == "pilot" else 1)
    added = [row for row in result._report_rows if "補充資訊" in row.passage.text]
    assert len(added) == int(case == "pilot")
    if added:
        assert added[0].weak and added[0].match_policy == "adaptive_two_axis"
    attempted = any("補充資訊" in text for _, text in seen)
    assert attempted == (case in ("pilot", "rejected_entity", "rejected_aspect"))
    logs = [rec.message for rec in caplog.records if rec.message.startswith("SRAF_ARC_DEEP_A6_ADMISSION=")]
    assert len(logs) == int(attempted)
    if logs:
        data = json.loads(logs[0].split("=", 1)[1])
        assert data["canonical_added_candidates"] == 1
        assert data["semantically_approved_candidates"] == int(case == "pilot")
        assert "甲軸" not in logs[0] and "PRIVATE" not in logs[0]


@pytest.mark.parametrize("case", ["pilot", "capacity", "wrong_facet", "unmapped", "default"])
def test_arc_deep_a6_prior_deficits_allocate_multiple_facets_without_low_count_cliff(monkeypatch, caplog, case):
    from dataclasses import replace
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_RELAX", "shadow")
    for flag in ("GROUP_FREQUENCY", "TIGHTEN", "BILINGUAL", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    _, old, _, budget, planners, _ = _setup()
    scope = replace(old, question="主題：甲軸\n" + old.question)
    facets = ("外交回應", "人道援助") if case == "unmapped" else ("乙軸", "丙軸")
    def planner(*args, **kwargs):
        planners.append(1)
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": ["補查詞" + str(len(planners))],
                           "target_aspects": list(facets)})
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸"), budget=budget,
        planner=AdaptiveRetrievalPlanner(planner),
        _arc_deep_evidence_relax_enabled=case != "default")
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=facets,
                                       min_evidence_per_target=4, min_sources_per_target=3)
    first = _verified_page("A", count=1)["hits"]["hits"]
    repeated = _verified_page("A", count=6)["hits"]["hits"][0]
    repeated_rows = repeated["_source"]["multidim_event_json"][0]["evidence_snippets"]
    for i, row in enumerate(repeated_rows[4:]):
        row["text"] = "甲軸" + ("乙軸" if i == 0 else "丙軸") + "舊來源候選"
    second = [repeated]
    for axis, names in (("乙軸", ("B", "C", "D")), ("丙軸", ("E", "F", "G"))):
        for name in names:
            hit = _verified_page(name, count=1)["hits"]["hits"][0]
            hit["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] = "甲軸" + axis + "新來源候選" + name
            second.append(hit)
    third = [_verified_page(name, count=2)["hits"]["hits"][0] for name in ("H", "I", "J")]
    es = FakeES(_page(first), _page(second), _page(third))
    def assessor(target, passage):
        if c.safe_progress()["round"] != 2 or target.kind == "entity":
            return True
        if "候選" not in passage.text:
            return False
        intended = target.label in passage.text
        return not intended if case == "wrong_facet" else intended
    result = _run(c, scope, ev, es, assessor=assessor,
                  max_semantic_checks_per_round=18 if case == "capacity" else 512)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(es.searches) == (2 if case == "pilot" else 3)
    assert len(planners) == len(es.searches) - 1
    rows = [row for row in result._report_rows if row.match_policy == "adaptive_two_axis"]
    expected = 6 if case == "pilot" else 2 if case == "capacity" else 0
    assert len(rows) == expected
    assert all("新來源候選" in row.passage.text for row in rows)
    if rows:
        assert len({row.pair[1] for row in rows}) == expected
        assert sum("乙軸" in row.passage.text for row in rows) == expected // 2
        assert sum("丙軸" in row.passage.text for row in rows) == expected // 2
    logs = [json.loads(rec.message.split("=", 1)[1]) for rec in caplog.records
            if rec.message.startswith("SRAF_ARC_DEEP_A6_ADMISSION=")]
    assert len(logs) == int(case in ("pilot", "capacity", "wrong_facet"))
    if logs:
        assert logs[0]["allocation"] == "prior_facet_deficits"
        assert logs[0]["planned_facet_count"] == 2
        assert logs[0]["canonical_added_candidates"] == (2 if case == "capacity" else 8)
        assert logs[0]["semantic_candidate_test_budget"] == (2 if case == "capacity" else 6)
        assert logs[0]["semantically_approved_candidates"] == expected


@pytest.mark.parametrize("case", ["all_filled", "partial_filled", "neither_filled", "rejected", "revoked"])
def test_arc_deep_a6_current_round_support_avoids_unneeded_optional_checks(monkeypatch, caplog, case):
    from dataclasses import replace
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_RELAX", "shadow")
    for flag in ("GROUP_FREQUENCY", "TIGHTEN", "BILINGUAL", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    _, old, _, budget, planners, _ = _setup()
    scope = replace(old, question="主題：甲軸\n" + old.question)
    facets = ("乙軸", "丙軸")
    def planner(*args, **kwargs):
        planners.append(1)
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": ["補查詞" + str(len(planners))],
                           "target_aspects": list(facets)})
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸"), budget=budget,
        planner=AdaptiveRetrievalPlanner(planner),
        _arc_deep_evidence_relax_enabled=True)
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=facets)
    first = _verified_page("A", count=1)["hits"]["hits"]
    second = [_verified_page(name, count=1)["hits"]["hits"][0] for name in ("B", "C", "D")]
    for name, axis in (("E", "乙軸"), ("F", "丙軸")):
        hit = _verified_page(name, count=1)["hits"]["hits"][0]
        hit["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] = "甲軸" + axis + "增補候選"
        second.append(hit)
    third = _verified_page("G", count=2)["hits"]["hits"]
    es = FakeES(_page(first), _page(second), _page(third))
    calls = []
    def assessor(target, passage):
        number = c.safe_progress()["round"]
        calls.append((number, target.label, passage.text))
        if number != 2:
            return True
        if "增補候選" in passage.text:
            return target.kind == "entity" or (case != "rejected" and target.label in passage.text)
        # Baseline checks must all run before any optional candidate.
        if case == "revoked":
            monkeypatch.setenv("SRAF_ARC_RELAX", "off")
        return (target.kind == "entity" or case == "all_filled"
                or (case in ("partial_filled", "rejected") and target.label == "乙軸"))
    if case == "revoked":
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, es, assessor=assessor)
        assert len(c.history) == 1
        assert not any("增補候選" in txt for _, _, txt in calls)
        return
    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(es.searches) == (3 if case == "rejected" else 2)
    baseline = [i for i, (n, _, txt) in enumerate(calls) if n == 2 and "增補候選" not in txt]
    optional = [i for i, (n, _, txt) in enumerate(calls) if n == 2 and "增補候選" in txt]
    tested = {"all_filled": 0, "partial_filled": 1, "neither_filled": 2, "rejected": 1}[case]
    assert len(baseline) == 9 and len(optional) == tested * 3
    if optional:
        assert max(baseline) < min(optional)
    if case in ("partial_filled", "rejected"):
        assert all("丙軸" in calls[i][2] for i in optional)
    added = [row for row in result._report_rows if row.match_policy == "adaptive_two_axis"]
    assert len(added) == (0 if case == "rejected" else tested)
    logs = [json.loads(rec.message.split("=", 1)[1]) for rec in caplog.records
            if rec.message.startswith("SRAF_ARC_DEEP_A6_ADMISSION=")]
    assert len(logs) == 1
    assert logs[0]["canonical_added_candidates"] == 2
    assert logs[0]["semantically_tested_candidates"] == tested
    assert logs[0]["skipped_no_current_target_gain"] == 2 - tested
    assert logs[0]["semantically_approved_candidates"] == len(added)
    assert len(planners) == len(es.searches) - 1


@pytest.mark.parametrize("case", ["reallocate", "budget_exhausted", "filled"])
def test_arc_deep_a6_reallocates_unused_facet_checks_without_raising_budget(monkeypatch, caplog, case):
    from dataclasses import replace
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_RELAX", "shadow")
    for flag in ("GROUP_FREQUENCY", "TIGHTEN", "BILINGUAL", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    _, old, _, budget, planners, _ = _setup()
    scope = replace(old, question="主題：甲軸\n" + old.question)
    facets = ("乙軸", "丙軸")
    def planner(*args, **kwargs):
        planners.append(1)
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": ["補查詞" + str(len(planners))],
                           "target_aspects": list(facets)})
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸"), budget=budget,
        planner=AdaptiveRetrievalPlanner(planner),
        _arc_deep_evidence_relax_enabled=True)
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=facets)
    first = _verified_page("A", count=1)["hits"]["hits"]
    second = [_verified_page(name, count=1)["hits"]["hits"][0] for name in ("B", "C", "D")]
    for name, axis in (("E", "乙軸"), ("F", "丙軸"), ("G", "丙軸"), ("H", "丙軸")):
        hit = _verified_page(name, count=1)["hits"]["hits"][0]
        hit["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] = "甲軸" + axis + "替代候選" + name
        second.append(hit)
    third = _verified_page("I", count=2)["hits"]["hits"]
    es = FakeES(_page(first), _page(second), _page(third))
    tried = []
    def assessor(target, passage):
        if c.safe_progress()["round"] != 2:
            return True
        if "替代候選" not in passage.text:
            return target.kind == "entity" or target.label == "乙軸" or case == "filled"
        if target.kind == "entity":
            tried.append(passage.text)
            return True
        return (case == "reallocate" and len(tried) == 2 and target.label == "丙軸")
    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(es.searches) == (3 if case == "budget_exhausted" else 2)
    assert len(planners) == len(es.searches) - 1
    assert len(tried) == (0 if case == "filled" else 2)
    assert len(set(tried)) == len(tried)
    assert all("丙軸" in text for text in tried)
    rows = [row for row in result._report_rows if row.match_policy == "adaptive_two_axis"]
    assert len(rows) == int(case == "reallocate")
    logs = [json.loads(rec.message.split("=", 1)[1]) for rec in caplog.records
            if rec.message.startswith("SRAF_ARC_DEEP_A6_ADMISSION=")]
    assert len(logs) == 1
    log = logs[0]
    assert log["canonical_added_candidates"] == 4
    assert log["semantic_candidate_test_budget"] == 2
    assert log["semantically_tested_candidates"] == len(tried)
    assert log["skipped_candidate_budget"] == int(case == "budget_exhausted")
    assert log["skipped_no_current_target_gain"] == 4 - len(tried) - int(case == "budget_exhausted")
    assert log["semantically_approved_candidates"] == len(rows)


@pytest.mark.parametrize("case", ["pilot", "cross_facet", "rejected", "no_prior_entity", "no_candidates",
                                  "limited", "default", "revoked"])
def test_arc_deep_a6_zero_strict_takeover_requires_prior_attested_entity(monkeypatch, caplog, case):
    from dataclasses import replace
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_RELAX", "shadow")
    for flag in ("GROUP_FREQUENCY", "TIGHTEN", "BILINGUAL", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    _, old, _, budget, planners, _ = _setup()
    scope = replace(old, question="主題：甲軸\n" + old.question)
    facets = ("乙軸", "丙軸")
    def planner(*args, **kwargs):
        planners.append(1)
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": ["補查詞" + str(len(planners))],
                           "target_aspects": list(facets)})
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸"), budget=budget,
        planner=AdaptiveRetrievalPlanner(planner),
        _arc_deep_evidence_relax_enabled=case != "default")
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=facets)
    first = _verified_page("A", count=1)["hits"]["hits"]

    def two_axis(name, axes, count=1):
        hit = _verified_page(name, count=count)["hits"]["hits"][0]
        for i, row in enumerate(hit["_source"]["multidim_event_json"][0]["evidence_snippets"]):
            row["text"] = axes + "補充候選" + str(i)
        return hit

    second = [two_axis("B", "甲軸乙軸", 9 if case == "limited" else 1),
              two_axis("C", "甲軸丙軸"), two_axis("D", "乙軸丙軸")]
    if case == "no_candidates":
        second = [second[-1]]
    third = [two_axis("E", "甲軸乙軸"), two_axis("F", "甲軸丙軸")]
    es = FakeES(_page(first), _page(second), _page(third))
    calls = []
    def assessor(target, passage):
        number = c.safe_progress()["round"]
        calls.append((number, target.kind, passage.text))
        if number == 1:
            return case != "no_prior_entity" or target.kind != "entity"
        if number == 2 and case == "revoked":
            monkeypatch.setenv("SRAF_ARC_RELAX", "off")
        if number == 2 and case == "rejected":
            return target.kind == "entity"
        if number == 2 and case == "pilot":
            return target.kind == "entity" or target.label in passage.text
        return True

    if case == "revoked":
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, es, assessor=assessor)
        assert len(c.history) == 1 and len(es.searches) == 2
        return

    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(es.searches) == (3 if case == "rejected" else 2)
    assert len(planners) == len(es.searches) - 1
    rows = [row for row in result._report_rows if row.match_policy == "adaptive_two_axis"]
    assert len(rows) == {"pilot": 2, "cross_facet": 1}.get(case, 0)
    second_calls = [text for number, _, text in calls if number == 2]
    if case in ("pilot", "cross_facet", "rejected"):
        assert second_calls and all("甲軸" in text for text in second_calls)
    else:
        assert any("乙軸丙軸補充候選" in text for text in second_calls)
    if case == "rejected":
        assert any(row.match_policy == "relaxed" for row in result._report_rows)
        assert any(number == 3 for number, _, _ in calls)
    logs = [json.loads(rec.message.split("=", 1)[1]) for rec in caplog.records
            if rec.message.startswith("SRAF_ARC_DEEP_A6_ADMISSION=")]
    assert len(logs) == int(case in ("pilot", "cross_facet", "rejected"))
    if logs:
        assert logs[0]["zero_strict_takeover"] is True
        assert logs[0]["canonical_added_candidates"] == 2
        assert logs[0]["semantically_approved_candidates"] == len(rows)
        assert logs[0]["semantically_tested_candidates"] == (1 if case == "cross_facet" else 2)
        assert logs[0]["skipped_no_current_target_gain"] == int(case == "cross_facet")
        assert logs[0]["baseline_next_if_admitted"] is (case == "rejected")


@pytest.mark.parametrize("case", ["pilot", "cross_facet", "rejected", "unmapped",
                                  "single_source", "missing_facet", "wrong_date",
                                  "default", "nonzero", "revoked"])
def test_arc_deep_a6_initial_zero_takeover_is_bounded_and_preserves_low_count(monkeypatch, caplog, case):
    from dataclasses import replace
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_RELAX", "shadow")
    for flag in ("GROUP_FREQUENCY", "TIGHTEN", "BILINGUAL", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    _, old, _, budget, planners, _ = _setup()
    scope = replace(old, question="主題：甲軸\n" + old.question)
    facets = ("乙軸", "外交回應") if case == "unmapped" else ("乙軸", "丙軸")
    def planner(*args, **kwargs):
        planners.append(1)
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": ["補查詞" + str(len(planners))],
                           "target_aspects": list(facets)})
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸"), budget=budget,
        planner=AdaptiveRetrievalPlanner(planner),
        _arc_deep_evidence_relax_enabled=case != "default")
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=facets)

    def candidate(name, axes):
        hit = _verified_page(name, count=1)["hits"]["hits"][0]
        hit["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] = axes + "首輪候選" + name
        return hit
    first = [candidate(name, axes) for name, axes in (
        ("A", "甲軸乙軸"), ("B", "甲軸乙軸"), ("C", "甲軸丙軸"), ("D", "甲軸丙軸"))]
    if case == "missing_facet":
        first = first[:2]
    elif case == "wrong_date":
        for hit in first[2:]:
            hit["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["event_ids"] = ["E2"]
    elif case == "single_source":
        first = _verified_page("ONLY", count=2)["hits"]["hits"]
        for row, axes in zip(first[0]["_source"]["multidim_event_json"][0]["evidence_snippets"],
                             ("甲軸乙軸", "甲軸丙軸")):
            row["text"] = axes + "首輪候選"
    elif case == "nonzero":
        first = _verified_page("STRICT", count=1)["hits"]["hits"] + first
    if case not in ("single_source", "nonzero"):
        first.append(candidate("Z", "乙軸丙軸"))
    second = [_verified_page(name, count=1)["hits"]["hits"][0] for name in ("E", "F")]
    es = FakeES(_page(first), _page(second))
    calls = []
    def assessor(target, passage):
        number = c.safe_progress()["round"]
        calls.append((number, target.kind, passage.text))
        if number == 1:
            if case == "revoked":
                monkeypatch.setenv("SRAF_ARC_RELAX", "off")
            if case == "rejected":
                return target.kind == "entity"
            if case == "pilot":
                return target.kind == "entity" or target.label in passage.text
        return True
    if case == "revoked":
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, es, assessor=assessor)
        assert not c.history and len(es.searches) == 1
        return
    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(es.searches) == (2 if case in ("rejected", "single_source") else 1)
    assert len(planners) == len(es.searches) - 1
    added = [row for row in result._report_rows if row.match_policy == "adaptive_two_axis"]
    assert len(added) == {"pilot": 4, "cross_facet": 2, "nonzero": 2}.get(case, 0)
    logs = [json.loads(rec.message.split("=", 1)[1]) for rec in caplog.records
            if rec.message.startswith("SRAF_ARC_DEEP_A6_ADMISSION=")]
    assert len(logs) == int(case in ("pilot", "cross_facet", "rejected", "nonzero"))
    if logs:
        log = logs[0]
        assert log["allocation"] == ("low_count" if case == "nonzero" else "initial_zero")
        assert log["zero_strict_takeover"] is (case != "nonzero")
        assert log["canonical_added_candidates"] == (2 if case == "nonzero" else 4)
        assert log["semantically_tested_candidates"] == (2 if case in ("cross_facet", "nonzero") else 4)
        assert log["semantically_approved_candidates"] == len(added)
        assert log["baseline_next_if_admitted"] is (case == "rejected")
    if case in ("pilot", "cross_facet", "rejected"):
        assert all("甲軸" in text for number, _, text in calls if number == 1)
    if case in ("default", "unmapped", "missing_facet", "wrong_date"):
        assert any("乙軸丙軸" in text for number, _, text in calls if number == 1)


@pytest.mark.parametrize("case", ["source_only", "mixed", "revoked"])
def test_arc_mixed_facet_strategy_reaches_actual_es_query(monkeypatch, caplog, case):
    from dataclasses import replace
    from agent.adaptive_retrieval.es_pit_adapter import _query
    for flag in ("MODE", "STRATEGY", "TIGHTEN", "RELAX", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    _, old, _, budget, _, _ = _setup()
    scope = replace(old, question="主題：甲軸\n" + old.question,
                    original_core_terms=("甲軸", "乙軸", "丙軸", "丁軸"))
    prompts = []
    term = "外交斡旋"
    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        if case == "revoked":
            monkeypatch.setenv("SRAF_ARC_RELAX", "off")
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
            "optional_terms": [term], "target_aspects": (
                ["外交回應", "經濟影響"] if case == "mixed" else ["外交回應"])})
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",), ("丁軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸", "丁軸"),
        budget=budget, planner=AdaptiveRetrievalPlanner(planner,
            _arc_deep_hint_enabled=True, _arc_deep_pressure_query_enabled=True))
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=("外交回應", "經濟影響"))
    hits = []
    for i in range(24):
        hit = _verified_page("FIRST" + str(i))["hits"]["hits"][0]
        for j, row in enumerate(hit["_source"]["multidim_event_json"][0]["evidence_snippets"]):
            row["text"] = ("甲軸乙軸丙軸丁軸" if i < 12 else "甲軸乙軸丙軸") + f"資料{i}-{j}" + ("外交支持" if i == 0 else "")
        hits.append(hit)
    second = _verified_page("A")["hits"]["hits"] + _verified_page("B")["hits"]["hits"]
    es = FakeES(_page(hits), _page(second))
    def assessor(target, passage):
        return (c.safe_progress()["round"] == 2 or target.kind == "entity"
                or (target.label == "外交回應" and "外交支持" in passage.text))
    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(prompts) == 1 and len(es.searches) == 2
    guidance = prompts[0]["arc_advisory_read_only"]["pressure_query_guidance"]
    assert guidance["mode"] == "focus"
    assert guidance["source_only_alternative"]["missing_aspect_positions"] == [0]
    expected = {"source_only": "expand", "mixed": "focus", "revoked": "none"}[case]
    actual = es.searches[1]["body"]["query"]["function_score"]
    assert actual == _query(scope, optional_terms=(term,), page_size=50,
        _arc_pressure_query=expected)["query"]["function_score"]
    assert actual["query"]["bool"]["filter"] == _query(scope, optional_terms=(term,),
        page_size=50)["query"]["function_score"]["query"]["bool"]["filter"]
    assert _round_outcomes(caplog)[1]["applied_strategy"] == {
        "expand": "a6_expand", "focus": "a5_focus", "none": "baseline"}[expected]
    assert budget.snapshot().remaining_es_calls == 20


@pytest.mark.parametrize("case", ["mixed", "reverse", "legacy", "revoked_before_query"])
def test_arc_same_round_mixed_query_compiles_separate_term_partitions(monkeypatch, caplog, case):
    from dataclasses import replace
    from agent.adaptive_retrieval.es_pit_adapter import _query, _required_entity_filter
    from agent.adaptive_retrieval import es_pit_adapter
    from agent.es.query_body import build_main_query_body
    for flag in ("MODE", "STRATEGY", "TIGHTEN", "RELAX", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    _, old, _, budget, _, _ = _setup()
    scope = replace(old, question="主題：甲軸\n" + old.question,
                    original_core_terms=("甲軸", "乙軸", "丙軸", "丁軸"))
    prompts, built = [], []
    terms = ("外交斡旋", "產業衝擊")
    if case == "reverse":
        terms = tuple(reversed(terms))
    def builder(**kwargs):
        built.append(kwargs)
        return build_main_query_body(**kwargs)
    monkeypatch.setattr(es_pit_adapter, "build_main_query_body", builder)
    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        obj = {"action": "search", "reason_code": "COVERAGE_GAP",
               "optional_terms": list(terms), "target_aspects": ["外交回應", "經濟影響"]}
        if case != "legacy":
            obj["facet_term_positions"] = [1, 0] if case == "reverse" else [0, 1]
        return json.dumps(obj)
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",), ("丁軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸", "丁軸"),
        budget=budget, planner=AdaptiveRetrievalPlanner(planner,
            _arc_deep_hint_enabled=True, _arc_deep_pressure_query_enabled=True,
            _arc_deep_facet_terms_enabled=True))
    if case == "revoked_before_query":
        original = AdaptiveRequestCoordinator.plan_next_round
        def revoke(self):
            admission = original(self)
            monkeypatch.setenv("SRAF_ARC_RELAX", "off")
            return admission
        monkeypatch.setattr(AdaptiveRequestCoordinator, "plan_next_round", revoke)
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=("外交回應", "經濟影響"))
    hits = []
    for i in range(24):
        hit = _verified_page("FIRST" + str(i))["hits"]["hits"][0]
        for j, row in enumerate(hit["_source"]["multidim_event_json"][0]["evidence_snippets"]):
            row["text"] = ("甲軸乙軸丙軸丁軸" if i < 12 else "甲軸乙軸丙軸") + f"資料{i}-{j}" + ("外交支持" if i == 0 else "")
        hits.append(hit)
    es = FakeES(_page(hits), _page(_verified_page("A")["hits"]["hits"] + _verified_page("B")["hits"]["hits"]))
    def assessor(target, passage):
        return (c.safe_progress()["round"] == 2 or target.kind == "entity"
                or (target.label == "外交回應" and "外交支持" in passage.text))
    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(prompts) == 1 and len(es.searches) == 2 and len(built) == 2
    mixed = case in ("mixed", "reverse")
    assert built[1]["syn_terms"] == (["外交斡旋"] if mixed else [])
    assert built[1]["all_terms"] == list(scope.original_core_terms) + list(terms)
    actual = es.searches[1]["body"]["query"]["function_score"]
    baseline = _query(scope, optional_terms=terms, page_size=50)["query"]["function_score"]
    assert actual["query"]["bool"]["filter"] == baseline["query"]["bool"]["filter"]
    assert actual["query"]["bool"]["minimum_should_match"] == baseline["query"]["bool"]["minimum_should_match"]
    if mixed:
        assert actual["functions"] == baseline["functions"] + [{
            "filter": {"bool": {"should": [_required_entity_filter("產業衝擊")], "minimum_should_match": 1}},
            "weight": 2.0}]
        assert actual["query"] != baseline["query"]
    elif case == "legacy":
        assert actual == _query(scope, optional_terms=terms, page_size=50,
                                _arc_pressure_query="focus")["query"]["function_score"]
    else:
        assert actual == baseline
    outcome = _round_outcomes(caplog)[1]
    assert outcome["applied_strategy"] == ("a5_a6_mixed" if mixed else
        "a5_focus" if case == "legacy" else "baseline")
    assert outcome["planner_callback_attempts"] == 1
    assert budget.snapshot().remaining_es_calls == 20
    assert [kind for kind, _ in es.calls] == ["open", "search", "close"] * 2
    first_facets, second_facets = _facet_outcomes(caplog)
    assert second_facets["applied_strategy"] == outcome["applied_strategy"]
    assert first_facets["targets"][1]["remaining_source_deficit"] == 1
    assert first_facets["targets"][2]["remaining_evidence_deficit"] == 2
    assert second_facets["targets"][1]["source_deficit_reduction"] == 1
    assert second_facets["targets"][2]["evidence_deficit_reduction"] == 2
    assert sum(t["semantic_callback_attempts"] for t in second_facets["targets"]) == outcome["semantic_callback_attempts"]


def _facet_outcomes(caplog):
    return [json.loads(row.getMessage().split("SRAF_ARC_DEEP_FACET_OUTCOME=", 1)[1])
            for row in caplog.records
            if row.getMessage().startswith("SRAF_ARC_DEEP_FACET_OUTCOME=")]


@pytest.mark.parametrize("case", ["gain", "uneven", "reuse", "disabled", "checkpoint_denied"])
def test_arc_facet_outcomes_count_real_gains_and_callback_cost_without_labels(monkeypatch, caplog, case):
    for flag in ("MODE", "STRATEGY"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off" if case == "disabled" else "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    c, scope, ev, budget, _, _ = _setup()
    c._arc_deep_semantic_reuse_enabled = case == "reuse"
    if case == "uneven":
        def planner(prompt, *, system_prompt):
            if c.safe_progress()["round"] == 1:
                return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                    "optional_terms": ["外交聲明"], "target_aspects": ["外交回應"]})
            return json.dumps({"action": "stop", "reason_code": "NO_EXPECTED_GAIN",
                "optional_terms": [], "target_aspects": []})
        c._planner.llm_call = planner
    second = _verified_page("B")["hits"]["hits"]
    if case == "reuse":
        second = _verified_page("A")["hits"]["hits"] + second
    es = FakeES(_verified_page("A"), _page(second))
    calls = []
    def assessor(target, evidence):
        calls.append(target.kind)
        return not (case == "uneven" and target.kind == "aspect")
    if case == "checkpoint_denied":
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, es, assessor=assessor,
                 checkpoint_sink=lambda state: state["completed_rounds"] == 0)
        assert _facet_outcomes(caplog) == []
        return
    result = _run(c, scope, ev, es, assessor=assessor)
    if case == "disabled":
        assert _facet_outcomes(caplog) == []
        return
    first, second = _facet_outcomes(caplog)
    assert first["round"] == 1 and second["round"] == 2
    assert first["applied_strategy"] == second["applied_strategy"] == "baseline"
    for report, global_report in zip((first, second), _round_outcomes(caplog)):
        assert [row["target_position"] for row in report["targets"]] == [0, 1]
        assert sum(row["semantic_callback_attempts"] for row in report["targets"]) == global_report["semantic_callback_attempts"]
        assert report["shared_es_and_planner_cost"] == "see_round_outcome_not_apportioned"
        assert report["provider_llm_calls"] is None
        assert report["prompt_tokens"] is None and report["completion_tokens"] is None
        for private in ("PRIVATE", "外交回應", "甲軸", "news_test"):
            assert private not in json.dumps(report, ensure_ascii=False)
    assert first["targets"][0] == {
        "target_position": 0, "new_semantic_evidence": 2, "new_semantic_sources": 1,
        "evidence_deficit_reduction": 2, "source_deficit_reduction": 1,
        "remaining_evidence_deficit": 0, "remaining_source_deficit": 1,
        "semantic_callback_attempts": 2, "positive_verdicts_reused": 0}
    entity, aspect = second["targets"]
    assert entity["new_semantic_evidence"] == 2 and entity["new_semantic_sources"] == 1
    assert entity["evidence_deficit_reduction"] == 0 and entity["source_deficit_reduction"] == 1
    assert entity["semantic_callback_attempts"] == 2
    assert entity["positive_verdicts_reused"] == (2 if case == "reuse" else 0)
    assert aspect["new_semantic_evidence"] == (0 if case == "uneven" else 2)
    assert aspect["remaining_evidence_deficit"] == (2 if case == "uneven" else 0)
    assert aspect["remaining_source_deficit"] == (2 if case == "uneven" else 0)
    assert aspect["semantic_callback_attempts"] == 2
    assert aspect["positive_verdicts_reused"] == (2 if case == "reuse" else 0)
    assert len(calls) == 8 and budget.snapshot().remaining_es_calls == 20
    assert "target_position" not in json.dumps(result.safe_audit())


@pytest.mark.parametrize("case", ["pilot", "default", "metrics_off"])
def test_arc_facet_feedback_reaches_next_planner_from_completed_round(monkeypatch, caplog, case):
    for flag in ("MODE", "STRATEGY"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off" if case == "metrics_off" else "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    c, scope, ev, budget, _, _ = _setup()
    prompts = []
    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
            "optional_terms": ["外交聲明"], "target_aspects": ["外交回應"]})
    c._planner = AdaptiveRetrievalPlanner(planner, _arc_deep_hint_enabled=True,
        _arc_deep_feedback_enabled=True, _arc_deep_facet_feedback_enabled=case != "default")
    es = FakeES(_verified_page("A"), _verified_page("B"))
    result = _run(c, scope, ev, es)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(prompts) == 1 and len(es.searches) == 2
    data = prompts[0]["arc_advisory_read_only"].get("facet_marginal_feedback")
    if case == "pilot":
        assert [row["missing_aspect_position"] for row in data["missing_aspects"]] == [0, 1]
        assert all(row["observed_signal"] == "deficit_progress" for row in data["missing_aspects"])
        assert data["shared_round_cost"]["semantic_callback_attempts"] == 4
        assert data["shared_round_cost"]["es_sdk_attempts"] == 3
    else:
        assert data is None
    assert budget.snapshot().remaining_es_calls == 20
    assert "facet_marginal_feedback" not in json.dumps(result.safe_audit())


@pytest.mark.parametrize("case", ["pilot", "default", "no_gain", "third_zero", "metrics_off"])
def test_arc_semantic_stall_rescue_uses_actual_reassessment_not_new_canonical_rows(monkeypatch, caplog, case):
    for flag in ("MODE", "STRATEGY"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off" if case == "metrics_off" else "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    c, scope, ev, budget, _, _ = _setup()
    calls = []
    terms = ("外交聲明", "國際回應", "外交斡旋")
    def planner(prompt, *, system_prompt):
        calls.append(json.loads(prompt.split("\n", 1)[1]))
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
            "optional_terms": [terms[len(calls) - 1]], "target_aspects": ["外交回應"]})
    c._planner = AdaptiveRetrievalPlanner(planner, _arc_deep_hint_enabled=True,
        _arc_deep_feedback_enabled=True, _arc_deep_facet_feedback_enabled=True,
        _arc_deep_semantic_stop_enabled=case != "default")
    es = FakeES(*[_verified_page("A") for _ in range(3)],
                _verified_page("A" if case == "third_zero" else "B"))
    def assessor(target, evidence):
        return (target.kind == "entity"
                or (case != "no_gain" and c.safe_progress()["round"] >= 3))
    result = _run(c, scope, ev, es, assessor=assessor)
    rescued = case in ("pilot", "third_zero")
    assert len(calls) == (3 if rescued else 2)
    assert len(es.searches) == (4 if rescued else 3)
    assert [row.newly_verified_evidence for row in c.history[:3]] == [2, 0, 0]
    assert result.progress["termination"] == ("SUFFICIENT" if case == "pilot" else "DIMINISHING_RETURNS")
    if rescued:
        feedback = calls[2]["arc_advisory_read_only"]["facet_marginal_feedback"]
        assert any(row["observed_signal"] == "deficit_progress" for row in feedback["missing_aspects"])
        assert _round_outcomes(caplog)[2]["new_canonical_evidence"] == 0
    assert budget.snapshot().remaining_es_calls == (16 if rescued else 18)


@pytest.mark.parametrize("case", ["pilot", "default", "gain", "metrics_off", "revoked",
                                  "request_cap", "request_cap_default"])
def test_arc_semantic_stagnation_stops_before_new_planner_despite_canonical_growth(monkeypatch, caplog, case):
    for flag in ("MODE", "STRATEGY"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off" if case == "metrics_off" else "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    capped = case.startswith("request_cap")
    c, scope, ev, budget, _, _ = _setup(max_rounds=3 if capped else 8)
    calls = []
    terms = ("外交聲明", "國際回應", "外交斡旋")
    def planner(prompt, *, system_prompt):
        calls.append(json.loads(prompt.split("\n", 1)[1]))
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
            "optional_terms": [terms[len(calls) - 1]], "target_aspects": ["外交回應"]})
    c._planner = AdaptiveRetrievalPlanner(planner, _arc_deep_hint_enabled=True,
        _arc_deep_feedback_enabled=True, _arc_deep_facet_feedback_enabled=True,
        _arc_deep_semantic_stop_enabled=True, _arc_deep_semantic_stagnation_enabled=case not in ("default", "request_cap_default"))
    fourth = _verified_page("D")["hits"]["hits"] + _verified_page("E")["hits"]["hits"]
    es = FakeES(_verified_page("A"), _verified_page("B"), _verified_page("C"), _page(fourth))
    def assessor(target, evidence):
        number = c.safe_progress()["round"]
        if case == "revoked" and number == 3:
            monkeypatch.setenv("SRAF_ARC_STRATEGY", "off")
        return (number == 4 or (number == 1 and target.kind == "entity")
                or (case == "gain" and number == 3 and target.kind == "aspect"))
    result = _run(c, scope, ev, es, assessor=assessor)
    stopped = case == "pilot" or capped
    assert len(calls) == (2 if stopped else 3)
    assert len(es.searches) == (3 if stopped else 4)
    assert [row.newly_verified_evidence for row in c.history[:3]] == [2, 2, 2]
    expected = ("RESOURCE_BUDGET_EXHAUSTED" if capped else
                "NO_EXPECTED_GAIN" if stopped else "SUFFICIENT")
    assert result.progress["termination"] == expected
    assert budget.snapshot().remaining_planner_calls == (4 if stopped else 3)
    assert c.history[-1].coverage_sufficient is not stopped
    assert budget.snapshot().remaining_es_calls == (18 if stopped else 16)
    assert c._arc_previous_feedback_hint is None
    if stopped:
        outcomes = _round_outcomes(caplog)
        assert len(outcomes) == 3
        for row in outcomes[1:]:
            assert row["new_canonical_evidence"] == 2
            assert row["new_semantically_supported_evidence"] == 0
            assert row["new_semantically_supported_sources"] == 0
            assert row["newly_covered_targets"] == 0
            assert row["semantic_callback_attempts"] > 0


def test_arc_semantic_stagnation_requires_separate_opt_in():
    with pytest.raises(ValueError, match="invalid_arc_semantic_stagnation_pilot"):
        AdaptiveRetrievalPlanner(lambda *a, **k: "", _arc_deep_semantic_stagnation_enabled=True)


@pytest.mark.parametrize("case", ["pilot", "default", "metrics_off", "revoked", "bounded"])
def test_arc_strategy_memory_reaches_planner_from_adjacent_completed_rounds(monkeypatch, case):
    for flag in ("MODE", "STRATEGY"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off" if case == "metrics_off" else "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    c, scope, ev, budget, _, _ = _setup()
    prompts = []
    terms = ("外交聲明", "國際回應", "外交斡旋", "國際談判", "外交交涉")
    rounds = 6 if case == "bounded" else 4
    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
            "optional_terms": [terms[len(prompts) - 1]], "target_aspects": ["外交回應"]})
    c._planner = AdaptiveRetrievalPlanner(planner, _arc_deep_hint_enabled=True,
        _arc_deep_feedback_enabled=True, _arc_deep_facet_feedback_enabled=True,
        _arc_deep_strategy_memory_enabled=case != "default")
    pages = [_verified_page(str(i)) for i in range(rounds - 1)]
    pages.append(_page(_verified_page("D")["hits"]["hits"] + _verified_page("E")["hits"]["hits"]))
    es = FakeES(*pages)
    def assessor(target, evidence):
        n = c.safe_progress()["round"]
        if case == "revoked" and n == 3:
            monkeypatch.setenv("SRAF_ARC_STRATEGY", "off")
        return n == rounds or (n == 1 and target.kind == "entity")
    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(prompts) == rounds - 1 and len(es.searches) == rounds
    memories = [p.get("arc_advisory_read_only", {}).get("strategy_memory") for p in prompts]
    assert memories[:2] == [None, None]
    if case in ("pilot", "bounded"):
        for n, memory in enumerate(memories[2:], start=3):
            assert [row["round"] for row in memory["rounds"]] == list(range(max(2, n-2), n+1))
            assert all(row["signal"] == "observed_zero_gain" for row in memory["rounds"])
            assert memory["recent_zero_gain_strategy_classes"] == ["baseline"]
            assert all(row["shared_round_cost"]["planner_callback_attempts"] == 1 for row in memory["rounds"])
    else:
        assert all(memory is None for memory in memories)
    assert budget.snapshot().remaining_es_calls == 24 - 2 * rounds
    assert c._arc_strategy_history == ()
    assert "strategy_memory" not in json.dumps(result.safe_audit())


def test_arc_strategy_memory_requires_facet_feedback():
    with pytest.raises(ValueError, match="invalid_arc_strategy_memory_pilot"):
        AdaptiveRetrievalPlanner(lambda *a, **k: "", _arc_deep_strategy_memory_enabled=True)


@pytest.mark.parametrize("case", ["pilot", "default", "both_zero", "revoked_before_query"])
def test_arc_history_switch_compiles_actual_es_query_and_preserves_resources(monkeypatch, caplog, case):
    """Real synthetic loop, measured prior outcomes; no injected feedback or plan.

    The fixed result pages are identical across cases: this demonstrates
    execution parity and strategy wiring, not provider retrieval superiority.
    """
    from dataclasses import replace
    from agent.adaptive_retrieval.es_pit_adapter import _query
    for flag in ("MODE", "STRATEGY", "TIGHTEN", "RELAX", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP", "BILINGUAL"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    _, old, _, budget, _, _ = _setup()
    scope = replace(old, question="主題：甲軸\n" + old.question,
                    original_core_terms=("甲軸", "乙軸", "丙軸", "丁軸"))
    prompts, admissions = [], []
    terms = ("外交聲明", "國際回應", "外交斡旋")

    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
            "optional_terms": [terms[len(prompts) - 1]], "target_aspects": ["外交回應"]})

    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",), ("丁軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸", "丁軸"), budget=budget,
        planner=AdaptiveRetrievalPlanner(planner, _arc_deep_hint_enabled=True,
            _arc_deep_pressure_query_enabled=True, _arc_deep_feedback_enabled=True,
            _arc_deep_facet_feedback_enabled=True, _arc_deep_strategy_memory_enabled=True,
            _arc_deep_strategy_switch_enabled=case != "default"))
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=("外交回應",))
    original = AdaptiveRequestCoordinator.plan_next_round

    def inspect_admission(self):
        admission = original(self)
        admissions.append(admission)
        if (case == "revoked_before_query" and admission.approved
                and admission.plan._arc_history_switch):
            # Revoke ONLY the history-specific prerequisite after admission;
            # ordinary A6 would still be independently enabled.
            monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off")
        return admission

    monkeypatch.setattr(AdaptiveRequestCoordinator, "plan_next_round", inspect_admission)

    def high_page(prefix):
        hits = []
        for i in range(24):
            hit = _verified_page(prefix + str(i))["hits"]["hits"][0]
            for j, row in enumerate(hit["_source"]["multidim_event_json"][0]["evidence_snippets"]):
                row["text"] = ("甲軸乙軸丙軸丁軸" if i < 12 else "甲軸乙軸丙軸") + f"{prefix}資料{i}-{j}"
            hits.append(hit)
        return _page(hits)

    es = FakeES(high_page("FIRST"), _verified_page("IRRELEVANT"),
                high_page("THIRD"), _page(_verified_page("FINAL1")["hits"]["hits"]
                                        + _verified_page("FINAL2")["hits"]["hits"]))

    def assessor(target, passage):
        number = c.safe_progress()["round"]
        # The initial entity is sufficiently covered. Round 3 may add
        # entity support without changing the still-missing aspect gaps.
        return (number == 4 or (target.kind == "entity"
                and (number == 1 or (number == 3 and case != "both_zero"))))

    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(prompts) == len(admissions) == 3 and len(es.searches) == 4
    assert all(a.approved and a.plan.constraints is scope for a in admissions)
    assert [a.plan._arc_history_switch for a in admissions] == [
        False, False, case in ("pilot", "revoked_before_query")]
    assert [p["arc_advisory_read_only"]["pressure_query_guidance"]["mode"]
            for p in prompts] == ["focus", "expand",
                "expand" if case in ("pilot", "revoked_before_query") else "focus"]
    memory = prompts[2]["arc_advisory_read_only"]["strategy_memory"]
    assert [row["round"] for row in memory["rounds"]] == [2, 3]
    assert [row["strategy"] for row in memory["rounds"]] == ["a5_focus", "a6_expand"]
    assert [row["signal"] for row in memory["rounds"]] == ["observed_zero_gain",
        "observed_zero_gain" if case == "both_zero" else "observed_progress"]
    assert memory["recent_zero_gain_strategy_classes"] == (
        ["a5_focus", "a6_expand"] if case == "both_zero" else ["a5_focus"])
    assert memory["rounds"][0]["new_canonical_evidence"] > 0
    assert memory["rounds"][0]["new_semantic_evidence"] == 0
    assert memory["rounds"][1]["deficit_reduction"] == 0
    if case != "both_zero":
        assert memory["rounds"][1]["new_semantic_evidence"] > 0
    final_mode = {"pilot": "expand", "default": "focus",
                  "both_zero": "focus", "revoked_before_query": "none"}[case]
    for i, mode in enumerate(("focus", "expand", final_mode), 1):
        actual = es.searches[i]["body"]["query"]["function_score"]
        expected = _query(scope, optional_terms=(terms[i - 1],), page_size=50,
                          _arc_pressure_query=mode)["query"]["function_score"]
        baseline = _query(scope, optional_terms=(terms[i - 1],),
                          page_size=50)["query"]["function_score"]
        assert actual == expected
        assert actual["query"]["bool"]["filter"] == baseline["query"]["bool"]["filter"]
        assert actual["query"]["bool"]["minimum_should_match"] == baseline["query"]["bool"]["minimum_should_match"]
    outcomes = _round_outcomes(caplog)
    assert [row["applied_strategy"] for row in outcomes[:3]] == ["baseline", "a5_focus", "a6_expand"]
    if len(outcomes) == 4:
        assert outcomes[-1]["applied_strategy"] == {"focus": "a5_focus", "expand": "a6_expand",
                                                    "none": "baseline"}[final_mode]
    else:
        assert case == "revoked_before_query" and len(outcomes) == 3
    assert c.history[-1].coverage_sufficient
    assert c._arc_strategy_history == ()
    assert budget.snapshot().remaining_es_calls == 16
    assert budget.snapshot().remaining_planner_calls == 3
    assert [kind for kind, _ in es.calls] == ["open", "search", "close"] * 4
    assert "strategy_memory" not in json.dumps(result.safe_audit())


@pytest.mark.parametrize("combined", [False, True])
@pytest.mark.parametrize("case", ["pilot", "default", "revoked_before_query"])
def test_arc_cost_choice_uses_real_positive_deficit_transitions(monkeypatch, caplog, case, combined):
    from dataclasses import replace
    from agent.adaptive_retrieval.es_pit_adapter import _query
    for flag in ("MODE", "STRATEGY", "TIGHTEN", "RELAX", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP", "BILINGUAL"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    _, old, _, budget, _, _ = _setup()
    scope = replace(old, question="主題：甲軸\n" + old.question,
                    original_core_terms=("甲軸", "乙軸", "丙軸", "丁軸"))
    prompts, admissions = [], []
    terms = ("外交聲明", "國際回應", "外交斡旋")
    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
            "optional_terms": [terms[len(prompts) - 1]], "target_aspects": ["外交回應"]})
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",), ("丁軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸", "丁軸"), budget=budget,
        planner=AdaptiveRetrievalPlanner(planner, _arc_deep_hint_enabled=True,
            _arc_deep_pressure_query_enabled=True, _arc_deep_feedback_enabled=True,
            _arc_deep_facet_feedback_enabled=True, _arc_deep_strategy_memory_enabled=True,
            _arc_deep_strategy_switch_enabled=True, _arc_deep_cost_choice_enabled=case != "default",
            _arc_deep_semantic_stop_enabled=combined,
            _arc_deep_semantic_stagnation_enabled=combined,
            _arc_deep_stagnation_reconsideration_enabled=combined))
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=("外交回應",),
        min_evidence_per_target=4, min_sources_per_target=2)
    original = AdaptiveRequestCoordinator.plan_next_round
    def inspect_admission(self):
        admission = original(self)
        admissions.append(admission)
        if (case == "revoked_before_query" and admission.approved
                and admission.plan._arc_history_cost_choice):
            self._planner._arc_deep_cost_choice_enabled = False
        return admission
    monkeypatch.setattr(AdaptiveRequestCoordinator, "plan_next_round", inspect_admission)

    def high_page(prefix, count, *, diverse):
        hits = []
        for i in range(count):
            hit = _verified_page(prefix + str(i))["hits"]["hits"][0]
            for j, row in enumerate(hit["_source"]["multidim_event_json"][0]["evidence_snippets"]):
                row["text"] = ("甲軸乙軸丙軸丁軸" if not diverse or i < count // 2
                               else "甲軸乙軸丙軸") + f"{prefix}資料{i}-{j}"
                if prefix in ("SECOND", "THIRD") and i == j == 0:
                    row["text"] += "外交支持"
            hits.append(hit)
        return _page(hits)
    # Round 2 is high-volume but uniform: no useful tightening counterfactual.
    # Round 3 has fewer callbacks and a selective four-axis sample again.
    es = FakeES(high_page("FIRST", 24, diverse=True),
                high_page("SECOND", 30, diverse=False),
                high_page("THIRD", 24, diverse=True),
                _page(_verified_page("FINAL1")["hits"]["hits"]
                      + _verified_page("FINAL2")["hits"]["hits"]))
    def assessor(target, passage):
        number = c.safe_progress()["round"]
        return (number == 4 or (number == 1 and target.kind == "entity")
                or (number in (2, 3) and target.kind == "aspect" and "外交支持" in passage.text))
    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(prompts) == len(admissions) == 3 and len(es.searches) == 4
    assert [a.plan._arc_history_cost_choice for a in admissions] == [
        False, False, case != "default"]
    assert [p["arc_advisory_read_only"]["pressure_query_guidance"]["mode"]
            for p in prompts] == ["focus", "expand", "focus" if case == "default" else "expand"]
    advisory = prompts[-1]["arc_advisory_read_only"]
    assert "strategy_memory" not in advisory  # different post-round gaps
    assert ("strategy_cost_comparison" in advisory) == (case != "default")
    if case != "default":
        rows = advisory["strategy_cost_comparison"]["rounds"]
        assert [row["before_gaps"] for row in rows] == [[[4, 2]], [[3, 1]]]
        assert [row["after_gaps"] for row in rows] == [[[3, 1]], [[2, 0]]]
        assert [row["deficit_reduction"] for row in rows] == [2, 2]
        assert rows[1]["shared_round_cost"]["semantic_callback_attempts"] < rows[0]["shared_round_cost"]["semantic_callback_attempts"]
    mode = {"pilot": "expand", "default": "focus", "revoked_before_query": "none"}[case]
    actual = es.searches[-1]["body"]["query"]["function_score"]
    assert actual == _query(scope, optional_terms=(terms[-1],), page_size=50,
                            _arc_pressure_query=mode)["query"]["function_score"]
    baseline = _query(scope, optional_terms=(terms[-1],), page_size=50)["query"]["function_score"]
    assert actual["query"]["bool"]["filter"] == baseline["query"]["bool"]["filter"]
    outcomes = _round_outcomes(caplog)
    assert [row["applied_strategy"] for row in outcomes] == [
        "baseline", "a5_focus", "a6_expand", {"expand": "a6_expand", "focus": "a5_focus", "none": "baseline"}[mode]]
    assert budget.snapshot().remaining_es_calls == 16
    assert budget.snapshot().remaining_planner_calls == 3
    assert c._arc_strategy_history == ()
    assert "strategy_cost_comparison" not in json.dumps(result.safe_audit())


@pytest.mark.parametrize("case", ["pilot", "default", "both_observed", "request_cap",
                                  "one_es_slot", "revoked", "no_gain", "model_stop"])
def test_arc_stagnation_reconsideration_allows_one_unobserved_eligible_strategy(
        monkeypatch, caplog, case):
    from dataclasses import replace
    from agent.adaptive_retrieval.es_pit_adapter import _query
    for flag in ("MODE", "STRATEGY", "TIGHTEN", "RELAX", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP", "BILINGUAL"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    _, old, _, budget, _, _ = _setup(max_rounds=3 if case == "request_cap" else 8,
                                   max_es_calls=7 if case == "one_es_slot" else 24)
    scope = replace(old, question="主題：甲軸\n" + old.question,
                    original_core_terms=("甲軸", "乙軸", "丙軸", "丁軸"))
    prompts = []
    terms = ("外交聲明", "國際回應", "外交斡旋")
    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        if len(prompts) == 3:
            if case == "revoked":
                c._planner._arc_deep_stagnation_reconsideration_enabled = False
            if case == "model_stop":
                return json.dumps({"action": "stop", "reason_code": "NO_EXPECTED_GAIN",
                                   "optional_terms": [], "target_aspects": []})
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
            "optional_terms": [terms[len(prompts) - 1]], "target_aspects": ["外交回應"]})
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",), ("丁軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸", "丁軸"), budget=budget,
        planner=AdaptiveRetrievalPlanner(planner, _arc_deep_hint_enabled=True,
            _arc_deep_pressure_query_enabled=True, _arc_deep_feedback_enabled=True,
            _arc_deep_facet_feedback_enabled=True, _arc_deep_semantic_stop_enabled=True,
            _arc_deep_semantic_stagnation_enabled=True, _arc_deep_strategy_memory_enabled=True,
            _arc_deep_strategy_switch_enabled=True,
            _arc_deep_stagnation_reconsideration_enabled=case != "default"))
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=("外交回應",))

    def high_page(prefix):
        hits = []
        for i in range(24):
            hit = _verified_page(prefix + str(i))["hits"]["hits"][0]
            for j, row in enumerate(hit["_source"]["multidim_event_json"][0]["evidence_snippets"]):
                row["text"] = ("甲軸乙軸丙軸丁軸" if i < 12 else "甲軸乙軸丙軸") + f"{prefix}資料{i}-{j}"
            hits.append(hit)
        return _page(hits)
    first = (high_page("FIRST") if case == "both_observed"
             else _page(_verified_page("FIRST1")["hits"]["hits"]
                        + _verified_page("FIRST2")["hits"]["hits"]))
    final = _page(_verified_page("FINAL1")["hits"]["hits"] + _verified_page("FINAL2")["hits"]["hits"])
    es = FakeES(first, _verified_page("SECOND"), high_page("THIRD"), final)
    def assessor(target, passage):
        n = c.safe_progress()["round"]
        return (n == 1 and target.kind == "entity") or (n == 4 and case != "no_gain")
    result = _run(c, scope, ev, es, assessor=assessor)
    searched = case in ("pilot", "no_gain")
    reconsidered = case in ("pilot", "no_gain", "revoked", "model_stop")
    assert result.progress["termination"] == (
        "SUFFICIENT" if case == "pilot" else "RESOURCE_BUDGET_EXHAUSTED"
        if case == "request_cap" else "NO_EXPECTED_GAIN")
    assert len(es.searches) == (4 if searched else 3)
    assert len(prompts) == (3 if reconsidered else 2)
    assert c._arc_stagnation_reconsidered is reconsidered
    assert budget.snapshot().remaining_es_calls == (
        (7 if case == "one_es_slot" else 24) - 2 * len(es.searches))
    assert budget.snapshot().remaining_planner_calls == 6 - len(prompts)
    outcomes = _round_outcomes(caplog)
    assert [row["applied_strategy"] for row in outcomes[:3]] == [
        "baseline", "a5_focus" if case == "both_observed" else "a6_expand",
        "a6_expand" if case == "both_observed" else "baseline"]
    assert all(row["new_canonical_evidence"] > 0 and row["new_semantically_supported_evidence"] == 0
               for row in outcomes[1:3])
    if reconsidered:
        assert prompts[-1]["arc_advisory_read_only"]["pressure_query_guidance"]["mode"] == "focus"
        assert "strategy_memory" in prompts[-1]["arc_advisory_read_only"]
    if searched:
        assert outcomes[-1]["applied_strategy"] == "a5_focus"
        actual = es.searches[-1]["body"]["query"]["function_score"]
        assert actual == _query(scope, optional_terms=(terms[-1],), page_size=50,
                                _arc_pressure_query="focus")["query"]["function_score"]
    assert c._arc_strategy_history == ()
    assert c._arc_previous_feedback_hint is None


def test_stagnation_reconsideration_requires_stop_and_switch_opt_ins():
    with pytest.raises(ValueError, match="invalid_arc_stagnation_reconsideration_pilot"):
        AdaptiveRetrievalPlanner(lambda *a, **k: "", _arc_deep_stagnation_reconsideration_enabled=True)


@pytest.mark.parametrize("case", ["entity_reject", "entity_default", "facet_reject",
                                  "facet_default", "accepted", "accepted_default",
                                  "revoked", "conditional_revoked"])
def test_arc_a6_conditional_semantics_spends_only_decisive_optional_checks(monkeypatch, caplog, case):
    from dataclasses import replace
    for flag in ("MODE", "STRATEGY", "RELAX", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    for flag in ("GROUP_FREQUENCY", "TIGHTEN", "BILINGUAL", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    _, old, _, budget, planners, _ = _setup()
    scope = replace(old, question="主題：甲軸\n" + old.question)
    facets = ("乙軸", "丙軸")
    def planner(*args, **kwargs):
        planners.append(1)
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": ["補查詞" + str(len(planners))],
                           "target_aspects": list(facets)})
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸"), budget=budget,
        planner=AdaptiveRetrievalPlanner(planner),
        _arc_deep_evidence_relax_enabled=True,
        _arc_deep_a6_conditional_semantics_enabled=not case.endswith("_default"))
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=facets)
    first = _verified_page("A", count=1)["hits"]["hits"]
    second = [_verified_page(name, count=1)["hits"]["hits"][0] for name in ("B", "C", "D")]
    for name, axis in (("E", "乙軸"), ("F", "丙軸"), ("G", "丙軸"), ("H", "丙軸")):
        hit = _verified_page(name, count=1)["hits"]["hits"][0]
        hit["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] = "甲軸" + axis + "替代候選" + name
        second.append(hit)
    third = _verified_page("I", count=2)["hits"]["hits"]
    es = FakeES(_page(first), _page(second), _page(third))
    calls, tried = [], []
    def assessor(target, passage):
        n = c.safe_progress()["round"]
        calls.append((n, target.label, passage.text))
        if n != 2:
            return True
        if "替代候選" not in passage.text:
            return target.kind == "entity" or target.label == "乙軸"
        if target.kind == "entity":
            tried.append(passage.text)
            if case == "revoked":
                monkeypatch.setenv("SRAF_ARC_RELAX", "off")
            if case == "conditional_revoked":
                c._arc_deep_a6_conditional_semantics_enabled = False
            return (len(tried) == 2 or case not in (
                "entity_reject", "entity_default", "revoked", "conditional_revoked"))
        if case in ("accepted", "accepted_default"):
            return target.label == "丙軸"
        return len(tried) == 2 and target.label == "丙軸"
    if case == "revoked":
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, es, assessor=assessor)
        assert len(c.history) == 1
        assert len([x for x in calls if x[0] == 2 and "替代候選" in x[2]]) == 1
        return
    result = _run(c, scope, ev, es, assessor=assessor)
    assert result.progress["termination"] == "SUFFICIENT"
    assert len(es.searches) == 2 and len(planners) == 1
    assert len([x for x in calls if x[0] == 2 and "替代候選" not in x[2]]) == 9
    optional = [x for x in calls if x[0] == 2 and "替代候選" in x[2]]
    expected = {"entity_reject": 4, "entity_default": 6, "facet_reject": 5,
                "facet_default": 6, "accepted": 3, "accepted_default": 3,
                "conditional_revoked": 6}[case]
    assert len(optional) == expected
    assert len(tried) == (1 if case.startswith("accepted") else 2)
    assert all("丙軸" in x[2] for x in optional)
    rows = [row for row in result._report_rows if row.match_policy == "adaptive_two_axis"]
    assert len(rows) == 1 and rows[0].passage.text == tried[-1]
    logs = [json.loads(rec.message.split("=", 1)[1]) for rec in caplog.records
            if rec.message.startswith("SRAF_ARC_DEEP_A6_ADMISSION=")]
    assert len(logs) == 1
    assert logs[0]["canonical_added_candidates"] == 4
    assert logs[0]["semantic_candidate_test_budget"] == 2
    assert logs[0]["semantically_tested_candidates"] == len(tried)
    assert logs[0]["semantically_approved_candidates"] == 1
    assert _round_outcomes(caplog)[1]["semantic_callback_attempts"] == 9 + expected
    omitted = {"entity_reject": 2, "facet_reject": 1}.get(case, 0)
    assert logs[0].get("conditional_witness_checks_omitted", 0) == omitted
    facet_rows = _facet_outcomes(caplog)[1]["targets"]
    assert sum(x.get("conditional_witness_checks_omitted", 0) for x in facet_rows) == omitted
    assert [x.get("conditional_witness_checks_omitted", 0) for x in facet_rows] == (
        [0, 1, 1] if case == "entity_reject" else
        [0, 1, 0] if case == "facet_reject" else [0, 0, 0])
    assert budget.snapshot().remaining_es_calls == 20


def test_a6_conditional_semantics_requires_relax_opt_in():
    c, scope, _, budget, _, _ = _setup()
    with pytest.raises(ValueError, match="invalid_adaptive_coordinator_config"):
        AdaptiveRequestCoordinator(constraints=scope, term_groups=(("甲軸",),),
            effective_terms=("甲軸",), budget=budget, planner=c._planner,
            _arc_deep_a6_conditional_semantics_enabled=True)


@pytest.mark.parametrize("case", ["partial", "full", "round_cap", "checkpoint_denied",
                                  "reuse", "revoke_conditional"])
def test_arc_combined_stagnation_and_partial_observation_real_loop(monkeypatch, caplog, case):
    """Same fixed pages, actual optional candidate omissions and planner decisions.

    No fabricated feedback or forced coverage. Partial observation must not
    spend the reconsideration latch or become a complete zero-gain history.
    """
    from dataclasses import replace
    for flag in ("MODE", "STRATEGY", "TIGHTEN", "RELAX", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP", "BILINGUAL"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    _, old, _, budget, _, _ = _setup(max_rounds=3 if case == "round_cap" else 8)
    scope = replace(old, question="主題：甲軸\n" + old.question)
    facets = ("乙軸", "丙軸")
    prompts, assessments = [], []
    terms = ("外交聲明", "國際回應", "外交斡旋")

    def planner(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
            "optional_terms": [terms[len(prompts) - 1]], "target_aspects": list(facets)})

    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸"), budget=budget,
        planner=AdaptiveRetrievalPlanner(planner, _arc_deep_hint_enabled=True,
            _arc_deep_candidate_expansion_enabled=True, _arc_deep_pressure_query_enabled=True,
            _arc_deep_feedback_enabled=True, _arc_deep_facet_terms_enabled=True,
            _arc_deep_facet_feedback_enabled=True, _arc_deep_semantic_stop_enabled=True,
            _arc_deep_semantic_stagnation_enabled=True, _arc_deep_strategy_memory_enabled=True,
            _arc_deep_strategy_switch_enabled=True, _arc_deep_cost_choice_enabled=True,
            _arc_deep_stagnation_reconsideration_enabled=True),
        _arc_deep_evidence_relax_enabled=True,
        _arc_deep_a6_conditional_semantics_enabled=case != "full",
        _arc_deep_semantic_reuse_enabled=case == "reuse")
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=facets)

    def strict_hits(*names):
        return [_verified_page(name, count=1)["hits"]["hits"][0] for name in names]

    first = strict_hits("A", "B")
    second = strict_hits("C", "D", "E")
    for name, axis in (("F", "乙軸"), ("G", "丙軸")):
        hit = strict_hits(name)[0]
        hit["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] = (
            "甲軸" + axis + "整合候選" + name)
        second.append(hit)
    third = strict_hits("H", "I", "J")
    if case == "reuse":
        # Repeated, previously positive entity support must not be
        # mistaken for a fresh callback or a new semantic gain.
        third += strict_hits("A")
    final = strict_hits("K", "L")
    es = FakeES(*(_page(rows) for rows in (first, second, third, final)))

    def assessor(target, passage):
        n = c.safe_progress()["round"]
        assessments.append((n, target.kind, passage.text))
        if case == "revoke_conditional" and n == 2 and "整合候選" in passage.text:
            c._arc_deep_a6_conditional_semantics_enabled = False
        return n == 4 or (n == 1 and target.kind == "entity")

    if case == "checkpoint_denied":
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, es, assessor=assessor,
                 checkpoint_sink=lambda state: state["completed_rounds"] < 2)
        assert len(es.searches) == 2 and len(prompts) == 1
        assert [row["round"] for row in _round_outcomes(caplog)] == [1]
        assert [row["round"] for row in _facet_outcomes(caplog)] == [1]
        assert not any(rec.message.startswith("SRAF_ARC_DEEP_A6_ADMISSION=")
                       for rec in caplog.records)
        assert not c.safe_progress()["ready_for_external_report_generation"]
        return

    result = _run(c, scope, ev, es, assessor=assessor)
    partial = case not in ("full", "revoke_conditional")
    successful = partial and case != "round_cap"
    assert result.progress["termination"] == (
        "SUFFICIENT" if successful else "RESOURCE_BUDGET_EXHAUSTED"
        if case == "round_cap" else "NO_EXPECTED_GAIN")
    assert len(es.searches) == (4 if successful else 3)
    assert len(prompts) == len(es.searches) - 1
    assert c._arc_stagnation_reconsidered is False
    outcomes = _round_outcomes(caplog)
    assert all(row["new_canonical_evidence"] > 0 and row["new_semantically_supported_evidence"] == 0
               for row in outcomes[1:3])
    logs = [json.loads(rec.message.split("=", 1)[1]) for rec in caplog.records
            if rec.message.startswith("SRAF_ARC_DEEP_A6_ADMISSION=")]
    second_log = next(row for row in logs if row["round"] == 2)
    assert second_log["canonical_added_candidates"] == 2
    assert second_log["semantically_tested_candidates"] == 2
    assert second_log["semantically_approved_candidates"] == 0
    assert second_log.get("conditional_witness_checks_omitted", 0) == (4 if partial else 0)
    advisory = prompts[1]["arc_advisory_read_only"]
    feedback = advisory["facet_marginal_feedback"]["missing_aspects"]
    assert len(feedback) == 2
    assert all(row["observed_signal"] == ("partially_observed_no_gain" if partial
                                        else "no_observed_gain_change_approach") for row in feedback)
    assert all(row.get("conditional_witness_checks_omitted", 0) == (2 if partial else 0)
               for row in feedback)
    assert "strategy_memory" not in advisory
    assert "strategy_cost_comparison" not in advisory
    if successful:
        assert "strategy_memory" not in prompts[-1]["arc_advisory_read_only"]
        assert "strategy_cost_comparison" not in prompts[-1]["arc_advisory_read_only"]
        assert c.history[-1].coverage_sufficient
        assert all(row.match_policy == "strict" for row in result._report_rows)
    else:
        assert not result._report_rows
    if case == "reuse":
        assert sum(row["positive_verdicts_reused"] for row in _facet_outcomes(caplog)[2]["targets"]) == 1
    assert budget.snapshot().remaining_es_calls == 24 - 2 * len(es.searches)
    assert budget.snapshot().remaining_planner_calls == 6 - len(prompts)
    assert c._arc_strategy_history == ()
    assert c._arc_previous_feedback_hint is None
    safe = json.dumps(result.safe_audit(), ensure_ascii=False)
    assert all(key not in safe for key in ("conditional_witness_checks_omitted", "PRIVATE_DOC", "strategy_memory"))


def test_deep_paired_eval_reads_real_loop_observations_and_includes_stopped_cost(
        monkeypatch, caplog, tmp_path, capsys):
    from copy import deepcopy
    from agent.adaptive_retrieval.arc_deep_paired_eval import evaluate_deep_pairs, main
    for flag in ("MODE", "STRATEGY", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP", "BILINGUAL", "TIGHTEN", "RELAX"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")

    logs = {}

    def run_arm(case):
        caplog.clear()
        c, scope, ev, _, _, _ = _setup(max_rounds=1 if case == "bounded" else 8)
        es = FakeES(_verified_page("A"), _verified_page("B"))
        if case == "model_stop":
            c._planner.llm_call = lambda *a, **kw: json.dumps({
                "action": "stop", "reason_code": "NO_EXPECTED_GAIN",
                "optional_terms": [], "target_aspects": []})
        result = None
        state = "returned"
        if case == "raised":
            def assessor(*args):
                raise RuntimeError("PRIVATE_PROVIDER_FAILURE")
            with pytest.raises(TrustedNroundExecutionError):
                _run(c, scope, ev, es, assessor=assessor)
            state = "raised"
        else:
            result = _run(c, scope, ev, es).safe_audit()

        prefixes = ("SRAF_ARC_DEEP_ROUND_OUTCOME=", "SRAF_ARC_DEEP_RETRIEVAL_RESOURCE=",
                    "SRAF_ARC_DEEP_CALLBACK_RESOURCE=")
        logs[case] = "".join(rec.message + "\n" for rec in caplog.records
                             if rec.name == "sraf.arc.deep_retrieval_resource"
                             and rec.message.startswith(prefixes)).encode("utf-8")

        def record(prefix):
            rows = [json.loads(rec.message.split("=", 1)[1]) for rec in caplog.records
                    if rec.message.startswith(prefix + "=")]
            assert len(rows) == 1
            return rows[0]
        return {"attempt_state": state, "result": result,
            "resource": record("SRAF_ARC_DEEP_RETRIEVAL_RESOURCE"),
            "callbacks": record("SRAF_ARC_DEEP_CALLBACK_RESOURCE"),
            "rounds": _round_outcomes(caplog)}

    sufficient, bounded, stopped, raised = (run_arm(case) for case in
                                           ("sufficient", "bounded", "model_stop", "raised"))
    unentered = dict.fromkeys(("result", "resource", "callbacks", "rounds"))
    unentered["attempt_state"] = "unentered"
    cases = [
        {"case_ordinal": 1, "required_targets": 2, "baseline": sufficient, "candidate": bounded},
        {"case_ordinal": 2, "required_targets": 2, "baseline": sufficient, "candidate": stopped},
        {"case_ordinal": 3, "required_targets": 2, "baseline": raised, "candidate": unentered},
        {"case_ordinal": 4, "required_targets": 2, "baseline": sufficient, "candidate": sufficient},
    ]
    report = evaluate_deep_pairs(cases)
    assert report is not None
    assert report["state_transitions"]["sufficient"]["bounded_stop"] == 2
    assert report["state_transitions"]["raised"]["unentered"] == 1
    assert report["both_returned_observed_cases"] == 3
    assert report["both_sufficient_cases"] == 1
    assert report["all_attempt_resources"]["es_sdk_attempts"]["paired_cases"] == 3
    assert report["all_attempt_resources"]["es_sdk_attempts"]["missing_candidate"] == 1
    assert report["all_attempt_resources"]["planner_callbacks"]["candidate_total"] == 2
    resources = report["all_attempt_resources"]["es_sdk_attempts"]
    assert resources["observed_baseline_cases"] == 4
    assert resources["observed_candidate_cases"] == 3
    assert resources["baseline_total"] == sum(
        case["baseline"]["resource"]["measurement"]["es_calls"] for case in cases)
    assert resources["delta_total"] == sum(
        case["candidate"]["resource"]["measurement"]["es_calls"] -
        case["baseline"]["resource"]["measurement"]["es_calls"]
        for case in cases if case["candidate"]["resource"] is not None)
    for reverse in (False, True):
        left, right = (unentered, sufficient) if reverse else (sufficient, unentered)
        single = evaluate_deep_pairs([{"case_ordinal": 1, "required_targets": 2,
                                      "baseline": left, "candidate": right}])
        row = single["all_attempt_resources"]["es_sdk_attempts"]
        observed, missing = ("candidate", "baseline") if reverse else ("baseline", "candidate")
        assert row[observed + "_total"] == sufficient["resource"]["measurement"]["es_calls"]
        assert row[observed + "_p50"] == row[observed + "_total"]
        assert row[observed + "_p95"] == row[observed + "_total"]
        assert row[missing + "_total"] is None
        assert row["paired_cases"] == 0 and row["delta_total"] is None
        assert row["relative_delta"] is None
    assert report["both_returned_coverage"]["remaining_targets"]["delta_total"] == 4
    assert report["both_sufficient_resources"]["semantic_callbacks"]["delta_total"] == 0
    assert report["provider_llm_calls"] is None and not report["same_snapshot_attested"]
    # A terminal planner call counts even when it did not buy another round.
    assert stopped["callbacks"]["callbacks"]["planner"]["attempted"] == 1
    assert sum(row["planner_callback_attempts"] for row in stopped["rounds"]) == 0
    for change in ("duplicate", "missing_round", "false_success", "negative", "mismatch",
                   "unknown_key", "missing_planner", "extra_planner", "first_planner",
                   "raised_planner", "pages", "admissions", "pit_open", "pit_close",
                   "empty_page", "extra_bounded_planner"):
        malformed = deepcopy(cases)
        if change == "duplicate":
            malformed[1]["case_ordinal"] = 1
        elif change == "missing_round":
            malformed[0]["baseline"]["rounds"].pop()
        elif change == "false_success":
            malformed[0]["candidate"]["result"]["terminal_reason"] = "SUFFICIENT"
        elif change == "negative":
            malformed[0]["baseline"]["resource"]["measurement"]["es_calls"] = -1
        elif change == "mismatch":
            malformed[0]["baseline"]["callbacks"]["callbacks"]["planner"]["attempted"] += 1
        elif change == "unknown_key":
            malformed[0]["baseline"]["rounds"][0]["raw_text"] = "PRIVATE"
        elif change in ("missing_planner", "extra_planner", "first_planner", "raised_planner",
                        "extra_bounded_planner"):
            arm = malformed[0]["candidate" if change == "extra_bounded_planner" else "baseline"]
            planner = arm["callbacks"]["callbacks"]["planner"]
            if change == "missing_planner":
                arm["rounds"][1]["planner_callback_attempts"] = 0
                planner["attempted"] = planner["returned"] = 0
            elif change == "first_planner":
                arm["rounds"][0]["planner_callback_attempts"] = 1
                arm["rounds"][1]["planner_callback_attempts"] = 0
            elif change == "raised_planner":
                planner["returned"] = 0
                planner["raised"] = 1
            else:
                planner["attempted"] += 1
                planner["returned"] += 1
        elif change in ("pages", "admissions"):
            malformed[0]["baseline"]["result"][
                "pages_completed" if change == "pages" else "es_calls_admitted_this_round"] = (
                    99999 if change == "pages" else 0)
        else:
            kind = "canonical_page" if change == "empty_page" else change
            arm = malformed[0]["baseline"]
            arm["rounds"][0]["es_attempts_by_kind"][kind] -= 1
            arm["resource"]["es_attempts_by_kind"][kind] -= 1
            arm["resource"]["measurement"]["es_calls"] -= 1
            if change == "empty_page":
                arm["result"]["pages_completed"] -= 1
        assert evaluate_deep_pairs(malformed) is None
    # An observed failed arm is not counted as a paired zero-cost attempt;
    # if both sides have data it contributes to all-attempt resources.
    failure_pair = [{"case_ordinal": 1, "required_targets": 2,
                     "baseline": raised, "candidate": bounded}]
    failure_report = evaluate_deep_pairs(failure_pair)
    assert failure_report["all_attempt_resources"]["semantic_callbacks"]["paired_cases"] == 1
    assert failure_report["both_returned_observed_cases"] == 0
    source = tmp_path / "observations.json"
    source.write_text(json.dumps(cases), encoding="utf-8")
    capsys.readouterr()
    assert main([str(source)]) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["result"] == report
    assert out.err == "" and "PRIVATE_" not in out.out
    source.write_text('{"PRIVATE_BAD": 1}', encoding="utf-8")
    assert main([str(source)]) == 2
    out = capsys.readouterr()
    assert out.out == "" and "PRIVATE_BAD" not in out.err

    # Reuse the actual loop-derived records for the private plan journal.
    import os
    import hashlib
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        return
    from agent.adaptive_retrieval.arc_deep_pair_journal import (
        prepare_journal, enter_attempt, record_observation, inspect_journal,
        main as journal_main,
    )
    def digest(s):
        return hashlib.sha256(s.encode("ascii")).hexdigest()

    manifest = {"schema": "sraf_arc_deep_private_plan_v1",
                "snapshot_digest": digest("snapshot"),
                "common_config_digest": digest("common"),
                "baseline_policy_digest": digest("baseline"),
                "candidate_policy_digest": digest("candidate"),
                "cases": [{"case_ordinal": i, "case_digest": digest(str(i)),
                           "required_targets": 2} for i in range(1, 3)]}
    directory = tmp_path / "journal"
    invalid = deepcopy(manifest)
    invalid["cases"][1]["case_digest"] = invalid["cases"][0]["case_digest"]
    with pytest.raises(ValueError):
        prepare_journal(invalid, directory)
    assert not directory.exists()
    prepare_journal(manifest, directory)
    with pytest.raises(FileExistsError):
        prepare_journal(manifest, directory)
    summary = inspect_journal(directory)
    assert summary["no_recorded_intent"] == 4
    assert summary["evaluation"]["state_transitions"]["unentered"]["unentered"] == 2

    def packet(directory, ordinal, arm, observation):
        marker = directory / ("entered-%03d-%s.json" % (ordinal, arm))
        return {"binding": json.loads(marker.read_text()), "observation": observation}

    enter_attempt(directory, 1, "baseline")
    enter_attempt(directory, 1, "candidate")
    enter_attempt(directory, 2, "baseline")
    with pytest.raises(FileExistsError):
        enter_attempt(directory, 1, "baseline")
    p = packet(directory, 1, "baseline", sufficient)
    with pytest.raises(ValueError):
        record_observation(directory, 1, "candidate", p)
    other = tmp_path / "other-journal"
    prepare_journal(manifest, other)
    enter_attempt(other, 1, "baseline")
    with pytest.raises(ValueError):
        record_observation(other, 1, "baseline", p)
    wrong = deepcopy(p)
    wrong["binding"]["case_ordinal"] = True
    with pytest.raises(ValueError):
        record_observation(directory, 1, "baseline", wrong)
    record_observation(directory, 1, "baseline", p)
    with pytest.raises(FileExistsError):
        record_observation(directory, 1, "baseline", p)
    record_observation(directory, 2, "baseline", packet(directory, 2, "baseline", raised))
    summary = inspect_journal(directory)
    assert summary["declared_attempts"] == 4
    assert summary["dispatch_intents"] == 3
    assert summary["saved_observations"] == 2
    assert summary["intent_without_observation"] == 1
    assert summary["no_recorded_intent"] == 1
    assert not summary["all_observations_saved"]
    assert not summary["same_snapshot_attested"]
    matrix = summary["evaluation"]["state_transitions"]
    assert matrix["sufficient"]["unknown"] == 1
    assert matrix["raised"]["unentered"] == 1
    assert summary["evaluation"]["all_attempt_resources"]["es_sdk_attempts"]["observed_baseline_cases"] == 2
    record_observation(directory, 1, "candidate", packet(directory, 1, "candidate", bounded))
    enter_attempt(directory, 2, "candidate")
    record_observation(directory, 2, "candidate", packet(directory, 2, "candidate", sufficient))
    summary = inspect_journal(directory)
    assert summary["all_observations_saved"]
    assert summary["evaluation"]["both_returned_observed_cases"] == 1
    assert summary["evaluation"]["state_transitions"]["sufficient"]["bounded_stop"] == 1
    assert journal_main(["inspect", str(directory)]) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["result"] == summary
    assert "plan_digest" not in out.out and "case_digest" not in out.out
    assert out.err == ""
    extra = directory / "PRIVATE_unplanned.json"
    extra.write_text("{}")
    assert journal_main(["inspect", str(directory)]) == 2
    out = capsys.readouterr()
    assert "PRIVATE_" not in out.err and out.out == ""
    extra.unlink()
    marker = directory / "entered-001-baseline.json"
    marker.chmod(0o644)
    assert journal_main(["inspect", str(directory)]) == 2
    capsys.readouterr()
    marker.chmod(0o600)
    marker.unlink()
    assert journal_main(["inspect", str(directory)]) == 2
    capsys.readouterr()

    # Test real cold imports and the actual CLI in fresh interpreters. An
    # earlier pytest import may have initialized the runtime already.
    import subprocess
    import sys

    def cold(*args, expected=0):
        proc = subprocess.run(
            [sys.executable, "-m", "agent.adaptive_retrieval.arc_deep_pair_journal", *map(str, args)],
            capture_output=True, text=True, timeout=60,
        )
        assert proc.returncode == expected
        if expected == 0:
            assert proc.stderr == ""
            result = json.loads(proc.stdout)
            assert len(proc.stdout.splitlines()) == 1
        else:
            assert proc.stdout == ""
            result = json.loads(proc.stderr)
            assert len(proc.stderr.splitlines()) == 1
        assert not any(name in proc.stdout + proc.stderr for name in (
            "PRIVATE_manifest.json", "PRIVATE_packet.json", "PRIVATE_cold_journal",
            "PRIVATE_missing", "PRIVATE_DOC"))
        return result

    check_import = subprocess.run(
        [sys.executable, "-c", "import sys; import agent.adaptive_retrieval.arc_deep_pair_journal; "
         "assert 'agent.report_agent' not in sys.modules"],
        capture_output=True, text=True, timeout=60,
    )
    assert check_import.returncode == 0
    assert check_import.stdout == check_import.stderr == ""
    private_manifest = tmp_path / "PRIVATE_manifest.json"
    private_manifest.write_text(json.dumps(manifest), encoding="utf-8")
    private_manifest.chmod(0o600)
    cold_dir = tmp_path / "PRIVATE_cold_journal"
    assert cold("prepare", private_manifest, cold_dir)["status"] == "PRIVATE_PLAN_CREATED"
    assert cold("enter", cold_dir, 1, "baseline")["status"] == "DISPATCH_INTENT_RECORDED_NOT_DISPATCHED"
    private_packet = tmp_path / "PRIVATE_packet.json"
    private_packet.write_text(json.dumps(packet(cold_dir, 1, "baseline", sufficient)), encoding="utf-8")
    private_packet.chmod(0o600)
    assert cold("record", cold_dir, 1, "baseline", private_packet)["status"] == "PRIVATE_OBSERVATION_SAVED"
    result = cold("inspect", cold_dir)["result"]
    assert result["saved_observations"] == 1
    assert result["evaluation"]["state_transitions"]["sufficient"]["unentered"] == 1
    assert cold("inspect", tmp_path / "PRIVATE_missing", expected=2)["status"] == (
        "INVALID_OR_UNREADABLE_JOURNAL_OR_WRITE_FAILED")
    assert cold("record", cold_dir, 1, "baseline", private_packet, expected=2)["status"] == (
        "INVALID_OR_UNREADABLE_JOURNAL_OR_WRITE_FAILED")

    # Use the actual emitted messages rather than rebuilding JSON records.
    from agent.adaptive_retrieval.arc_deep_log_capture import prepare_log_packet
    from agent.adaptive_retrieval.arc_deep_pair_journal import record_log
    capture_dir = tmp_path / "capture-journal"
    prepare_journal(manifest, capture_dir)

    def capture_for(directory, ordinal, arm, name, observation):
        binding = packet(directory, ordinal, arm, observation)["binding"]
        return {"schema": "sraf_arc_deep_isolated_log_capture_v1", "binding": binding,
                "attempt_state": observation["attempt_state"], "result": observation["result"],
                "log_sha256": hashlib.sha256(logs[name]).hexdigest()}

    enter_attempt(capture_dir, 1, "baseline")
    enter_attempt(capture_dir, 1, "candidate")
    enter_attempt(capture_dir, 2, "baseline")
    enter_attempt(capture_dir, 2, "candidate")
    good = capture_for(capture_dir, 1, "baseline", "sufficient", sufficient)
    raw = logs["sufficient"]
    assert prepare_log_packet(good, raw, 2)["observation"] == sufficient
    with pytest.raises(ValueError):
        record_log(capture_dir, 1, "candidate", good, raw)
    with pytest.raises(ValueError):
        record_log(capture_dir, 1, "baseline", good, raw + b"\n")
    lines = raw.splitlines(keepends=True)
    for invalid in (raw + raw, raw[:-1], b"PRIVATE_DOC\n" + raw,
                    b"\xff\n" + raw, b"".join(lines[1:]),
                    b"".join(reversed(lines)), raw + lines[-1],
                    raw.replace(b'"round":1', b'"round":1,"round":1', 1)):
        assert invalid != raw
        malformed = dict(good, log_sha256=hashlib.sha256(invalid).hexdigest())
        with pytest.raises((ValueError, UnicodeError)):
            record_log(capture_dir, 1, "baseline", malformed, invalid)
    assert inspect_journal(capture_dir)["saved_observations"] == 0
    record_log(capture_dir, 1, "baseline", good, raw)
    with pytest.raises(FileExistsError):
        record_log(capture_dir, 1, "baseline", good, raw)
    candidate = capture_for(capture_dir, 1, "candidate", "bounded", bounded)
    metadata_path = tmp_path / "PRIVATE_capture.json"
    log_path = tmp_path / "PRIVATE_count_log.txt"
    metadata_path.write_text(json.dumps(candidate), encoding="utf-8")
    log_path.write_bytes(logs["bounded"])
    metadata_path.chmod(0o600)
    log_path.chmod(0o600)
    assert cold("record-log", capture_dir, 1, "candidate", metadata_path, log_path)["status"] == (
        "PRIVATE_LOG_OBSERVATION_SAVED")
    failed = capture_for(capture_dir, 2, "baseline", "raised", raised)
    record_log(capture_dir, 2, "baseline", failed, logs["raised"])
    unknown = capture_for(capture_dir, 2, "candidate", "raised", raised)
    unknown.update(attempt_state="unknown", log_sha256=hashlib.sha256(b"").hexdigest())
    record_log(capture_dir, 2, "candidate", unknown, b"")
    summary = inspect_journal(capture_dir)
    assert summary["all_observations_saved"]
    assert summary["evaluation"]["state_transitions"]["sufficient"]["bounded_stop"] == 1
    assert summary["evaluation"]["state_transitions"]["raised"]["unknown"] == 1
    assert summary["evaluation"]["both_returned_observed_cases"] == 1
    assert summary["evaluation"]["all_attempt_resources"]["es_sdk_attempts"]["missing_candidate"] == 1
    assert summary["capture_identity_proven"] is False
    assert summary["same_snapshot_attested"] is False


def test_journaled_attempt_direct_observation_is_request_local(monkeypatch, tmp_path, caplog):
    import hashlib
    import os
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        pytest.skip("private POSIX journal required")
    from agent.adaptive_retrieval.arc_deep_attempt_observer import run_journaled_attempt
    from agent.adaptive_retrieval.arc_deep_pair_journal import prepare_journal, inspect_journal
    from agent.adaptive_retrieval.arc_deep_resource_metrics import DeepAttemptCapture
    for flag in ("MODE", "STRATEGY", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP", "BILINGUAL", "TIGHTEN", "RELAX"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")

    def digest(value):
        return hashlib.sha256(value.encode("ascii")).hexdigest()

    directory = tmp_path / "direct-observation"
    prepare_journal({"schema": "sraf_arc_deep_private_plan_v1",
                     "snapshot_digest": digest("snapshot"),
                     "common_config_digest": digest("common"),
                     "baseline_policy_digest": digest("baseline"),
                     "candidate_policy_digest": digest("candidate"),
                     "cases": [{"case_ordinal": i, "case_digest": digest(str(i)),
                                "required_targets": 2} for i in range(1, 4)]}, directory)

    def args(*, assessor=None, max_rounds=8):
        c, scope, ev, _, _, _ = _setup(max_rounds=max_rounds)
        es = FakeES(_verified_page("A"), _verified_page("B"))
        return dict(coordinator=c, constraints=scope, evaluator=ev,
                    authorized_indexes=("news_test",), es_client=es,
                    semantic_assessor=assessor if assessor is not None else (lambda *a: True),
                    attest_whole_query_scope=lambda *a: True,
                    query_for_snippet="甲軸乙軸丙軸")

    denied = args()
    assert run_journaled_attempt(directory, 1, "baseline", authorize=lambda *a: 1,
                                  **denied)["status"] == "AUTHORIZATION_DENIED"
    assert not denied["es_client"].calls
    assert inspect_journal(directory)["dispatch_intents"] == 0

    nested = args(max_rounds=1)
    invoked = []

    def outer_assessor(*unused):
        if not invoked:
            invoked.append(run_trusted_nround(**nested).safe_audit())
        return True

    outer = args(assessor=outer_assessor)
    checks = []

    def approve(binding, supplied):
        assert binding["case_ordinal"] == 1 and binding["arm"] == "baseline"
        assert supplied["coordinator"] is outer["coordinator"]
        checks.append(True)
        return True

    caplog.clear()
    assert run_journaled_attempt(directory, 1, "baseline", authorize=approve, **outer) == {
        "status": "OBSERVATION_SAVED", "observation_saved": True, "attempt_state": "returned"}
    assert len(checks) == 2 and len(invoked) == 1
    assert len(nested["es_client"].calls) == 3
    assert len(outer["es_client"].calls) == 6
    saved = json.loads((directory / "result-001-baseline.json").read_text())["observation"]
    assert saved["resource"]["measurement"]["es_calls"] == 6
    assert len(saved["rounds"]) == 2
    assert saved["result"]["terminal_reason"] == "SUFFICIENT"
    assert "PRIVATE_" not in json.dumps(saved)
    # A fresh coordinator cannot dispatch a second attempt under the same marker.
    duplicate = args()
    with pytest.raises(FileExistsError):
        run_journaled_attempt(directory, 1, "baseline", authorize=lambda *a: True, **duplicate)
    assert not duplicate["es_client"].calls
    # A bounded returned result is saved as such, not sufficient.
    bounded = args(max_rounds=1)
    assert run_journaled_attempt(directory, 1, "candidate", authorize=lambda *a: True,
                                  **bounded)["attempt_state"] == "returned"
    # Denial immediately before dispatch leaves an unresolved intent.
    revocation = iter((True, False))
    revoked = args()
    assert run_journaled_attempt(directory, 2, "baseline",
                                  authorize=lambda *a: next(revocation), **revoked)["status"] == (
                                      "AUTHORIZATION_REVOKED")
    assert not revoked["es_client"].calls

    def fail(*a):
        raise RuntimeError("PRIVATE_PROVIDER_FAILURE")

    failed = args(assessor=fail)
    assert run_journaled_attempt(directory, 2, "candidate", authorize=lambda *a: True,
                                  **failed)["attempt_state"] == "raised"
    summary = inspect_journal(directory)
    assert summary["dispatch_intents"] == 4
    assert summary["saved_observations"] == 3
    assert summary["evaluation"]["state_transitions"]["sufficient"]["bounded_stop"] == 1
    assert summary["evaluation"]["state_transitions"]["unknown"]["raised"] == 1
    assert summary["evaluation"]["all_attempt_resources"]["es_sdk_attempts"]["observed_candidate_cases"] == 2
    assert not summary["same_snapshot_attested"] and not summary["production_authorized"]
    disabled = args()
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off")
    with pytest.raises(ValueError):
        run_journaled_attempt(directory, 3, "baseline", authorize=lambda *a: True, **disabled)
    assert not disabled["es_client"].calls
    assert inspect_journal(directory)["dispatch_intents"] == 4
    # Wrong-coordinator or disabled capture cannot silently fall back to IO.
    wrong_capture = DeepAttemptCapture(outer["coordinator"])
    with pytest.raises(ValueError):
        run_trusted_nround(**disabled, _observation_capture=wrong_capture)
    assert not disabled["es_client"].calls


def test_private_deep_batch_uses_actual_loop_balanced_order_and_fail_stop(monkeypatch, tmp_path):
    import hashlib
    import os
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        pytest.skip("private POSIX journal required")
    from agent.adaptive_retrieval import arc_deep_pair_batch as batch
    from agent.adaptive_retrieval.arc_deep_pair_journal import prepare_journal, inspect_journal

    for flag in ("MODE", "STRATEGY", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    for flag in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_DEEP", "BILINGUAL", "TIGHTEN", "RELAX"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")

    def digest(value):
        return hashlib.sha256(value.encode("ascii")).hexdigest()

    def journal(name):
        directory = tmp_path / name
        prepare_journal({
            "schema": "sraf_arc_deep_private_plan_v1",
            "snapshot_digest": digest("snapshot"),
            "common_config_digest": digest("common"),
            "baseline_policy_digest": digest("baseline"),
            "candidate_policy_digest": digest("candidate"),
            "cases": [{"case_ordinal": i, "case_digest": digest(str(i)),
                       "required_targets": 2} for i in (1, 2)],
        }, directory)
        return directory

    def args():
        c, scope, ev, _, _, _ = _setup()
        return dict(coordinator=c, constraints=scope, evaluator=ev,
                    authorized_indexes=("news_test",),
                    es_client=FakeES(_verified_page("A"), _verified_page("B")),
                    semantic_assessor=lambda *a: True,
                    attest_whole_query_scope=lambda *a: True,
                    query_for_snippet="甲軸乙軸丙軸")

    def all_args():
        return {(i, arm): args() for i in (1, 2) for arm in ("baseline", "candidate")}

    def no_calls(attempts):
        return all(not kw["es_client"].calls for kw in attempts.values())

    clock = [0.0]
    monkeypatch.setattr(batch, "monotonic", lambda: clock[0])
    directory = journal("complete")
    attempts = all_args()
    attempts[(1, "candidate")]["coordinator"]._planner.llm_call = lambda *a, **kw: json.dumps({
        "action": "stop", "reason_code": "NO_EXPECTED_GAIN",
        "optional_terms": [], "target_aspects": [],
    })
    order = []

    def approve(binding, supplied):
        key = binding["case_ordinal"], binding["arm"]
        assert supplied["coordinator"] is attempts[key]["coordinator"]
        order.append(key)
        return True

    report = batch.run_journaled_batch(directory, attempts=attempts, authorize=approve, deadline=100)
    assert report["status"] == "ALL_DECLARED_ATTEMPTS_RETURNED"
    assert order == [(1, "baseline")] * 2 + [(1, "candidate")] * 2 + [
        (2, "candidate")] * 2 + [(2, "baseline")] * 2
    summary = report["inspection"]
    assert summary["saved_observations"] == 4
    assert summary["evaluation"]["state_transitions"]["sufficient"]["bounded_stop"] == 1
    assert summary["evaluation"]["state_transitions"]["sufficient"]["sufficient"] == 1
    assert not report["same_snapshot_attested"] and not report["production_authorized"]
    assert "PRIVATE_" not in json.dumps(report)
    fresh = all_args()
    with pytest.raises(ValueError):
        batch.run_journaled_batch(directory, attempts=fresh, authorize=approve, deadline=100)
    assert no_calls(fresh)

    # Inventory, common inputs and reused mutable request objects fail before
    # any callback or ES dispatch (not merely after the first arm).
    for variant in ("missing", "query", "budget", "reuse", "bool_key"):
        invalid_dir = journal("invalid-" + variant)
        bad = all_args()
        if variant == "missing":
            bad.pop((2, "baseline"))
        elif variant == "query":
            bad[(2, "baseline")]["query_for_snippet"] = "other"
        elif variant == "budget":
            bad[(2, "baseline")]["coordinator"]._budget._max["es"] -= 1
        elif variant == "reuse":
            bad[(2, "baseline")] = bad[(1, "baseline")]
        else:
            bad[(True, "baseline")] = bad.pop((1, "baseline"))
        calls = []
        with pytest.raises(ValueError):
            batch.run_journaled_batch(invalid_dir, attempts=bad,
                                      authorize=lambda *a: calls.append(1), deadline=100)
        assert not calls and no_calls(bad)
        assert inspect_journal(invalid_dir)["dispatch_intents"] == 0

    revoked_dir = journal("revoked")
    revoked = all_args()
    grants = iter((True, False))
    report = batch.run_journaled_batch(revoked_dir, attempts=revoked,
                                      authorize=lambda *a: next(grants), deadline=100)
    assert report["status"] == "AUTHORIZATION_REVOKED"
    assert no_calls(revoked)
    assert report["inspection"]["intent_without_observation"] == 1
    assert report["inspection"]["no_recorded_intent"] == 3

    timed_dir = journal("deadline")
    timed = all_args()

    def expire(*a):
        clock[0] = 100
        return True

    report = batch.run_journaled_batch(timed_dir, attempts=timed,
                                      authorize=expire, deadline=100)
    assert report["status"] == "BATCH_ADMISSION_DEADLINE"
    assert no_calls(timed)
    assert report["inspection"]["dispatch_intents"] == 0
    clock[0] = 0.0

    failed_dir = journal("failed")
    failed = all_args()

    def fail(*a):
        raise RuntimeError("PRIVATE_PROVIDER_FAILURE")

    failed[(1, "candidate")]["semantic_assessor"] = fail
    report = batch.run_journaled_batch(failed_dir, attempts=failed,
                                      authorize=lambda *a: True, deadline=100)
    assert report["status"] == "STOPPED_RAISED"
    assert report["inspection"]["saved_observations"] == 2
    assert report["inspection"]["evaluation"]["state_transitions"]["sufficient"]["raised"] == 1
    assert not failed[(2, "baseline")]["es_client"].calls
    assert not failed[(2, "candidate")]["es_client"].calls
    assert report["inspection"]["no_recorded_intent"] == 2


def test_legacy_round_query_and_evidence_vocabulary_are_distinct_baseline(monkeypatch):
    """Characterize legacy mismatch; future cooperative pilot must have its own
    end-to-end test and must not change the default path to pass that test.
    Both wrappers call the real implementations; only ES pages/model are fixtures.
    """
    from agent.adaptive_retrieval import es_pit_adapter, trusted_execution_loop

    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    c, scope, ev, _, planner_calls, _ = _setup()
    query_inputs, evidence_inputs = [], []
    original_builder = es_pit_adapter.build_main_query_body
    original_grant = trusted_execution_loop.prepare_private_semantic_grant

    def capture_query(**kwargs):
        query_inputs.append((tuple(kwargs["core_terms"]),
                             tuple(kwargs["effective_terms"])))
        return original_builder(**kwargs)

    def capture_evidence(**kwargs):
        evidence_inputs.append((tuple(frozenset(g) for g in kwargs["term_groups"]),
                                tuple(kwargs["effective_terms"])))
        return original_grant(**kwargs)

    monkeypatch.setattr(es_pit_adapter, "build_main_query_body", capture_query)
    monkeypatch.setattr(trusted_execution_loop, "prepare_private_semantic_grant",
                        capture_evidence)
    es = FakeES(_verified_page("A"), _verified_page("B"))
    result = _run(c, scope, ev, es)

    initial = scope.original_core_terms
    proposed = "聯合國聲明"
    assert planner_calls == [1]
    assert len(es.searches) == len(result.rounds) == 2
    assert query_inputs == [(initial, initial), (initial, (*initial, proposed))]
    old_filter = (tuple(frozenset((t,)) for t in initial), initial)
    assert evidence_inputs == [old_filter, old_filter]
    assert c.history[1].search_terms == (proposed,)
    assert c.safe_progress()["termination"] == "SUFFICIENT"
    # This characterizes input divergence, not a causal loss/quality estimate.
    # The fixture's second page still contains the old vocabulary.


def test_admitted_lexical_snapshot_is_shared_by_pit_grant_and_replay(monkeypatch):
    """Observe the actual trusted path, not an isolated snapshot constructor."""
    from dataclasses import FrozenInstanceError
    from agent.adaptive_retrieval import es_pit_adapter, trusted_execution_loop

    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    c, scope, ev, _, planner_calls, _ = _setup()
    compiled, granted, replayed = [], [], []
    original_query = es_pit_adapter._query
    original_grant = trusted_execution_loop.prepare_private_semantic_grant
    original_complete = type(c).complete_round

    def capture_query(*args, **kwargs):
        strategy = kwargs["_lexical_strategy"]
        assert strategy.constraints is scope
        assert strategy is c._lexical_strategy
        assert strategy.optional_terms == kwargs["optional_terms"]
        with pytest.raises(FrozenInstanceError):
            strategy.round_number = 99
        if compiled:
            assert strategy is not compiled[0]
            with pytest.raises(ValueError, match="untrusted_round_lexical_strategy"):
                c._active_lexical_strategy(1, None)
        compiled.append(strategy)
        return original_query(*args, **kwargs)

    def capture_grant(**kwargs):
        strategy = compiled[-1]
        assert strategy is c._lexical_strategy
        assert tuple(frozenset(g) for g in kwargs["term_groups"]) == strategy.term_groups
        assert tuple(kwargs["effective_terms"]) == strategy.effective_terms
        granted.append(strategy)
        # Mutating compatibility views cannot modify the admitted strategy.
        c._groups[0].clear()
        c._effective.clear()
        return original_grant(**kwargs)

    def capture_complete(self, *args, **kwargs):
        strategy = kwargs["_expected_lexical_strategy"]
        assert strategy is granted[-1] is compiled[-1]
        replayed.append(strategy)
        return original_complete(self, *args, **kwargs)

    monkeypatch.setattr(es_pit_adapter, "_query", capture_query)
    monkeypatch.setattr(trusted_execution_loop, "prepare_private_semantic_grant", capture_grant)
    monkeypatch.setattr(type(c), "complete_round", capture_complete)
    result = _run(c, scope, ev, FakeES(_verified_page("A"), _verified_page("B")))
    assert len(result.rounds) == len(compiled) == len(granted) == len(replayed) == 2
    assert planner_calls == [1]
    assert compiled[0].round_number == 1 and compiled[1].round_number == 2
    assert compiled[0].optional_terms == ()
    assert compiled[1].optional_terms == ("聯合國聲明",)
    assert compiled[0].core_terms == compiled[1].core_terms == scope.original_core_terms
    assert c.safe_progress()["termination"] == "SUFFICIENT"
    assert "聯合國聲明" not in repr(compiled[1])


def test_canonical_replay_rejects_wrong_snapshot_before_evidence_commit(monkeypatch):
    from dataclasses import replace
    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    c, scope, ev, _, planner_calls, _ = _setup()
    original_complete = type(c).complete_round

    def replace_snapshot(self, *args, **kwargs):
        # Even an equal-by-value but different snapshot must not be accepted.
        kwargs["_expected_lexical_strategy"] = replace(kwargs["_expected_lexical_strategy"])
        return original_complete(self, *args, **kwargs)

    monkeypatch.setattr(type(c), "complete_round", replace_snapshot)
    with pytest.raises(TrustedNroundExecutionError):
        _run(c, scope, ev, FakeES(_verified_page("A")))
    assert c.history == ()
    assert planner_calls == []
    assert c.safe_progress()["termination"] == "EVIDENCE_VALIDATION_FAILED"


def _cooperative_page():
    doc = canonical_hit(2, "PRIVATE_DOC_NEW", inner=False)
    doc["sort"] = [5.0, 100, "NEW"]
    for i, snippet in enumerate(doc["_source"]["multidim_event_json"][0]["evidence_snippets"]):
        snippet["text"] = f"甲軸外交回應及聯合國聲明資訊第{i}筆"
    return _page([doc])


def test_cooperative_replacement_compiles_and_filters_on_actual_loop(monkeypatch):
    from agent.adaptive_retrieval import es_pit_adapter, trusted_execution_loop

    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    c, scope, ev, budget, planner_calls, _ = _setup(cooperative=True)
    query_inputs, filter_inputs, assessed = [], [], []
    original_query = es_pit_adapter.build_main_query_body
    original_grant = trusted_execution_loop.prepare_private_semantic_grant

    def capture_query(**kwargs):
        query_inputs.append((tuple(kwargs["core_terms"]), tuple(kwargs["effective_terms"])))
        return original_query(**kwargs)

    def capture_grant(**kwargs):
        filter_inputs.append((tuple(frozenset(g) for g in kwargs["term_groups"]),
                              tuple(kwargs["effective_terms"])))
        return original_grant(**kwargs)

    def assess(target, passage):
        assessed.append(passage.text)
        return passage.date_iso == D0 and "甲軸" in passage.text

    monkeypatch.setattr(es_pit_adapter, "build_main_query_body", capture_query)
    monkeypatch.setattr(trusted_execution_loop, "prepare_private_semantic_grant", capture_grant)
    es = FakeES(_verified_page("A"), _cooperative_page())
    result = _run(c, scope, ev, es, assessor=assess)
    first = scope.original_core_terms
    second_core = ("甲軸", "外交回應")
    combined = second_core + ("聯合國聲明",)
    assert query_inputs == [(first, first), (second_core, combined)]
    assert filter_inputs == [
        (tuple(frozenset((t,)) for t in first), first),
        ((frozenset(("甲軸",)), frozenset(("外交回應", "聯合國聲明"))), combined),
    ]
    assert c.history[1].search_terms == combined
    assert any("聯合國聲明" in text for text in assessed)
    assert c.history[1].known_sources == 2
    assert c.history[1].coverage_sufficient is True
    assert len(result.rounds) == 2 and planner_calls == [1]
    assert c.safe_progress()["termination"] == "SUFFICIENT"
    assert budget.snapshot().remaining_es_calls == 20
    # Actual hard date/entity filters must remain identical despite replacement.
    filters = [q["body"]["query"]["function_score"]["query"]["bool"]["filter"]
               for q in es.searches]
    assert filters[0] == filters[1]
    assert scope.original_core_terms == first and scope.required_entities == ("甲軸",)


@pytest.mark.parametrize("mutation", [
    lambda p: p.pop("replacement_term_groups"),
    lambda p: p.update(replacement_term_groups=[["甲軸"], ["外交回應"]]),
    lambda p: p.update(replacement_term_groups=[["甲軸", "甲軸"], ["外交回應", "聯合國聲明"]]),
    lambda p: p.update(replacement_core_terms=["2024年", "外交回應"]),
    lambda p: p.update(target_aspects=["not an admitted target"]),
    lambda p: p.update(required_entities=[]),
])
def test_invalid_cooperative_proposal_never_dispatches_second_round(monkeypatch, mutation):
    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    c, scope, ev, budget, calls, _ = _setup(cooperative=True, proposal_transform=mutation)
    es = FakeES(_verified_page("A"))
    result = _run(c, scope, ev, es)
    assert len(result.rounds) == len(es.searches) == len(c.history) == 1
    assert calls == [1] and budget.rounds_started == 1
    assert c.safe_progress()["termination"] == "PLANNER_FAILED_CLOSED"
    assert not c.safe_progress()["ready_for_external_report_generation"]


def test_cooperative_policy_revoked_after_pit_blocks_semantic_and_commit(monkeypatch):
    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    c, scope, ev, _, calls, _ = _setup(cooperative=True)
    es = FakeES(_verified_page("A"), _cooperative_page())
    assessed = []

    def attest(plan, fetched):
        if plan.round_number == 2:
            c._planner._cooperative_lexical_enabled = False
        return True

    with pytest.raises(TrustedNroundExecutionError):
        _run(c, scope, ev, es, attestor=attest,
             assessor=lambda target, passage: assessed.append(passage.text) or True)
    assert len(c.history) == 1 and calls == [1]
    assert all("聯合國聲明" not in text for text in assessed)
    assert not c.safe_progress()["ready_for_external_report_generation"]


def test_cooperative_removal_of_old_term_requires_no_invented_term(monkeypatch):
    from agent.adaptive_retrieval import es_pit_adapter, trusted_execution_loop
    monkeypatch.setenv("SRAF_ARC_MODE", "off")

    def remove_obsolete(p):
        p.update(replacement_core_terms=["甲軸"], optional_terms=["乙軸"],
                 replacement_term_groups=[["甲軸"], ["乙軸"]])

    c, scope, ev, budget, calls, _ = _setup(
        cooperative=True, proposal_transform=remove_obsolete)
    compiled, filtered, assessed = [], [], []
    query = es_pit_adapter.build_main_query_body
    grant = trusted_execution_loop.prepare_private_semantic_grant

    def capture_query(**kw):
        compiled.append(tuple(kw["effective_terms"]))
        return query(**kw)

    def capture_grant(**kw):
        filtered.append(tuple(frozenset(g) for g in kw["term_groups"]))
        return grant(**kw)

    monkeypatch.setattr(es_pit_adapter, "build_main_query_body", capture_query)
    monkeypatch.setattr(trusted_execution_loop, "prepare_private_semantic_grant", capture_grant)
    new = canonical_hit(2, "PRIVATE_DOC_WITHOUT_C", inner=False)
    new["sort"] = [5.0, 100, "new"]
    for i, snippet in enumerate(new["_source"]["multidim_event_json"][0]["evidence_snippets"]):
        snippet["text"] = f"甲軸乙軸外交回應第{i}筆"

    def assess(target, passage):
        assessed.append(passage.text)
        return True

    es = FakeES(_verified_page("A"), _page([new]))
    result = _run(c, scope, ev, es, assessor=assess)
    assert compiled == [scope.original_core_terms, ("甲軸", "乙軸")]
    assert filtered[-1] == (frozenset(("甲軸",)), frozenset(("乙軸",)))
    assert any("外交回應" in text and "丙軸" not in text for text in assessed)
    assert c.history[-1].coverage_sufficient
    assert c.history[-1].known_sources == 2
    assert len(result.rounds) == 2 and calls == [1]
    assert budget.snapshot().remaining_es_calls == 20
    assert len(c._executed_lexical) == 2
    assert all(e.record is record for e, record in zip(c._executed_lexical, c.history))


def test_cooperative_regrouping_allowed_but_reordered_duplicate_stops(monkeypatch):
    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    proposals = []

    def propose(p):
        proposals.append(1)
        p.update(replacement_core_terms=["甲軸"], optional_terms=["乙軸", "丙軸"])
        if len(proposals) == 1:
            p["replacement_term_groups"] = [["甲軸"], ["乙軸"], ["丙軸"]]
        elif len(proposals) == 2:
            p["replacement_term_groups"] = [["甲軸"], ["乙軸", "丙軸"]]
        else:
            p["optional_terms"] = ["丙軸", "乙軸"]
            p["replacement_term_groups"] = [["丙軸", "乙軸"], ["甲軸"]]

    c, scope, ev, budget, calls, _ = _setup(cooperative=True, proposal_transform=propose)
    es = FakeES(_verified_page("A"), _verified_page("B"), _verified_page("C"))
    # Keep the aspect unresolved while allowing canonical evidence to accrue.
    result = _run(c, scope, ev, es, assessor=lambda target, passage: target.kind == "entity")
    assert len(result.rounds) == len(es.searches) == len(c.history) == 3
    assert calls == [1, 1, 1] and budget.rounds_started == 3
    assert c.safe_progress()["termination"] == "NO_NEW_QUERY_PLAN"
    assert c._executed_lexical[1].core == c._executed_lexical[2].core
    assert c._executed_lexical[1].optional == c._executed_lexical[2].optional
    assert c._executed_lexical[1].groups != c._executed_lexical[2].groups
    # An ordinary novelty stop is a recoverable bounded stop, not a
    # validation failure or an assertion of complete semantic coverage.
    assert c.safe_progress()["ready_for_external_report_generation"] is True
    assert not c.history[-1].coverage_sufficient
    assert "外交回應" in c.history[-1].missing_aspects
    assert result.progress["termination"] == "NO_NEW_QUERY_PLAN"


def test_cooperative_novelty_rechecks_exact_ledger_and_repeated_strategy(monkeypatch):
    from dataclasses import replace
    from agent.adaptive_retrieval.planner import (
        PlannerDecision, _CooperativeLexical, bind_next_round_plan,
    )
    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    c, scope, ev, _, _, _ = _setup(cooperative=True)
    _run(c, scope, ev, FakeES(_verified_page("A"), _cooperative_page()))
    # A synthetic unresolved ledger entry is used only to exercise the binder.
    # Preserve the exact entry association in the history supplied to it.
    unresolved = replace(c.history[-1], coverage_sufficient=False,
                         missing_aspects=("外交回應",))
    history = (c.history[0], unresolved)
    executed = (c._executed_lexical[0],
                replace(c._executed_lexical[1], record=unresolved))
    e = executed[-1]
    decision = PlannerDecision("search", "COVERAGE_GAP", e.optional, ("外交回應",),
                               _cooperative_lexical=_CooperativeLexical(e.core, e.groups))
    with pytest.raises(ValueError, match="invalid_cooperative_history"):
        bind_next_round_plan(constraints=scope, history=history, decision=decision,
                             _cooperative_enabled=True, _executed_lexical=c._executed_lexical)
    with pytest.raises(ValueError, match="unchanged_next_round_query"):
        bind_next_round_plan(constraints=scope, history=history, decision=decision,
                             _cooperative_enabled=True, _executed_lexical=executed)


@pytest.mark.parametrize("scenario", ["helps", "hurts", "neutral"])
def test_initial_gap_strategy_matched_retrieval_counterexamples(monkeypatch, scenario):
    """Execute real bounded PIT/Builder/evaluator/planner on scripted transport.

    The query-sensitive fixture fixes the mapping before either arm runs.
    It is deliberately adversarial, not a real ES ranking or model benchmark.
    The initial advisory is synthetic, not a persisted ordinary report grant.
    Only this deterministic test callback uses the shared ranking policy;
    the production coordinator/planner prompt and selection remain unchanged.
    """
    from agent.adaptive_retrieval.initial_gap_priority import _rank_missing_positions
    from test_sraf_nround_coordinator import scope as make_scope

    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    constraints = make_scope()
    targets = ("甲軸", "後續影響")
    vocabulary = {targets[0]: "外交聲明", targets[1]: "合作措施"}
    # Fixed query-to-document mapping; neither planner callback sees this
    # mapping nor the semantic oracle or expected output.
    initial_doc = "A"
    good_doc = "B"
    routes = {
        "helps": {vocabulary[targets[0]]: initial_doc, vocabulary[targets[1]]: good_doc},
        "hurts": {vocabulary[targets[0]]: good_doc, vocabulary[targets[1]]: initial_doc},
        "neutral": {term: good_doc for term in vocabulary.values()},
    }[scenario]

    class QuerySensitiveES(FakeES):
        def search(self, **kwargs):
            self.calls.append(("search", kwargs))
            self.searches.append(kwargs)
            # Inspect the actual compiled query, not the planner output.
            serialized = json.dumps(kwargs["body"]["query"], ensure_ascii=False)
            matched = [term for term in routes if term in serialized]
            assert len(matched) <= 1
            if not matched:
                assert len(self.searches) == 1
                return _verified_page(initial_doc)
            return _verified_page(routes[matched[0]])

    def run(enabled):
        plans, semantic_calls = [], []
        # Both arms use precisely the same current deficits, vocabulary and
        # limits. Only the first replan can use the initial gap tie-breaker.
        def propose(prompt, *, system_prompt):
            payload = json.loads(prompt.split("\n", 1)[1])
            history = payload["prior_rounds"]
            last = history[-1]
            missing = tuple(last["missing_aspects"])
            assert missing == targets
            data = payload["arc_advisory_read_only"]["missing_aspect_deficits"]
            assert [d["missing_aspect_position"] for d in data] == list(range(len(missing)))
            current = tuple((d["additional_evidence_needed"],
                             d["additional_distinct_sources_needed"]) for d in data)
            assert current == ((0, 1), (0, 1))
            initial = {targets[1]: (2, 2)} if enabled and len(history) == 1 else {}
            baseline, candidate = _rank_missing_positions(missing, current, initial)
            order = candidate if enabled else baseline
            seen = {t for row in history for t in row["search_terms"]}
            selected = next(missing[i] for i in order if vocabulary[missing[i]] not in seen)
            plans.append(selected)
            return json.dumps({
                "action": "search", "reason_code": "COVERAGE_GAP",
                "optional_terms": [vocabulary[selected]], "target_aspects": [selected],
            }, ensure_ascii=False)

        def assess(target, passage):
            semantic_calls.append(1)
            # Independent synthetic truth: both documents' dated fixture
            # passages support both targets. No decision-derived label.
            return (target.label in targets and passage.date_iso == D0
                    and passage.text in ("甲軸乙軸丙軸資訊第0筆", "甲軸乙軸丙軸資訊第1筆"))

        budget = RequestAdmissionBudget(clock=lambda: 0.0, max_es_calls=24,
                                         max_rounds=4, max_planner_calls=3)
        c = AdaptiveRequestCoordinator(
            constraints=constraints,
            term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
            effective_terms=("甲軸", "乙軸", "丙軸"), budget=budget,
            planner=AdaptiveRetrievalPlanner(propose, max_rounds=4,
                                             _arc_deep_hint_enabled=True))
        evaluator = RequestWideCoverageEvaluator(
            constraints=constraints, target_aspects=(targets[1],),
            min_evidence_per_target=2, min_sources_per_target=2)
        es = QuerySensitiveES()
        result = _run(c, constraints, evaluator, es, assessor=assess, max_rounds=4)
        assert c.safe_progress()["termination"] == "SUFFICIENT"
        assert c.history[-1].coverage_sufficient and c.history[-1].request_wide
        assert not c.history[-1].missing_aspects
        assert c.history[-1].known_sources == 2
        assert len(result._report_rows) == 4
        assert len(result.rounds) == budget.rounds_started == len(es.searches)
        assert len(plans) == len(result.rounds) - 1
        metrics = {
            "rounds": len(result.rounds), "planner_callbacks": len(plans),
            "es_admissions": 24 - budget.snapshot().remaining_es_calls,
            "pit_closes": sum(k == "close" for k, _ in es.calls),
            "semantic_callbacks": len(semantic_calls),
            "canonical_rows": len(result._report_rows),
        }
        return metrics, plans, result._report_rows

    baseline, a_plans, a_rows = run(False)
    candidate, b_plans, b_rows = run(True)
    assert a_plans[0] == targets[0] and b_plans[0] == targets[1]
    assert a_rows == b_rows  # exact canonical report projection, not only counts
    expected = {"helps": (3, 2), "hurts": (2, 3), "neutral": (2, 2)}[scenario]
    assert (baseline["rounds"], candidate["rounds"]) == expected
    for metrics in (baseline, candidate):
        assert metrics["es_admissions"] == metrics["rounds"] * 2
        assert metrics["pit_closes"] == metrics["rounds"]
        assert metrics["planner_callbacks"] == metrics["rounds"] - 1
    print("SRAF_INITIAL_GAP_STRATEGY_PAIR=" + json.dumps({
        "scenario": scenario, "baseline": baseline, "candidate": candidate,
        "exact_report_projection_parity": True, "both_coverage_sufficient": True,
        "scope": "synthetic_query_sensitive_transport_controlled_planner",
        "actual_es": False, "actual_llm": False, "production_activation": False,
    }, sort_keys=True))
