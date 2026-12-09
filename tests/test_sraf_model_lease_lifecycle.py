"""Guarded lifecycle tests with controlled, non-provider lease callbacks."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

import pytest

from agent.llm_utils.model_lease_lifecycle import (
    CallIntent, ModelCallUnavailable, OwnedLease, TerminalResult, guarded_model_call,
)


class ControlledAuthority:
    def __init__(self):
        self.intent = CallIntent("fixture_pool", "background")
        self.lease = OwnedLease(self.intent, object())
        self.allowed = True
        self.current = True
        self.dispositions = []
        self.calls = []
        self.auth = []
        self.acquisitions = 0
        self.finish_ok = True
        self.cancel = Event()
        self.result = TerminalResult("controlled_result")

    def authorize(self, intent):
        assert intent is self.intent
        self.auth.append(intent)
        return self.allowed

    def acquire(self, intent, *, deadline, cancel):
        assert intent is self.intent and cancel is self.cancel
        self.acquisitions += 1
        return self.lease

    def is_current(self, lease):
        assert lease is self.lease
        return self.current

    def dispatch(self, intent, lease, *, timeout):
        assert intent is self.intent and lease is self.lease
        self.calls.append(timeout)
        return self.result

    def finish(self, lease, *, disposition):
        assert lease is self.lease
        self.dispositions.append(disposition)
        return self.finish_ok

    def run(self, **overrides):
        args = dict(deadline=monotonic()+10, cancel=self.cancel,
                    authorize=self.authorize, acquire=self.acquire,
                    is_current=self.is_current, dispatch=self.dispatch, finish=self.finish)
        args.update(overrides)
        return guarded_model_call(self.intent, **args)


def test_terminal_once_and_remaining_budget():
    a = ControlledAuthority()
    end = monotonic()+2
    assert a.run(deadline=end) == "controlled_result"
    assert len(a.auth) == 2 and a.acquisitions == 1
    assert len(a.calls) == 1 and 0 < a.calls[0] <= 2
    assert a.dispositions == ["terminal"]


def test_revocation_during_actual_thread_wait():
    a = ControlledAuthority()
    waiting, resume = Event(), Event()

    def acquire(intent, *, deadline, cancel):
        waiting.set()
        assert resume.wait(5)
        return a.acquire(intent, deadline=deadline, cancel=cancel)

    with ThreadPoolExecutor(max_workers=1) as ex:
        f = ex.submit(a.run, acquire=acquire)
        try:
            assert waiting.wait(5)
            a.allowed = False
        finally:
            resume.set()
        with pytest.raises(ModelCallUnavailable, match="authorization_revoked"):
            f.result(timeout=5)
    assert a.calls == [] and a.dispositions == ["not_dispatched"]


@pytest.mark.parametrize("mode,reason", [
    ("cancel", "cancelled"), ("expired", "deadline"),
    ("ownership", "lease_ownership_unverified"),
])
def test_post_acquisition_fences(mode, reason):
    a = ControlledAuthority()
    end = monotonic()+0.05 if mode == "expired" else monotonic()+10

    def acquire(intent, *, deadline, cancel):
        if mode == "cancel":
            cancel.set()
        elif mode == "expired":
            Event().wait(max(0, deadline-monotonic())+0.02)
        else:
            a.current = False
        return a.acquire(intent, deadline=deadline, cancel=cancel)

    with pytest.raises(ModelCallUnavailable, match=reason):
        a.run(acquire=acquire, deadline=end)
    assert a.calls == [] and a.dispositions == ["not_dispatched"]


def test_precheck_does_not_acquire():
    a = ControlledAuthority()
    a.allowed = False
    with pytest.raises(ModelCallUnavailable, match="authorization_denied"):
        a.run()
    assert a.acquisitions == 0 and a.dispositions == []


def test_foreign_ticket_never_finalized_as_ours():
    a = ControlledAuthority()
    foreign = OwnedLease(CallIntent("fixture_pool", "background"), object())
    with pytest.raises(ModelCallUnavailable, match="lease_identity_unverified"):
        a.run(acquire=lambda *args, **kwargs: foreign)
    assert a.calls == [] and a.dispositions == []


@pytest.mark.parametrize("error", [TimeoutError, ConnectionError, KeyboardInterrupt])
def test_dispatched_exception_is_uncertain_not_released(error):
    a = ControlledAuthority()

    def dispatch(*args, **kwargs):
        a.calls.append(1)
        raise error("controlled")

    with pytest.raises(error):
        a.run(dispatch=dispatch)
    assert a.calls == [1] and a.dispositions == ["uncertain"]


def test_unattested_return_is_uncertain():
    a = ControlledAuthority()
    a.result = "plain_http_response"
    with pytest.raises(ModelCallUnavailable, match="provider_termination_unverified"):
        a.run()
    assert a.dispositions == ["uncertain"]


def test_cancel_after_terminal_suppresses_result_but_can_finalize():
    a = ControlledAuthority()

    def dispatch(*args, **kwargs):
        a.cancel.set()
        return TerminalResult("controlled")

    with pytest.raises(ModelCallUnavailable, match="cancelled"):
        a.run(dispatch=dispatch)
    assert a.dispositions == ["terminal"]


def test_unverified_finalization_suppresses_success_and_no_retry():
    a = ControlledAuthority()
    a.finish_ok = False
    with pytest.raises(ModelCallUnavailable, match="lease_finalization_unverified"):
        a.run()
    assert len(a.calls) == 1 and a.dispositions == ["terminal"]


def test_invalid_deadline_never_acquires():
    a = ControlledAuthority()
    for value in (True, float("nan"), float("inf"), -1):
        with pytest.raises(ValueError):
            a.run(deadline=value)
    assert a.acquisitions == 0
