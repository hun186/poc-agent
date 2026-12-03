"""Private frozen zero-strict semantic experiment, not a live takeover.

The trusted offline caller owns both an independent exact batch/destination
authorization and the bounded assessment implementation. No default network
transport, public caller, implicit A6/A8 grant, or provider usage inference.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import math
import time

from agent.external_capabilities import requirement_acceptance_active
from ..arc_request_budget import (
    ArcRequestBudget, ArcUnits, bind_arc_budget, current_arc_budget,
)
from .arc_ordinary_a6_selection import OrdinaryA6Passage
from .arc_ordinary_zero_review import _prepare, _evaluate_prepared
from .builder import serialize_evidence_snippet
from .cross_language_alias import alias_matches


@dataclass(frozen=True, repr=False)
class FrozenZeroBatch:
    fixture_digest: str = field(repr=False)
    index: str = field(repr=False)
    question: str = field(repr=False)
    groups: tuple[frozenset[str], ...] = field(repr=False)
    date_from: str = field(repr=False)
    date_to: str = field(repr=False)
    entity_axis: int
    passages: tuple[OrdinaryA6Passage, ...] = field(repr=False)


def run_zero_review(case, *, authorize, assess, deadline):
    """Return a private offline result or None for an invalid experiment.

    authorize(task, batch) must independently bind the exact task, source,
    caller, model and actual destination and check revocation. assess(batch)
    returns one complete tuple of (ordinal, entity_bool, facet_bool). Caller
    owns actual timeout and no-retry transport; the deadline is cooperative.
    A completed negative coverage result is valid, but yields no candidate
    evidence. Never publish or replace a live fallback from this result.
    """
    if (current_arc_budget() is not None or requirement_acceptance_active()
            or not callable(authorize) or not callable(assess)
            or type(deadline) not in (int, float)):
        return None
    budget = None
    try:
        if not math.isfinite(deadline) or deadline - time.monotonic() < 25:
            return None
        staged = []
        packet = _prepare(case, staged=staged)
        if packet is None or len(staged) != len(packet["rows"]):
            return None
        groups = tuple(frozenset(g) for g in packet["groups"])
        entity_axes = set(range(len(groups))) - {i - 1 for i in packet["required_facets"]}
        if len(entity_axes) != 1:
            return None
        entity_axis = next(iter(entity_axes))
        batch = FrozenZeroBatch(
            packet["input_digest"], packet["index"], packet["question"],
            groups, packet["date_from"], packet["date_to"], entity_axis,
            tuple(OrdinaryA6Passage(row["ordinal"], row["source_id"], row["text"],
                                   tuple(row["event_ids"]), row["group_ordinal"] - 1)
                  for row in packet["rows"]))
        budget = ArcRequestBudget(model_deadline_monotonic=deadline)
        scope = (budget, 1)

        def live(admission):
            return (current_arc_budget() == scope and not requirement_acceptance_active()
                    and deadline - time.monotonic() >= (25 if admission else 0.001)
                    and budget.model_window_open(admission=admission))

        def granted():
            return authorize(task="offline_zero_strict_dual_verdict", batch=batch) is True

        with bind_arc_budget(scope):
            if (not live(True) or not granted() or not live(True)
                    or not budget.reserve(1, ArcUnits(llm_calls=1)) or not live(True)):
                return None
            verdicts = assess(batch)
            if (not live(False) or not granted() or not live(False)
                    or type(verdicts) is not tuple or len(verdicts) != len(staged)):
                return None
            labels = {}
            for verdict in verdicts:
                if type(verdict) is not tuple or len(verdict) != 3:
                    return None
                ordinal, entity, facet = verdict
                if (type(ordinal) is not int or not 1 <= ordinal <= len(staged)
                        or ordinal in labels or type(entity) is not bool or type(facet) is not bool):
                    return None
                labels[ordinal] = (entity, facet)
            labeled = {**packet, "rows": [
                {**row, "entity": labels[row["ordinal"]][0],
                 "facet": labels[row["ordinal"]][1]} for row in packet["rows"]]}
            review = _evaluate_prepared(packet, labeled)
            if review is None:
                return None
            evidence = []
            if review["status"] == "coverage_sufficient":
                for i, (axis, row, _) in enumerate(staged, 1):
                    if not all(labels[i]):
                        continue
                    terms = sorted({t for j in (entity_axis, axis) for t in groups[j]
                                    if alias_matches(t, row.text)})
                    evidence.append(serialize_evidence_snippet(replace(
                        row, match_policy="adaptive_two_axis", match_scope="text",
                        group_hits=2, weak_evidence=True, synonym_hits=terms),
                        include_source_hit_ordinal=True))
                if len(evidence) != review["approved_rows"]:
                    return None
            # Check the exact same immutable grant again immediately before
            # returning any private evidence, including valid negative cases.
            if not live(False) or not granted() or not live(False):
                return None
            return {"schema": "sraf_arc_frozen_zero_execution_v1",
                    "scope": "offline_frozen_zero_callback_not_live_takeover",
                    "fixture_digest": batch.fixture_digest,
                    "review": {**review, "scope": "offline_callback_dual_verdicts"},
                    "candidate_evidence": evidence,
                    "semantic_callback_attempts": 1,
                    "semantic_provider_calls": None,
                    "semantic_prompt_tokens": None, "semantic_completion_tokens": None,
                    "production_authorized": False, "live_fallback_changed": False}
    except Exception:
        # Fail closed without logging private input or callback details.
        return None
    finally:
        if budget is not None:
            budget.seal()
