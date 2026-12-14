"""Owner-bound N-round scope manifest: synthetic only; never contact real ES."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from api.services.report_job_store import ReportJob
from agent.adaptive_retrieval.trusted_execution_loop import (
    TrustedNroundExecutionError, run_trusted_nround,
)
from agent.adaptive_retrieval.worker_scope_binding import (
    WorkerScopeBinding, WorkerScopeBindingError,
)
from agent.adaptive_retrieval.round_query_execution import (
    CompletedSingleQueryRound, FrozenSingleQueryPlan,
    execute_single_frozen_query,
)
from test_sraf_nround_trusted_execution_loop import (
    _setup, _verified_page,
)
from test_sraf_nround_es_pit_adapter import FakeES


def _job(scope, **changes):
    job = ReportJob(
        job_id="rpt_PRIVATE_JOB", status="running",
        prompt=scope.question, filename="private.docx",
        session_id="PRIVATE_SESSION", model="SRA-Structured Retrieval Agent",
        options={}, metadata={}, idempotency_key=None, request_hash="a"*64,
        owner_kind="api_key", owner_id="PRIVATE_OWNER_ID",
    )
    return replace(job, **changes)


def _binding(c, scope, job=None, *, index_policy=None,
             branch_policy=None, authorized_indexes=("news_test",)):
    return WorkerScopeBinding(
        job=_job(scope) if job is None else job,
        coordinator=c,
        constraints=scope,
        authorized_indexes=authorized_indexes,
        check_index_access=(
            (lambda job, index: True) if index_policy is None else index_policy),
        check_single_branch_coverage=(
            (lambda job, scope, branch_codes:
             branch_codes == ("CANONICAL_MAIN",))
            if branch_policy is None else branch_policy),
    )


def _run(c, scope, ev, es, binding):
    return run_trusted_nround(
        coordinator=c,
        constraints=scope,
        evaluator=ev,
        authorized_indexes=("news_test",),
        es_client=es,
        semantic_assessor=lambda *_: True,
        attest_whole_query_scope=None,
        job_scope_binding=binding,
        query_for_snippet="甲軸乙軸丙軸",
    )


def test_running_report_job_owner_and_single_query_scope_are_checked_each_round():
    c, scope, ev, _, planner_calls, _ = _setup()
    index_checks, branch_checks = [], []

    def index_policy(job, index):
        index_checks.append((job.owner_kind, index))
        return job.owner_id == "PRIVATE_OWNER_ID" and index == "news_test"

    def branch_policy(job, constraints, codes):
        branch_checks.append((job.job_id, constraints is scope, codes))
        return codes == ("CANONICAL_MAIN",) and constraints is scope

    binding = _binding(
        c, scope, index_policy=index_policy, branch_policy=branch_policy)
    result = _run(
        c, scope, ev,
        FakeES(_verified_page("A"), _verified_page("B")), binding,
    )
    assert len(result.rounds) == 2
    assert planner_calls == [1]
    assert c.safe_progress()["termination"] == "SUFFICIENT"
    # 2 rounds: 4 PIT pre/post checks + 8 semantic witnesses x 2 checks.
    assert index_checks == [("api_key", "news_test")] * (4 + 8 * 2)
    assert branch_checks == [
        ("rpt_PRIVATE_JOB", True, ("CANONICAL_MAIN",))
    ] * (4 + 8 * 2)
    audit = json.dumps(binding.safe_audit(), ensure_ascii=False)
    for value in ("PRIVATE_", "news_test", "甲軸", "rpt_PRIVATE_JOB"):
        assert value not in audit
    assert binding.safe_audit()["rounds_attested"] == 2
    assert binding.safe_audit()["production_worker"] == "NOT_INTEGRATED"


@pytest.mark.parametrize("bad", [
    {"status": "queued"},
    {"status": "completed"},
    {"owner_kind": None},
    {"owner_id": None},
    {"owner_id": ""},
    {"prompt": "PRIVATE_OTHER_QUESTION"},
    {"session_id": ""},
])
def test_bad_job_owner_status_or_original_question_refused_before_es(bad):
    c, scope, ev, *_ = _setup()
    with pytest.raises(WorkerScopeBindingError, match="invalid_job_scope_binding"):
        _binding(c, scope, job=_job(scope, **bad))
    assert c.safe_progress()["phase"] == "CREATED"


def test_wrong_index_authorization_fails_before_pit_open():
    c, scope, ev, _, planner_calls, _ = _setup()
    binding = _binding(c, scope, index_policy=lambda *_: False)
    es = FakeES(_verified_page("A"))
    with pytest.raises(TrustedNroundExecutionError):
        _run(c, scope, ev, es, binding)
    assert es.calls == []
    assert c.history == ()
    assert planner_calls == []
    assert c.safe_progress()["termination"] == "CANCELLED"


def test_wrong_owner_is_rejected_by_real_policy_before_es():
    c, scope, ev, *_ = _setup()
    binding = _binding(
        c, scope,
        job=_job(scope, owner_id="PRIVATE_IMPERSONATED_OWNER"),
        index_policy=lambda job, index:
            job.owner_id == "PRIVATE_OWNER_ID",
    )
    es = FakeES(_verified_page("A"))
    with pytest.raises(TrustedNroundExecutionError):
        _run(c, scope, ev, es, binding)
    assert es.calls == []


def test_question_requiring_multiple_queries_is_refused_before_es():
    c, scope, ev, *_ = _setup()
    # Model/LLM-identified policy: one canonical branch is insufficient for
    # a request requiring disjoint queries. Fail closed, do not just ignore it.
    binding = _binding(
        c, scope, branch_policy=lambda job, constraints, codes: False,
    )
    es = FakeES(_verified_page("A"))
    with pytest.raises(TrustedNroundExecutionError):
        _run(c, scope, ev, es, binding)
    assert es.calls == []
    assert c.history == ()


def test_owner_permission_revoked_after_pit_before_evidence_verification():
    c, scope, ev, _, planner_calls, _ = _setup()
    calls = []

    def index_policy(job, index):
        calls.append(1)
        return len(calls) == 1

    binding = _binding(c, scope, index_policy=index_policy)
    es = FakeES(_verified_page("A"))
    with pytest.raises(TrustedNroundExecutionError):
        _run(c, scope, ev, es, binding)
    assert len(es.searches) == 1
    assert calls == [1, 1]
    assert c.history == ()
    assert planner_calls == []
    assert c.safe_progress()["phase"] == "TERMINAL"


def test_invalid_scope_binding_cannot_be_used_with_other_coordinator():
    c, scope, ev, *_ = _setup()
    binding = _binding(c, scope)
    other_c, other_scope, other_ev, *_ = _setup()
    es = FakeES(_verified_page("A"))
    with pytest.raises(TrustedNroundExecutionError,
                       match="invalid_trusted_nround_context"):
        _run(other_c, other_scope, other_ev, es, binding)
    assert es.calls == []
    assert other_c.safe_progress()["phase"] == "CREATED"


def test_legacy_lambda_and_manifest_cannot_be_combined_to_bypass_scope():
    c, scope, ev, *_ = _setup()
    binding = _binding(c, scope)
    es = FakeES(_verified_page("A"))
    with pytest.raises(TrustedNroundExecutionError,
                       match="invalid_trusted_nround_context"):
        run_trusted_nround(
            coordinator=c, constraints=scope, evaluator=ev,
            authorized_indexes=("news_test",), es_client=es,
            semantic_assessor=lambda *_: True,
            attest_whole_query_scope=lambda *_: True,
            job_scope_binding=binding, query_for_snippet="甲軸乙軸丙軸",
        )
    assert es.calls == []
    assert c.safe_progress()["phase"] == "CREATED"


def test_non_boolean_or_throwing_index_permission_cannot_grant_any_es():
    for checker in (lambda *_: 1,
                    lambda *_: (_ for _ in ()).throw(
                        RuntimeError("PRIVATE_SECRET_ERROR"))):
        c, scope, ev, *_ = _setup()
        binding = _binding(c, scope, index_policy=checker)
        es = FakeES(_verified_page("A"))
        with pytest.raises(TrustedNroundExecutionError) as err:
            _run(c, scope, ev, es, binding)
        assert "PRIVATE_SECRET_ERROR" not in str(err.value)
        assert es.calls == []



def _frozen_plan(c, scope, binding):
    assert c.safe_progress()["phase"] == "SEARCHING"
    return FrozenSingleQueryPlan(
        coordinator=c, constraints=scope,
        authorized_indexes=("news_test",),
        round_number=1, next_round_plan=None,
        _owner_binding_token=binding._binding_token,
    )


def test_forged_receipt_without_actual_execution_or_claim_rejected():
    c, scope, ev, *_ = _setup()
    assert c.start()
    binding = _binding(c, scope)
    plan = _frozen_plan(c, scope, binding)
    binding.preflight(plan)
    # A fabricated "complete" source list, without a PIT open or ES call,
    # cannot be used to establish job authorization or query completeness.
    fake = CompletedSingleQueryRound(
        hits=(), round_number=1, pages_completed=1, unique_sources=0,
    )
    with pytest.raises(WorkerScopeBindingError,
                       match="job_query_receipt_unverified"):
        binding.attest(plan, fake)
    assert binding.safe_audit()["rounds_attested"] == 0


def test_cross_job_owner_scope_cannot_reuse_other_jobs_plan():
    c, scope, ev, *_ = _setup()
    assert c.start()
    first = _binding(c, scope, job=_job(scope, owner_id="OWNER_FIRST"))
    second = _binding(c, scope, job=_job(scope, owner_id="OWNER_SECOND"))
    plan = _frozen_plan(c, scope, first)
    first.preflight(plan)
    with pytest.raises(WorkerScopeBindingError,
                       match="wrong_job_query_manifest"):
        second.preflight(plan)
    assert second.safe_audit()["rounds_attested"] == 0


def test_actual_executed_pit_receipt_is_single_use_for_exact_preflight_plan():
    c, scope, ev, *_ = _setup()
    assert c.start()
    binding = _binding(c, scope)
    plan = _frozen_plan(c, scope, binding)
    binding.preflight(plan)
    receipt = execute_single_frozen_query(
        plan=plan, client=FakeES(_verified_page("A")),
    )
    assert binding.attest(plan, receipt) is True
    assert binding.safe_audit()["rounds_attested"] == 1
    with pytest.raises(WorkerScopeBindingError,
                       match="job_query_receipt_unverified"):
        binding.attest(plan, receipt)
    assert binding.safe_audit()["rounds_attested"] == 1


def test_same_round_different_plan_cannot_attest_other_plans_real_receipt():
    c, scope, ev, *_ = _setup()
    assert c.start()
    binding = _binding(c, scope)
    original = _frozen_plan(c, scope, binding)
    binding.preflight(original)
    receipt = execute_single_frozen_query(
        plan=original, client=FakeES(_verified_page("A")),
    )
    replacement = _frozen_plan(c, scope, binding)
    assert replacement is not original
    assert replacement._execution_token is not original._execution_token
    with pytest.raises(WorkerScopeBindingError,
                       match="job_query_receipt_unverified"):
        binding.attest(replacement, receipt)
    assert binding.attest(original, receipt) is True


def test_unauthorized_index_in_synthetic_receipt_cannot_attest():
    c, scope, ev, *_ = _setup()
    assert c.start()
    binding = _binding(c, scope)
    plan = _frozen_plan(c, scope, binding)
    binding.preflight(plan)
    assert c.claim_single_query_execution(
        1, execution_token=plan._execution_token,
        owner_token=binding._binding_token)
    assert c.admit_es_call(execution_token=plan._execution_token)
    assert c.admit_es_call(execution_token=plan._execution_token)
    forged = CompletedSingleQueryRound(
        hits=({"_index": "UNAUTHORIZED_INDEX", "_id": "x", "_source": {}},),
        round_number=1, pages_completed=1, unique_sources=1,
        _execution_token=plan._execution_token,
    )
    with pytest.raises(WorkerScopeBindingError,
                       match="job_query_receipt_unverified"):
        binding.attest(plan, forged)
    assert binding.safe_audit()["rounds_attested"] == 0



def test_owner_bound_executor_cannot_run_es_before_preflight():
    c, scope, ev, *_ = _setup()
    assert c.start()
    binding = _binding(c, scope)
    plan = _frozen_plan(c, scope, binding)
    es = FakeES(_verified_page("A"))
    from agent.adaptive_retrieval.round_query_execution import (
        RoundQueryPlanError,
    )
    with pytest.raises(RoundQueryPlanError,
                       match="query_plan_already_claimed_or_mixed"):
        execute_single_frozen_query(plan=plan, client=es)
    assert es.calls == []  # no PIT opened before Job policy approval
    assert c.safe_progress()["phase"] == "SEARCHING"
    binding.preflight(plan)
    receipt = execute_single_frozen_query(plan=plan, client=es)
    assert binding.attest(plan, receipt) is True
    assert [kind for kind, _ in es.calls] == ["open", "search", "close"]


def test_late_preflight_after_legacy_es_execution_is_refused():
    c, scope, ev, *_ = _setup()
    assert c.start()
    from agent.adaptive_retrieval.round_query_execution import (
        FrozenSingleQueryPlan,
    )
    unbound_plan = FrozenSingleQueryPlan(
        coordinator=c, constraints=scope,
        authorized_indexes=("news_test",), round_number=1,
        next_round_plan=None,
    )
    assert execute_single_frozen_query(
        plan=unbound_plan, client=FakeES(_verified_page("A")),
    ).query_plan_complete
    binding = _binding(c, scope)
    bound_plan = _frozen_plan(c, scope, binding)
    with pytest.raises(WorkerScopeBindingError,
                       match="job_query_preflight_too_late"):
        binding.preflight(bound_plan)
    assert binding.safe_audit()["rounds_attested"] == 0


def test_direct_legacy_es_admission_after_owner_preflight_is_denied():
    c, scope, ev, *_ = _setup()
    assert c.start()
    binding = _binding(c, scope)
    plan = _frozen_plan(c, scope, binding)
    binding.preflight(plan)
    assert not c.admit_es_call()  # no token => invalid during owner preflight
    assert c.safe_progress()["termination"] == "UNTRACKED_QUERY_ADMISSION"
    es = FakeES(_verified_page("A"))
    from agent.adaptive_retrieval.round_query_execution import (
        RoundQueryPlanError,
    )
    with pytest.raises(RoundQueryPlanError):
        execute_single_frozen_query(plan=plan, client=es)
    assert es.calls == []


def test_another_owners_frozen_claim_cannot_steal_preflight():
    c, scope, ev, *_ = _setup()
    assert c.start()
    authorized = _binding(c, scope)
    another = _binding(
        c, scope, job=_job(scope, owner_id="PRIVATE_OTHER"),
    )
    plan = _frozen_plan(c, scope, authorized)
    authorized.preflight(plan)
    assert not c.claim_single_query_execution(
        round_number=1, execution_token=plan._execution_token,
        owner_token=another._binding_token)
    assert c.safe_progress()["termination"] == "UNTRACKED_QUERY_ADMISSION"


def _frequency_context(*, policy, index_policy=None):
    from agent.adaptive_retrieval.es_page_fence import RoundESPageFence
    c, scope, _, budget, _, _ = _setup()
    binding = WorkerScopeBinding(
        job=_job(scope), constraints=scope, coordinator=c,
        authorized_indexes=("news_test",),
        check_index_access=index_policy or (lambda *_: True),
        check_single_branch_coverage=lambda *_: True,
        check_frequency_scope=policy,
    )
    assert c.start()
    plan = FrozenSingleQueryPlan(c, scope, ("news_test",), 1, None,
                                 _owner_binding_token=binding._binding_token)
    binding.preflight(plan)
    assert c.claim_single_query_execution(1, execution_token=plan._execution_token,
                                          owner_token=binding._binding_token)
    assert c.admit_es_call(execution_token=plan._execution_token)
    fence = RoundESPageFence(coordinator=c, constraints=scope, round_number=1,
                             page_size=2, execution_token=plan._execution_token)
    return c, budget, binding, plan, fence


def test_arc_deep_frequency_admission_is_separate_from_required_page_slots():
    from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits, bind_arc_budget
    from test_sraf_nround_es_pit_adapter import _page
    calls = []
    c, budget, binding, plan, fence = _frequency_context(
        policy=lambda job, constraints: calls.append((job, constraints)) or True)
    arc = ArcRequestBudget()
    with bind_arc_budget((arc, 1)):
        assert not binding.admit_optional_frequency(plan, fence)
        ticket = fence.begin_page()
        assert fence.submit_page(ticket, _page([]))
        assert not binding.admit_optional_frequency(plan, fence)
        assert fence.take_complete_hits() == []
        before = budget.snapshot().remaining_es_calls
        assert binding.admit_optional_frequency(plan, fence)
        assert budget.snapshot().remaining_es_calls == before - 1
        assert c._es_slots_this_round == 2
        assert not binding.admit_optional_frequency(plan, fence)
    assert calls and calls[0][1] is plan.constraints
    assert arc.snapshot()[0] == ArcUnits(es_calls=1)
    assert c.safe_progress()["phase"] == "SEARCHING"
    assert fence.safe_audit()["pages_accepted"] == 1


@pytest.mark.parametrize("case", ["missing_policy", "deny", "policy_exception",
                                  "wrong_plan", "wrong_round_budget", "no_budget",
                                  "revoked_owner", "cancel_during_policy"])
def test_arc_deep_frequency_denial_never_spends_es_or_cancels_main(case):
    from contextlib import nullcontext
    from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits, bind_arc_budget
    from test_sraf_nround_es_pit_adapter import _page
    checks = []
    def index_policy(*_):
        checks.append(1)
        return case != "revoked_owner" or len(checks) == 1
    def policy(*_):
        if case == "policy_exception":
            raise RuntimeError("PRIVATE_POLICY")
        if case == "cancel_during_policy":
            c.cancel()
        return case != "deny"
    c, budget, binding, plan, fence = _frequency_context(
        policy=None if case == "missing_policy" else policy,
        index_policy=index_policy)
    assert fence.submit_page(fence.begin_page(), _page([]))
    fence.take_complete_hits()
    arc = ArcRequestBudget()
    if case == "wrong_plan":
        plan = replace(plan)
    before = budget.snapshot().remaining_es_calls
    with bind_arc_budget(None if case == "no_budget" else
                         (arc, 2 if case == "wrong_round_budget" else 1)):
        assert not binding.admit_optional_frequency(plan, fence)
    assert arc.snapshot()[0] == ArcUnits()
    if case != "cancel_during_policy":
        assert budget.snapshot().remaining_es_calls == before
        assert c.safe_progress()["phase"] == "SEARCHING"
    else:
        assert c.safe_progress()["termination"] == "CANCELLED"


def test_arc_deep_frequency_preserves_next_required_pit_open_and_page_budget():
    from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits, bind_arc_budget
    from test_sraf_nround_es_pit_adapter import _page
    c, budget, binding, plan, fence = _frequency_context(policy=lambda *_: True)
    assert fence.submit_page(fence.begin_page(), _page([]))
    fence.take_complete_hits()
    while budget.snapshot().remaining_es_calls > 2:
        assert budget.admit("es")
    before = budget.snapshot().remaining_es_calls
    arc = ArcRequestBudget()
    with bind_arc_budget((arc, 1)):
        assert not binding.admit_optional_frequency(plan, fence)
    assert before == budget.snapshot().remaining_es_calls == 2
    assert arc.snapshot()[0] == ArcUnits(es_calls=1)
    assert c.safe_progress()["phase"] == "SEARCHING"


def _pit_frequency_response(**changes):
    return dict({"timed_out": False,
                 "_shards": {"total": 2, "successful": 2, "failed": 0},
                 "pit_id": "PRIVATE-PIT-FREQUENCY",
                 "hits": {"total": {"value": 100, "relation": "eq"}, "hits": []},
                 "aggregations": {"group_frequency": {"buckets": {
                     "1": {"doc_count": 50}, "2": {"doc_count": 25}, "3": {"doc_count": 1}}}}},
                **changes)


def _pit_frequency_job(policy):
    c, scope, ev, budget, _, _ = _setup()
    binding = WorkerScopeBinding(
        job=_job(scope), constraints=scope, coordinator=c,
        authorized_indexes=("news_test",),
        check_index_access=lambda *_: True,
        check_single_branch_coverage=lambda *_: True,
        check_frequency_scope=policy,
    )
    assert c.start()
    plan = _frozen_plan(c, scope, binding)
    binding.preflight(plan)
    return c, budget, binding, plan


def _pit_frequency_logs(caplog):
    return [json.loads(row.getMessage().split("SRAF_ARC_DEEP_FREQUENCY=", 1)[1])
            for row in caplog.records if row.getMessage().startswith("SRAF_ARC_DEEP_FREQUENCY=")]


def test_arc_deep_frequency_uses_latest_pit_after_main_pages(monkeypatch, caplog):
    from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits, bind_arc_budget
    from test_sraf_nround_es_pit_adapter import _hit, _page
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY_VERIFIED_INDEX", "news_test")
    c, budget, binding, plan = _pit_frequency_job(lambda *_: True)
    es = FakeES(_page([_hit(1), _hit(2)], pit_id="PRIVATE-PIT-2"),
                _page([_hit(3)], pit_id="PRIVATE-PIT-3"),
                _pit_frequency_response())
    arc = ArcRequestBudget()
    with bind_arc_budget((arc, 1)):
        fetched = execute_single_frozen_query(plan=plan, client=es, page_size=2,
                                               frequency_binding=binding)
    assert [kind for kind, _ in es.calls] == ["open", "search", "search", "search", "close"]
    assert fetched.unique_sources == 3 and fetched.pages_completed == 2
    assert fetched.request_wide_attested is False
    assert binding.attest(plan, fetched)
    body = es.searches[-1]["body"]
    assert body["pit"]["id"] == "PRIVATE-PIT-3"
    assert "search_after" not in body and "sort" not in body and "index" not in es.searches[-1]
    assert body["size"] == 0 and body["_source"] is False and body["timeout"] == "2s"
    assert body["query"]["bool"]["filter"] == es.searches[0]["body"]["query"]["function_score"]["query"]["bool"]["filter"]
    assert es.searches[-1]["allow_partial_search_results"] is False
    assert es.transport_options[-2]["request_timeout"] == 3
    assert es.transport_options[-2]["max_retries"] == 0
    assert es.calls[-1][1]["id"] == "PRIVATE-PIT-FREQUENCY"
    assert arc.snapshot()[0] == ArcUnits(es_calls=1)
    assert budget.snapshot().remaining_es_calls == 20
    assert c._es_slots_this_round == 3
    rows = _pit_frequency_logs(caplog)
    assert rows[0]["status"] == "observed_counts"
    assert rows[0]["eligible_documents"] == 100
    assert rows[0]["groups"][2] == {"group_ordinal": 3, "document_frequency": 1}
    assert "PRIVATE" not in caplog.text and "news_test" not in caplog.text
    assert "甲軸" not in caplog.text


@pytest.mark.parametrize("problem", ["partial", "lower_bound", "bad_buckets", "cluster", "revoked"])
def test_arc_deep_frequency_rejects_counts_but_closes_updated_pit(monkeypatch, caplog, problem):
    from agent.es.arc_request_budget import ArcRequestBudget, bind_arc_budget
    from test_sraf_nround_es_pit_adapter import _page
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY_VERIFIED_INDEX", "news_test")
    checks = []
    def policy(*_):
        checks.append(1)
        return problem != "revoked" or len(checks) == 1
    c, _, binding, plan = _pit_frequency_job(policy)
    response = _pit_frequency_response()
    if problem == "partial":
        response["timed_out"] = True
    elif problem == "lower_bound":
        response["hits"]["total"]["relation"] = "gte"
    elif problem == "bad_buckets":
        response["aggregations"] = {}
    elif problem == "cluster":
        response["_clusters"] = {"total": 1}
    es = FakeES(_page([]), response)
    with bind_arc_budget((ArcRequestBudget(), 1)):
        receipt = execute_single_frozen_query(plan=plan, client=es,
                                               frequency_binding=binding)
    assert receipt.query_plan_complete and receipt.pages_completed == 1
    assert es.calls[-1][1]["id"] == "PRIVATE-PIT-FREQUENCY"
    assert len(es.searches) == 2
    logs = _pit_frequency_logs(caplog)
    assert logs[0]["status"] == ("authorization_or_deadline_changed" if problem == "revoked" else "incomplete")
    assert "eligible_documents" not in logs[0]
    assert c.safe_progress()["phase"] == "SEARCHING"


@pytest.mark.parametrize("case", ["off", "no_policy", "denied", "wrong_index", "no_budget"])
def test_arc_deep_frequency_never_calls_unapproved_statistics(monkeypatch, caplog, case):
    from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits, bind_arc_budget
    from test_sraf_nround_es_pit_adapter import _page
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY", "off" if case == "off" else "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY_VERIFIED_INDEX", "other" if case == "wrong_index" else "news_test")
    c, budget, binding, plan = _pit_frequency_job(None if case == "no_policy" else lambda *_: case != "denied")
    es = FakeES(_page([]))
    arc = ArcRequestBudget()
    with bind_arc_budget(None if case == "no_budget" else (arc, 1)):
        receipt = execute_single_frozen_query(plan=plan, client=es, frequency_binding=binding)
    assert receipt.query_plan_complete
    assert [kind for kind, _ in es.calls] == ["open", "search", "close"]
    assert budget.snapshot().remaining_es_calls == 22
    assert arc.snapshot()[0] == ArcUnits()
    assert c.safe_progress()["phase"] == "SEARCHING"


@pytest.mark.parametrize("case", ["transport", "malformed_pit", "close_failure"])
def test_arc_deep_frequency_cleanup_failure_never_certifies_round(monkeypatch, caplog, case):
    from agent.es.arc_request_budget import ArcRequestBudget, bind_arc_budget
    from agent.adaptive_retrieval.round_query_execution import RoundQueryPlanError
    from test_sraf_nround_es_pit_adapter import _page
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY_VERIFIED_INDEX", "news_test")
    c, _, binding, plan = _pit_frequency_job(lambda *_: True)
    class OptionalFailure(FakeES):
        def search(self, **kw):
            if case == "transport" and self.searches:
                self.calls.append(("search", kw))
                self.searches.append(kw)
                raise RuntimeError("PRIVATE_TRANSPORT")
            return super().search(**kw)
    es = OptionalFailure(_page([]), _pit_frequency_response(
        **({"pit_id": None} if case == "malformed_pit" else {})),
        closing=RuntimeError("PRIVATE_CLOSE") if case == "close_failure" else None)
    with bind_arc_budget((ArcRequestBudget(), 1)):
        if case == "transport":
            assert execute_single_frozen_query(plan=plan, client=es,
                                               frequency_binding=binding).query_plan_complete
            assert _pit_frequency_logs(caplog)[0]["status"] == "unavailable"
        else:
            with pytest.raises(RoundQueryPlanError):
                execute_single_frozen_query(plan=plan, client=es, frequency_binding=binding)
            assert c.safe_progress()["phase"] == "TERMINAL"
            assert not _pit_frequency_logs(caplog)
    assert es.calls[-1][0] == "close"
    assert es.calls[-1][1]["id"] == ("PRIVATE-PIT-FREQUENCY" if case == "close_failure" else "PRIVATE-PIT-1")
    assert "PRIVATE" not in caplog.text


def test_arc_deep_frequency_two_round_loop_uses_shared_budget_without_changing_coverage(monkeypatch, caplog):
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY_VERIFIED_INDEX", "news_test")
    monkeypatch.delenv("SRAF_ARC_GROUP_FREQUENCY", raising=False)
    c, scope, ev, budget, planner_calls, _ = _setup()
    binding = WorkerScopeBinding(
        job=_job(scope), constraints=scope, coordinator=c,
        authorized_indexes=("news_test",),
        check_index_access=lambda *_: True,
        check_single_branch_coverage=lambda *_: True,
        check_frequency_scope=lambda *_: True,
    )
    es = FakeES(_verified_page("A"), _pit_frequency_response(),
                _verified_page("B"), _pit_frequency_response())
    result = _run(c, scope, ev, es, binding)
    assert len(result.rounds) == 2 and planner_calls == [1]
    assert c.safe_progress()["termination"] == "SUFFICIENT"
    assert [kind for kind, _ in es.calls] == ["open", "search", "search", "close"] * 2
    assert len(_pit_frequency_logs(caplog)) == 2
    assert all(row["status"] == "observed_counts" for row in _pit_frequency_logs(caplog))
    assert budget.snapshot().remaining_es_calls <= 18
    assert all(row.pages_completed == 1 for row in result.rounds)
    assert all(row.request_wide_attested is False for row in result.rounds)
    assert "PRIVATE" not in caplog.text


@pytest.mark.parametrize("case", ["ok", "unattested", "other_hits", "revoked", "off"])
def test_arc_deep_rank_receipt_one_shot_and_owner_bound(monkeypatch, case):
    from agent.es.arc_request_budget import ArcRequestBudget, bind_arc_budget
    from test_sraf_nround_es_pit_adapter import _page, _hit
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY_VERIFIED_INDEX", "news_test")
    monkeypatch.setenv("SRAF_ARC_RANK_DEEP", "off" if case == "off" else "shadow")
    checks = []
    def policy(*_):
        checks.append(1)
        return case != "revoked" or len(checks) <= 2
    c, _, binding, plan = _pit_frequency_job(policy)
    es = FakeES(_page([_hit(1)]), _pit_frequency_response())
    receipts = []
    with bind_arc_budget((ArcRequestBudget(), 1)):
        fetched = execute_single_frozen_query(plan=plan, client=es,
            frequency_binding=binding, frequency_receipts=receipts)
    if case == "off":
        assert receipts == []
        return
    assert len(receipts) == 1
    if case != "unattested":
        assert binding.attest(plan, fetched)
    receipt = receipts.pop()
    other = replace(fetched, hits=tuple(dict(h) for h in fetched.hits)) if case == "other_hits" else fetched
    frequency = receipt.consume(plan=plan, binding=binding, fetched=other)
    assert (frequency is not None) == (case == "ok")
    assert receipt.consume(plan=plan, binding=binding, fetched=fetched) is None
    assert "PRIVATE" not in repr(receipt)


def test_arc_deep_rank_used_only_in_first_canonical_build_per_round(monkeypatch, caplog):
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY_VERIFIED_INDEX", "news_test")
    monkeypatch.setenv("SRAF_ARC_RANK_DEEP", "shadow")
    monkeypatch.delenv("SRAF_ARC_GROUP_FREQUENCY", raising=False)
    c, scope, ev, _, planner_calls, _ = _setup()
    binding = WorkerScopeBinding(
        job=_job(scope), constraints=scope, coordinator=c,
        authorized_indexes=("news_test",),
        check_index_access=lambda *_: True,
        check_single_branch_coverage=lambda *_: True,
        check_frequency_scope=lambda *_: True,
    )
    es = FakeES(_verified_page("A"), _pit_frequency_response(),
                _verified_page("B"), _pit_frequency_response())
    result = _run(c, scope, ev, es, binding)
    assert len(result.rounds) == 2 and planner_calls == [1]
    assert c.safe_progress()["termination"] == "SUFFICIENT"
    rows = [json.loads(row.getMessage().split("SRAF_ARC_RANK_SHADOW=",1)[1])
            for row in caplog.records if row.getMessage().startswith("SRAF_ARC_RANK_SHADOW=")]
    assert len(rows) == 2
    assert all(row["scope"] == "same_round_pit_native_df_strict_first_prefix" for row in rows)
    assert all(row["status"] == "no_top_k_pressure" for row in rows)
    assert "PRIVATE" not in caplog.text


def _deep_review_page():
    from test_sraf_shared_evidence_budget import _hit as canonical_hit
    from test_sraf_nround_es_pit_adapter import _page
    docs = []
    for i in range(5):
        doc = canonical_hit(10, "PRIVATE_REVIEW_DOC_" + str(i), inner=False)
        doc["sort"] = [5.0, 100, i]
        doc["_source"]["communication"]["subject"] = "甲軸乙軸丙軸"
        doc["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] = "PRIVATE_WEAK_TEXT"
        docs.append(doc)
    return _page(docs)


@pytest.mark.parametrize("case", ["ok", "off", "no_policy", "deny", "revoked", "wrong_endpoint"])
def test_arc_deep_review_runs_only_with_live_source_and_endpoint_permission(monkeypatch, caplog, case):
    import json
    from agent.es import arc_semantic_review_transport as transport
    from agent.es.evidence_core.arc_semantic_review import summarize_semantic_review
    monkeypatch.setenv("SRAF_ARC_REVIEW_DEEP", "off" if case == "off" else "shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW", "shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW_EGRESS", "approved")
    monkeypatch.setenv("SRAF_ARC_REVIEW_ENDPOINT", "https://other.invalid/api/chat" if case == "wrong_endpoint" else "https://review.invalid/api/chat")
    monkeypatch.setenv("SRAF_ARC_REVIEW_MODEL", "private-model")
    monkeypatch.setenv("SRAF_ARC_REVIEW_VERIFIED_INDEX", "news_test")
    monkeypatch.delenv("SRAF_ARC_REVIEW_CA_FILE", raising=False)
    monkeypatch.delenv("SRAF_ARC_GROUP_FREQUENCY", raising=False)
    monkeypatch.delenv("SRAF_ARC_DEEP_FREQUENCY", raising=False)
    c, scope, ev, _, planner_calls, _ = _setup()
    checks, sends = [], []
    def policy(job, constraints, index, ids, endpoint, model, verify):
        assert constraints is scope
        assert index == "news_test"
        assert ids == tuple("PRIVATE_REVIEW_DOC_" + str(i) for i in range(5))
        assert model == "private-model" and verify is True
        checks.append(endpoint)
        return (case != "deny" and endpoint == "https://review.invalid/api/chat"
                and (case != "revoked" or len(checks) == 1))
    binding = WorkerScopeBinding(
        job=_job(scope), constraints=scope, coordinator=c,
        authorized_indexes=("news_test",),
        check_index_access=lambda *_: True,
        check_single_branch_coverage=lambda *_: True,
        check_review_egress=None if case == "no_policy" else policy,
    )
    def review(approved, batch):
        sends.append(approved)
        payload = json.loads(batch.payload)
        assert payload["query"] == scope.question
        assert len(payload["passages"]) == batch.count == 5
        assert all(set(p) == {"ordinal","text"} for p in payload["passages"])
        assert "PRIVATE_REVIEW_DOC_" not in batch.payload
        return summarize_semantic_review(json.dumps([
            {"ordinal":i,"verdict":"unrelated"} for i in range(1,batch.count+1)]),batch)
    monkeypatch.setattr(transport, "_request_review", review)
    result = _run(c, scope, ev, FakeES(_deep_review_page()), binding)
    assert c.safe_progress()["termination"] == "SUFFICIENT"
    assert len(result.rounds) == 1 and not planner_calls
    assert len(result._report_rows) == 50
    assert len(sends) == int(case in ("ok","revoked"))
    assert len(checks) == (2 if case in ("ok","revoked") else 1 if case in ("deny","wrong_endpoint") else 0)
    assert binding._review_sources is None
    logs = [json.loads(row.getMessage().split("SRAF_ARC_SEMANTIC_REVIEW=",1)[1])
            for row in caplog.records if row.getMessage().startswith("SRAF_ARC_SEMANTIC_REVIEW=")]
    if case == "ok":
        assert logs[0]["status"] == "observed_verdicts"
        assert logs[0]["counts"]["unrelated"] == 5
    elif case == "revoked":
        assert logs == [{"schema":"sraf_arc_semantic_review_shadow_v1","status":"authorization_or_deadline_changed"}]
    elif case in ("deny","wrong_endpoint"):
        assert logs[0]["status"] == "source_or_endpoint_not_authorized"
    else:
        assert not logs
    assert "PRIVATE" not in caplog.text and "review.invalid" not in caplog.text


def test_arc_deep_review_below_pressure_does_not_request_provider(monkeypatch, caplog):
    from agent.es import arc_semantic_review_transport as transport
    monkeypatch.setenv("SRAF_ARC_REVIEW_DEEP","shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW","shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW_EGRESS","approved")
    monkeypatch.setenv("SRAF_ARC_REVIEW_VERIFIED_INDEX","news_test")
    c, scope, ev, _, _, _ = _setup()
    binding = WorkerScopeBinding(
        job=_job(scope), constraints=scope, coordinator=c,
        authorized_indexes=("news_test",),
        check_index_access=lambda *_: True,
        check_single_branch_coverage=lambda *_: True,
        check_review_egress=lambda *_: pytest.fail("unexpected policy call"),
    )
    monkeypatch.setattr(transport,"_request_review",lambda *a: pytest.fail("unexpected model call"))
    result = _run(c,scope,ev,FakeES(_verified_page("A"),_verified_page("B")),binding)
    assert len(result.rounds) == 2
    assert caplog.text.count("below_review_pressure") == 2
    assert binding._review_sources is None


def test_arc_deep_review_owner_revocation_during_model_call_blocks_main_coverage(monkeypatch):
    from agent.es import arc_semantic_review_transport as transport
    from agent.adaptive_retrieval.trusted_execution_loop import TrustedNroundExecutionError
    monkeypatch.setenv("SRAF_ARC_REVIEW_DEEP","shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW","shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW_EGRESS","approved")
    monkeypatch.setenv("SRAF_ARC_REVIEW_ENDPOINT","https://review.invalid/api/chat")
    monkeypatch.setenv("SRAF_ARC_REVIEW_MODEL","private-model")
    monkeypatch.setenv("SRAF_ARC_REVIEW_VERIFIED_INDEX","news_test")
    monkeypatch.delenv("SRAF_ARC_DEEP_FREQUENCY",raising=False)
    monkeypatch.delenv("SRAF_ARC_GROUP_FREQUENCY",raising=False)
    c, scope, ev, _, _, _ = _setup()
    owner_active = [True]
    sends = []
    def review(*_):
        sends.append(1)
        owner_active[0] = False
        return None
    binding = WorkerScopeBinding(
        job=_job(scope), constraints=scope, coordinator=c,
        authorized_indexes=("news_test",),
        check_index_access=lambda *_: owner_active[0],
        check_single_branch_coverage=lambda *_: True,
        check_review_egress=lambda *_: True,
    )
    monkeypatch.setattr(transport,"_request_review",review)
    with pytest.raises(TrustedNroundExecutionError):
        _run(c,scope,ev,FakeES(_deep_review_page()),binding)
    assert sends == [1]
    assert binding._review_sources is None
    assert c.safe_progress()["ready_for_external_report_generation"] is False


def _deep_resource_records(caplog):
    return [json.loads(r.getMessage().split("SRAF_ARC_DEEP_RETRIEVAL_RESOURCE=",1)[1])
            for r in caplog.records
            if r.getMessage().startswith("SRAF_ARC_DEEP_RETRIEVAL_RESOURCE=")]


@pytest.mark.parametrize("enabled", [True, False])
def test_arc_deep_retrieval_resource_counts_full_two_round_chain(monkeypatch,caplog,enabled):
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow" if enabled else "off")
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_FREQUENCY_VERIFIED_INDEX", "news_test")
    monkeypatch.delenv("SRAF_ARC_REVIEW_DEEP",raising=False)
    c, scope, ev, _, planner_calls, _ = _setup()
    binding = WorkerScopeBinding(
        job=_job(scope), constraints=scope, coordinator=c,
        authorized_indexes=("news_test",),
        check_index_access=lambda *_: True,
        check_single_branch_coverage=lambda *_: True,
        check_frequency_scope=lambda *_: True)
    es = FakeES(_verified_page("A"),_pit_frequency_response(),
                _verified_page("B"),_pit_frequency_response())
    result = _run(c,scope,ev,es,binding)
    assert len(result.rounds)==2 and planner_calls==[1]
    assert c.safe_progress()["termination"]=="SUFFICIENT"
    assert [kind for kind,_ in es.calls]==["open","search","search","close"]*2
    rows = _deep_resource_records(caplog)
    if enabled:
        assert len(rows)==1
        row=rows[0]
        assert row["scope"]=="trusted_deep_retrieval_before_report_generation"
        assert row["es_attempts_by_kind"]=={"pit_open":2,"canonical_page":2,
                                          "optional_frequency":2,"pit_close":2}
        m=row["measurement"]
        assert m["status"]=="completed" and m["es_calls"]==len(es.calls)==8
        assert m["elapsed_ms"]>=0
        assert m["llm_calls"] is None and m["prompt_tokens"] is None and m["completion_tokens"] is None
        assert "PRIVATE" not in repr(row) and "news_test" not in repr(row)
    else:
        assert not rows


@pytest.mark.parametrize("problem", ["preflight","options","open","page","close"])
def test_arc_deep_retrieval_resource_includes_failed_attempt_and_cleanup(monkeypatch,caplog,problem):
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS","shadow")
    monkeypatch.delenv("SRAF_ARC_DEEP_FREQUENCY",raising=False)
    monkeypatch.delenv("SRAF_ARC_REVIEW_DEEP",raising=False)
    c,scope,ev,*_ = _setup()
    binding=_binding(c,scope,index_policy=lambda *_: problem!="preflight")
    class OptionsFailure(FakeES):
        def options(self,**kwargs):
            if problem=="options":
                raise RuntimeError("PRIVATE_OPTIONS")
            return super().options(**kwargs)
    es=OptionsFailure(_verified_page("A"),
                      opening=RuntimeError("PRIVATE_OPEN") if problem=="open" else None,
                      fail=RuntimeError("PRIVATE_PAGE") if problem=="page" else None,
                      closing=RuntimeError("PRIVATE_CLOSE") if problem=="close" else None)
    with pytest.raises(TrustedNroundExecutionError):
        _run(c,scope,ev,es,binding)
    rows=_deep_resource_records(caplog)
    assert len(rows)==1 and rows[0]["measurement"]["status"]=="failed"
    expected={"preflight":0,"options":0,"open":1,"page":3,"close":3}[problem]
    assert rows[0]["measurement"]["es_calls"]==len(es.calls)==expected
    assert rows[0]["es_attempts_by_kind"]["pit_close"]==int(problem in ("page","close"))
    assert "PRIVATE" not in repr(rows)
    from agent.adaptive_retrieval.arc_deep_resource_metrics import _SCOPE
    assert _SCOPE.get() is None


@pytest.mark.parametrize("timing", ["in_window", "policy_consumes_margin", "model_expires"])
def test_arc_deep_actual_review_uses_parent_deadline(monkeypatch, caplog, timing):
    from agent.es import arc_semantic_review_transport as transport
    from agent.es.arc_request_budget import current_arc_budget, ArcUnits
    from agent.es.evidence_core.arc_semantic_review import summarize_semantic_review

    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW_DEEP", "shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW", "shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW_EGRESS", "approved")
    monkeypatch.setenv("SRAF_ARC_REVIEW_ENDPOINT", "https://review.invalid/api/chat")
    monkeypatch.setenv("SRAF_ARC_REVIEW_MODEL", "private-model")
    monkeypatch.setenv("SRAF_ARC_REVIEW_VERIFIED_INDEX", "news_test")
    monkeypatch.delenv("SRAF_ARC_REVIEW_CA_FILE", raising=False)
    for key in ("GROUP_FREQUENCY", "DEEP_FREQUENCY", "REVIEW_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + key, "off")
    c, scope, ev, _, planner_calls, clock = _setup()
    checks, sends, captured = [], [], []
    # 30 seconds before the existing deep retrieval cutoff (1800s).
    clock[0] = 1770

    def policy(*args):
        checks.append(1)
        budget, ordinal = current_arc_budget()
        captured.append(budget)
        assert ordinal == 1
        if timing == "policy_consumes_margin":
            clock[0] = 1776
        return True

    binding = WorkerScopeBinding(
        job=_job(scope), constraints=scope, coordinator=c,
        authorized_indexes=("news_test",),
        check_index_access=lambda *_: True,
        check_single_branch_coverage=lambda *_: True,
        check_review_egress=policy,
    )

    def review(approved, batch):
        sends.append(1)
        assert current_arc_budget()[0].snapshot()[0].llm_calls == 1
        if timing == "model_expires":
            clock[0] = 1800
        return summarize_semantic_review(json.dumps([
            {"ordinal": i, "verdict": "unrelated"} for i in range(1, batch.count+1)
        ]), batch)

    monkeypatch.setattr(transport, "_request_review", review)
    if timing == "model_expires":
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, FakeES(_deep_review_page()), binding)
        assert c.safe_progress()["ready_for_external_report_generation"] is False
        assert "authorization_or_deadline_changed" in caplog.text
    else:
        result = _run(c, scope, ev, FakeES(_deep_review_page()), binding)
        assert len(result._report_rows) == 50
        assert c.safe_progress()["termination"] == "SUFFICIENT"
    assert sends == ([] if timing == "policy_consumes_margin" else [1])
    assert len(checks) == (1 if timing == "policy_consumes_margin" else 2)
    assert captured
    assert captured[0].snapshot()[0].llm_calls == len(sends)
    assert not captured[0].model_window_open(admission=False)
    assert current_arc_budget() is None
    assert not planner_calls
    assert "PRIVATE" not in caplog.text


@pytest.mark.parametrize("case", ["allowed", "revoked", "deadline"])
def test_arc_semantic_reuse_rechecks_owner_and_deadline_even_for_cached_positive(monkeypatch, case):
    from test_sraf_nround_es_pit_adapter import _page
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    for flag in ("DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    c, scope, ev, _, _, clock = _setup()
    c._arc_deep_semantic_reuse_enabled = True
    checks = []
    def policy(*_):
        checks.append(1)
        # 10 first-round checks, then second-round preflight and attest;
        # the first witness reauthorization must still be performed.
        if len(checks) == 13 and case == "deadline":
            clock[0] = 1800
        return not (len(checks) == 13 and case == "revoked")
    binding = _binding(c, scope, index_policy=policy)
    es = FakeES(_verified_page("A"), _page(_verified_page("A")["hits"]["hits"]
                                          + _verified_page("B")["hits"]["hits"]))
    if case == "allowed":
        result = _run(c, scope, ev, es, binding)
        assert result.progress["termination"] == "SUFFICIENT"
        assert len(checks) == 28  # 4 PIT checks + 12 witness pairs x 2
    else:
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, es, binding)
        assert len(checks) == 13
        assert len(c.history) == 1
        assert c.safe_progress()["ready_for_external_report_generation"] is False


@pytest.mark.parametrize("case", ["ok", "owner_deadline", "owner_flag_revoked", "replay_deadline"])
def test_deep_a6_final_owner_and_replay_fence_preserves_generation_reserve(monkeypatch, case):
    from agent.adaptive_retrieval import coordinator as coordinator_module
    from agent.adaptive_retrieval.coordinator import AdaptiveRequestCoordinator
    from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
    from agent.adaptive_retrieval.planner import AdaptiveRetrievalPlanner
    from test_sraf_nround_es_pit_adapter import _page
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_RELAX", "shadow")
    for flag in ("GROUP_FREQUENCY", "TIGHTEN", "BILINGUAL", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    _, old, _, budget, planners, clock = _setup()
    scope = replace(old, question="主題：甲軸\n" + old.question)
    def plan(*args, **kwargs):
        planners.append(1)
        raise AssertionError("no planner needed")
    c = AdaptiveRequestCoordinator(constraints=scope,
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸"),
        budget=budget, planner=AdaptiveRetrievalPlanner(plan),
        _arc_deep_evidence_relax_enabled=True)
    ev = RequestWideCoverageEvaluator(constraints=scope, target_aspects=("外交回應",))
    strict = _verified_page("FIRST", count=1)["hits"]["hits"][0]
    candidate = _verified_page("CANDIDATE", count=1)["hits"]["hits"][0]
    candidate["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] = "甲軸乙軸補充資訊"
    es = FakeES(_page([strict, candidate]))
    checks = []
    def index_policy(*args):
        checks.append(1)
        # 2 PIT pre/post, 4 semantic callbacks * 2, then final A6 recheck.
        if len(checks) == 11:
            if case == "owner_deadline":
                clock[0] = 1900
            elif case == "owner_flag_revoked":
                monkeypatch.setenv("SRAF_ARC_RELAX", "off")
        return True
    binding = _binding(c, scope, index_policy=index_policy)
    if case == "replay_deadline":
        original = coordinator_module.observe_canonical_round
        def replay(*args, **kwargs):
            observation = original(*args, **kwargs)
            clock[0] = 1900
            return observation
        monkeypatch.setattr(coordinator_module, "observe_canonical_round", replay)
    if case == "ok":
        result = _run(c, scope, ev, es, binding)
        assert result.progress["termination"] == "SUFFICIENT"
        assert len(result._report_rows) == 2
    else:
        with pytest.raises(TrustedNroundExecutionError):
            _run(c, scope, ev, es, binding)
        assert not c.history
        assert not c.safe_progress()["ready_for_external_report_generation"]
        assert ev.safe_audit()["round"] == 0
    assert len(checks) == 11 and len(es.searches) == 1 and not planners


@pytest.mark.parametrize("mode", ["valid", "uncaptured", "unattested", "forged",
                                  "mutated", "wrong_owner", "wrong_arc",
                                  "revoked", "budget", "capped"])
def test_private_ordinary_pit_replay_binds_actual_owner_receipt(monkeypatch, mode):
    from agent.adaptive_retrieval.arc_ordinary_pit_replay import prepare_bound_ordinary_pit_slice
    from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits, bind_arc_budget
    from agent.es.evidence_core.arc_relax_shadow import MAX_HITS, MAX_ROWS, MAX_CHARS

    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    c, scope, _, budget, calls, _ = _setup()
    allowed = [True]
    binding = _binding(c, scope, index_policy=lambda *_: allowed[0])
    assert c.start()
    plan = _frozen_plan(c, scope, binding)
    binding.preflight(plan)
    es = FakeES(_verified_page("A", count=9 if mode == "capped" else 2))
    receipt = execute_single_frozen_query(
        plan=plan, client=es,
        **({} if mode == "uncaptured" else {"_ordinary_pit_capture": binding}))
    if mode != "unattested":
        assert binding.attest(plan, receipt)
    if mode == "mutated":
        receipt.hits[0]["_source"]["uuid"] = "CHANGED"
    use_receipt = replace(receipt) if mode == "forged" else receipt
    assert mode != "forged" or use_receipt is not receipt
    other = _binding(c, scope, job=_job(scope, owner_id="OTHER_OWNER"))
    if mode == "revoked":
        allowed[0] = False
    arc = ArcRequestBudget(**(
        {} if mode == "wrong_arc" else {"model_window_guard": budget.optional_model_window_open}))
    if mode == "budget":
        assert arc.reserve(1, ArcUnits(slices=3))
    before = arc.snapshot()[0]
    args = dict(binding=other if mode == "wrong_owner" else binding,
                plan=plan, receipt=use_receipt, query_for_snippet="甲軸乙軸丙軸")
    with bind_arc_budget((arc, 1)):
        stage = prepare_bound_ordinary_pit_slice(**args)
        if mode == "valid":
            assert stage is not None and stage.receipt is receipt and stage.plan is plan
            assert stage.source_ids == (receipt.hits[0]["_id"],)
            assert stage.pressure.relation == "unknown" and stage.pressure.total is None
            assert len(stage.baseline) == 2
            assert all(row.match_policy == "strict" for row in stage.baseline)
            assert stage.counts.inspected == 2
            assert arc.snapshot()[0] == ArcUnits(
                slices=2, hits=2*MAX_HITS, rows=2*MAX_ROWS, chars=2*MAX_CHARS)
            assert prepare_bound_ordinary_pit_slice(**args) is None
        else:
            assert stage is None
            if mode != "capped":
                assert arc.snapshot()[0] == before
    assert c.safe_progress()["phase"] == "SEARCHING"
    assert c.history == () and calls == []
    assert [kind for kind, _ in es.calls] == ["open", "search", "close"]
    assert arc.snapshot()[0].llm_calls == arc.snapshot()[0].es_calls == 0


@pytest.mark.parametrize("mode", ["positive", "zero", "deny", "revoke_egress",
    "mutate_grant", "mutate_assess", "revoke_owner", "margin_lost",
    "expired", "malformed", "bad_axis", "short_deadline"])
def test_bound_ordinary_pit_joint_review_uses_real_private_pipeline(monkeypatch, mode):
    import time
    from agent.adaptive_retrieval.arc_ordinary_pit_replay import review_bound_ordinary_pit
    from agent.adaptive_retrieval.contracts import DateWindow, QueryConstraints
    from agent.adaptive_retrieval.coordinator import AdaptiveRequestCoordinator
    from agent.adaptive_retrieval.planner import AdaptiveRetrievalPlanner
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
    from agent.es.arc_request_budget import ArcRequestBudget, bind_arc_budget
    from test_sraf_nround_es_pit_adapter import _page
    from test_sraf_bounded_evidence_rescue import _hit, _citation

    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    date = "2023-08-24"
    scope = QueryConstraints(
        question="主題：美國\n請分析政策及出口管制",
        event_date=DateWindow(date, date, "day", "explicit_user", date),
        analysis_date=DateWindow(), allowed_indexes=("news_test",),
        required_entities=("美國",), original_core_terms=("美國", "政策", "出口管制"))
    now = [0.0]
    budget = RequestAdmissionBudget(total_seconds=180, generation_reserve_seconds=60,
                                    clock=lambda: now[0])
    planner_calls = []
    c = AdaptiveRequestCoordinator(
        constraints=scope, term_groups=(("美國",), ("政策",), ("出口管制",)),
        effective_terms=scope.original_core_terms, budget=budget,
        planner=AdaptiveRetrievalPlanner(lambda *_a, **_k: planner_calls.append(1)))
    live = [True]
    binding = _binding(c, scope, index_policy=lambda *_: live[0])
    assert c.start()
    plan = _frozen_plan(c, scope, binding)
    binding.preflight(plan)
    raw = _hit([
        _citation("美國 政策 出口管制 完整事件一", "E1"),
        _citation("美國 政策 出口管制 完整事件二", "E1"),
        _citation("美國 政策 出口管制 完整事件三", "E1"),
        _citation("美國 政策 已充分面向", "E1"),
        _citation("美國 出口管制 當日增補", "E1"),
    ], uuid="PRIVATE-PIT-JOINT", index="news_test", docid="private-pit-joint-source")
    raw["sort"] = [3.0, 100, 1]
    es = FakeES(_page([raw]))
    receipt = execute_single_frozen_query(plan=plan, client=es, _ordinary_pit_capture=binding)
    assert binding.attest(plan, receipt)
    deadline = time.monotonic() + (10 if mode == "short_deadline" else 120)
    arc = ArcRequestBudget(model_window_guard=budget.optional_model_window_open)
    requests, grants = [], []

    def authorize(job, constraints, request):
        assert job is binding._job and constraints is scope
        assert request.source_ids == ("private-pit-joint-source",)
        assert request.index == "news_test"
        grants.append(request)
        if mode == "mutate_grant":
            receipt.hits[0]["_source"]["uuid"] = "CHANGED"
        if mode == "margin_lost":
            now[0] = 96.0
        return mode != "deny" and not (mode == "revoke_egress" and requests)

    def assess(request, timeout):
        requests.append(request)
        assert 25 <= timeout <= 120
        payload = json.loads(request.prompt.split("\n", 1)[1])
        assert payload["question"] == scope.question
        assert [x["axis"] for x in payload["facets"]] == [1, 2]
        assert len(payload["rows"]) == 5
        assert all(x is request for x in grants)
        if mode == "mutate_assess":
            receipt.hits[0]["_source"]["uuid"] = "CHANGED"
        if mode == "revoke_owner":
            live[0] = False
        if mode == "expired":
            now[0] = 121.0
        if mode == "malformed":
            return "{}"
        rows = []
        for item in payload["rows"]:
            support = "當日增補" in item["text"] and mode != "zero"
            rows.append({"ordinal": item["ordinal"], "labels": [
                "supports", "not_support" if support else "supports",
                "supports" if support else "not_support"]})
        return json.dumps({"rows": rows})

    args = dict(binding=binding, plan=plan, receipt=receipt,
                query_for_snippet="美國 政策 出口管制", axes=(0, 2) if mode == "bad_axis" else (1, 2),
                min_evidence=2, min_sources=1, deadline=deadline,
                authorize=authorize, assess=assess)
    with bind_arc_budget((arc, 1)):
        selection, advice = review_bound_ordinary_pit(**args)
        before = (len(requests), len(grants), arc.snapshot())
        second, repeated = review_bound_ordinary_pit(**args)
        assert second is None and repeated.reason == "unobserved"
        assert (len(requests), len(grants), arc.snapshot()) == before
    if mode in ("positive", "zero"):
        assert advice.reason == ("consider_targeted_search" if mode == "positive"
                                 else "consider_changed_approach")
        assert advice.target_axes == (2,)
        assert len(selection) == (4 if mode == "positive" else 3)
        assert all(r.match_policy == "strict" for r in selection[:3])
        if mode == "positive":
            assert selection[-1].weak_evidence and "當日增補" in selection[-1].text
    else:
        assert advice.reason == "unobserved"
        assert selection is None or len(selection) == 3
    no_model = mode in ("deny", "mutate_grant", "margin_lost", "bad_axis", "short_deadline")
    assert len(requests) == (0 if no_model else 1)
    assert arc.snapshot()[0].llm_calls <= 1 and arc.snapshot()[0].es_calls == 0
    assert arc.snapshot()[0].slices <= 3
    assert c.history == () and planner_calls == [] and budget.rounds_started == 1
    assert c.safe_progress()["phase"] == "SEARCHING"
    assert [kind for kind, _ in es.calls] == ["open", "search", "close"]


@pytest.mark.parametrize("mode", ["positive", "zero", "other_gap", "review_denied",
    "plan_denied", "plan_revoked", "owner_revoked", "cancel_plan", "raw_mutation",
    "first_sufficient", "round_cap", "default", "bad_mapping"])
def test_ordinary_pit_pilot_executes_coordinator_owned_next_round(monkeypatch, mode):
    import time
    from agent.adaptive_retrieval.contracts import DateWindow, QueryConstraints
    from agent.adaptive_retrieval.coordinator import AdaptiveRequestCoordinator
    from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
    from agent.adaptive_retrieval.planner import AdaptiveRetrievalPlanner
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
    from agent.adaptive_retrieval.trusted_execution_loop import _OrdinaryPITPilot
    from test_sraf_nround_es_pit_adapter import _page
    from test_sraf_bounded_evidence_rescue import _hit, _citation

    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    date = "2023-08-24"
    scope = QueryConstraints(
        question="主題：美國\n請分析政策及出口管制",
        event_date=DateWindow(date, date, "day", "explicit_user", date),
        analysis_date=DateWindow(), allowed_indexes=("news_test",),
        required_entities=("美國",), original_core_terms=("美國", "政策", "出口管制"))
    budget = RequestAdmissionBudget(total_seconds=180, generation_reserve_seconds=60,
                                    clock=lambda: 0.0)
    planner_calls, grants, reviews, checkpoints = [], [], [], []
    review_authorizations = []
    active = [True]

    def planner_call(prompt, *, system_prompt):
        planner_calls.append(prompt)
        payload = json.loads(prompt.split("\n", 1)[1])
        hint = payload.get("ordinary_gain_advisory_read_only")
        if mode in ("default", "review_denied"):
            assert hint is None
        else:
            assert hint["scope"] == "retained_slice_not_request_wide"
            assert hint["preferred_missing_aspects"] == ["出口管制"]
            assert hint["goal"] == ("try_alternative_terms" if mode == "zero"
                                    else "focus_remaining_support")
            assert payload["prior_rounds"][0]["missing_aspects"] == ["出口管制", "其他缺口"]
            assert payload["prior_rounds"][0]["verified_evidence"] == 3
        assert "PRIVATE-PIT" not in prompt and "當日增補" not in prompt
        if mode == "owner_revoked":
            active[0] = False
        if mode == "cancel_plan":
            c.cancel()
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": ["出口許可"],
                           "target_aspects": ["其他缺口" if mode == "other_gap" else "出口管制"]})

    c = AdaptiveRequestCoordinator(
        constraints=scope, term_groups=(("美國",), ("政策",), ("出口管制",)),
        effective_terms=scope.original_core_terms, budget=budget,
        planner=AdaptiveRetrievalPlanner(planner_call))
    ev = RequestWideCoverageEvaluator(
        constraints=scope, target_aspects=("政策", "出口管制", "其他缺口"),
        min_evidence_per_target=2, min_sources_per_target=1)
    binding = _binding(c, scope, index_policy=lambda *_: active[0])
    first = _hit([
        _citation("美國 政策 出口管制 完整事件一", "E1"),
        _citation("美國 政策 出口管制 完整事件二", "E1"),
        _citation("美國 政策 出口管制 完整事件三", "E1"),
        _citation("美國 政策 已充分面向", "E1"),
        _citation("美國 出口管制 當日增補", "E1"),
    ], uuid="PRIVATE-PIT-A", index="news_test", docid="private-pit-loop-a")
    second = _hit([
        _citation("美國 政策 出口管制 第二輪證據一", "E1"),
        _citation("美國 政策 出口管制 第二輪證據二", "E1"),
    ], uuid="PRIVATE-PIT-B", index="news_test", docid="private-pit-loop-b")
    first["sort"] = [3.0, 100, 1]
    second["sort"] = [3.0, 100, 2]
    # Keep the actual execution result reference only in a synthetic
    # mutation negative control, through a wrapper around the real adapter.
    from agent.adaptive_retrieval import trusted_execution_loop as loop
    actual_execute = loop.execute_single_frozen_query
    receipts = []
    def capture(*args, **kwargs):
        result = actual_execute(*args, **kwargs)
        receipts.append(result)
        return result
    monkeypatch.setattr(loop, "execute_single_frozen_query", capture)
    es = FakeES(_page([first]), _page([second]))

    def review_grant(job, constraints, request):
        review_authorizations.append(request)
        assert job is binding._job and constraints is scope
        assert request.source_ids == ("private-pit-loop-a",)
        return mode != "review_denied"

    def review(request, timeout):
        reviews.append(request)
        if mode == "raw_mutation":
            receipts[0].hits[0]["_source"]["uuid"] = "CHANGED"
        payload = json.loads(request.prompt.split("\n", 1)[1])
        labels = []
        for row in payload["rows"]:
            supports = "當日增補" in row["text"] and mode != "zero"
            labels.append({"ordinal": row["ordinal"], "labels": [
                "supports", "not_support" if supports else "supports",
                "supports" if supports else "not_support"]})
        return json.dumps({"rows": labels})

    def plan_grant(job, constraints, history, prompt, system):
        assert job is binding._job and constraints is scope
        assert history[-1] is c.history[-1]
        grants.append(prompt)
        return mode != "plan_denied" and not (mode == "plan_revoked" and len(grants) > 1)

    def canonical(target, private):
        return (mode == "first_sufficient" or "第二輪" in private.text
                or target.label in ("美國", "政策"))

    pilot = _OrdinaryPITPilot(
        ((1, "政策"), (2, "未映射")) if mode == "bad_mapping"
        else ((1, "政策"), (2, "出口管制")),
        time.monotonic()+120, review_grant, review, plan_grant)
    args = dict(coordinator=c, constraints=scope, evaluator=ev,
                authorized_indexes=("news_test",), es_client=es,
                semantic_assessor=canonical, attest_whole_query_scope=None,
                job_scope_binding=binding, query_for_snippet="美國 政策 出口管制",
                max_rounds=1 if mode == "round_cap" else 2,
                checkpoint_sink=lambda value: checkpoints.append(value) or True,
                _ordinary_pit_pilot=None if mode == "default" else pilot)
    if mode in ("raw_mutation", "round_cap", "bad_mapping"):
        with pytest.raises(TrustedNroundExecutionError):
            run_trusted_nround(**args)
        assert len(es.searches) == (0 if mode == "bad_mapping" else 1)
        assert planner_calls == []
        if mode == "raw_mutation":
            assert c.history == () and len(reviews) == 1
        else:
            assert reviews == []
        return
    result = run_trusted_nround(**args)
    if mode in ("positive", "zero", "other_gap", "review_denied", "default"):
        assert result.progress["termination"] == "SUFFICIENT"
        assert len(result.rounds) == 2 and len(planner_calls) == 1
        assert budget.rounds_started == 2 and len(es.searches) == 2
        assert c.history[0].verified_evidence == 3
        assert c.history[1].newly_verified_evidence == 2
        assert c.history[0].missing_aspects == ("出口管制", "其他缺口")
        assert any(x["phase"] == "SEARCHING" and x["round"] == 2 for x in checkpoints)
        assert binding.safe_audit()["rounds_attested"] == 2
        assert len(reviews) == (0 if mode in ("review_denied", "default") else 1)
        assert len(grants) == (0 if mode in ("review_denied", "default") else 2)
    elif mode == "first_sufficient":
        assert result.progress["termination"] == "SUFFICIENT"
        assert len(result.rounds) == 1 and planner_calls == [] and grants == []
        assert reviews == [] and review_authorizations == []
        assert len(es.searches) == 1 and binding.safe_audit()["rounds_attested"] == 1
        assert c.history[0].coverage_sufficient
        assert len(result._report_rows) == 3
    else:
        assert len(result.rounds) == 1 and len(es.searches) == 1
        assert not result.progress["ready_for_external_report_generation"]
        assert budget.rounds_started == 1
        assert len(planner_calls) == (0 if mode == "plan_denied" else 1)
