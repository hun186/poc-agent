"""Offline contract tests for an independent (not yet dispatched) N-round planner."""
import json
from dataclasses import FrozenInstanceError

import pytest

from agent.adaptive_retrieval import (
    AdaptiveRetrievalPlanner, BudgetSnapshot, DateWindow,
    QueryConstraints, RoundEvidenceSummary, bind_next_round_plan, PlannerDecision,
)


def make_scope(*, locked=False):
    return QueryConstraints(
        question="請分析 2023 年 8 月 24 日古特雷斯在金磚峰會的發言與外交意義",
        event_date=DateWindow(
            "2023-08-24", "2023-08-24", "day", "explicit_user",
            "2023 年 8 月 24 日",
        ),
        analysis_date=DateWindow(),
        allowed_indexes=("news_test",),
        fixed_fields=(("category", "policy"),),
        required_entities=("古特雷斯", "金磚峰會"),
        original_core_terms=("古特雷斯", "金磚峰會"),
        keyword_policy="user_locked" if locked else "flexible",
    )


def round1(*, wide=True, sufficient=False, incomplete=False, new=2):
    return RoundEvidenceSummary(
        number=1, search_terms=("古特雷斯", "金磚峰會"),
        verified_evidence=2, newly_verified_evidence=new,
        known_sources=1, missing_aspects=("各國外交回應",),
        coverage_sufficient=sufficient, result_incomplete=incomplete,
        request_wide=wide,
    )


def budget(*, es=3, planner=2, remaining=1800, reserve=600):
    return BudgetSnapshot(es, planner, remaining, reserve)


def response(action="search", code="COVERAGE_GAP", terms=None, aspects=None, **extras):
    return json.dumps({
        "action": action, "reason_code": code,
        "optional_terms": terms if terms is not None else ["聯合國聲明", "外交回應"],
        "target_aspects": aspects if aspects is not None else ["各國回應"],
        **extras,
    }, ensure_ascii=False)


def test_llm_has_separate_strategy_prompt_and_only_bounded_round_feedback():
    calls = []

    def llm(prompt, *, system_prompt):
        calls.append((prompt, system_prompt))
        return response()

    planner = AdaptiveRetrievalPlanner(llm, max_rounds=6)
    result = planner.propose_next(
        constraints=make_scope(), history=(round1(),), budget=budget(),
    )
    assert result.should_search
    assert result.action == "search"
    assert result.optional_terms == ("聯合國聲明", "外交回應")
    assert result.target_aspects == ("各國回應",)
    assert len(calls) == 1
    prompt, system = calls[0]
    assert "第 2～N 輪" in system
    assert '"start":"2023-08-24"' in prompt
    assert '"precision":"day"' in prompt
    assert "各國外交回應" in prompt
    assert "news_test" not in prompt  # index remains server-owned
    assert "category" not in prompt   # field filters remain server-owned
    assert "source_id" not in prompt
    assert "event_ids" not in prompt
    assert "2023 年 8 月 24 日" in prompt


@pytest.mark.parametrize("mutated", [
    {"date_from": "2023-08-01"},
    {"date_to": "2023-08-30"},
    {"index_hint": "other_index"},
    {"es_query": {"match_all": {}}},
    {"required_entities": []},
    {"permissions": "all"},
])
def test_model_cannot_sneak_new_authority_or_date_fields(mutated):
    planner = AdaptiveRetrievalPlanner(
        lambda *_args, **_kwargs: response(**mutated)
    )
    decision = planner.propose_next(
        constraints=make_scope(), history=(round1(),), budget=budget(),
    )
    assert decision.action == "stop"
    assert decision.reason_code == "PLANNER_FAILED_CLOSED"


@pytest.mark.parametrize("terms", [
    ["2023-08-25"], ["2024年峰會"], [], ["金磚峰會", "古特雷斯"],
])
def test_rejects_date_like_noop_and_empty_new_plan(terms):
    decision = AdaptiveRetrievalPlanner(
        lambda *_args, **_kwargs: response(terms=terms),
    ).propose_next(constraints=make_scope(), history=(round1(),), budget=budget())
    assert not decision.should_search
    assert decision.reason_code in {"PLANNER_FAILED_CLOSED", "NO_NEW_QUERY_PLAN"}


def test_date_suspicion_only_requests_automatic_recheck_not_search():
    proposal = response(
        action="date_recheck", code="DATE_PARSE_SUSPECTED",
        terms=[], aspects=[],
    )
    result = AdaptiveRetrievalPlanner(
        lambda *_args, **_kwargs: proposal
    ).propose_next(constraints=make_scope(), history=(round1(),), budget=budget())
    assert result.action == "date_recheck"
    assert not result.should_search
    assert result.optional_terms == ()
    scope = make_scope()
    with pytest.raises(FrozenInstanceError):
        scope.event_date.start = "2023-08-01"
    with pytest.raises(FrozenInstanceError):
        scope.allowed_indexes = ("other_index",)


def test_locked_explicit_keyword_policy_prevents_replanning_without_llm():
    def forbidden(*args, **kwargs):
        raise AssertionError("LLM should not be called")

    result = AdaptiveRetrievalPlanner(forbidden).propose_next(
        constraints=make_scope(locked=True), history=(round1(),), budget=budget(),
    )
    assert result.reason_code == "USER_KEYWORDS_LOCKED"


@pytest.mark.parametrize("h,b,expected", [
    ((round1(wide=False),), budget(), "REQUEST_LEVEL_ASSESSMENT_REQUIRED"),
    ((round1(sufficient=True),), budget(), "SUFFICIENT"),
    ((round1(incomplete=True),), budget(), "SAME_PLAN_SEARCH_INCOMPLETE"),
    ((round1(),), budget(es=0), "RESOURCE_BUDGET_EXHAUSTED"),
    ((round1(),), budget(planner=0), "RESOURCE_BUDGET_EXHAUSTED"),
    ((round1(),), budget(remaining=600, reserve=600), "RESOURCE_BUDGET_EXHAUSTED"),
])
def test_guard_prevents_unnecessary_llm_and_es_cost(h, b, expected):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("No call allowed")
    decision = AdaptiveRetrievalPlanner(forbidden).propose_next(
        constraints=make_scope(), history=h, budget=b,
    )
    assert decision.reason_code == expected
    assert not decision.should_search


def test_round_three_and_four_replanning_uses_history_not_initial_extractor():
    seen = []
    def llm(prompt, *, system_prompt):
        seen.append(json.loads(prompt.split("\n", 1)[1]))
        return response(terms=["第三國外交立場"], aspects=["新外交影響"])
    rounds = (
        round1(),
        RoundEvidenceSummary(
            number=2, search_terms=("聯合國聲明", "外交回應"),
            verified_evidence=4, newly_verified_evidence=2,
            known_sources=3, missing_aspects=("第三國立場",),
            coverage_sufficient=False, result_incomplete=False,
            request_wide=True,
        ),
        RoundEvidenceSummary(
            number=3, search_terms=("聯合國", "各國外交回應"),
            verified_evidence=6, newly_verified_evidence=2,
            known_sources=4, missing_aspects=("特定國家回應",),
            coverage_sufficient=False, result_incomplete=False,
            request_wide=True,
        ),
    )
    proposal = AdaptiveRetrievalPlanner(llm, max_rounds=8).propose_next(
        constraints=make_scope(), history=rounds, budget=budget(),
    )
    assert proposal.should_search
    assert len(seen[0]["prior_rounds"]) == 3
    assert seen[0]["prior_rounds"][-1]["round"] == 3
    # LLM cannot override the frozen original question or date.
    assert seen[0]["hard_constraints_read_only"]["event_date"]["start"] == "2023-08-24"


def test_stagnation_or_maximum_round_count_stops_before_llm():
    def forbidden(*_args, **_kwargs):
        raise AssertionError("No call allowed")
    rounds = (
        round1(),
        RoundEvidenceSummary(2, ("聯合國",), 2, 0, 1, ("回應",), False, False, True),
        RoundEvidenceSummary(3, ("各國聲明",), 2, 0, 1, ("回應",), False, False, True),
    )
    result = AdaptiveRetrievalPlanner(forbidden).propose_next(
        constraints=make_scope(), history=rounds, budget=budget(),
    )
    assert result.reason_code == "DIMINISHING_RETURNS"
    result = AdaptiveRetrievalPlanner(forbidden, max_rounds=3).propose_next(
        constraints=make_scope(), history=rounds, budget=budget(),
    )
    assert result.reason_code == "ROUND_BUDGET_EXHAUSTED"


def test_invalid_history_fails_closed_without_retry_or_logging():
    history = (
        round1(),
        RoundEvidenceSummary(3, ("外交",), 2, 1, 1, (), False, False, True),
    )
    plan = AdaptiveRetrievalPlanner(lambda *_args, **_kwargs: "{}")
    assert plan.propose_next(
        constraints=make_scope(), history=history, budget=budget(),
    ).reason_code == "INCONSISTENT_ROUND_HISTORY"
    assert plan.propose_next(
        constraints=make_scope(), history=(), budget=budget(),
    ).reason_code == "REQUEST_LEVEL_ASSESSMENT_REQUIRED"


@pytest.mark.parametrize("raw", ["not json", "{}", "[]", "null", "x" * 4100])
def test_malformed_model_result_safe_stop(raw):
    result = AdaptiveRetrievalPlanner(lambda *_a, **_k: raw).propose_next(
        constraints=make_scope(), history=(round1(),), budget=budget(),
    )
    assert result.reason_code == "PLANNER_FAILED_CLOSED"


def test_model_and_input_failures_cannot_trigger_search_or_change_scope():
    scope = make_scope()
    before = scope

    def llm(*_args, **_kwargs):
        raise RuntimeError("PRIVATE API KEY and Evidence text")

    result = AdaptiveRetrievalPlanner(llm).propose_next(
        constraints=scope, history=(round1(),), budget=budget(),
    )
    assert result.action == "stop"
    assert result.reason_code == "PLANNER_FAILED_CLOSED"
    assert scope == before


@pytest.mark.parametrize("kwargs", [
    {"start": "2023-08-25", "end": "2023-08-24", "precision": "day", "source": "explicit_user", "source_text": "日期"},
    {"start": "2023-02-29", "end": "2023-02-29", "precision": "day", "source": "explicit_user", "source_text": "日期"},
    {"start": "2023-08-24", "end": "2023-08-24", "precision": "day", "source": "none"},
    {"start": "2023-08-24", "end": "2023-08-24", "precision": "none", "source": "explicit_user", "source_text": "日期"},
])
def test_invalid_date_contract_rejected(kwargs):
    with pytest.raises(ValueError):
        DateWindow(**kwargs)


def test_event_and_analysis_time_remain_distinct_facets():
    scope = QueryConstraints(
        question="分析 2023-08-24 峰會後三個月的外交影響",
        event_date=DateWindow("2023-08-24", "2023-08-24", "day", "explicit_user", "2023-08-24"),
        analysis_date=DateWindow("2023-08-25", "2023-11-24", "day", "trusted_context", "峰會後三個月"),
        allowed_indexes=("news_test",), required_entities=("峰會",),
    )
    prompts = []
    def llm(prompt, *, system_prompt):
        prompts.append(prompt)
        return response()
    decision = AdaptiveRetrievalPlanner(llm).propose_next(
        constraints=scope, history=(round1(),), budget=budget(),
    )
    assert decision.should_search
    assert '"start":"2023-08-25"' in prompts[0]
    assert '"end":"2023-11-24"' in prompts[0]


def test_bound_search_plan_reuses_frozen_dates_fields_indexes_and_entities():
    scope = make_scope()
    decision = AdaptiveRetrievalPlanner(
        lambda *_args, **_kwargs: response(),
    ).propose_next(constraints=scope, history=(round1(),), budget=budget())
    plan = bind_next_round_plan(
        constraints=scope, history=(round1(),), decision=decision,
    )
    assert plan.round_number == 2
    assert plan.constraints is scope
    assert plan.constraints.event_date.start == "2023-08-24"
    assert plan.constraints.allowed_indexes == ("news_test",)
    assert plan.constraints.fixed_fields == (("category", "policy"),)
    assert plan.constraints.required_entities == ("古特雷斯", "金磚峰會")
    assert plan.optional_terms == ("聯合國聲明", "外交回應")


def test_binding_rejects_manually_crafted_date_or_unsafe_plan():
    scope = make_scope()
    for crafted in (
        PlannerDecision("search", "COVERAGE_GAP", ("2024年",), ("外交",)),
        PlannerDecision("search", "COVERAGE_GAP", ("古特雷斯",), ("外交",)),
        PlannerDecision("search", "COVERAGE_GAP", (), ("外交",)),
        PlannerDecision("date_recheck", "DATE_PARSE_SUSPECTED"),
    ):
        with pytest.raises(ValueError):
            bind_next_round_plan(
                constraints=scope, history=(round1(),), decision=crafted,
            )
    with pytest.raises(ValueError):
        bind_next_round_plan(
            constraints=make_scope(locked=True), history=(round1(),),
            decision=PlannerDecision("search", "COVERAGE_GAP", ("聯合國",), ("外交",)),
        )
    with pytest.raises(ValueError):
        bind_next_round_plan(
            constraints=scope, history=(round1(incomplete=True),),
            decision=PlannerDecision("search", "COVERAGE_GAP", ("聯合國",), ("外交",)),
        )


def test_multiline_user_question_is_preserved_without_accepting_control_bytes():
    original = "請分析 2023 年 8 月 24 日古特雷斯的發言。\n並補充外交背景。"
    scope = QueryConstraints(
        question=original, event_date=DateWindow(),
        analysis_date=DateWindow(), allowed_indexes=("news_test",),
    )
    assert scope.question == original
    with pytest.raises(ValueError, match="invalid_adaptive_question"):
        QueryConstraints(
            question="unsafe\x00question", event_date=DateWindow(),
            analysis_date=DateWindow(), allowed_indexes=("news_test",),
        )


@pytest.mark.parametrize("case", ["valid", "wrong_round", "wrong_scope", "bad_enum", "bad_count", "wrong_reason", "disabled"])
def test_arc_deep_planner_hint_validates_exact_scope_and_fixed_data(monkeypatch, case):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepPlannerHint
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    scope, latest = make_scope(), round1()
    hint = DeepPlannerHint(scope, latest, "inspect_low_incremental_gain", 1, 2, 2, 1)
    if case == "wrong_round":
        hint = replace(hint, _record=replace(latest))
    elif case == "wrong_scope":
        hint = replace(hint, _constraints=make_scope())
    elif case == "bad_enum":
        hint = replace(hint, advice="PRIVATE_INJECTION")
    elif case == "bad_count":
        hint = replace(hint, candidate_sources=True)
    elif case == "wrong_reason":
        hint = replace(hint, advice="inspect_empty_candidate_scope")
    seen = []
    def llm(prompt, **kwargs):
        seen.append(json.loads(prompt.split("\n", 1)[1]))
        return response()
    planner = AdaptiveRetrievalPlanner(llm, _arc_deep_hint_enabled=case != "disabled")
    result = planner.propose_next(constraints=scope, history=(latest,),
                                  budget=budget(), _arc_hint=hint)
    assert result.should_search
    assert ("arc_advisory_read_only" in seen[0]) == (case == "valid")
    assert "PRIVATE_INJECTION" not in json.dumps(seen)


@pytest.mark.parametrize("bad", [
    ((0, 0),), ((21, 1),), ((1, 11),), ((True, 1),),
    ((1, 1), (1, 1)), [(1, 1)], ((1,),),
])
def test_arc_pilot_malformed_facet_deficits_abstain_without_extra_call(monkeypatch, bad):
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepPlannerHint
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    scope, latest = make_scope(), round1()
    hint = DeepPlannerHint(scope, latest, "inspect_low_incremental_gain", 1, 2, 2, 1,
                           missing_target_deficits=bad)
    calls = []
    def llm(prompt, **kwargs):
        calls.append(json.loads(prompt.split("\n", 1)[1]))
        return response()
    result = AdaptiveRetrievalPlanner(llm, _arc_deep_hint_enabled=True).propose_next(
        constraints=scope, history=(latest,), budget=budget(), _arc_hint=hint)
    assert result.should_search
    assert len(calls) == 1 and "arc_advisory_read_only" not in calls[0]



@pytest.mark.parametrize("deficits,relax,stalled,expected", [
    (((0, 1),), "shadow", False, "expand"),
    (((1, 0),), "shadow", False, "focus"),
    (((1, 1),), "shadow", False, "focus"),
    ((), "shadow", False, "focus"),
    (((0, 1),), "off", False, "focus"),
    (((0, 1),), "shadow", True, "focus"),
])
def test_arc_pressure_prioritizes_source_only_deficit_over_local_volume(
        monkeypatch, deficits, relax, stalled, expected):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_planner_hint import (
        DeepPlannerHint, DeepRoundFeedback, pressure_query_mode,
    )
    from agent.adaptive_retrieval.arc_deep_local_advisory import LocalPressureAdvisory
    for flag in ("MODE", "STRATEGY", "TIGHTEN", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    monkeypatch.setenv("SRAF_ARC_RELAX", relax)
    scope = make_scope()
    latest = replace(round1(), number=2, verified_evidence=50, known_sources=12)
    feedback = DeepRoundFeedback(scope, latest, "a6_expand", (2, 1, 0, 0, 0), 0) if stalled else None
    hint = DeepPlannerHint(
        scope, latest, "inspect_high_volume_coverage_gap", 24, 48, 2, 1,
        missing_target_deficits=deficits,
        pressure_advisory=LocalPressureAdvisory(
            high=(48,), retained=(("all_text_axes", 24, 12),)),
        feedback=feedback)
    assert pressure_query_mode(hint, scope, latest) == expected
    assert pressure_query_mode(hint, replace(scope), latest) == "none"
    prompts = []

    def llm(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        return response(terms=["外交聲明"], aspects=["各國外交回應"])

    planner = AdaptiveRetrievalPlanner(llm, _arc_deep_hint_enabled=True,
        _arc_deep_pressure_query_enabled=True, _arc_deep_feedback_enabled=True)
    decision = planner.propose_next(constraints=scope,
        history=(round1(), latest), budget=budget(), _arc_hint=hint)
    assert decision.should_search and decision._arc_pressure_query == expected
    assert len(prompts) == 1
    assert prompts[0]["arc_advisory_read_only"]["pressure_query_guidance"]["mode"] == expected
    bound = bind_next_round_plan(constraints=scope, history=(round1(), latest), decision=decision)
    assert bound.constraints is scope
    assert bound._arc_pressure_query == expected


@pytest.mark.parametrize("targets,case,expected", [
    (["各國外交回應"], "pilot", "expand"),
    (["其他影響"], "pilot", "focus"),
    (["各國外交回應", "其他影響"], "pilot", "focus"),
    (["未知面向"], "pilot", "none"),
    (["各國外交回應"], "revoked", "none"),
    (["各國外交回應"], "off", "focus"),
    (["各國外交回應"], "stalled", "focus"),
    (["各國外交回應"], "default", "none"),
])
def test_arc_mixed_deficits_bind_strategy_to_selected_facets(monkeypatch, targets, case, expected):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepPlannerHint, DeepRoundFeedback
    from agent.adaptive_retrieval.arc_deep_local_advisory import LocalPressureAdvisory
    for flag in ("MODE", "STRATEGY", "TIGHTEN", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    monkeypatch.setenv("SRAF_ARC_RELAX", "off" if case == "off" else "shadow")
    scope = make_scope()
    latest = replace(round1(), number=2, verified_evidence=50, known_sources=12,
                     missing_aspects=("各國外交回應", "其他影響"))
    feedback = DeepRoundFeedback(scope, latest, "a6_expand", (2, 1, 0, 0, 0), 0) if case == "stalled" else None
    hint = DeepPlannerHint(scope, latest, "inspect_high_volume_coverage_gap", 24, 48, 2, 1,
        missing_target_deficits=((0, 1), (2, 0)),
        pressure_advisory=LocalPressureAdvisory(
            high=(48,), retained=(("all_text_axes", 24, 12),)), feedback=feedback)
    prompts = []
    def llm(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        if case == "revoked":
            monkeypatch.setenv("SRAF_ARC_RELAX", "off")
        return response(terms=["外交聲明"], aspects=targets)
    planner = AdaptiveRetrievalPlanner(llm, _arc_deep_hint_enabled=True,
        _arc_deep_pressure_query_enabled=case != "default", _arc_deep_feedback_enabled=True)
    decision = planner.propose_next(constraints=scope,
        history=(round1(), latest), budget=budget(), _arc_hint=hint)
    assert decision.should_search and decision._arc_pressure_query == expected
    assert len(prompts) == 1
    guidance = prompts[0]["arc_advisory_read_only"].get("pressure_query_guidance", {})
    if case in ("pilot", "revoked"):
        assert guidance["source_only_alternative"]["missing_aspect_positions"] == [0]
        assert guidance["source_only_alternative"]["mode"] == "expand"
    else:
        assert "source_only_alternative" not in guidance
    bound = bind_next_round_plan(constraints=scope, history=(round1(), latest), decision=decision)
    assert bound.constraints is scope
    assert bound._arc_pressure_query == expected


def _mixed_facet_contract_fixture(monkeypatch):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepPlannerHint
    from agent.adaptive_retrieval.arc_deep_local_advisory import LocalPressureAdvisory
    for flag in ("MODE", "STRATEGY", "TIGHTEN", "RELAX"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    scope = make_scope()
    latest = replace(round1(), number=2, verified_evidence=50, known_sources=12,
                     missing_aspects=("各國外交回應", "其他影響"))
    hint = DeepPlannerHint(scope, latest, "inspect_high_volume_coverage_gap", 24, 48, 2, 1,
        missing_target_deficits=((0, 1), (2, 0)),
        pressure_advisory=LocalPressureAdvisory(
            high=(48,), retained=(("all_text_axes", 24, 12),)))
    return scope, (round1(), latest), hint


@pytest.mark.parametrize("case,raw_positions,expected", [
    ("pilot", [0, 1], (0, 1)),
    ("reverse", [1, 0], (1, 0)),
    ("legacy", None, ()),
    ("revoked", [0, 1], ()),
    ("default", [0, 1], None),
    ("wrong_length", [0], None),
    ("missing_target", [0, 0], None),
    ("out_of_range", [0, 2], None),
    ("negative", [0, -1], None),
    ("bool", [False, 1], None),
    ("string", ["0", 1], None),
    ("unknown_target", [0, 1], None),
])
def test_arc_mixed_facet_term_contract_is_bounded_and_opt_in(
        monkeypatch, case, raw_positions, expected):
    scope, history, hint = _mixed_facet_contract_fixture(monkeypatch)
    calls = []
    def llm(prompt, *, system_prompt):
        calls.append((json.loads(prompt.split("\n", 1)[1]), system_prompt))
        if case == "revoked":
            monkeypatch.setenv("SRAF_ARC_RELAX", "off")
        extras = {} if case == "legacy" else {"facet_term_positions": raw_positions}
        return response(terms=["外交聲明", "產業反應"],
            aspects=["各國外交回應", "未知面向" if case == "unknown_target" else "其他影響"],
            **extras)
    planner = AdaptiveRetrievalPlanner(llm, _arc_deep_hint_enabled=True,
        _arc_deep_pressure_query_enabled=True, _arc_deep_facet_terms_enabled=case != "default")
    decision = planner.propose_next(constraints=scope, history=history,
                                   budget=budget(), _arc_hint=hint)
    assert len(calls) == 1
    guidance = calls[0][0]["arc_advisory_read_only"]["pressure_query_guidance"]
    assert ("facet_term_contract" in guidance) == (case != "default")
    assert ("facet_term_positions" in calls[0][1]) == (case != "default")
    if expected is None:
        assert not decision.should_search and decision.reason_code == "PLANNER_FAILED_CLOSED"
    else:
        assert decision.should_search
        assert decision._arc_facet_term_positions == expected
        bound = bind_next_round_plan(constraints=scope, history=history, decision=decision)
        assert bound._arc_facet_term_positions == expected
        assert bound.constraints is scope and bound.optional_terms == ("外交聲明", "產業反應")
        assert bound._arc_pressure_query == "focus"


def test_arc_facet_terms_cannot_bypass_constructor_or_bound_plan_validation(monkeypatch):
    from dataclasses import replace
    scope, history, _ = _mixed_facet_contract_fixture(monkeypatch)
    with pytest.raises(ValueError, match="invalid_arc_facet_terms_pilot"):
        AdaptiveRetrievalPlanner(lambda *a, **k: "", _arc_deep_facet_terms_enabled=True)
    decision = PlannerDecision("search", "COVERAGE_GAP", ("外交聲明", "產業反應"),
        ("各國外交回應", "其他影響"), _arc_pressure_query="focus",
        _arc_facet_term_positions=(0, 1))
    for bad in ((0, 0), (0, True), (0, 2), [0, 1]):
        with pytest.raises(ValueError, match="invalid_facet_term_positions"):
            bind_next_round_plan(constraints=scope, history=history,
                                 decision=replace(decision, _arc_facet_term_positions=bad))
    with pytest.raises(ValueError, match="invalid_facet_term_positions"):
        bind_next_round_plan(constraints=scope, history=history,
                             decision=replace(decision, _arc_pressure_query="none"))


@pytest.mark.parametrize("case", ["pilot", "default", "metrics_off", "wrong_round",
    "wrong_scope", "bad_counts", "bad_deficits", "bad_cost", "duplicate_label"])
def test_arc_facet_marginal_feedback_only_valid_exact_missing_targets(monkeypatch, case):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepRoundFeedback
    scope, history, hint = _mixed_facet_contract_fixture(monkeypatch)
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off" if case == "metrics_off" else "shadow")
    latest = history[-1]
    rows = ((1, 0, 0, 0, 0, 1, 3, 0), (0, 0, 0, 0, 2, 0, 4, 0))
    feedback = DeepRoundFeedback(scope, latest, "a5_a6_mixed", (2, 1, 1, 0, 0), 0,
                                 missing_facet_outcomes=rows, shared_cost=(3, 1, 7, 20))
    if case == "wrong_round":
        feedback = replace(feedback, record=replace(latest))
    elif case == "wrong_scope":
        feedback = replace(feedback, constraints=replace(scope))
    elif case == "bad_counts":
        feedback = replace(feedback, missing_facet_outcomes=((True, *rows[0][1:]), rows[1]))
    elif case == "bad_deficits":
        feedback = replace(feedback, missing_facet_outcomes=(rows[1], rows[0]))
    elif case == "bad_cost":
        feedback = replace(feedback, shared_cost=(3, 1, 6, 20))
    elif case == "duplicate_label":
        latest = replace(latest, missing_aspects=("各國外交回應", "各國外交回應"))
        history = (history[0], latest)
        hint = replace(hint, _record=latest)
        feedback = replace(feedback, record=latest)
    hint = replace(hint, feedback=feedback)
    prompts = []
    def llm(prompt, *, system_prompt):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        return response(terms=["外交聲明"], aspects=["各國外交回應"])
    planner = AdaptiveRetrievalPlanner(llm, _arc_deep_hint_enabled=True,
        _arc_deep_feedback_enabled=True, _arc_deep_facet_feedback_enabled=case != "default")
    result = planner.propose_next(constraints=scope, history=history, budget=budget(), _arc_hint=hint)
    assert result.should_search and len(prompts) == 1
    advisory = prompts[0]["arc_advisory_read_only"]
    assert ("facet_marginal_feedback" in advisory) == (case == "pilot")
    if case == "pilot":
        data = advisory["facet_marginal_feedback"]
        assert [r["observed_signal"] for r in data["missing_aspects"]] == [
            "support_without_deficit_reduction", "no_observed_gain_change_approach"]
        assert data["shared_round_cost"]["semantic_callback_attempts"] == 7
        assert data["next_round_budget_read_only"]["remaining_es_calls"] == 3
        assert data["next_round_budget_read_only"]["retrieval_seconds_before_generation_reserve"] == 1200
    assert "news_test" not in json.dumps(prompts)


def test_arc_facet_feedback_requires_existing_feedback_opt_in():
    with pytest.raises(ValueError, match="invalid_arc_facet_feedback_pilot"):
        AdaptiveRetrievalPlanner(lambda *a, **k: "", _arc_deep_facet_feedback_enabled=True)


def _semantic_stall_fixture(monkeypatch, *, reduction=1, trailing=2):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepPlannerHint, DeepRoundFeedback
    for flag in ("MODE", "STRATEGY", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    scope = make_scope()
    history = (round1(),) + tuple(replace(round1(new=0), number=i,
        search_terms=("延伸" + str(i),)) for i in range(2, trailing + 2))
    latest = history[-1]
    feedback = DeepRoundFeedback(scope, latest, "baseline", (0, 0, 0, 0, 0), reduction,
        missing_facet_outcomes=((1 if reduction else 0, 0, 1 if reduction else 0,
                                0, 1, 1, 2, 0),), shared_cost=(3, 1, 2, 20))
    hint = DeepPlannerHint(scope, latest, "inspect_repeated_evidence", 1, 2, 2, 1,
                          missing_target_deficits=((1, 1),), feedback=feedback)
    return scope, history, hint


@pytest.mark.parametrize("case", ["pilot", "default", "no_gain", "unknown", "stale",
    "metrics_off", "one_es_slot", "third_zero", "revoked", "stop_reply"])
def test_arc_semantic_stall_rescue_is_bounded_and_uses_verified_progress(monkeypatch, case):
    from dataclasses import replace
    scope, history, hint = _semantic_stall_fixture(monkeypatch,
        reduction=0 if case == "no_gain" else 1, trailing=3 if case == "third_zero" else 2)
    if case == "unknown":
        hint = replace(hint, feedback=replace(hint.feedback, deficit_reduction=None))
    elif case == "stale":
        hint = replace(hint, feedback=replace(hint.feedback, record=replace(history[-1])))
    elif case == "metrics_off":
        monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off")
    calls = []
    def llm(prompt, *, system_prompt):
        calls.append(json.loads(prompt.split("\n", 1)[1]))
        if case == "revoked":
            monkeypatch.setenv("SRAF_ARC_STRATEGY", "off")
        if case == "stop_reply":
            return response(action="stop", code="NO_EXPECTED_GAIN", terms=[], aspects=[])
        return response(terms=["不同補查詞"], aspects=["各國外交回應"])
    planner = AdaptiveRetrievalPlanner(llm, _arc_deep_hint_enabled=True,
        _arc_deep_feedback_enabled=True, _arc_deep_facet_feedback_enabled=True,
        _arc_deep_semantic_stop_enabled=case != "default")
    decision = planner.propose_next(constraints=scope, history=history,
        budget=budget(es=1 if case == "one_es_slot" else 3), _arc_hint=hint)
    should_call = case in ("pilot", "revoked", "stop_reply")
    assert len(calls) == int(should_call)
    assert decision.should_search == (case == "pilot")
    if should_call:
        assert "facet_marginal_feedback" in calls[0]["arc_advisory_read_only"]
    if case != "pilot":
        assert decision.reason_code == ("NO_EXPECTED_GAIN" if case == "stop_reply"
                                        else "DIMINISHING_RETURNS")


def test_arc_semantic_stop_requires_explicit_facet_feedback():
    with pytest.raises(ValueError, match="invalid_arc_semantic_stop_pilot"):
        AdaptiveRetrievalPlanner(lambda *a, **k: "", _arc_deep_semantic_stop_enabled=True)


@pytest.mark.parametrize("case", ["fresh", "reuse_only", "mixed_modes", "unknown", "revoked"])
def test_batch_history_and_stagnation_require_fresh_same_mode_observations(monkeypatch, case):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_planner_hint import (
        DeepBatchRoundCost, DeepRoundFeedback, DeepPlannerHint,
        verified_semantic_stagnation, strategy_history_payload)
    for flag in ("MODE", "STRATEGY", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    scope = make_scope()
    history = tuple(replace(round1(), number=i, verified_evidence=2*i, known_sources=i)
                    for i in range(1, 4))
    def build(record, *, scalar=False, reused=False):
        if scalar:
            feedback = DeepRoundFeedback(scope, record, "baseline", (2, 1, 0, 0, 0), 0,
                missing_facet_outcomes=((0, 0, 0, 0, 2, 2, 2, 0),),
                shared_cost=(3, 1, 2, 10))
        else:
            cost = DeepBatchRoundCost(2, 0 if reused else 1, 0 if reused else 1,
                0 if reused else 500, 0 if reused else 100, 10,
                (0 if reused else 2,), (2 if reused else 0,))
            feedback = DeepRoundFeedback(scope, record, "baseline", (2, 1, 0, 0, 0), 0,
                batch_cost=cost, batch_missing_facets=((0, 0, 0, 0, 2, 2,
                    0 if reused else 2, 2 if reused else 0),),
                batch_shared_cost=(3, 1, 10, 5))
        return DeepPlannerHint(scope, record, "inspect_semantic_support_gap", 1, 2, 0, 0,
            missing_target_deficits=((2, 2),), feedback=feedback)
    previous = build(history[1], scalar=case == "mixed_modes")
    current = build(history[2], reused=case == "reuse_only")
    if case == "unknown":
        current = replace(current, feedback=None)
    if case == "revoked":
        monkeypatch.setenv("SRAF_ARC_STRATEGY", "off")
    current = replace(current, prior_strategy_hints=(previous,))
    assert verified_semantic_stagnation(scope, history, previous, current) is (case == "fresh")
    memory = strategy_history_payload(scope, history, current)
    assert (memory is not None) is (case == "fresh")
    if memory:
        assert [row["assessment_mode"] for row in memory["rounds"]] == ["batch", "batch"]
        assert all(row["shared_round_cost"]["batch_callback_attempts"] == 1 for row in memory["rounds"])


@pytest.mark.parametrize("case", ["dominates", "more_bytes", "unknown_bytes", "mixed_modes", "no_fresh"])
def test_batch_pressure_comparison_uses_shared_calls_and_payload_not_logical_checks(monkeypatch, case):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_local_advisory import LocalPressureAdvisory
    from agent.adaptive_retrieval.arc_deep_planner_hint import (
        DeepBatchRoundCost, DeepRoundFeedback, DeepPlannerHint, history_pressure_cost_comparison)
    for flag in ("MODE", "STRATEGY", "DEEP_RESOURCE_METRICS", "TIGHTEN", "RELAX"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    scope = make_scope()
    history = tuple(replace(round1(), number=i, verified_evidence=100*i,
                    newly_verified_evidence=40, known_sources=40*i) for i in range(1, 4))
    def hint(record, mode, gap, calls, input_bytes, output_bytes, scalar=False, reuse=False):
        if scalar:
            feedback = DeepRoundFeedback(scope, record, mode, (40, 20, 1, 1, 0), 2,
                missing_facet_outcomes=((1, 1, 1, 1, *gap, 40, 0),), shared_cost=(3, 1, 40, 10))
        else:
            cost = DeepBatchRoundCost(40, calls, calls, input_bytes, output_bytes, 10,
                (0 if reuse else 40, 40), (40 if reuse else 0, 0))
            feedback = DeepRoundFeedback(scope, record, mode, (40, 20, 1, 1, 0), 2,
                batch_cost=cost, batch_missing_facets=((1, 1, 1, 1, *gap,
                    0 if reuse else 40, 40 if reuse else 0),), batch_shared_cost=(3, 1, 10, 5))
        return DeepPlannerHint(scope, record, "inspect_high_volume_coverage_gap",
            20, 40, 5, 5, missing_target_deficits=(gap,),
            pressure_advisory=LocalPressureAdvisory(high=(40,),
                retained=(("all_text_axes", 20, 8),)), feedback=feedback)
    previous = hint(history[1], "a5_focus", (3, 2), 2, 2000, 500, scalar=case == "mixed_modes")
    current = hint(history[2], "a6_expand", (2, 1), 1,
        3000 if case == "more_bytes" else 1000,
        None if case == "unknown_bytes" else 250, reuse=case == "no_fresh")
    current = replace(current, prior_strategy_hints=(previous,))
    result = history_pressure_cost_comparison(scope, history, current)
    assert (result is not None) is (case == "dominates")
    if result:
        assert result["preferred_strategy"] == "a6_expand"
        assert [row["shared_round_cost"]["batch_callback_attempts"] for row in result["rounds"]] == [2, 1]


@pytest.mark.parametrize("case,expected", [
    ("empty", "discover_alternative_vocabulary"),
    ("empty_disabled", None),
    ("source_only", "broaden_source_discovery"),
    ("focus", "focus_missing_support"),
    ("no_scope", None),
    ("wrong_receipt", None),
    ("dropped_advisory", None),
])
def test_cooperative_coverage_guidance_uses_exact_attested_gap(monkeypatch, case, expected):
    from dataclasses import replace
    from agent.adaptive_retrieval.planner import _cooperative_coverage_guidance
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepPlannerHint
    from agent.adaptive_retrieval.arc_deep_local_advisory import LocalPressureAdvisory
    for flag in ("MODE", "STRATEGY", "TIGHTEN", "RELAX", "BILINGUAL"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    scope = make_scope()
    if case.startswith("empty"):
        latest = replace(round1(), verified_evidence=0, newly_verified_evidence=0, known_sources=0)
        hint = DeepPlannerHint(scope, latest, "inspect_empty_candidate_scope", 0, 0, 0, 0)
        if case == "empty_disabled":
            monkeypatch.setenv("SRAF_ARC_BILINGUAL", "off")
    else:
        latest = replace(round1(), verified_evidence=50, known_sources=12)
        hint = DeepPlannerHint(scope, latest, "inspect_high_volume_coverage_gap", 24, 48, 2, 1,
                              missing_target_deficits=((1, 1),) if case == "focus" else ((0, 1),),
                              pressure_advisory=LocalPressureAdvisory(
                                  high=(48,), retained=(("all_text_axes", 24, 12),)))
    advisory = hint.payload_for(scope, latest)
    assert advisory is not None
    if case == "no_scope":
        monkeypatch.setenv("SRAF_ARC_STRATEGY", "off")
    elif case == "wrong_receipt":
        advisory = dict(advisory, candidate_sources=99)
    elif case == "dropped_advisory":
        advisory = None
    result = _cooperative_coverage_guidance(hint, scope, latest, advisory)
    assert (result["goal"] if result else None) == expected
    if case == "source_only":
        assert result["source_only_missing_aspect_positions"] == [0]
    assert _cooperative_coverage_guidance(hint, replace(scope), latest, advisory) is None
    if result:
        assert set(result) <= {"goal", "instruction", "source_only_missing_aspect_positions"}
