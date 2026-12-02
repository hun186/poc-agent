"""Private request-lifetime bridge for independently authorized A8/A6 policies.

This is not an owner grant or an HTTP option. A trusted caller must supply
a live source/endpoint policy and a generation-reserved monotonic deadline.
Tool instances may cross worker threads, but stale instances cannot renew
the lifetime or use the policy after the Data Agent invocation ends.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import math
from threading import Event
import time

from .evidence_core.arc_ordinary_a6_selection import OrdinaryA6Batch


class _ReviewExecution:
    def __init__(self, question, policy, deadline, a6_policy=None):
        self._question = question
        self._policy = policy
        self._a6_policy = a6_policy
        self.deadline = deadline
        self._closed = Event()

    def close(self):
        self._closed.set()

    def _live(self):
        return not self._closed.is_set() and time.monotonic() < self.deadline

    def authorize(self, **kwargs):
        if not self._live() or kwargs.get("question") != self._question:
            return False
        try:
            return self._policy(**kwargs) is True and self._live()
        except Exception:
            return False

    def wants_a6(self, question):
        # Explicit trusted task selection, never inferred from A8 approval.
        # A stale scope must not silently fall back to another model task.
        return callable(self._a6_policy) and question == self._question

    def authorize_a6(self, **kwargs):
        batch = kwargs.get("batch")
        if (not self._live() or type(batch) is not OrdinaryA6Batch
                or kwargs.get("task") != "ordinary_a6_dual_verdict"
                or not self.wants_a6(batch.question)):
            return False
        try:
            return self._a6_policy(**kwargs) is True and self._live()
        except Exception:
            return False

    def refill_kwargs(self, question):
        if not self._live() or question != self._question:
            return {}
        if self.wants_a6(question):
            return {"_arc_a6_policy": self.authorize_a6,
                    "_arc_review_deadline_monotonic": self.deadline}
        return {"_arc_review_policy": self.authorize,
                "_arc_review_deadline_monotonic": self.deadline}


_SCOPE = ContextVar("sraf_arc_ordinary_review_execution", default=None)


def current_review_execution():
    return _SCOPE.get()


@contextmanager
def bind_review_execution(scope):
    token = _SCOPE.set(scope if type(scope) is _ReviewExecution else None)
    try:
        yield
    finally:
        _SCOPE.reset(token)


@contextmanager
def ordinary_review_execution(*, question, policy, deadline, a6_policy=None):
    scope = None
    if (type(question) is str and 0 < len(question) <= 6000
            and (callable(policy) or callable(a6_policy)) and type(deadline) in (int, float)):
        try:
            if math.isfinite(deadline) and deadline > time.monotonic():
                scope = _ReviewExecution(question, policy, deadline, a6_policy=a6_policy)
        except (OverflowError, ValueError):
            pass
    with bind_review_execution(scope):
        try:
            yield
        finally:
            if scope is not None:
                scope.close()
