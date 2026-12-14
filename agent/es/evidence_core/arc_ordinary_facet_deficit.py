"""Private ordinary facet-deficit accounting on exact retained Evidence.

Labels must be independently attested by a trusted caller. No semantic
inference from lexical co-occurrence, transport, model call or grant here.
A negative result concerns only this retained selection, never the corpus.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import hashlib
import json

from .arc_relax_shadow import MAX_ROWS, MAX_CHARS, MAX_ROW_CHARS, MAX_HITS
from .builder import serialize_evidence_snippet
from .models import EvidenceSnippet
from .question_anchor import derive_explicit_question_anchor
from .text_norm import normalize_for_match
from ..event_time import linked_intervals_contained

_LABELS = frozenset({"supports", "not_support", "uncertain"})


@dataclass(frozen=True, repr=False)
class OrdinaryFacetInput:
    digest: bytes = field(repr=False)
    axes: tuple[int, ...]
    min_evidence: int
    min_sources: int


@dataclass(frozen=True, repr=False)
class OrdinaryFacetAssessment:
    input: OrdinaryFacetInput = field(repr=False)
    # Exact baseline order; each row has one entity label followed by the
    # independently assessed labels for the explicitly mapped facet axes.
    labels: tuple[tuple[str, ...], ...] = field(repr=False)


def make_ordinary_facet_input(*, baseline, groups, question, date_from,
                              date_to, index, source_ids, axes,
                              min_evidence, min_sources):
    """Freeze exact private row, source, question, scope and ordered mapping."""
    try:
        if (type(baseline) is not list or not 1 <= len(baseline) <= MAX_ROWS
                or type(groups) is not list or not 3 <= len(groups) <= 16
                or any(type(g) is not set or not g for g in groups)
                or sum(map(len, groups)) > 64
                or any(type(t) is not str or not 0 < len(t) <= 160
                       for g in groups for t in g)
                or type(question) is not str or not 0 < len(question) <= 6000
                or type(date_from) is not str or type(date_to) is not str
                or date.fromisoformat(date_from).isoformat() != date_from
                or date.fromisoformat(date_to).isoformat() != date_to
                or date_from > date_to
                or type(index) is not str or not 0 < len(index) <= 128
                or type(source_ids) is not tuple or not 1 <= len(source_ids) <= MAX_HITS
                or any(type(s) is not str or not 0 < len(s) <= 512 for s in source_ids)
                or len(set(source_ids)) != len(source_ids)
                or type(axes) is not tuple or not 1 <= len(axes) <= 7
                or any(type(i) is not int or not 0 <= i < len(groups) for i in axes)
                or len(set(axes)) != len(axes)
                or type(min_evidence) is not int or not 1 <= min_evidence <= 20
                or type(min_sources) is not int or not 1 <= min_sources <= 10):
            return None
        anchor = derive_explicit_question_anchor(question, groups)
        if anchor is None or anchor.axis_index in axes:
            return None
        if (any(type(r) is not EvidenceSnippet or r.match_policy != "strict"
                or type(r.source_hit_ordinal) is not int
                or not 0 <= r.source_hit_ordinal < len(source_ids)
                or type(r.text) is not str or not 0 < len(r.text) <= MAX_ROW_CHARS
                for r in baseline) or sum(len(r.text) for r in baseline) > MAX_CHARS):
            return None
        payload = (question, date_from, date_to, index, source_ids,
                   [sorted(g) for g in groups], axes, min_evidence, min_sources,
                   [serialize_evidence_snippet(r, include_source_hit_ordinal=True)
                    for r in baseline])
        digest = hashlib.sha256()
        size = 0
        encoder = json.JSONEncoder(ensure_ascii=True, sort_keys=True,
                                   separators=(",", ":"), allow_nan=False)
        for chunk in encoder.iterencode(payload):
            data = chunk.encode("ascii")
            size += len(data)
            if size > 2 * 1024 * 1024:
                return None
            digest.update(data)
        return OrdinaryFacetInput(digest.digest(), axes, min_evidence, min_sources)
    except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        return None


def evaluate_ordinary_facets(assessment, *, baseline, groups, question,
                             date_from, date_to, index, source_ids):
    """Return ordered private (axis, status) or None on malformed/stale input.

    Unknown is not negative. A confirmed shortage requires complete decisive
    labels for that facet; proven sufficiency may coexist with uncertainty.
    Duplicate normalized text cannot inflate the evidence floor. Source
    count uses concrete source ordinals, not citation metadata or UUIDs.
    """
    if (type(assessment) is not OrdinaryFacetAssessment
            or type(assessment.input) is not OrdinaryFacetInput):
        return None
    target = assessment.input
    current = make_ordinary_facet_input(
        baseline=baseline, groups=groups, question=question, date_from=date_from,
        date_to=date_to, index=index, source_ids=source_ids, axes=target.axes,
        min_evidence=target.min_evidence, min_sources=target.min_sources)
    if current is None or current != target:
        return None
    labels = assessment.labels
    if (type(labels) is not tuple or len(labels) != len(baseline)
            or any(type(row) is not tuple or len(row) != 1 + len(target.axes)
                   or any(type(v) is not str or v not in _LABELS for v in row)
                   for row in labels)):
        return None
    return tuple((axis, _facet_status(target, texts, sources, unknown))
                 for axis, texts, sources, unknown in
                 _ordinary_facet_support(target, baseline, labels, date_from, date_to))


def _facet_status(target, texts, sources, unknown):
    if len(texts) >= target.min_evidence and len(sources) >= target.min_sources:
        return "sufficient"
    if unknown:
        return "unknown"
    return "insufficient" if texts else "no_verified_support"


def _ordinary_facet_support(target, baseline, labels, date_from, date_to):
    """Private shared accounting after exact input and matrix validation."""
    result = []
    for col, axis in enumerate(target.axes, 1):
        texts, sources = set(), set()
        unknown = False
        for row, values in zip(baseline, labels):
            entity, facet = values[0], values[col]
            if entity == "not_support" or facet == "not_support":
                continue
            if (entity == "uncertain" or facet == "uncertain"
                    or row.match_scope not in ("text", "mixed")
                    or not linked_intervals_contained(row.event_time_candidates,
                                                      date_from, date_to)):
                unknown = True
                continue
            text = normalize_for_match(row.text)
            if not text:
                unknown = True
                continue
            texts.add(text)
            sources.add(row.source_hit_ordinal)
        result.append((axis, texts, sources, unknown))
    return tuple(result)
