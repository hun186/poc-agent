"""Opt-in bounded, content-free diagnostics for Evidence retrieval (#397 P1-a).

This emits *only* generated trace IDs, numeric per-hit/citation ordinals,
bounded counts and fixed reason-code enums. Do not add document identifiers,
query terms, text, dates, event IDs or host paths to this trace.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import json
import logging
import os
import secrets
from typing import Any

_LOG = logging.getLogger("sraf.evidence_trace")
_MAX_HIT_RECORDS = 64
_MAX_CITATION_RECORDS = 256

_task_id: ContextVar[str | None] = ContextVar("evidence_task_id", default=None)
_search_id: ContextVar[str | None] = ContextVar("evidence_search_id", default=None)


def trace_enabled() -> bool:
    return os.environ.get("SRAF_EVIDENCE_TRACE") == "1"


def current_task_trace() -> str | None:
    return _task_id.get()


@contextmanager
def bind_task_trace(task_id: str | None):
    token = _task_id.set(task_id)
    try:
        yield
    finally:
        _task_id.reset(token)


def trace_correlation() -> dict[str, str]:
    return {key: value for key, value in (
        ("task_trace_id", _task_id.get()), ("search_trace_id", _search_id.get()),
    ) if type(value) is str and len(value) == 16 and all(c in "0123456789abcdef" for c in value)}


# Each added stage has a fixed set of numbers, flags and reason codes. No
# arbitrary strings, payload fields, exception messages or DSL enter the log.
_STAGES = {
    "refiner": (
        (), ("changed",),
        ("disabled", "parsed", "fallback", "error", "not_observed"),
    ),
    "search_plan": (
        ("core_terms", "synonyms", "effective_terms", "groups", "group_memberships", "requested_hits"),
        ("explicit_date", "year_constraint", "manual_entity", "high_value_required", "selected_required"),
        (),
    ),
    "term_preparation": (
        ("extracted", "manual_matches", "manual_family_terms", "core_candidates", "returned_synonym_groups"),
        ("synonym_model_configured",), ("explicit_core", "extractor"),
    ),
    "primary_es": (("returned_hits", "total_hits"), ("timed_out",), ("eq", "gte", "unknown")),
    "search_result": (
        ("raw_scanned", "unique_candidates", "pages", "output_hits", "output_evidence", "strong", "weak"), (),
        ("primary_only", "zero_date_scoped", "script_free_fallback", "candidate_scan_limit_reached",
         "requested_size_satisfied", "es_candidates_exhausted", "additional_page_admission_denied",
         "missing_query", "failed", "unknown"),
    ),
    "report_projection": (
        ("rows", "rows_after_packing", "rows_after_review", "ref_no", "note", "note_chars", "d", "tp", "times", "title", "title_chars",
         "s", "id", "weak", "scope", "group_hits"), (),
        ("rules", "llm", "hybrid", "fallback", "unknown"),
    ),
    "generation": (
        ("input_tokens", "output_tokens", "requested_output_tokens"), ("nonempty_output",),
        ("stopped", "truncated", "unknown", "empty", "error"),
    ),
    "task_end": ((), (), ("returned", "failed")),
}


def emit_stage(stage: str, *, counts=None, flags=None, reason: str | None = None) -> None:
    if not trace_enabled() or stage not in _STAGES:
        return
    correlation = trace_correlation()
    if not correlation:
        return
    count_fields, flag_fields, reasons = _STAGES[stage]
    counts, flags = counts or {}, flags or {}
    safe_counts = {}
    for key in count_fields:
        if key in counts:
            value = counts[key]
            safe_counts[key] = value if type(value) is int and 0 <= value <= 1_000_000_000 else None
    payload = {
        "schema": "sraf_evidence_stage_trace_v1", "stage": stage, **correlation,
        "counts": safe_counts,
        "flags": {key: flags[key] for key in flag_fields if type(flags.get(key)) is bool},
    }
    if reasons:
        payload["reason"] = reason if type(reason) is str and reason in reasons else "unknown"
    _LOG.warning("SRAF_EVIDENCE_STAGE_TRACE=%s", json.dumps(
        payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True,
    ))


def trace_report_task(func):
    @wraps(func)
    def wrapped(*args, **kwargs):
        if not trace_enabled():
            return func(*args, **kwargs)
        with bind_task_trace(secrets.token_hex(8)):
            success = False
            try:
                result = func(*args, **kwargs)
                success = True
                return result
            finally:
                emit_stage("task_end", reason="returned" if success else "failed")
    return wrapped


def trace_search(func):
    @wraps(func)
    def wrapped(*args, **kwargs):
        if not trace_enabled():
            return func(*args, **kwargs)
        token = _search_id.set(secrets.token_hex(8))
        try:
            return func(*args, **kwargs)
        except Exception:
            emit_stage("search_result", reason="failed")
            raise
        finally:
            _search_id.reset(token)
    return wrapped

# Fixed internal-only stage count identifiers for #404/#405 opt-in rescue.
# Never accept caller-provided strings or event/document values as keys.
_STAGE_COUNTS = frozenset({
    "source_refill.strict_candidates", "source_refill.weak_candidates",
    "source_refill.strict_selected", "source_refill.weak_selected",
    "source_refill.unselected_by_target", "bounded_rescue.selected",
    "source_refill.enabled", "source_refill.skipped_no_evidence", "bounded_rescue.enabled",
    "bounded_rescue.skipped_no_evidence",
    "valid_budget.eligible", "valid_budget.selected", "valid_budget.not_selected",
    # #406: count-only hypothetical two-group candidates. No trust anchor
    # or report selection is implied by these counters.
    "shadow_3to2.inspected", "shadow_3to2.date_eligible",
    "shadow_3to2.strict_in_sample",
    "shadow_3to2.unanchored_text_two_group_only",
    "shadow_3to2.meta_only_two_group_only",
    "shadow_3to2.oversized_or_over_budget",
    "shadow_3to2.uninspected_by_cap",
    # Explicit original-question literal subject, used ONLY for counts; no
    # subject text or derived axis labels appear in serialized traces.
    "shadow_3to2.explicit_subject_available",
    "shadow_3to2.explicit_subject_direct_two_group_only",
    "shadow_3to2.explicit_subject_not_direct_two_group_only",
    # Strong self-contained subject text is required before same Event
    # can supply contextual *shadow* evidence. None of these counts admits it.
    "shadow_3to2.strict_subject_text_anchors_in_sample",
    "shadow_3to2.same_event_subject_context_two_group_only",
    "shadow_3to2.no_same_event_subject_context_two_group_only",
    "shadow_3to2.subject_anchors_dropped_by_cap",
    # #406 text provenance refinement: fixed count-only split between
    # >=2 independent body text groups and metadata-assisted candidates.
    "shadow_3to2.text_two_axis_only",
    "shadow_3to2.metadata_assisted_two_axis_only",
    "shadow_3to2.same_event_two_text_axis_only",
    "shadow_3to2.no_same_event_two_text_axis_only",
    # Per-builder adaptive decisions: counts only, never question/terms/IDs.
    "adaptive_3to2.attempted", "adaptive_3to2.inspected",
    "adaptive_3to2.date_eligible", "adaptive_3to2.two_text_axes",
    "adaptive_3to2.direct_subject", "adaptive_3to2.same_event_context",
    "adaptive_3to2.blocked_meta_only", "adaptive_3to2.blocked_unanchored",
    "adaptive_3to2.uninspected_by_cap", "adaptive_3to2.proposed",
    "adaptive_3to2.selected",
    "legacy.relax_attempts", "legacy.relaxed_selected",
    "legacy.fallback_no_terms_attempted", "legacy.fallback_any_term_attempted",
    "legacy.skipped_existing_evidence", "legacy.skipped_no_parsed_hits",
    "arc_relax.not_enabled", "arc_relax.missing_primary_pressure", "arc_relax.missing_request_budget",
    "arc_relax.evaluated", "group_frequency.enabled",
    "adaptive_3to2.status.disabled", "adaptive_3to2.status.insufficient_groups",
    "adaptive_3to2.status.strict_not_low", "adaptive_3to2.status.no_trusted_anchor",
    "adaptive_3to2.status.shadow", "adaptive_3to2.status.applied",
    # Diagnostic only: one parser slice is never a re-query permission.
    "health.date_eligible", "health.known_uninspected", "health.known_capped",
    "health.reason.SEARCH_INCOMPLETE",
    "health.reason.NO_PARSED_CANDIDATES",
    "health.reason.NO_DATE_ELIGIBLE_CITATIONS",
    "health.reason.NO_STRICT_TOPIC_EVIDENCE",
    "health.reason.LOW_STRICT_COVERAGE",
    "health.reason.REQUEST_LEVEL_ASSESSMENT_REQUIRED",
})

# Keep all public trace fields fixed, not influenced by Elasticsearch values.
_REASONS = frozenset({
    "accepted", "date_unmatched", "date_unknown", "date_before",
    "date_after", "year_unmatched", "no_uuid", "empty_text",
    "topic_rejected", "fallback_selected",
})


class EvidenceTrace:
    """Per builder invocation; not a cross-page or cross-request global record."""

    def __init__(self) -> None:
        self.trace_id = secrets.token_hex(8)
        self.counts: Counter[str] = Counter()
        self.documents: list[dict[str, Any]] = []
        self.citations: list[dict[str, Any]] = []
        self.documents_overflow = 0
        self.citations_overflow = 0

    @classmethod
    def from_env(cls) -> "EvidenceTrace | None":
        # Other values, including accidental non-boolean settings, remain OFF.
        return cls() if trace_enabled() else None

    def parsed_hit(
        self, *, ordinal: int, source_count: int, inner_count: int,
        parsed_count: int, selected_count: int, mode: str,
        source_uninspected_after_cap: int = 0,
    ) -> None:
        # Never capture _index/_id/uuid/title/source text or event IDs.
        if mode not in {"inner", "source", "inner+source", "fallback", "none"}:
            mode = "none"
        self.counts["parser.hits"] += 1
        self.counts["parser.source_candidates"] += source_count
        self.counts["parser.inner_returned"] += inner_count
        self.counts["parser.citations_parsed"] += parsed_count
        self.counts["parser.citations_selected"] += selected_count
        self.counts["parser.citations_capped"] += max(0, parsed_count - selected_count)
        # Source-loop cap stops *before* skipped items are validated; these
        # are possible candidates, NOT proven valid Evidence citations.
        self.counts["parser.source_uninspected_after_cap"] += max(0, source_uninspected_after_cap)
        if len(self.documents) < _MAX_HIT_RECORDS:
            self.documents.append({
                "hit_ordinal": ordinal, "mode": mode,
                "source_candidates": source_count,
                "inner_returned": inner_count,
                "parsed": parsed_count, "selected": selected_count,
                "source_uninspected_after_cap": max(0, source_uninspected_after_cap),
            })
        else:
            self.documents_overflow += 1

    def citation(self, *, stage: str, hit_ordinal: int,
                 citation_ordinal: int, reason: str) -> None:
        if stage not in {"strict", "relaxed", "fallback_no_terms",
                         "fallback_any_term"}:
            return
        reason = reason if reason in _REASONS else "topic_rejected"
        self.counts[f"{stage}.{reason}"] += 1
        if len(self.citations) < _MAX_CITATION_RECORDS:
            self.citations.append({
                "stage": stage, "hit_ordinal": hit_ordinal,
                "citation_ordinal": citation_ordinal, "reason": reason,
            })
        else:
            self.citations_overflow += 1

    def stage_count(self, key: str, count: int) -> None:
        """Count only a fixed, bounded internal rescue stage; never free text."""
        if key in _STAGE_COUNTS and type(count) is int and 0 <= count <= 1_000_000:
            self.counts[key] += count

    def sibling_correlation(self) -> dict[str, str]:
        return {"builder_trace_id": self.trace_id, **trace_correlation()}

    def strict_group_hits(self, count: int) -> None:
        # Observed on date-valid citations only. Use bounded buckets, not
        # terms, per-document strings or an unbounded count dimension.
        bucket = ("0", "1", "2", "3_plus")[min(count, 3)]
        self.counts["strict.group_hits." + bucket] += 1

    def emit(self, *, output_hits: int, output_evidence: int,
             strict_count: int, relaxed_used: bool) -> None:
        payload = {
            "schema": "sraf_evidence_retrieval_trace_v1",
            "scope": "single_builder_evaluation_not_final_report",
            "trace_id": self.trace_id,
            **trace_correlation(),
            "limits": {
                "document_records": _MAX_HIT_RECORDS,
                "citation_records": _MAX_CITATION_RECORDS,
            },
            "counters": dict(sorted(self.counts.items())),
            "strict_accepted": strict_count,
            "relaxed_used": bool(relaxed_used),
            "output_hits": output_hits,
            "output_evidence": output_evidence,
            "document_records_overflow": self.documents_overflow,
            "citation_records_overflow": self.citations_overflow,
            "documents": self.documents,
            "citations": self.citations,
        }
        _LOG.warning("SRAF_EVIDENCE_TRACE=%s", json.dumps(
            payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True,
        ))
