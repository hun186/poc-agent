"""Request-local count-only measurements for trusted deep retrieval.

Count actual SDK method invocations, including failures and mandatory PIT
cleanup, rather than coordinator budget reservations. No wire-level retry
claim, LLM inference, public API changes, or report synthesis measurement.
"""
from __future__ import annotations

from agent.arc_mode import arc_shadow_enabled
from .arc_deep_planner_hint import DeepBatchRoundCost, DeepRoundFeedback

from contextvars import ContextVar
import json
import logging
import time

_LOG = logging.getLogger("sraf.arc.deep_retrieval_resource")
_KINDS = ("pit_open", "canonical_page", "optional_frequency", "pit_close")
_SCOPE = ContextVar("sraf_deep_retrieval_measurement", default=None)


class DeepAttemptCapture:
    """Private, single-measurement count-only sink; no logging handler."""
    def __init__(self, coordinator):
        self._coordinator = coordinator
        self._claimed = False
        self.rounds = []
        self.resource = None
        self.callbacks = None

    def _claim(self, coordinator):
        if self._claimed or self._coordinator is not coordinator:
            raise ValueError("invalid_deep_attempt_capture")
        self._claimed = True


class DeepRetrievalMeasurement:
    def __init__(self, coordinator, evaluator=None, capture=None):
        self.coordinator = coordinator
        self._capture = capture
        self._facet_evaluator = None
        self._facet_targets = ()
        self._facet_previous = ()
        self._facet_attempts = []
        self._facet_reused = []
        self._facet_last_attempts = ()
        self._facet_last_reused = ()
        try:
            if evaluator is not None and evaluator._constraints is coordinator._constraints:
                targets = evaluator.targets
                initial = evaluator._facet_counts_for_round(0)
                if type(targets) is tuple and 1 <= len(targets) <= 8 and initial is not None:
                    self._facet_evaluator = evaluator
                    self._facet_targets = targets
                    self._facet_previous = initial
                    self._facet_attempts = [0] * len(targets)
                    self._facet_reused = [0] * len(targets)
                    self._facet_last_attempts = tuple(self._facet_attempts)
                    self._facet_last_reused = tuple(self._facet_reused)
        except Exception:
            self._facet_evaluator = None
        self.started = time.monotonic_ns()
        self.attempts = dict.fromkeys(_KINDS, 0)
        self.execution_rounds = []
        self._last_round = 0
        self._last_counts = (0, 0, 0, 0, 0)
        self._last_deficit_total = None
        self._last_attempts = dict.fromkeys(_KINDS, 0)
        self._last_callbacks = (0, 0)
        self._semantic_reused = 0
        self._last_semantic_reused = 0
        self._last_round_ns = self.started
        self.callback_counts = {
            kind: {"attempted": 0, "returned": 0, "raised": 0,
                   "elapsed_ms": 0, "input_chars": 0, "output_chars": 0}
            for kind in ("planner", "semantic_witness")}

    def note_facet(self, target, *, reused=False):
        if self._facet_evaluator is None:
            return
        try:
            index = next(i for i, item in enumerate(self._facet_targets) if item is target)
            counter = self._facet_reused if reused else self._facet_attempts
            counter[index] += 1
        except Exception:
            # Never infer attribution from equal labels or unknown objects.
            self._facet_evaluator = None

    def observe_facets(self, *, evaluator, number, mode, call_delta, reused, record,
                       conditional_skips=()):
        """Observe the same committed round; costs are not arm attribution."""
        if self._facet_evaluator is not evaluator:
            return
        try:
            current = evaluator._facet_counts_for_round(number)
            previous = self._facet_previous
            if (evaluator.targets is not self._facet_targets or current is None
                    or len(current) != len(previous)):
                raise ValueError("facet_snapshot_unavailable")
            attempts = tuple(a - b for a, b in zip(
                self._facet_attempts, self._facet_last_attempts))
            reuse = tuple(a - b for a, b in zip(
                self._facet_reused, self._facet_last_reused))
            if (min((*attempts, *reuse)) < 0
                    or sum(attempts) != call_delta[1] or sum(reuse) != reused):
                raise ValueError("facet_callback_count_mismatch")
            if (type(conditional_skips) is not tuple
                    or (conditional_skips and (
                        len(conditional_skips) != len(current)
                        or any(type(n) is not int or not 0 <= n <= 8 for n in conditional_skips)
                        or not any(conditional_skips)))):
                raise ValueError("conditional_witness_count_mismatch")
            rows = []
            for i, (before, after) in enumerate(zip(previous, current)):
                e0, s0, eg0, sg0 = before
                e1, s1, eg1, sg1 = after
                if (not 0 <= e0 <= e1 <= 16384 or not 0 <= s0 <= s1 <= 16384
                        or not 0 <= eg1 <= eg0 <= 20 or not 0 <= sg1 <= sg0 <= 10):
                    raise ValueError("invalid_facet_delta")
                rows.append({
                    "target_position": i,
                    "new_semantic_evidence": e1 - e0,
                    "new_semantic_sources": s1 - s0,
                    "evidence_deficit_reduction": eg0 - eg1,
                    "source_deficit_reduction": sg0 - sg1,
                    "remaining_evidence_deficit": eg1,
                    "remaining_source_deficit": sg1,
                    "semantic_callback_attempts": attempts[i],
                    "positive_verdicts_reused": reuse[i],
                    **({"conditional_witness_checks_omitted": conditional_skips[i]}
                       if conditional_skips else {}),
                })
            self._facet_previous = current
            self._facet_last_attempts = tuple(self._facet_attempts)
            self._facet_last_reused = tuple(self._facet_reused)
            _LOG.warning("SRAF_ARC_DEEP_FACET_OUTCOME=%s", json.dumps({
                "schema": "sraf_arc_deep_facet_outcome_v1",
                "scope": "request_local_target_positions_joint_round_not_causal",
                "round": number, "applied_strategy": mode,
                "targets": rows,
                "shared_es_and_planner_cost": "see_round_outcome_not_apportioned",
                "provider_llm_calls": None, "prompt_tokens": None,
                "completion_tokens": None,
            }, sort_keys=True, separators=(",", ":")))
            # Project only still-missing targets, preserving exact evaluator
            # order and checking the ledger labels; never expose target IDs.
            missing = tuple(i for i, row in enumerate(rows)
                            if row["remaining_evidence_deficit"] or row["remaining_source_deficit"])
            if (tuple(self._facet_targets[i].label for i in missing) != record.missing_aspects
                    or len(set(record.missing_aspects)) != len(missing)):
                return ()
            return tuple(tuple(rows[i][key] for key in (
                "new_semantic_evidence", "new_semantic_sources",
                "evidence_deficit_reduction", "source_deficit_reduction",
                "remaining_evidence_deficit", "remaining_source_deficit",
                "semantic_callback_attempts", "positive_verdicts_reused",
            )) + ((conditional_skips[i],) if conditional_skips else ()) for i in missing)
        except Exception:
            # No stale comparison after a missing or inconsistent round.
            self._facet_evaluator = None

    def observe_batch_facets(self, evaluator, record, cost):
        """Same immutable target order and attested cumulative support."""
        if (self._facet_evaluator is not evaluator or evaluator.targets is not self._facet_targets
                or len(cost.fresh_by_target) != len(self._facet_targets)):
            return None
        current = evaluator._facet_counts_for_round(record.number)
        previous = self._facet_previous
        if current is None or len(current) != len(previous):
            return None
        missing, labels = [], []
        for i, (before, after) in enumerate(zip(previous, current)):
            e0, s0, eg0, sg0 = before
            e1, s1, eg1, sg1 = after
            if not (0 <= e0 <= e1 <= 16384 and 0 <= s0 <= s1 <= 16384
                    and 0 <= eg1 <= eg0 <= 20 and 0 <= sg1 <= sg0 <= 10):
                return None
            if eg1 or sg1:
                labels.append(self._facet_targets[i].label)
                missing.append((e1-e0, s1-s0, eg0-eg1, sg0-sg1, eg1, sg1,
                                cost.fresh_by_target[i], cost.reused_by_target[i]))
        if tuple(labels) != record.missing_aspects:
            return None
        self._facet_previous = current
        return tuple(missing)

    def execution_receipt(self, progress, *, batch_mode):
        """Snapshot completed retrieval only; never authority or provider billing."""
        try:
            if (not arc_shadow_enabled("SRAF_ARC_DEEP_RESOURCE_METRICS")
                    or progress["phase"] != "TERMINAL"
                    or progress["termination"] != "SUFFICIENT"
                    or len(self.execution_rounds) != progress["completed_rounds"]
                    or not self.execution_rounds
                    or any(row["round"] != i for i, row in enumerate(self.execution_rounds, 1))
                    or sum(row["es_sdk_attempts"] for row in self.execution_rounds)
                       != sum(self.attempts.values())
                    or sum(row["planner_callbacks"] for row in self.execution_rounds)
                       != self.callback_counts["planner"]["attempted"]
                    or (not batch_mode and sum(row["scalar_callbacks"] for row in self.execution_rounds)
                        != self.callback_counts["semantic_witness"]["attempted"])
                    or (batch_mode and sum(row["batch_callbacks"] for row in self.execution_rounds)
                        != self.coordinator._budget.semantic_batches_claimed)):
                return None
            return {"schema": "sraf_retrieval_execution_v1",
                    "scope": "completed_retrieval_callback_observations",
                    "mode": "batch" if batch_mode else "scalar",
                    "rounds": [dict(row) for row in self.execution_rounds],
                    "retrieval_elapsed_ms": (time.monotonic_ns() - self.started) // 1000000}
        except Exception:
            return None

    def report(self, status):
        return {"schema": "sraf_arc_deep_retrieval_resource_v1",
                "scope": "trusted_deep_retrieval_before_report_generation",
                "es_attempts_by_kind": dict(self.attempts),
                "measurement": {
                    "status": status,
                    "elapsed_ms": (time.monotonic_ns() - self.started) // 1000000,
                    "es_calls": sum(self.attempts.values()),
                    "llm_calls": None, "prompt_tokens": None,
                    "completion_tokens": None}}


    def callback_report(self, status):
        return {"schema": "sraf_arc_deep_callback_resource_v1",
                "scope": "trusted_deep_retrieval_callback_boundaries_only",
                "status": status,
                "callbacks": {kind: dict(counts) for kind, counts in self.callback_counts.items()},
                "provider_llm_calls": None, "prompt_tokens": None,
                "completion_tokens": None}


def begin_measurement(coordinator, *, evaluator=None, capture=None):
    # Always mask any outer measurement, including nested disabled scopes.
    enabled = arc_shadow_enabled("SRAF_ARC_DEEP_RESOURCE_METRICS")
    if capture is not None:
        if type(capture) is not DeepAttemptCapture or not enabled:
            raise ValueError("invalid_deep_attempt_capture")
        capture._claim(coordinator)
    measurement = DeepRetrievalMeasurement(coordinator, evaluator, capture) if enabled else None
    return _SCOPE.set(measurement), measurement


def finish_measurement(token, measurement, status):
    _SCOPE.reset(token)
    if measurement is not None:
        try:
            resource = measurement.report(status)
            if measurement._capture is not None:
                measurement._capture.resource = resource
            _LOG.warning("SRAF_ARC_DEEP_RETRIEVAL_RESOURCE=%s", json.dumps(
                resource, sort_keys=True, separators=(",", ":")))
        except Exception:
            # Observability must never replace the retrieval result/error.
            pass
        try:
            callbacks = measurement.callback_report(status)
            if measurement._capture is not None:
                measurement._capture.callbacks = callbacks
            _LOG.warning("SRAF_ARC_DEEP_CALLBACK_RESOURCE=%s", json.dumps(
                callbacks, sort_keys=True, separators=(",", ":")))
        except Exception:
            pass


def measured_es_call(coordinator, kind, method, **kwargs):
    measurement = _SCOPE.get()
    if measurement is not None and measurement.coordinator is coordinator and kind in _KINDS:
        measurement.attempts[kind] += 1
    return method(**kwargs)


def _text_chars(value):
    return len(value) if type(value) is str else 0


def _measure_callback(measurement, kind, input_chars, call, *args, **kwargs):
    """Count actual callback boundaries, not transport attempts or valid verdicts."""
    if measurement is None:
        return call(*args, **kwargs)
    counter = measurement.callback_counts[kind]
    counter["attempted"] += 1
    counter["input_chars"] += input_chars
    started = time.monotonic_ns()
    try:
        result = call(*args, **kwargs)
        counter["returned"] += 1
        counter["output_chars"] += _text_chars(result)
        return result
    except BaseException:
        counter["raised"] += 1
        raise
    finally:
        counter["elapsed_ms"] += max(0, time.monotonic_ns() - started) // 1000000


def measured_planner_callback(planner, prompt, *, system_prompt):
    measurement = _SCOPE.get()
    if measurement is None or measurement.coordinator._planner is not planner:
        return planner.llm_call(prompt, system_prompt=system_prompt)
    return _measure_callback(measurement, "planner",
        _text_chars(prompt) + _text_chars(system_prompt),
        planner.llm_call, prompt, system_prompt=system_prompt)


def measured_semantic_callback(coordinator, assessor, target, evidence):
    measurement = _SCOPE.get()
    if measurement is None or measurement.coordinator is not coordinator:
        return assessor(target, evidence)
    # Only count the actual private argument fields, not a guessed serialized
    # provider prompt. No raw target label, passage or verdict is retained.
    measurement.note_facet(target)
    return _measure_callback(measurement, "semantic_witness",
        _text_chars(target.label) + _text_chars(evidence.text),
        assessor, target, evidence)


def note_semantic_reuse(coordinator, target=None):
    measurement = _SCOPE.get()
    if measurement is not None and measurement.coordinator is coordinator:
        measurement._semantic_reused += 1
        measurement.note_facet(target, reused=True)


def observe_completed_round(measurement, *, coordinator, fetched, record, evaluator,
                            conditional_skips=(), batch_mode=False, batch_cost=None,
                            a6_counts=(0, 0, 0, 0), batch_dispatch=None):
    """Count-only observed gains, after attested assessment and checkpoint.

    Attribution is to the executed strategy, not a causal A/B estimate.
    Round resource deltas include the preceding planner callback, if any.
    Failed/unpersisted rounds never emit a completed-round record.
    """
    if (measurement is None or _SCOPE.get() is not measurement
            or measurement.coordinator is not coordinator):
        return
    try:
        audit = evaluator.safe_audit()
        number = record.number
        mode = fetched._arc_applied_strategy
        if (type(number) is not int or number != measurement._last_round + 1
                or number != fetched.round_number or not 1 <= number <= 8
                or fetched.query_plan_complete is not True
                or type(mode) is not str
                or mode not in ("baseline", "a2_expand", "a5_focus", "a6_expand", "a5_a6_mixed")
                or not record.request_wide or record.result_incomplete
                or audit["round"] != number or audit["failed_closed"] is not False
                or audit["request_wide_attested"] is not True
                or audit["result_incomplete"] is not False
                or audit["coverage_sufficient"] is not record.coverage_sufficient):
            return
        counts = (record.verified_evidence, record.known_sources,
                  audit["verified_evidence"], audit["verified_sources"],
                  audit["required_targets"] - audit["missing_targets"])
        previous = measurement._last_counts
        if (any(type(n) is not int or n < before for n, before in zip(counts, previous))
                or counts[2] > counts[0] or counts[3] > counts[1]
                or counts[4] > audit["required_targets"]
                or record.newly_verified_evidence != counts[0] - previous[0]):
            return
        callbacks = tuple(measurement.callback_counts[k]["attempted"]
                          for k in ("planner", "semantic_witness"))
        attempts = {k: measurement.attempts[k] - measurement._last_attempts[k] for k in _KINDS}
        call_delta = tuple(n - old for n, old in zip(callbacks, measurement._last_callbacks))
        if min((*attempts.values(), *call_delta)) < 0:
            return
        now = time.monotonic_ns()
        delta = tuple(n - old for n, old in zip(counts, previous))
        result = {
            "schema": "sraf_arc_deep_round_outcome_v1",
            "scope": "observed_round_delta_not_causal_quality_comparison",
            "round": number, "applied_strategy": mode,
            "candidate_sources": fetched.unique_sources,
            "new_canonical_evidence": delta[0],
            "new_canonical_sources": delta[1],
            "new_semantically_supported_evidence": delta[2],
            "new_semantically_supported_sources": delta[3],
            "newly_covered_targets": delta[4],
            "remaining_targets": audit["missing_targets"],
            "coverage_sufficient": record.coverage_sufficient,
            "es_attempts_by_kind": attempts,
            "planner_callback_attempts": call_delta[0],
            "semantic_callback_attempts": call_delta[1],
            "elapsed_ms_including_prior_planner": max(0, now - measurement._last_round_ns) // 1000000,
            "provider_llm_calls": None, "prompt_tokens": None, "completion_tokens": None,
        }
        deficit_total = evaluator._deficit_total_for_round(number)
        prior_deficit = measurement._last_deficit_total
        reduction = (prior_deficit - deficit_total
                     if type(prior_deficit) is int and type(deficit_total) is int
                     and 0 <= deficit_total <= prior_deficit else None)
        measurement._last_deficit_total = deficit_total
        measurement._last_round = number
        measurement._last_counts = counts
        measurement._last_attempts = dict(measurement.attempts)
        measurement._last_callbacks = callbacks
        measurement._last_round_ns = now
        reused = measurement._semantic_reused - measurement._last_semantic_reused
        measurement._last_semantic_reused = measurement._semantic_reused
        # Project fixed counters, never raw logs, prompts or identities.
        # Receipt completeness is independent of optional planner hints.
        try:
            candidates, tested, approved, budget_skipped = a6_counts
            if (any(type(n) is not int or n < 0 for n in a6_counts)
                    or not approved <= tested <= candidates <= 4096
                    or budget_skipped > candidates - tested):
                raise ValueError("invalid_execution_a6_counts")
            batch = batch_cost.payload() if batch_mode and type(batch_cost) is DeepBatchRoundCost else None
            if not batch_mode or batch is not None:
                if batch is not None and batch["omitted_optional_rows"] != candidates - tested:
                    raise ValueError("invalid_execution_batch_omissions")
                dispatch = None
                if batch is not None and type(batch_dispatch) is tuple and len(batch_dispatch) == 2:
                    rank_status, counters = batch_dispatch
                    if (rank_status in ("not_requested", "scope_disabled",
                            "permutation_available", "no_valid_permutation")
                            and type(counters) is tuple and len(counters) == 7
                            and all(type(n) is int and 0 <= n <= 32 for n in counters)):
                        planned, ranked, revoked, splits, retries, invalid, transient = counters
                        if (planned == batch["planned_batches"] and ranked <= planned
                                and revoked <= planned
                                and 2*splits + retries == batch["recovery_callback_attempts"]
                                and splits + retries == invalid + transient
                                and (rank_status == "permutation_available" or not (ranked or revoked))):
                            dispatch = {"rank_status": rank_status, "ranked_initial_dispatches": ranked,
                                "rank_fallback_waves": revoked, "split_events": splits,
                                "singleton_retries": retries, "invalid_responses": invalid,
                                "transient_transport_errors": transient}
                measurement.execution_rounds.append({
                    "round": number, "strategy": mode,
                    "new_canonical": delta[0], "new_sources": delta[1],
                    "new_semantic": delta[2], "new_semantic_sources": delta[3],
                    "remaining_targets": audit["missing_targets"],
                    "newly_covered_targets": delta[4],
                    "deficit_reduction": reduction,
                    "es_sdk_attempts": sum(attempts.values()),
                    "planner_callbacks": call_delta[0],
                    "scalar_callbacks": None if batch_mode else call_delta[1],
                    "batch_callbacks": batch["batch_callback_attempts"] if batch else None,
                    "batch_planned": batch["planned_batches"] if batch else None,
                    "batch_recovery": batch["recovery_callback_attempts"] if batch else None,
                    "batch_input_bytes": batch["input_bytes"] if batch else None,
                    "batch_output_bytes": batch["output_bytes"] if batch else None,
                    "semantic_reused": batch["positive_verdicts_reused"] if batch else reused,
                    "fresh_logical_checks": batch["fresh_logical_checks"] if batch else None,
                    "omitted_logical_checks": batch["omitted_logical_checks"] if batch else sum(conditional_skips),
                    "a6_candidates": candidates, "a6_tested": tested, "a6_approved": approved,
                    "a6_budget_skipped": budget_skipped,
                    "elapsed_ms": result["elapsed_ms_including_prior_planner"],
                    **({"batch_dispatch": dispatch} if dispatch is not None else {}),
                })
        except Exception:
            # Missing row invalidates the complete task receipt, not retrieval.
            pass
        if batch_mode:
            # Do not pass a batch round through the scalar cost comparison.
            # Missing/invalid receipt is unknown, never zero-cost feedback.
            if type(batch_cost) is not DeepBatchRoundCost or batch_cost.payload() is None:
                return None
            facets = measurement.observe_batch_facets(evaluator, record, batch_cost)
            if facets is None:
                return None
            receipt = batch_cost.payload()
            _LOG.warning("SRAF_ARC_DEEP_BATCH_ROUND_COST=%s", json.dumps({
                "round": number, "applied_strategy": mode,
                "new_canonical_evidence": delta[0], "new_semantic_evidence": delta[2],
                "new_semantic_sources": delta[3], "target_deficit_reduction": reduction,
                "es_attempts_by_kind": attempts, "planner_callback_attempts": call_delta[0],
                **receipt}, sort_keys=True, separators=(",", ":")))
            return DeepRoundFeedback(coordinator._constraints, record, mode, delta, reduction,
                batch_cost=batch_cost, batch_missing_facets=facets,
                batch_shared_cost=(sum(attempts.values()), call_delta[0],
                    result["elapsed_ms_including_prior_planner"],
                    coordinator._budget.remaining_semantic_batch_calls))
        if measurement._capture is not None:
            measurement._capture.rounds.append(dict(result, es_attempts_by_kind=dict(attempts)))
        _LOG.warning("SRAF_ARC_DEEP_ROUND_OUTCOME=%s", json.dumps(
            result, sort_keys=True, separators=(",", ":")))
        if coordinator._arc_deep_semantic_reuse_enabled is True:
            _LOG.warning("SRAF_ARC_DEEP_SEMANTIC_REUSE=%s", json.dumps({
                "schema": "sraf_arc_deep_semantic_reuse_v1",
                "round": number, "positive_verdicts_reused": reused,
                "semantic_callback_attempts": call_delta[1],
                "scope": "exact_same_request_completed_prior_round",
                "provider_llm_calls": None, "prompt_tokens": None,
            }, sort_keys=True, separators=(",", ":")))
        facets = measurement.observe_facets(evaluator=evaluator, number=number, mode=mode,
                                   call_delta=call_delta, reused=reused, record=record,
                                   conditional_skips=conditional_skips)
        return DeepRoundFeedback(coordinator._constraints, record, mode, delta, reduction,
            missing_facet_outcomes=facets or (),
            shared_cost=(sum(attempts.values()), call_delta[0], call_delta[1],
                         result["elapsed_ms_including_prior_planner"]) if facets else ())
    except Exception:
        # Diagnostics may abstain; never replace a real result or failure.
        return
