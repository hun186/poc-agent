"""Actual ES retrieval diagnostics on a disposable, synthetic-only loopback node.

Explicit opt-in; never read production settings or accept an endpoint argument.
Runs the existing SRAF query compiler and canonical Evidence builder. The two
queries are fixed diagnostic variants, NOT the full multi-round A/B policies.
No external LLM or generated dataset written to GitHub/disk.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import uuid
from time import monotonic

from tools.sraf_benchmark_corpus import VERSION, CHALLENGE_VERSION, generate_corpus

ENDPOINT = "http://127.0.0.1:19200"
CLUSTER = "sraf-benchmark-ephemeral"
SERVER_VERSION = "8.17.3"


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def metrics(ids, relevant):
    """Ranked document metrics; denominator is independent fixed truth."""
    _require(len(ids) == len(set(ids)) and bool(relevant), "invalid_ranked_ids")
    matches = [i for i, identity in enumerate(ids, 1) if identity in relevant]
    return {"returned": len(ids), "relevant_returned": len(matches),
            "precision": len(matches) / len(ids) if ids else 0.0,
            "recall": len(matches) / len(relevant),
            "reciprocal_rank": 1 / matches[0] if matches else 0.0}



def matched_worker_receipt(ordinary, worker):
    """Aggregate attested matched-case observations, without equating policies."""
    reason = "invalid_matched_worker_receipt"

    def require(condition):
        _require(condition, reason)

    def count(value):
        require(type(value) is int and value >= 0)
        return value

    a_rows, bc_rows = ordinary["cases"], worker["cases"]
    ids = [row["case"] for row in a_rows]
    require(bool(ids) and all(type(i) is int and i > 0 for i in ids)
            and len(set(ids)) == len(ids)
            and ids == [row["case"] for row in bc_rows]
            and ordinary["corpus_digest"] == worker["corpus_digest"]
            and ordinary["llm_executed"] is False and worker["llm_executed"] is False
            and worker["same_write_blocked_synthetic_index"] is True)
    truth = [count(row["truth_documents"]) for row in bc_rows]
    require(all(truth))
    total_truth = sum(truth)
    arms = {}
    for arm in ("A", "B", "C"):
        outcomes = [row[arm] for row in (a_rows if arm == "A" else bc_rows)]
        delivered = published = inputs = relevant = incorrect = delivered_truth = 0
        semantic = semantic_incorrect = 0
        elapsed = attempts = 0
        rounds = None if arm == "A" else 0
        callback_names = ("data_agent", "report", "router", "synonyms") if arm == "A" else (
            "batch", "planner", "report", "scalar")
        callbacks = dict.fromkeys(callback_names, 0)
        for row, denominator in zip(outcomes, truth):
            success = row["report_delivered"]
            require(type(success) is bool)
            word = row["word_published"] if arm == "A" else success
            require(type(word) is bool and (not success or word))
            published += int(word)
            delivered += int(success)
            if success:
                n = count(row["report_input_sources"])
                fp = count(row["false_positive_sources"])
                require(fp <= n and n - fp <= denominator and n > 0)
                require(row["report_source_recall"] == (n - fp) / denominator)
                if arm == "A":
                    require(count(row["relevant_report_input_sources"]) == n - fp)
                inputs += n
                incorrect += fp
                relevant += n - fp
                delivered_truth += denominator
            else:
                require(all(row[key] is None for key in (
                    "report_input_sources", "false_positive_sources", "report_source_recall")))
            if arm != "A":
                coverage = row["coverage"]
                supported = count(coverage["semantic_sources"])
                fp = count(coverage["false_positive_sources"])
                require(fp <= supported and supported - fp <= denominator)
                require(coverage["semantic_source_recall"] == (supported - fp) / denominator)
                semantic += supported - fp
                semantic_incorrect += fp
                rounds += count(row["completed_rounds"])
            else:
                require(row["semantic_source_recall"] is None and row["completed_rounds"] is None)
            elapsed += count(row["elapsed_ms"])
            attempts += count(row["es_sdk_attempts"])
            require(set(row["callbacks"]) == set(callback_names))
            require(count(row["callbacks"]["report"]) == int(success))
            for key in callback_names:
                callbacks[key] += count(row["callbacks"][key])
        arms[arm] = {
            "case_count": len(ids), "synthesized_reports": delivered,
            "word_publications": published, "warning_only_word_publications": published - delivered,
            "report_input": {
                "observed_cases": delivered, "unobserved_cases": len(ids) - delivered,
                "truth_sources_in_observed_cases": delivered_truth,
                "sources": inputs if delivered else None,
                "relevant_sources": relevant if delivered else None,
                "incorrect_sources": incorrect if delivered else None,
                "micro_precision": relevant / inputs if inputs else None,
                "micro_recall_observed_cases": relevant / delivered_truth if delivered_truth else None,
                "micro_recall_all_cases": relevant / total_truth if delivered == len(ids) else None},
            "semantic": None if arm == "A" else {
                "observed_cases": len(ids), "truth_sources": total_truth,
                "relevant_sources": semantic, "incorrect_sources": semantic_incorrect,
                "micro_recall": semantic / total_truth},
            "completed_rounds": rounds, "es_sdk_attempts": attempts,
            "controlled_callbacks_by_role": callbacks, "summed_worker_elapsed_ms": elapsed}
    return {
        "schema": "sraf_matched_worker_receipt_v1",
        "corpus_digest": worker["corpus_digest"], "case_ordinals": ids,
        "truth_sources": total_truth, "coverage_profile": worker["coverage_profile"],
        "same_write_blocked_synthetic_index": True, "llm_executed": False,
        "full_abc_comparable": False,
        "readiness_policies_equivalent": False,
        "scope": "controlled_worker_observations_not_provider_cost_or_prose_quality",
        "arms": arms}


def _complete(response):
    shards = response["_shards"]
    _require(response.get("timed_out") is False and shards["failed"] == 0
             and shards["total"] == shards["successful"] and shards["total"] > 0,
             "incomplete_search")


def run(documents, seed, top_k, *, multi_round=False, suite="original", worker_pair=False,
        worker_min_support=2, ordinary_worker=False, prepared_worker=False, natural_admission_worker=False,
        natural_stress_worker=False, natural_multifacet_worker=False, natural_matched_worker=False,
        natural_http_worker=False, handoff_rebuild=False, initial_gap_pair=False, cooperative_gap_pair=False,
        ordinary_pit_pair=False):
    # Only explicit worker_pair imports the controlled report path; never
    # use application ES configuration for this benchmark.
    from elasticsearch import Elasticsearch, helpers
    from agent.es.mock_es_client import MAPPING, MOCK_INDEX
    from agent.es.evidence_core.builder import build_hits_and_evidence
    from agent.adaptive_retrieval.contracts import QueryConstraints, DateWindow
    from agent.adaptive_retrieval.es_pit_adapter import _query

    _require(type(top_k) is int and 1 <= top_k <= 100, "invalid_top_k")
    _require(type(ordinary_worker) is bool and (not ordinary_worker or worker_pair),
             "ordinary_worker_requires_pair")
    _require(type(worker_min_support) is int and worker_min_support in (2, 4)
             and (worker_pair or worker_min_support == 2), "invalid_worker_benchmark_threshold")
    _require(type(prepared_worker) is bool and (not prepared_worker or suite == "challenge"),
             "invalid_worker_preparation_boundary")
    _require(type(natural_admission_worker) is bool and (not natural_admission_worker or suite == "challenge"),
             "invalid_worker_natural_admission")
    _require(type(natural_stress_worker) is bool and (not natural_stress_worker or suite == "challenge"),
             "invalid_worker_natural_admission")
    _require(type(natural_multifacet_worker) is bool and (not natural_multifacet_worker or suite == "challenge"),
             "invalid_worker_natural_admission")
    _require(type(natural_matched_worker) is bool and (not natural_matched_worker or suite == "challenge"),
             "invalid_worker_natural_admission")
    _require(type(natural_http_worker) is bool and (not natural_http_worker or suite == "challenge"),
             "invalid_worker_natural_admission")
    docs, cases, digest = generate_corpus(documents, seed, suite=suite)
    known = {d["uuid"] for d in docs}
    index = "sraf-benchmark-" + uuid.uuid4().hex
    with Elasticsearch(ENDPOINT, request_timeout=30, max_retries=0,
                       retry_on_timeout=False, retry_on_status=()) as client:
        info = client.info().body
        _require(info["cluster_name"] == CLUSTER and info["version"]["number"] == SERVER_VERSION,
                 "wrong_isolated_es_cluster")
        health = client.cluster.health(wait_for_status="yellow", timeout="30s").body
        _require(health["number_of_nodes"] == 1 and health["timed_out"] is False,
                 "isolated_cluster_not_ready")
        mapping = deepcopy(MAPPING[MOCK_INDEX]["mappings"])
        mapping["dynamic"] = "strict"
        # Existing fixture mapping is a repository contract, not an assertion
        # about the production news_test live mapping.
        created = client.indices.create(index=index, mappings=mapping,
                                       settings={"number_of_shards": 1, "number_of_replicas": 0}).body
        _require(created["acknowledged"] is True, "index_create_failed")
        indexed, errors = helpers.bulk(client, ({"_op_type": "create", "_index": index,
                                                 "_id": d["uuid"], "_source": d} for d in docs),
                                       chunk_size=250, raise_on_error=True, raise_on_exception=True)
        _require(indexed == documents and not errors, "incomplete_bulk_index")
        client.indices.refresh(index=index)
        _require(client.indices.put_settings(index=index, settings={"index.blocks.write": True}).body[
            "acknowledged"] is True, "write_block_not_confirmed")
        _require(client.count(index=index).body["count"] == documents, "indexed_count_mismatch")
        positive_ids = set().union(*(c.relevant for c in cases))
        expected = {d["uuid"]: d for d in docs if d["uuid"] in positive_ids}
        readback = client.mget(index=index, ids=sorted(expected)).body["docs"]
        _require(len(readback) == len(expected) and all(
            d.get("found") is True and d["_source"] == expected.get(d["_id"])
            for d in readback), "ground_truth_readback_failed")
        opened = client.open_point_in_time(index=index, keep_alive="2m",
                                          allow_partial_search_results=False).body
        pit = opened["id"]
        rows = []
        try:
            for case in cases:
                scope = QueryConstraints(
                    question=case.question, event_date=DateWindow(case.date, case.date, "day",
                                                                  "explicit_user", case.date),
                    analysis_date=DateWindow(), allowed_indexes=(index,),
                    required_entities=(case.entity,), original_core_terms=case.core_terms)
                row = {"case": case.ordinal, "ground_truth_documents": len(case.relevant)}
                for variant in ("baseline_query", "fixed_expansion_query"):
                    expanded = variant == "fixed_expansion_query"
                    body = _query(scope, optional_terms=case.expansion if expanded else (),
                                  page_size=top_k, _arc_candidate_expansion=expanded)
                    body["pit"] = {"id": pit, "keep_alive": "2m"}
                    start = monotonic()
                    response = client.search(body=body, allow_partial_search_results=False).body
                    elapsed_ms = round((monotonic() - start) * 1000, 2)
                    pit = response.get("pit_id", pit)
                    _complete(response)
                    hits = response["hits"]["hits"]
                    ids = [h["_id"] for h in hits]
                    _require(all(h["_index"] == index and h["_id"] in known
                                 and h["_source"]["uuid"] == h["_id"] for h in hits),
                             "unexpected_hit_identity")
                    _require(not set(ids).intersection(case.wrong_date), "wrong_event_date_retrieved")
                    _, evidence, _ = build_hits_and_evidence(
                        hits, date_from=case.date, date_to=case.date,
                        effective_terms=list(case.core_terms),
                        term_groups=[{case.entity}, *({t} for t in case.core_terms)],
                        query_for_snippet=case.question)
                    # One labelled passage per document in v1. Do not equate
                    # canonical eligibility with semantic correctness.
                    evidence_ids = list(dict.fromkeys(e["uuid"] for e in evidence))
                    _require(set(evidence_ids).issubset(ids), "unbound_canonical_evidence")
                    row[variant] = {"retrieval": metrics(ids, case.relevant),
                                    "canonical_evidence_documents": metrics(evidence_ids, case.relevant),
                                    "es_search_elapsed_ms": elapsed_ms,
                                    "es_reported_took_ms": response["took"],
                                    "total_candidate_hits": response["hits"]["total"]["value"]}
                # Zero relevant hits are a valid measured result.
                rows.append(row)
        finally:
            _require(client.close_point_in_time(id=pit).body["succeeded"] is True,
                     "pit_cleanup_failed")
        paired = cooperative_paired = None
        if multi_round:
            from tools.sraf_benchmark_multiround import run_controlled_pairs
            paired = run_controlled_pairs(client, index, docs, cases, digest,
                                          challenge=suite == "challenge")
            cooperative_paired = run_controlled_pairs(client, index, docs, cases, digest,
                                                      cooperative=True, challenge=suite == "challenge")
        worker = None
        if worker_pair:
            from tools.sraf_benchmark_worker_pair import run_controlled_worker_pair
            worker = run_controlled_worker_pair(client, index, docs, cases, digest,
                                                min_support=worker_min_support)
        ordinary = None
        if ordinary_worker:
            from tools.sraf_benchmark_ordinary_worker import run_controlled_ordinary_worker
            ordinary = run_controlled_ordinary_worker(client, index, docs, cases, digest)
            _require(ordinary["corpus_digest"] == worker["corpus_digest"]
                     and [r["case"] for r in ordinary["cases"]] == [r["case"] for r in worker["cases"]],
                     "ordinary_benchmark_case_mismatch")
            worker["A"] = {"status": "executed_separately", "section": "controlled_ordinary_worker"}
        prepared = None
        if prepared_worker:
            from tools.sraf_benchmark_worker_pair import run_controlled_prepared_worker
            prepared = run_controlled_prepared_worker(client, index, docs, cases, digest)
        natural_admission = None
        if natural_admission_worker:
            from tools.sraf_benchmark_worker_pair import run_controlled_prepared_worker
            natural_admission = run_controlled_prepared_worker(
                client, index, docs, cases, digest, natural_admission=True)
        natural_stress = None
        if natural_stress_worker:
            from tools.sraf_benchmark_worker_pair import run_controlled_prepared_worker
            natural_stress = [run_controlled_prepared_worker(
                client, index, docs, cases, digest, natural_admission=True, scenario=scenario)
                for scenario in ("independent_concepts", "sparse_truth")]
        natural_multifacet = None
        if natural_multifacet_worker:
            from tools.sraf_benchmark_worker_pair import run_controlled_prepared_worker
            natural_multifacet = run_controlled_prepared_worker(
                client, index, docs, cases, digest, natural_admission=True,
                scenario="independent_concepts", multi_aspect=True)
        natural_matched = None
        if natural_matched_worker:
            from tools.sraf_benchmark_worker_pair import run_controlled_natural_matched
            natural_matched = run_controlled_natural_matched(client, index, docs, cases, digest)
        natural_http = guidance_pair = None
        if natural_http_worker:
            from tools.sraf_benchmark_worker_pair import (
                run_controlled_prepared_worker, run_controlled_guidance_pair)
            natural_http = [run_controlled_prepared_worker(
                client, index, docs, cases, digest, natural_admission=True, http_admission=True,
                scenario=scenario) for scenario in ("independent_concepts", "sparse_truth")]
            guidance_pair = run_controlled_guidance_pair(client, index, docs, cases, digest)
        handoff = None
        if handoff_rebuild:
            from tools.sraf_benchmark_handoff import compare_rebuild
            # Positive literal cohort, chosen by scenario, not by the
            # actual returned Evidence or relevance labels.
            selected = cases[1] if suite == "challenge" else cases[0]
            handoff = compare_rebuild(client, index, selected, known, top_k)
        gap_pair = None
        cooperative_gap = None
        if initial_gap_pair or cooperative_gap_pair:
            from tools.sraf_benchmark_initial_gap import run_initial_gap_pairs
            if initial_gap_pair:
                gap_pair = run_initial_gap_pairs(client, index, docs, cases)
            if cooperative_gap_pair:
                cooperative_gap = run_initial_gap_pairs(client, index, docs, cases, cooperative=True)
        ordinary_pit = ordinary_lexical = None
        if ordinary_pit_pair:
            from tools.sraf_benchmark_ordinary_pit import run_ordinary_pit_pairs
            ordinary_pit = run_ordinary_pit_pairs(client)
            ordinary_lexical = run_ordinary_pit_pairs(client, lexical_challenge=True)
        _require(client.count(index=index).body["count"] == documents, "final_count_mismatch")
    return {"schema": "sraf_retrieval_benchmark_query_diagnostics_v1",
            "corpus_version": CHALLENGE_VERSION if suite == "challenge" else VERSION,
            "corpus_digest": digest, "seed": seed,
            "documents": documents, "top_k": top_k, "server_version": SERVER_VERSION,
            "scope": "actual_es_fixed_query_diagnostics_not_multiround_ab",
            "same_read_only_pit_chain": True, "llm_executed": False,
            "production_data": False, "cases": rows,
            **({"controlled_multiround": paired,
                "controlled_cooperative_multiround": cooperative_paired} if multi_round else {}),
            **({"controlled_worker_pair": worker} if worker_pair else {}),
            **({"targeted_handoff_rebuild": handoff} if handoff_rebuild else {}),
            **({"controlled_ordinary_pit_pair": ordinary_pit,
                "controlled_ordinary_lexical_pair": ordinary_lexical} if ordinary_pit_pair else {}),
            **({"controlled_initial_gap_pair": gap_pair} if initial_gap_pair else {}),
            **({"controlled_cooperative_gap_pair": cooperative_gap} if cooperative_gap_pair else {}),
            **({"controlled_prepared_worker": prepared} if prepared_worker else {}),
            **({"controlled_natural_admission_worker": natural_admission} if natural_admission_worker else {}),
            **({"controlled_natural_stress_worker": natural_stress} if natural_stress_worker else {}),
            **({"controlled_natural_multifacet_worker": natural_multifacet} if natural_multifacet_worker else {}),
            **({"controlled_natural_matched_worker": natural_matched} if natural_matched_worker else {}),
            **({"controlled_natural_http_worker": natural_http,
                "controlled_guidance_pair": guidance_pair} if natural_http_worker else {}),
            **({"controlled_ordinary_worker": ordinary,
                "matched_worker_receipt": matched_worker_receipt(ordinary, worker)} if ordinary_worker else {})}


# Only repository-owned fixed module names and source line numbers are
# emitted. No traceback text, local variables, file paths, exception message,
# query body, endpoint, corpus content or arbitrary caller data is logged.
_DIAGNOSTIC_ROOT = Path(__file__).resolve().parent.parent
_DIAGNOSTIC_MODULES = frozenset((
    "tools/sraf_retrieval_benchmark.py",
    "tools/sraf_benchmark_multiround.py",
    "tools/sraf_benchmark_worker_pair.py",
    "tools/sraf_benchmark_ordinary_worker.py",
    "tools/sraf_benchmark_handoff.py",
    "tools/sraf_benchmark_initial_gap.py",
    "tools/sraf_benchmark_ordinary_pit.py",
    "agent/adaptive_retrieval/arc_deep_pair_batch.py",
    "agent/adaptive_retrieval/arc_deep_pair_journal.py",
    "agent/adaptive_retrieval/arc_deep_paired_eval.py",
    "agent/adaptive_retrieval/trusted_execution_loop.py",
    "agent/adaptive_retrieval/request_budget.py",
    "agent/es/evidence_core/arc_private_json.py",
))


def _safe_failure_locations(exc):
    result = []
    frame = exc.__traceback__
    while frame is not None:
        try:
            relative = Path(frame.tb_frame.f_code.co_filename).resolve().relative_to(
                _DIAGNOSTIC_ROOT).as_posix()
        except (ValueError, OSError):
            relative = None
        if relative in _DIAGNOSTIC_MODULES:
            result.append({"module": relative, "line": frame.tb_lineno})
        frame = frame.tb_next
    return result[-12:]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--suite", choices=("original", "challenge"), default="original")
    parser.add_argument("--run-isolated", action="store_true", required=True)
    parser.add_argument("--multi-round", action="store_true",
                        help="also run controlled actual multi-round paired experiment")
    parser.add_argument("--worker-pair", action="store_true",
                        help="run controlled B/C actual Worker and committed Word comparison")
    parser.add_argument("--worker-min-support", type=int, choices=(2, 4), default=2,
                        help="experimental Worker-only evidence/source minima per target")
    parser.add_argument("--ordinary-worker", action="store_true",
                        help="also run actual ordinary A Worker on the same isolated index")
    parser.add_argument("--prepared-worker", action="store_true",
                        help="separate challenge C natural-language preparation wiring probe")
    parser.add_argument("--natural-admission-worker", action="store_true",
                        help="separate bounded natural-question admission plus C Worker probe")
    parser.add_argument("--natural-stress-worker", action="store_true",
                        help="separate bounded natural admission multi-round and sparse C probes")
    parser.add_argument("--natural-multifacet-worker", action="store_true",
                        help="separate two-aspect natural admission and actual C Worker probe")
    parser.add_argument("--natural-matched-worker", action="store_true",
                        help="separate matched natural A/B/C actual Worker comparison")
    parser.add_argument("--natural-http-worker", action="store_true",
                        help="isolated signed-bearer ASGI admission and actual Worker download")
    parser.add_argument("--handoff-rebuild", action="store_true",
                        help="isolated real ES canonical targeted source rebuild parity")
    parser.add_argument("--initial-gap-pair", action="store_true",
                        help="real ES controlled initial-gap priority pairs")
    parser.add_argument("--cooperative-gap-pair", action="store_true",
                        help="compare initial prior within existing cooperative lexical strategy")
    parser.add_argument("--ordinary-pit-pair", action="store_true",
                        help="real ES separate synthetic multi-passage ordinary-loop pairs")
    args = parser.parse_args(argv)
    if args.handoff_rebuild and not 1 <= args.top_k <= 32:
        parser.error("--handoff-rebuild requires --top-k between 1 and 32")
    if args.natural_http_worker and args.suite != "challenge":
        parser.error("--natural-http-worker requires --suite challenge")
    if args.natural_matched_worker and args.suite != "challenge":
        parser.error("--natural-matched-worker requires --suite challenge")
    if args.natural_multifacet_worker and args.suite != "challenge":
        parser.error("--natural-multifacet-worker requires --suite challenge")
    if args.natural_stress_worker and args.suite != "challenge":
        parser.error("--natural-stress-worker requires --suite challenge")
    if args.natural_admission_worker and args.suite != "challenge":
        parser.error("--natural-admission-worker requires --suite challenge")
    if args.prepared_worker and args.suite != "challenge":
        parser.error("--prepared-worker requires --suite challenge")
    if args.ordinary_worker and not args.worker_pair:
        parser.error("--ordinary-worker requires --worker-pair")
    if args.worker_min_support != 2 and not args.worker_pair:
        parser.error("--worker-min-support 4 requires --worker-pair")
    # Isolated process only; fix the query and builder environment so ambient
    # production feature flags cannot silently change the experiment.
    for key in tuple(os.environ):
        if key.startswith(("SRAF_ARC_", "SRAF_EVIDENCE_", "SRAF_STRUCTURED_")):
            os.environ.pop(key)
    os.environ.update(SRAF_ARC_MODE="off", SRAF_STRUCTURED_FIELD_EXPANSION="off",
                      SRA_REFERENCE_TEXT_FIELD="rawInfo.content")
    try:
        report = run(args.documents, args.seed, args.top_k, multi_round=args.multi_round,
                     suite=args.suite, worker_pair=args.worker_pair,
                     worker_min_support=args.worker_min_support, ordinary_worker=args.ordinary_worker,
                     prepared_worker=args.prepared_worker, natural_admission_worker=args.natural_admission_worker,
                     natural_stress_worker=args.natural_stress_worker,
                     natural_multifacet_worker=args.natural_multifacet_worker,
                     natural_matched_worker=args.natural_matched_worker,
                     natural_http_worker=args.natural_http_worker, handoff_rebuild=args.handoff_rebuild,
                     initial_gap_pair=args.initial_gap_pair, cooperative_gap_pair=args.cooperative_gap_pair,
                     ordinary_pit_pair=args.ordinary_pit_pair)
        print(json.dumps(report, sort_keys=True))
        if args.ordinary_pit_pair:
            paired = report["controlled_ordinary_pit_pair"]
            lexical = report["controlled_ordinary_lexical_pair"]
            if (not lexical["all_attempts_comparable"]
                    or {p["scenario"] for p in lexical["cases"]} != {"lexical_opportunity", "lexical_negative"}
                    or len(lexical["cases"]) != 2
                    or not all(p["identity_metrics"] is not None
                               and p["identity_metrics"]["first_source_parity"]
                               and p["identity_metrics"]["first_canonical_pair_parity"]
                               and p["group_counterfactual"]["baseline"] is not None
                               and p["group_counterfactual"]["baseline"] ==
                                   p["group_counterfactual"]["candidate"]
                               and set(p["group_counterfactual"]["baseline"]["variants"]) ==
                                   {"original", "grouped_aliases", "entity_export_facet"}
                               and p["group_counterfactual"]["baseline"]["ledger_committed"] is False
                               and p["facet_semantic_pair"]["baseline"] is not None
                               and p["facet_semantic_pair"]["baseline"] ==
                                   p["facet_semantic_pair"]["candidate"]
                               and p["facet_semantic_pair"]["baseline"]["ledger_committed"] is False
                               and p["facet_semantic_pair"]["baseline"]["request_wide_attested"] is False
                               and p["facet_semantic_pair"]["baseline"]["verdict_reuse"]["full_witness_identity_parity"]
                               and p["facet_semantic_pair"]["baseline"]["verdict_reuse"]["full_canonical_pair_parity"]
                               and set(p["facet_semantic_pair"]["baseline"]["deficit_stop_replay"]) ==
                                   {"one_source", "two_sources", "one_pair_budget"}
                               and all(v["baseline_support_preserved"] and not v["ledger_committed"]
                                       and not v["request_wide_attested"]
                                       for v in p["facet_semantic_pair"]["baseline"]["deficit_stop_replay"].values())
                               for p in lexical["cases"])):
                return 2
            sufficient = [p for p in paired["cases"] if p["scenario"] == "sufficient"]
            if (not paired["all_attempts_comparable"] or not paired["joint_exercised"]
                    or not paired["guided_replans"]
                    or any(p["unneeded_first_sufficient_joint"] for p in paired["cases"])
                    or len(sufficient) != 1
                    or not sufficient[0]["baseline"]["first_round_sufficient"]
                    or not sufficient[0]["candidate"]["first_round_sufficient"]
                    or sufficient[0]["exact_report_projection_parity"] is not True):
                return 2
        if args.multi_round and not all(report[key]["all_attempts_comparable"] for key in (
                "controlled_multiround", "controlled_cooperative_multiround")):
            return 2
    except Exception as exc:
        # The corpus is synthetic, but avoid emitting arbitrary transport
        # payloads, config or endpoint details in CI.
        print(json.dumps({"status": "BENCHMARK_FAILED", "error_type": type(exc).__name__,
                          "reason": str(exc) if type(exc) is ValueError and str(exc) in {
                              "wrong_isolated_es_cluster", "isolated_cluster_not_ready",
                              "index_create_failed", "incomplete_bulk_index", "write_block_not_confirmed",
                              "indexed_count_mismatch", "ground_truth_readback_failed", "incomplete_search", "unexpected_hit_identity",
                              "wrong_event_date_retrieved", "unbound_canonical_evidence",
                              "pit_cleanup_failed",
                              "final_count_mismatch", "invalid_top_k", "invalid_benchmark_size_or_seed",
                              "cooperative_history_not_attested", "unexpected_cooperative_history",
                              "invalid_benchmark_suite", "semantic_source_identity_mismatch",
                              "invalid_ranked_ids", "invalid_controlled_benchmark_scope",
                              "benchmark_index_not_readonly", "truth_source_count_mismatch",
                              "invalid_deep_pair_journal", "invalid_deep_pair_observation",
                              "private_directory_required", "private_directory_unsupported",
                              "private_input_required", "private_input_unsupported",
                              "invalid_request_admission_clock", "invalid_worker_benchmark_scope",
                              "invalid_worker_batch_binding", "invalid_worker_benchmark_execution",
                              "invalid_worker_benchmark_delivery", "invalid_worker_benchmark_truth",
                              "invalid_worker_benchmark_receipt", "invalid_worker_report_projection",
                              "invalid_worker_benchmark_coverage", "invalid_worker_benchmark_threshold",
                              "worker_benchmark_multiround_not_observed", "invalid_worker_benchmark_sparse_stop",
                              "invalid_worker_benchmark_sufficient_stop", "ordinary_worker_requires_pair",
                              "ordinary_benchmark_network_denied", "ordinary_benchmark_scope_denied",
                              "ordinary_benchmark_source_denied", "ordinary_benchmark_boundary_denied",
                              "ordinary_benchmark_report_projection", "ordinary_benchmark_execution",
                              "ordinary_benchmark_truth_binding", "ordinary_benchmark_delivery", "ordinary_benchmark_case_mismatch", "invalid_matched_worker_receipt",
                              "invalid_worker_preparation_boundary", "invalid_worker_natural_admission",
                              "handoff_benchmark_scope", "handoff_benchmark_source_set",
                              "handoff_benchmark_no_evidence", "handoff_benchmark_parity",
                              "handoff_benchmark_missing_not_rejected", "handoff_benchmark_canonical_projection",
                              "gap_pair_deficit_binding", "gap_pair_execution", "gap_pair_projection",
                              "gap_pair_first_round_mismatch", "ordinary_pit_fixture_duplicate",
                              "ordinary_pit_hint_mismatch", "ordinary_pit_joint_mismatch",
                              "ordinary_pit_source_violation", "ordinary_pit_round_mismatch",
                              "ordinary_pit_truth_violation", "ordinary_pit_baseline_changed",
                              "ordinary_pit_first_round_mismatch"
                          } else "see_isolated_test_contract",
                          "source_locations": _safe_failure_locations(exc)}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
