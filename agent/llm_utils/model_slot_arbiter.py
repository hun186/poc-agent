"""Private process-local atomic slot arbiter for controlled callbacks only.

One explicitly supplied instance represents one pool. Not a distributed
provider lease, egress authorization, or production transport integration.
"""
from contextlib import contextmanager
from math import isfinite
from threading import Condition, Event
from time import monotonic

from agent.llm_utils.model_admission_policy import PoolSnapshot, decide_admission


class SlotUnavailable(TimeoutError):
    """Fixed non-sensitive reason for a call not admitted."""


def _validate_capacity(capacity, reserve):
    if not decide_admission(
        PoolSnapshot(capacity, reserve, 0, 0, 0), traffic="foreground"
    ).admit:
        raise ValueError("invalid_pool_capacity")


class LocalModelSlotArbiter:
    """Atomic counters and bounded waits; no implicit global instance.

    No FIFO or background starvation guarantee. Shrink is nonpreemptive.
    The context must encompass only a known-terminal controlled operation.
    A real transport with uncertain provider termination needs a separate
    authoritative lease contract; exiting this context is not such proof.
    """

    def __init__(self, capacity: int, foreground_reserve: int):
        _validate_capacity(capacity, foreground_reserve)
        self._capacity = capacity
        self._reserve = foreground_reserve
        self._foreground = self._background = 0
        self._foreground_waiting = self._waiting = 0
        self._condition = Condition()

    def _snapshot_locked(self):
        return PoolSnapshot(self._capacity, self._reserve, self._foreground,
                            self._background, self._foreground_waiting)

    def snapshot(self):
        with self._condition:
            return self._snapshot_locked()

    def resize(self, capacity: int, foreground_reserve: int):
        _validate_capacity(capacity, foreground_reserve)
        with self._condition:
            self._capacity, self._reserve = capacity, foreground_reserve
            self._condition.notify_all()

    @staticmethod
    def _check_live(deadline, cancel):
        if cancel is not None and cancel.is_set():
            raise SlotUnavailable("cancelled")
        if monotonic() >= deadline:
            raise SlotUnavailable("admission_deadline")

    @contextmanager
    def slot(self, *, traffic, deadline: float, cancel: Event | None = None):
        """Use an absolute monotonic deadline from the existing caller budget.

        A separate trusted caller must recheck its grants, scope and remaining
        budget after admission and immediately before any actual transmission.
        """
        if type(traffic) is not str or traffic not in ("foreground", "background"):
            raise ValueError("unknown_traffic")
        if (type(deadline) not in (int, float)
                or not 0 < deadline < 1e15 or not isfinite(deadline)):
            raise ValueError("invalid_deadline")
        if cancel is not None and not isinstance(cancel, Event):
            raise ValueError("invalid_cancel")
        foreground = traffic == "foreground"
        acquired = False
        try:
            with self._condition:
                self._check_live(deadline, cancel)
                if self._waiting >= 1024:
                    raise SlotUnavailable("waiter_limit")
                self._waiting += 1
                if foreground:
                    self._foreground_waiting += 1
                try:
                    while True:
                        self._check_live(deadline, cancel)
                        decision = decide_admission(self._snapshot_locked(), traffic=traffic)
                        if decision.admit:
                            if foreground:
                                self._foreground += 1
                            else:
                                self._background += 1
                            acquired = True
                            break
                        remaining = deadline - monotonic()
                        if remaining <= 0:
                            raise SlotUnavailable("admission_deadline")
                        # Bound cancellation polling without a helper thread.
                        self._condition.wait(min(remaining, 0.05 if cancel is not None else 1.0))
                finally:
                    self._waiting -= 1
                    if foreground:
                        self._foreground_waiting -= 1
                    self._condition.notify_all()
            self._check_live(deadline, cancel)
            yield
        finally:
            if acquired:
                with self._condition:
                    if foreground:
                        self._foreground -= 1
                    else:
                        self._background -= 1
                    self._condition.notify_all()
