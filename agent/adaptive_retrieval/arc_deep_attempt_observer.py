"""Explicitly authorized private single-attempt deep retrieval observer.

Not a production runner or authority source. A trusted operator supplies the
existing loop's complete scope, clients, assessor, budgets and authorization
callback; no defaults, retries, policy mutation, or report synthesis here.
Only count-only observations are saved. No claim of equivalent snapshots.
"""
from __future__ import annotations

from pathlib import Path

from agent.arc_mode import arc_shadow_enabled
from .arc_deep_pair_journal import (
    _binding, _inspect, _plan, _require, enter_attempt, record_observation,
)
from .arc_deep_paired_eval import _arm
from .arc_deep_resource_metrics import DeepAttemptCapture
from .coordinator import AdaptiveRequestCoordinator
from .coverage_evaluator import RequestWideCoverageEvaluator
from .trusted_execution_loop import run_trusted_nround


def run_journaled_attempt(directory, ordinal, arm, *, authorize, **loop_kwargs):
    """Invoke exactly one existing loop after explicit caller authorization.

    authorize(binding, loop_kwargs) must independently approve the exact
    attempt and runtime arguments. It is checked before intent and again
    immediately before execution. This is not a replacement for the existing
    scope/egress/lease checks inside the supplied runtime callbacks. Caller
    owns the trusted quiescent directory, isolated configuration and hard IO
    deadlines. No automatic retry, including after an interrupted write.
    """
    directory = Path(directory)
    plan = _plan(directory)
    binding = _binding(plan, ordinal, arm)
    _inspect(directory, plan)
    coordinator = loop_kwargs.get("coordinator")
    evaluator = loop_kwargs.get("evaluator")
    targets = plan["cases"][ordinal - 1]["required_targets"]
    _require(callable(authorize)
             and "_observation_capture" not in loop_kwargs
             and type(coordinator) is AdaptiveRequestCoordinator
             and type(evaluator) is RequestWideCoverageEvaluator
             and len(evaluator.targets) == targets
             and coordinator.safe_progress()["phase"] == "CREATED"
             and arc_shadow_enabled("SRAF_ARC_DEEP_RESOURCE_METRICS"))
    # Pass copies of the mappings, not a mutable dispatch dict. Trusted
    # callback still owns all referenced runtime objects and their grants.
    if authorize(dict(binding), dict(loop_kwargs)) is not True:
        return {"status": "AUTHORIZATION_DENIED", "observation_saved": False}
    enter_attempt(directory, ordinal, arm)
    if authorize(dict(binding), dict(loop_kwargs)) is not True:
        return {"status": "AUTHORIZATION_REVOKED", "observation_saved": False}
    capture = DeepAttemptCapture(coordinator)
    result = None
    try:
        actual = run_trusted_nround(**loop_kwargs, _observation_capture=capture)
    except Exception:
        state = "raised"
    else:
        state = "returned"
        result = actual.safe_audit()
    observation = {"attempt_state": state, "result": result,
                   "resource": capture.resource, "callbacks": capture.callbacks,
                   "rounds": capture.rounds if capture.rounds or state == "returned" else None}
    try:
        _arm(observation, targets)
    except (ValueError, TypeError, KeyError, OverflowError):
        # A returned result without complete measurements is not verified.
        # Retain independently valid costs/rounds, never invent a safe audit.
        observation.update(attempt_state="unknown", result=None)
        try:
            _arm(observation, targets)
        except (ValueError, TypeError, KeyError, OverflowError):
            return {"status": "CAPTURE_INVALID_INTENT_ONLY", "observation_saved": False}
    # Save exactly once. A filesystem exception leaves the intent unresolved
    # (or an invalid partial file); callers must not dispatch again.
    record_observation(directory, ordinal, arm, {"binding": binding, "observation": observation})
    return {"status": "OBSERVATION_SAVED", "observation_saved": True,
            "attempt_state": observation["attempt_state"]}
