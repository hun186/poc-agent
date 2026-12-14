"""Read-only next-search advice for a trusted request coordinator.

Consumes a completed ordinary joint-review count proxy and the existing
deep request admission budget. The coordinator must independently bind
the observation to the exact current request, facet mapping and completed
round. A count receipt is not a replay-proof authorization or a coverage
verdict. No planner, ES, LLM, budget reservation or production route here.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

from agent.es.arc_request_budget import OPTIONAL_MODEL_MIN_REMAINING_SECONDS
from agent.es.evidence_core.arc_ordinary_joint_facet import (
    OrdinaryFacetGain, OrdinaryJointGainObservation,
)
from agent.es.evidence_core.arc_ordinary_facet_label_producer import (
    MAX_PROMPT_BYTES, MAX_RESPONSE_BYTES,
)
from agent.es.evidence_core.arc_relax_shadow import MAX_ADD, MAX_ROWS
from .request_budget import RequestAdmissionBudget

_GAPS = frozenset(("insufficient", "no_verified_support"))


@dataclass(frozen=True)
class OrdinaryGainAdvice:
    reason: str
    # Local validated mapping only; never use as authorization or DSL.
    target_axes: tuple[int, ...] = ()
    uncertain_axes: tuple[int, ...] = ()


def _count(value, low, high):
    return type(value) is int and low <= value <= high


def _status_valid(status, texts, sources, observation):
    if type(status) is not str:
        return False
    sufficient = (texts >= observation.min_evidence
                  and sources >= observation.min_sources)
    if sufficient:
        return status == "sufficient"
    if status == "unknown":
        return True
    return status == ("insufficient" if texts else "no_verified_support")


def _valid_observation(o):
    if (type(o) is not OrdinaryJointGainObservation
            or not _count(o.baseline_rows, 1, MAX_ROWS)
            or not _count(o.candidate_rows, 1, MAX_ADD)
            or o.baseline_rows + o.candidate_rows > MAX_ROWS
            or not _count(o.added_rows, 0, o.candidate_rows)
            or not _count(o.reserved_model_calls, 1, 1)
            or not _count(o.prompt_bytes, 1, MAX_PROMPT_BYTES)
            or not _count(o.response_bytes, 1, MAX_RESPONSE_BYTES)
            or type(o.callback_elapsed_seconds) not in (int, float)
            or not math.isfinite(o.callback_elapsed_seconds)
            or not 0 <= o.callback_elapsed_seconds <= 86400
            or not _count(o.min_evidence, 1, 20)
            or not _count(o.min_sources, 1, 10)
            or type(o.axes) is not tuple or not 1 <= len(o.axes) <= 7
            or any(not _count(a, 0, 15) for a in o.axes)
            or len(set(o.axes)) != len(o.axes)
            or type(o.facets) is not tuple or len(o.facets) != len(o.axes)):
        return False
    total_delta = 0
    for f in o.facets:
        if (type(f) is not OrdinaryFacetGain
                or not _count(f.before_texts, 0, o.baseline_rows)
                or not _count(f.before_sources, 0, o.baseline_rows)
                or not _count(f.after_texts, f.before_texts, o.baseline_rows + o.added_rows)
                or not _count(f.after_sources, f.before_sources, o.baseline_rows + o.added_rows)
                or bool(f.before_texts) != bool(f.before_sources)
                or bool(f.after_texts) != bool(f.after_sources)
                or not _status_valid(f.before_status, f.before_texts, f.before_sources, o)
                or not _status_valid(f.after_status, f.after_texts, f.after_sources, o)):
            return False
        delta = f.after_texts - f.before_texts
        source_delta = f.after_sources - f.before_sources
        if (source_delta > delta or delta > o.added_rows
                or (delta and (f.before_status not in _GAPS
                               or f.after_status not in ("insufficient", "sufficient")))
                or (not delta and f.before_status != f.after_status)):
            return False
        total_delta += delta
    # Each appended novel row is credited to exactly one assigned facet.
    return total_delta == o.added_rows


def advise_ordinary_next_search(observation, *, budget, completed_rounds):
    """Recommend an approach; do not start, reserve or stop a real report.

    A single bounded preselection with no gain suggests changing approach,
    never that the corpus is exhausted. Unknown facets remain separate.
    Observed callback time is only a conservative admission margin, not an
    ETA or a prediction of actual next-round cost. The real coordinator must
    still check its own ES/planner/semantic admissions and grants.
    """
    if observation is None:
        return OrdinaryGainAdvice("unobserved")
    try:
        if not _valid_observation(observation):
            return OrdinaryGainAdvice("invalid_observation")
        gaps = tuple(a for a, f in zip(observation.axes, observation.facets)
                     if f.after_status in _GAPS)
        unknown = tuple(a for a, f in zip(observation.axes, observation.facets)
                        if f.after_status == "unknown")
        if not gaps:
            return OrdinaryGainAdvice(
                "review_uncertain" if unknown else "reviewed_facets_at_floor",
                uncertain_axes=unknown)
        if (type(budget) is not RequestAdmissionBudget
                or type(completed_rounds) is not int or completed_rounds < 1
                or not budget.next_strategy_available(completed_rounds)
                or not budget.optional_model_window_open()):
            return OrdinaryGainAdvice("defer_budget_or_round", uncertain_axes=unknown)
        snapshot = budget.snapshot()
        remaining = snapshot.remaining_seconds - snapshot.generation_reserve_seconds
        margin = max(OPTIONAL_MODEL_MIN_REMAINING_SECONDS,
                     math.ceil(observation.callback_elapsed_seconds))
        if remaining < margin:
            return OrdinaryGainAdvice("defer_time_margin", uncertain_axes=unknown)
        if not budget.next_strategy_available(completed_rounds):
            return OrdinaryGainAdvice("defer_budget_or_round", uncertain_axes=unknown)
        # Preserve the trusted mapping; prioritize still-missing facets
        # with observed progress over those without progress, without
        # dropping the latter or modifying the original task constraints.
        gains = {a for a, f in zip(observation.axes, observation.facets)
                 if f.after_texts > f.before_texts or f.after_sources > f.before_sources}
        ordered = tuple(a for a in gaps if a in gains) + tuple(a for a in gaps if a not in gains)
        return OrdinaryGainAdvice(
            "consider_targeted_search" if any(a in gains for a in gaps)
            else "consider_changed_approach", ordered, unknown)
    except (TypeError, ValueError, OverflowError, AttributeError):
        return OrdinaryGainAdvice("invalid_observation")
