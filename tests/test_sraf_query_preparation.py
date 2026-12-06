"""Controlled transports only; actual ordinary lexical preparation pipeline."""
import json

import pytest

from agent.adaptive_retrieval.contracts import DateWindow, QueryConstraints
from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
from agent.adaptive_retrieval.query_preparation import prepare_query_terms
from agent.es.query_terms import compute_effective_terms


def scope(**changes):
    return QueryConstraints(**dict(
        dict(question="請分析臺灣能源政策", event_date=DateWindow(),
             analysis_date=DateWindow(), allowed_indexes=("fixture",),
             original_core_terms=("能源政策",)), **changes))


def run(*, now=None, authorize=None, transport=None, cap=2, constraints=None):
    now = [0.0] if now is None else now
    budget = RequestAdmissionBudget(clock=lambda: now[0], total_seconds=120,
                                    generation_reserve_seconds=30,
                                    max_preparation_calls=cap)
    calls = []

    def model(prompt, *, system_prompt, timeout):
        calls.append((prompt, system_prompt, timeout))
        if transport:
            return transport(len(calls), now)
        return json.dumps(["能源政策"] if len(calls) == 1 else
                          {"能源政策": ["Energy policy"]}, ensure_ascii=False)

    def invoke():
        return prepare_query_terms(
            constraints=scope() if constraints is None else constraints,
            budget=budget, authorize_prompt=authorize or (lambda *_: True),
            model_call=model,
        )

    return invoke, budget, calls


def test_reuses_original_pipeline_and_shared_budget():
    grants = []
    invoke, budget, calls = run(authorize=lambda *args: grants.append(args) or True)
    result = invoke()
    answers = iter([json.dumps(["能源政策"]),
                    json.dumps({"能源政策": ["Energy policy"]})])
    ordinary = compute_effective_terms(
        result.constraints.question, model_call=lambda *a, **kw: next(answers))
    assert result.core_terms == tuple(ordinary[0])
    assert dict(result.grouped_synonyms) == {k: tuple(v) for k, v in ordinary[1].items()}
    assert result.manual_entity_query == ordinary[2]
    assert result.manual_terms == tuple(ordinary[3])
    assert result.effective_terms == tuple(ordinary[4])
    assert [set(g) for g in result.term_groups] == ordinary[5]
    assert result.constraints.original_core_terms == ("能源政策",)
    assert result.constraints.allowed_indexes == ("fixture",)
    assert result.model_calls_claimed == 2
    assert len(calls) == 2 and all(c[2] == 60 for c in calls)
    assert len(grants) == 6
    assert all(g[0] is result.constraints for g in grants)
    assert budget.rounds_started == 0
    assert budget.admit("round")
    assert budget.snapshot().remaining_planner_calls == 4


@pytest.mark.parametrize("cap,expected", [(0, 0), (1, 1)])
def test_budget_exhaustion_no_partial_result(cap, expected):
    invoke, budget, calls = run(cap=cap)
    with pytest.raises(ValueError, match="query_preparation_budget_denied"):
        invoke()
    assert budget.preparation_calls_claimed == len(calls) == expected
    assert budget.rounds_started == 0


@pytest.mark.parametrize("deny_at,expected", [(1, 0), (2, 1), (3, 1), (5, 2)])
def test_exact_prompt_denial_before_after_and_final(deny_at, expected):
    grants = []

    def authorize(*args):
        grants.append(args)
        return len(grants) != deny_at

    invoke, budget, calls = run(authorize=authorize)
    with pytest.raises(ValueError, match="query_preparation_denied"):
        invoke()
    assert budget.preparation_calls_claimed == len(calls) == expected


def test_deadline_after_transport_discards_result():
    def transport(_n, now):
        now[0] = 90
        return '["能源政策"]'

    invoke, budget, calls = run(transport=transport)
    with pytest.raises(ValueError, match="query_preparation_deadline"):
        invoke()
    assert budget.preparation_calls_claimed == len(calls) == 1


def test_locked_terms_rejected_without_io():
    invoke, budget, calls = run(constraints=scope(keyword_policy="user_locked"))
    with pytest.raises(ValueError, match="query_preparation_unverified"):
        invoke()
    assert budget.preparation_calls_claimed == len(calls) == 0


@pytest.mark.parametrize("response", ['[1]', 'x' * 16385])
def test_malformed_or_oversized_provider_response(response):
    invoke, budget, calls = run(transport=lambda *_: response)
    with pytest.raises(ValueError):
        invoke()
    assert budget.preparation_calls_claimed == len(calls) == 1


def _prepared_loop():
    from agent.adaptive_retrieval.coordinator import AdaptiveRequestCoordinator
    from test_sraf_nround_trusted_execution_loop import _setup
    original, constraints, evaluator, _, calls, _ = _setup(cooperative=True)
    budget = RequestAdmissionBudget(max_preparation_calls=2)
    answers = iter([json.dumps(["甲軸", "乙軸"], ensure_ascii=False),
                    json.dumps({"乙軸": ["丙軸"]}, ensure_ascii=False)])
    prepared = prepare_query_terms(
        constraints=constraints, budget=budget,
        authorize_prompt=lambda *_: True,
        model_call=lambda *a, **k: next(answers),
    )
    def create(**changes):
        kwargs = dict(constraints=constraints, budget=budget,
                      planner=original._planner, term_groups=prepared.term_groups,
                      effective_terms=prepared.effective_terms, _prepared_initial=prepared)
        kwargs.update(changes)
        return AdaptiveRequestCoordinator(**kwargs)
    return create, prepared, constraints, evaluator, budget, calls


def test_actual_loop_adopts_original_preparation_then_replaces_terms(monkeypatch):
    from agent.adaptive_retrieval import es_pit_adapter, trusted_execution_loop
    from test_sraf_nround_trusted_execution_loop import _run, _verified_page, _cooperative_page
    from test_sraf_nround_es_pit_adapter import FakeES

    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    create, prepared, constraints, evaluator, budget, calls = _prepared_loop()
    coordinator = create()
    query, grant = [], []
    original_query = es_pit_adapter.build_main_query_body
    original_grant = trusted_execution_loop.prepare_private_semantic_grant

    def capture_query(**kwargs):
        query.append((tuple(kwargs["core_terms"]), tuple(kwargs["effective_terms"]),
                      tuple(kwargs["syn_terms"])))
        return original_query(**kwargs)

    def capture_grant(**kwargs):
        grant.append((tuple(frozenset(g) for g in kwargs["term_groups"]),
                      tuple(kwargs["effective_terms"])))
        return original_grant(**kwargs)

    monkeypatch.setattr(es_pit_adapter, "build_main_query_body", capture_query)
    monkeypatch.setattr(trusted_execution_loop, "prepare_private_semantic_grant", capture_grant)
    es = FakeES(_verified_page("A"), _cooperative_page())
    result = _run(coordinator, constraints, evaluator, es,
                  assessor=lambda target, passage: "甲軸" in passage.text)
    aliases = tuple(dict.fromkeys(t for _, terms in prepared.grouped_synonyms for t in terms))
    assert query[0] == (prepared.core_terms, prepared.effective_terms, aliases)
    assert prepared.core_terms != constraints.original_core_terms
    assert grant[0] == (tuple(frozenset(g) for g in prepared.term_groups),
                        prepared.effective_terms)
    assert query[1] == (("甲軸", "外交回應"), ("甲軸", "外交回應", "聯合國聲明"),
                        ("聯合國聲明",))
    assert grant[1][1] == query[1][1]
    assert coordinator.history[0].search_terms == prepared.core_terms
    assert coordinator._executed_lexical[0].effective == prepared.effective_terms
    assert coordinator._lexical_strategy.prepared_initial is None
    assert constraints.original_core_terms == ("甲軸", "乙軸", "丙軸")
    assert len(result.rounds) == len(es.searches) == 2 and calls == [1]
    assert result.progress["termination"] == "SUFFICIENT"
    assert budget.preparation_calls_claimed == 2
    assert budget.snapshot().remaining_planner_calls == 3
    filters = [q["body"]["query"]["function_score"]["query"]["bool"]["filter"]
               for q in es.searches]
    assert filters[0] == filters[1]


def test_initial_adoption_rejects_wrong_request_budget_scope_and_mismatched_groups():
    from dataclasses import replace
    from agent.adaptive_retrieval.planner import AdaptiveRetrievalPlanner
    create, prepared, constraints, _, budget, _ = _prepared_loop()
    for changes in (
        {"budget": RequestAdmissionBudget(max_preparation_calls=2)},
        {"constraints": replace(constraints)},
        {"term_groups": (("甲軸",),)},
        {"_prepared_initial": replace(prepared, effective_terms=("甲軸",))},
        {"planner": AdaptiveRetrievalPlanner(lambda *a, **k: "")},
    ):
        with pytest.raises(ValueError, match="initial_preparation_unverified"):
            create(**changes)
    assert budget.admit("round")
    with pytest.raises(ValueError, match="initial_preparation_unverified"):
        create()


def test_initial_compiler_rejects_mismatched_snapshot_before_es():
    from dataclasses import replace
    from agent.adaptive_retrieval.es_pit_adapter import _query, LiveRoundESFailure
    create, prepared, constraints, _, _, _ = _prepared_loop()
    coordinator = create()
    assert coordinator.start()
    snapshot = coordinator._active_lexical_strategy(1, None)
    for broken in (
        replace(snapshot, core_terms=constraints.original_core_terms),
        replace(snapshot, effective_terms=("甲軸",)),
        replace(snapshot, round_number=2),
    ):
        with pytest.raises(LiveRoundESFailure, match="untrusted_round_lexical_strategy"):
            _query(constraints, optional_terms=(), page_size=10, _lexical_strategy=broken)
