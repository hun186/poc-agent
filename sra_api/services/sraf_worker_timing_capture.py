"""Private, single-execution ordinary Worker timing observations.

Not EtaSample, a live profile, or an attestation. No identifiers, logging,
persistence, callbacks, provider access or production composition.
"""
from dataclasses import dataclass
import threading
import time


_PHASES = ("agent_execution", "docx_export", "finalizing")
_MAX_NS = 86_400 * 1_000_000_000


@dataclass(frozen=True)
class PhaseObservation:
    phase: str
    duration_ms: int


@dataclass(frozen=True)
class WorkerTimingObservation:
    outcome: str
    phases: tuple[PhaseObservation, ...]
    # UTC observation at readback, not the durable transition timestamp.
    observed_end_epoch_ms: int
    execution_mode: str = "ordinary"


class OrdinaryWorkerTimingCapture:
    """One explicitly supplied in-process capture; never implicitly enabled.

    Capture starts on Worker entry after claim, and later phases after their
    durable CAS returns. Final timing includes terminal state readback.
    A lost process or unreadable terminal row leaves observation absent.
    """
    _phases = _PHASES
    _execution_mode = "ordinary"

    def __init__(self):
        self._lock = threading.Lock()
        self._used = False
        self._starts = []
        self._observation = None

    @property
    def observation(self):
        with self._lock:
            return self._observation

    def _begin(self):
        with self._lock:
            if self._used:
                return False
            self._used = True
            try:
                self._starts = [time.monotonic_ns()]
                return True
            except Exception:
                return False

    def _mark(self, phase):
        with self._lock:
            try:
                if (not self._starts or len(self._starts) >= len(self._phases)
                        or self._phases[len(self._starts)] != phase):
                    self._starts.clear()
                    return
                now = time.monotonic_ns()
                if now < self._starts[-1]:
                    self._starts.clear()
                    return
                self._starts.append(now)
            except Exception:
                self._starts.clear()

    def _finish(self, outcome):
        with self._lock:
            try:
                if (not self._starts or outcome not in ("word_committed", "failed")
                        or (outcome == "word_committed" and len(self._starts) != len(self._phases))):
                    return
                end = time.monotonic_ns()
                epoch = time.time_ns() // 1_000_000
                if end < self._starts[-1] or end - self._starts[0] > _MAX_NS:
                    return
                phases = tuple(PhaseObservation(phase, (end - start) // 1_000_000)
                               for phase, start in zip(self._phases, self._starts))
                # Sub-millisecond phases cannot satisfy #756 positive duration.
                if any(p.duration_ms <= 0 for p in phases) or epoch <= 0:
                    return
                self._observation = WorkerTimingObservation(outcome, phases, epoch, self._execution_mode)
            except Exception:
                pass
            finally:
                self._starts.clear()


class DeepWorkerTimingCapture(OrdinaryWorkerTimingCapture):
    """Distinct deep path; no durable finalizing phase exists here."""
    _phases = ("agent_execution", "docx_export")
    _execution_mode = "adaptive_multiround"
