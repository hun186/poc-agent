"""Private, fixed-shape ARC advisory for an explicitly opted-in planner.

Not a query, authority, persisted receipt or coverage verdict. A hint binds
to the exact completed in-memory ledger object and original constraints;
it may be included in an already-admitted planner call, never trigger one.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from agent.arc_mode import arc_shadow_enabled
from .contracts import QueryConstraints, RoundEvidenceSummary
from .arc_deep_local_advisory import LocalGroupAdvisory, LocalPressureAdvisory

_ADVICE = frozenset((
    "inspect_empty_candidate_scope", "inspect_canonical_filter_attrition",
    "inspect_semantic_support_gap", "inspect_repeated_evidence",
    "inspect_high_volume_coverage_gap", "inspect_low_incremental_gain",
    "inspect_remaining_coverage_gap",
))


def hint_scope_enabled():
    if not arc_shadow_enabled("SRAF_ARC_STRATEGY"):
        return False
    from agent.external_capabilities import requirement_acceptance_active
    return not requirement_acceptance_active()


@dataclass(frozen=True)
class DeepRoundFeedback:
    """Exact request/round-bound, count-only observed outcome; not causal."""
    constraints: QueryConstraints = field(repr=False)
    record: RoundEvidenceSummary = field(repr=False)
    mode: str
    gains: tuple[int, ...]
    deficit_reduction: int | None
    missing_facet_outcomes: tuple[tuple[int, ...], ...] = field(default=(), repr=False)
    shared_cost: tuple[int, ...] = field(default=(), repr=False)

    def facet_payload_for(self, constraints, latest, deficits):
        """Bounded advisory only: exact current missing positions, no labels."""
        if self.payload_for(constraints, latest) is None:
            return None
        rows, cost = self.missing_facet_outcomes, self.shared_cost
        if (type(rows) is not tuple or not rows
                or len(rows) != len(latest.missing_aspects)
                or len(set(latest.missing_aspects)) != len(rows)
                or type(deficits) is not tuple or len(deficits) != len(rows)
                or type(cost) is not tuple or len(cost) != 4
                or any(type(n) is not int or not 0 <= n <= cap
                       for n, cap in zip(cost, (86400, 1, 86400, 86400000)))):
            return None
        output = []
        for i, (row, deficit) in enumerate(zip(rows, deficits)):
            if (type(row) is not tuple or len(row) != 8
                    or any(type(n) is not int or not 0 <= n <= cap for n, cap in zip(
                        row, (16384, 16384, 20, 10, 20, 10, 86400, 86400)))):
                return None
            e, s, er, sr, eg, sg, calls, reuse = row
            if ((eg, sg) != deficit or not (eg or sg)
                    or e > latest.verified_evidence or s > latest.known_sources
                    or er > e or sr > s or er + eg > 20 or sr + sg > 10
                    or e > calls + reuse or s > calls + reuse):
                return None
            if er or sr:
                signal = "deficit_progress"
            elif e or s:
                signal = "support_without_deficit_reduction"
            elif calls:
                signal = "no_observed_gain_change_approach"
            elif reuse:
                signal = "reuse_only_no_new_gain"
            else:
                signal = "unobserved"
            output.append({"missing_aspect_position": i,
                "new_semantic_evidence": e, "new_semantic_sources": s,
                "evidence_deficit_reduction": er, "source_deficit_reduction": sr,
                "semantic_callback_attempts": calls, "positive_verdicts_reused": reuse,
                "observed_signal": signal})
        if (sum(row[6] for row in rows) > cost[2]
                or (self.deficit_reduction is not None
                    and sum(row[2] + row[3] for row in rows) > self.deficit_reduction)):
            return None
        return {"scope": "previous_joint_round_observation_not_causal_or_exclusion",
                "missing_aspects": output,
                "shared_round_cost": {"es_sdk_attempts": cost[0],
                    "planner_callback_attempts": cost[1],
                    "semantic_callback_attempts": cost[2], "elapsed_ms": cost[3]}}

    def payload_for(self, constraints, latest):
        if (not hint_scope_enabled()
                or not arc_shadow_enabled("SRAF_ARC_DEEP_RESOURCE_METRICS")
                or self.constraints is not constraints or self.record is not latest
                or type(latest) is not RoundEvidenceSummary
                or not latest.request_wide or latest.result_incomplete
                or type(self.mode) is not str
                or self.mode not in ("baseline", "a2_expand", "a5_focus", "a6_expand", "a5_a6_mixed")
                or type(self.gains) is not tuple or len(self.gains) != 5
                or any(type(n) is not int or not 0 <= n <= 16384 for n in self.gains)
                or self.gains[0] != latest.newly_verified_evidence
                or self.gains[1] > latest.known_sources
                or self.gains[2] > latest.verified_evidence
                or self.gains[3] > latest.known_sources or self.gains[4] > 8
                or (self.deficit_reduction is not None and
                    (type(self.deficit_reduction) is not int
                     or not 0 <= self.deficit_reduction <= 240))):
            return None
        # Canonical parser admission is not semantic support. A large
        # candidate expansion can add rows/sources while making no progress
        # toward any verified entity or aspect. Suppress only an immediate
        # repeat of that optional strategy, not the ordinary next round.
        # Unknown deficit reduction and partial facet progress must abstain.
        stalled = (latest.number >= 2 and self.mode != "baseline"
                   and not any(self.gains[2:]) and self.deficit_reduction == 0)
        return {"scope": "observed_previous_round_not_causal",
                "applied_strategy": self.mode,
                "new_canonical_evidence": self.gains[0],
                "new_canonical_sources": self.gains[1],
                "new_semantic_evidence": self.gains[2],
                "new_semantic_sources": self.gains[3],
                "newly_covered_targets": self.gains[4],
                "target_deficit_reduction": self.deficit_reduction,
                "avoid_immediate_repeat": stalled}


@dataclass(frozen=True)
class DeepPlannerHint:
    _constraints: QueryConstraints = field(repr=False)
    _record: RoundEvidenceSummary = field(repr=False)
    advice: str
    candidate_sources: int
    canonical_evidence_this_round: int
    cumulative_semantically_supported_evidence: int
    cumulative_semantically_supported_sources: int
    missing_target_deficits: tuple[tuple[int, int], ...] = field(default=(), repr=False)
    local_advisory: LocalGroupAdvisory | None = field(default=None, repr=False)
    pressure_advisory: LocalPressureAdvisory | None = field(default=None, repr=False)
    feedback: DeepRoundFeedback | None = field(default=None, repr=False)
    prior_strategy_hints: tuple[DeepPlannerHint, ...] = field(default=(), repr=False, compare=False)

    def payload_for(self, constraints, latest):
        if (type(constraints) is not QueryConstraints
                or constraints is not self._constraints
                or type(latest) is not RoundEvidenceSummary
                or latest is not self._record
                or constraints.keyword_policy != "flexible"
                or not latest.request_wide or latest.result_incomplete
                or latest.coverage_sufficient
                or type(self.advice) is not str or self.advice not in _ADVICE):
            return None
        counts = (self.candidate_sources, self.canonical_evidence_this_round,
                  self.cumulative_semantically_supported_evidence,
                  self.cumulative_semantically_supported_sources)
        if any(type(n) is not int or n < 0 for n in counts):
            return None
        if (self.candidate_sources > 1000
                or not latest.newly_verified_evidence <= self.canonical_evidence_this_round <= min(4096, latest.verified_evidence)
                or self.cumulative_semantically_supported_evidence > latest.verified_evidence
                or self.cumulative_semantically_supported_sources > min(latest.known_sources, self.cumulative_semantically_supported_evidence)
                or (not self.candidate_sources and self.canonical_evidence_this_round)):
            return None
        # Recompute the fixed reason from the numeric inputs, rather than
        # trusting a free-form diagnosis or arbitrary model-generated enum.
        if not self.candidate_sources:
            expected = "inspect_empty_candidate_scope"
        elif not self.canonical_evidence_this_round:
            expected = "inspect_canonical_filter_attrition"
        elif not self.cumulative_semantically_supported_evidence:
            expected = "inspect_semantic_support_gap"
        elif not latest.newly_verified_evidence:
            expected = "inspect_repeated_evidence"
        elif self.canonical_evidence_this_round >= 40 and latest.missing_aspects:
            expected = "inspect_high_volume_coverage_gap"
        elif latest.newly_verified_evidence < 3:
            expected = "inspect_low_incremental_gain"
        else:
            expected = "inspect_remaining_coverage_gap"
        if self.advice != expected:
            return None
        deficits = self.missing_target_deficits
        if (type(deficits) is not tuple
                or (deficits and len(deficits) != len(latest.missing_aspects))
                or any(type(pair) is not tuple or len(pair) != 2
                       or type(pair[0]) is not int or type(pair[1]) is not int
                       or not 0 <= pair[0] <= 20 or not 0 <= pair[1] <= 10
                       or not (pair[0] or pair[1]) for pair in deficits)):
            return None
        result = {
            "scope": "advisory_only_no_constraint_changes",
            "round": latest.number, "advice": self.advice,
            "candidate_sources": self.candidate_sources,
            "canonical_evidence_this_round": self.canonical_evidence_this_round,
            "cumulative_semantically_supported_evidence": self.cumulative_semantically_supported_evidence,
            "cumulative_semantically_supported_sources": self.cumulative_semantically_supported_sources,
        }
        if deficits:
            # Zero-based positions in the existing latest missing_aspects
            # array, no extra labels or source identities.
            result["missing_aspect_deficits"] = [
                {"missing_aspect_position": position,
                 "additional_evidence_needed": evidence_gap,
                 "additional_distinct_sources_needed": source_gap,
                 "focus": ("independent_sources" if not evidence_gap else
                           "supporting_evidence" if not source_gap else
                           "supporting_evidence_and_independent_sources")}
                for position, (evidence_gap, source_gap) in enumerate(deficits)
            ]
        if type(self.local_advisory) is LocalGroupAdvisory:
            result.update(self.local_advisory.payload())
        if type(self.pressure_advisory) is LocalPressureAdvisory:
            result.update(self.pressure_advisory.payload(
                candidate_sources=self.candidate_sources,
                canonical_count=self.canonical_evidence_this_round))
        if type(self.feedback) is DeepRoundFeedback:
            feedback = self.feedback.payload_for(constraints, latest)
            if feedback is not None:
                result["previous_round_outcome"] = feedback
        return result


def candidate_expansion_scope_enabled():
    """Separate private pilot still needs both existing shadow scopes."""
    return (arc_shadow_enabled("SRAF_ARC_BILINGUAL") and hint_scope_enabled())


def candidate_expansion_advised(hint, constraints, latest):
    # Empty *candidate* scope, not just rejected or semantically weak hits.
    # Counts never authorize looser canonical topic/date verification.
    if type(hint) is not DeepPlannerHint or not candidate_expansion_scope_enabled():
        return False
    payload = hint.payload_for(constraints, latest)
    return (payload is not None and payload["candidate_sources"] == 0
            and payload["advice"] == "inspect_empty_candidate_scope"
            and not _avoid_repeat(payload, "a2_expand"))


PRESSURE_QUERY_MODES = ("none", "focus", "expand")


def pressure_query_scope_enabled(mode):
    if type(mode) is not str or mode not in ("focus", "expand"):
        return False
    return (hint_scope_enabled() and arc_shadow_enabled(
        "SRAF_ARC_TIGHTEN" if mode == "focus" else "SRAF_ARC_RELAX"))


def _avoid_repeat(payload, mode):
    outcome = payload.get("previous_round_outcome", {})
    return (outcome.get("applied_strategy") == mode
            and outcome.get("avoid_immediate_repeat") is True)


def source_only_pressure_positions(hint, constraints, latest):
    """Positions in the exact missing-aspects list, not model-owned labels."""
    if type(hint) is not DeepPlannerHint or not hint_scope_enabled():
        return ()
    data = hint.payload_for(constraints, latest)
    if (not data or not data["candidate_sources"]
            or not data["cumulative_semantically_supported_evidence"]
            or not pressure_query_scope_enabled("expand")
            or _avoid_repeat(data, "a6_expand")):
        return ()
    return tuple(d["missing_aspect_position"]
                 for d in data.get("missing_aspect_deficits", ())
                 if d["additional_evidence_needed"] == 0
                 and d["additional_distinct_sources_needed"] > 0)


def pressure_query_mode(hint, constraints, latest):
    """Choose one bounded candidate strategy from the exact prior assessment."""
    if type(hint) is not DeepPlannerHint or not hint_scope_enabled():
        return "none"
    data = hint.payload_for(constraints, latest)
    if not data or not latest.missing_aspects:
        return "none"
    # When every known missing facet already has enough semantic evidence
    # but lacks independent sources, prioritize candidate breadth rather
    # than a local high-volume ranking signal. This is a search heuristic,
    # not a guarantee of finding distinct sources or admitting evidence.
    source_only = source_only_pressure_positions(hint, constraints, latest)
    if source_only and len(source_only) == len(latest.missing_aspects):
        return "expand"
    if ("local_tightening_counterfactual" in data
            and pressure_query_scope_enabled("focus")
            and not _avoid_repeat(data, "a5_focus")):
        return "focus"
    if ("local_relaxation_counterfactual" in data
            and pressure_query_scope_enabled("expand")
            and not _avoid_repeat(data, "a6_expand")):
        return "expand"
    # A completed semantic assessment can show a real coverage gap even
    # when a local two-axis sample is absent, capped or not low-volume.
    # This is candidate search only, NOT a two-axis admission or a claim
    # that more matching passages exist. Empty ES scopes remain A2's case.
    if (data["candidate_sources"] > 0
            and data.get("missing_aspect_deficits")
            and (data["canonical_evidence_this_round"] == 0
                 or data["cumulative_semantically_supported_evidence"] > 0)
            and pressure_query_scope_enabled("expand")
            and not _avoid_repeat(data, "a6_expand")):
        return "expand"
    return "none"


def pressure_query_targets_missing(target_aspects, latest):
    """Only exact currently missing target labels may steer a pilot query."""
    return (type(latest) is RoundEvidenceSummary
            and type(target_aspects) is tuple and 1 <= len(target_aspects) <= 5
            and all(type(label) is str and label in latest.missing_aspects
                    for label in target_aspects))


def selected_source_only_targets(target_aspects, latest, positions):
    """All occurrences of each selected label must be source-only."""
    return (bool(positions) and pressure_query_targets_missing(target_aspects, latest)
            and all(i in positions for i, label in enumerate(latest.missing_aspects)
                    if label in target_aspects))


def pressure_query_mode_for_targets(hint, constraints, latest, target_aspects):
    """Recheck the same bounded mixed-facet policy at strategy admission."""
    if not pressure_query_targets_missing(target_aspects, latest):
        return "none"
    mode = pressure_query_mode(hint, constraints, latest)
    if mode == "focus":
        positions = source_only_pressure_positions(hint, constraints, latest)
        if selected_source_only_targets(target_aspects, latest, positions):
            return "expand"
    return mode


def mixed_pressure_repeat_allowed(hint, constraints, latest):
    """A mixed round has one observed joint outcome, no arm attribution."""
    if type(hint) is not DeepPlannerHint or not hint_scope_enabled():
        return False
    data = hint.payload_for(constraints, latest)
    return data is not None and not _avoid_repeat(data, "a5_a6_mixed")


def verified_semantic_stagnation(constraints, history, previous, current):
    """Two adjacent, complete positive-canonical rounds with measured zero gain.

    Unknown, reuse-only, revoked or mismatched feedback abstains. This is a
    heuristic, not proof future searches cannot help.
    """
    try:
        if (not hint_scope_enabled()
                or type(history) is not tuple or len(history) < 3
                or any(type(row) is not RoundEvidenceSummary or row.number != i + 1
                       or not row.request_wide or row.result_incomplete
                       for i, row in enumerate(history))
                or type(previous) is not DeepPlannerHint or type(current) is not DeepPlannerHint
                or history[-2].missing_aspects != history[-1].missing_aspects
                or previous.missing_target_deficits != current.missing_target_deficits):
            return False
        for hint, record in zip((previous, current), history[-2:]):
            if (record.newly_verified_evidence <= 0
                    or hint.payload_for(constraints, record) is None
                    or type(hint.feedback) is not DeepRoundFeedback):
                return False
            outcome = hint.feedback.payload_for(constraints, record)
            facets = hint.feedback.facet_payload_for(constraints, record, hint.missing_target_deficits)
            if (outcome is None or facets is None
                    or outcome["target_deficit_reduction"] != 0
                    or any(outcome[k] for k in ("new_semantic_evidence", "new_semantic_sources",
                                                "newly_covered_targets"))
                    or facets["shared_round_cost"]["es_sdk_attempts"] < 2
                    or facets["shared_round_cost"]["planner_callback_attempts"] != 1
                    or any(row["observed_signal"] != "no_observed_gain_change_approach"
                           for row in facets["missing_aspects"])):
                return False
        return True
    except Exception:
        return False


def strategy_history_observation(constraints, record, hint):
    """Validated count-only strategy class observation, not a causal arm result."""
    try:
        if (not hint_scope_enabled() or type(hint) is not DeepPlannerHint
                or hint.payload_for(constraints, record) is None
                or type(hint.feedback) is not DeepRoundFeedback):
            return None
        outcome = hint.feedback.payload_for(constraints, record)
        facets = hint.feedback.facet_payload_for(constraints, record, hint.missing_target_deficits)
        if (outcome is None or facets is None
                or outcome["target_deficit_reduction"] is None
                or facets["shared_round_cost"]["es_sdk_attempts"] < 2
                or facets["shared_round_cost"]["planner_callback_attempts"] != 1
                or record.number < 2):
            return None
        progressed = bool(outcome["target_deficit_reduction"] or any(outcome[k] for k in (
            "new_semantic_evidence", "new_semantic_sources", "newly_covered_targets"))
            or any(row["observed_signal"] in ("deficit_progress", "support_without_deficit_reduction")
                   for row in facets["missing_aspects"]))
        if progressed:
            signal = "observed_progress"
        elif all(row["observed_signal"] == "no_observed_gain_change_approach"
                 for row in facets["missing_aspects"]):
            signal = "observed_zero_gain"
        else:
            return None
        return {"round": record.number, "strategy": outcome["applied_strategy"],
                "signal": signal, "new_canonical_evidence": outcome["new_canonical_evidence"],
                "new_semantic_evidence": outcome["new_semantic_evidence"],
                "new_semantic_sources": outcome["new_semantic_sources"],
                "newly_covered_targets": outcome["newly_covered_targets"],
                "deficit_reduction": outcome["target_deficit_reduction"],
                "shared_round_cost": facets["shared_round_cost"]}
    except Exception:
        return None


def strategy_history_payload(constraints, history, current):
    """At most three adjacent observations at the same current gap context.

    No raw terms/labels/identities, no independent attribution of mixed arms,
    no hard strategy exclusion or grant. Invalid observations break the
    contiguous comparison window.
    """
    try:
        if (type(history) is not tuple or not history or len(history) > 32
                or any(type(row) is not RoundEvidenceSummary or row.number != i + 1
                       or not row.request_wide or row.result_incomplete
                       for i, row in enumerate(history))
                or type(current) is not DeepPlannerHint
                or type(current.prior_strategy_hints) is not tuple
                or len(current.prior_strategy_hints) > 2):
            return None
        hints = (*current.prior_strategy_hints, current)
        if len(hints) > len(history):
            return None
        rows = []
        latest = history[-1]
        for hint, record in reversed(tuple(zip(hints, history[-len(hints):]))):
            if (type(hint) is not DeepPlannerHint
                    or record.missing_aspects != latest.missing_aspects
                    or hint.missing_target_deficits != current.missing_target_deficits):
                break
            observation = strategy_history_observation(constraints, record, hint)
            if observation is None:
                break
            rows.append(observation)
        if len(rows) < 2:
            return None
        rows.reverse()
        last_by_mode = {row["strategy"]: row["signal"] for row in rows}
        return {"scope": "same_request_adjacent_same_gap_observations_not_causal",
                "rounds": rows,
                "recent_zero_gain_strategy_classes": sorted(
                    mode for mode, signal in last_by_mode.items() if signal == "observed_zero_gain"),
                "guidance": "同一缺口下曾觀測零增益的策略類型可考慮改變方向；"
                            "同類不同查詢仍可能有效，混合策略不可拆分歸因。"
                            "不可排除必要面向、放寬原始限制或增加預算。"}
    except Exception:
        return None


def history_switch_scope_enabled():
    return (pressure_query_scope_enabled("focus")
            and pressure_query_scope_enabled("expand")
            and arc_shadow_enabled("SRAF_ARC_DEEP_RESOURCE_METRICS"))


def _history_pressure_alternative_eligible(constraints, history, hint):
    """Both existing pressure modes must be eligible; preserve mixed/source-only."""
    if not history_switch_scope_enabled():
        return False
    latest = history[-1]
    data = hint.payload_for(constraints, latest)
    return (data is not None
            and pressure_query_mode(hint, constraints, latest) == "focus"
            and not source_only_pressure_positions(hint, constraints, latest)
            and bool(hint.missing_target_deficits)
            and all(e > 0 for e, _s in hint.missing_target_deficits)
            and not _avoid_repeat(data, "a6_expand")
            and ("local_relaxation_counterfactual" in data
                 or (data["candidate_sources"] > 0
                     and (data["canonical_evidence_this_round"] == 0
                          or data["cumulative_semantically_supported_evidence"] > 0))))


def history_pressure_switch(constraints, history, hint):
    """Prefer independently eligible A6 over A5 on verified same-gap history.

    Preserve source-only/mixed selection, legacy immediate-repeat protection,
    and the existing A6 eligibility test. A mixed outcome never counts as
    failure of either individual class. This is not a causal comparison.
    """
    try:
        if not history_switch_scope_enabled():
            return False
        memory = strategy_history_payload(constraints, history, hint)
        if memory is None:
            return False
        zeros = memory["recent_zero_gain_strategy_classes"]
        return ("a5_focus" in zeros and "a6_expand" not in zeros
                and _history_pressure_alternative_eligible(constraints, history, hint))
    except Exception:
        return False


def history_pressure_cost_preference(constraints, history, hint):
    """Conservative observed Pareto preference, not a prediction or causal A/B.

    Compare only the latest independently observed A5 and A6 outcomes in
    the validated same-gap window. Require both to show measured support
    on a still-missing facet, all those facets actually assessed, no
    decrease on any gain dimension, and no increase on counted resources.
    Elapsed milliseconds are reported but cannot alone win the comparison.
    A mixed round is never split into individual arms.
    """
    try:
        if not _history_pressure_alternative_eligible(constraints, history, hint):
            return False
        memory = strategy_history_payload(constraints, history, hint)
        if memory is None:
            return False
        modes = ("a5_focus", "a6_expand")
        latest = {row["strategy"]: row for row in memory["rounds"]
                  if row["strategy"] in modes}
        if (set(latest) != set(modes)
                or any(latest[mode]["signal"] != "observed_progress" for mode in modes)):
            return False
        hints = (*hint.prior_strategy_hints, hint)
        by_round = {record.number: (record, prior) for record, prior in
                    zip(history[-len(hints):], hints)}
        gains, costs = [], []
        for mode in modes:
            row = latest[mode]
            record, prior = by_round[row["round"]]
            facets = prior.feedback.facet_payload_for(
                constraints, record, prior.missing_target_deficits)
            if (facets is None or any(item["semantic_callback_attempts"] < 1
                                      for item in facets["missing_aspects"])):
                return False
            facet_gains = tuple(item[key] for item in facets["missing_aspects"]
                for key in ("new_semantic_evidence", "new_semantic_sources",
                            "evidence_deficit_reduction", "source_deficit_reduction"))
            if not any(facet_gains):
                return False
            gains.append(tuple(row[key] for key in ("new_semantic_evidence",
                "new_semantic_sources", "newly_covered_targets", "deficit_reduction"))
                + facet_gains)
            costs.append(tuple(row["shared_round_cost"][key] for key in (
                "es_sdk_attempts", "planner_callback_attempts", "semantic_callback_attempts")))
        return (all(a <= b for a, b in zip(gains[0], gains[1]))
                and all(a >= b for a, b in zip(costs[0], costs[1]))
                and any(a > b for a, b in zip(costs[0], costs[1])))
    except Exception:
        return False
