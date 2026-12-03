"""Private count-only observation of a single frozen A9 pair attempt.

No additional provider call, grant, automatic retry or inferred token usage.
The observation covers the entire pair, not independent per-arm costs.
"""
from __future__ import annotations

import hashlib
import json
import time

from .arc_a9_frozen_report_pair import run_frozen_report_pair
from .arc_a9_zero_strict_report_pair import run_zero_strict_report_pair
from .arc_facet_review_packet import _encoded
from .arc_relax_replay import _MAX_CASE_BYTES


def observe_frozen_attempt(case, *, mode, authorize, report_call, deadline,
                           authorize_a6=None, assess_a6=None):
    """Return a private pair (or None) and a count-only observation.

    Callbacks remain caller-owned and independently authorized by the
    original runners. Only explicit calls reaching the callback boundary
    are counted; callback attempts are not transport or provider receipts.
    Invalid inputs without a bounded fixture identity return None.
    """
    if (type(mode) is not str or mode not in ("nonzero", "zero")
            or type(case) is not dict or not callable(authorize)
            or not callable(report_call)
            or ((authorize_a6 is None) != (assess_a6 is None))
            or (authorize_a6 is not None and
                (not callable(authorize_a6) or not callable(assess_a6)))
            or (mode == "zero" and authorize_a6 is None)):
        return None
    started = time.monotonic_ns()
    try:
        raw = (_encoded(case) if mode == "zero" else
               json.dumps(case, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8"))
        if not 0 < len(raw) <= _MAX_CASE_BYTES:
            return None
        frozen = json.loads(raw)
        digest = hashlib.sha256(raw).hexdigest()
    except (TypeError, ValueError, RecursionError, UnicodeError):
        return None

    report_attempts = semantic_attempts = 0

    def observed_report(*args, **kwargs):
        nonlocal report_attempts
        report_attempts += 1
        return report_call(*args, **kwargs)

    def observed_semantic(batch):
        nonlocal semantic_attempts
        semantic_attempts += 1
        return assess_a6(batch)

    runner = run_zero_strict_report_pair if mode == "zero" else run_frozen_report_pair
    pair = runner(
        frozen, authorize=authorize, report_call=observed_report, deadline=deadline,
        authorize_a6=authorize_a6,
        assess_a6=observed_semantic if assess_a6 is not None else None)
    if pair is not None and (
            pair["fixture_digest"] != digest
            or sum(row["report_callback_attempts"]
                   for row in pair["synthesis_observations"].values()) != report_attempts
            or pair.get("semantic_callback_attempts", 0) != semantic_attempts):
        pair = None
    return {
        "pair": pair,
        "attempt": {"fixture_digest": digest,
                    "status": "completed" if pair is not None else "incomplete"},
        "observation": {
            "schema": "sraf_arc_a9_frozen_attempt_observation_v1",
            "scope": "entire_frozen_pair_parent_wall_clock_and_callback_attempts",
            "mode": mode,
            "semantic_enabled": assess_a6 is not None,
            "elapsed_ms": (time.monotonic_ns() - started) // 1000000,
            "report_callback_attempts": report_attempts,
            "semantic_callback_attempts": semantic_attempts,
            "provider_calls": None, "prompt_tokens": None,
            "completion_tokens": None,
            "complete_transport_totals": False,
            "production_authorized": False,
        },
    }
