"""Bounded sequential private A/B pilot using the existing single-attempt observer.

No provider defaults, production routing, new grants, retries or resume.
The trusted operator constructs fresh runtime objects for every arm and owns
transport deadlines, scope and egress authorization. This is an admission
deadline, not cancellation of an in-flight request or proof of a snapshot.
"""
from __future__ import annotations

import math
from inspect import signature
from pathlib import Path
from time import monotonic

from agent.arc_mode import arc_shadow_enabled
from agent.es.evidence_core.arc_private_json import _read_private
from .arc_deep_attempt_observer import run_journaled_attempt
from .arc_deep_pair_journal import _ARMS, _plan, _inspect, _paths, _require
from .arc_deep_paired_eval import _arm
from .contracts import QueryConstraints
from .coordinator import AdaptiveRequestCoordinator
from .coverage_evaluator import RequestWideCoverageEvaluator
from .trusted_execution_loop import run_trusted_nround


def _preflight(plan, attempts):
    """Check exact inventory and selected shared local inputs before dispatch."""
    expected = {(case["case_ordinal"], arm) for case in plan["cases"] for arm in _ARMS}
    _require(type(attempts) is dict
             and all(type(k) is tuple and len(k) == 2 and type(k[0]) is int
                     and type(k[1]) is str for k in attempts)
             and set(attempts) == expected)
    prepared, seen = {}, set()
    sig = signature(run_trusted_nround)
    for case in plan["cases"]:
        i = case["case_ordinal"]
        comparable = []
        for arm in _ARMS:
            supplied = attempts[(i, arm)]
            _require(type(supplied) is dict and "_observation_capture" not in supplied)
            bound = sig.bind(**supplied)
            bound.apply_defaults()
            kw = dict(bound.arguments)
            kw.pop("_observation_capture")
            c, e, scope = kw["coordinator"], kw["evaluator"], kw["constraints"]
            _require(type(c) is AdaptiveRequestCoordinator
                     and type(e) is RequestWideCoverageEvaluator
                     and type(scope) is QueryConstraints
                     and c._constraints is scope and e._constraints is scope
                     and c.safe_progress()["phase"] == "CREATED"
                     and c._budget.rounds_started == 0 and e._rounds == 0
                     and len(e.targets) == case["required_targets"]
                     and callable(kw["semantic_assessor"]))
            identities = {id(obj) for obj in (c, e, c._budget, c._planner)}
            _require(len(identities) == 4 and not seen.intersection(identities))
            seen.update(identities)
            # Compare local constraints and configured limits, not actual
            # provider models, cache state, data snapshot or callback grants.
            # Budgets start at construction; remaining wall time may differ.
            common = (scope, e.targets, e._min_evidence, e._min_sources,
                      c._groups, c._effective, c._budget._max, c._budget._reserve,
                      c._budget._total_seconds, c._budget._max_preparation,
                      c._budget._max_semantic_batches,
                      *(kw[k] for k in ("authorized_indexes", "query_for_snippet",
                           "max_rounds", "page_size", "max_pages",
                           "request_timeout_seconds", "max_semantic_checks_per_round")))
            comparable.append(common)
            prepared[(i, arm)] = kw
        _require(comparable[0] == comparable[1])
    return prepared


def run_journaled_batch(directory, *, attempts, authorize, deadline):
    """Run a fresh declared batch at most once, alternating A/B order.

    attempts maps (case_ordinal, arm) to explicit run_trusted_nround kwargs.
    No automatic preparation of clients or arbitrary callback factories.
    All inputs are caller-owned, trusted and quiescent for the entire batch.
    authorize must independently approve each exact attempt, twice through
    the existing observer. It is never called for an expired admission.
    Stop on denial, failed/unknown/other terminal, journal error or deadline;
    sufficient and valid bounded stops can continue. No automatic resume.
    """
    _require(callable(authorize) and type(deadline) in (int, float)
             and math.isfinite(deadline)
             and arc_shadow_enabled("SRAF_ARC_DEEP_RESOURCE_METRICS"))
    directory = Path(directory)
    plan = _plan(directory)
    initial = _inspect(directory, plan)
    _require(initial["dispatch_intents"] == 0)
    prepared = _preflight(plan, attempts)

    status = "ALL_DECLARED_ATTEMPTS_RETURNED"
    expired = False

    def window_open():
        now = monotonic()
        return math.isfinite(now) and now < deadline

    def guarded_authorize(binding, kwargs):
        nonlocal expired
        if not window_open():
            expired = True
            return False
        approved = authorize(binding, kwargs)
        if not window_open():
            expired = True
            return False
        return approved is True

    for case in plan["cases"]:
        ordinal = case["case_ordinal"]
        order = _ARMS if ordinal % 2 else tuple(reversed(_ARMS))
        for arm in order:
            if not window_open():
                status = "BATCH_ADMISSION_DEADLINE"
                break
            try:
                _require(_plan(directory) == plan)
                receipt = run_journaled_attempt(
                    directory, ordinal, arm, authorize=guarded_authorize,
                    **prepared[(ordinal, arm)])
                if expired:
                    status = "BATCH_ADMISSION_DEADLINE"
                    break
                if receipt["status"] != "OBSERVATION_SAVED":
                    status = receipt["status"]
                    break
                _, path = _paths(directory, ordinal, arm)
                observation = _read_private(path)["observation"]
                state = _arm(observation, case["required_targets"])["state"]
                if state not in ("sufficient", "bounded_stop"):
                    status = "STOPPED_" + state.upper()
                    break
            except Exception:
                # No private exception details or further dispatch. A
                # corrupt/partial file may block final inspection below.
                status = "STOPPED_ATTEMPT_OR_JOURNAL_ERROR"
                break
        if status != "ALL_DECLARED_ATTEMPTS_RETURNED":
            break
    try:
        _require(_plan(directory) == plan)
        inspected = _inspect(directory, plan)
    except Exception:
        status, inspected = "JOURNAL_INSPECTION_BLOCKED", None
    return {"schema": "sraf_arc_deep_private_batch_v1", "status": status,
            "declared_attempts": len(prepared), "inspection": inspected,
            "same_snapshot_attested": False, "production_authorized": False}
