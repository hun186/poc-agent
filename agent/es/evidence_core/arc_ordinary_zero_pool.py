"""Offline, count-only eligibility diagnostic for a zero-strict A6 pool.

Unlike the deep PIT path, this requires an exhausted exact single-index
primary response. It never selects Evidence, calls a model, replaces the
legacy fallback, or establishes authority or real corpus completeness.
"""
from __future__ import annotations

import json
import re

from .arc_relax_replay import _KEYS, _MAX_CASE_BYTES, _date_window
from .arc_relax_shadow import (
    MAX_HITS, MAX_ROWS, MAX_ROWS_PER_HIT, MAX_CHARS, MAX_ROW_CHARS,
    StrictSliceCounts, _identity,
)
from .arc_tighten_shadow import CandidatePressure
from .builder import collect_snippets
from .cross_language_alias import alias_matches, _collision_key
from .models import EvidenceBuildConfig
from .parser import parse_es_hits
from .question_anchor import derive_explicit_question_anchor
from .snippet import build_evidence_snippet
from ..arc_request_budget import ArcRequestBudget, ArcUnits, bind_arc_budget, current_arc_budget
from ..event_time import linked_intervals_contained

_INDEX = re.compile(r"[a-z0-9][a-z0-9_.-]{0,127}\Z")


def diagnose_zero_pool(case):
    return _inspect_zero_pool(case)


def _inspect_zero_pool(case, *, prepared=None):
    # Private offline caller may collect exact canonical candidate rows.
    # The public count-only diagnostic never returns or logs those rows.
    result = {"schema": "sraf_arc_ordinary_zero_pool_v1",
              "scope": "offline_exact_primary_candidate_pool_not_semantic_approval",
              "status": "invalid_fixture", "production_authorized": False}
    if current_arc_budget() is not None:
        return {**result, "status": "active_budget_unsupported"}
    budget = ArcRequestBudget()
    try:
        if type(case) is not dict or set(case) != _KEYS:
            return result
        raw = json.dumps(case, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
        if not 0 < len(raw) <= _MAX_CASE_BYTES:
            return result
        case = json.loads(raw)
        q, query, groups = case["question"], case["query"], case["groups"]
        start, end, response = case["date_from"], case["date_to"], case["response"]
        if (type(q) is not str or not 0 < len(q) <= 6000
                or type(query) is not str or not 0 < len(query) <= 2048
                or not _date_window(start, end)
                or type(groups) is not list or not 3 <= len(groups) <= 8
                or any(type(g) is not list or not g
                       or any(type(t) is not str or not 0 < len(t) <= 160 or not t.strip()
                              for t in g) or len(set(g)) != len(g) for g in groups)
                or sum(map(len, groups)) > 64):
            return result
        groups = [set(g) for g in groups]
        anchor = derive_explicit_question_anchor(q, groups)
        if anchor is None:
            return {**result, "status": "no_trusted_anchor"}
        owners = {}
        for axis, group in enumerate(groups):
            for term in group:
                key = _collision_key(term)
                if not key or owners.setdefault(key, axis) != axis:
                    return {**result, "status": "ambiguous_groups"}
        pressure = CandidatePressure.from_primary(response)
        if (pressure.relation != "eq" or pressure.total != pressure.returned
                or not 1 <= pressure.returned <= MAX_HITS):
            return {**result, "status": "primary_not_exhausted_or_bounded"}
        hits_raw = response["hits"]["hits"]
        seen_ids = set()
        index = hits_raw[0].get("_index")
        if type(index) is not str or not _INDEX.fullmatch(index) or ".." in index:
            return result
        for row in hits_raw:
            if (type(row) is not dict or row.get("_index") != index
                    or type(row.get("_id")) is not str or not 0 < len(row["_id"]) <= 256
                    or row["_id"] in seen_ids or type(row.get("_source")) is not dict):
                return {**result, "status": "source_scope_unverified"}
            seen_ids.add(row["_id"])
        with bind_arc_budget((budget, 1)):
            if not budget.reserve(1, ArcUnits(slices=1, hits=MAX_HITS,
                                             rows=MAX_ROWS, chars=MAX_CHARS)):
                return {**result, "status": "budget_unavailable"}
            hits, _ = parse_es_hits(hits_raw, query_for_snippet=query, config=EvidenceBuildConfig())
            if (len(hits) != len(hits_raw)
                    or any(h.source_hit_ordinal != i or len(h.citations) > MAX_ROWS_PER_HIT
                           for i, h in enumerate(hits))):
                return {**result, "status": "parser_scope_unverified"}
            texts = [c.text for h in hits for c in h.citations]
            if (not 1 <= len(texts) <= MAX_ROWS
                    or any(type(t) is not str or not 0 < len(t) <= MAX_ROW_CHARS for t in texts)
                    or sum(map(len, texts)) > MAX_CHARS):
                return {**result, "status": "parser_scope_unverified"}
            counts = StrictSliceCounts()
            strict = collect_snippets(hits, date_from=start, date_to=end,
                term_groups=groups, min_groups_required=None, arc_counts=counts)
            if strict:
                return {**result, "status": "strict_nonzero", "strict_count": len(strict)}
            if (counts.inspected != len(texts)
                    or counts.inspected != counts.canonical_eligible + counts.date_rejected + counts.other_rejected
                    or counts.canonical_eligible != counts.topic_rejected):
                return {**result, "status": "strict_accounting_unverified"}
            axes = [i for i in range(len(groups)) if i != anchor.axis_index]
            by_axis = {i: set() for i in axes}
            row_counts = dict.fromkeys(axes, 0)
            seen, documents = set(), set()
            candidates = []
            for h in hits:
                for c in h.citations:
                    e = build_evidence_snippet(h, c, date_from=start, date_to=end)
                    if e is None or not c.linked_complete or not e.structured_time_context or not e.matched_event_time_candidates or not e.event_ids:
                        continue
                    # Unlike the legacy recall path, a semantic repair
                    # proposal must have all linked intervals in-window.
                    # Do this before facet allocation and any model request.
                    if not linked_intervals_contained(e.event_time_candidates, start, end):
                        continue
                    if not alias_matches(anchor.literal, e.text):
                        continue
                    matched = {i for i, group in enumerate(groups)
                               if any(alias_matches(t, e.text) for t in group)}
                    if len(matched) != 2 or anchor.axis_index not in matched:
                        continue
                    facet = next(iter(matched - {anchor.axis_index}))
                    key = _identity(e)
                    if key in seen:
                        continue
                    seen.add(key)
                    # Distinct ES rows may represent the same article. Use
                    # canonical UUID for conservative document diversity.
                    documents.add(e.uuid)
                    by_axis[facet].add(e.uuid)
                    row_counts[facet] += 1
                    if prepared is not None:
                        candidates.append((facet, e, hits_raw[e.source_hit_ordinal]["_id"]))
            missing = sum(not by_axis[i] for i in axes)
            status = ("pool_eligible_for_future_review" if not missing and len(documents) >= 2
                      else "pool_insufficient")
            if status == "pool_eligible_for_future_review" and prepared is not None:
                prepared.extend(candidates)
            return {**result, "status": status, "strict_count": 0,
                    "parsed_rows": counts.inspected, "canonical_eligible": counts.canonical_eligible,
                    "candidate_rows": sum(row_counts.values()), "candidate_documents": len(documents),
                    "missing_facets": missing,
                    "facets": [{"group_ordinal": i + 1, "rows": row_counts[i],
                                "documents": len(by_axis[i])} for i in axes]}
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return result
    finally:
        budget.seal()
