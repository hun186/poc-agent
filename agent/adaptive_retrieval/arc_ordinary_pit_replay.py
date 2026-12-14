"""Private owner-attested PIT slice and exact strict canonical replay.

Not an egress grant or request-wide coverage verdict. No provider calls,
ES IO, plan admission, report mutation or production caller. The trusted
caller must use the same snippet query and exact current owner binding;
this bounded packet is private and mutable contents must be revalidated
before future consumption. A complete returned slice is not a corpus total.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os

from agent.external_capabilities import requirement_acceptance_active
from agent.es.arc_ordinary_a6_binding import _fingerprint
from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits, bind_arc_budget, current_arc_budget
from agent.es.evidence_core.arc_relax_shadow import (
    MAX_HITS, MAX_ROWS, MAX_ROWS_PER_HIT, MAX_ROW_CHARS, MAX_CHARS, StrictSliceCounts,
)
from agent.es.evidence_core.arc_tighten_shadow import CandidatePressure
from agent.es.evidence_core.builder import build_hits_and_evidence, collect_snippets, serialize_evidence_snippet
from agent.es.evidence_core.models import EvidenceBuildConfig
from agent.es.evidence_core.parser import parse_es_hits
from agent.es.ordinary_scope_receipt import current_ordinary_scope_capture
from .round_query_execution import CompletedSingleQueryRound, FrozenSingleQueryPlan
from .worker_scope_binding import WorkerScopeBinding


@dataclass(frozen=True, repr=False)
class _BoundOrdinaryPITSlice:
    plan: FrozenSingleQueryPlan
    receipt: CompletedSingleQueryRound
    binding: WorkerScopeBinding
    arc: ArcRequestBudget
    raw_digest: bytes
    source_ids: tuple[str, ...]
    query_for_snippet: str
    hits: list = field(repr=False)
    baseline: list = field(repr=False)
    groups: list = field(repr=False)
    counts: StrictSliceCounts = field(repr=False)
    pressure: CandidatePressure


def _compatible():
    return (not requirement_acceptance_active()
            and current_ordinary_scope_capture() is None
            and os.getenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off") == "off"
            and os.getenv("SRAF_EVIDENCE_RESCUE", "") != "1"
            and os.getenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "") != "1")


def prepare_bound_ordinary_pit_slice(*, binding, plan, receipt, query_for_snippet):
    """Replay only the nonempty exact strict baseline from the same captured PIT.

    Two existing ARC scan reservations (parser and builder replay). Fail
    closed on missing capture, stale owner, scope or content mutation, changed
    config, capped sample or disagreement with the actual canonical builder.
    No new model/ES slot. Failure does not change the main canonical result.
    """
    try:
        scope = current_arc_budget()
        if (type(binding) is not WorkerScopeBinding
                or type(plan) is not FrozenSingleQueryPlan
                or type(receipt) is not CompletedSingleQueryRound
                or binding._coordinator is not plan.coordinator
                or binding._constraints is not plan.constraints
                or scope is None or type(scope[0]) is not ArcRequestBudget
                or scope[1] != plan.round_number
                or scope[0]._model_window_guard != plan.coordinator._budget.optional_model_window_open
                or type(query_for_snippet) is not str
                or not 0 < len(query_for_snippet) <= 2048
                or not _compatible()
                or plan.constraints.keyword_policy != "flexible"
                or len(plan.constraints.allowed_indexes) != 1
                or type(receipt.hits) is not tuple
                or not 1 <= len(receipt.hits) <= MAX_HITS):
            return None
        arc, number = scope
        strategy = plan.coordinator._active_lexical_strategy(number, plan.next_round_plan)
        groups = [set(g) for g in strategy.term_groups]
        index = plan.constraints.allowed_indexes[0]
        source_ids = tuple(h.get("_id") for h in receipt.hits)
        if (any(type(s) is not str or not 0 < len(s) <= 256 for s in source_ids)
                or len(set(source_ids)) != len(source_ids)
                or any(h.get("_index") != index for h in receipt.hits)):
            return None
        window = plan.constraints.event_date
        if window.start is None or window.end is None:
            return None
        stamp = binding._claim_ordinary_pit_replay(plan, receipt)
        if stamp is None:
            return None

        def current():
            return (_compatible() and current_arc_budget() == scope
                    and arc.model_window_open(admission=False)
                    and plan.coordinator._active_lexical_strategy(number, plan.next_round_plan) is strategy
                    and _fingerprint(receipt.hits) == stamp)

        if (not current() or not arc.reserve(number, ArcUnits(
                slices=2, hits=2 * MAX_HITS, rows=2 * MAX_ROWS, chars=2 * MAX_CHARS))):
            return None
        raw = list(receipt.hits)
        hits, _ = parse_es_hits(raw, query_for_snippet=query_for_snippet,
                                config=EvidenceBuildConfig())
        if (len(hits) != len(raw)
                or any(h.source_hit_ordinal != i or len(h.citations) > MAX_ROWS_PER_HIT
                       for i, h in enumerate(hits))):
            return None
        texts = [c.text for h in hits for c in h.citations]
        if (not 1 <= len(texts) <= MAX_ROWS
                or any(type(t) is not str or not 0 < len(t) <= MAX_ROW_CHARS for t in texts)
                or sum(map(len, texts)) > MAX_CHARS):
            return None
        counts = StrictSliceCounts()
        strict = collect_snippets(hits, date_from=window.start, date_to=window.end,
                                  term_groups=groups, min_groups_required=None, arc_counts=counts)
        if not 1 <= len(strict) <= MAX_ROWS:
            return None
        # Same production canonical builder, without optional shadow budget
        # work. The replay must equal the complete strict rows and retained
        # source order, not just a count or UUID join.
        with bind_arc_budget(None):
            selected, rows, _ = build_hits_and_evidence(
                raw, date_from=window.start, date_to=window.end,
                effective_terms=list(strategy.effective_terms),
                term_groups=groups, query_for_snippet=query_for_snippet,
                original_question=plan.constraints.question,
                config=EvidenceBuildConfig(), include_source_hit_ordinal=True)
        expected = [serialize_evidence_snippet(e, include_source_hit_ordinal=True) for e in strict]
        if (rows != expected or [row.get("__sraf_source_hit_ordinal") for row in selected]
                != sorted({e.source_hit_ordinal for e in strict})):
            return None
        binding.recheck_semantic_authorization(plan)
        if not current():
            return None
        return _BoundOrdinaryPITSlice(
            plan, receipt, binding, arc, stamp, source_ids, query_for_snippet,
            hits, strict, groups, counts, CandidatePressure(returned=len(hits)))
    except Exception:
        # Never expose raw receipt, private rows, owner or policy exception.
        return None
