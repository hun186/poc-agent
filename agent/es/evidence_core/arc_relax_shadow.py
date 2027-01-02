"""A6 first-primary-slice low volume diagnostics; no actual relaxation.

Counts are from the existing strict parser pass, not corpus completeness.
Counterfactuals only consider already parsed, canonically eligible passages.
No model, ES calls, source refill, or modification of Evidence.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
import json
import logging

from ..arc_request_budget import ArcUnits, current_arc_budget
from ..event_time import linked_intervals_contained
from .arc_tighten_shadow import CandidatePressure
from .cross_language_alias import alias_matches, _collision_key
from .question_anchor import derive_explicit_question_anchor
from .snippet import build_evidence_snippet
from .models import EvidenceSnippet
from .trace import trace_correlation

_LOG = logging.getLogger("sraf.arc.relax_shadow")
TARGET_STRICT = 3
MAX_ADD = 2
MAX_FACET_ADD = 8
MAX_HITS = 128
MAX_ROWS = 128
MAX_ROWS_PER_HIT = 8
MAX_CHARS = 131072
MAX_ROW_CHARS = 4096
_DATE_REASONS = frozenset({"date_unmatched", "date_unknown", "date_before",
                           "date_after", "year_unmatched"})


@dataclass(frozen=True)
class FacetRelaxTarget:
    axis: int
    target_index: int
    evidence_gap: int
    source_gap: int
    preferred_ordinals: frozenset[int]

    def __post_init__(self):
        if (type(self.axis) is not int or not 0 <= self.axis < 16
                or type(self.target_index) is not int or not 0 <= self.target_index < 8
                or type(self.evidence_gap) is not int or not 0 <= self.evidence_gap <= 20
                or type(self.source_gap) is not int or not 0 <= self.source_gap <= 10
                or not (self.evidence_gap or self.source_gap)
                or type(self.preferred_ordinals) is not frozenset
                or len(self.preferred_ordinals) > 1000
                or any(type(i) is not int or not 0 <= i < 1000
                       for i in self.preferred_ordinals)):
            raise ValueError("invalid_facet_relax_target")


@dataclass(frozen=True)
class FacetRelaxPlan:
    """Private frozen prior-round deficit allocation, not a semantic verdict."""
    targets: tuple[FacetRelaxTarget, ...]
    row_capacity: int
    # Derived from the same previous attested evaluator, not the model.
    prior_entity_supported: bool = False
    initial_zero_only: bool = False

    def __post_init__(self):
        if (type(self.targets) is not tuple or not 1 <= len(self.targets) <= 7
                or any(type(t) is not FacetRelaxTarget for t in self.targets)
                or len({t.axis for t in self.targets}) != len(self.targets)
                or len({t.target_index for t in self.targets}) != len(self.targets)
                or type(self.row_capacity) is not int or not 1 <= self.row_capacity <= 2048
                or type(self.prior_entity_supported) is not bool
                or type(self.initial_zero_only) is not bool
                or (self.initial_zero_only and self.prior_entity_supported)):
            raise ValueError("invalid_facet_relax_plan")


def _select_facet_rows(candidates, plan, strict_count):
    """Round-robin facets, prefer new distinct sources for each actual gap."""
    cap = min(MAX_FACET_ADD, max(0, plan.row_capacity - strict_count))
    queues = {t.axis: [row for axis, row in candidates if axis == t.axis]
              for t in plan.targets}
    used = {t.axis: set() for t in plan.targets}
    counts = {t.axis: 0 for t in plan.targets}
    result = []
    while len(result) < cap:
        progress = False
        for t in plan.targets:
            if len(result) >= cap:
                break
            axis = t.axis
            queue = queues[axis]
            if counts[axis] >= max(t.evidence_gap, t.source_gap) or not queue:
                continue
            new = next((i for i, row in enumerate(queue)
                        if row.source_hit_ordinal in t.preferred_ordinals
                        and row.source_hit_ordinal not in used[axis]), None)
            # A previously supported source or repeated new source cannot
            # repair a source-only deficit. It may repair an evidence gap.
            if new is None and counts[axis] >= t.evidence_gap:
                continue
            row = queue.pop(0 if new is None else new)
            used[axis].add(row.source_hit_ordinal)
            counts[axis] += 1
            result.append(row)
            progress = True
        if not progress:
            break
    # Retain alternatives in the SAME bounded canonical pool. A failed
    # semantic proposal does not prove that its facet has no other useful
    # passages. Extra pool rows do NOT increase the paid-check allowance.
    # Keep source-only gaps restricted to previously unsupported sources.
    while len(result) < cap:
        progress = False
        for t in plan.targets:
            if len(result) >= cap:
                break
            queue = queues[t.axis]
            new = next((i for i, row in enumerate(queue)
                        if row.source_hit_ordinal in t.preferred_ordinals
                        and row.source_hit_ordinal not in used[t.axis]), None)
            if new is None:
                new = next((i for i, row in enumerate(queue)
                            if row.source_hit_ordinal in t.preferred_ordinals), None)
            if new is None and (not t.evidence_gap or not queue):
                continue
            row = queue.pop(0 if new is None else new)
            used[t.axis].add(row.source_hit_ordinal)
            result.append(row)
            progress = True
        if not progress:
            break
    return tuple(result)


@dataclass
class StrictSliceCounts:
    inspected: int = 0
    canonical_eligible: int = 0
    date_rejected: int = 0
    other_rejected: int = 0
    topic_rejected: int = 0

    def reject(self, reason):
        if reason in _DATE_REASONS:
            self.date_rejected += 1
        else:
            self.other_rejected += 1


def _identity(e):
    return (e.source_hit_ordinal, e.block_index, e.text, tuple(e.event_ids))


def observe_low_volume(hits, strict, groups, *, counts, pressure,
                       original_question, date_from, date_to, allowed_years):
    return _compare_low_volume(
        hits, strict, groups, counts=counts, pressure=pressure,
        original_question=original_question, date_from=date_from,
        date_to=date_to, allowed_years=allowed_years,
    )


def _compare_low_volume(hits, strict, groups, *, counts, pressure,
                        original_question, date_from, date_to, allowed_years,
                        _offline_candidates=None, _private_candidate_rows=None,
                        _facet_plan=None, _retained_source_ordinals=None):
    # The public observer remains aggregate-only. Offline replay may collect
    # the first hypothetical cap of distinct eligible identities in scan
    # order; this is a declared counterfactual, not production selection.
    result = {
        "schema": "sraf_arc_relax_shadow_v1",
        "scope": "first_primary_strict_parser_slice",
        "status": "unavailable",
    }
    if type(counts) is not StrictSliceCounts or type(pressure) is not CandidatePressure:
        return result
    if (counts.inspected != counts.canonical_eligible + counts.date_rejected + counts.other_rejected
            or counts.canonical_eligible != len(strict) + counts.topic_rejected):
        return result
    result.update(primary_returned=pressure.returned,
                  candidate_total_relation=pressure.relation,
                  candidate_total=pressure.total,
                  parsed_citations=counts.inspected,
                  canonical_eligible=counts.canonical_eligible,
                  date_rejected=counts.date_rejected,
                  other_rejected=counts.other_rejected,
                  topic_rejected=counts.topic_rejected,
                  strict_count=len(strict))
    dynamic = type(_facet_plan) is FacetRelaxPlan
    if not dynamic and len(strict) >= TARGET_STRICT:
        result["status"] = "strict_not_low"
        return result
    if pressure.returned == 0:
        result["status"] = ("primary_exact_zero" if pressure.relation == "eq"
                            and pressure.total == 0 else "primary_empty_unconfirmed")
        return result
    if not counts.inspected:
        result["status"] = "no_parsed_citations"
        return result
    if not counts.canonical_eligible:
        result["status"] = ("all_parsed_date_rejected" if counts.date_rejected == counts.inspected
                            else "no_canonical_eligible")
        return result
    if not counts.topic_rejected:
        result["status"] = "few_eligible_no_topic_rejections"
        return result
    result["status"] = "topic_rejection_observed"
    # Only the 3->2 case; never turn a two-group query into one group.
    if (type(groups) is not list or not 3 <= len(groups) <= 16
            or any(type(g) is not set or not g for g in groups)
            or sum(map(len, groups)) > 64
            or any(type(t) is not str or not 0 < len(t) <= 160 for g in groups for t in g)):
        result["status"] = "unsupported_groups"
        return result
    anchor = derive_explicit_question_anchor(original_question, groups)
    if anchor is None:
        result["status"] = "no_trusted_anchor"
        return result
    if dynamic and any(t.axis == anchor.axis_index or t.axis >= len(groups)
                       for t in _facet_plan.targets):
        result["status"] = "invalid_facet_plan"
        return result
    # A normalized term shared by multiple axes is not independent evidence.
    owners = {}
    for i, group in enumerate(groups):
        for t in group:
            key = _collision_key(t)
            if not key or (key in owners and owners[key] != i):
                result["status"] = "ambiguous_groups"
                return result
            owners[key] = i
    scope = current_arc_budget()
    if scope is None:
        result["status"] = "missing_shared_budget"
        return result
    budget, ordinal = scope
    if not budget.reserve(ordinal, ArcUnits(slices=1, hits=MAX_HITS, rows=MAX_ROWS, chars=MAX_CHARS)):
        result["status"] = "shared_budget_exhausted"
        return result

    inspected = chars = eligible = 0
    limited = len(hits) > MAX_HITS
    strict_ids = {_identity(e) for e in strict}
    seen = set(strict_ids)
    source_hits = set()
    proposed = 0
    facet_candidates = []
    allowed_axes = {t.axis for t in _facet_plan.targets} if dynamic else set()
    for hit in hits[:MAX_HITS]:
        if inspected >= MAX_ROWS or chars >= MAX_CHARS:
            limited = True
            break
        if len(hit.citations) > MAX_ROWS_PER_HIT:
            limited = True
        for citation in hit.citations[:MAX_ROWS_PER_HIT]:
            if inspected >= MAX_ROWS or chars >= MAX_CHARS:
                limited = True
                break
            inspected += 1
            text = citation.text
            if (type(text) is not str or not 0 < len(text) <= MAX_ROW_CHARS
                    or chars + len(text) > MAX_CHARS):
                limited = True
                continue
            chars += len(text)
            if not alias_matches(anchor.literal, text):
                continue
            matched = {i for i, g in enumerate(groups) if any(alias_matches(t, text) for t in g)}
            if len(matched) != 2 or anchor.axis_index not in matched:
                continue
            facet_axis = next(iter(matched - {anchor.axis_index}))
            if dynamic and facet_axis not in allowed_axes:
                continue
            e = build_evidence_snippet(hit, citation, date_from=date_from,
                                       date_to=date_to, allowed_years=allowed_years)
            if e is None:
                continue
            eligible += 1
            # Ordinary append-only scope restricts proposals before spending
            # the selection cap, while still accounting for the full scan.
            if (_retained_source_ordinals is not None
                    and e.source_hit_ordinal not in _retained_source_ordinals):
                continue
            # Only the private ordinary append-only route tightens temporal
            # admission. Keep the public shadow/deep and legacy recall paths.
            # Exclude ambiguous intervals before spending the addition cap.
            if _retained_source_ordinals is not None and (
                    not citation.linked_complete
                    or not e.structured_time_context or not e.event_ids
                    or not linked_intervals_contained(
                        e.event_time_candidates, date_from, date_to)):
                continue
            key = _identity(e)
            if key in seen:
                continue
            seen.add(key)
            proposed += 1
            if dynamic and e.structured_time_context is True and e.matched_event_time_candidates and e.event_ids:
                facet_candidates.append((facet_axis, replace(
                    e, match_policy="adaptive_two_axis", match_scope="text",
                    group_hits=2, weak_evidence=True,
                    synonym_hits=sorted({t for i in matched for t in groups[i]
                                         if alias_matches(t, text)}))))
            if (not dynamic and type(_offline_candidates) is list
                    and len(_offline_candidates) < min(MAX_ADD, TARGET_STRICT - len(strict))):
                _offline_candidates.append(key)
            if (not dynamic and type(_private_candidate_rows) is list
                    and len(_private_candidate_rows) < min(MAX_ADD, TARGET_STRICT - len(strict))):
                _private_candidate_rows.append(replace(
                    e, match_policy="adaptive_two_axis", match_scope="text",
                    group_hits=2, weak_evidence=True,
                    synonym_hits=sorted({t for i in matched for t in groups[i]
                                         if alias_matches(t, text)})))
            source_hits.add(e.source_hit_ordinal)
    if dynamic:
        selected = _select_facet_rows(facet_candidates, _facet_plan, len(strict))
        _offline_candidates.extend(_identity(e) for e in selected)
        _private_candidate_rows.extend(selected)
        cap = len(selected)
    else:
        cap = min(proposed, MAX_ADD, TARGET_STRICT - len(strict))
    result.update(status="observed_relaxation", inspected_rows=inspected,
                  text_chars=chars, sample_limited=limited,
                  eligible_direct_two_axis=eligible, new_candidate_rows=proposed,
                  candidate_source_hits=len(source_hits),
                  hypothetical_add_cap=cap)
    return result


def prepare_low_volume_pilot(hits, strict, groups, *, counts, pressure,
                             original_question, date_from, date_to, allowed_years,
                             _complete_pit_batch: bool = False, _facet_plan=None,
                             _retained_source_ordinals=None, _ordinary_gap_axes=None,
                             _ordinary_probe_axes=None,
                             _ordinary_complete_pit_batch: bool = False):
    """Private candidate preparation, not authorization or a live selection.

    Return the existing counterfactual counts and identities plus a narrower
    candidate tuple suitable for pilot evaluation. Only a private deep
    facet plan with prior attested entity support, or an initial zero-only
    plan with complete aspect mapping and independent candidate sources,
    can replace the legacy zero fallback in a complete PIT batch.
    Ordinary/offline zero behavior is unchanged. Linked event dates remain mandatory.
    The separate ordinary PIT staging option requires an externally verified
    complete returned batch, unknown corpus total, a nonempty strict baseline
    and speculative probe axes. It does not accept a deep plan or attest the PIT,
    and its candidates are not admitted Evidence. No runtime caller yet.
    Reject inconsistent proposals rather than change the candidate order.
    No caller may treat this as rollout permission.
    """
    identities, rows = [], []
    if type(_ordinary_complete_pit_batch) is not bool:
        raise ValueError("invalid_ordinary_pit_scope")
    if _ordinary_complete_pit_batch and (
            _complete_pit_batch is not False or _facet_plan is not None
            or _retained_source_ordinals is None or not strict
            or _ordinary_probe_axes is None or _ordinary_gap_axes is not None
            or type(pressure) is not CandidatePressure
            or pressure.relation != "unknown" or pressure.total is not None
            or type(pressure.returned) is not int
            or not 1 <= pressure.returned == len(hits) <= MAX_HITS):
        raise ValueError("invalid_ordinary_pit_scope")
    if _retained_source_ordinals is not None and (
            _complete_pit_batch is not False or _facet_plan is not None
            or type(_retained_source_ordinals) is not frozenset
            or not _retained_source_ordinals
            or any(type(i) is not int or not 0 <= i < len(hits)
                   for i in _retained_source_ordinals)
            or _retained_source_ordinals != frozenset(e.source_hit_ordinal for e in strict)):
        raise ValueError("invalid_retained_source_scope")
    if _ordinary_probe_axes is not None:
        # Private joint-review staging only: hypotheses, NOT semantic gaps.
        # No row may be admitted until the joint review verifies the deficit.
        if _ordinary_gap_axes is not None:
            raise ValueError("ambiguous_ordinary_axes")
        _ordinary_gap_axes = _ordinary_probe_axes
    if _ordinary_gap_axes is not None:
        # Explicit trusted semantic deficits, or private staging hypotheses, not lexical
        # counts or a model-generated permission. Never share deep authority.
        if (_retained_source_ordinals is None or _facet_plan is not None
                or not 1 <= len(strict) <= MAX_ROWS
                or type(_ordinary_gap_axes) is not tuple
                or not 1 <= len(_ordinary_gap_axes) <= 7
                or any(type(i) is not int or not 0 <= i < len(groups)
                       for i in _ordinary_gap_axes)
                or len(set(_ordinary_gap_axes)) != len(_ordinary_gap_axes)):
            raise ValueError("invalid_ordinary_gap_axes")
    if _facet_plan is not None and (_complete_pit_batch is not True
                                    or type(_facet_plan) is not FacetRelaxPlan):
        raise ValueError("invalid_deep_facet_relax_plan")
    if type(_facet_plan) is FacetRelaxPlan and _facet_plan.initial_zero_only and strict:
        # Preserve the existing first-round nonzero low-count pilot.
        _facet_plan = None
    initial_zero = (type(_facet_plan) is FacetRelaxPlan and _facet_plan.initial_zero_only)
    zero_takeover = (not strict and _complete_pit_batch is True
                     and type(_facet_plan) is FacetRelaxPlan
                     and (_facet_plan.prior_entity_supported or initial_zero))
    if not strict and _facet_plan is not None and not zero_takeover:
        return {"schema": "sraf_arc_relax_shadow_v1", "status": "legacy_zero_baseline"}, [], (), "legacy_zero_or_non_low_baseline"
    if _ordinary_gap_axes is not None:
        # Reuse the existing round-robin allocator, but keep the ordinary
        # transport's two-row cap, even with a large strict baseline.
        _facet_plan = FacetRelaxPlan(
            tuple(FacetRelaxTarget(i, n, 1, 0, frozenset())
                  for n, i in enumerate(_ordinary_gap_axes)),
            len(strict) + MAX_ADD,
        )
    observation = _compare_low_volume(
        hits, strict, groups, counts=counts, pressure=pressure,
        original_question=original_question, date_from=date_from,
        date_to=date_to, allowed_years=allowed_years,
        _offline_candidates=identities, _private_candidate_rows=rows,
        _facet_plan=_facet_plan, _retained_source_ordinals=_retained_source_ordinals)
    if _ordinary_complete_pit_batch:
        observation["scope"] = "ordinary_complete_pit_slice_not_corpus_total"
    if observation["status"] != "observed_relaxation":
        return observation, identities, (), "no_observation"
    if (not strict and not zero_takeover) or (_facet_plan is None and len(strict) >= TARGET_STRICT):
        return observation, identities, (), "legacy_zero_or_non_low_baseline"
    # A trusted complete PIT page chain proves the returned batch, not an
    # exact ES corpus total. Keep that scope separate from ordinary replay.
    exhausted = (
        pressure.relation == "unknown" and pressure.total is None
        if _complete_pit_batch is True or _ordinary_complete_pit_batch else
        pressure.relation == "eq" and type(pressure.total) is int
        and pressure.total == pressure.returned
    )
    if (not exhausted or pressure.returned != len(hits)
            or observation["sample_limited"] is not False):
        return observation, identities, (), "primary_or_scan_not_exhausted"
    try:
        date_valid = (type(date_from) is str and type(date_to) is str
                      and date.fromisoformat(date_from).isoformat() == date_from
                      and date.fromisoformat(date_to).isoformat() == date_to
                      and date_from <= date_to and allowed_years is None)
    except ValueError:
        date_valid = False
    if not date_valid:
        return observation, identities, (), "unsupported_date_scope"
    anchor = derive_explicit_question_anchor(original_question, groups)
    def linked(e):
        return (type(e) is EvidenceSnippet and e.structured_time_context is True
                and bool(e.matched_event_time_candidates) and bool(e.event_ids))
    if (anchor is None or (not zero_takeover and not any(
            linked(e) and e.match_policy == "strict"
            and (_retained_source_ordinals is None
                 or linked_intervals_contained(
                     e.event_time_candidates, date_from, date_to))
            and e.weak_evidence is False and e.match_scope in ("text", "mixed")
            and alias_matches(anchor.literal, e.text) for e in strict))):
        return observation, identities, (), "no_strict_linked_subject"
    if not rows:
        return observation, identities, (), "no_additions"
    if initial_zero:
        # Before any semantic history exists, require a candidate for every
        # mapped aspect and at least two independent ES source identities.
        # These are eligibility checks, never semantic sufficiency.
        covered_axes = {t.axis for t in _facet_plan.targets for row in rows
                        if any(alias_matches(term, row.text) for term in groups[t.axis])}
        if (len({row.source_hit_ordinal for row in rows}) < 2
                or covered_axes != {t.axis for t in _facet_plan.targets}):
            return observation, identities, (), "initial_zero_pool_insufficient"
    if (len(rows) != observation["hypothetical_add_cap"]
            or [_identity(e) for e in rows] != identities
            or any(not linked(e) for e in rows)):
        return observation, identities, (), "candidate_linkage_or_identity_unverified"
    return observation, identities, tuple(rows), (
        "zero_strict_pilot_candidate_prepared" if zero_takeover else "pilot_candidate_prepared")


def log_low_volume(result, *, trace=None):
    correlation = trace.sibling_correlation() if trace is not None else trace_correlation()
    record = {**result, **correlation}
    _LOG.warning("SRAF_ARC_RELAX_SHADOW=%s",
                 json.dumps(record, sort_keys=True, separators=(",", ":")))
