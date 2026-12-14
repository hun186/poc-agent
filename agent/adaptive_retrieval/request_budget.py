"""Atomic *admission-only* budget for a future adaptive Report Job request.

One instance belongs to ONE trusted request, not a shared process-wide quota.
It bounds the number of newly admitted rounds and ES/planner calls, and leaves
an explicit generation reserve. It does NOT cancel an in-flight SDK call, limit
per-call tokens, coordinate across hosts, or change production routing.
"""
from __future__ import annotations

import math
from threading import Lock
from time import monotonic
from typing import Callable

from .contracts import BudgetSnapshot


class RequestAdmissionBudget:
    """Fail-closed, monotonic admission for a single future N-round request.

    The caller must obtain admission immediately before EVERY new round and
    ES/LLM planner call (including the first search). It must separately set
    transport timeouts and stop/cancel in-flight operations. Counters are never
    refunded after a call is admitted, even when a transport fails.
    """

    def __init__(
        self, *, total_seconds: int = 2400, generation_reserve_seconds: int = 600,
        max_rounds: int = 8, max_es_calls: int = 24,
        max_planner_calls: int = 6, max_preparation_calls: int = 0,
        max_semantic_batch_calls: int = 0,
        max_handoff_es_calls: int = 0,
        max_handoff_semantic_calls: int = 0,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if (type(total_seconds) is not int or not 1 <= total_seconds <= 86400
                or type(generation_reserve_seconds) is not int
                or not 0 <= generation_reserve_seconds < total_seconds
                or type(max_rounds) is not int or not 1 <= max_rounds <= 32
                or type(max_es_calls) is not int or not 1 <= max_es_calls <= 1000
                or type(max_planner_calls) is not int or not 0 <= max_planner_calls <= 100
                or type(max_preparation_calls) is not int or not 0 <= max_preparation_calls <= 2
                or max_preparation_calls > max_planner_calls
                or type(max_semantic_batch_calls) is not int or not 0 <= max_semantic_batch_calls <= 128
                or type(max_handoff_es_calls) is not int or not 0 <= max_handoff_es_calls <= 4
                or type(max_handoff_semantic_calls) is not int or not 0 <= max_handoff_semantic_calls <= 2
                or not callable(clock)):
            raise ValueError("invalid_request_admission_budget")
        self._clock = clock
        self._lock = Lock()
        self._start = self._read_time()
        # Retain the validated integer configuration; subtracting two
        # floating-point monotonic timestamps is not an exact config readback.
        self._total_seconds = total_seconds
        self._end = self._start + total_seconds
        self._retrieval_end = self._end - generation_reserve_seconds
        self._reserve = generation_reserve_seconds
        self._max = {"round": max_rounds, "es": max_es_calls, "planner": max_planner_calls}
        self._used = {"round": 0, "es": 0, "planner": 0}
        self._max_preparation = max_preparation_calls
        self._preparation_used = 0
        self._max_semantic_batches = max_semantic_batch_calls
        self._semantic_batches_used = 0
        self._max_handoff_es = max_handoff_es_calls
        self._handoff_es_used = 0
        self._max_handoff_semantic = max_handoff_semantic_calls
        self._handoff_semantic_used = 0
        # Request-local, once-only claim for one completed Evidence history.
        # A strategy claim is nonrefundable, even if the planner fails.
        self._strategy_claimed_after = -1
        self._report_generation_claimed = False
        self._optional_es_last_round = 0
        self._optional_es_used = 0
        # Private request-local observation attempt, not a resource grant.
        self._ordinary_gain_round = 0
        self._ordinary_gain_arc = None

    def _read_time(self) -> float:
        value = self._clock()
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("invalid_request_admission_clock")
        return float(value)

    def admit(self, kind: str) -> bool:
        """Atomically spend one nonrefundable call/round slot if still safe."""
        if kind not in ("round", "es", "planner"):
            raise ValueError("invalid_request_admission_kind")
        with self._lock:
            # Clock failure is a denial, not an opportunity for new IO.
            try:
                now = self._read_time()
            except Exception:
                return False
            if (now < self._start or now >= self._retrieval_end
                    or self._used[kind] >= self._max[kind]
                    or (kind != "round" and self._used["round"] == 0)):
                return False
            self._used[kind] += 1
            return True

    def claim_handoff_es_call(self) -> int:
        """Charge a bounded pre-round targeted rebuild to the existing ES budget.

        Default OFF. Preserve at least four normal ES slots (PIT open/pages/
        cleanup headroom), and never manufacture a retrieval round.
        """
        with self._lock:
            try:
                now = self._read_time()
                remaining = int(self._retrieval_end - now)
            except Exception:
                return 0
            if (now < self._start or remaining < 1
                    or self._used["round"] != 0 or self._report_generation_claimed
                    or self._handoff_es_used >= self._max_handoff_es
                    or self._max["es"] - self._used["es"] <= 4):
                return 0
            self._handoff_es_used += 1
            self._used["es"] += 1
            return min(remaining, 20)

    @property
    def handoff_es_calls_claimed(self) -> int:
        with self._lock:
            return self._handoff_es_used

    def claim_preparation_call(self) -> int:
        """Reserve one original-query preparation call before the first round.

        Default off. Charge the existing request-wide planner/model allowance
        rather than adding model calls or manufacturing a round. Return a
        whole-second transport timeout (capped at 60), or zero on denial.
        Nonrefundable accounting only: a trusted sequential caller must
        separately verify scope/egress, recheck policy and deadline after IO,
        and finish preparation before starting the first round.
        """
        with self._lock:
            try:
                now = self._read_time()
                remaining = int(self._retrieval_end - now)
            except Exception:
                return 0
            if (now < self._start or remaining < 1
                    or self._used["round"] != 0
                    or self._report_generation_claimed
                    or self._preparation_used >= self._max_preparation
                    or self._used["planner"] >= self._max["planner"]):
                return 0
            self._preparation_used += 1
            self._used["planner"] += 1
            return min(remaining, 60)

    @property
    def preparation_calls_claimed(self) -> int:
        with self._lock:
            return self._preparation_used

    def _handoff_semantic_slots_locked(self):
        try:
            now = self._read_time()
            remaining = int(self._retrieval_end - now)
        except Exception:
            return 0, 0
        if (now < self._start or remaining < 1 or self._used["round"] != 0
                or self._report_generation_claimed):
            return 0, 0
        slots = min(self._max_handoff_semantic - self._handoff_semantic_used,
                    self._max_semantic_batches - self._semantic_batches_used - 1)
        return max(0, slots), min(remaining, 60)

    def remaining_handoff_semantic_calls(self) -> int:
        """Advisory allowance; preserves one regular batch and generation time."""
        with self._lock:
            return self._handoff_semantic_slots_locked()[0]

    def claim_handoff_semantic_call(self) -> int:
        """Default-off pre-round assessment; spends existing batch allowance."""
        with self._lock:
            slots, timeout = self._handoff_semantic_slots_locked()
            if not slots:
                return 0
            self._handoff_semantic_used += 1
            self._semantic_batches_used += 1
            return timeout

    def claim_semantic_batch(self, round_number: int) -> int:
        """One request-wide nonrefundable batch attempt, not a witness count.

        Only the current searching round before strategy/report admission.
        A separate trusted caller must check exact live scope/egress before
        and after IO. The return is a whole-second timeout, not cancellation.
        """
        if type(round_number) is not int or round_number < 1:
            return 0
        with self._lock:
            try:
                now = self._read_time()
                remaining = int(self._retrieval_end - now)
            except Exception:
                return 0
            if (now < self._start or remaining < 1
                    or self._used["round"] != round_number
                    or self._strategy_claimed_after >= round_number
                    or self._report_generation_claimed
                    or self._semantic_batches_used >= self._max_semantic_batches):
                return 0
            self._semantic_batches_used += 1
            return min(remaining, 60)

    @property
    def semantic_batches_claimed(self) -> int:
        with self._lock:
            return self._semantic_batches_used

    @property
    def remaining_semantic_batch_calls(self) -> int:
        """Read-only unused slots, not permission or remaining time."""
        with self._lock:
            return self._max_semantic_batches - self._semantic_batches_used

    def admit_optional_es(self, round_number: int) -> bool:
        """Charge one nonessential ES call without consuming the last two slots.

        This is accounting only, not an authorization or PIT execution ticket.
        A future trusted adapter must also prove the current owner, active
        frozen plan and ARC reservation. Call only after the required page
        chain has completed. Leave at least two ES slots for another PIT
        open/page and at least ten seconds before the retrieval deadline.
        No more than one optional slot per round and two per request.
        """
        if type(round_number) is not int or round_number < 1:
            return False
        with self._lock:
            try:
                now = self._read_time()
            except Exception:
                return False
            if (now < self._start or self._retrieval_end - now < 10
                    or self._used["round"] != round_number
                    or self._optional_es_last_round >= round_number
                    or self._optional_es_used >= 2
                    or self._report_generation_claimed
                    or self._strategy_claimed_after >= round_number
                    or self._max["es"] - self._used["es"] <= 2):
                return False
            self._used["es"] += 1
            self._optional_es_last_round = round_number
            self._optional_es_used += 1
            return True

    def _ordinary_gain_current_locked(self, arc, round_number, *, admission):
        try:
            now = self._read_time()
        except Exception:
            return False
        from agent.es.arc_request_budget import OPTIONAL_MODEL_MIN_REMAINING_SECONDS
        remaining = self._retrieval_end - now
        return (now >= self._start and self._used["round"] == round_number
                and self._strategy_claimed_after < round_number
                and not self._report_generation_claimed
                and (self._ordinary_gain_arc is None or self._ordinary_gain_arc is arc)
                and (remaining >= OPTIONAL_MODEL_MIN_REMAINING_SECONDS
                     if admission else remaining > 0))

    def _claim_ordinary_gain_review(self, arc, round_number):
        """One private observation attempt per round; no IO or resource grant.

        Bind to the same request-owned ARC object for subsequent rounds.
        Failed review attempts are not replayed. Never call the ARC child
        under this lock; its optional model reservation remains independent.
        """
        from agent.es.arc_request_budget import ArcRequestBudget
        if (type(arc) is not ArcRequestBudget or type(round_number) is not int
                or round_number < 1):
            return False
        with self._lock:
            if (self._ordinary_gain_round >= round_number
                    or not self._ordinary_gain_current_locked(
                        arc, round_number, admission=True)):
                return False
            self._ordinary_gain_arc = arc
            self._ordinary_gain_round = round_number
            return True

    def _ordinary_gain_review_current(self, arc, round_number, *, admission=False):
        """Check the same claimed attempt remains current, without spending."""
        with self._lock:
            return (self._ordinary_gain_arc is arc
                    and self._ordinary_gain_round == round_number
                    and self._ordinary_gain_current_locked(
                        arc, round_number, admission=admission))

    def optional_model_window_open(self, *, admission: bool = True) -> bool:
        """Read-only ARC time fence, using the original request clock.

        No new model slot, source authorization or extension of the existing
        retrieval deadline. The ARC child owns its separate reservations.
        Never call into a child budget while holding this lock.
        """
        from agent.es.arc_request_budget import OPTIONAL_MODEL_MIN_REMAINING_SECONDS

        with self._lock:
            try:
                now = self._read_time()
            except Exception:
                return False
            if (now < self._start or self._used["round"] == 0
                    or self._report_generation_claimed):
                return False
            remaining = self._retrieval_end - now
            return (remaining >= OPTIONAL_MODEL_MIN_REMAINING_SECONDS
                    if admission else remaining > 0)

    def claim_next_strategy(self, completed_rounds: int) -> bool:
        """Atomically consume ONE planner slot for ONE completed history.

        Prevent repeated/concurrent LLM planning on the same Evidence round,
        and reject exhausted next-round quota BEFORE paying for planner LLM.
        This is a pure admission operation; no model or ES call is performed.
        """
        if type(completed_rounds) is not int or completed_rounds < 1:
            return False
        with self._lock:
            if not self._next_strategy_available_locked(completed_rounds):
                return False
            self._strategy_claimed_after = completed_rounds
            self._used["planner"] += 1
            return True

    def _next_strategy_available_locked(self, completed_rounds: int) -> bool:
        """Shared predicate; caller holds the budget lock."""
        try:
            now = self._read_time()
        except Exception:
            return False
        return not (now < self._start or now >= self._retrieval_end
                    or self._used["round"] != completed_rounds
                    or self._strategy_claimed_after >= completed_rounds
                    or self._used["round"] >= self._max["round"]
                    or self._used["planner"] >= self._max["planner"]
                    or self._used["es"] >= self._max["es"])

    def next_strategy_available(self, completed_rounds: int) -> bool:
        """Read-only attribution guard, not a claim or future IO authority."""
        if type(completed_rounds) is not int or completed_rounds < 1:
            return False
        with self._lock:
            return self._next_strategy_available_locked(completed_rounds)

    def claim_report_generation(self, completed_rounds: int) -> int:
        """Spend one nonrefundable report call; return remaining whole seconds.

        The trusted caller must independently prove terminal SUFFICIENT
        and current Job/owner policy before spending this slot. This does
        not forcibly cancel an in-flight provider.
        """
        if type(completed_rounds) is not int or completed_rounds < 1:
            return 0
        with self._lock:
            try:
                now = self._read_time()
                remaining = int(self._end - now)
            except Exception:
                return 0
            if (now < self._start or remaining < 1
                    or self._report_generation_claimed
                    or self._used["round"] != completed_rounds):
                return 0
            self._report_generation_claimed = True
            return remaining

    def snapshot(self) -> BudgetSnapshot:
        """A conservative planner hint, not an in-flight cancellation deadline."""
        with self._lock:
            try:
                now = self._read_time()
                remaining = int(max(0.0, self._end - now)) if now >= self._start else 0
            except Exception:
                remaining = 0
            # The planner's preflight check requires remaining > reserve.
            active = remaining > self._reserve and self._used["round"] > 0
            return BudgetSnapshot(
                remaining_es_calls=max(0, self._max["es"] - self._used["es"]) if active else 0,
                remaining_planner_calls=max(0, self._max["planner"] - self._used["planner"]) if active else 0,
                remaining_seconds=remaining,
                generation_reserve_seconds=self._reserve,
            )

    @property
    def rounds_started(self) -> int:
        with self._lock:
            return self._used["round"]
