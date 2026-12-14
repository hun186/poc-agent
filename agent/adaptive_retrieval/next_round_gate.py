"""Safe, *non-executing* admission gate for a future SRAF N-round Report Job.

All LLM/ES operations are still external. This bridge authorizes at most one
new NEXT-ROUND STRATEGY per completed request-wide Evidence history and
consumes the existing request-local admission budget before the planner LLM.
It does not execute ES, construct DSL, allocate tokens, cancel in-flight SDK
requests, persist a Report Job, or change the production single-round path.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .contracts import QueryConstraints, RoundEvidenceSummary
from .planner import (
    AdaptiveRetrievalPlanner, BoundNextRoundPlan,
    bind_next_round_plan, facet_terms_eligible, mixed_term_partitions, canonical_stall,
    _cooperative_history_keys,
)
from .request_budget import RequestAdmissionBudget
from .arc_ordinary_planner_hint import _OrdinaryPlannerHint
from .arc_deep_planner_hint import (DeepPlannerHint, candidate_expansion_advised,
                                    pressure_query_mode_for_targets, source_only_pressure_positions,
                                    pressure_query_targets_missing)


_REASONS = frozenset((
    "ADMITTED", "INVALID_CONTEXT", "REQUEST_LEVEL_ASSESSMENT_REQUIRED",
    "INCONSISTENT_ROUND_HISTORY", "SAME_PLAN_SEARCH_INCOMPLETE",
    "SUFFICIENT", "USER_KEYWORDS_LOCKED", "ROUND_BUDGET_EXHAUSTED",
    "RESOURCE_BUDGET_EXHAUSTED", "DIMINISHING_RETURNS",
    "NO_NEW_QUERY_PLAN", "DATE_PARSE_SUSPECTED",
    "NO_EXPECTED_GAIN", "COVERAGE_GAP", "PLANNER_FAILED_CLOSED",
    "UNTRUSTED_NEXT_ROUND_SCOPE", "SUFFICIENT", "NO_NEW_STRATEGY",
    "STALE_ROUND_HISTORY", "PLANNER_STOPPED", "LATE_BUDGET_EXHAUSTED",
))
_ALLOWED_REASON = {reason for reason in _REASONS}


@dataclass(frozen=True)
class NextRoundAdmission:
    """Plan is server-only. Never serialize private terms to an audit stream."""
    approved: bool
    reason: str
    round_number: int
    plan: BoundNextRoundPlan | None = None

    def __post_init__(self) -> None:
        if (type(self.approved) is not bool
                or self.reason not in _ALLOWED_REASON
                or type(self.round_number) is not int
                or not 0 <= self.round_number <= 32
                or (self.approved != (self.plan is not None))):
            raise ValueError("invalid_next_round_admission")

    def safe_audit(self) -> dict[str, str | int | bool]:
        """No original question, search term, index, date or source identity."""
        return {
            "schema": "sraf_nround_plan_admission_v1",
            "approved": self.approved,
            "reason": self.reason,
            "round": self.round_number,
            "scope": "strategy_only_no_es_execution_authorized",
        }


def propose_budgeted_next_round(
    *, constraints: QueryConstraints,
    history: tuple[RoundEvidenceSummary, ...],
    budget: RequestAdmissionBudget,
    planner: AdaptiveRetrievalPlanner,
    _arc_hint=None,
    _arc_stagnation_reconsideration=None,
    _executed_lexical=None,
    _ordinary_gain_hint=None,
) -> NextRoundAdmission:
    """Charge planner admission BEFORE its callable; never submit ES here.

    For a true N-round job, the trusted coordinator must call
    budget.admit("round") before round 1, budget.admit("es") before EVERY ES
    request, append canonical request-wide evidence after all pages complete,
    and pass the resulting ledger history to this function. This gate
    reserves a new round only AFTER the planner produces a valid bound plan.

    A snapshot is taken before spending the planner slot: the existing
    planner's own guard expects a positive remaining_planner_calls hint.
    The actual planner call is protected by the nonrefundable, atomic
    claim_next_strategy(completed_rounds) immediately before use. A new round is re-admitted after the call, so an
    expired clock cannot authorize subsequent ES work.
    """
    def stop(reason: str) -> NextRoundAdmission:
        if reason not in _ALLOWED_REASON:
            reason = "PLANNER_STOPPED"
        return NextRoundAdmission(
            approved=False, reason=reason,
            round_number=(min(32, len(history) + 1)
                          if type(history) is tuple else 0),
        )

    if (type(constraints) is not QueryConstraints
            or type(budget) is not RequestAdmissionBudget
            or type(planner) is not AdaptiveRetrievalPlanner
            or type(history) is not tuple or not history
            or any(type(row) is not RoundEvidenceSummary or
                   row.number != i + 1 for i, row in enumerate(history))):
        return stop("INVALID_CONTEXT")
    if (any(not row.request_wide for row in history)):
        return stop("REQUEST_LEVEL_ASSESSMENT_REQUIRED")
    if history[-1].result_incomplete:
        return stop("SAME_PLAN_SEARCH_INCOMPLETE")
    if history[-1].coverage_sufficient:
        return stop("SUFFICIENT")
    if constraints.keyword_policy == "user_locked":
        return stop("USER_KEYWORDS_LOCKED")
    if len(history) >= planner.max_rounds:
        return stop("ROUND_BUDGET_EXHAUSTED")
    cooperative = planner._cooperative_lexical_enabled is True
    if (_ordinary_gain_hint is not None
            and (type(_ordinary_gain_hint) is not _OrdinaryPlannerHint
                 or _ordinary_gain_hint.payload_for(constraints, history) is None
                 or _arc_hint is not None or _arc_stagnation_reconsideration is not None
                 or _executed_lexical is not None or cooperative)):
        return stop("UNTRUSTED_NEXT_ROUND_SCOPE")
    if cooperative:
        try:
            _cooperative_history_keys(_executed_lexical, history)
        except Exception:
            return stop("UNTRUSTED_NEXT_ROUND_SCOPE")
    rescue = canonical_stall(history)
    snapshot = budget.snapshot()
    if rescue and not planner.semantic_stall_rescue_allowed(
            constraints=constraints, history=history, budget=snapshot, hint=_arc_hint):
        return stop("DIMINISHING_RETURNS")
    # Each request-local budget round must correspond to a completed
    # request-wide ledger round. Repeated calls on stale history must never
    # buy new planner/ES calls or bypass a pending Evidence assessment.
    if budget.rounds_started != len(history):
        return stop("STALE_ROUND_HISTORY")
    if (snapshot.remaining_es_calls < 1 or
            snapshot.remaining_planner_calls < 1 or
            snapshot.remaining_seconds <= snapshot.generation_reserve_seconds):
        return stop("RESOURCE_BUDGET_EXHAUSTED")
    if (_arc_stagnation_reconsideration is not None
            and (_arc_stagnation_reconsideration not in ("focus", "expand")
                 or planner.stagnation_reconsideration_mode(constraints, history, snapshot, _arc_hint)
                    != _arc_stagnation_reconsideration)):
        return stop("NO_EXPECTED_GAIN")
    # One lock-protected, nonrefundable claim; rejects both concurrent
    # attempts on the SAME history and an exhausted next-round quota before
    # any Planner LLM call. Generic admit("planner") alone cannot do this.
    if not budget.claim_next_strategy(len(history)):
        return stop("RESOURCE_BUDGET_EXHAUSTED")
    decision = planner.propose_next(
        constraints=constraints, history=history, budget=snapshot,
        **({"_executed_lexical": _executed_lexical} if cooperative else {}),
        **({"_arc_hint": _arc_hint} if _arc_hint is not None else {}),
        **({"_ordinary_gain_hint": _ordinary_gain_hint}
           if _ordinary_gain_hint is not None else {}),
        **({"_arc_stagnation_reconsideration": _arc_stagnation_reconsideration}
           if _arc_stagnation_reconsideration is not None else {}),
    )
    if not decision.should_search:
        return stop(decision.reason_code)
    if (_ordinary_gain_hint is not None
            and (_ordinary_gain_hint.payload_for(constraints, history) is None
                 or any(history[-1].missing_aspects.count(t) != 1
                        for t in decision.target_aspects)
                 or budget.rounds_started != len(history)
                 or not budget.optional_model_window_open(admission=False))):
        return stop("UNTRUSTED_NEXT_ROUND_SCOPE")
    if rescue:
        # Recheck the original pre-claim snapshot for eligibility; the
        # already-spent planner slot is nonrefundable. Recheck the live
        # remaining search capacity independently before admission.
        if not planner.semantic_stall_rescue_allowed(
                constraints=constraints, history=history, budget=snapshot, hint=_arc_hint):
            return stop("DIMINISHING_RETURNS")
        current = budget.snapshot()
        if (current.remaining_es_calls < 2
                or current.remaining_seconds <= current.generation_reserve_seconds):
            return stop("LATE_BUDGET_EXHAUSTED")
    try:
        # Match the planner's effective private hint, including feedback opt-out.
        hint = (_arc_hint if planner._arc_deep_hint_enabled is True
                and type(_arc_hint) is DeepPlannerHint else None)
        if hint is not None and planner._arc_deep_feedback_enabled is not True:
            hint = replace(hint, feedback=None)
        if (decision._arc_candidate_expansion is True
                and (planner._arc_deep_candidate_expansion_enabled is not True
                     or not candidate_expansion_advised(hint, constraints, history[-1]))):
            # Revoked pilot: retain the ordinary validated terms only.
            decision = replace(decision, _arc_candidate_expansion=False)
        if decision._arc_history_switch:
            if (decision._arc_pressure_query != "expand"
                    or not pressure_query_targets_missing(decision.target_aspects, history[-1])
                    or planner.history_pressure_choice_reason(constraints, history, hint) != (
                        "cost_preference" if decision._arc_history_cost_choice else "zero_gain")):
                decision = replace(decision, _arc_pressure_query="none", _arc_history_switch=False,
                                   _arc_history_cost_choice=False)
        elif (decision._arc_pressure_query in ("focus", "expand")
                and (planner._arc_deep_pressure_query_enabled is not True
                     or pressure_query_mode_for_targets(
                         hint, constraints, history[-1], decision.target_aspects
                     ) != decision._arc_pressure_query)):
            decision = replace(decision, _arc_pressure_query="none")
        if decision._arc_facet_term_positions and (
                planner._arc_deep_facet_terms_enabled is not True
                or decision._arc_pressure_query != "focus"
                or not facet_terms_eligible(hint, constraints, history[-1],
                    decision.target_aspects, source_only_pressure_positions(
                        hint, constraints, history[-1]))):
            decision = replace(decision, _arc_facet_term_positions=())
        bound = bind_next_round_plan(
            constraints=constraints, history=history, decision=decision,
            **({"_cooperative_enabled": True, "_executed_lexical": _executed_lexical}
               if cooperative and planner._cooperative_lexical_enabled is True else {}),
        )
        if bound._arc_facet_term_positions:
            # Server-owned classification from the same trusted facet gaps.
            latest = history[-1]
            source_positions = source_only_pressure_positions(hint, constraints, latest)
            if facet_terms_eligible(hint, constraints, latest, bound.target_aspects, source_positions):
                positions = tuple(i for i, facet in enumerate(bound._arc_facet_term_positions)
                    if latest.missing_aspects.index(bound.target_aspects[facet]) in source_positions)
                bound = replace(bound, _arc_mixed_expand_positions=positions)
                mixed_term_partitions(bound, latest)
            else:
                bound = replace(bound, _arc_facet_term_positions=())
    except Exception:
        return stop("UNTRUSTED_NEXT_ROUND_SCOPE")
    if _arc_stagnation_reconsideration is not None:
        if (bound._arc_pressure_query != _arc_stagnation_reconsideration
                or bound._arc_mixed_expand_positions
                or not pressure_query_targets_missing(bound.target_aspects, history[-1])
                or planner.stagnation_reconsideration_mode(constraints, history, snapshot, _arc_hint)
                    != _arc_stagnation_reconsideration):
            return stop("NO_EXPECTED_GAIN")
        current = budget.snapshot()
        if (current.remaining_es_calls < 2
                or current.remaining_seconds <= current.generation_reserve_seconds):
            return stop("LATE_BUDGET_EXHAUSTED")
    if not budget.admit("round"):
        return stop("LATE_BUDGET_EXHAUSTED")
    return NextRoundAdmission(
        approved=True, reason="ADMITTED",
        round_number=bound.round_number, plan=bound,
    )
