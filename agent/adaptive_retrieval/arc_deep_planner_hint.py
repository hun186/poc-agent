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
class DeepBatchRoundCost:
    """Count-only completed batch boundary receipt, not provider billing."""
    rows: int
    planned_batches: int
    callback_attempts: int
    input_bytes: int
    output_bytes: int | None
    elapsed_ms: int
    fresh_by_target: tuple[int, ...]
    reused_by_target: tuple[int, ...]
    omitted_rows: int = 0

    def payload(self):
        counts = (self.rows, self.planned_batches, self.callback_attempts,
                  self.input_bytes, self.elapsed_ms)
        if (any(type(n) is not int or not 0 <= n <= cap for n, cap in zip(
                counts, (4096, 32, 48, 48 * 1048576, 86400000)))
                or type(self.omitted_rows) is not int
                or not 0 <= self.omitted_rows <= 4096 - self.rows
                or (self.output_bytes is not None and (type(self.output_bytes) is not int
                    or not 0 <= self.output_bytes <= 48 * 1048576))
                or type(self.fresh_by_target) is not tuple
                or type(self.reused_by_target) is not tuple
                or not 1 <= len(self.fresh_by_target) == len(self.reused_by_target) <= 8
                or any(type(f) is not int or type(r) is not int or f < 0 or r < 0
                       or f + r != self.rows
                       for f, r in zip(self.fresh_by_target, self.reused_by_target))
                or not self.planned_batches <= self.callback_attempts <= self.planned_batches + 16
                or bool(sum(self.fresh_by_target)) != bool(self.planned_batches)
                or bool(self.input_bytes) != bool(self.callback_attempts)):
            return None
        return {
            "scope": "completed_round_shared_batch_callback_cost_not_provider_billing",
            "canonical_rows": self.rows + self.omitted_rows,
            "assessed_rows": self.rows,
            "omitted_optional_rows": self.omitted_rows,
            "omitted_logical_checks": self.omitted_rows * len(self.fresh_by_target),
            "planned_batches": self.planned_batches,
            "batch_callback_attempts": self.callback_attempts,
            "recovery_callback_attempts": self.callback_attempts - self.planned_batches,
            "fresh_logical_checks": sum(self.fresh_by_target),
            "positive_verdicts_reused": sum(self.reused_by_target),
            "input_bytes": self.input_bytes, "output_bytes": self.output_bytes,
            "callback_elapsed_ms": self.elapsed_ms,
            "provider_llm_calls": None, "prompt_tokens": None, "completion_tokens": None,
        }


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
    batch_cost: DeepBatchRoundCost | None = field(default=None, repr=False)
    batch_missing_facets: tuple[tuple[int, ...], ...] = field(default=(), repr=False)
    batch_shared_cost: tuple[int, ...] = field(default=(), repr=False)

    def facet_payload_for(self, constraints, latest, deficits):
        """Bounded advisory only: exact current missing positions, no labels."""
        outcome = self.payload_for(constraints, latest)
        if outcome is None:
            return None
        if self.batch_cost is not None:
            batch = outcome["batch_semantic_cost"]
            rows = batch["missing_aspects"]
            if (not rows or type(deficits) is not tuple or tuple(
                    (row["remaining_evidence_deficit"], row["remaining_source_deficit"])
                    for row in rows) != deficits):
                return None
            output = []
            for row in rows:
                if row["evidence_deficit_reduction"] or row["source_deficit_reduction"]:
                    signal = "deficit_progress"
                elif row["new_semantic_evidence"] or row["new_semantic_sources"]:
                    signal = "support_without_deficit_reduction"
                elif batch["omitted_optional_rows"]:
                    signal = ("partially_observed_no_gain" if
                              row["fresh_logical_checks"] or row["positive_verdicts_reused"]
                              else "unobserved")
                elif row["fresh_logical_checks"] and batch["batch_callback_attempts"]:
                    signal = "no_observed_gain_change_approach"
                elif row["positive_verdicts_reused"]:
                    signal = "reuse_only_no_new_gain"
                else:
                    signal = "unobserved"
                output.append({**row, "observed_signal": signal,
                    **({"conditional_witness_checks_omitted": batch["omitted_optional_rows"]}
                       if batch["omitted_optional_rows"] else {})})
            return {
                "scope": "previous_joint_round_observation_not_causal_or_exclusion",
                "assessment_mode": "batch",
                "missing_aspects": output,
                "shared_round_cost": {
                    **batch["shared_round_cost"],
                    "batch_callback_attempts": batch["batch_callback_attempts"],
                    "input_bytes": batch["input_bytes"],
                    "output_bytes": batch["output_bytes"],
                    "recovery_callback_attempts": batch["recovery_callback_attempts"],
                }}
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
            if (type(row) is not tuple or len(row) not in (8, 9)
                    or any(type(n) is not int or not 0 <= n <= cap for n, cap in zip(
                        row, (16384, 16384, 20, 10, 20, 10, 86400, 86400, 8)))):
                return None
            e, s, er, sr, eg, sg, calls, reuse = row[:8]
            omitted = row[8] if len(row) == 9 else 0
            if ((eg, sg) != deficit or not (eg or sg)
                    or e > latest.verified_evidence or s > latest.known_sources
                    or er > e or sr > s or er + eg > 20 or sr + sg > 10
                    or e > calls + reuse or s > calls + reuse):
                return None
            if er or sr:
                signal = "deficit_progress"
            elif e or s:
                signal = "support_without_deficit_reduction"
            elif omitted:
                # Do not treat an omitted witness as a negative verdict.
                # Preserve observed positive gains, but abstain from the
                # facet-level zero-gain inference on partially assessed work.
                signal = "partially_observed_no_gain" if calls or reuse else "unobserved"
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
                "observed_signal": signal,
                **({"conditional_witness_checks_omitted": omitted} if omitted else {})})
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
        batch = None
        if self.batch_cost is not None:
            if type(self.batch_cost) is not DeepBatchRoundCost:
                return None
            batch = self.batch_cost.payload()
            if (batch is None or batch["canonical_rows"] > latest.verified_evidence
                    or self.gains[2] > batch["fresh_logical_checks"] + batch["positive_verdicts_reused"]):
                return None
            rows = self.batch_missing_facets
            if (type(rows) is not tuple or len(rows) != len(latest.missing_aspects)
                    or len(set(latest.missing_aspects)) != len(rows)):
                return None
            output = []
            for position, row in enumerate(rows):
                if (type(row) is not tuple or len(row) != 8
                        or any(type(n) is not int or not 0 <= n <= cap for n, cap in zip(
                            row, (16384, 16384, 20, 10, 20, 10, 4096, 4096)))):
                    return None
                e, s, er, sr, eg, sg, fresh, reused = row
                if (not (eg or sg) or e > latest.verified_evidence or s > latest.known_sources
                        or er > e or sr > s or er + eg > 20 or sr + sg > 10
                        or fresh + reused != self.batch_cost.rows or max(e, s) > fresh + reused):
                    return None
                output.append({"missing_aspect_position": position,
                    "new_semantic_evidence": e, "new_semantic_sources": s,
                    "evidence_deficit_reduction": er, "source_deficit_reduction": sr,
                    "remaining_evidence_deficit": eg, "remaining_source_deficit": sg,
                    "fresh_logical_checks": fresh, "positive_verdicts_reused": reused})
            if (sum(row[6] for row in rows) > batch["fresh_logical_checks"]
                    or sum(row[7] for row in rows) > batch["positive_verdicts_reused"]):
                return None
            shared = self.batch_shared_cost
            if (type(shared) is not tuple or len(shared) != 4
                    or any(type(n) is not int or not 0 <= n <= cap
                           for n, cap in zip(shared, (86400, 1, 86400000, 128)))
                    or shared[1] != (0 if latest.number == 1 else 1)
                    or (self.deficit_reduction is not None
                        and sum(row[2] + row[3] for row in rows) > self.deficit_reduction)):
                return None
            batch["shared_round_cost"] = {
                "es_sdk_attempts": shared[0], "planner_callback_attempts": shared[1],
                "round_elapsed_ms_including_prior_planner": shared[2],
                "unused_batch_slots_at_round_end": shared[3]}
            batch["missing_aspects"] = output
            batch["guidance"] = (
                "批次呼叫及耗時為整輪共享成本，邏輯覆核次數不是模型呼叫。"
                "優先補足證據或獨立來源缺口；有實際覆核而低增益時可改變補查方向。"
                "僅重用或未觀測不代表無效，不可因此排除必要面向或降低門檻。")
            # Existing scalar-only stopping/comparison heuristics must not
            # infer a paid witness call from a logical batch verdict.
            stalled = stalled and not batch["omitted_optional_rows"] and bool(output) and all(
                row["fresh_logical_checks"] > 0 for row in output)
        return {"scope": "observed_previous_round_not_causal",
                "applied_strategy": self.mode,
                "new_canonical_evidence": self.gains[0],
                "new_canonical_sources": self.gains[1],
                "new_semantic_evidence": self.gains[2],
                "new_semantic_sources": self.gains[3],
                "newly_covered_targets": self.gains[4],
                "target_deficit_reduction": self.deficit_reduction,
                "avoid_immediate_repeat": stalled,
                **({"batch_semantic_cost": batch} if batch is not None else {})}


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
                batch = feedback.get("batch_semantic_cost")
                if batch is not None and tuple(
                        (row["remaining_evidence_deficit"], row["remaining_source_deficit"])
                        for row in batch["missing_aspects"]) != deficits:
                    # Do not pass a mismatched advisory to the planner.
                    return result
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
        modes = set()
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
            modes.add(facets.get("assessment_mode", "scalar"))
        return len(modes) == 1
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
                "shared_round_cost": facets["shared_round_cost"],
                **({"assessment_mode": "batch"} if facets.get("assessment_mode") == "batch" else {})}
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
            if (observation is None or (rows and
                    observation.get("assessment_mode", "scalar") != rows[0].get("assessment_mode", "scalar"))):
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


def history_pressure_cost_comparison(constraints, history, hint):
    """Compare adjacent positive transitions of the same still-missing targets.

    Post-round deficits need not be equal: positive verified support reduces
    them. Require exact record identities, unchanged target membership,
    observed assessment of every target, and reconstructed pre/post gaps.
    The first round's starting gaps are derived from its measured reductions;
    the second must start exactly where the first ended. This is an observed
    sequential comparison, not a fixed-snapshot causal estimate.
    """
    try:
        if (type(history) is not tuple or not 3 <= len(history) <= 32
                or any(type(record) is not RoundEvidenceSummary
                       or record.number != i + 1 or not record.request_wide
                       or record.result_incomplete for i, record in enumerate(history))
                or type(hint) is not DeepPlannerHint
                or type(hint.prior_strategy_hints) is not tuple
                or not 1 <= len(hint.prior_strategy_hints) <= 2
                or not _history_pressure_alternative_eligible(constraints, history, hint)):
            return None
        records = history[-2:]
        if not (history[-3].missing_aspects == records[0].missing_aspects
                == records[1].missing_aspects):
            return None
        rows = []
        for record, prior in zip(records, (hint.prior_strategy_hints[-1], hint)):
            row = strategy_history_observation(constraints, record, prior)
            if (row is None or row["strategy"] not in ("a5_focus", "a6_expand")
                    or row["signal"] != "observed_progress"
                    or row["newly_covered_targets"] != 0):
                return None
            facets = prior.feedback.facet_payload_for(
                constraints, record, prior.missing_target_deficits)
            if facets is None:
                return None
            before, after, facet_gains = [], [], []
            for item, (eg, sg) in zip(facets["missing_aspects"], prior.missing_target_deficits):
                e, s, er, sr = (item[key] for key in ("new_semantic_evidence",
                    "new_semantic_sources", "evidence_deficit_reduction", "source_deficit_reduction"))
                # An unsatisfied count cannot gain support without reducing
                # its gap. No saturated evidence facet or newly satisfied
                # target may enter this comparison.
                if (item.get("fresh_logical_checks" if facets.get("assessment_mode") == "batch"
                             else "semantic_callback_attempts", 0) < 1
                        or item.get("conditional_witness_checks_omitted", 0)
                        or eg <= 0 or e != er
                        or (sg > 0 and s != sr)):
                    return None
                before.append((eg + er, sg + sr))
                after.append((eg, sg))
                facet_gains.append((e, s, er, sr))
            if (not any(gain[2] for gain in facet_gains)
                    or sum(gain[2] + gain[3] for gain in facet_gains) != row["deficit_reduction"]):
                return None
            rows.append({**row, "before_gaps": before, "after_gaps": after,
                         "facet_gains": facet_gains})
        if (rows[0]["after_gaps"] != rows[1]["before_gaps"]
                or {row["strategy"] for row in rows} != {"a5_focus", "a6_expand"}):
            return None
        a5, a6 = sorted(rows, key=lambda row: row["strategy"])
        gain_keys = ("new_semantic_evidence", "new_semantic_sources",
                     "newly_covered_targets", "deficit_reduction")
        modes = {row.get("assessment_mode", "scalar") for row in rows}
        if len(modes) != 1:
            return None
        cost_keys = ("es_sdk_attempts", "planner_callback_attempts", "semantic_callback_attempts")
        if modes == {"batch"}:
            # Compare measured callback boundaries and actual payload bytes,
            # not logical checks or inferred provider billing. Unknown
            # output volume cannot establish a cost dominance claim.
            cost_keys = ("es_sdk_attempts", "planner_callback_attempts",
                         "batch_callback_attempts", "input_bytes", "output_bytes")
            if any(row["shared_round_cost"][key] is None for row in rows for key in cost_keys):
                return None
        gains = [tuple(row[key] for key in gain_keys)
                 + tuple(value for group in row["facet_gains"] for value in group)
                 for row in (a5, a6)]
        costs = [tuple(row["shared_round_cost"][key] for key in cost_keys)
                 for row in (a5, a6)]
        if not (all(a <= b for a, b in zip(*gains))
                and all(a >= b for a, b in zip(*costs))
                and any(a > b for a, b in zip(*costs))):
            return None
        # Position-only numeric context: do not pass raw targets or terms.
        return {"scope": "adjacent_same_targets_changing_gaps_not_causal",
                "rounds": rows, "preferred_strategy": "a6_expand",
                "guidance": "同一組尚缺目標的連續實測進展及計數成本比較；缺口已變動，非固定快照因果比較。"
                            "不可增加預算、排除面向或降低證據門檻。"}
    except Exception:
        return None


def history_pressure_cost_preference(constraints, history, hint):
    return history_pressure_cost_comparison(constraints, history, hint) is not None
