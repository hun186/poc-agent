"""Isolated real ES gap-priority pairs; deterministic callbacks, synthetic truth.

Uses the frozen corpus, not production data or actual provider responses.
No production planner activation or claims about initial-report accuracy.
"""
from __future__ import annotations

import json
import os
from time import monotonic

from tools.sraf_retrieval_benchmark import _require, CLUSTER, SERVER_VERSION
from tools.sraf_benchmark_multiround import _ENV, _CONFIG, truth_assessor
from tools.sraf_benchmark_worker_pair import _CountedES
from agent.adaptive_retrieval.contracts import QueryConstraints, DateWindow
from agent.adaptive_retrieval.coordinator import AdaptiveRequestCoordinator
from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
from agent.adaptive_retrieval.evidence_ledger import _digest
from agent.adaptive_retrieval.initial_gap_priority import _rank_missing_positions
from agent.adaptive_retrieval.planner import AdaptiveRetrievalPlanner
from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
from agent.adaptive_retrieval.trusted_execution_loop import run_trusted_nround


def gap_proposal(entity, core, expansion, *, enabled, receipt,
                 cooperative=False, concept_groups=()):
    """No document labels/IDs or ES responses in closure; one term per plan.

    Fixed synthetic initial prior favors the topic aspect, not an estimate
    obtained from a real ordinary report. First replan only.
    """
    aspect = " ".join(core)
    vocabulary = dict(zip((entity, aspect), expansion))

    def propose(prompt, *, system_prompt):
        payload = json.loads(prompt.split("\n", 1)[1])
        history = payload["prior_rounds"]
        missing = tuple(history[-1]["missing_aspects"])
        seen = {t.casefold() for row in history for t in row["search_terms"]}
        if not missing:
            return json.dumps({"action": "stop", "reason_code": "NO_EXPECTED_GAIN",
                               "optional_terms": [], "target_aspects": []})
        data = payload["arc_advisory_read_only"]["missing_aspect_deficits"]
        _require(all(t in vocabulary for t in missing)
                 and [d["missing_aspect_position"] for d in data] == list(range(len(missing))),
                 "gap_pair_deficit_binding")
        deficits = tuple((d["additional_evidence_needed"],
                          d["additional_distinct_sources_needed"]) for d in data)
        initial = {aspect: (2, 2)} if enabled and len(history) == 1 else {}
        base, candidate = _rank_missing_positions(missing, deficits, initial)
        order = candidate if enabled else base
        chosen = next((missing[i] for i in order
                       if vocabulary[missing[i]].casefold() not in seen), None)
        receipt.append({"first_replan": len(history) == 1,
                        "ordering_changed": base != candidate,
                        "selected_position": missing.index(chosen) if chosen is not None else None})
        if chosen is None:
            return json.dumps({"action": "stop", "reason_code": "NO_EXPECTED_GAIN",
                               "optional_terms": [], "target_aspects": []})
        proposal = {"action": "search", "reason_code": "COVERAGE_GAP",
                    "optional_terms": [vocabulary[chosen]], "target_aspects": [chosen]}
        if cooperative:
            # Same lexical replacement as the existing controlled cooperative
            # benchmark. Initial priority may change order, not vocabulary,
            # concept boundaries, original question, date or required entity.
            selected = [t for t in expansion if t.casefold() in seen or t == vocabulary[chosen]]
            optional = [*core, *selected]
            groups = ([[t for t in group if t in optional] for group in concept_groups]
                      if concept_groups else [optional])
            proposal.update(optional_terms=optional,
                            replacement_core_terms=[entity],
                            replacement_term_groups=[[entity], *groups])
        return json.dumps(proposal, ensure_ascii=False)
    return propose


def run_initial_gap_pairs(client, index, docs, cases, *, cooperative=False):
    info = client.info().body
    _require(info["cluster_name"] == CLUSTER and info["version"]["number"] == SERVER_VERSION
             and index.startswith("sraf-benchmark-"), "invalid_controlled_benchmark_scope")
    _require(client.indices.get_settings(index=index).body[index]["settings"]["index"]["blocks"]["write"]
             == "true", "benchmark_index_not_readonly")
    old = {k: os.environ.get(k) for k in _ENV}
    os.environ.update(_ENV)
    try:
        known = {d["uuid"] for d in docs}
        pairs = []
        for case in cases:
            # Both arms use identical query flags, including candidate expansion.
            # Counterbalance order by case ordinal to reduce fixed warm-up bias.
            order = (False, True) if case.ordinal % 2 else (True, False)
            arms = {}
            for enabled in order:
                scope = QueryConstraints(
                    question=case.question,
                    event_date=DateWindow(case.date, case.date, "day", "explicit_user", case.date),
                    analysis_date=DateWindow(), allowed_indexes=(index,),
                    required_entities=(case.entity,), original_core_terms=case.core_terms)
                budget = RequestAdmissionBudget(
                    total_seconds=_CONFIG["total_seconds"],
                    generation_reserve_seconds=_CONFIG["reserve_seconds"],
                    max_rounds=_CONFIG["rounds"], max_es_calls=_CONFIG["max_es"],
                    max_planner_calls=_CONFIG["max_planner"])
                receipt, seen, violations = [], set(), []
                counts = dict(pit_open=0, search=0, pit_close=0)
                transport = _CountedES(client, index, known, case.wrong_date, counts, violations)
                planner = AdaptiveRetrievalPlanner(
                    gap_proposal(case.entity, case.core_terms, case.expansion,
                                 enabled=enabled, receipt=receipt, cooperative=cooperative,
                                 concept_groups=case.concept_groups),
                    max_rounds=_CONFIG["rounds"], _arc_deep_hint_enabled=True,
                    _arc_deep_candidate_expansion_enabled=not cooperative,
                    _cooperative_lexical_enabled=cooperative)
                c = AdaptiveRequestCoordinator(
                    constraints=scope, budget=budget, planner=planner,
                    term_groups=((case.entity,), *((term,) for term in case.core_terms)),
                    effective_terms=(case.entity, *case.core_terms))
                facet = " ".join(case.core_terms)
                evaluator = RequestWideCoverageEvaluator(
                    constraints=scope, target_aspects=(facet,),
                    min_evidence_per_target=_CONFIG["min_support"],
                    min_sources_per_target=_CONFIG["min_support"])
                oracle = truth_assessor(case, docs, facet)
                semantic = [0]

                def assess(target, passage):
                    semantic[0] += 1
                    return oracle(target, passage)

                def attest(plan, fetched):
                    ids = {h["_id"] for h in fetched.hits}
                    valid = (plan.constraints is scope and plan.authorized_indexes == (index,)
                             and plan.branch_code == "CANONICAL_MAIN"
                             and fetched.query_plan_complete is True
                             and len(ids) == len(fetched.hits) and ids <= known
                             and not ids & case.wrong_date)
                    if valid:
                        seen.update(ids)
                    return valid

                start = monotonic()
                result = run_trusted_nround(
                    coordinator=c, constraints=scope, evaluator=evaluator,
                    authorized_indexes=(index,), es_client=transport,
                    semantic_assessor=assess, attest_whole_query_scope=attest,
                    query_for_snippet=case.question, max_rounds=_CONFIG["rounds"],
                    page_size=_CONFIG["page_size"], max_pages=_CONFIG["max_pages"],
                    max_semantic_checks_per_round=_CONFIG["semantic_cap"])
                elapsed = round((monotonic() - start) * 1000, 3)
                _require(not violations and c.history and all(r.request_wide and not r.result_incomplete
                                                               for r in c.history)
                         and counts["pit_open"] == counts["pit_close"] == len(result.rounds)
                         and counts["pit_open"] + counts["search"] ==
                         _CONFIG["max_es"] - budget.snapshot().remaining_es_calls,
                         "gap_pair_execution")
                support = {src for pairs_ in evaluator._support.values() for _, src in pairs_}
                truth = {_digest((index, docid)) for docid in case.relevant}
                _require(support <= truth and support <= {_digest((index, docid)) for docid in seen},
                         "semantic_source_identity_mismatch")
                projection = {row.pair: row for row in result._report_rows}
                _require(all(row.doc_id in case.relevant for row in projection.values()),
                         "gap_pair_projection")
                completed_cooperative = 0
                if cooperative:
                    executed = c._executed_lexical
                    _require(len(executed) == len(c.history)
                             and all(x.record is row for x, row in zip(executed, c.history)),
                             "cooperative_history_not_attested")
                    completed_cooperative = sum(x.record.number > 1 for x in executed)
                arms[enabled] = (
                    {"rounds": len(result.rounds), "termination": c.safe_progress()["termination"],
                     "es_admissions": counts["pit_open"] + counts["search"], **counts,
                     "planner_callbacks": len(receipt), "semantic_callbacks": semantic[0],
                     "elapsed_ms": elapsed, "semantic_sources": len(support),
                     "semantic_recall": len(support) / len(truth),
                     "canonical_report_rows": len(projection),
                     "first_replan": receipt[0] if receipt else None,
                     **({"completed_cooperative_rounds": completed_cooperative} if cooperative else {})},
                    c.history[0], projection, support)
            a, a_first, a_projection, a_support = arms[False]
            b, b_first, b_projection, b_support = arms[True]
            _require(a_first == b_first, "gap_pair_first_round_mismatch")
            comparable = a["termination"] == b["termination"] == "SUFFICIENT"
            pairs.append({"case": case.ordinal, "scenario": case.scenario,
                          "baseline": a, "candidate": b,
                          "first_round_parity": True,
                          "both_sufficient": comparable,
                          "same_supported_sources": a_support == b_support,
                          "exact_report_projection_parity":
                              a_projection == b_projection if comparable else None})
        return {"scope": "real_es_synthetic_corpus_deterministic_gap_planner",
                "lexical_strategy": "cooperative" if cooperative else "optional_only",
                "initial_prior": "synthetic_fixed_topic_gap_not_actual_initial",
                "same_read_only_index": True, "actual_llm": False,
                "production_activation": False, "cases": pairs,
                "first_replan_order_changed_cases": sum(
                    bool(p["candidate"]["first_replan"] and
                         p["candidate"]["first_replan"]["ordering_changed"]) for p in pairs),
                "equivalent_sufficient_projection_pairs": sum(
                    p["exact_report_projection_parity"] is True for p in pairs)}
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
