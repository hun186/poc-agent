"""Offline strategy admission: no ES, API, LLM provider or report side effects."""
from __future__ import annotations

import json
import pytest

from agent.adaptive_retrieval import AdaptiveRetrievalPlanner
from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
from agent.adaptive_retrieval.next_round_gate import propose_budgeted_next_round
from test_sraf_adaptive_planner_contract import (
    make_scope, round1, response,
)
from agent.adaptive_retrieval.contracts import RoundEvidenceSummary


def _budget(now=None, **opts):
    time = [100.0] if now is None else now
    return RequestAdmissionBudget(clock=lambda: time[0], **opts), time


def _run(planner, budget, *, scope=None, history=None):
    return propose_budgeted_next_round(
        constraints=make_scope() if scope is None else scope,
        history=(round1(),) if history is None else history,
        budget=budget, planner=planner,
    )


def test_single_planner_slot_is_charged_before_model_and_bound_plan_is_safe():
    b, _ = _budget(max_rounds=2, max_es_calls=2, max_planner_calls=1)
    assert b.admit("round")
    assert b.admit("es")  # Initial ES call must be admitted separately.
    calls = []
    def llm(prompt, *, system_prompt):
        # This runs *after* the gate has spent the last planner admission.
        calls.append(b.snapshot().remaining_planner_calls)
        return response(terms=["聯合國聲明"], aspects=["外交分析"])
    gate = _run(AdaptiveRetrievalPlanner(llm), b)
    assert gate.approved and gate.reason == "ADMITTED"
    assert gate.round_number == 2
    assert gate.plan.constraints == make_scope()
    assert gate.plan.constraints.allowed_indexes == ("news_test",)
    assert gate.plan.constraints.event_date.start == "2023-08-24"
    assert gate.plan.optional_terms == ("聯合國聲明",)
    assert calls == [0]
    assert b.rounds_started == 2
    # This function does not call ES; adapter still must pay for each ES call.
    assert b.snapshot().remaining_es_calls == 1
    assert b.admit("es")
    assert not b.admit("es")
    assert gate.safe_audit() == {
        "schema": "sraf_nround_plan_admission_v1",
        "approved": True, "reason": "ADMITTED", "round": 2,
        "scope": "strategy_only_no_es_execution_authorized",
    }
    metrics = json.dumps(gate.safe_audit())
    for secret in ("2023-08-24", "古特雷斯", "聯合國聲明", "news_test"):
        assert secret not in metrics


def test_stale_same_history_never_spends_second_planner_or_new_round():
    b, _ = _budget(max_planner_calls=3, max_rounds=4)
    assert b.admit("round")
    times = []
    plan = AdaptiveRetrievalPlanner(
        lambda *_a, **_k: (times.append("called"), response())[1],
    )
    first = _run(plan, b)
    assert first.approved
    second = _run(plan, b)
    assert not second.approved
    assert second.reason == "STALE_ROUND_HISTORY"
    assert times == ["called"]
    assert b.rounds_started == 2
    assert b.snapshot().remaining_planner_calls == 2


@pytest.mark.parametrize("history,locked,reason", [
    ((round1(wide=False),), False, "REQUEST_LEVEL_ASSESSMENT_REQUIRED"),
    ((round1(incomplete=True),), False, "SAME_PLAN_SEARCH_INCOMPLETE"),
    ((round1(sufficient=True),), False, "SUFFICIENT"),
    ((round1(),), True, "USER_KEYWORDS_LOCKED"),
])
def test_guard_refuses_noop_without_llm_or_spending_planner(
        history, locked, reason):
    b, _ = _budget()
    assert b.admit("round")
    no_llm = AdaptiveRetrievalPlanner(
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError(
            "the guard should not invoke LLM"
        )),
    )
    outcome = _run(
        no_llm, b, scope=make_scope(locked=locked), history=history,
    )
    assert not outcome.approved
    assert outcome.reason == reason
    assert b.snapshot().remaining_planner_calls == 6
    assert b.rounds_started == 1


def test_30_minute_cutoff_and_generation_reserve_stop_new_planner_calls():
    now = [0.0]
    b, _ = _budget(now)
    assert b.admit("round")
    now[0] = 1800.0  # 2400 total - 600 generation reserve
    no_llm = AdaptiveRetrievalPlanner(
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError),
    )
    gate = _run(no_llm, b)
    assert gate.reason == "RESOURCE_BUDGET_EXHAUSTED"
    assert b.snapshot().remaining_planner_calls == 0
    assert b.rounds_started == 1


def test_elapsed_during_planner_cannot_admit_new_round_or_es():
    now = [100.0]
    b, _ = _budget(now, max_rounds=4, max_es_calls=2, max_planner_calls=1)
    assert b.admit("round")
    def llm(*_a, **_k):
        now[0] = 1900.0  # At the retrieval cutoff.
        return response()
    gate = _run(AdaptiveRetrievalPlanner(llm), b)
    assert not gate.approved
    assert gate.reason == "LATE_BUDGET_EXHAUSTED"
    assert b.rounds_started == 1
    assert not b.admit("es")


def test_invalid_model_date_index_and_extras_cannot_issue_a_plan():
    b, _ = _budget(max_planner_calls=2)
    assert b.admit("round")
    bad = AdaptiveRetrievalPlanner(
        lambda *_a, **_k: response(es_query={"match_all": {}},
                                   date_to="2025-01-01"),
    )
    gate = _run(bad, b)
    assert not gate.approved
    assert gate.reason == "PLANNER_FAILED_CLOSED"
    assert b.rounds_started == 1
    assert b.snapshot().remaining_planner_calls == 1


@pytest.mark.parametrize("reply,expected", [
    (response(action="date_recheck", code="DATE_PARSE_SUSPECTED",
              terms=[], aspects=[]), "DATE_PARSE_SUSPECTED"),
    (response(action="stop", code="NO_EXPECTED_GAIN",
              terms=[], aspects=[]), "NO_EXPECTED_GAIN"),
    (response(terms=["古特雷斯", "金磚峰會"]), "NO_NEW_QUERY_PLAN"),
])
def test_no_new_search_on_stop_date_recheck_or_repeated_terms(reply, expected):
    b, _ = _budget(max_planner_calls=2)
    assert b.admit("round")
    gate = _run(AdaptiveRetrievalPlanner(lambda *_a, **_k: reply), b)
    assert not gate.approved and gate.reason == expected
    assert b.rounds_started == 1


def test_locked_keyword_policy_or_history_without_first_admission_fails():
    b, _ = _budget()
    no_llm = AdaptiveRetrievalPlanner(lambda *_a, **_k: response())
    result = _run(no_llm, b)
    assert result.reason == "STALE_ROUND_HISTORY"
    assert b.snapshot().remaining_es_calls == 0
    assert b.rounds_started == 0


def test_diminishing_returns_stops_before_model_and_reserve():
    b, _ = _budget(max_rounds=8)
    for _ in range(3):
        assert b.admit("round")
    history = (
        round1(),
        RoundEvidenceSummary(2, ("延伸1",), 2, 0, 1, ("未覆蓋",),
                             False, False, True),
        RoundEvidenceSummary(3, ("延伸2",), 2, 0, 1, ("未覆蓋",),
                             False, False, True),
    )
    gate = _run(AdaptiveRetrievalPlanner(
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError)
    ), b, history=history)
    assert gate.reason == "DIMINISHING_RETURNS"
    assert b.snapshot().remaining_planner_calls == 6


def test_concurrent_budget_gate_does_not_overspend_limited_slots():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Lock
    b, _ = _budget(max_rounds=3, max_planner_calls=3)
    assert b.admit("round")
    lock = Lock()
    llm_calls = []
    def llm(*_a, **_k):
        with lock:
            llm_calls.append("call")
        return response()
    planner = AdaptiveRetrievalPlanner(llm)
    with ThreadPoolExecutor(max_workers=10) as pool:
        outcomes = list(pool.map(lambda _: _run(planner, b), range(10)))
    assert sum(x.approved for x in outcomes) == 1
    assert len(llm_calls) == 1
    assert b.rounds_started == 2
    assert b.snapshot().remaining_planner_calls == 2



def test_exhausted_request_round_cap_refuses_planner_before_llm():
    b, _ = _budget(max_rounds=1, max_planner_calls=3, max_es_calls=3)
    assert b.admit("round")
    planner = AdaptiveRetrievalPlanner(
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError("must not pay LLM when no next round can start")
        ),
    )
    gate = _run(planner, b)
    assert not gate.approved
    assert gate.reason == "RESOURCE_BUDGET_EXHAUSTED"
    assert b.snapshot().remaining_planner_calls == 3
    assert b.rounds_started == 1


def test_round_32_terminal_audit_is_bounded_and_does_not_throw():
    b, _ = _budget(max_rounds=32, max_planner_calls=3)
    for _ in range(32):
        assert b.admit("round")
    history = tuple(RoundEvidenceSummary(
        number=i, search_terms=("必要詞",), verified_evidence=1,
        newly_verified_evidence=1 if i == 1 else 0, known_sources=1,
        missing_aspects=("仍不足",), coverage_sufficient=False,
        result_incomplete=False, request_wide=True,
    ) for i in range(1, 33))
    planner = AdaptiveRetrievalPlanner(
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError("max rounds prevents planner call")
        ), max_rounds=32,
    )
    gate = _run(planner, b, history=history)
    assert not gate.approved
    assert gate.reason == "ROUND_BUDGET_EXHAUSTED"
    assert gate.safe_audit()["round"] == 32


def test_strategy_claim_is_nonrefundable_after_failed_llm():
    b, _ = _budget(max_rounds=4, max_planner_calls=3)
    assert b.admit("round")
    calls = []
    def failed_llm(*_a, **_k):
        calls.append(1)
        raise RuntimeError("private provider exception, never log")
    planner = AdaptiveRetrievalPlanner(failed_llm)
    first = _run(planner, b)
    second = _run(planner, b)
    assert first.reason == "PLANNER_FAILED_CLOSED"
    assert second.reason == "RESOURCE_BUDGET_EXHAUSTED"
    assert calls == [1]
    assert b.snapshot().remaining_planner_calls == 2


@pytest.mark.parametrize("case,targets,expected", [
    ("pilot", ["各國外交回應"], "expand"),
    ("pilot", ["其他影響"], "focus"),
    ("pilot", ["各國外交回應", "其他影響"], "focus"),
    ("revoked", ["各國外交回應"], "none"),
    ("stalled", ["各國外交回應"], "focus"),
    ("feedback_off", ["各國外交回應"], "expand"),
    ("default", ["各國外交回應"], "none"),
    ("unknown", ["未知面向"], "none"),
])
def test_mixed_facet_alternative_survives_actual_budget_gate(monkeypatch, case, targets, expected):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepPlannerHint, DeepRoundFeedback
    from agent.adaptive_retrieval.arc_deep_local_advisory import LocalPressureAdvisory
    for flag in ("MODE", "STRATEGY", "TIGHTEN", "RELAX", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    scope = make_scope()
    latest = replace(round1(), number=2, verified_evidence=50, known_sources=12,
                     missing_aspects=("各國外交回應", "其他影響"))
    feedback = DeepRoundFeedback(scope, latest, "a6_expand", (2, 1, 0, 0, 0), 0) if case in ("stalled", "feedback_off") else None
    hint = DeepPlannerHint(scope, latest, "inspect_high_volume_coverage_gap", 24, 48, 2, 1,
        missing_target_deficits=((0, 1), (2, 0)),
        pressure_advisory=LocalPressureAdvisory(
            high=(48,), retained=(("all_text_axes", 24, 12),)), feedback=feedback)
    b, _ = _budget(max_rounds=4, max_planner_calls=2)
    assert b.admit("round") and b.admit("round")
    calls = []
    def llm(*args, **kwargs):
        calls.append(1)
        if case == "revoked":
            monkeypatch.setenv("SRAF_ARC_RELAX", "off")
        return response(terms=["外交聲明"], aspects=targets)
    planner = AdaptiveRetrievalPlanner(llm, _arc_deep_hint_enabled=True,
        _arc_deep_pressure_query_enabled=case != "default",
        _arc_deep_feedback_enabled=case != "feedback_off")
    gate = propose_budgeted_next_round(constraints=scope,
        history=(round1(), latest), budget=b, planner=planner, _arc_hint=hint)
    assert gate.approved and gate.plan._arc_pressure_query == expected
    assert gate.plan.constraints is scope
    assert calls == [1] and b.rounds_started == 3
    assert b.snapshot().remaining_planner_calls == 1


@pytest.mark.parametrize("revoked", [False, True])
def test_arc_mixed_facet_term_mapping_crosses_budget_gate_once(monkeypatch, revoked):
    from test_sraf_adaptive_planner_contract import _mixed_facet_contract_fixture
    scope, history, hint = _mixed_facet_contract_fixture(monkeypatch)
    b, _ = _budget(max_rounds=4, max_planner_calls=2)
    assert b.admit("round") and b.admit("round")
    calls = []
    def llm(*args, **kwargs):
        calls.append(1)
        if revoked:
            monkeypatch.setenv("SRAF_ARC_RELAX", "off")
        return response(terms=["外交聲明", "產業反應"],
            aspects=["各國外交回應", "其他影響"], facet_term_positions=[0, 1])
    planner = AdaptiveRetrievalPlanner(llm, _arc_deep_hint_enabled=True,
        _arc_deep_pressure_query_enabled=True, _arc_deep_facet_terms_enabled=True)
    result = propose_budgeted_next_round(constraints=scope, history=history,
        budget=b, planner=planner, _arc_hint=hint)
    assert result.approved and result.plan.constraints is scope
    assert result.plan._arc_facet_term_positions == (() if revoked else (0, 1))
    assert result.plan._arc_mixed_expand_positions == (() if revoked else (0,))
    assert result.plan._arc_pressure_query == "focus"
    assert calls == [1] and b.rounds_started == 3
    assert b.snapshot().remaining_planner_calls == 1
    assert "facet_term_positions" not in json.dumps(result.safe_audit())


@pytest.mark.parametrize("case", ["pilot", "default", "no_gain", "one_slot",
                                  "revoked", "late_es", "last_planner_slot"])
def test_arc_semantic_stall_rescue_gate_charges_only_one_existing_slot(monkeypatch, case):
    from test_sraf_adaptive_planner_contract import _semantic_stall_fixture
    scope, history, hint = _semantic_stall_fixture(monkeypatch,
        reduction=0 if case == "no_gain" else 1)
    b, _ = _budget(max_rounds=4, max_planner_calls=1 if case == "last_planner_slot" else 2,
                   max_es_calls=1 if case == "one_slot" else 2)
    for _ in history:
        assert b.admit("round")
    calls = []
    def llm(*args, **kwargs):
        calls.append(1)
        if case == "revoked":
            monkeypatch.setenv("SRAF_ARC_STRATEGY", "off")
        if case == "late_es":
            assert b.admit("es")
        return response(terms=["不同補查詞"], aspects=["各國外交回應"])
    planner = AdaptiveRetrievalPlanner(llm, _arc_deep_hint_enabled=True,
        _arc_deep_feedback_enabled=True, _arc_deep_facet_feedback_enabled=True,
        _arc_deep_semantic_stop_enabled=case != "default")
    result = propose_budgeted_next_round(constraints=scope, history=history,
        budget=b, planner=planner, _arc_hint=hint)
    assert result.approved == (case in ("pilot", "last_planner_slot"))
    assert len(calls) == int(case in ("pilot", "revoked", "late_es", "last_planner_slot"))
    assert b.rounds_started == (4 if result.approved else 3)
    assert b.snapshot().remaining_planner_calls == (1 if case == "last_planner_slot" else 2) - len(calls)
    if not result.approved:
        assert result.reason == ("LATE_BUDGET_EXHAUSTED" if case == "late_es" else "DIMINISHING_RETURNS")


def test_next_strategy_availability_is_readonly_and_matches_claim_fences():
    now = [100.0]
    b, _ = _budget(now, max_rounds=2, max_planner_calls=3, max_es_calls=3)
    assert not b.next_strategy_available(1)
    assert b.admit("round")
    before = b.snapshot()
    assert b.next_strategy_available(1)
    assert b.next_strategy_available(1)
    assert b.snapshot() == before
    assert not b.next_strategy_available(2)
    assert b.claim_next_strategy(1)
    assert not b.next_strategy_available(1)
    assert b.admit("round")
    assert not b.next_strategy_available(2)
    assert not b.claim_next_strategy(2)
    assert b.snapshot().remaining_planner_calls == 2


@pytest.mark.parametrize("case", ["time", "es", "planner", "clock_failure"])
def test_next_strategy_availability_preserves_existing_resource_denials(case):
    now = [100.0]
    b, _ = _budget(now, max_es_calls=1, max_planner_calls=1)
    assert b.admit("round")
    if case == "time":
        now[0] = 1900.0
    elif case == "es":
        assert b.admit("es")
    elif case == "planner":
        assert b.admit("planner")
    else:
        now[0] = float("nan")
    before = b.snapshot()
    assert not b.next_strategy_available(1)
    assert not b.claim_next_strategy(1)
    assert b.snapshot() == before


def _strategy_switch_fixture(monkeypatch, case):
    from dataclasses import replace
    from test_sraf_adaptive_planner_contract import _mixed_facet_contract_fixture
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepRoundFeedback
    scope, initial, hint = _mixed_facet_contract_fixture(monkeypatch)
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow")
    second = replace(initial[-1], newly_verified_evidence=48)
    third = replace(second, number=3, verified_evidence=98, known_sources=24,
                    search_terms=("第三輪補查",))
    deficits = ((0, 1), (2, 0)) if case == "source_only" else ((1, 1), (2, 0))
    rows = tuple((0, 0, 0, 0, e, s, 1, 0) for e, s in deficits)
    previous = replace(hint, _record=second, missing_target_deficits=deficits,
        feedback=DeepRoundFeedback(scope, second, "a5_focus", (48, 11, 0, 0, 0), 0,
            missing_facet_outcomes=rows, shared_cost=(3, 1, 2, 20)))
    mode = "a6_expand" if case == "both_zero" else "a5_focus" if case == "new_progress" else "baseline"
    gains = (48, 12, 1, 0, 0) if case == "new_progress" else (48, 12, 0, 0, 0)
    if case == "new_progress":
        rows = ((1, *rows[0][1:]), rows[1])
    feedback = DeepRoundFeedback(scope, third, mode, gains, 0,
        missing_facet_outcomes=rows, shared_cost=(3, 1, 2, 20))
    if case == "stale":
        previous = replace(previous, _record=replace(second))
    current = replace(hint, _record=third, missing_target_deficits=deficits,
                      feedback=feedback, prior_strategy_hints=(previous,))
    return scope, (initial[0], second, third), current


@pytest.mark.parametrize("case", ["pilot", "default", "both_zero", "stale",
                                  "source_only", "new_progress", "revoked", "memory_dropped"])
def test_observed_strategy_switch_is_bounded_and_shared_with_admission(monkeypatch, case):
    import agent.adaptive_retrieval.planner as planner_module
    scope, history, hint = _strategy_switch_fixture(monkeypatch, case)
    calls = []
    if case == "memory_dropped":
        original = planner_module._build_prompt

        def omit_memory(*args, **kwargs):
            result = original(*args, **kwargs)
            prefix, body = result.split("\n", 1)
            payload = json.loads(body)
            payload.get("arc_advisory_read_only", {}).pop("strategy_memory", None)
            return prefix + "\n" + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        monkeypatch.setattr(planner_module, "_build_prompt", omit_memory)
    def llm(prompt, *, system_prompt):
        calls.append(json.loads(prompt.split("\n", 1)[1]))
        if case == "revoked":
            monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off")
        return response(terms=["新外交補查"], aspects=["其他影響"])
    planner = AdaptiveRetrievalPlanner(llm, _arc_deep_hint_enabled=True,
        _arc_deep_pressure_query_enabled=True, _arc_deep_feedback_enabled=True,
        _arc_deep_facet_feedback_enabled=True, _arc_deep_strategy_memory_enabled=True,
        _arc_deep_strategy_switch_enabled=case != "default")
    b, _ = _budget(max_rounds=5)
    for _ in history:
        assert b.admit("round")
    before = b.snapshot()
    result = propose_budgeted_next_round(constraints=scope, history=history,
        budget=b, planner=planner, _arc_hint=hint)
    assert result.approved and len(calls) == 1
    switched = case in ("pilot", "revoked")
    guidance = calls[0]["arc_advisory_read_only"]["pressure_query_guidance"]
    assert guidance["mode"] == ("expand" if switched else "focus")
    assert result.plan._arc_pressure_query == ("expand" if case == "pilot"
                                                else "none" if case == "revoked" else "focus")
    assert result.plan._arc_history_switch is (case == "pilot")
    assert result.plan.constraints is scope
    assert b.snapshot().remaining_planner_calls == before.remaining_planner_calls - 1
    assert b.snapshot().remaining_es_calls == before.remaining_es_calls
    assert b.rounds_started == 4
    assert "strategy_memory" not in json.dumps(result.safe_audit())


def test_strategy_switch_requires_memory_and_pressure_opt_in():
    with pytest.raises(ValueError, match="invalid_arc_strategy_switch_pilot"):
        AdaptiveRetrievalPlanner(lambda *a, **k: "", _arc_deep_strategy_switch_enabled=True)


@pytest.mark.parametrize("case", ["dominates", "default", "equal_cost", "higher_cost",
                                  "lower_gain", "elapsed_only", "mixed", "unobserved_facet",
                                  "revoked", "no_facet_gain", "stale", "omitted_current",
                                  "omitted_previous"])
def test_history_cost_choice_compares_verified_gains_and_counted_resources(monkeypatch, case):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepRoundFeedback
    scope, history, hint = _strategy_switch_fixture(monkeypatch, "pilot")
    prev = hint.prior_strategy_hints[0]
    history = (replace(history[0], missing_aspects=history[-1].missing_aspects), *history[1:])
    # Positive evidence gain necessarily reduces a positive evidence gap.
    # A5: 3 -> 2; A6: 2 -> 1. Target membership remains unchanged.
    rows = ((1, 0, 1, 0, 2, 1, 2, 0), (0, 0, 0, 0, 2, 0, 2, 0))
    prev = replace(prev, missing_target_deficits=((2, 1), (2, 0)),
        feedback=DeepRoundFeedback(scope, history[-2], "a5_focus",
        (48, 11, 1, 0, 0), 1, missing_facet_outcomes=rows, shared_cost=(4, 1, 8, 100)))
    new_rows = ((1, 0, 1, 0, 1, 1, 2, 0), rows[1])
    new_gains = (48, 12, 1, 0, 0)
    reduction = 1
    cost = (3, 1, 4, 80)
    if case in ("equal_cost", "elapsed_only"):
        cost = (4, 1, 8, 10 if case == "elapsed_only" else 100)
    elif case == "higher_cost":
        cost = (5, 1, 4, 10)
    elif case in ("lower_gain", "no_facet_gain"):
        new_rows = ((0, 0, 0, 0, 1, 1, 2, 0), rows[1])
        new_gains = (48, 12, 0 if case == "lower_gain" else 1, 0, 0)
        reduction = 0
    elif case == "unobserved_facet":
        new_rows = (new_rows[0], (0, 0, 0, 0, 2, 0, 0, 0))
    elif case == "stale":
        prev = replace(prev, _record=replace(history[-2]))
    elif case == "omitted_current":
        new_rows = ((*new_rows[0], 1), (*new_rows[1], 0))
    elif case == "omitted_previous":
        prev = replace(prev, feedback=replace(prev.feedback,
            missing_facet_outcomes=((*rows[0], 1), (*rows[1], 0))))
    hint = replace(hint, prior_strategy_hints=(prev,), feedback=DeepRoundFeedback(
        scope, history[-1], "a5_a6_mixed" if case == "mixed" else "a6_expand",
        new_gains, reduction, missing_facet_outcomes=new_rows, shared_cost=cost))
    calls = []
    def llm(prompt, *, system_prompt):
        calls.append(json.loads(prompt.split("\n", 1)[1]))
        if case == "revoked":
            planner._arc_deep_cost_choice_enabled = False
        return response(terms=["新外交補查"], aspects=["其他影響"])
    planner = AdaptiveRetrievalPlanner(llm, _arc_deep_hint_enabled=True,
        _arc_deep_pressure_query_enabled=True, _arc_deep_feedback_enabled=True,
        _arc_deep_facet_feedback_enabled=True, _arc_deep_strategy_memory_enabled=True,
        _arc_deep_strategy_switch_enabled=True, _arc_deep_cost_choice_enabled=case != "default")
    b, _ = _budget(max_rounds=5)
    for _ in history:
        assert b.admit("round")
    before = b.snapshot()
    result = propose_budgeted_next_round(constraints=scope, history=history,
        budget=b, planner=planner, _arc_hint=hint)
    assert result.approved and len(calls) == 1
    preferred = case in ("dominates", "revoked")
    assert ("strategy_cost_comparison" in calls[0]["arc_advisory_read_only"]) == preferred
    assert calls[0]["arc_advisory_read_only"]["pressure_query_guidance"]["mode"] == (
        "expand" if preferred else "focus")
    assert result.plan._arc_pressure_query == ("expand" if case == "dominates"
        else "none" if case == "revoked" else "focus")
    assert result.plan._arc_history_cost_choice is (case == "dominates")
    assert result.plan._arc_history_switch is (case == "dominates")
    assert result.plan.constraints is scope
    assert b.snapshot().remaining_es_calls == before.remaining_es_calls
    assert b.snapshot().remaining_planner_calls == before.remaining_planner_calls - 1


def test_history_cost_choice_requires_existing_switch_opt_in():
    with pytest.raises(ValueError, match="invalid_arc_cost_choice_pilot"):
        AdaptiveRetrievalPlanner(lambda *a, **k: "", _arc_deep_cost_choice_enabled=True)


@pytest.mark.parametrize("case", ["legacy", "partial", "omitted_only", "positive", "invalid"])
def test_conditional_omissions_are_not_negative_facet_observations(monkeypatch, case):
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_deep_planner_hint import (
        DeepRoundFeedback, strategy_history_observation, verified_semantic_stagnation)
    scope, history, hint = _strategy_switch_fixture(monkeypatch, "pilot")
    row = (0, 0, 0, 0, 1, 1, 1, 0)
    gains = (48, 12, 0, 0, 0)
    reduction = 0
    if case == "partial":
        row += (1,)
    elif case == "omitted_only":
        row = (*row[:6], 0, 0, 1)
    elif case == "positive":
        row = (1, 1, 1, 1, 1, 1, 1, 0, 1)
        gains, reduction = (48, 12, 1, 1, 0), 2
    elif case == "invalid":
        row += (9,)
    other = (0, 0, 0, 0, 2, 0, 1, 0)
    feedback = DeepRoundFeedback(scope, history[-1], "baseline", gains, reduction,
        missing_facet_outcomes=(row, other), shared_cost=(3, 1, 2, 20))
    hint = replace(hint, feedback=feedback)
    data = feedback.facet_payload_for(scope, history[-1], hint.missing_target_deficits)
    if case == "invalid":
        assert data is None
    else:
        expected = {"legacy": "no_observed_gain_change_approach",
                    "partial": "partially_observed_no_gain", "omitted_only": "unobserved",
                    "positive": "deficit_progress"}[case]
        assert data["missing_aspects"][0]["observed_signal"] == expected
        assert data["missing_aspects"][0].get("conditional_witness_checks_omitted", 0) == (
            0 if case == "legacy" else 1)
    observation = strategy_history_observation(scope, history[-1], hint)
    if case in ("partial", "omitted_only", "invalid"):
        assert observation is None
        assert not verified_semantic_stagnation(scope, history, hint.prior_strategy_hints[-1], hint)
    else:
        assert observation["signal"] == ("observed_progress" if case == "positive" else "observed_zero_gain")
