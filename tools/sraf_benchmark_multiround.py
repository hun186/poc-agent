"""Controlled true SRAF N-round pairs on the disposable benchmark index.

A already runs the real iterative planner/coverage loop. B additionally enables
selected ARC features. Both receive the same deterministic history-aware
proposal callback and independent text/date truth oracle. No real LLM, no
provider usage inference, no fake ES responses, no production activation.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from tools.sraf_retrieval_benchmark import _require, CLUSTER, SERVER_VERSION
from agent.adaptive_retrieval.arc_deep_pair_batch import run_journaled_batch
from agent.adaptive_retrieval.arc_deep_pair_journal import prepare_journal
from agent.adaptive_retrieval.arc_deep_paired_eval import _arm
from agent.adaptive_retrieval.contracts import QueryConstraints, DateWindow
from agent.adaptive_retrieval.coordinator import AdaptiveRequestCoordinator
from agent.adaptive_retrieval.evidence_ledger import _digest as _source_digest
from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
from agent.adaptive_retrieval.planner import AdaptiveRetrievalPlanner
from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
from agent.es.evidence_core.arc_private_json import _read_private

# Fixed, named policy under test. Not all ARC features and not tuned per case.
_FLAGS = ("hint", "candidate_expansion", "pressure_query", "feedback",
          "facet_feedback", "semantic_stop", "semantic_stagnation",
          "strategy_memory", "strategy_switch", "cost_choice",
          "stagnation_reconsideration")
_COORD = ("semantic_reuse", "evidence_relax", "a6_conditional_semantics")
# Same compatible ARC features on both sides of the cooperative-only pair.
# The original A/B pair remains unchanged and retains all its old flags.
_COOPERATIVE_FLAGS = ("hint", "feedback", "facet_feedback", "semantic_stop", "strategy_memory")
_CONFIG = {"rounds": 4, "max_es": 80, "max_planner": 3, "page_size": 50,
           "max_pages": 20, "semantic_cap": 512, "min_support": 4,
           "total_seconds": 300, "reserve_seconds": 15}
_ENV = {"SRAF_ARC_MODE": "shadow", "SRAF_ARC_STRATEGY": "shadow",
        "SRAF_ARC_DEEP_RESOURCE_METRICS": "shadow", "SRAF_ARC_BILINGUAL": "shadow",
        "SRAF_ARC_RELAX": "shadow", "SRAF_ARC_TIGHTEN": "shadow",
        "SRAF_ARC_GROUP_FREQUENCY": "off", "SRAF_ARC_DEEP_FREQUENCY": "off",
        "SRAF_ARC_REVIEW_DEEP": "off", "SRAF_EVIDENCE_RESCUE": "0",
        "SRAF_TOPIC_MATCH_ADAPTIVE": "off", "SRAF_EVIDENCE_SHARED_SOURCE_BUDGET": "0"}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                     separators=(",", ":")).encode("ascii")).hexdigest()


def proposal_callback(case, *, cooperative=False, follow_guidance=False):
    """Only query vocabulary and observed history; no relevant IDs or truth."""
    terms = tuple(case.expansion)
    # Capture only query-side inputs. The callback never retains the truth
    # object or a reference to relevant/wrong-date identities.
    core, entity = tuple(case.core_terms), case.entity
    concept_groups = tuple(getattr(case, "concept_groups", ()))

    def propose(prompt, *, system_prompt):
        payload = json.loads(prompt.split("\n", 1)[1])
        last = payload["prior_rounds"][-1]
        seen = {term.casefold() for row in payload["prior_rounds"] for term in row["search_terms"]}
        remaining = [term for term in terms if term.casefold() not in seen]
        missing = last["missing_aspects"]
        if not remaining or not missing:
            return json.dumps({"action": "stop", "reason_code": "NO_EXPECTED_GAIN",
                               "optional_terms": [], "target_aspects": []})
        # Experimental deterministic policy, not a model quality claim.
        # Given a breadth goal, try an alternative from the opposite end
        # of the predeclared vocabulary. Preserve every concept group.
        guidance = payload.get("cooperative_lexical_strategy", {}).get(
            "coverage_guidance_read_only", {})
        chosen = (remaining[-1] if cooperative and follow_guidance
                  and guidance.get("goal") in ("broaden_source_discovery",
                                               "discover_alternative_vocabulary")
                  else remaining[0])
        proposal = {"action": "search", "reason_code": "COVERAGE_GAP",
                    "optional_terms": [chosen], "target_aspects": missing}
        if cooperative:
            # Use only the question vocabulary, supplied alternatives and
            # observed history, never truth labels or candidate document IDs.
            # Keep the entity as a separate group. Topic expressions are
            # alternatives, not independent required concepts in these cases.
            selected = [t for t in terms if t.casefold() in seen or t == chosen]
            optional = [*core, *selected]
            groups = ([[t for t in group if t in optional] for group in concept_groups]
                      if concept_groups else [optional])
            proposal.update(optional_terms=optional,
                            replacement_core_terms=[entity],
                            replacement_term_groups=[[entity], *groups])
        return json.dumps(proposal, ensure_ascii=False)

    return propose


def truth_assessor(case, docs, facet):
    """One-passage synthetic truth; check both exact text and linked event day."""
    relevant = {d["rawInfo"]["content"] for d in docs if d["uuid"] in case.relevant}
    labels = {("entity", case.entity), ("aspect", facet)}

    def assess(target, passage):
        return ((target.kind, target.label) in labels and passage.date_iso == case.date
                and passage.text in relevant)

    return assess


def run_controlled_pairs(client, index, docs, cases, corpus_digest, *, cooperative=False,
                         challenge=False):
    # Only invoked after the disposable runner's node/index checks and write
    # block. Recheck before executing, never trust arbitrary configured hosts.
    info = client.info().body
    _require(info["cluster_name"] == CLUSTER and info["version"]["number"] == SERVER_VERSION
             and index.startswith("sraf-benchmark-"), "invalid_controlled_benchmark_scope")
    _require(client.indices.get_settings(index=index).body[index]["settings"]["index"]["blocks"]["write"]
             == "true", "benchmark_index_not_readonly")
    old = {k: os.environ.get(k) for k in _ENV}
    os.environ.update(_ENV)
    try:
        return _run(client, index, docs, cases, corpus_digest, cooperative=cooperative,
                    challenge=challenge)
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _run(client, index, docs, cases, corpus_digest, *, cooperative=False, challenge=False):
    attempts, observed = {}, {}
    flags = _COOPERATIVE_FLAGS if cooperative else _FLAGS
    policies = {
        arm: {**{key: cooperative or arm == "candidate" for key in (*flags, *_COORD)},
              **({"cooperative_lexical": arm == "candidate"} if cooperative else {})}
        for arm in ("baseline", "candidate")
    }
    known = {d["uuid"] for d in docs}
    for case in cases:
        for arm in ("baseline", "candidate"):
            advanced = cooperative or arm == "candidate"
            replace_lexical = cooperative and arm == "candidate"
            scope = QueryConstraints(
                question=case.question,
                event_date=DateWindow(case.date, case.date, "day", "explicit_user", case.date),
                analysis_date=DateWindow(), allowed_indexes=(index,),
                required_entities=(case.entity,), original_core_terms=case.core_terms)
            facet = " ".join(case.core_terms)
            budget = RequestAdmissionBudget(total_seconds=_CONFIG["total_seconds"],
                generation_reserve_seconds=_CONFIG["reserve_seconds"],
                max_rounds=_CONFIG["rounds"], max_es_calls=_CONFIG["max_es"],
                max_planner_calls=_CONFIG["max_planner"])
            planner = AdaptiveRetrievalPlanner(
                proposal_callback(case, cooperative=replace_lexical), max_rounds=_CONFIG["rounds"],
                **{"_arc_deep_" + key + "_enabled": advanced for key in flags},
                **({"_cooperative_lexical_enabled": True} if replace_lexical else {}))
            c = AdaptiveRequestCoordinator(constraints=scope, budget=budget, planner=planner,
                term_groups=((case.entity,), *((term,) for term in case.core_terms)),
                effective_terms=(case.entity, *case.core_terms),
                **{"_arc_deep_" + key + "_enabled": advanced for key in _COORD})
            e = RequestWideCoverageEvaluator(constraints=scope, target_aspects=(facet,),
                min_evidence_per_target=_CONFIG["min_support"],
                min_sources_per_target=_CONFIG["min_support"])
            key = (case.ordinal, arm)
            seen = set()
            observed[key] = seen

            def attest(plan, fetched, *, case=case, seen=seen, scope=scope):
                ids = {h["_id"] for h in fetched.hits}
                if (plan.constraints is not scope or plan.authorized_indexes != (index,)
                        or plan.branch_code != "CANONICAL_MAIN"
                        or fetched.query_plan_complete is not True
                        or len(ids) != len(fetched.hits) or not ids <= known
                        or ids & case.wrong_date
                        or any(h["_index"] != index or h["_source"]["uuid"] != h["_id"]
                               for h in fetched.hits)):
                    return False
                seen.update(ids)
                return True

            attempts[key] = dict(coordinator=c, constraints=scope, evaluator=e,
                authorized_indexes=(index,), es_client=client,
                semantic_assessor=truth_assessor(case, docs, facet),
                attest_whole_query_scope=attest, query_for_snippet=case.question,
                max_rounds=_CONFIG["rounds"], page_size=_CONFIG["page_size"],
                max_pages=_CONFIG["max_pages"], max_semantic_checks_per_round=_CONFIG["semantic_cap"])
    manifest = {"schema": "sraf_arc_deep_private_plan_v1",
        "snapshot_digest": corpus_digest,
        "common_config_digest": _digest([_CONFIG, _ENV,
            "controlled-cooperative-proposal-v1" if cooperative else "controlled-history-proposal-v1",
            "exact-text-date-truth-v1", *(
                ["challenge-v1-independent-concepts-and-source-identity"] if challenge else [])]),
        "baseline_policy_digest": _digest(policies["baseline"]),
        "candidate_policy_digest": _digest(policies["candidate"]),
        "cases": [{"case_ordinal": c.ordinal, "case_digest": _digest([c.question, c.date]),
                   "required_targets": 2} for c in cases]}

    def authorize(binding, supplied):
        key = (binding["case_ordinal"], binding["arm"])
        return (key in attempts and supplied["coordinator"] is attempts[key]["coordinator"]
                and supplied["es_client"] is client and supplied["authorized_indexes"] == (index,))

    with TemporaryDirectory(prefix="sraf-benchmark-") as tmp:
        directory = Path(tmp) / "journal"
        prepare_journal(manifest, directory)
        receipt = run_journaled_batch(directory, attempts=attempts, authorize=authorize,
                                      deadline=monotonic() + 240)
        rows = []
        for case in cases:
            row = {"case": case.ordinal, "truth_documents": len(case.relevant)}
            if challenge:
                row["scenario"] = case.scenario
            for arm in ("baseline", "candidate"):
                file = directory / ("%s-%03d-%s.json" % ("result", case.ordinal, arm))
                if not file.exists():
                    row[arm] = None
                    continue
                obs = _read_private(file)["observation"]
                validated = _arm(obs, 2)
                coverage = validated["coverage"]
                # Unique canonical semantic sources are labelled relevant by
                # the exact-text/day oracle; v1 uses one unique passage/doc.
                seen = observed[(case.ordinal, arm)]
                row[arm] = {"state": validated["state"],
                            "terminal_reason": obs["result"]["terminal_reason"] if obs["result"] else None,
                            "actual_strategies": [r["applied_strategy"] for r in obs["rounds"] or []],
                            "coverage": coverage, "resources": validated["metrics"],
                            "attested_retrieved_relevant_documents": len(seen & case.relevant),
                            "semantic_recall": (coverage["semantic_sources"] / len(case.relevant)
                                                if coverage is not None else None)}
                if cooperative:
                    coordinator = attempts[(case.ordinal, arm)]["coordinator"]
                    executed = coordinator._executed_lexical
                    # Actual completed, ledger-bound strategy readback, not
                    # merely a configured feature flag or model proposal.
                    if arm == "candidate":
                        _require(len(executed) == len(coordinator.history)
                                 and all(e.record is record for e, record in
                                         zip(executed, coordinator.history)),
                                 "cooperative_history_not_attested")
                        completed = sum(e.record.number > 1 for e in executed)
                    else:
                        _require(not executed, "unexpected_cooperative_history")
                        completed = 0
                    row[arm]["completed_cooperative_rounds"] = completed
                if coverage is not None:
                    _require(coverage["semantic_sources"] <= len(seen & case.relevant),
                             "truth_source_count_mismatch")
                    if challenge:
                        # Ground truth IDs never enter the planner. Independently
                        # attest every committed semantic source digest, not only
                        # an aggregate count that could hide a false positive.
                        evaluator = attempts[(case.ordinal, arm)]["evaluator"]
                        supported = {source for pairs in evaluator._support.values()
                                     for _, source in pairs}
                        relevant = {_source_digest((index, docid))
                                    for docid in seen & case.relevant}
                        false_count = len(supported - relevant)
                        row[arm]["semantic_false_positive_sources"] = false_count
                        _require(len(supported) == coverage["semantic_sources"]
                                 and not false_count, "semantic_source_identity_mismatch")
                        row[arm]["attested_retrieved_nonrelevant_documents"] = len(
                            seen - case.relevant)
            rows.append(row)
        inspection = receipt["inspection"]
        comparable = (receipt["status"] == "ALL_DECLARED_ATTEMPTS_RETURNED"
                      and inspection is not None
                      and inspection["evaluation"]["both_returned_observed_cases"] == len(cases))
        cooperative_observed = False
        if cooperative:
            entered = [row["candidate"] is not None
                       and row["candidate"]["completed_cooperative_rounds"] > 0
                       for row in rows]
            cooperative_observed = any(entered)
            # Original fixture intentionally requires execution in every case.
            # The challenge also includes already-sufficient and impossible
            # cases: a safe bounded stop is a valid comparable outcome.
            comparable = comparable and (cooperative_observed if challenge else all(entered))
        return {"scope": "actual_es_actual_loop_controlled_callbacks_not_real_llm",
                "policies": policies, "configuration": _CONFIG,
                "planner": ("controlled_history_aware_cooperative_partition_vs_optional_only"
                            if cooperative else "same_history_aware_fixed_vocabulary_callback"),
                "semantic_assessor": "independent_exact_text_and_event_date_truth",
                "same_write_blocked_synthetic_index": True,
                "llm_executed": False, "all_attempts_comparable": comparable,
                "batch_status": receipt["status"], "cases": rows,
                **({"challenge_suite": True,
                    "cooperative_execution_observed": cooperative_observed} if challenge else {}),
                "evaluation": inspection["evaluation"] if inspection is not None else None}
