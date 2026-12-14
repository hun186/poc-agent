"""Request-local, NON-PRODUCTION adaptive retrieval coordinator.

A state machine that composes the existing RequestAdmissionBudget, canonical
Evidence ledger and atomic next-round planner gate. It performs NO ES, network,
LLM provider, SQL, Report Job or DOCX IO. Only its caller may run ES using
an independently authorized adapter and return all intended results.

This module does NOT attest ES pages, query DSL, identity, RBAC, completeness,
semantic coverage, cancellation of in-flight calls or persistence. No API or
ReportJobWorker imports this coordinator. Its audit exposes counts only.
"""
from __future__ import annotations

from threading import Lock
from dataclasses import dataclass, field, replace
from typing import Any, Callable, TYPE_CHECKING

from agent.arc_mode import arc_shadow_enabled
from .contracts import QueryConstraints, RoundEvidenceSummary, _bounded_text
from .coverage_evaluator import (CoverageTarget, EvidenceFacetWitness,
                                 RequestWideCoverageEvaluator)
from .evidence_ledger import (
    MAX_ROUNDS, RequestWideEvidenceLedger, RoundObservation, observe_canonical_round,
    _es_source_keys,
)
from .next_round_gate import NextRoundAdmission, propose_budgeted_next_round
from .initial_gap_priority import InitialGapPriority
from .planner import BoundNextRoundPlan, _validate_cooperative_lexical, _ExecutedLexical
from .planner import AdaptiveRetrievalPlanner
from .request_budget import RequestAdmissionBudget

if TYPE_CHECKING:
    from .query_preparation import PreparedQueryTerms
from .arc_deep_strategy_shadow import observe_deep_strategy, capture_deep_planner_hint
from .arc_deep_planner_hint import (hint_scope_enabled, DeepRoundFeedback, DeepPlannerHint,
                                    verified_semantic_stagnation, strategy_history_observation)


_PHASES = frozenset((
    "CREATED", "SEARCHING", "ASSESSING", "ASSESSED", "PLANNING", "TERMINAL",
))
_TERMINATIONS = frozenset((
    "NONE", "SUFFICIENT", "CANCELLED", "ROUND_BUDGET_EXHAUSTED",
    "RESOURCE_BUDGET_EXHAUSTED", "SAME_PLAN_SEARCH_INCOMPLETE",
    "REQUEST_LEVEL_ASSESSMENT_REQUIRED", "EVIDENCE_VALIDATION_FAILED",
    "PLANNER_FAILED_CLOSED", "DIMINISHING_RETURNS", "NO_EXPECTED_GAIN",
    "USER_KEYWORDS_LOCKED", "NO_NEW_QUERY_PLAN", "DATE_PARSE_SUSPECTED",
    "INVALID_CONTEXT", "INCONSISTENT_ROUND_HISTORY", "PLANNER_STOPPED",
    "UNTRUSTED_NEXT_ROUND_SCOPE", "LATE_BUDGET_EXHAUSTED",
    "STALE_ROUND_HISTORY", "NO_NEW_STRATEGY",
    "UNTRACKED_QUERY_ADMISSION",
))
_RECOVERABLE_REPORT_STOPS = frozenset((
    "SUFFICIENT", "ROUND_BUDGET_EXHAUSTED", "RESOURCE_BUDGET_EXHAUSTED",
    "DIMINISHING_RETURNS", "NO_EXPECTED_GAIN", "NO_NEW_QUERY_PLAN",
    "USER_KEYWORDS_LOCKED",
))


@dataclass(frozen=True, repr=False)
class _RoundLexicalStrategy:
    """Private request-local snapshot; not a new scope or authorization.

    Legacy rounds preserve asymmetric query/filter inputs. A separately
    admitted cooperative round replaces both from the same bound plan.
    """

    round_number: int
    constraints: QueryConstraints = field(repr=False)
    core_terms: tuple[str, ...]
    optional_terms: tuple[str, ...]
    term_groups: tuple[frozenset[str], ...]
    effective_terms: tuple[str, ...]
    history_terms: tuple[str, ...]
    approved_plan: BoundNextRoundPlan | None = field(repr=False)
    prepared_initial: PreparedQueryTerms | None = field(default=None, repr=False)


class AdaptiveRequestCoordinator:
    """One request's trusted, bounded *accounting* and planning state machine.

    The adapter must explicitly reserve a slot before each ES request, then
    independently enforce scope, original dates, index/RBAC, timeouts and PIT
    consistency. Merely reserving a slot is NOT authorization to run ES.
    """

    def __init__(
        self, *,
        constraints: QueryConstraints,
        term_groups: tuple[tuple[str, ...], ...],
        effective_terms: tuple[str, ...],
        budget: RequestAdmissionBudget,
        planner: AdaptiveRetrievalPlanner,
        _arc_deep_semantic_reuse_enabled: bool = False,
        _arc_deep_semantic_rank_enabled: bool = False,
        _arc_deep_report_tighten_enabled: bool = False,
        _arc_deep_evidence_relax_enabled: bool = False,
        _arc_deep_a6_conditional_semantics_enabled: bool = False,
        _prepared_initial: PreparedQueryTerms | None = None,
        _initial_gap_priority: InitialGapPriority | None = None,
    ) -> None:
        if (type(constraints) is not QueryConstraints
                or type(budget) is not RequestAdmissionBudget
                or type(planner) is not AdaptiveRetrievalPlanner
                or type(_arc_deep_semantic_reuse_enabled) is not bool
                or type(_arc_deep_semantic_rank_enabled) is not bool
                or type(_arc_deep_report_tighten_enabled) is not bool
                or type(_arc_deep_evidence_relax_enabled) is not bool
                or type(_arc_deep_a6_conditional_semantics_enabled) is not bool
                or (_arc_deep_a6_conditional_semantics_enabled and not _arc_deep_evidence_relax_enabled)
                or type(term_groups) is not tuple
                or not 1 <= len(term_groups) <= 32
                or type(effective_terms) is not tuple
                or len(effective_terms) > 64):
            raise ValueError("invalid_adaptive_coordinator_config")
        groups: list[set[str]] = []
        for group in term_groups:
            if type(group) is not tuple or not 1 <= len(group) <= 32:
                raise ValueError("invalid_adaptive_topic_contract")
            checked = {_bounded_text(v, limit=100) for v in group}
            if len(checked) != len(group):
                raise ValueError("duplicate_adaptive_topic_terms")
            groups.append(checked)
        for term in effective_terms:
            _bounded_text(term, limit=100)
        core = constraints.original_core_terms
        if _prepared_initial is not None:
            from .query_preparation import validate_initial_preparation
            validate_initial_preparation(_prepared_initial, constraints)
            window = budget.snapshot()
            if (planner._cooperative_lexical_enabled is not True
                    or _prepared_initial._budget is not budget
                    or budget.rounds_started != 0
                    or window.remaining_seconds <= window.generation_reserve_seconds
                    or term_groups != _prepared_initial.term_groups
                    or effective_terms != _prepared_initial.effective_terms):
                raise ValueError("initial_preparation_unverified")
            core = _prepared_initial.core_terms
        if _initial_gap_priority is not None and (
                type(_initial_gap_priority) is not InitialGapPriority
                or _initial_gap_priority.constraints is not constraints
                or planner._arc_deep_hint_enabled is not True):
            raise ValueError("initial_gap_priority_unverified")
        self._initial_gap_priority = _initial_gap_priority
        self._initial_gap_targets = ()
        self._initial_gap_comparison = None
        self._constraints = constraints
        self._lexical_strategy = _RoundLexicalStrategy(
            round_number=1, constraints=constraints,
            core_terms=core, optional_terms=(),
            term_groups=tuple(frozenset(group) for group in groups),
            effective_terms=effective_terms,
            history_terms=core,
            approved_plan=None, prepared_initial=_prepared_initial,
        )
        self._budget = budget
        self._planner = planner
        self._cooperative_requested = planner._cooperative_lexical_enabled is True
        self._executed_lexical: tuple[_ExecutedLexical, ...] = ()
        self._arc_deep_semantic_reuse_enabled = _arc_deep_semantic_reuse_enabled
        self._arc_deep_semantic_rank_enabled = _arc_deep_semantic_rank_enabled
        self._arc_deep_report_tighten_enabled = _arc_deep_report_tighten_enabled
        self._arc_deep_evidence_relax_enabled = _arc_deep_evidence_relax_enabled
        self._arc_deep_a6_conditional_semantics_enabled = _arc_deep_a6_conditional_semantics_enabled
        self._ledger = RequestWideEvidenceLedger()
        self._arc_hint = None
        self._arc_previous_feedback_hint = None
        self._arc_strategy_history = ()
        self._arc_stagnation_reconsidered = False
        self._lock = Lock()
        self._phase = "CREATED"
        self._terminal_reason = "NONE"
        self._round = 0
        self._es_slots_this_round = 0
        # Retain the exact approved plan object for a later trusted ES adapter.
        # A caller cannot replace it with a same-round plan of its own making.
        self._approved_plan: BoundNextRoundPlan | None = None
        # Guard the opt-in strict single-query executor against repeat claims
        # or an extra query branch silently outside its frozen manifest.
        self._single_query_claimed_round = 0
        self._single_query_claim_token: object | None = None
        # Exact owner-bound preflight is required BEFORE any frozen
        # query claim; no later attestation can retroactively authorize IO.
        self._owner_preflight_round = 0
        self._owner_preflight_token: object | None = None
        self._owner_preflight_execution_token: object | None = None

    @property
    def _groups(self) -> list[set[str]]:
        # Compatibility for rank/frequency callers; no mutable shared groups.
        return [set(group) for group in self._lexical_strategy.term_groups]

    @property
    def _effective(self) -> list[str]:
        return list(self._lexical_strategy.effective_terms)

    @property
    def _search_terms(self) -> tuple[str, ...]:
        return self._lexical_strategy.history_terms

    def _lexical_policy_active(self) -> bool:
        return self._cooperative_requested == (self._planner._cooperative_lexical_enabled is True)

    def _active_lexical_strategy(
        self, round_number: int, plan: BoundNextRoundPlan | None,
    ) -> _RoundLexicalStrategy:
        """Read only the exact admitted snapshot while its round is active."""
        with self._lock:
            strategy = self._lexical_strategy
            if (self._phase != "SEARCHING"
                    or self._round != round_number
                    or self._budget.rounds_started != round_number
                    or strategy.round_number != round_number
                    or strategy.constraints is not self._constraints
                    or strategy.approved_plan is not plan
                    or self._approved_plan is not plan
                    or not self._lexical_policy_active()):
                raise ValueError("untrusted_round_lexical_strategy")
            return strategy

    def _terminate_locked(self, reason: str) -> None:
        self._initial_gap_priority = None
        self._initial_gap_targets = ()
        self._initial_gap_comparison = None
        self._arc_hint = None
        self._arc_previous_feedback_hint = None
        self._arc_strategy_history = ()
        self._phase = "TERMINAL"
        self._approved_plan = None
        self._terminal_reason = (
            reason if reason in _TERMINATIONS else "PLANNER_STOPPED"
        )

    def start(self) -> bool:
        """Admit round one. Does not run the first ES query."""
        with self._lock:
            if self._phase != "CREATED":
                return False
            if not self._budget.admit("round"):
                self._terminate_locked("RESOURCE_BUDGET_EXHAUSTED")
                return False
            self._round = 1
            self._es_slots_this_round = 0
            self._phase = "SEARCHING"
            return True

    def authorize_owner_query_preflight(
        self, round_number: int, *,
        owner_token: object, execution_token: object,
    ) -> bool:
        """Record exact Job owner approval before ES admission, no IO."""
        with self._lock:
            if (type(round_number) is not int
                    or type(owner_token) is not object
                    or type(execution_token) is not object
                    or self._phase != "SEARCHING"
                    or self._round != round_number
                    or self._budget.rounds_started != round_number
                    or self._es_slots_this_round != 0
                    or self._single_query_claimed_round == round_number
                    or self._owner_preflight_round == round_number):
                return False
            self._owner_preflight_round = round_number
            self._owner_preflight_token = owner_token
            self._owner_preflight_execution_token = execution_token
            return True

    def claim_single_query_execution(self, round_number: int, *,
                                     execution_token: object,
                                     owner_token: object | None = None) -> bool:
        """Claim the ONLY supported canonical query branch for this round.

        Does not run or authorize ES: the injected trusted caller must
        independently verify index/tenant RBAC; the transport still reserves
        nonrefundable per-ES-operation slots. Prevent duplicate invocations
        or mixing a prior untracked ES call with a one-branch completion
        receipt. This is a non-production accounting guard.
        """
        with self._lock:
            if (type(round_number) is not int
                    or type(execution_token) is not object
                    or self._phase != "SEARCHING"
                    or self._round != round_number
                    or self._budget.rounds_started != round_number
                    or self._single_query_claimed_round == round_number
                    or self._es_slots_this_round != 0):
                return False
            if self._owner_preflight_round == round_number:
                if (owner_token is not self._owner_preflight_token
                        or execution_token is not
                           self._owner_preflight_execution_token):
                    self._terminate_locked("UNTRACKED_QUERY_ADMISSION")
                    return False
            elif owner_token is not None:
                return False
            self._single_query_claimed_round = round_number
            self._single_query_claim_token = execution_token
            return True

    def admit_es_call(self, *, execution_token: object | None = None) -> bool:
        """Reserve one ES IO; a frozen plan requires its exact opaque token."""
        with self._lock:
            if (self._phase != "SEARCHING"
                    or self._budget.rounds_started != self._round):
                return False
            # Never permit a direct legacy adapter call between owner
            # preflight and exclusive plan claim; that would bypass RBAC.
            if (self._owner_preflight_round == self._round
                    and self._single_query_claimed_round != self._round):
                self._terminate_locked("UNTRACKED_QUERY_ADMISSION")
                return False
            if self._single_query_claimed_round == self._round:
                if execution_token is not self._single_query_claim_token:
                    # A concurrent bypass attempt destroys the exclusive
                    # single-branch proof, even if its ES call was rejected.
                    self._terminate_locked("UNTRACKED_QUERY_ADMISSION")
                    return False
            elif execution_token is not None:
                self._terminate_locked("UNTRACKED_QUERY_ADMISSION")
                return False
            if not self._lexical_policy_active():
                self._terminate_locked("UNTRUSTED_NEXT_ROUND_SCOPE")
                return False
            if not self._budget.admit("es"):
                self._terminate_locked("RESOURCE_BUDGET_EXHAUSTED")
                return False
            self._es_slots_this_round += 1
            return True

    def _admit_optional_frequency(
        self, round_number: int, *, owner_token: object,
        execution_token: object, completed_pages: int,
    ) -> bool:
        """Nonterminal optional accounting, after a trusted complete PIT chain.

        The owner binding must independently authorize the broader count
        scope and check the actual fence. This does not authorize transport
        or count as another canonical page admission.
        """
        with self._lock:
            if (type(round_number) is not int or type(completed_pages) is not int
                    or not 1 <= completed_pages <= 24
                    or type(owner_token) is not object
                    or type(execution_token) is not object
                    or self._phase != "SEARCHING" or self._round != round_number
                    or self._budget.rounds_started != round_number
                    or self._owner_preflight_round != round_number
                    or self._owner_preflight_token is not owner_token
                    or self._owner_preflight_execution_token is not execution_token
                    or self._single_query_claimed_round != round_number
                    or self._single_query_claim_token is not execution_token
                    or self._es_slots_this_round != completed_pages + 1):
                return False
            return self._budget.admit_optional_es(round_number)

    def complete_round(
        self, es_hits: list[dict[str, Any]], *,
        query_for_snippet: str, complete: bool,
        request_wide_attested: bool,
        missing_aspects: tuple[str, ...] = (),
        coverage_sufficient: bool = False,
        coverage_evaluator: RequestWideCoverageEvaluator | None = None,
        coverage_witnesses: tuple[EvidenceFacetWitness, ...] = (),
        semantic_verifier: Callable[[CoverageTarget, EvidenceFacetWitness], bool] | None = None,
        _arc_deep_a6_scope=None,
        _arc_deep_expected_observation: RoundObservation | None = None,
        _arc_deep_expected_a6_pairs: frozenset | None = None,
        _expected_lexical_strategy: _RoundLexicalStrategy | None = None,
    ) -> RoundEvidenceSummary:
        """Consume external ES results with canonical date/topic checks.

        Only a *trusted caller* can attest all planned ES pages/queries.
        With coverage_evaluator, sufficiency and missing aspects MUST derive
        from the canonical, same-call Evidence provenance + trusted semantic
        witness verification; caller-supplied sufficiency is overridden.
        Without an evaluator, preserve the legacy isolated testing contract;
        do NOT use the legacy bool in a production Worker.
        Invalid input terminates fail-closed, no model call or retry.
        """
        with self._lock:
            if (self._phase != "SEARCHING" or
                    self._es_slots_this_round == 0 or
                    self._budget.rounds_started != self._round):
                raise ValueError("round_not_ready_for_assessment")
            strategy = self._lexical_strategy
            if (strategy.round_number != self._round
                    or strategy.constraints is not self._constraints
                    or strategy.approved_plan is not self._approved_plan
                    or not self._lexical_policy_active()
                    or (_expected_lexical_strategy is not None
                        and strategy is not _expected_lexical_strategy)):
                self._terminate_locked("EVIDENCE_VALIDATION_FAILED")
                raise ValueError("untrusted_round_lexical_strategy")
            self._phase = "ASSESSING"
            round_terms = strategy.history_terms
        try:
            if (type(es_hits) is not list
                    or any(type(hit) is not dict or
                           hit.get("_index") not in self._constraints.allowed_indexes
                           for hit in es_hits)):
                raise ValueError("untrusted_es_index")
            event_window = self._constraints.event_date
            local_diagnostics = ({} if coverage_evaluator is not None
                                 and self._planner._arc_deep_hint_enabled is True else None)
            a6_pairs = set()
            if _arc_deep_a6_scope is not None and (
                    self._arc_deep_evidence_relax_enabled is not True
                    or coverage_evaluator is None or not hint_scope_enabled()
                    or not complete or not request_wide_attested
                    or self._constraints.keyword_policy != "flexible"
                    or type(_arc_deep_expected_observation) is not RoundObservation
                    or type(_arc_deep_expected_a6_pairs) is not frozenset):
                raise ValueError("untrusted_a6_replay")
            if _arc_deep_a6_scope is not None and len(_arc_deep_a6_scope) == 3:
                plan = _arc_deep_a6_scope[2]
                if coverage_evaluator._a6_facet_plan(
                        previous_round=self._round - 1,
                        groups=[set(group) for group in strategy.term_groups],
                        source_keys=_es_source_keys(es_hits),
                        row_capacity=plan.row_capacity) != plan:
                    raise ValueError("a6_prior_deficit_plan_mismatch")
            observation = observe_canonical_round(
                es_hits,
                date_from=event_window.start,
                date_to=event_window.end,
                term_groups=[set(group) for group in strategy.term_groups],
                effective_terms=list(strategy.effective_terms),
                query_for_snippet=query_for_snippet,
                original_question=self._constraints.question,
                complete=complete,
                **({"_arc_deep_local_diagnostics": local_diagnostics}
                   if local_diagnostics is not None else {}),
                **({"_arc_deep_a6_scope": _arc_deep_a6_scope, "_private_a6_pairs": a6_pairs}
                   if _arc_deep_a6_scope is not None else {}),
                **({"_arc_deep_pressure_observation": True}
                   if local_diagnostics is not None and complete is True
                   and request_wide_attested is True
                   and self._constraints.keyword_policy == "flexible"
                   and hint_scope_enabled() else {}),
            )
            def check_a6_commit_window():
                if _arc_deep_a6_scope is not None:
                    remaining = self._budget.snapshot()
                    if (not hint_scope_enabled() or not arc_shadow_enabled("SRAF_ARC_RELAX")
                            or remaining.remaining_seconds <= remaining.generation_reserve_seconds):
                        raise ValueError("a6_replay_window_expired")
            if _arc_deep_a6_scope is not None and (
                    observation != _arc_deep_expected_observation
                    or a6_pairs != _arc_deep_expected_a6_pairs):
                raise ValueError("a6_replay_mismatch")
            check_a6_commit_window()
            if coverage_evaluator is not None:
                if (type(coverage_evaluator) is not RequestWideCoverageEvaluator
                        or coverage_evaluator._constraints is not self._constraints):
                    raise ValueError("untrusted_coverage_scope")
                # Unavailable semantic verification is NOT a mere missing
                # Evidence aspect: never buy another LLM/ES round when the
                # required independent verifier is missing, including when
                # zero verified Evidence witnesses were observed.
                if not callable(semantic_verifier):
                    raise ValueError("semantic_verifier_required")
                assessed = coverage_evaluator.assess_round(
                    round_number=self._round, observation=observation,
                    witnesses=coverage_witnesses,
                    semantic_verifier=semantic_verifier,
                    request_wide_attested=request_wide_attested,
                )
                missing_aspects = assessed.missing_aspects
                coverage_sufficient = assessed.coverage_sufficient
                request_wide_attested = assessed.request_wide_attested
            elif coverage_witnesses or semantic_verifier is not None:
                # Never silently ignore assessment inputs in the old path.
                raise ValueError("coverage_evaluator_required")
            with self._lock:
                if (self._phase != "ASSESSING"
                        or self._lexical_strategy is not strategy
                        or not self._lexical_policy_active()):
                    raise ValueError("round_was_cancelled")
                check_a6_commit_window()
                record = self._ledger.append(
                    observation, search_terms=round_terms,
                    missing_aspects=missing_aspects,
                    coverage_sufficient=coverage_sufficient,
                    request_wide_attested=request_wide_attested,
                )
                if self._cooperative_requested:
                    self._executed_lexical += (_ExecutedLexical(
                        record, strategy.core_terms, strategy.optional_terms,
                        tuple(tuple(sorted(g)) for g in strategy.term_groups),
                        strategy.effective_terms,
                    ),)
                # Capture before publishing ASSESSED, from this exact ledger
                # record and the real evaluator, not from logs or a model.
                self._arc_hint = None
                if (coverage_evaluator is not None
                        and self._planner._arc_deep_hint_enabled is True):
                    self._arc_hint = capture_deep_planner_hint(
                        constraints=self._constraints, record=record,
                        observation=observation, assessment=assessed,
                        local_diagnostics=local_diagnostics)
                if self._initial_gap_priority is not None:
                    self._initial_gap_targets = (
                        tuple((t.kind, t.label) for t in coverage_evaluator.targets)
                        if coverage_evaluator is not None and record.number == 1 else ())
                if record.result_incomplete:
                    self._terminate_locked("SAME_PLAN_SEARCH_INCOMPLETE")
                elif not record.request_wide:
                    self._terminate_locked("REQUEST_LEVEL_ASSESSMENT_REQUIRED")
                elif record.coverage_sufficient:
                    self._terminate_locked("SUFFICIENT")
                else:
                    self._phase = "ASSESSED"
            # Observe only the completed canonical/evaluator-backed assessment.
            # The legacy isolated boolean path cannot furnish an A7 signal.
            if coverage_evaluator is not None:
                observe_deep_strategy(record=record, observation=observation,
                    assessment=assessed, keyword_policy=self._constraints.keyword_policy)
            return record
        except Exception:
            with self._lock:
                if self._phase == "ASSESSING":
                    self._terminate_locked("EVIDENCE_VALIDATION_FAILED")
            raise ValueError("round_assessment_failed") from None

    def _attach_round_feedback(self, feedback):
        """Only the trusted loop calls this after the required checkpoint."""
        with self._lock:
            if (self._phase != "ASSESSED"
                    or self._planner._arc_deep_feedback_enabled is not True
                    or type(self._arc_hint) is not DeepPlannerHint
                    or type(feedback) is not DeepRoundFeedback
                    or self._arc_hint.feedback is not None
                    or not self._ledger.history
                    or feedback.payload_for(self._constraints, self._ledger.history[-1]) is None):
                return
            self._arc_hint = replace(self._arc_hint, feedback=feedback)

    def plan_next_round(self, *, _ordinary_hint_builder=None) -> NextRoundAdmission:
        """Return a guarded strategy, not an ES query or executable job."""
        with self._lock:
            if self._phase != "ASSESSED":
                raise ValueError("round_not_assessed")
            if len(self._ledger.history) >= MAX_ROUNDS:
                self._terminate_locked("ROUND_BUDGET_EXHAUSTED")
                return NextRoundAdmission(
                    approved=False, reason="ROUND_BUDGET_EXHAUSTED",
                    round_number=self._round,
                )
            history = self._ledger.history
            if not self._lexical_policy_active():
                self._terminate_locked("UNTRUSTED_NEXT_ROUND_SCOPE")
                return NextRoundAdmission(approved=False, reason="UNTRUSTED_NEXT_ROUND_SCOPE",
                                          round_number=min(32, self._round + 1))
            executed = self._executed_lexical
            initial_priority, self._initial_gap_priority = self._initial_gap_priority, None
            initial_targets, self._initial_gap_targets = self._initial_gap_targets, ()
            hint, self._arc_hint = self._arc_hint, None
            previous, self._arc_previous_feedback_hint = self._arc_previous_feedback_hint, None
            prior, self._arc_strategy_history = self._arc_strategy_history, ()
            if (self._planner._arc_deep_strategy_memory_enabled is True
                    and self._planner._arc_deep_facet_feedback_enabled is True
                    and self._planner._arc_deep_feedback_enabled is True
                    and self._planner._arc_deep_hint_enabled is True
                    and strategy_history_observation(self._constraints, history[-1], hint) is not None):
                # Keep plain hints only; no recursive history chain. Unknown
                # observations clear the window rather than skipping a round.
                raw = replace(hint, prior_strategy_hints=())
                self._arc_strategy_history = (*prior, raw)[-2:]
                hint = replace(raw, prior_strategy_hints=prior)
            reconsideration = None
            if (self._planner._arc_deep_semantic_stagnation_enabled is True
                    and self._planner._arc_deep_semantic_stop_enabled is True
                    and self._planner._arc_deep_facet_feedback_enabled is True
                    and self._planner._arc_deep_feedback_enabled is True
                    and self._planner._arc_deep_hint_enabled is True):
                snapshot = self._budget.snapshot()
                if (self._constraints.keyword_policy == "flexible"
                        and self._budget.rounds_started == len(history)
                        and len(history) < self._planner.max_rounds
                        and snapshot.remaining_es_calls >= 1
                        and snapshot.remaining_planner_calls >= 1
                        and snapshot.remaining_seconds > snapshot.generation_reserve_seconds
                        and verified_semantic_stagnation(self._constraints, history, previous, hint)
                        and self._budget.next_strategy_available(len(history))):
                    if not self._arc_stagnation_reconsidered:
                        reconsideration = self._planner.stagnation_reconsideration_mode(
                            self._constraints, history, snapshot, hint)
                    if reconsideration is None:
                        self._terminate_locked("NO_EXPECTED_GAIN")
                        return NextRoundAdmission(approved=False, reason="NO_EXPECTED_GAIN",
                                                  round_number=min(32, len(history) + 1))
                    # Consume this one request-local opportunity before the
                    # ordinary planner admission. Never refund on failure.
                    self._arc_stagnation_reconsidered = True
                self._arc_previous_feedback_hint = (
                    replace(hint, prior_strategy_hints=()) if type(hint) is DeepPlannerHint else hint)
            self._phase = "PLANNING"
        try:
            ordinary_hint = None
            if _ordinary_hint_builder is not None:
                from .arc_ordinary_planner_hint import _OrdinaryPlannerHint
                if (not callable(_ordinary_hint_builder)
                        or self._cooperative_requested or hint is not None
                        or reconsideration is not None or self._planner._arc_deep_hint_enabled):
                    raise ValueError("incompatible_ordinary_hint")
                ordinary_hint = _ordinary_hint_builder(history)
                if (type(ordinary_hint) is not _OrdinaryPlannerHint
                        or ordinary_hint.payload_for(self._constraints, history) is None):
                    raise ValueError("untrusted_ordinary_hint")
            admission = propose_budgeted_next_round(
                constraints=self._constraints, history=history,
                budget=self._budget, planner=self._planner,
                **({"_executed_lexical": executed} if self._cooperative_requested else {}),
                **({"_arc_hint": hint} if hint is not None else {}),
                **({"_ordinary_gain_hint": ordinary_hint} if ordinary_hint is not None else {}),
                **({"_arc_stagnation_reconsideration": reconsideration}
                   if reconsideration is not None else {}),
            )
        except Exception:
            admission = NextRoundAdmission(
                approved=False, reason="PLANNER_FAILED_CLOSED",
                round_number=min(32, len(history) + 1),
            )
        comparison = None
        if (initial_priority is not None and admission.approved
                and admission.plan is not None and admission.plan.constraints is self._constraints
                and self._planner._arc_deep_hint_enabled is True):
            # Diagnostic only; failures must not change the admitted plan.
            # No untrusted callback under the coordinator lock.
            try:
                comparison = initial_priority.compare(
                    self._constraints, history[-1], hint, initial_targets,
                    admission.plan.target_aspects)
            except Exception:
                comparison = None
        with self._lock:
            if self._phase != "PLANNING":
                # A cancellation during an injected, slow planner callback
                # cannot be reversed and may have spent a nonrefundable slot.
                return NextRoundAdmission(
                    approved=False, reason="PLANNER_STOPPED",
                    round_number=min(32, len(history) + 1),
                )
            if not admission.approved:
                self._terminate_locked(admission.reason)
            elif (admission.plan is None
                  or admission.plan.constraints is not self._constraints
                  or admission.round_number != self._round + 1
                  or self._budget.rounds_started != self._round + 1
                  or ((admission.plan._cooperative_lexical is not None)
                      != (self._planner._cooperative_lexical_enabled is True))
                  or not self._lexical_policy_active()):
                self._terminate_locked("UNTRUSTED_NEXT_ROUND_SCOPE")
                return NextRoundAdmission(
                    approved=False, reason="UNTRUSTED_NEXT_ROUND_SCOPE",
                    round_number=min(32, self._round + 1),
                )
            else:
                plan = admission.plan
                lexical = plan._cooperative_lexical
                updates = {}
                if lexical is not None:
                    try:
                        validated = _validate_cooperative_lexical(
                            lexical.core_terms, lexical.term_groups, plan.optional_terms)
                        if self._constraints.keyword_policy != "flexible" or lexical != validated:
                            raise ValueError("invalid_cooperative_lexical")
                        combined = validated.core_terms + plan.optional_terms
                        updates = dict(
                            core_terms=validated.core_terms,
                            term_groups=tuple(frozenset(g) for g in validated.term_groups),
                            effective_terms=combined,
                        )
                    except Exception:
                        self._terminate_locked("UNTRUSTED_NEXT_ROUND_SCOPE")
                        return NextRoundAdmission(
                            approved=False, reason="UNTRUSTED_NEXT_ROUND_SCOPE",
                            round_number=min(32, self._round + 1),
                        )
                else:
                    combined = plan.optional_terms
                self._round = admission.round_number
                self._es_slots_this_round = 0
                self._lexical_strategy = replace(
                    self._lexical_strategy,
                    round_number=admission.round_number,
                    optional_terms=plan.optional_terms,
                    history_terms=combined,
                    approved_plan=plan, prepared_initial=None,
                    **updates,
                )
                self._approved_plan = admission.plan
                self._initial_gap_comparison = comparison
                self._phase = "SEARCHING"
            return admission

    def _take_initial_gap_comparison(self):
        """Private one-shot count-only diagnostic, never a public progress field."""
        with self._lock:
            result, self._initial_gap_comparison = self._initial_gap_comparison, None
            return result

    def cancel(self) -> bool:
        """Stop future admissions; does NOT cancel in-flight model or ES IO."""
        with self._lock:
            if self._phase == "TERMINAL":
                return False
            self._terminate_locked("CANCELLED")
            return True

    def revoke_unpersisted_report_readiness(self) -> bool:
        """Fail closed if a REQUIRED external checkpoint could not persist.

        Unlike ordinary cancel(), this may invalidate a *previously*
        recoverable TERMINAL state (e.g. SUFFICIENT) because its required
        durable checkpoint was not recorded. Preserve history counts but
        never leave a stale ready_for_external_report_generation=True.
        This is an internal Worker-safety hook, not user cancellation.
        """
        with self._lock:
            if self._phase == "TERMINAL":
                if self._terminal_reason not in _RECOVERABLE_REPORT_STOPS:
                    return False
                self._terminal_reason = "CANCELLED"
                self._approved_plan = None
                return True
            self._terminate_locked("CANCELLED")
            return True

    @property
    def history(self) -> tuple[RoundEvidenceSummary, ...]:
        """Private server-side per-round history; NOT a client/audit payload."""
        with self._lock:
            return self._ledger.history

    def safe_progress(self) -> dict[str, object]:
        """Count-only snapshot; no source hashes, terms, question or dates."""
        with self._lock:
            if self._phase not in _PHASES:
                raise ValueError("unknown_adaptive_phase")
            return {
                "schema": "sraf_nround_coordinator_progress_v1",
                "phase": self._phase,
                "round": self._round,
                "es_calls_admitted_this_round": self._es_slots_this_round,
                "completed_rounds": len(self._ledger.history),
                "termination": self._terminal_reason,
                "ready_for_external_report_generation": (
                    self._phase == "TERMINAL"
                    and self._terminal_reason in _RECOVERABLE_REPORT_STOPS
                    and bool(self._ledger.history)
                    # Never hand off a partially started later search.
                    and self._round == len(self._ledger.history)
                    and all(
                        r.request_wide and not r.result_incomplete
                        for r in self._ledger.history
                    )
                ),
                "canonical_evidence_history": self._ledger.safe_audit(),
                "live_es": "NOT_EXECUTED_BY_COORDINATOR",
                "report_job": "NOT_INTEGRATED",
                "checkpoint_resume": "NOT_IMPLEMENTED",
            }
