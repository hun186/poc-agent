"""Synthetic ordinary A6 admission regressions. No live ES/LLM or rollout."""
import time

from agent.es.arc_request_budget import ArcRequestBudget, bind_arc_budget
from agent.es.evidence_core.arc_ordinary_a6_selection import select_same_round_a6
from agent.es.evidence_core.arc_ordinary_zero_pool import diagnose_zero_pool
from agent.es.evidence_core.arc_ordinary_zero_execution import run_zero_review
from agent.es.evidence_core.arc_relax_shadow import StrictSliceCounts
from agent.es.evidence_core.arc_tighten_shadow import CandidatePressure
from agent.es.evidence_core.builder import collect_snippets
from agent.es.evidence_core.models import EvidenceBuildConfig
from agent.es.evidence_core.parser import parse_es_hits
from agent.es.event_time import linked_intervals_contained
from test_sraf_bounded_evidence_rescue import _hit, _citation
from test_sraf_a9_zero_strict_report_pair import _case


def test_linked_interval_admission_is_conservative_not_day_only():
    year = {"time_iso": "2023", "time_precision": "year",
            "date_start": "2023-01-01", "date_end": "2023-12-31", "source": "Event"}
    day = {"time_iso": "2023-08-24", "time_precision": "day",
           "date_start": "2023-08-24", "date_end": "2023-08-24", "source": "Event_Timeline"}
    assert linked_intervals_contained([day], "2023-08-24", "2023-08-24")
    assert not linked_intervals_contained([year], "2023-08-24", "2023-08-24")
    assert not linked_intervals_contained([day, year], "2023-08-24", "2023-08-24")
    assert linked_intervals_contained([day, year], "2023-01-01", "2023-12-31")
    assert not linked_intervals_contained([day], None, "2023-08-24")
    assert not linked_intervals_contained([dict(day, source="evidence_text")],
                                          "2023-08-24", "2023-08-24")
    assert not linked_intervals_contained([dict(day, date_end="2023-08-25")],
                                          "2023-08-24", "2023-08-24")
    assert not linked_intervals_contained([], "2023-08-24", "2023-08-24")


def test_same_round_a6_filters_before_cap_and_preserves_strict_baseline():
    raw = _hit([
        _citation("美國 政策 出口管制 完整事件", "E1"),
        _citation("美國 政策 年度候選", "E2"),
        _citation("美國 政策 當日增補", "E1"),
        _citation("美國 出口管制 當日增補", "E1"),
    ], uuid="SYNTHETIC-A", docid="1")
    raw["_source"]["multidim_event_json"][0]["Event"][1].update(
        time_iso="2023", time_precision="year")
    hits, _ = parse_es_hits([raw], query_for_snippet="美國 政策 出口管制",
                            config=EvidenceBuildConfig())
    groups = [{"美國"}, {"政策"}, {"出口管制"}]
    start = end = "2023-08-24"
    counts = StrictSliceCounts()
    baseline = collect_snippets(hits, date_from=start, date_to=end,
                                term_groups=groups, min_groups_required=None,
                                arc_counts=counts)
    assert len(baseline) == 1
    attempts = []
    def assess(batch):
        attempts.append(batch)
        return tuple((row.ordinal, True, True) for row in batch.passages)
    deadline = time.monotonic() + 120
    budget = ArcRequestBudget(model_deadline_monotonic=deadline)
    with bind_arc_budget((budget, 1)):
        result = select_same_round_a6(
            hits=hits, baseline=baseline, groups=groups, counts=counts,
            pressure=CandidatePressure("eq", 1, 1),
            question="主題：美國\n請分析政策及出口管制",
            date_from=start, date_to=end, index="news_a", source_ids=("1",),
            deadline=deadline, authorize=lambda _: True, assess=assess)
    assert len(attempts) == 1
    assert len(result) == 3 and result[0] is baseline[0]
    assert {row.text for row in attempts[0].passages} == {
        "美國 政策 當日增補", "美國 出口管制 當日增補"}
    assert budget.snapshot()[0].llm_calls == 1


def test_zero_strict_pool_does_not_spend_review_on_missing_temporal_facet():
    case = _case()
    event = case["response"]["hits"]["hits"][1]["_source"]["multidim_event_json"][0]["Event"][0]
    event.update(time_iso="2023", time_precision="year")
    diagnosis = diagnose_zero_pool(case)
    assert diagnosis["status"] == "pool_insufficient"
    assert diagnosis["candidate_rows"] == 1
    assert diagnosis["missing_facets"] == 1
    attempts = []
    def assess(batch):
        attempts.append(batch)
        return tuple((r.ordinal, True, True) for r in batch.passages)
    result = run_zero_review(case, authorize=lambda **_: True, assess=assess,
                             deadline=time.monotonic() + 120)
    assert result is None and not attempts
    # Coarse precision is valid when the entire interval fits the question.
    case["date_from"], case["date_to"] = "2023-01-01", "2023-12-31"
    assert diagnose_zero_pool(case)["status"] == "pool_eligible_for_future_review"
    result = run_zero_review(case, authorize=lambda **_: True, assess=assess,
                             deadline=time.monotonic() + 120)
    assert result is not None and len(attempts) == 1
    assert result["review"]["status"] == "coverage_sufficient"
    assert result["production_authorized"] is False

def test_same_round_a6_explicit_gap_with_nonlow_strict_baseline():
    raw = _hit([
        _citation("美國 政策 出口管制 完整事件一", "E1"),
        _citation("美國 政策 出口管制 完整事件二", "E1"),
        _citation("美國 政策 出口管制 完整事件三", "E1"),
        _citation("美國 政策 已充分面向", "E1"),
        _citation("美國 出口管制 年度候選", "E2"),
        _citation("美國 出口管制 當日增補", "E1"),
    ], uuid="SYNTHETIC-B", docid="1")
    raw["_source"]["multidim_event_json"][0]["Event"][1].update(
        time_iso="2023", time_precision="year")
    hits, _ = parse_es_hits([raw], query_for_snippet="美國 政策 出口管制",
                            config=EvidenceBuildConfig())
    groups = [{"美國"}, {"政策"}, {"出口管制"}]
    counts = StrictSliceCounts()
    start = end = "2023-08-24"
    baseline = collect_snippets(hits, date_from=start, date_to=end,
                                term_groups=groups, min_groups_required=None,
                                arc_counts=counts)
    assert len(baseline) == 3
    for gaps, decision, expected in (
            (None, True, 0), ((), True, 0), ((0,), True, 0),
            ((2, 2), True, 0), ((True,), True, 0), ((9,), True, 0),
            ((2,), False, 0), ((2,), True, 1)):
        attempts = []
        def assess(batch):
            attempts.append(batch)
            return tuple((row.ordinal, True, True) for row in batch.passages)
        deadline = time.monotonic() + 120
        budget = ArcRequestBudget(model_deadline_monotonic=deadline)
        with bind_arc_budget((budget, 1)):
            result = select_same_round_a6(
                hits=hits, baseline=baseline, groups=groups, counts=counts,
                pressure=CandidatePressure("eq", 1, 1),
                question="主題：美國\n請分析政策及出口管制",
                date_from=start, date_to=end, index="news_a", source_ids=("1",),
                deadline=deadline, authorize=lambda _: decision, assess=assess,
                missing_facet_axes=gaps)
        assert len(attempts) == expected
        assert budget.snapshot()[0].llm_calls == expected
        if not expected:
            assert result is baseline
        else:
            assert len(result) == 4
            assert all(a is b for a, b in zip(result, baseline))
            assert [(row.facet_axis, row.text) for row in attempts[0].passages] == [
                (2, "美國 出口管制 當日增補")]



def test_exact_ordinary_facet_assessment_distinguishes_unknown_and_gaps():
    from dataclasses import replace
    from agent.es.evidence_core.arc_ordinary_facet_deficit import (
        OrdinaryFacetAssessment, make_ordinary_facet_input, evaluate_ordinary_facets)
    raw = _hit([
        _citation("美國 政策 出口管制 完整事件一", "E1"),
        _citation("美國 政策 出口管制 完整事件二", "E1"),
        _citation("美國 政策 出口管制 完整事件三", "E1"),
        _citation("美國 出口管制 當日增補", "E1"),
    ], uuid="SYNTHETIC-C", docid="1")
    hits, _ = parse_es_hits([raw], query_for_snippet="美國 政策 出口管制",
                            config=EvidenceBuildConfig())
    groups = [{"美國"}, {"政策"}, {"出口管制"}]
    start = end = "2023-08-24"
    counts = StrictSliceCounts()
    baseline = collect_snippets(hits, date_from=start, date_to=end,
                                term_groups=groups, min_groups_required=None,
                                arc_counts=counts)
    assert len(baseline) == 3
    params = dict(baseline=baseline, groups=groups,
                  question="主題：美國\n請分析政策及出口管制",
                  date_from=start, date_to=end, index="news_a", source_ids=("1",))
    target = make_ordinary_facet_input(**params, axes=(1, 2),
                                       min_evidence=2, min_sources=1)
    assert target is not None
    assessment = OrdinaryFacetAssessment(target, (
        ("supports", "supports", "not_support"),
        ("supports", "supports", "not_support"),
        ("supports", "uncertain", "not_support")))
    assert evaluate_ordinary_facets(assessment, **params) == (
        (1, "sufficient"), (2, "no_verified_support"))
    unknown = replace(assessment, labels=assessment.labels[:-1] + (
        ("supports", "uncertain", "uncertain"),))
    assert evaluate_ordinary_facets(unknown, **params) == (
        (1, "sufficient"), (2, "unknown"))
    partial = replace(assessment, labels=assessment.labels[:-1] + (
        ("supports", "uncertain", "supports"),))
    assert evaluate_ordinary_facets(partial, **params) == (
        (1, "sufficient"), (2, "insufficient"))
    for changed in (dict(params, baseline=list(reversed(baseline))),
                    dict(params, groups=[groups[0], groups[2], groups[1]]),
                    dict(params, source_ids=("2",)),
                    dict(params, date_to="2023-08-25"),
                    dict(params, question=params["question"] + "。")):
        assert evaluate_ordinary_facets(assessment, **changed) is None
    assert evaluate_ordinary_facets(replace(assessment, labels=assessment.labels[:-1]),
                                    **params) is None
    for supplied, expected in ((assessment, 1), (unknown, 0), (partial, 1),
                               (replace(assessment, labels=()), 0)):
        attempts = []
        def assess(batch):
            attempts.append(batch)
            return tuple((row.ordinal, True, True) for row in batch.passages)
        deadline = time.monotonic() + 120
        budget = ArcRequestBudget(model_deadline_monotonic=deadline)
        with bind_arc_budget((budget, 1)):
            result = select_same_round_a6(
                **params, hits=hits, counts=counts,
                pressure=CandidatePressure("eq", 1, 1), deadline=deadline,
                authorize=lambda _: True, assess=assess, facet_assessment=supplied)
        assert len(attempts) == expected
        assert budget.snapshot()[0].llm_calls == expected
        if expected:
            assert len(result) == 4 and result[:3] == baseline
            assert attempts[0].passages[0].facet_axis == 2
        else:
            assert result is baseline

def test_private_ordinary_facet_producer_one_slot_and_fail_closed():
    import json
    from agent.es.arc_request_budget import ArcUnits
    from agent.es.evidence_core.arc_ordinary_facet_deficit import evaluate_ordinary_facets
    from agent.es.evidence_core.arc_ordinary_facet_label_producer import (
        produce_ordinary_facet_assessment)
    raw = _hit([_citation("美國 政策 出口管制 事件", "E1")],
               uuid="SYNTHETIC-D", docid="private-source-1")
    groups = [{"美國"}, {"政策"}, {"出口管制"}]
    start = end = "2023-08-24"
    hits, _ = parse_es_hits([raw], query_for_snippet="美國 政策 出口管制",
                            config=EvidenceBuildConfig())
    baseline = collect_snippets(hits, date_from=start, date_to=end,
                                term_groups=groups, min_groups_required=None,
                                arc_counts=StrictSliceCounts())
    assert len(baseline) == 1
    params = dict(baseline=baseline, groups=groups,
                  question="主題：美國\n請分析政策及出口管制",
                  date_from=start, date_to=end, index="news_a",
                  source_ids=("private-source-1",))
    good = json.dumps({"rows": [{"ordinal": 1,
                               "labels": ["supports", "supports", "not_support"]}]})
    for mode, expected_calls in (("valid", 1), ("denied", 0), ("revoked", 1),
                                  ("invalid", 1), ("duplicate", 1), ("partial", 1),
                                  ("error", 1), ("expired", 0), ("spent", 0),
                                  ("mutated", 1)):
        calls, grants = [], []
        deadline = time.monotonic() + (0 if mode == "expired" else 120)
        budget = ArcRequestBudget(model_deadline_monotonic=deadline)
        def authorize(request):
            grants.append(request)
            return mode != "denied" and not (mode == "revoked" and len(grants) > 1)
        def assess(request, timeout):
            calls.append(request)
            assert request.source_ids == ("private-source-1",)
            assert "private-source-1" not in request.prompt
            assert 0 < timeout <= 120
            if mode == "error":
                raise RuntimeError("private synthetic error")
            if mode == "mutated":
                groups[1].add("changed")
            return {"invalid": "{}", "duplicate": '{"rows":[],"rows":[]}',
                    "partial": '{"rows":[]}'}.get(mode, good)
        with bind_arc_budget((budget, 1)):
            if mode == "spent":
                assert budget.reserve(1, ArcUnits(llm_calls=1))
            result = produce_ordinary_facet_assessment(
                **params, axes=(1, 2), min_evidence=1, min_sources=1,
                deadline=deadline, authorize=authorize, assess=assess)
            assert len(calls) == expected_calls
            assert budget.snapshot()[0].llm_calls == expected_calls + (mode == "spent")
            if mode == "valid":
                assert evaluate_ordinary_facets(result, **params) == (
                    (1, "sufficient"), (2, "no_verified_support"))
                assert grants == [calls[0], calls[0]]
                assert not budget.reserve(1, ArcUnits(llm_calls=1))
            else:
                assert result is None
        groups[1].discard("changed")

def test_joint_ordinary_facet_review_single_call_selects_only_confirmed_gap():
    import json
    from agent.es.arc_request_budget import ArcUnits
    from agent.adaptive_retrieval.arc_ordinary_gain_advisory import advise_ordinary_next_search
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
    from agent.es.evidence_core.arc_ordinary_joint_facet import select_joint_ordinary_facets

    raw = _hit([
        _citation("美國 政策 出口管制 完整事件一", "E1"),
        _citation("美國 政策 出口管制 完整事件二", "E1"),
        _citation("美國 政策 出口管制 完整事件三", "E1"),
        _citation("美國 政策 已充分面向", "E1"),
        _citation("美國 出口管制 當日增補", "E1"),
        _citation("美國 出口管制 年度候選", "E2"),
    ], uuid="SYNTHETIC-JOINT", docid="joint-private-source")
    raw["_source"]["multidim_event_json"][0]["Event"][1].update(
        time_iso="2023", time_precision="year")
    hits, _ = parse_es_hits([raw], query_for_snippet="美國 政策 出口管制",
                            config=EvidenceBuildConfig())
    groups = [{"美國"}, {"政策"}, {"出口管制"}]
    start = end = "2023-08-24"
    counts = StrictSliceCounts()
    baseline = collect_snippets(hits, date_from=start, date_to=end,
                                term_groups=groups, min_groups_required=None,
                                arc_counts=counts)
    assert len(baseline) == 3
    for mode, calls_expected in (
            ("gap", 1), ("gap_satisfied", 1), ("unknown", 1), ("sufficient", 1),
            ("candidate_negative", 1), ("partial", 1), ("denied", 0),
            ("revoked", 1), ("changed", 1), ("spent", 0), ("expired", 0)):
        calls, grants, observations = [], [], []
        deadline = time.monotonic() + (0 if mode == "expired" else 120)
        budget = ArcRequestBudget(model_deadline_monotonic=deadline)
        def authorize(request):
            grants.append(request)
            return mode != "denied" and not (mode == "revoked" and len(grants) > 1)
        def assess(request, timeout):
            calls.append(request)
            data = json.loads(request.prompt.split("\n", 1)[1])
            assert "joint-private-source" not in request.prompt
            assert len(data["rows"]) == 5
            assert all("年度候選" not in row["text"] for row in data["rows"])
            assert 0 < timeout <= 120
            result = []
            for item in data["rows"]:
                if item["ordinal"] <= 3:
                    label = ["supports", "supports",
                             {"unknown": "uncertain", "sufficient": "supports"}.get(
                                 mode, "not_support")]
                elif "當日增補" in item["text"]:
                    label = ["supports", "not_support",
                             "not_support" if mode == "candidate_negative" else "supports"]
                else:
                    label = ["supports", "supports", "not_support"]
                result.append({"ordinal": item["ordinal"], "labels": label})
            if mode == "changed":
                groups[1].add("changed")
            return json.dumps({"rows": result[:-1] if mode == "partial" else result})
        with bind_arc_budget((budget, 1)):
            if mode == "spent":
                assert budget.reserve(1, ArcUnits(llm_calls=1))
            result = select_joint_ordinary_facets(
                hits=hits, baseline=baseline, groups=groups, counts=counts,
                pressure=CandidatePressure("eq", 1, 1),
                question="主題：美國\n請分析政策及出口管制",
                date_from=start, date_to=end, index="news_a",
                source_ids=("joint-private-source",), axes=(1, 2),
                min_evidence=1 if mode == "gap_satisfied" else 2,
                min_sources=1, deadline=deadline, authorize=authorize,
                assess=assess, _gain_observations=observations)
            assert len(calls) == calls_expected
            assert budget.snapshot()[0].llm_calls == calls_expected + (mode == "spent")
            if mode in ("gap", "gap_satisfied"):
                assert len(result) == 4
                assert all(a is b for a, b in zip(result, baseline))
                assert result[-1].text == "美國 出口管制 當日增補"
                assert result[-1].weak_evidence is True
                assert not budget.reserve(1, ArcUnits(llm_calls=1))
            else:
                assert result is baseline
            if mode in ("gap", "gap_satisfied", "unknown", "sufficient",
                        "candidate_negative"):
                assert len(observations) == 1
                receipt = observations[0]
                assert receipt.axes == (1, 2)
                assert receipt.reserved_model_calls == 1
                assert receipt.baseline_rows == 3 and receipt.candidate_rows == 2
                assert receipt.prompt_bytes > 0 and receipt.response_bytes > 0
                assert receipt.callback_elapsed_seconds >= 0
                first, second = receipt.facets
                assert first.before_status == first.after_status == "sufficient"
                assert first.before_texts == first.after_texts == 3
                assert first.before_sources == first.after_sources == 1
                if mode in ("gap", "gap_satisfied"):
                    assert receipt.added_rows == 1
                    assert second.before_status == "no_verified_support"
                    assert second.after_status == (
                        "sufficient" if mode == "gap_satisfied" else "insufficient")
                    assert (second.before_texts, second.after_texts) == (0, 1)
                    assert (second.before_sources, second.after_sources) == (0, 1)
                else:
                    assert receipt.added_rows == 0
                    assert second.before_status == second.after_status
                    assert second.before_texts == second.after_texts
                    assert second.before_sources == second.after_sources
            else:
                assert observations == []
            parent = RequestAdmissionBudget(total_seconds=180,
                                            generation_reserve_seconds=60,
                                            clock=lambda: 0.0)
            assert parent.admit("round")
            before = parent.snapshot()
            advice = advise_ordinary_next_search(
                observations[0] if observations else None,
                budget=parent, completed_rounds=1)
            expected = {"gap": "consider_targeted_search",
                        "gap_satisfied": "reviewed_facets_at_floor",
                        "unknown": "review_uncertain",
                        "sufficient": "reviewed_facets_at_floor",
                        "candidate_negative": "consider_changed_approach"}
            assert advice.reason == expected.get(mode, "unobserved")
            assert advice.target_axes == ((2,) if mode in ("gap", "candidate_negative") else ())
            assert advice.uncertain_axes == ((2,) if mode == "unknown" else ())
            assert parent.snapshot() == before
        groups[1].discard("changed")


def test_ordinary_gain_advice_respects_actual_parent_budget_and_rejects_bad_receipts():
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_ordinary_gain_advisory import advise_ordinary_next_search
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
    from agent.es.evidence_core.arc_ordinary_joint_facet import (
        OrdinaryFacetGain, OrdinaryJointGainObservation)
    gain = OrdinaryFacetGain("no_verified_support", "insufficient", 0, 1, 0, 1)
    zero = OrdinaryFacetGain("no_verified_support", "no_verified_support", 0, 0, 0, 0)
    obs = OrdinaryJointGainObservation((zero, gain), 3, 2, 1, 1,
                                       1000, 200, 40.0, (1, 2), 2, 1)
    now = [0.0]
    parent = RequestAdmissionBudget(total_seconds=120, generation_reserve_seconds=30,
                                    max_rounds=2, clock=lambda: now[0])
    def advise(value=obs, completed=1):
        return advise_ordinary_next_search(value, budget=parent,
                                           completed_rounds=completed)
    assert advise().reason == "defer_budget_or_round"
    assert parent.admit("round")
    before = parent.snapshot()
    assert advise().target_axes == (2, 1)
    assert advise().reason == "consider_targeted_search"
    assert parent.snapshot() == before
    assert advise(completed=2).reason == "defer_budget_or_round"
    for bad in (replace(obs, added_rows=0), replace(obs, axes=(2, 2)),
                replace(obs, callback_elapsed_seconds=float("nan")),
                replace(obs, reserved_model_calls=True),
                replace(obs, facets=(zero, replace(gain, after_status="unknown"))),
                replace(obs, facets=(zero, replace(gain, after_sources=2)))):
        assert advise(bad).reason == "invalid_observation"
    now[0] = 60.0  # 30 retrieval seconds, less than observed callback margin.
    assert advise().reason == "defer_time_margin"
    now[0] = 66.0  # 24 seconds, below the existing optional model fence.
    assert advise().reason == "defer_budget_or_round"
    now[0] = 70.0
    assert parent.claim_report_generation(1) > 0
    assert advise().reason == "defer_budget_or_round"
    parent2 = RequestAdmissionBudget(total_seconds=120, generation_reserve_seconds=30,
                                     max_rounds=1, clock=lambda: 0.0)
    assert parent2.admit("round")
    assert advise_ordinary_next_search(obs, budget=parent2,
                                       completed_rounds=1).reason == "defer_budget_or_round"


def test_bound_ordinary_gain_review_uses_current_invocation_once():
    import json
    from agent.adaptive_retrieval.arc_ordinary_gain_coordinator import review_and_advise_ordinary
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget

    raw = _hit([
        _citation("美國 政策 出口管制 完整事件一", "E1"),
        _citation("美國 政策 出口管制 完整事件二", "E1"),
        _citation("美國 政策 出口管制 完整事件三", "E1"),
        _citation("美國 政策 已充分面向", "E1"),
        _citation("美國 出口管制 當日增補", "E1"),
    ], uuid="SYNTHETIC-BOUND", docid="bound-private-source")
    hits, _ = parse_es_hits([raw], query_for_snippet="美國 政策 出口管制",
                            config=EvidenceBuildConfig())
    start = end = "2023-08-24"
    for mode in ("positive", "zero", "revoked", "late_revoke", "changed",
                 "advanced", "generation", "strategy", "expired", "wrong_arc",
                 "wrong_round", "denied", "partial", "margin_lost",
                 "completion_margin"):
        groups = [{"美國"}, {"政策"}, {"出口管制"}]
        counts = StrictSliceCounts()
        baseline = collect_snippets(hits, date_from=start, date_to=end,
                                    term_groups=groups, min_groups_required=None,
                                    arc_counts=counts)
        assert len(baseline) == 3
        now = [0.0]
        parent = RequestAdmissionBudget(total_seconds=180,
                                        generation_reserve_seconds=60,
                                        clock=lambda: now[0])
        assert parent.admit("round")
        deadline = time.monotonic() + 120
        arc = ArcRequestBudget(model_deadline_monotonic=deadline)
        other = ArcRequestBudget(model_deadline_monotonic=deadline)
        calls, grants = [], []

        def authorize(request):
            grants.append(request)
            if mode == "margin_lost":
                now[0] = 96.0  # 24s left, below parent's admission floor.
            return (mode != "denied"
                    and not (mode == "revoked" and len(grants) > 1)
                    and not (mode == "late_revoke" and len(grants) > 2))

        def assess(request, timeout):
            calls.append(request)
            data = json.loads(request.prompt.split("\n", 1)[1])
            labels = []
            for item in data["rows"]:
                support = ("當日增補" in item["text"] and mode != "zero")
                labels.append({"ordinal": item["ordinal"],
                               "labels": ["supports",
                                          "not_support" if support else "supports",
                                          "supports" if support else "not_support"]})
            if mode == "changed":
                groups[1].add("changed")
            elif mode == "advanced":
                assert parent.admit("round")
            elif mode == "generation":
                assert parent.claim_report_generation(1) > 0
            elif mode == "strategy":
                assert parent.claim_next_strategy(1)
            elif mode == "expired":
                now[0] = 121.0
            elif mode == "completion_margin":
                now[0] = 96.0  # Completion may use the weaker time fence.
            return json.dumps({"rows": labels[:-1] if mode == "partial" else labels})

        kwargs = dict(parent=parent, arc=arc,
                      round_number=2 if mode == "wrong_round" else 1,
                      hits=hits, baseline=baseline, groups=groups, counts=counts,
                      pressure=CandidatePressure("eq", 1, 1),
                      question="主題：美國\n請分析政策及出口管制",
                      date_from=start, date_to=end, index="news_a",
                      source_ids=("bound-private-source",), axes=(1, 2),
                      min_evidence=2, min_sources=1, deadline=deadline,
                      authorize=authorize, assess=assess)
        with bind_arc_budget((other if mode == "wrong_arc" else arc, 1)):
            before = parent.snapshot()
            selection, advice = review_and_advise_ordinary(**kwargs)
            expected_calls = 0 if mode in (
                "wrong_arc", "wrong_round", "denied", "margin_lost") else 1
            assert len(calls) == expected_calls
            if mode == "positive":
                assert len(selection) == 4
                assert advice.reason == "consider_targeted_search"
                assert advice.target_axes == (2,)
            elif mode == "zero":
                assert selection is baseline
                assert advice.reason == "consider_changed_approach"
            elif mode == "completion_margin":
                assert len(selection) == 4
                assert advice.reason == "defer_budget_or_round"
            else:
                assert selection is baseline
                assert advice.reason == "unobserved"
            if mode in ("positive", "zero"):
                assert parent.snapshot() == before
            # A fresh invocation or a replacement ARC cannot replay a
            # previously claimed round even if its own model slot is free.
            if mode not in ("wrong_arc", "wrong_round"):
                again, replay = review_and_advise_ordinary(**kwargs)
                assert again is baseline and replay.reason == "unobserved"
                with bind_arc_budget((other, 1)):
                    again, replay = review_and_advise_ordinary(**dict(kwargs, arc=other))
                    assert again is baseline and replay.reason == "unobserved"
                assert len(calls) == expected_calls


def test_ordinary_gain_guides_actual_budgeted_planner_without_es():
    import json
    from dataclasses import replace
    from agent.adaptive_retrieval.arc_ordinary_gain_coordinator import review_and_plan_ordinary
    from agent.adaptive_retrieval.contracts import DateWindow, QueryConstraints, RoundEvidenceSummary
    from agent.adaptive_retrieval.planner import AdaptiveRetrievalPlanner
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget

    raw = _hit([
        _citation("美國 政策 出口管制 完整事件一", "E1"),
        _citation("美國 政策 出口管制 完整事件二", "E1"),
        _citation("美國 政策 出口管制 完整事件三", "E1"),
        _citation("美國 政策 已充分面向", "E1"),
        _citation("美國 出口管制 當日增補", "E1"),
    ], uuid="SYNTHETIC-PLAN", docid="private-plan-source")
    hits, _ = parse_es_hits([raw], query_for_snippet="美國 政策 出口管制",
                            config=EvidenceBuildConfig())
    question = "主題：美國\n請分析政策及出口管制"
    start = end = "2023-08-24"
    for mode in ("positive", "zero", "other_gap", "locked", "incomplete", "nonwide",
                 "sufficient", "wrong_scope", "unmapped", "denied_plan",
                 "revoked_plan", "bad_target", "stale_plan"):
        groups = [{"美國"}, {"政策"}, {"出口管制"}]
        counts = StrictSliceCounts()
        baseline = collect_snippets(hits, date_from=start, date_to=end,
                                    term_groups=groups, min_groups_required=None,
                                    arc_counts=counts)
        assert len(baseline) == 3
        now = [0.0]
        parent = RequestAdmissionBudget(total_seconds=180,
                                        generation_reserve_seconds=60,
                                        clock=lambda: now[0])
        assert parent.admit("round")
        deadline = time.monotonic() + 120
        arc = ArcRequestBudget(model_deadline_monotonic=deadline)
        constraints = QueryConstraints(
            question=question, event_date=DateWindow(start, end, "day", "explicit_user", start),
            analysis_date=DateWindow(), allowed_indexes=("news_a",),
            required_entities=("美國",), original_core_terms=("美國", "政策", "出口管制"),
            keyword_policy="user_locked" if mode == "locked" else "flexible")
        if mode == "wrong_scope":
            constraints = replace(constraints, allowed_indexes=("news_b",))
        # Independent fixture representing a completed request-wide ledger;
        # the bridge never constructs this from the local semantic counts.
        history = (RoundEvidenceSummary(
            number=1, search_terms=("美國", "政策", "出口管制"),
            verified_evidence=3, newly_verified_evidence=3, known_sources=1,
            missing_aspects=("出口管制", "其他缺口"),
            coverage_sufficient=mode == "sufficient", result_incomplete=mode == "incomplete",
            request_wide=mode != "nonwide"),)
        review_calls, planner_calls, grants = [], [], []

        def assess(request, timeout):
            review_calls.append(request)
            payload = json.loads(request.prompt.split("\n", 1)[1])
            labels = []
            for item in payload["rows"]:
                support = "當日增補" in item["text"] and mode != "zero"
                labels.append({"ordinal": item["ordinal"], "labels": [
                    "supports", "not_support" if support else "supports",
                    "supports" if support else "not_support"]})
            return json.dumps({"rows": labels})

        def authorize_plan(scope, records, prompt, system):
            assert scope is constraints and records is history
            grants.append(prompt)
            return mode != "denied_plan" and not (
                mode == "revoked_plan" and len(grants) > 1)

        def llm(prompt, *, system_prompt):
            planner_calls.append(prompt)
            payload = json.loads(prompt.split("\n", 1)[1])
            hint = payload["ordinary_gain_advisory_read_only"]
            assert hint["scope"] == "retained_slice_not_request_wide"
            assert hint["preferred_missing_aspects"] == ["出口管制"]
            assert hint["goal"] == ("try_alternative_terms" if mode == "zero"
                                    else "focus_remaining_support")
            assert payload["prior_rounds"][0]["verified_evidence"] == 3
            assert payload["prior_rounds"][0]["missing_aspects"] == ["出口管制", "其他缺口"]
            assert "private-plan-source" not in prompt and "當日增補" not in prompt
            if mode == "stale_plan":
                now[0] = 121.0
            return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                               "optional_terms": ["出口許可"],
                               "target_aspects": ["無關面向" if mode == "bad_target"
                                                  else "其他缺口" if mode == "other_gap"
                                                  else "出口管制"]})

        planner = AdaptiveRetrievalPlanner(llm)
        kwargs = dict(constraints=constraints, history=history, planner=planner,
                      axis_aspects=("政策", "未對應") if mode == "unmapped" else ("政策", "出口管制"),
                      authorize_plan=authorize_plan, parent=parent, arc=arc, round_number=1,
                      hits=hits, baseline=baseline, groups=groups, counts=counts,
                      pressure=CandidatePressure("eq", 1, 1), question=question,
                      date_from=start, date_to=end, index="news_a",
                      source_ids=("private-plan-source",), axes=(1, 2),
                      min_evidence=2, min_sources=1, deadline=deadline,
                      authorize=lambda _: True, assess=assess)
        with bind_arc_budget((arc, 1)):
            selection, advice, admission = review_and_plan_ordinary(**kwargs)
            early = mode in ("locked", "incomplete", "nonwide", "sufficient", "wrong_scope")
            assert len(review_calls) == (0 if early else 1)
            assert len(planner_calls) == (0 if early or mode in ("unmapped", "denied_plan") else 1)
            if early or mode == "unmapped":
                assert admission is None and parent.rounds_started == 1
            elif mode in ("positive", "zero", "other_gap"):
                assert admission.approved and admission.round_number == 2
                assert admission.plan.constraints is constraints
                assert parent.rounds_started == 2 and len(grants) == 2
                assert admission.plan.target_aspects == (
                    ("其他缺口",) if mode == "other_gap" else ("出口管制",))
            else:
                assert admission is not None and not admission.approved
                assert parent.rounds_started == 1
            assert len(selection) == (3 if early or mode == "zero" else 4)
            assert parent.snapshot().remaining_es_calls == (0 if mode == "stale_plan" else 24)
            # No second review or planner on the same parent round.
            before = (len(review_calls), len(planner_calls))
            review_and_plan_ordinary(**kwargs)
            assert (len(review_calls), len(planner_calls)) == before


def test_ordinary_pit_staging_never_converts_complete_batch_into_exact_total():
    import pytest
    from agent.es.arc_request_budget import ArcUnits
    from agent.es.evidence_core.arc_relax_shadow import prepare_low_volume_pilot

    raw = _hit([
        _citation("美國 政策 出口管制 完整事件", "E1"),
        _citation("美國 政策 年度候選", "E2"),
        _citation("美國 政策 當日增補", "E1"),
        _citation("美國 出口管制 當日增補", "E1"),
    ], uuid="SYNTHETIC-PIT-SLICE", docid="pit-slice-one")
    raw["_source"]["multidim_event_json"][0]["Event"][1].update(
        time_iso="2023", time_precision="year")
    outside = _hit([_citation("美國 出口管制 外部來源", "E1")],
                   uuid="SYNTHETIC-OUTSIDE", docid="pit-slice-two")
    hits, _ = parse_es_hits([raw, outside], query_for_snippet="美國 政策 出口管制",
                            config=EvidenceBuildConfig())
    groups = [{"美國"}, {"政策"}, {"出口管制"}]
    counts = StrictSliceCounts()
    baseline = collect_snippets(hits, date_from="2023-08-24", date_to="2023-08-24",
                                term_groups=groups, min_groups_required=None,
                                arc_counts=counts)
    assert len(baseline) == 1 and baseline[0].source_hit_ordinal == 0
    kwargs = dict(hits=hits, strict=baseline, groups=groups, counts=counts,
                  pressure=CandidatePressure(returned=len(hits)),
                  original_question="主題：美國\n請分析政策及出口管制",
                  date_from="2023-08-24", date_to="2023-08-24", allowed_years=None,
                  _retained_source_ordinals=frozenset({0}), _ordinary_probe_axes=(1, 2))
    # Existing ordinary exact-primary-total mode still rejects unknown total.
    old = ArcRequestBudget()
    with bind_arc_budget((old, 1)):
        observation, _, rows, status = prepare_low_volume_pilot(**kwargs)
        assert rows == () and status == "primary_or_scan_not_exhausted"
        assert observation["candidate_total"] is None
    # Private complete returned-slice staging is distinct; no model or IO.
    arc = ArcRequestBudget()
    with bind_arc_budget((arc, 1)):
        observation, _, rows, status = prepare_low_volume_pilot(
            **kwargs, _ordinary_complete_pit_batch=True)
        assert status == "pilot_candidate_prepared"
        assert observation["scope"] == "ordinary_complete_pit_slice_not_corpus_total"
        assert observation["candidate_total_relation"] == "unknown"
        assert observation["candidate_total"] is None
        assert len(rows) == 2
        assert all(row.source_hit_ordinal == 0 and row.weak_evidence for row in rows)
        assert all("當日增補" in row.text for row in rows)
        assert arc.snapshot()[0].llm_calls == arc.snapshot()[0].es_calls == 0
        assert arc.snapshot()[0].slices == 1
    # A flag is not a receipt; no mixed mode, fabricated exact total, partial
    # batch count, zero baseline, missing probe or unbounded source subset.
    for changes in (
            {"_complete_pit_batch": True},
            {"pressure": CandidatePressure("eq", 2, 2)},
            {"pressure": CandidatePressure(returned=1)},
            {"strict": []},
            {"_ordinary_probe_axes": None},
            {"_ordinary_gap_axes": (2,)},
            {"_retained_source_ordinals": None}):
        denied = ArcRequestBudget()
        with bind_arc_budget((denied, 1)):
            with pytest.raises(ValueError, match="invalid_ordinary_pit_scope"):
                prepare_low_volume_pilot(
                    **dict(kwargs, **changes), _ordinary_complete_pit_batch=True)
        assert denied.snapshot()[0] == ArcUnits()
