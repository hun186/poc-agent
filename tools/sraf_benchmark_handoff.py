"""Isolated real ES targeted rebuild parity; no model or production data.

Called only after existing synthetic corpus/cluster/readback checks and write
block. Initial arm is a canonical search + actual Builder, NOT ordinary HTTP
or a complete ReportAgent turn. No claim of request-wide coverage or reuse.
"""
from __future__ import annotations

from time import monotonic
from dataclasses import replace
from agent.adaptive_retrieval.evidence_ledger import observe_canonical_round

from agent.adaptive_retrieval.contracts import QueryConstraints, DateWindow
from agent.adaptive_retrieval.es_pit_adapter import _query
from agent.adaptive_retrieval.es_page_fence import _page_hits
from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
from agent.es.evidence_core.builder import build_hits_and_evidence
from agent.es.ordinary_scope_receipt import _canonical_row
from api.services.report_job_store import ReportJob
from api.services.sraf_adaptive_job_runtime import AdaptiveJobIntent
from api.services.sraf_handoff_es_rebuild import TargetedHandoffRebuild, HandoffRebuildUnavailable


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def compare_rebuild(client, index, case, known, top_k):
    """Measure exact row parity, spent ES attempts and rejection of missing ID."""
    _require(index.startswith("sraf-benchmark-") and 1 <= top_k <= 32,
             "handoff_benchmark_scope")
    scope = QueryConstraints(
        question=case.question,
        event_date=DateWindow(case.date, case.date, "day", "explicit_user", case.date),
        analysis_date=DateWindow(), allowed_indexes=(index,),
        required_entities=(case.entity,), original_core_terms=case.core_terms)
    intent = AdaptiveJobIntent(scope, tuple((v,) for v in (case.entity, *case.core_terms)),
                               tuple(case.core_terms), (" ".join(case.core_terms),))
    # Real baseline query, not a truth-labelled ID list. Deterministic single
    # page on the already write-blocked synthetic corpus; no PIT-only sort.
    body = _query(scope, optional_terms=(), page_size=top_k)
    body.pop("sort", None)
    start = monotonic()
    response = client.search(index=index, body=body, allow_partial_search_results=False,
                             ignore_unavailable=False, allow_no_indices=False).body
    hits = _page_hits(response, top_k, (index,))
    sources = tuple((h["_index"], h["_id"]) for h in hits)
    _require(bool(sources) and len(set(sources)) == len(sources)
             and all(doc in known for _, doc in sources),
             "handoff_benchmark_source_set")
    _, rows, _ = build_hits_and_evidence(
        hits, date_from=case.date, date_to=case.date, allowed_years=None,
        effective_terms=list(intent.effective_terms), term_groups=[set(g) for g in intent.term_groups],
        query_for_snippet=scope.question[:2048], original_question=scope.question,
        include_source_hit_ordinal=True)
    expected = {key: [] for key in sources}
    for row in rows:
        expected[sources[row["__sraf_source_hit_ordinal"]]].append(
            (row.get("__sraf_block_index"), _canonical_row(row)))
    baseline_ms = round((monotonic() - start) * 1000, 2)
    _require(bool(rows), "handoff_benchmark_no_evidence")
    expected = {key: tuple(value) for key, value in expected.items()}
    # Actual store type is required by the adapter. This fixture constructs
    # a job-shaped record only for adapter-level acceptance, not a live claim.
    job = ReportJob(job_id="rpt_"+"a"*32, status="running", prompt=scope.question,
                    filename=None, session_id="isolated-handoff", model="SRA-Structured Retrieval Agent",
                    options=intent.options(), metadata={}, idempotency_key=None,
                    request_hash="fixture", created_at="fixture", updated_at="fixture",
                    owner_kind="user", owner_id="fixture")
    budget = RequestAdmissionBudget(max_handoff_es_calls=4)
    def live():
        return None
    permitted = set(sources)
    def authorize(idx, doc):
        return (idx, doc) in permitted
    start = monotonic()
    adapter = TargetedHandoffRebuild(client=client, budget=budget, _collect_projection=True)
    rebuilt = adapter(job, intent, sources, live, authorize)
    rebuild_ms = round((monotonic() - start) * 1000, 2)
    _require(rebuilt == expected and budget.handoff_es_calls_claimed == 1,
             "handoff_benchmark_parity")
    projection = adapter._take_projection()
    private, report = {}, {}
    baseline = observe_canonical_round(
        hits, date_from=case.date, date_to=case.date,
        term_groups=[set(g) for g in intent.term_groups],
        effective_terms=list(intent.effective_terms), query_for_snippet=scope.question[:2048],
        original_question=scope.question, complete=True,
        private_evidence=private, private_report_rows=report)
    _require(projection is not None and baseline.evidence_source_pairs
             and projection.observation == replace(baseline, complete=False)
             and dict(projection.passages) == private
             and {row.pair: row for row in projection.report_rows} == report
             and adapter._take_projection() is None, "handoff_benchmark_canonical_projection")
    # Negative case: an ID that cannot exist in this synthetic corpus. This
    # fixture explicitly permits the lookup, but exact source-set validation
    # must reject it. No data mutations, no real user policy.
    missing = (index, "handoff-fixture-missing")
    _require(missing[1] not in known, "handoff_benchmark_scope")
    denied_budget = RequestAdmissionBudget(max_handoff_es_calls=1)
    try:
        TargetedHandoffRebuild(client=client, budget=denied_budget)(
            job, intent, (missing,), live, lambda idx, doc: (idx, doc) == missing)
    except HandoffRebuildUnavailable as exc:
        _require(str(exc) == "handoff_source_set_mismatch"
                 and denied_budget.handoff_es_calls_claimed == 1,
                 "handoff_benchmark_missing_not_rejected")
    else:
        raise ValueError("handoff_benchmark_missing_not_rejected")
    return {
        "case": case.ordinal, "initial_sources": len(sources),
        "canonical_rows": len(rows), "exact_row_parity": True,
        "canonical_projection_parity": True,
        "canonical_verified_pairs": len(baseline.evidence_source_pairs),
        "pre_round_complete": projection.observation.complete,
        "baseline_search_and_build_ms": baseline_ms,
        "targeted_search_and_build_ms": rebuild_ms,
        "targeted_es_attempts": budget.handoff_es_calls_claimed,
        "missing_source_rejected": True, "missing_source_attempts": 1,
        "scope": "canonical_search_builder_adapter_only",
        "llm_executed": False, "production_data": False,
    }
