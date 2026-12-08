"""Private, offline model-slot admission policy; no queue or provider I/O.

A trusted arbiter must observe counts, decide and acquire a slot atomically
for one attested shared resource pool. This function alone acquires nothing,
does not authenticate a caller and must not be wired as a production default.
"""
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class PoolSnapshot:
    capacity: int
    foreground_reserve: int
    foreground_active: int
    background_active: int
    foreground_waiting: int


@dataclass(frozen=True)
class AdmissionDecision:
    admit: bool
    reason: str


def decide_admission(
    snapshot: PoolSnapshot | None, *, traffic: Literal["foreground", "background"]
) -> AdmissionDecision:
    """Conservative nonpreemptive decision for the next single model call.

    Keep a background ceiling of capacity minus foreground reserve. An
    explicitly attested one-slot pool uses reserve zero and allows idle
    background work; it cannot promise immediate foreground admission.
    Queue fairness/order, in-flight calls, cancellation, provider deadlines
    and authorization remain the responsibility of the existing arbiter.
    """
    if type(traffic) is not str or traffic not in ("foreground", "background"):
        return AdmissionDecision(False, "unknown_traffic")
    if type(snapshot) is not PoolSnapshot:
        return AdmissionDecision(False, "unknown_pool")
    s = snapshot
    if (
        type(s.capacity) is not int or not 1 <= s.capacity <= 128
        or type(s.foreground_reserve) is not int
        or not (s.foreground_reserve == 0 if s.capacity == 1
                else 1 <= s.foreground_reserve < s.capacity)
        or any(type(v) is not int or not 0 <= v <= 65536
               for v in (s.foreground_active, s.background_active,
                         s.foreground_waiting))
    ):
        return AdmissionDecision(False, "invalid_pool")
    if s.foreground_active + s.background_active >= s.capacity:
        return AdmissionDecision(False, "capacity_busy")
    if traffic == "foreground":
        return AdmissionDecision(True, "foreground_slot")
    if s.foreground_waiting:
        return AdmissionDecision(False, "foreground_waiting")
    if s.background_active >= s.capacity - s.foreground_reserve:
        return AdmissionDecision(False, "foreground_reserve")
    return AdmissionDecision(True, "background_slot")
