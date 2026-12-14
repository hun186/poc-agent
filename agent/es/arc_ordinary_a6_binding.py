"""Private ordinary A6 bridge from a real primary/final refill receipt.

No public route, automatic activation, network transport or owner grant.
A future trusted caller must provide the independent live owner/endpoint/
model/egress policy and a bounded assessor. The receipt's object identity
is not proof of an immutable ES snapshot.
"""
from __future__ import annotations

import hashlib
import json
import os

from agent.arc_mode import arc_shadow_enabled
from .arc_request_budget import ArcUnits, current_arc_budget
from .arc_review_scope import (
    FinalReviewInput, PrimaryReviewReceipt, make_final_review_input,
    review_scope_enabled,
)
from .ordinary_scope_receipt import current_ordinary_scope_capture
from .evidence_core.arc_ordinary_a6_selection import select_same_round_a6
from .evidence_core.arc_relax_shadow import (
    MAX_CHARS, MAX_HITS, MAX_ROWS, MAX_ROWS_PER_HIT, MAX_ROW_CHARS,
    TARGET_STRICT, StrictSliceCounts,
)
from .evidence_core.arc_tighten_shadow import CandidatePressure
from .evidence_core.builder import collect_snippets, serialize_evidence_snippet
from .evidence_core.models import EvidenceBuildConfig
from .evidence_core.parser import parse_es_hits

_ORIGIN = "__sraf_source_hit_ordinal"
_MAX_BIND_BYTES = 2 * 1024 * 1024


def _fingerprint(*values):
    """Bounded private mutation check, never a logged or durable identifier."""
    digest = hashlib.sha256()
    size = 0
    encoder = json.JSONEncoder(ensure_ascii=True, sort_keys=True,
                               separators=(",", ":"), allow_nan=False)
    for chunk in encoder.iterencode(values):
        raw = chunk.encode("ascii")
        size += len(raw)
        if size > _MAX_BIND_BYTES:
            return None
        digest.update(raw)
    return digest.digest()


def _compatible(index):
    return (review_scope_enabled(index)
            and arc_shadow_enabled("SRAF_ARC_RELAX")
            and arc_shadow_enabled("SRAF_ARC_STRATEGY")
            and current_ordinary_scope_capture() is None
            and os.getenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off") == "off"
            and os.getenv("SRAF_EVIDENCE_RESCUE", "") != "1"
            and os.getenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "") != "1")


def apply_bound_ordinary_a6(scope, *, body, first_response, raw, selected,
                            selected_evidence, meta, query_for_snippet,
                            deadline, authorize, assess, missing_facet_axes=None,
                            facet_assessment=None):
    """Append approved rows only after exact bounded canonical replay.

    Return the same baseline object on abstention. This is a private
    post-refill adapter, not a live caller. Its explicit callbacks are
    trusted Python interfaces, not model arguments. Source IDs come from
    the concrete primary receipt, never UUID or citation metadata. An optional
    missing_facet_axes tuple must come from a trusted independent assessment
    of this exact retained baseline and group mapping; no public input binds it.
    Alternatively a private facet_assessment carries exact-bound independent
    labels; never use both. Neither is an authorization or transport.
    """
    from agent.external_capabilities import requirement_acceptance_active

    baseline = selected_evidence
    budget_scope = current_arc_budget()
    if (type(scope) is not FinalReviewInput
            or type(scope.primary) is not PrimaryReviewReceipt
            or budget_scope is None or not callable(authorize)
            or not callable(assess)
            or type(query_for_snippet) is not str
            or not 0 < len(query_for_snippet) <= 8192
            or type(baseline) is not list
            or not 1 <= len(baseline) <= MAX_ROWS
            or (missing_facet_axes is not None and facet_assessment is not None)
            or (missing_facet_axes is None and facet_assessment is None
                and len(baseline) >= TARGET_STRICT)):
        return baseline
    receipt = scope.primary
    budget, ordinal = budget_scope

    def current():
        return (_compatible(receipt.index)
                and not requirement_acceptance_active()
                and current_arc_budget() == budget_scope)

    def valid_receipt():
        if (not current() or body is not receipt.body
                or first_response is not receipt.response
                or type(raw) is not list or not 1 <= len(raw) <= MAX_HITS
                or type(receipt.hits) is not tuple or type(receipt.ids) is not tuple
                or len(raw) != len(receipt.hits) or len(raw) != len(receipt.ids)
                or len(set(receipt.ids)) != len(receipt.ids)
                or type(meta) is not dict
                or type(meta.get("pages_fetched")) is not int
                or meta["pages_fetched"] != 1
                or meta.get("incomplete_due_to_scan_limit") is not False
                or meta.get("incomplete_due_to_page_admission", False) is not False
                or type(selected) is not list or not 1 <= len(selected) <= len(raw)
                or type(meta.get("requested_size")) is not int
                or meta["requested_size"] < len(selected)
                or type(meta.get("result_count")) is not int
                or meta["result_count"] != len(selected)
                or any(type(meta.get(k)) is not int or meta[k] != len(raw)
                       for k in ("candidates_scanned", "candidates_unique"))):
            return False
        pressure = CandidatePressure.from_primary(first_response)
        if (pressure.relation != "eq" or pressure.total != len(raw)
                or pressure.returned != len(raw)):
            return False
        actual = first_response["hits"]["hits"]
        return all(type(h) is dict and h is recorded and h is original
                   and h.get("_index") == receipt.index and h.get("_id") == source
                   and type(source) is str and 0 < len(source) <= 512
                   for h, recorded, original, source in
                   zip(raw, receipt.hits, actual, receipt.ids))

    def fingerprint():
        return _fingerprint(body, first_response, selected, baseline, meta)

    try:
        if not valid_receipt():
            return baseline
        groups = [set(g) for g in scope.groups]
        if make_final_review_input(receipt, question=scope.original_question,
                groups=groups, date_from=scope.date_from, date_to=scope.date_to,
                manual=False) != scope:
            return baseline
        if any(type(row) is not dict or row.get("match_policy") != "strict"
               for row in baseline):
            return baseline
        stamp = fingerprint()
        if stamp is None or not budget.reserve(ordinal, ArcUnits(
                slices=1, hits=MAX_HITS, rows=MAX_ROWS, chars=MAX_CHARS)):
            return baseline
        hits, _ = parse_es_hits(raw, query_for_snippet=query_for_snippet,
                                config=EvidenceBuildConfig())
        if (len(hits) != len(raw)
                or any(h.source_hit_ordinal != i
                       or len(h.citations) > MAX_ROWS_PER_HIT
                       for i, h in enumerate(hits))):
            return baseline
        texts = [c.text for h in hits for c in h.citations]
        if (not 1 <= len(texts) <= MAX_ROWS
                or any(type(t) is not str or not 0 < len(t) <= MAX_ROW_CHARS
                       for t in texts)
                or sum(map(len, texts)) > MAX_CHARS):
            return baseline
        counts = StrictSliceCounts()
        strict = collect_snippets(hits, date_from=scope.date_from,
            date_to=scope.date_to, term_groups=groups, min_groups_required=None,
            arc_counts=counts)
        if (not 1 <= len(strict) <= MAX_ROWS
                or (missing_facet_axes is None and facet_assessment is None
                    and len(strict) >= TARGET_STRICT)):
            return baseline
        expected_origins = sorted({e.source_hit_ordinal for e in strict})
        if (any(type(row) is not dict or type(row.get(_ORIGIN)) is not int
                for row in selected)
                or [row[_ORIGIN] for row in selected] != expected_origins
                or [serialize_evidence_snippet(e, include_source_hit_ordinal=True)
                    for e in strict] != baseline):
            return baseline

        def still_bound():
            return valid_receipt() and fingerprint() == stamp

        def authorize_bound(batch):
            return (still_bound() and authorize(batch) is True and still_bound())

        if not still_bound():
            return baseline
        result = select_same_round_a6(
            hits=hits, baseline=strict, groups=groups, counts=counts,
            pressure=CandidatePressure.from_primary(first_response),
            question=scope.original_question, date_from=scope.date_from,
            date_to=scope.date_to, index=receipt.index, source_ids=receipt.ids,
            deadline=deadline, authorize=authorize_bound, assess=assess,
            missing_facet_axes=missing_facet_axes, facet_assessment=facet_assessment)
        if result is strict or not still_bound():
            return baseline
        # Preserve the exact original dict rows, not a reconstructed prefix.
        return baseline + [serialize_evidence_snippet(e, include_source_hit_ordinal=True)
                           for e in result[len(strict):]]
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return baseline
