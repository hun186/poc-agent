"""One-shot private initial-gap ordering comparison, not a planner instruction.

Only an explicitly composed trusted Python caller may construct this candidate.
Live canonical/evaluator deficits dominate; initial proposals break ties only.
No prompt, ES query, ledger, admission, stop, coverage or budget is changed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .arc_deep_planner_hint import DeepPlannerHint, hint_scope_enabled
from .contracts import QueryConstraints, RoundEvidenceSummary


def _rank_missing_positions(missing, current, initial):
    """Internal pure ranking, called only after validated inputs.

    Shared with the controlled paired strategy experiment so the test does
    not silently invent a different tie-breaking policy.
    """
    baseline = tuple(sorted(range(len(missing)),
                            key=lambda i: (-current[i][1], -current[i][0], i)))
    proposed = tuple(sorted(range(len(missing)),
                            key=lambda i: (-current[i][1], -current[i][0],
                                -initial.get(missing[i], (0, 0))[1],
                                -initial.get(missing[i], (0, 0))[0], i)))
    return baseline, proposed


@dataclass(frozen=True, repr=False)
class InitialGapPriority:
    constraints: QueryConstraints = field(repr=False)
    targets: tuple[tuple[str, str], ...] = field(repr=False)
    gaps: tuple[tuple[int, int, int], ...] = field(repr=False)
    is_current: Callable[[], bool] = field(repr=False, compare=False)

    def __post_init__(self):
        if (type(self.constraints) is not QueryConstraints
                or type(self.targets) is not tuple or not 1 <= len(self.targets) <= 8
                or any(type(t) is not tuple or len(t) != 2
                       or t[0] not in ("entity", "aspect")
                       or type(t[1]) is not str or not 1 <= len(t[1]) <= 120
                       for t in self.targets)
                or len({t[1].casefold() for t in self.targets}) != len(self.targets)
                or type(self.gaps) is not tuple or len(self.gaps) > len(self.targets)
                or any(type(g) is not tuple or len(g) != 3
                       or any(type(n) is not int for n in g)
                       or not 0 <= g[0] < len(self.targets)
                       or not 0 <= g[1] <= 20 or not 0 <= g[2] <= 10
                       or not (g[1] or g[2]) for g in self.gaps)
                or len({g[0] for g in self.gaps}) != len(self.gaps)
                or not callable(self.is_current)):
            raise ValueError("invalid_initial_gap_priority")

    def compare(self, constraints, latest, hint, actual_targets, selected):
        """Compare only after an approved ordinary planner result.

        No callbacks to providers, no extra plan admission. Invalid, stale,
        incomplete or ambiguous observations produce no comparison.
        """
        if (constraints is not self.constraints
                or type(latest) is not RoundEvidenceSummary or latest.number != 1
                or type(hint) is not DeepPlannerHint or not hint_scope_enabled()
                or actual_targets != self.targets
                or type(selected) is not tuple or not selected
                or len(set(selected)) != len(selected)):
            return None
        data = hint.payload_for(constraints, latest)
        if not data or not latest.missing_aspects:
            return None
        current = hint.missing_target_deficits
        missing = latest.missing_aspects
        if (len(current) != len(missing) or len(set(missing)) != len(missing)
                or any(label not in missing for label in selected)):
            return None
        positions = {label: i for i, (_, label) in enumerate(self.targets)}
        if any(label not in positions for label in missing):
            return None
        initial = {self.targets[i][1]: (e, s) for i, e, s in self.gaps}
        # All currently missing targets remain. Initial gaps may only break
        # exact ties in current source/evidence deficit; no new target is added.
        baseline, proposed = _rank_missing_positions(missing, current, initial)
        chosen = {missing.index(label) for label in selected}
        top = len(chosen)
        # Recheck only the local, read-only trusted provenance callback.
        try:
            if self.is_current() is not True or not hint_scope_enabled():
                return None
        except Exception:
            return None
        return InitialGapComparison(
            len(missing), sum(label in initial for label in missing),
            baseline != proposed, len(chosen),
            len(chosen.intersection(baseline[:top])),
            len(chosen.intersection(proposed[:top])))


@dataclass(frozen=True, repr=False)
class InitialGapComparison:
    missing: int
    overlapping_initial_gaps: int
    ordering_changed: bool
    selected: int
    baseline_top_overlap: int
    proposed_top_overlap: int

    def safe_audit(self):
        return {"schema": "sraf_initial_gap_priority_shadow_v1",
                "current_missing_targets": self.missing,
                "overlapping_initial_gaps": self.overlapping_initial_gaps,
                "hypothetical_ordering_changed": self.ordering_changed,
                "actual_selected_targets": self.selected,
                "actual_baseline_top_overlap": self.baseline_top_overlap,
                "actual_proposed_top_overlap": self.proposed_top_overlap,
                "planner_changed": False, "coverage_changed": False,
                "extra_planner_calls": 0, "calibrated_gain_estimate": None}
