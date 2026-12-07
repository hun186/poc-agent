"""Opt-in targeted ES rebuild for the private handoff gate; no runtime wiring.

Use the existing canonical query and builder, narrow with exact document IDs,
charge the same request-wide ES budget, and never infer a complete search
from a targeted hit set. No model egress, version shortcut or ledger mutation.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import json

from agent.adaptive_retrieval.evidence_ledger import (
    RoundObservation, PrivateCanonicalEvidence, CanonicalReportEvidence,
    _project_built_evidence, _es_source_keys,
)

from agent.adaptive_retrieval.es_pit_adapter import _query, _response
from agent.adaptive_retrieval.es_page_fence import _page_hits
from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
from agent.es.evidence_core.builder import build_hits_and_evidence
from agent.es.ordinary_scope_receipt import _canonical_row
from api.services.sraf_adaptive_job_runtime import AdaptiveJobIntent
from api.services.report_job_store import ReportJob

MAX_SOURCES = 128
BATCH_SIZE = 32
MAX_BATCHES = 4
MAX_INPUT_BYTES = 8 * 1024 * 1024
MAX_ROWS = 256
MAX_CONTENT_BYTES = 131072


class HandoffRebuildUnavailable(ValueError):
    """Fixed private reason, never include document or transport details."""


@dataclass(frozen=True, repr=False)
class CanonicalHandoffCandidates:
    """Fresh canonical pre-round candidates, NOT semantic/coverage witnesses."""
    observation: RoundObservation = field(repr=False)
    passages: tuple[tuple[tuple[str, str], PrivateCanonicalEvidence], ...] = field(repr=False)
    report_rows: tuple[CanonicalReportEvidence, ...] = field(repr=False)
    source_map: tuple[tuple[str, tuple[str, str]], ...] = field(repr=False)


class TargetedHandoffRebuild:
    def __init__(self, *, client, budget, _collect_projection=False):
        if (type(budget) is not RequestAdmissionBudget
                or not callable(getattr(client, "options", None))
                or type(_collect_projection) is not bool):
            raise ValueError("handoff_rebuild_context")
        self._client = client
        self._budget = budget
        self._used = False
        self._collect_projection = _collect_projection
        self._projection = None

    def __call__(self, job, intent, sources, live, authorized):
        # Only the private claimed handoff gate may supply these guards.
        # Single sequential use, no retries or per-document fallback.
        if (self._used or type(job) is not ReportJob or type(intent) is not AdaptiveJobIntent
                or type(sources) is not tuple or not 0 < len(sources) <= MAX_SOURCES
                or not callable(live) or not callable(authorized)):
            raise HandoffRebuildUnavailable("handoff_rebuild_context")
        self._used = True
        groups = defaultdict(list)
        seen = set()
        c = intent.constraints
        if c.fixed_fields or c.analysis_date.source != "none":
            raise HandoffRebuildUnavailable("handoff_unsupported_scope")
        for key in sources:
            if (type(key) is not tuple or len(key) != 2
                    or type(key[0]) is not str or key[0] not in c.allowed_indexes
                    or type(key[1]) is not str or not 0 < len(key[1]) <= 256
                    or any(ord(ch) < 32 or ord(ch) == 127 for ch in key[1])
                    or key in seen):
                raise HandoffRebuildUnavailable("handoff_source_unverified")
            groups[key[0]].append(key[1])
            seen.add(key)
        batches = [(index, tuple(ids[i:i+BATCH_SIZE])) for index, ids in groups.items()
                   for i in range(0, len(ids), BATCH_SIZE)]
        if len(batches) > MAX_BATCHES:
            raise HandoffRebuildUnavailable("handoff_batch_limit")
        # No caller-supplied DSL or optional terms. Compile original scope.
        all_hits = {}
        input_bytes = 0
        for index, ids in batches:
            live()
            if not all(authorized(index, doc) is True for doc in ids):
                raise HandoffRebuildUnavailable("handoff_document_denied")
            body = _query(c, optional_terms=(), page_size=len(ids))
            body["query"]["function_score"]["query"]["bool"]["filter"].append(
                {"ids": {"values": list(ids)}})
            # _shard_doc is PIT-only; targeted exact-set queries do not page.
            body.pop("sort", None)
            body["track_total_hits"] = True
            live()
            timeout = self._budget.claim_handoff_es_call()
            if not timeout:
                raise HandoffRebuildUnavailable("handoff_es_budget")
            # No implicit retries; count admitted failures as spent.
            response = _response(self._client.options(
                request_timeout=timeout, max_retries=0, retry_on_timeout=False,
            ).search(index=index, body=body, allow_partial_search_results=False,
                     ignore_unavailable=False, allow_no_indices=False))
            live()
            snap = self._budget.snapshot()
            if snap.remaining_seconds <= snap.generation_reserve_seconds:
                raise HandoffRebuildUnavailable("handoff_es_deadline")
            hits = _page_hits(response, len(ids), (index,))
            total = response["hits"].get("total")
            if (type(total) is not dict or total.get("relation") != "eq"
                    or type(total.get("value")) is not int or total["value"] != len(ids)
                    or len(hits) != len(ids)
                    or set(hit["_id"] for hit in hits) != set(ids)):
                raise HandoffRebuildUnavailable("handoff_source_set_mismatch")
            for hit in hits:
                key = (hit["_index"], hit["_id"])
                if key in all_hits:
                    raise HandoffRebuildUnavailable("handoff_source_duplicate")
                # Post-transport processing cap, NOT an HTTP byte limit.
                input_bytes += len(json.dumps(hit, ensure_ascii=False,
                                              allow_nan=False).encode("utf-8"))
                if input_bytes > MAX_INPUT_BYTES:
                    raise HandoffRebuildUnavailable("handoff_source_bytes")
                all_hits[key] = hit
            if not all(authorized(index, doc) is True for doc in ids):
                raise HandoffRebuildUnavailable("handoff_document_denied")
        live()
        ordered = [all_hits[key] for key in sources]
        _, rows, _ = build_hits_and_evidence(
            ordered, date_from=c.event_date.start, date_to=c.event_date.end,
            allowed_years=None, effective_terms=list(intent.effective_terms),
            term_groups=[set(g) for g in intent.term_groups],
            query_for_snippet=c.question[:2048], original_question=c.question,
            include_source_hit_ordinal=True,
        )
        if type(rows) is not list or len(rows) > MAX_ROWS:
            raise HandoffRebuildUnavailable("handoff_evidence_limit")
        result = {key: [] for key in sources}
        total_bytes = 0
        for row in rows:
            ordinal = row.get("__sraf_source_hit_ordinal")
            block = row.get("__sraf_block_index")
            if (type(ordinal) is not int or not 0 <= ordinal < len(sources)
                    or (block is not None and (type(block) is not int or block < 0))):
                raise HandoffRebuildUnavailable("handoff_evidence_source")
            raw = _canonical_row(row)
            total_bytes += len(raw)
            if total_bytes > MAX_CONTENT_BYTES:
                raise HandoffRebuildUnavailable("handoff_evidence_limit")
            result[sources[ordinal]].append((block, raw))
        projection = None
        if self._collect_projection:
            private, report = {}, {}
            observation = _project_built_evidence(
                ordered, rows, date_from=c.event_date.start, date_to=c.event_date.end,
                complete=False, private_evidence=private, private_report_rows=report)
            projection = CanonicalHandoffCandidates(
                observation, tuple(private.items()), tuple(report.values()),
                tuple(zip(_es_source_keys(ordered), sources)))
        live()
        snap = self._budget.snapshot()
        if snap.remaining_seconds <= snap.generation_reserve_seconds:
            raise HandoffRebuildUnavailable("handoff_es_deadline")
        self._projection = projection
        return {key: tuple(value) for key, value in result.items()}

    def _take_projection(self):
        """Single-use internal result; caller must first validate the archive."""
        value = self._projection
        self._projection = None
        return value
