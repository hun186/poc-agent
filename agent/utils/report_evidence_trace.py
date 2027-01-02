"""Private, opt-in count-only observability of report Evidence sent to the LLM.

All inputs to the emitted log are numeric counts and a bool determined at the
callsite; no source identifiers, dates, queries, notes or prompts are logged.
"""
from __future__ import annotations

import json
import logging
import secrets
from typing import Any, Iterable

from shared.citations.citation_id import pick_doc_id
from agent.es.evidence_core.trace import emit_stage, trace_correlation, trace_enabled
from agent.utils.evidence_pack import FIELD_ORDER


def count_identified_sources(snippets: Iterable[dict[str, Any]]) -> int:
    """Count known document identities without logging, hashing or exposing IDs.

    Snippets without a canonical ID are excluded; this is intentionally a
    lower-bound on document coverage, not the count of all distinct documents.
    """
    ids: set[str] = set()
    for snippet in snippets:
        if isinstance(snippet, dict):
            doc_id = pick_doc_id(snippet)
            if doc_id:
                ids.add(doc_id)
    return len(ids)

_LOG = logging.getLogger("sraf.report_evidence_trace")


def emit_report_evidence_trace(
    *, incoming: int, strong: int, weak: int,
    picked: int, compressed: int, llm_input: int,
    max_for_llm: int, prompt_chars: int,
    truncated_notes: int = 0, truncated_titles: int = 0,
    incoming_identified_sources: int = 0,
    picked_identified_sources: int = 0,
    llm_input_identified_sources: int = 0,
    skipped_incomplete: bool = False,
    skipped_confirmed_no_support: bool = False,
) -> None:
    """One invocation per report attempt, before its report LLM request.

    Counts are measured by caller from the actual lists after each stage.
    Character counts are NOT token counts; this does not audit LLM completion.
    """
    if not trace_enabled():
        return
    raw_counts = {
        "incoming": incoming,
        "strong": strong,
        "weak": weak,
        "picked": picked,
        "compressed": compressed,
        "llm_input": llm_input,
        "max_for_llm": max_for_llm,
        "prompt_chars": prompt_chars,
        "truncated_notes": truncated_notes,
        "truncated_titles": truncated_titles,
        "incoming_identified_sources": incoming_identified_sources,
        "picked_identified_sources": picked_identified_sources,
        "llm_input_identified_sources": llm_input_identified_sources,
    }
    # No user-controlled content or data fields are accepted by this logger.
    counts = {key: max(0, int(value)) for key, value in raw_counts.items()}
    counters = {
        **counts,
        "strong_or_weak_unselected": max(0, counts["incoming"] - counts["picked"]),
        "removed_during_compression": max(0, counts["picked"] - counts["compressed"]),
        "removed_after_field_selection": max(0, counts["compressed"] - counts["llm_input"]),
    }
    payload = {
        "schema": "sraf_report_evidence_counts_v1",
        "scope": "single_report_pre_llm_not_final_report_or_token_count",
        "trace_id": secrets.token_hex(8),
        **trace_correlation(),
        "report_llm_skipped_incomplete_search": bool(skipped_incomplete),
        **({"report_llm_skipped_confirmed_no_support": True}
           if skipped_confirmed_no_support else {}),
        "counters": counters,
    }
    _LOG.warning("SRAF_REPORT_EVIDENCE_TRACE=%s", json.dumps(
        payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ))


def observe_report_projection(rows: list[dict], *, packed: int, reviewed: int,
                              mode: str | None, fallback: bool) -> None:
    if not trace_enabled() or not trace_correlation():
        return
    counts = dict.fromkeys(FIELD_ORDER, 0)
    counts.update(rows=len(rows), rows_after_packing=packed, rows_after_review=reviewed,
                  note_chars=0, title_chars=0)
    for row in rows:
        if not isinstance(row, dict):
            continue
        for field in FIELD_ORDER:
            if field in row:
                counts[field] += 1
        for field in ("note", "title"):
            value = row.get(field)
            if isinstance(value, str):
                counts[field + "_chars"] += len(value)
    emit_stage("report_projection", counts=counts, reason="fallback" if fallback else mode)
