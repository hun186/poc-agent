"""Isolated trusted N-round execution loop: real ES transport + callback contracts.

This is a synchronous worker-only execution helper, NOT yet wired into the
production ReportJobWorker, API, OpenWebUI, or Word generation. It executes
the strictly frozen one-branch PIT plan from round_query_execution (PR #460),
then binds only canonical source/date/topic-verified Evidence to a separately
injected trusted semantic assessor (PR #461) and passes the witness grants to
the request-wide coverage-aware coordinator (#457/#458).

The caller MUST supply real authorization and a trustworthy full-query-scope
attestor before a round can be classified as complete. A bogus callback can
still lie: this module cannot certify tenant RBAC, missing intended branches,
true semantic grounding, model quality, or report readiness by itself.
No production switch is provided.
"""
from __future__ import annotations

from agent.arc_mode import arc_shadow_enabled

from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits, bind_arc_budget
from agent.es.evidence_core.question_anchor import derive_explicit_question_anchor
from agent.es.evidence_core.text_norm import normalize_for_match
from agent.es.evidence_core.arc_relax_shadow import MAX_HITS as A6_MAX_HITS, MAX_ROWS as A6_MAX_ROWS, MAX_CHARS as A6_MAX_CHARS
import json
import logging

from dataclasses import dataclass, field
from copy import deepcopy
from typing import Any, Callable
from time import monotonic_ns, monotonic
import math
from .arc_ordinary_planner_hint import _OrdinaryPlannerHint
from .arc_ordinary_pit_replay import review_bound_ordinary_pit
from agent.es.arc_ordinary_a6_binding import _fingerprint

from .contracts import QueryConstraints
from .coordinator import AdaptiveRequestCoordinator
from .coverage_evaluator import CoverageTarget, RequestWideCoverageEvaluator
from .evidence_ledger import CanonicalReportEvidence, PrivateCanonicalEvidence, _digest, _es_source_keys
from .arc_deep_planner_hint import DeepBatchRoundCost, hint_scope_enabled
from .planner import BoundNextRoundPlan
from .private_semantic_binding import prepare_private_semantic_grant
from .semantic_batch import BatchSemanticAssessor, SemanticBatchLimits, SYSTEM_PROMPT as BATCH_SYSTEM_PROMPT
from .worker_scope_binding import WorkerScopeBinding
from .arc_deep_resource_metrics import (DeepAttemptCapture, begin_measurement, finish_measurement,
                                        measured_semantic_callback,
                                        observe_completed_round, note_semantic_reuse)
from .round_query_execution import (
    CompletedSingleQueryRound, FrozenSingleQueryPlan,
    execute_single_frozen_query,
)


_LOG = logging.getLogger("sraf.arc.deep_a6")


class TrustedNroundExecutionError(ValueError):
    """Only fixed error codes, never private ES/LLM/citation text."""


@dataclass(frozen=True)
class TrustedNroundExecutionResult:
    """Private rounds are retained for a FUTURE separately approved report."""

    rounds: tuple[CompletedSingleQueryRound, ...] = field(repr=False)
    progress: dict[str, object] = field(repr=False)
    _report_rows: tuple[CanonicalReportEvidence, ...] = field(default=(), repr=False)
    _execution_receipt: dict | None = field(default=None, repr=False)

    def safe_audit(self) -> dict[str, object]:
        return {
            "schema": "sraf_nround_trusted_execution_v1",
            "rounds_completed": len(self.rounds),
            "terminal_reason": self.progress.get("termination", "UNKNOWN"),
            "es_calls_admitted_this_round": self.progress.get(
                "es_calls_admitted_this_round", 0),
            "pages_completed": sum(item.pages_completed for item in self.rounds),
            "technical_round_chains_complete": all(
                item.query_plan_complete for item in self.rounds),
            "report_job": "NOT_INTEGRATED",
            "word_generated": False,
            "live_acceptance": "NOT_TESTED",
        }


@dataclass(frozen=True, repr=False)
class _OrdinaryPITPilot:
    """Explicit private owner-supplied mapping and separate model grants."""
    axis_aspects: tuple[tuple[int, str], ...]
    deadline: float
    authorize_review: Callable = field(repr=False)
    assess: Callable = field(repr=False)
    authorize_plan: Callable = field(repr=False)


def run_trusted_nround(
    *,
    coordinator: AdaptiveRequestCoordinator,
    constraints: QueryConstraints,
    evaluator: RequestWideCoverageEvaluator,
    authorized_indexes: tuple[str, ...],
    es_client: Any,
    semantic_assessor: Callable[[CoverageTarget, PrivateCanonicalEvidence], bool],
    attest_whole_query_scope: Callable[
        [FrozenSingleQueryPlan, CompletedSingleQueryRound], bool,
    ] | None,
    query_for_snippet: str,
    job_scope_binding: WorkerScopeBinding | None = None,
    max_rounds: int = 8,
    page_size: int = 50,
    max_pages: int = 20,
    request_timeout_seconds: int = 20,
    max_semantic_checks_per_round: int = 512,
    checkpoint_sink: Callable[[dict[str, object]], bool] | None = None,
    _observation_capture: DeepAttemptCapture | None = None,
    _batch_limits: SemanticBatchLimits | None = None,
    _batch_authorize: Callable[..., bool] | None = None,
    _batch_call: Callable[..., str] | None = None,
    _handoff_reuse_targets: Callable[..., frozenset[int]] | None = None,
    _ordinary_pit_pilot: _OrdinaryPITPilot | None = None,
) -> TrustedNroundExecutionResult:
    """Execute bounded real client calls but NEVER claim independent RBAC.

    An outer trusted Worker must first bind tenant authorization, permitted
    indexes, immutable date constraints and *all* intended ES query branches.
    This first phase supports only one canonical branch per round. The
    attestor must reject a question requiring other branches, and must
    independently verify the actual submitted plan against that requirement.
    Its True is a caller's assertion, not cryptographic proof.
    """
    if (type(coordinator) is not AdaptiveRequestCoordinator
            or type(constraints) is not QueryConstraints
            or type(evaluator) is not RequestWideCoverageEvaluator
            or coordinator._constraints is not constraints
            or evaluator._constraints is not constraints
            or (_batch_limits is None and not callable(semantic_assessor))
            or (_batch_limits is None and (_batch_authorize is not None or _batch_call is not None))
            or (_batch_limits is not None and (
                type(_batch_limits) is not SemanticBatchLimits
                or not callable(_batch_authorize) or not callable(_batch_call)
                or semantic_assessor is not None or job_scope_binding is None
                or _observation_capture is not None))  # legacy scalar comparison schema
            or (_handoff_reuse_targets is not None and (
                _batch_limits is None or not callable(_handoff_reuse_targets)
                or coordinator._arc_deep_semantic_reuse_enabled is not True))
            or (job_scope_binding is None and
                not callable(attest_whole_query_scope))
            or (job_scope_binding is not None and (
                type(job_scope_binding) is not WorkerScopeBinding
                or attest_whole_query_scope is not None
                or job_scope_binding._constraints is not constraints
                or job_scope_binding._coordinator is not coordinator
                or job_scope_binding._authorized_indexes != authorized_indexes))
            or type(query_for_snippet) is not str
            or not 0 < len(query_for_snippet) <= 2048
            or (checkpoint_sink is not None and
                not callable(checkpoint_sink))
            or type(max_rounds) is not int
            or not 1 <= max_rounds <= 8
            or coordinator.safe_progress()["phase"] != "CREATED"):
        raise TrustedNroundExecutionError("invalid_trusted_nround_context")

    pilot = _ordinary_pit_pilot
    if pilot is not None:
        try:
            mapping = pilot.axis_aspects
            lexical = coordinator._lexical_strategy
            groups = [set(g) for g in lexical.term_groups]
            anchor = derive_explicit_question_anchor(constraints.question, groups)
            labels = tuple(t.label for t in evaluator.targets if t.kind == "aspect")
            if (type(pilot) is not _OrdinaryPITPilot
                    or job_scope_binding is None or _batch_limits is not None
                    or _observation_capture is not None
                    or coordinator._cooperative_requested
                    or coordinator._planner._arc_deep_hint_enabled
                    or coordinator._arc_deep_evidence_relax_enabled
                    or coordinator._arc_deep_semantic_reuse_enabled
                    or coordinator._arc_deep_semantic_rank_enabled
                    or coordinator._arc_deep_report_tighten_enabled
                    or constraints.keyword_policy != "flexible"
                    or len(constraints.allowed_indexes) != 1
                    or anchor is None
                    or type(mapping) is not tuple or not 1 <= len(mapping) <= 7
                    or any(type(pair) is not tuple or len(pair) != 2
                           or type(pair[0]) is not int or not 0 <= pair[0] < len(groups)
                           or pair[0] == anchor.axis_index
                           or type(pair[1]) is not str or labels.count(pair[1]) != 1
                           for pair in mapping)
                    or len({a for a, _ in mapping}) != len(mapping)
                    or len({label for _, label in mapping}) != len(mapping)
                    or type(pilot.deadline) not in (int, float)
                    or not math.isfinite(pilot.deadline)
                    or not all(callable(x) for x in
                               (pilot.authorize_review, pilot.assess, pilot.authorize_plan))):
                raise ValueError
        except Exception:
            raise TrustedNroundExecutionError("invalid_ordinary_pit_pilot") from None

    completed: list[CompletedSingleQueryRound] = []
    report_rows: dict[tuple[str, str], CanonicalReportEvidence] = {}
    report_chars = 0
    # One request only: no raw passage, target text or persistent/global cache.
    # Store positive exact verdicts from completed prior rounds only.
    positive_semantic_keys: set[tuple[str, str, int, str]] = set()
    reuse_capacity = 4096

    def reuse_enabled():
        return (coordinator._arc_deep_semantic_reuse_enabled is True
                and hint_scope_enabled())

    def a6_enabled():
        return (coordinator._arc_deep_evidence_relax_enabled is True
                and constraints.keyword_policy == "flexible"
                and hint_scope_enabled() and arc_shadow_enabled("SRAF_ARC_RELAX"))

    a6_child = None
    # A rejected zero-strict takeover gets one ordinary builder round if
    # the normal planner/budget admits it. Never buy an extra round here.
    a6_baseline_next = False
    next_plan: BoundNextRoundPlan | None = None
    frozen = None
    # Separate optional shadow accounting; original ES/planner admission,
    # authorization, and generation-reserved deadline remain authoritative.
    from .arc_deep_frequency_transport import deep_frequency_enabled
    from .arc_deep_rank_receipt import DeepRoundRankReceipt
    from .arc_deep_review import deep_review_enabled, observe_deep_review

    review_binding = (job_scope_binding if deep_review_enabled()
                      and job_scope_binding is not None
                      and job_scope_binding._check_review_egress is not None else None)

    frequency_binding = (job_scope_binding if deep_frequency_enabled()
                         and job_scope_binding is not None
                         and job_scope_binding._check_frequency_scope is not None else None)
    if pilot is not None and (review_binding is not None or frequency_binding is not None):
        raise TrustedNroundExecutionError("incompatible_ordinary_pit_pilot")
    # Use the parent request's own clock/deadline, never create a fresh
    # relative deadline per round or mix a test clock with wall time.
    arc_budget = ArcRequestBudget(
        model_window_guard=coordinator._budget.optional_model_window_open,
    ) if (
        pilot is not None or arc_shadow_enabled("SRAF_ARC_GROUP_FREQUENCY") or frequency_binding is not None
        or review_binding is not None or a6_enabled()
        or (coordinator._planner._arc_deep_hint_enabled is True
            and arc_shadow_enabled("SRAF_ARC_STRATEGY")
            and (arc_shadow_enabled("SRAF_ARC_TIGHTEN") or arc_shadow_enabled("SRAF_ARC_RELAX")))
    ) else None

    def _persist_checkpoint() -> None:
        # This only emits coordinator-created, count-only safe progress;
        # callback MUST atomically fence it against the actual persisted
        # Report Job and N-round lease, and MUST return literal True.
        if checkpoint_sink is None:
            return
        try:
            snapshot = deepcopy(coordinator.safe_progress())
            if (type(snapshot) is not dict
                    or snapshot.get("schema") !=
                       "sraf_nround_coordinator_progress_v1"
                    or checkpoint_sink(snapshot) is not True):
                raise TrustedNroundExecutionError("nround_checkpoint_write_denied")
        except Exception:
            # A completed round may have reached TERMINAL/SUFFICIENT before
            # the durable sink failed. Ordinary cancel() is a no-op once
            # terminal, so explicitly revoke that stale report readiness.
            coordinator.revoke_unpersisted_report_readiness()
            raise TrustedNroundExecutionError("nround_checkpoint_write_denied") from None

    measurement_token, measurement = begin_measurement(
        coordinator, evaluator=evaluator, capture=_observation_capture)
    measurement_status = "failed"
    try:
        if not coordinator.start():
            raise TrustedNroundExecutionError("first_round_not_admitted")
        _persist_checkpoint()
        for _ in range(max_rounds):
            progress = coordinator.safe_progress()
            if progress["phase"] != "SEARCHING":
                raise TrustedNroundExecutionError("unexpected_round_phase")
            frozen = FrozenSingleQueryPlan(
                coordinator=coordinator,
                constraints=constraints,
                authorized_indexes=authorized_indexes,
                round_number=progress["round"],
                next_round_plan=next_plan,
                _owner_binding_token=(
                    job_scope_binding._binding_token
                    if job_scope_binding is not None else None
                ),
            )
            lexical_strategy = coordinator._active_lexical_strategy(
                frozen.round_number, next_plan)
            # The scoped path verifies the actual claimed job's owner and
            # allowed-index policy BEFORE opening a PIT. Legacy callback
            # mode exists only for isolated compatibility tests.
            if job_scope_binding is not None:
                job_scope_binding.preflight(frozen)
            rank_receipts = []
            ordinary_advice = None
            ordinary_stamp = None
            ordinary_attempt = (pilot is not None and frozen.round_number < max_rounds
                                and coordinator._budget.next_strategy_available(frozen.round_number)
                                and pilot.deadline - monotonic() >= 25
                                and coordinator._budget.optional_model_window_open())
            with bind_arc_budget((arc_budget, frozen.round_number) if arc_budget is not None else None):
                fetched = execute_single_frozen_query(
                    plan=frozen, client=es_client, page_size=page_size,
                    max_pages=max_pages,
                    request_timeout_seconds=request_timeout_seconds,
                    **({"_ordinary_pit_capture": job_scope_binding} if ordinary_attempt else {}),
                    **({"frequency_binding": frequency_binding,
                        "frequency_receipts": rank_receipts} if frequency_binding is not None else {}),
                )
            if (fetched.request_wide_attested is not False
                    or fetched.query_plan_complete is not True):
                raise TrustedNroundExecutionError("untrusted_query_receipt")
            # Record charged ES operations before the more expensive
            # private semantic/LLM work; no raw hits enter the sink.
            _persist_checkpoint()
            # This is intentionally an EXTERNAL proof requirement. No
            # source-candidate count or PIT-page success alone can assert
            # whole-question scope completeness. Strictly boolean True.
            if job_scope_binding is not None:
                attested = job_scope_binding.attest(frozen, fetched)
            else:
                attested = attest_whole_query_scope(frozen, fetched)
            if attested is not True:
                raise TrustedNroundExecutionError("query_scope_not_attested")
            if coordinator._active_lexical_strategy(frozen.round_number, next_plan) is not lexical_strategy:
                raise TrustedNroundExecutionError("lexical_strategy_changed")
            if (coordinator.safe_progress()["phase"] != "SEARCHING"
                    or coordinator.safe_progress()["round"] != frozen.round_number):
                raise TrustedNroundExecutionError("query_scope_changed")
            remaining = coordinator._budget.snapshot()
            if remaining.remaining_seconds <= remaining.generation_reserve_seconds:
                raise TrustedNroundExecutionError("retrieval_deadline_expired")

            deep_rank_frequency = None
            if len(rank_receipts) == 1 and type(rank_receipts[0]) is DeepRoundRankReceipt:
                deep_rank_frequency = rank_receipts[0].consume(
                    plan=frozen, binding=frequency_binding, fetched=fetched)
            rank_receipts.clear()
            # Same original immutable scope and canonical Event/Timeline date
            # validity. The grant cannot invent passage/source pairs; it only
            # accepts a separate trusted semantic assessor's boolean verdict.
            staged_semantic_keys: set[tuple[str, str, int, str]] = set()
            batch_reuse_receipt = None
            batch_plan_counts = None
            batch_dispatch_counts = None
            batch_attempts = batch_input_bytes = batch_elapsed_ms = 0
            batch_output_bytes = 0
            batch_claims_before = coordinator._budget.semantic_batches_claimed

            def semantic_key(target, evidence, pair):
                index = next(i for i, item in enumerate(evaluator.targets) if item is target)
                return (*pair, index, _digest((target.kind, target.label, evidence.text,
                        evidence.date_iso, evidence.matched_event_times, evidence.event_ids)))
            def guarded_semantic_assessor(
                target: CoverageTarget, evidence: PrivateCanonicalEvidence,
                pair=None,
            ) -> bool:
                # Check BEFORE EVERY provider callback, not merely after
                # all witnesses: a cancelled/expired request must never
                # initiate more paid LLM calls for remaining passages.
                status = coordinator.safe_progress()
                budget = coordinator._budget.snapshot()
                if (status["phase"] != "SEARCHING"
                        or status["round"] != frozen.round_number
                        or budget.remaining_seconds <=
                           budget.generation_reserve_seconds):
                    raise TrustedNroundExecutionError(
                        "semantic_callback_not_admissible")
                if job_scope_binding is not None:
                    # The PIT attestation is not a lifetime owner/RBAC grant:
                    # revalidate actual persisted Job and policies immediately
                    # before each potentially paid semantic/LLM witness.
                    job_scope_binding.recheck_semantic_authorization(frozen)
                    # Policies may block (e.g. SQLite/central RBAC) while
                    # the request is cancelled or retrieval reserve expires.
                    # Never purchase the provider call on a stale pre-policy
                    # phase/deadline snapshot; this second preflight is vital.
                    status = coordinator.safe_progress()
                    budget = coordinator._budget.snapshot()
                    if (status["phase"] != "SEARCHING"
                            or status["round"] != frozen.round_number
                            or budget.remaining_seconds <=
                               budget.generation_reserve_seconds):
                        raise TrustedNroundExecutionError(
                            "semantic_authorization_expired")
                if coordinator._active_lexical_strategy(frozen.round_number, next_plan) is not lexical_strategy:
                    raise TrustedNroundExecutionError("lexical_strategy_changed")
                key = None
                if pair is not None and reuse_enabled():
                    # Include all exact private assessor input fields, not only
                    # the canonical digest (which normalizes temporal ordering).
                    key = semantic_key(target, evidence, pair)
                elif pair is not None:
                    positive_semantic_keys.clear()
                    staged_semantic_keys.clear()
                reused = key is not None and key in positive_semantic_keys
                verdict = (True if reused else measured_semantic_callback(
                    coordinator, semantic_assessor, target, evidence))
                if job_scope_binding is not None:
                    # Revocation during a provider call cannot undo that IO,
                    # but must prevent the remaining witnesses and handoff.
                    job_scope_binding.recheck_semantic_authorization(frozen)
                # An in-flight provider call cannot be forcibly cancelled
                # here, but another call must not start after it expires
                # or the coordinator is cancelled.
                status = coordinator.safe_progress()
                budget = coordinator._budget.snapshot()
                if (status["phase"] != "SEARCHING"
                        or status["round"] != frozen.round_number
                        or budget.remaining_seconds <=
                           budget.generation_reserve_seconds):
                    raise TrustedNroundExecutionError(
                        "semantic_callback_expired")
                if coordinator._active_lexical_strategy(frozen.round_number, next_plan) is not lexical_strategy:
                    raise TrustedNroundExecutionError("lexical_strategy_changed")
                if key is not None:
                    if not reuse_enabled():
                        positive_semantic_keys.clear()
                        staged_semantic_keys.clear()
                        # Do not accept a cached result if its permission
                        # vanished during authorization checks. Fail closed
                        # rather than buy a second unplanned callback.
                        if reused:
                            raise TrustedNroundExecutionError("semantic_reuse_scope_revoked")
                    elif reused:
                        note_semantic_reuse(coordinator, target)
                    elif verdict is True and len(staged_semantic_keys) < reuse_capacity:
                        staged_semantic_keys.add(key)
                return verdict

            batch_assessor = None
            if _batch_limits is not None:
                source_map = dict(zip(_es_source_keys(list(fetched.hits)),
                                      ((hit["_index"], hit["_id"]) for hit in fetched.hits)))

                def check_batch_live():
                    job_scope_binding.recheck_semantic_authorization(frozen)
                    state = coordinator.safe_progress()
                    snapshot = coordinator._budget.snapshot()
                    if ((a6_scope is not None and not a6_enabled())
                            or state["phase"] != "SEARCHING"
                            or state["round"] != frozen.round_number
                            or snapshot.remaining_seconds <= snapshot.generation_reserve_seconds
                            or coordinator._active_lexical_strategy(frozen.round_number, next_plan)
                               is not lexical_strategy):
                        raise TrustedNroundExecutionError("semantic_batch_scope_expired")

                def authorize_batch(batch, rows):
                    check_batch_live()
                    sources = tuple(sorted({source_map[pair[1]] for pair, _ in rows}))
                    if _batch_authorize(batch, rows, sources, BATCH_SYSTEM_PROMPT) is not True:
                        return False
                    check_batch_live()
                    return True

                def call_batch(prompt, *, system_prompt):
                    check_batch_live()
                    timeout = coordinator._budget.claim_semantic_batch(frozen.round_number)
                    if timeout < 1:
                        raise TrustedNroundExecutionError("semantic_batch_budget_denied")
                    nonlocal batch_attempts, batch_input_bytes, batch_output_bytes, batch_elapsed_ms
                    batch_attempts += 1
                    batch_input_bytes += len(prompt.encode("utf-8")) + len(system_prompt.encode("utf-8"))
                    started = monotonic_ns()
                    try:
                        raw = _batch_call(prompt, system_prompt=system_prompt, timeout=timeout)
                        if batch_output_bytes is not None:
                            if type(raw) is not str:
                                batch_output_bytes = None
                            else:
                                try:
                                    batch_output_bytes += len(raw.encode("utf-8"))
                                except UnicodeError:
                                    batch_output_bytes = None
                        return raw
                    except BaseException:
                        batch_output_bytes = None
                        raise
                    finally:
                        batch_elapsed_ms += max(0, monotonic_ns() - started) // 1000000

                def observe_batch(rows, planned, attempts, fresh, reused):
                    nonlocal batch_plan_counts
                    if batch_plan_counts is None:
                        batch_plan_counts = (rows, planned, attempts, fresh, reused)
                    else:
                        old_rows, old_planned, old_attempts, old_fresh, old_reused = batch_plan_counts
                        batch_plan_counts = (old_rows + rows, old_planned + planned,
                            old_attempts + attempts, tuple(x+y for x,y in zip(old_fresh, fresh)),
                            tuple(x+y for x,y in zip(old_reused, reused)))

                def observe_dispatch(*counts):
                    nonlocal batch_dispatch_counts
                    batch_dispatch_counts = (counts if batch_dispatch_counts is None else
                        tuple(x+y for x,y in zip(batch_dispatch_counts, counts)))

                def reuse_batch_targets(targets, row):
                    pair, evidence = row
                    if not reuse_enabled():
                        positive_semantic_keys.clear()
                        staged_semantic_keys.clear()
                        return frozenset()
                    # Verify identity, not just label equality; freshly
                    # canonicalized pair includes exact ES source digest.
                    if targets is not evaluator.targets or pair[1] not in source_map:
                        raise TrustedNroundExecutionError("semantic_batch_reuse_identity")
                    existing = frozenset(i for i, target in enumerate(targets)
                                         if semantic_key(target, evidence, pair) in positive_semantic_keys)
                    if _handoff_reuse_targets is None:
                        return existing
                    check_batch_live()
                    prior = _handoff_reuse_targets(targets, row, source_map[pair[1]])
                    check_batch_live()
                    if (type(prior) is not frozenset
                            or any(type(i) is not int or not 0 <= i < len(targets) for i in prior)):
                        raise TrustedNroundExecutionError("handoff_semantic_reuse_identity")
                    return existing | prior

                def remember_batch(targets, rows, verdicts, reused_masks):
                    nonlocal batch_reuse_receipt
                    check_batch_live()
                    if not reuse_enabled():
                        positive_semantic_keys.clear()
                        staged_semantic_keys.clear()
                        if any(reused_masks):
                            raise TrustedNroundExecutionError("semantic_reuse_scope_revoked")
                    else:
                        for (pair, evidence), indices, mask in zip(rows, verdicts, reused_masks):
                            if mask and not mask <= reuse_batch_targets(targets, (pair, evidence)):
                                raise TrustedNroundExecutionError("semantic_reuse_scope_revoked")
                            for index in sorted(mask):
                                note_semantic_reuse(coordinator, targets[index])
                            # Stage only newly confirmed positive decisions.
                            for index in sorted(indices - mask):
                                if len(staged_semantic_keys) < reuse_capacity:
                                    staged_semantic_keys.add(semantic_key(targets[index], evidence, pair))
                    full = sum(len(mask) == len(targets) for mask in reused_masks)
                    reused = sum(map(len, reused_masks))
                    wave_receipt = {
                        "canonical_rows": len(rows),
                        "reused_rows": full,
                        "partially_reused_rows": sum(0 < len(mask) < len(targets) for mask in reused_masks),
                        "fresh_rows": len(rows) - full,
                        "positive_verdicts_reused": reused,
                        "fresh_logical_checks": len(rows) * len(targets) - reused,
                    }
                    if batch_reuse_receipt is None:
                        batch_reuse_receipt = wave_receipt
                    else:
                        batch_reuse_receipt = {k: batch_reuse_receipt[k] + v
                                               for k, v in wave_receipt.items()}

                batch_assessor = BatchSemanticAssessor(
                    _batch_limits, authorize_batch, call_batch,
                    _observe_completed=observe_batch, _observe_dispatch=observe_dispatch,
                    **({"_reuse_targets": reuse_batch_targets, "_remember": remember_batch}
                       if coordinator._arc_deep_semantic_reuse_enabled is True else {}))

            # Reserve BOTH bounded scans atomically before semantic work.
            # Revalidation must not compete with unrelated ARC diagnostics.
            a6_scope = None
            suppress_a6 = a6_baseline_next
            a6_baseline_next = False
            if (not suppress_a6 and a6_enabled() and arc_budget is not None
                    and len(constraints.required_entities) == 1):
                anchor = derive_explicit_question_anchor(constraints.question,
                                                         [set(g) for g in lexical_strategy.term_groups])
                if (anchor is not None and normalize_for_match(anchor.literal) ==
                        normalize_for_match(constraints.required_entities[0])
                        and any(target.kind == "aspect" for target in evaluator.targets)
                        and max_semantic_checks_per_round >= 3 * len(evaluator.targets)):
                    units = ArcUnits(slices=2, hits=2 * A6_MAX_HITS,
                                     rows=2 * A6_MAX_ROWS, chars=2 * A6_MAX_CHARS)
                    if arc_budget.reserve(frozen.round_number, units):
                        a6_child = ArcRequestBudget(request_limit=units, round_limit=units)
                        a6_scope = (a6_child, frozen.round_number)
                        facet_plan = evaluator._a6_facet_plan(
                            previous_round=frozen.round_number - 1,
                            groups=[set(g) for g in lexical_strategy.term_groups],
                            source_keys=_es_source_keys(list(fetched.hits)),
                            row_capacity=max_semantic_checks_per_round // len(evaluator.targets))
                        if facet_plan is not None:
                            a6_scope += (facet_plan,)
            with bind_arc_budget((arc_budget, frozen.round_number) if arc_budget is not None else None):
                grant = prepare_private_semantic_grant(
                    constraints=constraints,
                    evaluator=evaluator,
                    es_hits=list(fetched.hits),
                    term_groups=[set(x) for x in lexical_strategy.term_groups],
                    effective_terms=list(lexical_strategy.effective_terms),
                    query_for_snippet=query_for_snippet,
                    complete=True,
                    assessor=guarded_semantic_assessor if batch_assessor is None else None,
                    **({"_batch_assessor": batch_assessor,
                        "_batch_remaining_calls": lambda: coordinator._budget.remaining_semantic_batch_calls}
                       if batch_assessor is not None else {}),
                    max_semantic_checks=max_semantic_checks_per_round,
                    **({"_arc_deep_a6_scope": a6_scope} if a6_scope is not None else {}),
                    **({"_arc_a6_conditional_scope": lambda: (
                        coordinator._arc_deep_a6_conditional_semantics_enabled is True
                        and a6_enabled())}
                       if a6_scope is not None
                       and coordinator._arc_deep_a6_conditional_semantics_enabled is True else {}),
                    **({"_arc_semantic_rank_enabled": True}
                       if coordinator._arc_deep_semantic_rank_enabled is True else {}),
                    **({"_pair_assessor": guarded_semantic_assessor}
                       if coordinator._arc_deep_semantic_reuse_enabled is True
                       and batch_assessor is None else {}),
                    **({"deep_rank_frequency": deep_rank_frequency} if deep_rank_frequency is not None else {}),
                )
            if ordinary_attempt:
                # Main canonical grant already obtained, but no ledger commit
                # yet. Optional review is not a semantic witness. Detect raw
                # mutation even if the advisory callback itself abstains.
                ordinary_stamp = _fingerprint(fetched.hits)
                if ordinary_stamp is not None:
                    # The existing grant can already prove every target's
                    # evidence/source minimum from this round alone. In that
                    # case a local planning advisory cannot be needed; omit
                    # only the optional joint review. Keep the owner and raw
                    # receipt checks and the independent canonical commit.
                    if not grant._sufficient_from_current_grant(evaluator):
                        with bind_arc_budget((arc_budget, frozen.round_number)):
                            _, ordinary_advice = review_bound_ordinary_pit(
                                binding=job_scope_binding, plan=frozen, receipt=fetched,
                                query_for_snippet=query_for_snippet,
                                axes=tuple(a for a, _ in pilot.axis_aspects),
                                min_evidence=evaluator._min_evidence,
                                min_sources=evaluator._min_sources, deadline=pilot.deadline,
                                authorize=pilot.authorize_review, assess=pilot.assess)
                    job_scope_binding.recheck_semantic_authorization(frozen)
                    if _fingerprint(fetched.hits) != ordinary_stamp:
                        raise TrustedNroundExecutionError("ordinary_pit_receipt_mutated")
            try:
                if review_binding is not None:
                    with bind_arc_budget((arc_budget, frozen.round_number)):
                        observe_deep_review(plan=frozen, binding=review_binding,
                                            fetched=fetched, grant=grant)
            finally:
                if job_scope_binding is not None:
                    job_scope_binding.clear_optional_review_sources(frozen)
            if batch_assessor is not None:
                check_batch_live()
                if (batch_reuse_receipt is not None and batch_reuse_receipt["positive_verdicts_reused"]
                        and not reuse_enabled()):
                    raise TrustedNroundExecutionError("semantic_reuse_scope_revoked")
            if review_binding is not None:
                # Independent review-egress denial alone is optional, but
                # revocation of the underlying owner/index/branch policy
                # during the extra callback must still block main coverage.
                review_binding.recheck_semantic_authorization(frozen)
            remaining = coordinator._budget.snapshot()
            if remaining.remaining_seconds <= remaining.generation_reserve_seconds:
                raise TrustedNroundExecutionError("semantic_assessment_over_deadline")
            if a6_scope is not None:
                if not a6_enabled():
                    raise TrustedNroundExecutionError("a6_scope_revoked")
                if job_scope_binding is not None:
                    job_scope_binding.recheck_semantic_authorization(frozen)
                # Live policy callbacks can block or revoke the pilot.
                status = coordinator.safe_progress()
                remaining = coordinator._budget.snapshot()
                if (not a6_enabled() or status["phase"] != "SEARCHING"
                        or status["round"] != frozen.round_number
                        or remaining.remaining_seconds <= remaining.generation_reserve_seconds):
                    raise TrustedNroundExecutionError("a6_final_authorization_expired")
            with bind_arc_budget((arc_budget, frozen.round_number) if arc_budget is not None else None):
                record = coordinator.complete_round(
                    list(fetched.hits),
                    query_for_snippet=query_for_snippet,
                    complete=True,
                    # The trusted attestor explicitly approved this exact
                    # active frozen query after full PIT page-chain completion.
                    request_wide_attested=True,
                    coverage_evaluator=evaluator,
                    coverage_witnesses=grant.witnesses,
                    semantic_verifier=grant.semantic_verifier,
                    _expected_lexical_strategy=lexical_strategy,
                    **({"_arc_deep_a6_scope": a6_scope,
                        "_arc_deep_expected_observation": grant.observation,
                        "_arc_deep_expected_a6_pairs": grant._arc_a6_pairs}
                       if a6_scope is not None else {}),
                )
            for row in grant._report_rows:
                previous = report_rows.get(row.pair)
                if previous is not None:
                    if previous.doc_id != row.doc_id:
                        raise TrustedNroundExecutionError("ambiguous_report_source")
                    continue
                report_chars += len(row.passage.text) + len(row.title) + len(row.subject)
                if len(report_rows) >= 4096 or report_chars > 2_000_000:
                    raise TrustedNroundExecutionError("report_evidence_capacity_exceeded")
                report_rows[row.pair] = row
            completed.append(fetched)
            _persist_checkpoint()
            if a6_child is not None:
                a6_child.seal()
                a6_child = None
            if grant._arc_a6_pairs:
                approved_candidates = sum(
                    row.pair in grant._arc_a6_pairs for row in grant._report_rows)
                a6_baseline_next = (grant.observation._arc_zero_strict_takeover
                                    and approved_candidates == 0)
                dynamic_plan = a6_scope[2] if len(a6_scope) == 3 else None
                if (dynamic_plan is not None and dynamic_plan.initial_zero_only
                        and not grant.observation._arc_zero_strict_takeover):
                    dynamic_plan = None
                try:
                    _LOG.warning("SRAF_ARC_DEEP_A6_ADMISSION=%s", json.dumps({
                        "schema": "sraf_arc_deep_a6_admission_v1",
                        "scope": "completed_attested_round_not_causal",
                        "round": record.number,
                        "allocation": ("initial_zero" if dynamic_plan is not None
                                       and dynamic_plan.initial_zero_only
                                       else "prior_facet_deficits" if dynamic_plan is not None
                                       else "low_count"),
                        "planned_facet_count": len(dynamic_plan.targets) if dynamic_plan is not None else 0,
                        "canonical_added_candidates": len(grant._arc_a6_pairs),
                        "semantically_tested_candidates": grant._arc_a6_tested_count,
                        "semantic_candidate_test_budget": grant._arc_a6_test_budget,
                        "skipped_candidate_budget": grant._arc_a6_budget_skipped,
                        "skipped_no_current_target_gain": (len(grant._arc_a6_pairs)
                            - grant._arc_a6_tested_count - grant._arc_a6_budget_skipped),
                        "semantically_approved_candidates": approved_candidates,
                        **({"conditional_witness_checks_omitted": sum(grant._arc_a6_conditional_skips)}
                           if grant._arc_a6_conditional_skips else {}),
                        "zero_strict_takeover": grant.observation._arc_zero_strict_takeover,
                        "baseline_next_if_admitted": a6_baseline_next,
                    }, sort_keys=True, separators=(",", ":")))
                except Exception:
                    pass
            if reuse_enabled():
                # Publish only after full round verification and required
                # checkpoint. Bound memory independently of number of rounds.
                room = reuse_capacity - len(positive_semantic_keys)
                positive_semantic_keys.update(
                    sorted(staged_semantic_keys - positive_semantic_keys)[:room])
            else:
                positive_semantic_keys.clear()
            staged_semantic_keys.clear()
            if batch_reuse_receipt is not None:
                try:
                    _LOG.warning("SRAF_ARC_DEEP_BATCH_REUSE=%s", json.dumps({
                        "round": record.number, **batch_reuse_receipt,
                        "omitted_optional_rows": len(grant._arc_a6_pairs) - grant._arc_a6_tested_count,
                        "batch_calls_claimed": coordinator._budget.semantic_batches_claimed - batch_claims_before,
                        "scope": "completed_attested_same_request_round",
                        "provider_llm_calls": None, "prompt_tokens": None,
                    }, sort_keys=True, separators=(",", ":")))
                except Exception:
                    pass
            batch_cost = None
            if batch_plan_counts is not None:
                rows, planned, attempted, fresh, reused = batch_plan_counts
                if attempted == batch_attempts == coordinator._budget.semantic_batches_claimed - batch_claims_before:
                    batch_cost = DeepBatchRoundCost(rows, planned, attempted, batch_input_bytes,
                        batch_output_bytes, batch_elapsed_ms, fresh, reused,
                        omitted_rows=len(grant._arc_a6_pairs) - grant._arc_a6_tested_count)
            approved_a6 = sum(row.pair in grant._arc_a6_pairs for row in grant._report_rows)
            feedback = observe_completed_round(measurement, coordinator=coordinator,
                                    fetched=fetched, record=record, evaluator=evaluator,
                                    conditional_skips=grant._arc_a6_conditional_skips,
                                    batch_mode=batch_assessor is not None, batch_cost=batch_cost,
                                    a6_counts=(len(grant._arc_a6_pairs), grant._arc_a6_tested_count,
                                               approved_a6, grant._arc_a6_budget_skipped),
                                    batch_dispatch=(grant._rank_observation, batch_dispatch_counts))
            if feedback is not None:
                coordinator._attach_round_feedback(feedback)
            progress = coordinator.safe_progress()
            if progress["phase"] == "TERMINAL":
                break
            if progress["phase"] != "ASSESSED":
                raise TrustedNroundExecutionError("unexpected_assessment_phase")
            # Don't purchase a planner slot or admit an unexecutable next
            # round once the narrower operator-level cap is reached.
            if len(completed) >= max_rounds:
                raise TrustedNroundExecutionError("operator_round_cap_reached")
            ordinary_builder = None
            if ordinary_advice is not None and ordinary_stamp is not None:
                goals = {"consider_targeted_search": "focus_remaining_support",
                         "consider_changed_approach": "try_alternative_terms"}
                goal = goals.get(ordinary_advice.reason)
                mapped = dict(pilot.axis_aspects)
                targets = tuple(mapped[a] for a in ordinary_advice.target_axes
                                if a in mapped and mapped[a] in record.missing_aspects)
                if goal is not None and targets:
                    def ordinary_builder(history):
                        if history[-1] is not record:
                            raise ValueError("ordinary_record_not_current")

                        def current():
                            return (pilot.deadline - monotonic() >= 0.001
                                    and coordinator._budget.optional_model_window_open(admission=False)
                                    and _fingerprint(fetched.hits) == ordinary_stamp
                                    and coordinator.safe_progress()["phase"] == "PLANNING"
                                    and coordinator.safe_progress()["round"] == record.number
                                    and coordinator._budget.rounds_started == record.number
                                    and not coordinator._planner._arc_deep_hint_enabled
                                    and not coordinator._planner._cooperative_lexical_enabled)

                        def authorize_prompt(prompt, system):
                            try:
                                if not current():
                                    return False
                                job_scope_binding.recheck_ordinary_planning_authorization(frozen, record)
                                if (not current() or pilot.authorize_plan(
                                        job_scope_binding._job, constraints, history, prompt, system) is not True):
                                    return False
                                job_scope_binding.recheck_ordinary_planning_authorization(frozen, record)
                                return current()
                            except Exception:
                                return False

                        return _OrdinaryPlannerHint(constraints, history, targets, goal,
                                                    authorize_prompt)
            admission = coordinator.plan_next_round(
                **({"_ordinary_hint_builder": ordinary_builder} if ordinary_builder is not None else {}))
            # Persist either the new SEARCHING round or terminal planner
            # stop before starting any further PIT request.
            _persist_checkpoint()
            if not admission.approved:
                break
            if (admission.plan is None
                    or admission.plan is not coordinator._approved_plan):
                raise TrustedNroundExecutionError("untrusted_planner_admission")
            next_plan = admission.plan
        else:
            # The caller's own cap must not turn a still-pending next round
            # into a successful partial multi-round result.
            if coordinator.safe_progress()["phase"] != "TERMINAL":
                raise TrustedNroundExecutionError("operator_round_cap_reached")

        progress = coordinator.safe_progress()
        if (progress["phase"] != "TERMINAL"
                or progress["completed_rounds"] != len(completed)
                or any(not r.query_plan_complete for r in completed)):
            raise TrustedNroundExecutionError("round_execution_unverified")
        result = TrustedNroundExecutionResult(
            rounds=tuple(completed), progress=progress,
            _report_rows=tuple(report_rows.values()) if progress["termination"] == "SUFFICIENT" else (),
            _execution_receipt=(measurement.execution_receipt(progress, batch_mode=_batch_limits is not None)
                                if measurement is not None else None))
        measurement_status = ("completed" if progress["termination"] == "SUFFICIENT"
                              else "cancelled" if progress["termination"] == "CANCELLED" else "failed")
        return result
    except Exception:
        coordinator.revoke_unpersisted_report_readiness()
        coordinator.cancel()
        raise TrustedNroundExecutionError("trusted_nround_execution_failed") from None
    finally:
        positive_semantic_keys.clear()
        if a6_child is not None:
            a6_child.seal()
        try:
            if job_scope_binding is not None and frozen is not None:
                job_scope_binding.clear_optional_review_sources(frozen)
            if arc_budget is not None:
                arc_budget.seal()
        finally:
            finish_measurement(measurement_token, measurement, measurement_status)
