"""Private guarded call lifecycle; an independently trusted lease owner is required.

No implementation of a distributed lease owner, provider transport, grant,
or production startup is supplied here. Never adapt a TTL-only client lease
as proof of provider termination.
"""
from dataclasses import dataclass
from threading import Event
from time import monotonic
from typing import Literal


class ModelCallUnavailable(RuntimeError):
    """Fixed lifecycle failure category, without prompt/endpoint details."""


@dataclass(frozen=True, eq=False, repr=False)
class CallIntent:
    pool: str
    traffic: Literal["foreground", "background"]


@dataclass(frozen=True, eq=False, repr=False)
class OwnedLease:
    intent: CallIntent
    handle: object


@dataclass(frozen=True, repr=False)
class TerminalResult:
    """Trusted transport attests the physical operation ended, not just HTTP."""
    value: object


def _check_time(deadline, cancel):
    if cancel is not None and cancel.is_set():
        raise ModelCallUnavailable("cancelled")
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ModelCallUnavailable("deadline")
    return remaining


def guarded_model_call(
    intent: CallIntent, *, deadline: float, cancel: Event | None = None,
    authorize, acquire, is_current, dispatch, finish,
):
    """Run at most one authorized operation using one external lease owner.

    All callbacks are trusted internal bindings for this exact intent and
    physical transmission, never user callbacks. acquire must return the
    exact owned lease or handle its own rollback on failure. finish must
    atomically account for the exact owned lease and return True only when
    the disposition is durably accepted by the authority. In particular,
    uncertain is a quarantine/hold, NOT release or TTL-only recovery.
    No retries, no default backend, no fallback on denial.
    The transport must honor the remaining budget; this wrapper does not
    interrupt arbitrary blocking callbacks or prove a provider stopped.
    """
    if (type(intent) is not CallIntent
            or type(intent.pool) is not str or not 1 <= len(intent.pool) <= 128
            or type(intent.traffic) is not str
            or intent.traffic not in ("foreground", "background")
            or type(deadline) not in (int, float) or not 0 < deadline < 1e15
            or (cancel is not None and not isinstance(cancel, Event))
            or not all(callable(c) for c in (authorize, acquire, is_current, dispatch, finish))):
        raise ValueError("invalid_model_call_contract")
    _check_time(deadline, cancel)
    if authorize(intent) is not True:
        raise ModelCallUnavailable("authorization_denied")
    _check_time(deadline, cancel)
    lease = acquire(intent, deadline=deadline, cancel=cancel)
    # A foreign/malformed lease cannot be finalized using this intent. The
    # lease owner is responsible for rejecting/rolling back such a response.
    if type(lease) is not OwnedLease or lease.intent is not intent or lease.handle is None:
        raise ModelCallUnavailable("lease_identity_unverified")
    disposition = "not_dispatched"
    try:
        _check_time(deadline, cancel)
        if authorize(intent) is not True:
            raise ModelCallUnavailable("authorization_revoked")
        if is_current(lease) is not True:
            raise ModelCallUnavailable("lease_ownership_unverified")
        remaining = _check_time(deadline, cancel)
        # From here, an exception or unverified reply cannot prove absence
        # of provider work, even if the HTTP client has already returned.
        disposition = "uncertain"
        result = dispatch(intent, lease, timeout=remaining)
        if type(result) is not TerminalResult:
            raise ModelCallUnavailable("provider_termination_unverified")
        disposition = "terminal"
        _check_time(deadline, cancel)
        return result.value
    finally:
        # No success delivery if the authority cannot account for the lease.
        try:
            accepted = finish(lease, disposition=disposition)
        except Exception:
            raise ModelCallUnavailable("lease_finalization_unverified") from None
        if accepted is not True:
            raise ModelCallUnavailable("lease_finalization_unverified")
