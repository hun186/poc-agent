"""Compatibility entrypoint for live date refill with optional local review."""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Tuple
from agent.es.arc_review_scope import FinalReviewInput, observe_final_review_scope
from agent.es.arc_ordinary_a6_transport import apply_bound_ordinary_a6_https
from agent.es.date_refill import (
    MAX_DATE_CANDIDATES, MIN_DATE_CANDIDATES, DATE_SCAN_MULTIPLIER, MAX_PAGE_SIZE,
    _hits, _total, _dedupe_key, refill_date_filtered_evidence as _refill,
)


def refill_date_filtered_evidence(
    *,
    body: Dict[str, Any],
    first_response: Dict[str, Any],
    requested_size: int,
    search_next: Callable[[Dict[str, Any]], Dict[str, Any]],
    build_evidence: Callable[[List[dict]], Tuple[List[dict], List[dict], int]],
    max_candidates: int = MAX_DATE_CANDIDATES,
    admit_next_page: Callable[[], bool] | None = None,
    arc_review_scope: FinalReviewInput | None = None,
    _arc_review_policy: Callable[..., bool] | None = None,
    _arc_review_deadline_monotonic: float | None = None,
    _arc_review_selection_sink: list[bool] | None = None,
    _arc_a6_policy: Callable[..., bool] | None = None,
    _arc_a6_query_for_snippet: str | None = None,
) -> Tuple[List[dict], List[dict], int, Dict[str, Any]]:
    observer = None
    additions = []
    if type(arc_review_scope) is FinalReviewInput and callable(_arc_a6_policy):
        def observer(**kwargs):
            # The canonical core has already produced the ordinary result.
            # Only the explicitly approved append-only suffix can leave this
            # private callback; failures keep the exact baseline.
            baseline = kwargs["selected_evidence"]
            try:
                proposed = apply_bound_ordinary_a6_https(
                    arc_review_scope, **kwargs,
                    query_for_snippet=_arc_a6_query_for_snippet,
                    deadline=_arc_review_deadline_monotonic,
                    check_a6_egress=_arc_a6_policy,
                )
                if (type(proposed) is list and len(proposed) > len(baseline)
                        and all(a is b for a, b in zip(proposed, baseline))):
                    suffix = proposed[len(baseline):]
                    # Keep the public provenance boundary: the new rows
                    # must not expose private source/block ordinals.
                    additions.extend([
                        {k: v for k, v in row.items()
                         if k not in ("__sraf_source_hit_ordinal", "__sraf_block_index")}
                        for row in suffix
                    ])
            except Exception:
                # Optional private model work cannot fail the baseline.
                additions.clear()
    elif type(arc_review_scope) is FinalReviewInput:
        def observer(**kwargs):
            observe_final_review_scope(
                arc_review_scope, check_review_egress=_arc_review_policy,
                review_deadline_monotonic=_arc_review_deadline_monotonic,
                selection_sink=_arc_review_selection_sink, **kwargs,
            )
    result = _refill(
        body=body, first_response=first_response, requested_size=requested_size,
        search_next=search_next, build_evidence=build_evidence,
        max_candidates=max_candidates, admit_next_page=admit_next_page,
        observe_final=observer,
    )
    if not additions:
        return result
    hits, evidence, _, meta = result
    evidence = evidence + additions
    return hits, evidence, sum(1 for row in evidence if row.get("synonym_hits")), meta
