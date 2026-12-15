"""Real disposable ES ordinary-loop pairs; deterministic synthetic oracles.

Separate small multi-passage corpus. Existing corpus/benchmarks unchanged.
No provider calls, production endpoints, live data, new authority or positive
efficacy requirement. Both arms use the same actual trusted-loop executor.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, replace
import hashlib
import json
import os
from time import monotonic
import uuid

from elasticsearch import helpers

from agent.adaptive_retrieval.contracts import DateWindow, QueryConstraints
from agent.adaptive_retrieval.coordinator import AdaptiveRequestCoordinator
from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
from agent.adaptive_retrieval.evidence_ledger import _digest, _project_built_evidence
from agent.adaptive_retrieval.planner import AdaptiveRetrievalPlanner
from agent.adaptive_retrieval.private_semantic_binding import prepare_private_semantic_grant
from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
from agent.adaptive_retrieval.trusted_execution_loop import (
    TrustedNroundExecutionError, _OrdinaryPITPilot, run_trusted_nround,
)
from agent.adaptive_retrieval.worker_scope_binding import WorkerScopeBinding
from agent.es.mock_es_client import MAPPING, MOCK_INDEX
from agent.es.evidence_core.builder import build_hits_and_evidence
from agent.es.evidence_core.models import EvidenceBuildConfig
from agent.es.evidence_core.snippet import build_evidence_snippet
from agent.es.evidence_core.topic_match import match_topic
from agent.es.evidence_core.parser import parse_es_hits
from api.services.report_job_store import ReportJob
from tools.sraf_benchmark_corpus import _doc
from tools.sraf_benchmark_worker_pair import _CountedES
from tools.sraf_retrieval_benchmark import CLUSTER, SERVER_VERSION, _require


VERSION = "sraf-ordinary-pit-multipassage-v1"
SCENARIOS = ("positive", "zero", "uncertain", "sufficient", "sparse")
_CORE = ("政策", "出口管制")
_ASPECTS = ("附帶影響", *_CORE)
_VOCAB = (("附帶影響", ("供應鏈影響", "產業調整")),
          ("政策", ("行政措施", "政策修訂")),
          ("出口管制", ("出口許可", "貿易限制")))
_ENV = {"SRAF_ARC_MODE": "off", "SRAF_EVIDENCE_RESCUE": "0",
        "SRAF_TOPIC_MATCH_ADAPTIVE": "off", "SRAF_EVIDENCE_SHARED_SOURCE_BUDGET": "0",
        "SRAF_ARC_GROUP_FREQUENCY": "off", "SRAF_ARC_DEEP_FREQUENCY": "off",
        "SRAF_ARC_REVIEW_DEEP": "off", "SRAF_STRUCTURED_FIELD_EXPANSION": "off"}


@dataclass(frozen=True, repr=False)
class _Case:
    ordinal: int
    scenario: str
    entity: str
    date: str
    question: str
    ids: frozenset[str]
    wrong: frozenset[str]
    # Separate authored exact text truth; never indexed or passed to planner.
    truth: dict = field(repr=False)


def generate_ordinary_pit_fixture():
    docs, cases = [], []
    for ordinal, scenario in enumerate(SCENARIOS, 1):
        entity = ("青岬區", "白杉區", "星湖區", "石泉區", "霧林區")[ordinal - 1]
        date = f"2025-11-{ordinal + 10:02d}"
        question = f"主題：{entity}\n分析政策、出口管制及附帶影響"
        truth, ids, wrong = {}, set(), set()
        strict_labels = ("supports", "supports" if scenario == "sufficient" else "not_support",
                         "supports", "supports" if scenario == "sufficient" else
                         "uncertain" if scenario == "uncertain" else "not_support")
        # Truth order is entity, other effect, policy, export control.
        # At most three passages per document: match the existing inner_hits
        # cap rather than manufacture coverage beyond actual parser input.
        strict = [(f"{entity}政策與出口管制：公告行政流程第{i}項。", strict_labels)
                  for i in range(1, 4)]
        if scenario == "sufficient":
            strict = [(f"{entity}政策與出口管制：核准第{i}批出口許可，供應鏈延遲。", strict_labels)
                      for i in range(1, 4)]
        candidate = (
            f"{entity}出口管制：設備出口須先取得許可。",
            ("supports", "not_support", "not_support", "supports"))
        if scenario in ("zero", "uncertain"):
            candidate = (
                f"{entity}出口管制：只提及課程名稱，實際措施未確認。",
                ("supports", "not_support", "not_support",
                 "uncertain" if scenario == "uncertain" else "not_support"))
        policy = (f"{entity}政策：公布行政流程補充說明。",
                  ("supports", "not_support", "supports", "not_support"))

        def add(rows, event_date, *, wrong_date=False):
            identity = f"ordinary-pit-{ordinal}-{len(ids) + len(wrong) + 1}"
            texts = [text for text, _ in rows]
            doc = _doc(identity, entity, " ".join(texts), entity, event_date, date, len(docs))
            block = doc["multidim_event_json"][0]
            block["evidence_snippets"] = [
                {"event_ids": ["E1"], "source_id": identity,
                 "paragraph_id": f"P{i}", "text": text}
                for i, text in enumerate(texts, 1)]
            docs.append(doc)
            if wrong_date:
                wrong.add(identity)
            else:
                ids.add(identity)
                for text, labels in rows:
                    _require(text not in truth, "ordinary_pit_fixture_duplicate")
                    truth[text] = (identity, labels)

        if scenario == "sparse":
            add([strict[0], candidate], date)
        else:
            add([strict[0], strict[1], candidate], date)
            add([strict[2], policy], date)
        # Same subject and two axes, but no strict retained passage: never
        # admit this source through same-source ordinary A6 relaxation.
        outside = (f"{entity}出口管制：外部來源另有出口許可公告。",
                   ("supports", "not_support", "not_support", "supports"))
        add([outside], date)
        # Article date matches; event date does not. Do not label as truth.
        add([strict[0]], "2024-01-15", wrong_date=True)
        cases.append(_Case(ordinal, scenario, entity, date, question,
                           frozenset(ids), frozenset(wrong), truth))
    encoded = json.dumps([VERSION, docs, [
        (c.ordinal, c.scenario, c.question, c.date, sorted(c.ids), sorted(c.wrong), c.truth)
        for c in cases]], sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return docs, tuple(cases), hashlib.sha256(encoded.encode("ascii")).hexdigest()


LEXICAL_VERSION = "sraf-ordinary-pit-lexical-v1"


def generate_ordinary_lexical_fixture():
    """New corpus only; distinct vocabulary may or may not alter full PIT retrieval."""
    original, cases, _ = generate_ordinary_pit_fixture()
    selected = cases[:2]
    ids = set().union(*(case.ids | case.wrong for case in selected))
    docs = [d for d in original if d["uuid"] in ids]
    result = []
    for case in selected:
        truth, valid, wrong = dict(case.truth), set(case.ids), set(case.wrong)
        positive = case.scenario == "positive"
        for i, term in enumerate(("出口許可", "貿易限制"), 1):
            identity = f"ordinary-lexical-{case.ordinal}-{i}"
            text = (f"{case.entity}{term}：第{i}批設備申請遭駁回，供應鏈延遲。"
                    if positive else f"{case.entity}{term}：第{i}場課程預告，無實際措施。")
            labels = ("supports", "supports", "not_support", "supports") if positive else (
                "supports", "not_support", "not_support", "not_support")
            docs.append(_doc(identity, case.entity, text, case.entity, case.date, case.date, len(docs)+100))
            valid.add(identity)
            truth[text] = (identity, labels)
            wrong_id = identity + "-date"
            docs.append(_doc(wrong_id, case.entity, text, case.entity, "2024-01-15", case.date, len(docs)+100))
            wrong.add(wrong_id)
        result.append(replace(case, scenario="lexical_opportunity" if positive else "lexical_negative",
                              ids=frozenset(valid), wrong=frozenset(wrong), truth=truth))
    encoded = json.dumps([LEXICAL_VERSION, docs, [
        (c.ordinal, c.scenario, c.question, c.date, sorted(c.ids), sorted(c.wrong), c.truth)
        for c in result]], sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return docs, tuple(result), hashlib.sha256(encoded.encode("ascii")).hexdigest()


class _IdentityCountedES(_CountedES):
    """Capture actual returned IDs per PIT; preserve existing transport checks."""
    def __init__(self, client, index, known, wrong, counts, violations, rounds):
        super().__init__(client, index, known, wrong, counts, violations)
        self.rounds = rounds

    def options(self, **kwargs):
        return _IdentityCountedES(self.client.options(**kwargs), self.index, self.known,
                                  self.wrong, self.counts, self.violations, self.rounds)

    def open_point_in_time(self, **kwargs):
        response = super().open_point_in_time(**kwargs)
        self.rounds.append(set())
        return response

    def search(self, **kwargs):
        response = super().search(**kwargs)
        self.rounds[-1].update(hit["_id"] for hit in response.body["hits"]["hits"])
        return response


def _identity_delta(first, final, other_final):
    """Counts only; set difference detects equal-count substitutions."""
    return {"first": len(first), "final": len(final),
            "new_after_first": len(final - first),
            "only_this_arm_final": len(final - other_final)}


def _pair_identity_metrics(a, b):
    """Compare completed arms only, never infer gain from callback counts."""
    if any(not r.get("complete") for r in (a, b)):
        return None
    def counts(x, y):
        return {
            "returned_sources": _identity_delta(x["first_sources"], x["final_sources"], y["final_sources"]),
            "per_target_canonical_pairs": [
                _identity_delta(first, final, other)
                for first, final, other in zip(x["first_support"], x["final_support"], y["final_support"])
            ],
        }
    return {"first_source_parity": a["first_sources"] == b["first_sources"],
            "first_canonical_pair_parity": a["first_support"] == b["first_support"],
            "final_source_parity": a["final_sources"] == b["final_sources"],
            "final_canonical_pair_parity": a["final_support"] == b["final_support"],
            "baseline": counts(a, b), "candidate": counts(b, a)}


def _stage_counts(expected, returned, parsed, assessed, approved, committed_sources):
    """Counts for one independent target's exact authored text/source pairs.

    Parser is a separate replay of the same completed raw hits. Assessed and
    approved are observed actual scalar callbacks, not replayed oracle calls.
    Final committed metric is explicitly source-level, not exact text identity.
    """
    returned = expected & returned
    parsed = expected & parsed
    assessed = expected & assessed
    approved = expected & approved
    return {
        "authored": len(expected),
        "returned_exact_source_text": len(returned),
        "parser_replay_exact_source_text": len(parsed),
        "actual_semantic_exact_text_assessed": len(assessed),
        "actual_semantic_exact_text_approved": len(approved),
        "final_supported_authored_sources": len({source for source, _ in expected} & committed_sources),
        "returned_not_parsed": len(returned - parsed),
        "parsed_not_assessed": len(parsed - assessed),
        "assessed_not_approved": len(assessed - approved),
    }


def _lexical_stage_diagnostic(case, result, index, target_names, semantic_receipts, support):
    # Only the fixed synthetic fixture's newly authored singleton sources.
    # Do not confuse same text in a wrong-date document with an eligible hit.
    lexical = {(identity, text): labels for text, (identity, labels) in case.truth.items()
               if identity.startswith("ordinary-lexical-")}
    returned, parsed = set(), set()
    for round_result in result.rounds:
        hits = list(round_result.hits)
        for hit in hits:
            for block in hit["_source"]["multidim_event_json"]:
                for snippet in block["evidence_snippets"]:
                    returned.add((hit["_id"], snippet["text"]))
        # _ENV forces shared source budget off, matching the builder's
        # default EvidenceBuildConfig. This replay is outside timed retrieval.
        out, _ = parse_es_hits(deepcopy(hits), query_for_snippet=case.question,
                               config=EvidenceBuildConfig())
        for doc in out:
            _require(0 <= doc.source_hit_ordinal < len(hits), "ordinary_pit_source_violation")
            for citation in doc.citations:
                parsed.add((hits[doc.source_hit_ordinal]["_id"], citation.text))
    # Single-source unique text in this fixture, not a generic provenance
    # inference; validate the exact fixture binding before attributing callbacks.
    _require(len(lexical) == 2 and len({t for _, t in lexical}) == len(lexical)
             and len({i for i, _ in lexical}) == len(lexical), "ordinary_pit_truth_violation")
    targets = []
    for position, label in enumerate(target_names):
        assessed, approved = set(), set()
        for identity, text in lexical:
            verdicts = semantic_receipts.get((label, text), set())
            if verdicts:
                assessed.add((identity, text))
            if True in verdicts:
                approved.add((identity, text))
        committed = {identity for identity, _ in lexical
                     if _digest((index, identity)) in {s for _, s in support[position]}}
        positive = {key for key, labels in lexical.items() if labels[position] == "supports"}
        negative = {key for key, labels in lexical.items() if labels[position] == "not_support"}
        _require(not (approved & negative) and not ({i for i, _ in negative} & committed),
                 "ordinary_pit_truth_violation")
        targets.append({
            "target_position": position,
            "positive": _stage_counts(positive, returned, parsed, assessed, approved, committed),
            "negative": _stage_counts(negative, returned, parsed, assessed, approved, committed),
        })
    return {"scope": "synthetic_exact_text_actual_callbacks_parser_replay",
            "parser_replayed_after_timing": True, "targets": targets}


def _lexical_group_variants(entity):
    """Frozen query-side hypotheses; independent of authored truth and hits."""
    vocabulary = dict(_VOCAB)
    export = {"出口管制", *vocabulary["出口管制"]}
    return (
        ("original", [{entity}, {"政策"}, {"出口管制"}]),
        ("grouped_aliases", [{entity}, {"政策", *vocabulary["政策"]}, export]),
        ("entity_export_facet", [{entity}, set(export)]),
    )


def _lexical_group_counterfactual(case, hits, index):
    """Replay the existing builder/projection on the SAME first-round hits.

    No coordinator, semantic callback, witness, ledger commit, or report
    handoff. Independent labels describe potential assessment candidates,
    not approved evidence. Output contains counts only.
    """
    truth = {(identity, text): labels for text, (identity, labels) in case.truth.items()}
    lexical = {key for key in truth if key[0].startswith("ordinary-lexical-")}
    positives = {key for key in lexical if truth[key][3] == "supports"}
    negatives = {key for key in lexical if truth[key][3] == "not_support"}
    _require(len(lexical) == 2 and positives | negatives == lexical
             and not positives & negatives, "ordinary_pit_truth_violation")
    _require(all(h["_index"] == index and h["_id"] in case.ids
                 for h in hits), "ordinary_pit_source_violation")
    parsed, _ = parse_es_hits(deepcopy(hits), query_for_snippet=case.question,
                              config=EvidenceBuildConfig())
    dated = {}
    for doc in parsed:
        ordinal = doc.source_hit_ordinal
        _require(0 <= ordinal < len(hits), "ordinary_pit_source_violation")
        for citation in doc.citations:
            key = (hits[ordinal]["_id"], citation.text)
            row = build_evidence_snippet(doc, citation, date_from=case.date, date_to=case.date)
            if row is not None:
                dated[key] = (row, doc)
    variants, original = {}, None
    for name, groups in _lexical_group_variants(case.entity):
        strict = {key for key, (row, doc) in dated.items()
                  if match_topic(row.text, doc.subject, doc.article_title, groups)[0]}
        _, rows, _ = build_hits_and_evidence(
            deepcopy(hits), date_from=case.date, date_to=case.date,
            effective_terms=sorted(set().union(*groups)), term_groups=groups,
            query_for_snippet=case.question, original_question=case.question,
            include_source_hit_ordinal=True)
        built = set()
        for row in rows:
            ordinal = row.get("__sraf_source_hit_ordinal")
            _require(type(ordinal) is int and 0 <= ordinal < len(hits),
                     "ordinary_pit_source_violation")
            built.add((hits[ordinal]["_id"], row["text"]))
        # Existing canonical projection, explicitly incomplete/uncommittable.
        private = {}
        observation = _project_built_evidence(
            hits, rows, date_from=case.date, date_to=case.date,
            complete=False, private_evidence=private)
        sources = {_digest((index, hit["_id"])): hit["_id"] for hit in hits}
        canonical = {(sources[pair[1]], passage.text) for pair, passage in private.items()}
        _require(not observation.complete and canonical <= built
                 and all(p.date_iso == case.date for p in private.values())
                 and all(source in case.ids for source, _ in canonical),
                 "ordinary_pit_truth_violation")
        if original is None:
            original = canonical
        variants[name] = {
            "all_builder_source_text_pairs": len(built),
            "all_canonical_source_text_pairs": len(canonical),
            "canonical_added_vs_original": len(canonical - original),
            "canonical_removed_vs_original": len(original - canonical),
            "lexical_positive": {
                "authored": len(positives), "date_eligible": len(positives & dated.keys()),
                "strict_topic_eligible": len(positives & strict),
                "builder": len(positives & built), "canonical": len(positives & canonical),
            },
            "lexical_negative": {
                "authored": len(negatives), "date_eligible": len(negatives & dated.keys()),
                "strict_topic_eligible": len(negatives & strict),
                "builder": len(negatives & built), "canonical": len(negatives & canonical),
            },
            "canonical_export_truth_positive": sum(
                truth.get(key, ("", "", "", ""))[3] == "supports" for key in canonical),
            "canonical_export_truth_negative": sum(
                truth.get(key, ("", "", "", ""))[3] == "not_support" for key in canonical),
            "canonical_export_truth_unclassified": sum(
                truth.get(key, ("", "", "", ""))[3] not in ("supports", "not_support")
                for key in canonical),
        }
    return {"scope": "first_round_fixed_hits_offline_uncommitted",
            "actual_provider_calls": 0, "ledger_committed": False,
            "variants": variants}


def _lexical_policy_tradeoffs(cases):
    """Aggregate one matched receipt per case, not both outer PIT arms.

    Arithmetic over already executed controlled experiments. Not a new
    integrated runtime, provider estimate, report-quality or rollout gate.
    Refuse incomplete or unequal paired receipts rather than treat as zero.
    """
    if (len(cases) != 2 or {p["scenario"] for p in cases} !=
            {"lexical_opportunity", "lexical_negative"} or
            not all(p["comparable"] and p["facet_semantic_pair"]["baseline"] is not None
                    and p["facet_semantic_pair"]["baseline"] ==
                        p["facet_semantic_pair"]["candidate"] for p in cases)):
        return None
    receipts = [p["facet_semantic_pair"]["baseline"] for p in cases]
    _require(all(not r["ledger_committed"] and not r["request_wide_attested"]
                 and r["actual_provider_calls"] == 0 for r in receipts),
             "ordinary_pit_truth_violation")
    original = sum(r["variants"]["original"]["scalar_callbacks"] for r in receipts)
    full = sum(r["verdict_reuse"]["original_plus_full_facet_controlled_verdicts"]
               for r in receipts)
    reuse = sum(r["verdict_reuse"]["original_plus_reuse_facet_controlled_verdicts"]
                for r in receipts)
    available_positive = sum(r["new_both_approved_pairs"] for r in receipts)
    available_pairs = sum(r["new_candidate_pairs"] for r in receipts)
    _require(full >= reuse >= original, "ordinary_pit_truth_violation")
    rows = {
        "full_replay": {"total_controlled_checks": full, "new_approved_pairs": available_positive,
                        "new_unassessed_pairs": 0, "forgone_reference_positive_pairs": 0},
        "exact_reuse": {"total_controlled_checks": reuse, "new_approved_pairs": available_positive,
                        "new_unassessed_pairs": 0, "forgone_reference_positive_pairs": 0},
    }
    for name in ("one_source", "two_sources", "one_pair_budget"):
        stops = [r["deficit_stop_replay"][name] for r in receipts]
        tested = sum(s["new_pairs_tested"] for s in stops)
        approved = sum(s["new_pairs_approved"] for s in stops)
        unassessed = sum(s["new_pairs_unassessed"] for s in stops)
        forgone = sum(s["unassessed_pairs_positive_in_reference"] for s in stops)
        checks = sum(s["fresh_controlled_checks"] for s in stops)
        _require(tested + unassessed == available_pairs and approved + forgone == available_positive
                 and checks == 2 * tested
                 and all(s["baseline_support_preserved"] and not s["ledger_committed"]
                         and not s["request_wide_attested"] for s in stops),
                 "ordinary_pit_truth_violation")
        rows[name] = {
            "total_controlled_checks": original + checks,
            "new_approved_pairs": approved, "new_unassessed_pairs": unassessed,
            "forgone_reference_positive_pairs": forgone,
            "local_minimum_parity_cases": sum(s["minimum_attainment_parity"] for s in stops),
            "local_minimum_missed_cases": sum(s["exhaustive_local_facet_minimum_met"]
                                            and not s["local_facet_minimum_met"] for s in stops),
        }
    for row in rows.values():
        row["controlled_checks_saved_vs_full_replay"] = full - row["total_controlled_checks"]
    return {"schema": "sraf_lexical_policy_tradeoff_v1",
            "scope": "arithmetic_over_matched_offline_replays_not_integrated_execution",
            "case_count": len(receipts), "original_controlled_checks": original,
            "reference_new_pairs": available_pairs,
            "reference_new_positive_pairs": available_positive,
            "actual_provider_calls": 0, "actual_llm_quality_measured": False,
            "report_quality_measured": False, "production_ready": False, "policies": rows}


def _offline_verdict_key(scope, target, passage, pair):
    """Exact inputs for one fixed, request-local deterministic fixture only."""
    return (id(scope), target.kind, target.label, pair, passage.text,
            passage.date_iso, passage.matched_event_times, passage.event_ids)


def _offline_facet_prefix(baseline, candidates, assess, *, min_evidence, min_sources, max_pairs):
    """Offline candidate-only schedule; never commits or grants a witness.

    Prioritize distinct sources without reading unseen truth. Two checks per
    attempted pair, supplied by the caller. Unseen rows remain unassessed.
    """
    _require(type(min_evidence) is int and 1 <= min_evidence <= 20
             and type(min_sources) is int and 1 <= min_sources <= 10
             and type(max_pairs) is int and 0 <= max_pairs <= 8,
             "ordinary_pit_truth_violation")
    accepted, pending = set(baseline), set(candidates) - set(baseline)
    tested, rejected = set(), set()

    def sufficient():
        return (len({e for e, _ in accepted}) >= min_evidence
                and len({s for _, s in accepted}) >= min_sources)

    while pending and not sufficient() and len(tested) < max_pairs:
        seen_sources = {s for _, s in accepted}
        pair = min(pending, key=lambda p: (p[1] in seen_sources, p))
        verdict = assess(pair)
        _require(type(verdict) is bool, "ordinary_pit_truth_violation")
        pending.remove(pair)
        tested.add(pair)
        (accepted if verdict else rejected).add(pair)
    return accepted, tested, rejected, pending, (
        "MINIMUM_MET" if sufficient() else "PAIR_CAP" if pending else "CANDIDATES_EXHAUSTED")


def _offline_facet_stop_receipt(case, observed, baseline_approved, new, exhaustive_approved,
                               *, min_sources, max_pairs):
    """Independent controlled prefix replay, compared to full reference grant.

    Only the existing offline grant's exact canonical identities are eligible.
    The prefix does not inspect full-grant verdicts to choose its next pair.
    Full reference is used AFTER selection to validate outcome and quantify
    forgone support. This does not test production semantic or commit paths.
    """
    checks = 0
    def assess(pair):
        nonlocal checks
        identity, text = observed[pair]
        authored_identity, labels = case.truth[text]
        _require(identity == authored_identity, "ordinary_pit_truth_violation")
        checks += 2
        return labels[0] == "supports" and labels[3] == "supports"

    accepted, tested, rejected, pending, reason = _offline_facet_prefix(
        baseline_approved, new, assess, min_evidence=2,
        min_sources=min_sources, max_pairs=max_pairs)
    full = baseline_approved | exhaustive_approved
    full_sufficient = (len({e for e, _ in full}) >= 2
                       and len({s for _, s in full}) >= min_sources)
    _require(accepted == baseline_approved | (tested & exhaustive_approved)
             and rejected == tested - exhaustive_approved
             and tested | pending == new and not tested & pending
             and checks == 2 * len(tested)
             and checks <= 2 * max_pairs,
             "ordinary_pit_truth_violation")
    return {
        "min_evidence": 2, "min_sources": min_sources, "pair_cap": max_pairs,
        "termination": reason, "local_facet_minimum_met": reason == "MINIMUM_MET",
        "exhaustive_local_facet_minimum_met": full_sufficient,
        "minimum_attainment_parity": (reason == "MINIMUM_MET") == full_sufficient,
        "new_pairs_available": len(new), "new_pairs_tested": len(tested),
        "new_pairs_approved": len(tested & exhaustive_approved),
        "new_pairs_rejected": len(rejected), "new_pairs_unassessed": len(pending),
        "unassessed_pairs_positive_in_reference": len(pending & exhaustive_approved),
        "fresh_controlled_checks": checks,
        "exhaustive_new_pair_controlled_checks": 2 * len(new),
        "distinct_accepted_sources": len({s for _, s in accepted}),
        "baseline_support_preserved": baseline_approved <= accepted,
        "request_wide_attested": False, "ledger_committed": False,
    }


def _lexical_facet_semantic_pair(case, hits, index, *, max_checks=16):
    """Offline grant comparison on the same complete synthetic PIT hit chain.

    Full replay of both variant pools, including baseline rows. Count every
    scalar callback; no claim of incremental-only provider cost. These
    synthetic grants never become request-wide attestations or committed
    witnesses. Both entity and intended facet must independently approve
    each proposed supplement, not merely one target.
    """
    _require(all(h["_index"] == index and h["_id"] in case.ids for h in hits),
             "ordinary_pit_source_violation")
    scope = QueryConstraints(
        question=case.question,
        event_date=DateWindow(case.date, case.date, "day", "explicit_user", case.date),
        analysis_date=DateWindow(), allowed_indexes=(index,),
        required_entities=(case.entity,), original_core_terms=(case.entity, *_CORE))
    sources = {_digest((index, h["_id"])): h["_id"] for h in hits}
    groups = dict(_lexical_group_variants(case.entity))
    variants, pairs = {}, {}
    baseline_verdicts, witness_sets = {}, {}
    for name in ("original", "entity_export_facet", "facet_reuse"):
        group_name = "entity_export_facet" if name == "facet_reuse" else name
        evaluator = RequestWideCoverageEvaluator(
            constraints=scope, target_aspects=("出口管制",),
            min_evidence_per_target=2, min_sources_per_target=1)
        calls, observed = [], {}
        fresh_checks, reused_checks = 0, 0

        def assess_pair(target, passage, pair):
            nonlocal fresh_checks, reused_checks
            calls.append((target, pair))
            _require(len(calls) <= max_checks and pair[1] in sources
                     and passage.date_iso == case.date, "ordinary_pit_truth_violation")
            row = case.truth.get(passage.text)
            key = (sources[pair[1]], passage.text)
            _require(row is not None and row[0] == key[0]
                     and target in evaluator.targets, "ordinary_pit_truth_violation")
            _require(any(target is t for t in evaluator.targets),
                     "ordinary_pit_truth_violation")
            _require(pair not in observed or observed[pair] == key,
                     "ordinary_pit_truth_violation")
            observed[pair] = key
            cache_key = _offline_verdict_key(scope, target, passage, pair)
            if name == "facet_reuse" and cache_key in baseline_verdicts:
                reused_checks += 1
                return baseline_verdicts[cache_key]
            fresh_checks += 1
            position = 0 if target is evaluator.targets[0] else 3
            verdict = row[1][position] == "supports"
            if name == "original":
                _require(cache_key not in baseline_verdicts, "ordinary_pit_truth_violation")
                baseline_verdicts[cache_key] = verdict
            return verdict

        def unused_scalar(*args):
            raise AssertionError("expected exact pair assessor")

        grant = prepare_private_semantic_grant(
            constraints=scope, evaluator=evaluator, es_hits=deepcopy(hits),
            term_groups=groups[group_name], effective_terms=sorted(set().union(*groups[group_name])),
            query_for_snippet=case.question, complete=True, assessor=unused_scalar,
            _pair_assessor=assess_pair, max_semantic_checks=max_checks)
        _require(set(observed) == grant.observation.evidence_source_pairs
                 and len(calls) == len(observed) * 2
                 and len(set(calls)) == len(calls)
                 and all(not v for v in evaluator._support.values())
                 and evaluator._rounds == 0, "ordinary_pit_truth_violation")
        approved = [set(), set()]
        for witness in grant.witnesses:
            pair = (witness.evidence_digest, witness.source_digest)
            _require(pair in observed and grant.semantic_verifier(
                evaluator.targets[witness.target_index], witness), "ordinary_pit_truth_violation")
            approved[witness.target_index].add(pair)
        both = approved[0] & approved[1]
        # Independently verify both soundness and completeness on this fixed
        # fixture. A missing/rejected verdict cannot be a positive supplement.
        expected = {p for p, (identity, txt) in observed.items()
                    if case.truth[txt][1][0] == case.truth[txt][1][3] == "supports"}
        _require(both == expected, "ordinary_pit_truth_violation")
        pairs[name] = (set(observed), both)
        witness_sets[name] = frozenset((w.target_index, w.evidence_digest, w.source_digest)
                                       for w in grant.witnesses)
        variants[name] = {
            "canonical_pairs": len(observed), "scalar_callbacks": len(calls),
            "entity_approved": len(approved[0]), "facet_approved": len(approved[1]),
            "both_approved": len(both), "not_both_approved": len(observed) - len(both),
        }
        if name == "facet_reuse":
            _require(fresh_checks + reused_checks == len(calls)
                     and pairs[name] == pairs["entity_export_facet"]
                     and witness_sets[name] == witness_sets["entity_export_facet"],
                     "ordinary_pit_truth_violation")
            reuse_receipt = {
                "scope": "request_local_deterministic_fixture_not_live_cache",
                "binding_callbacks": len(calls),
                "fresh_controlled_verdicts": fresh_checks,
                "reused_controlled_verdicts": reused_checks,
                "full_witness_identity_parity": True,
                "full_canonical_pair_parity": True,
                "original_plus_full_facet_controlled_verdicts":
                    variants["original"]["scalar_callbacks"] + variants["entity_export_facet"]["scalar_callbacks"],
                "original_plus_reuse_facet_controlled_verdicts":
                    variants["original"]["scalar_callbacks"] + fresh_checks,
            }
    # Preserve #808 public benchmark variant names; the third arm is a
    # separately labelled experiment, never a replacement of the reference.
    del variants["facet_reuse"]
    base, base_approved = pairs["original"]
    facet, facet_approved = pairs["entity_export_facet"]
    new = facet - base
    # The last arm's observations exactly match the full reference. Run
    # separate bounded candidate-only controlled replays, outside the
    # original timed retrieval and grant callback measurements.
    stop_receipts = {
        "one_source": _offline_facet_stop_receipt(
            case, observed, base_approved, new, facet_approved,
            min_sources=1, max_pairs=4),
        "two_sources": _offline_facet_stop_receipt(
            case, observed, base_approved, new, facet_approved,
            min_sources=2, max_pairs=4),
        "one_pair_budget": _offline_facet_stop_receipt(
            case, observed, base_approved, new, facet_approved,
            min_sources=2, max_pairs=1),
    }
    return {
        "scope": "fixed_hits_offline_synthetic_private_grants",
        "max_scalar_checks_per_variant": max_checks, "actual_provider_calls": 0,
        "request_wide_attested": False, "ledger_committed": False,
        "variants": variants, "verdict_reuse": reuse_receipt,
        "deficit_stop_replay": stop_receipts,
        "new_candidate_pairs": len(new),
        "new_both_approved_pairs": len(new & facet_approved),
        "new_rejected_pairs": len(new - facet_approved),
        "baseline_candidate_pairs_absent_from_facet": len(base - facet),
        "baseline_both_approved_pairs_absent_from_facet": len(base_approved - facet_approved),
    }


def _proposal(receipts):
    """Same query-side deterministic policy; no fixture truth or hits."""
    vocabulary = dict(_VOCAB)

    def propose(prompt, *, system_prompt):
        payload = json.loads(prompt.split("\n", 1)[1])
        missing = payload["prior_rounds"][-1]["missing_aspects"]
        seen = {term.casefold() for row in payload["prior_rounds"] for term in row["search_terms"]}
        hint = payload.get("ordinary_gain_advisory_read_only")
        order = list(missing)
        goal = None
        if hint is not None:
            preferred = hint["preferred_missing_aspects"]
            _require(hint["scope"] == "retained_slice_not_request_wide"
                     and all(t in missing for t in preferred), "ordinary_pit_hint_mismatch")
            order = [*preferred, *(t for t in missing if t not in preferred)]
            goal = hint["goal"]
        for target in order:
            terms = vocabulary.get(target, ())
            if goal == "try_alternative_terms":
                terms = tuple(reversed(terms))
            for term in terms:
                if term.casefold() not in seen:
                    receipts.append({"hint": goal, "chosen_position": missing.index(target),
                                     "alternative_position": vocabulary[target].index(term)})
                    return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                                       "optional_terms": [term], "target_aspects": [target]})
        receipts.append({"hint": goal, "chosen_position": None, "alternative_position": None})
        return json.dumps({"action": "stop", "reason_code": "NO_EXPECTED_GAIN",
                           "optional_terms": [], "target_aspects": []})
    return propose


def _arm(client, index, case, known, enabled, *, identity_receipt=None):
    scope = QueryConstraints(
        question=case.question,
        event_date=DateWindow(case.date, case.date, "day", "explicit_user", case.date),
        analysis_date=DateWindow(), allowed_indexes=(index,),
        required_entities=(case.entity,), original_core_terms=(case.entity, *_CORE))
    budget = RequestAdmissionBudget(total_seconds=180, generation_reserve_seconds=60,
                                    max_rounds=4, max_es_calls=24, max_planner_calls=3)
    plans, calls, reviews, violations = [], [0], [], []
    counts = dict(pit_open=0, search=0, pit_close=0)
    proposal = _proposal(plans)
    def snapshot():
        return tuple(frozenset(evaluator._support[i]) for i in range(len(evaluator.targets)))

    def propose(prompt, *, system_prompt):
        if identity_receipt is not None and "first_support" not in identity_receipt:
            identity_receipt["first_support"] = snapshot()
        return proposal(prompt, system_prompt=system_prompt)

    planner = AdaptiveRetrievalPlanner(propose if identity_receipt is not None else proposal, max_rounds=4)
    coordinator = AdaptiveRequestCoordinator(
        constraints=scope, term_groups=((case.entity,), *((t,) for t in _CORE)),
        effective_terms=scope.original_core_terms, planner=planner, budget=budget)
    evaluator = RequestWideCoverageEvaluator(
        constraints=scope, target_aspects=_ASPECTS, min_evidence_per_target=2,
        min_sources_per_target=1)
    job = ReportJob(job_id=f"synthetic-pit-pair-{case.ordinal}", status="running",
                    prompt=scope.question, filename="synthetic.docx", session_id="synthetic",
                    model="SRA-Structured Retrieval Agent", options={}, metadata={},
                    idempotency_key=None, request_hash="a"*64,
                    owner_kind="api_key", owner_id="synthetic-benchmark")
    binding = WorkerScopeBinding(
        job=job, constraints=scope, coordinator=coordinator, authorized_indexes=(index,),
        check_index_access=lambda j, i: j is job and i == index,
        check_single_branch_coverage=lambda j, s, b:
            j is job and s is scope and b == ("CANONICAL_MAIN",))
    returned = []
    transport = (_CountedES(client, index, known, case.wrong, counts, violations)
                 if identity_receipt is None else
                 _IdentityCountedES(client, index, known, case.wrong, counts, violations, returned))
    target_names = (case.entity, *_ASPECTS)
    semantic_receipts = {}

    def semantic(target, passage):
        calls[0] += 1
        row = case.truth.get(passage.text)
        verdict = (row is not None and passage.date_iso == case.date
                   and target.label in target_names
                   and row[1][target_names.index(target.label)] == "supports")
        if identity_receipt is not None:
            semantic_receipts.setdefault((target.label, passage.text), set()).add(verdict)
        return verdict

    def authorize_review(j, s, request):
        return (j is job and s is scope and request.index == index
                and bool(request.source_ids) and set(request.source_ids) <= case.ids)

    def joint(request, timeout):
        started = monotonic()
        record = {"returned": False, "rows": None, "elapsed_ms": None}
        reviews.append(record)
        try:
            payload = json.loads(request.prompt.split("\n", 1)[1])
            _require(payload["question"] == scope.question
                     and payload["date_from"] == payload["date_to"] == case.date
                     and [f["axis"] for f in payload["facets"]] == [1, 2]
                     and timeout >= 25, "ordinary_pit_joint_mismatch")
            labels = []
            for row in payload["rows"]:
                truth = case.truth.get(row["text"])
                _require(truth is not None and truth[0] in request.source_ids,
                         "ordinary_pit_joint_mismatch")
                values = truth[1]
                labels.append({"ordinal": row["ordinal"], "labels": [values[0], values[2], values[3]]})
            record["rows"] = len(labels)
            record["returned"] = True
            return json.dumps({"rows": labels})
        finally:
            record["elapsed_ms"] = round((monotonic() - started) * 1000, 3)

    def authorize_plan(j, s, history, prompt, system):
        return j is job and s is scope and bool(history) and history[-1] is coordinator.history[-1]

    start = monotonic()
    result = None
    try:
        result = run_trusted_nround(
            coordinator=coordinator, constraints=scope, evaluator=evaluator,
            authorized_indexes=(index,), es_client=transport,
            semantic_assessor=semantic, attest_whole_query_scope=None,
            job_scope_binding=binding, query_for_snippet=scope.question, max_rounds=4,
            _ordinary_pit_pilot=_OrdinaryPITPilot(
                ((1, "政策"), (2, "出口管制")), start + 120, authorize_review,
                joint, authorize_plan) if enabled else None)
    except TrustedNroundExecutionError:
        # Keep raised attempts in the denominator, not a zero-cost or
        # comparable completed arm.
        pass
    elapsed = round((monotonic() - start) * 1000, 3)
    _require(not violations, "ordinary_pit_source_violation")
    progress = coordinator.safe_progress()
    completed = result is not None
    if completed:
        _require(len(result.rounds) == counts["pit_open"] == counts["pit_close"]
                 and counts["pit_open"] + counts["search"] ==
                     24 - budget.snapshot().remaining_es_calls
                 and all(r.request_wide and not r.result_incomplete for r in coordinator.history),
                 "ordinary_pit_round_mismatch")
    support = []
    for position, pairs in evaluator._support.items():
        allowed = {_digest((index, identity)) for identity, labels in case.truth.values()
                   if labels[position] == "supports"}
        actual = {source for _, source in pairs}
        _require(actual <= allowed, "ordinary_pit_truth_violation")
        support.append({"evidence": len({e for e, _ in pairs}), "sources": len(actual),
                        "evidence_deficit": max(0, 2 - len({e for e, _ in pairs})),
                        "source_deficit": max(0, 1 - len(actual))})
    if identity_receipt is not None:
        identity_receipt["complete"] = completed
        if completed:
            _require(bool(returned) and len(returned) == len(coordinator.history),
                     "ordinary_pit_round_mismatch")
            identity_receipt["first_sources"] = frozenset(returned[0])
            identity_receipt["final_sources"] = frozenset().union(*returned)
            identity_receipt["final_support"] = snapshot()
            if "first_support" not in identity_receipt:
                _require(len(returned) == 1, "ordinary_pit_round_mismatch")
                identity_receipt["first_support"] = identity_receipt["final_support"]
            identity_receipt["lexical_stage_diagnostic"] = _lexical_stage_diagnostic(
                case, result, index, target_names, semantic_receipts, evaluator._support)
            identity_receipt["group_counterfactual"] = _lexical_group_counterfactual(
                case, list(result.rounds[0].hits), index)
            identity_receipt["facet_semantic_pair"] = _lexical_facet_semantic_pair(
                case, list(result.rounds[0].hits), index)
    projection = None
    if completed and progress["termination"] == "SUFFICIENT":
        projection = {(row.doc_id, row.passage.text) for row in result._report_rows}
        _require(all(text in case.truth and case.truth[text][0] == identity
                     and "supports" in case.truth[text][1] for identity, text in projection),
                 "ordinary_pit_truth_violation")
    return ({"attempt_state": "returned" if completed else "raised",
             "termination": progress["termination"], "completed_rounds": len(coordinator.history),
             "es_sdk_attempts": sum(counts.values()), **counts,
             "planner_callbacks": len(plans), "canonical_semantic_callbacks": calls[0],
             "joint_callbacks": len(reviews), "joint_returned": sum(r["returned"] for r in reviews),
             "joint_rows": sum(r["rows"] or 0 for r in reviews),
             "joint_elapsed_ms": round(sum(r["elapsed_ms"] or 0 for r in reviews), 3),
             "first_round_sufficient": bool(coordinator.history and coordinator.history[0].coverage_sufficient),
             "first_replan": plans[0] if plans else None,
             "per_target_support": support if completed else None,
             "elapsed_ms": elapsed, "provider_llm_calls": None, "provider_tokens": None,
             "report_rows": len(projection) if projection is not None else None},
            coordinator.history[0] if coordinator.history else None, projection)


def run_ordinary_pit_pairs(client, *, lexical_challenge=False):
    """Create separate frozen synthetic fixture on existing disposable node."""
    info = client.info().body
    _require(info["cluster_name"] == CLUSTER and info["version"]["number"] == SERVER_VERSION
             and client.cluster.health().body["number_of_nodes"] == 1,
             "invalid_controlled_benchmark_scope")
    version = LEXICAL_VERSION if lexical_challenge else VERSION
    docs, cases, digest = (generate_ordinary_lexical_fixture() if lexical_challenge
                           else generate_ordinary_pit_fixture())
    index = "sraf-benchmark-ordinary-pit-" + uuid.uuid4().hex
    mapping = deepcopy(MAPPING[MOCK_INDEX]["mappings"])
    mapping["dynamic"] = "strict"
    _require(client.indices.create(index=index, mappings=mapping,
             settings={"number_of_shards": 1, "number_of_replicas": 0}).body["acknowledged"] is True,
             "index_create_failed")
    known = {d["uuid"] for d in docs}
    indexed, errors = helpers.bulk(client, ({"_op_type": "create", "_index": index,
        "_id": d["uuid"], "_source": d} for d in docs), raise_on_error=True)
    _require(indexed == len(docs) and not errors, "incomplete_bulk_index")
    client.indices.refresh(index=index)
    _require(client.indices.put_settings(index=index, settings={"index.blocks.write": True})
             .body["acknowledged"] is True, "write_block_not_confirmed")
    _require(client.indices.get_settings(index=index).body[index]["settings"]["index"]["blocks"]["write"]
             == "true", "benchmark_index_not_readonly")
    readback = client.mget(index=index, ids=sorted(known)).body["docs"]
    expected = {d["uuid"]: d for d in docs}
    _require(len(readback) == len(docs) and all(
        d.get("found") is True and d["_source"] == expected.get(d["_id"]) for d in readback),
        "ground_truth_readback_failed")
    old = {key: os.environ.get(key) for key in _ENV}
    os.environ.update(_ENV)
    try:
        pairs = []
        for case in cases:
            arms = {}
            identities = {False: {}, True: {}}
            for enabled in ((False, True) if case.ordinal % 2 else (True, False)):
                arms[enabled] = _arm(client, index, case, known, enabled,
                                     identity_receipt=identities[enabled] if lexical_challenge else None)
            a, a_first, a_projection = arms[False]
            b, b_first, b_projection = arms[True]
            comparable = a["attempt_state"] == b["attempt_state"] == "returned"
            parity = a_first is not None and a_first == b_first
            _require(a["joint_callbacks"] == 0, "ordinary_pit_baseline_changed")
            if comparable:
                _require(parity, "ordinary_pit_first_round_mismatch")
            identity_metrics = _pair_identity_metrics(identities[False], identities[True]) if lexical_challenge else None
            if lexical_challenge and comparable:
                _require(identity_metrics is not None and identity_metrics["first_source_parity"]
                         and identity_metrics["first_canonical_pair_parity"],
                         "ordinary_pit_first_round_mismatch")
            pairs.append({"case": case.ordinal, "scenario": case.scenario,
                          **({"identity_metrics": identity_metrics,
                              "stage_diagnostics": {
                                  "baseline": identities[False].get("lexical_stage_diagnostic"),
                                  "candidate": identities[True].get("lexical_stage_diagnostic"),
                              },
                              "group_counterfactual": {
                                  "baseline": identities[False].get("group_counterfactual"),
                                  "candidate": identities[True].get("group_counterfactual"),
                              },
                              "facet_semantic_pair": {
                                  "baseline": identities[False].get("facet_semantic_pair"),
                                  "candidate": identities[True].get("facet_semantic_pair"),
                              }} if lexical_challenge else {}),
                          "baseline": a, "candidate": b, "comparable": comparable,
                          "first_round_parity": parity,
                          "first_replan_changed": (
                              (a["first_replan"]["chosen_position"], a["first_replan"]["alternative_position"])
                              != (b["first_replan"]["chosen_position"], b["first_replan"]["alternative_position"])
                              if a["first_replan"] is not None and b["first_replan"] is not None else None),
                          "unneeded_first_sufficient_joint": (
                              b["joint_callbacks"] if b["first_round_sufficient"] else 0),
                          "exact_report_projection_parity": a_projection == b_projection
                              if a_projection is not None and b_projection is not None else None})
        _require(client.count(index=index).body["count"] == len(docs), "final_count_mismatch")
        return {"schema": version, "corpus_digest": digest, "documents": len(docs),
                "scope": "real_es_synthetic_multipassage_controlled_callbacks",
                "actual_llm": False, "production_data": False, "same_read_only_index": True,
                "cases": pairs,
                **({"policy_tradeoffs": _lexical_policy_tradeoffs(pairs)} if lexical_challenge else {}),
                "comparable_pairs": sum(p["comparable"] for p in pairs),
                "all_attempts_comparable": all(p["comparable"] for p in pairs),
                "joint_exercised": sum(p["candidate"]["joint_returned"] > 0 for p in pairs),
                "guided_replans": sum(bool(p["candidate"]["first_replan"] and
                                            p["candidate"]["first_replan"]["hint"]) for p in pairs)}
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
