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
