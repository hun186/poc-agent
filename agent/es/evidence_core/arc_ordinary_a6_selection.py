"""Private ordinary A6 same-round append-only selection core.

No live caller or transport is wired here. A trusted future caller must
attest canonical parser input, exact final retained sources, authenticated
owner, concrete index and endpoint/model/egress policy independently.
Shadow flags alone are not authority. Zero-strict legacy fallback is kept.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import time

from agent.es.arc_request_budget import ArcUnits, current_arc_budget
from .arc_relax_shadow import MAX_ADD, MAX_ROWS, TARGET_STRICT, _identity, prepare_low_volume_pilot
from .arc_ordinary_facet_deficit import evaluate_ordinary_facets
from .cross_language_alias import alias_matches
from .models import EvidenceSnippet, HitDoc
from .question_anchor import derive_explicit_question_anchor


@dataclass(frozen=True, repr=False)
class OrdinaryA6Passage:
    ordinal: int
    source_id: str = field(repr=False)
    text: str = field(repr=False)
    event_ids: tuple[str, ...] = field(repr=False)
    facet_axis: int


@dataclass(frozen=True, repr=False)
class OrdinaryA6Batch:
    index: str = field(repr=False)
    question: str = field(repr=False)
    groups: tuple[frozenset[str], ...] = field(repr=False)
    date_from: str = field(repr=False)
    date_to: str = field(repr=False)
    entity_axis: int
    passages: tuple[OrdinaryA6Passage, ...] = field(repr=False)


def select_same_round_a6(*, hits, baseline, groups, counts, pressure,
                         question, date_from, date_to, index, source_ids,
                         deadline, authorize, assess, missing_facet_axes=None,
                         facet_assessment=None):
    """Return baseline unchanged or append only independently approved rows.

    baseline must be the trusted caller's actual retained strict selection.
    Optional missing_facet_axes is a trusted caller's independently established
    deficit tuple for this exact baseline and group mapping; never infer it
    from strict keyword co-occurrence. None preserves the low-volume path unless facet_assessment is supplied.
    A typed assessment binds complete independent labels to the exact baseline;
    it is private, not a grant or an additional model call.
    Never replace zero-strict fallback, change hit retention or promote
    another source: this first core only adds to already retained sources.
    authorize(batch) must independently bind actual source/owner/model/
    endpoint/egress and revocation policy; assess(batch) is a trusted single
    bounded batch callback returning ((ordinal, entity_bool, facet_bool),...).
    The caller must enforce transport timeout and no retries. This core
    reserves one nonrefundable model call, not a measurement or a grant.
    """
    scope = current_arc_budget()
    if (type(baseline) is not list or not 1 <= len(baseline) <= MAX_ROWS
            or (missing_facet_axes is not None and facet_assessment is not None)
            or (missing_facet_axes is None and facet_assessment is None
                and len(baseline) >= TARGET_STRICT)
            or any(type(e) is not EvidenceSnippet or e.match_policy != "strict"
                   for e in baseline)
            or type(hits) is not list or not hits
            or any(type(h) is not HitDoc for h in hits)
            or type(source_ids) is not tuple or len(source_ids) != len(hits)
            or any(type(s) is not str or not 0 < len(s) <= 512 for s in source_ids)
            or len(set(source_ids)) != len(source_ids)
            or any(h.source_hit_ordinal != i for i, h in enumerate(hits))
            or type(index) is not str or not index or scope is None
            or type(deadline) not in (int, float)
            or not callable(authorize) or not callable(assess)):
        return baseline

    budget, round_ordinal = scope

    def live(*, admission):
        return (current_arc_budget() == scope and math.isfinite(deadline)
                and deadline - time.monotonic() >= (25 if admission else 0.001)
                and budget.model_window_open(admission=admission))

    try:
        if not live(admission=True):
            return baseline
        anchor = derive_explicit_question_anchor(question, groups)
        if anchor is None:
            return baseline
        if facet_assessment is not None:
            evaluated = evaluate_ordinary_facets(
                facet_assessment, baseline=baseline, groups=groups, question=question,
                date_from=date_from, date_to=date_to, index=index, source_ids=source_ids)
            if evaluated is None:
                return baseline
            missing_facet_axes = tuple(axis for axis, status in evaluated
                                       if status in ("insufficient", "no_verified_support"))
            if not missing_facet_axes:
                return baseline
        retained = {e.source_hit_ordinal for e in baseline}
        if any(type(i) is not int or not 0 <= i < len(hits) for i in retained):
            return baseline
        _, identities, candidates, status = prepare_low_volume_pilot(
            hits, baseline, groups, counts=counts, pressure=pressure,
            original_question=question, date_from=date_from, date_to=date_to,
            allowed_years=None, _retained_source_ordinals=frozenset(retained),
            _ordinary_gap_axes=missing_facet_axes,
        )
        if (status != "pilot_candidate_prepared" or not 1 <= len(candidates) <= MAX_ADD
                or list(map(_identity, candidates)) != identities):
            return baseline
        staged = []
        passages = []
        for row in candidates:
            if row.source_hit_ordinal not in retained:
                return baseline
            axes = {i for i, group in enumerate(groups)
                    if any(alias_matches(term, row.text) for term in group)}
            if len(axes) != 2 or anchor.axis_index not in axes:
                return baseline
            passages.append(OrdinaryA6Passage(
                len(passages) + 1, source_ids[row.source_hit_ordinal], row.text,
                tuple(row.event_ids), next(iter(axes - {anchor.axis_index}))))
            staged.append(row)
        if not staged:
            return baseline
        batch = OrdinaryA6Batch(index, question, tuple(frozenset(g) for g in groups),
                                date_from, date_to, anchor.axis_index, tuple(passages))
        if (not live(admission=True) or authorize(batch) is not True
                or not live(admission=True)
                or not budget.reserve(round_ordinal, ArcUnits(llm_calls=1))
                or not live(admission=True)):
            return baseline
        verdicts = assess(batch)
        if (not live(admission=False) or authorize(batch) is not True
                or not live(admission=False)
                or type(verdicts) is not tuple or len(verdicts) != len(staged)):
            return baseline
        approved = set()
        seen = set()
        for verdict in verdicts:
            if type(verdict) is not tuple or len(verdict) != 3:
                return baseline
            ordinal, entity, facet = verdict
            if (type(ordinal) is not int or not 1 <= ordinal <= len(staged)
                    or ordinal in seen or type(entity) is not bool or type(facet) is not bool):
                return baseline
            seen.add(ordinal)
            if entity and facet:
                approved.add(ordinal)
        if not approved:
            return baseline
        return baseline + [row for i, row in enumerate(staged, 1) if i in approved]
    except Exception:
        # Optional selection failure must not erase original evidence or
        # leak private callback/fixture details.
        return baseline
