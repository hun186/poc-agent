"""Private replay of the actual legacy zero-strict fallback.

A zero strict count is not an empty baseline. Run the existing builder
and final refill in an isolated process with legacy configuration, then
bind its private returned rows to the same frozen review packet as A6.
No model, network, live snapshot attestation or production changes.
"""
from __future__ import annotations

import json
import math
import time

from agent.external_capabilities import requirement_acceptance_active
from ..arc_request_budget import current_arc_budget
from .arc_a9_isolated_replay import _run_worker, _TIMEOUT
from .arc_facet_review_packet import _encoded
from .arc_ordinary_zero_review import prepare_zero_review
from .arc_relax_shadow import MAX_ROWS, MAX_ROW_CHARS


def replay_zero_baseline(case, *, deadline):
    if (current_arc_budget() is not None or requirement_acceptance_active()
            or type(deadline) not in (int, float)):
        return None
    try:
        if not math.isfinite(deadline) or time.monotonic() >= deadline:
            return None
        frozen = json.loads(_encoded(case))
        packet = prepare_zero_review(frozen)
        if packet is None:
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0 or requirement_acceptance_active():
            return None
        start = time.monotonic_ns()
        rows, status = _run_worker(frozen, "zero-baseline",
                                   timeout=min(_TIMEOUT, remaining))
        elapsed = (time.monotonic_ns() - start) // 1000000
        if (status != "prepared" or type(rows) is not list
                or not 1 <= len(rows) <= MAX_ROWS
                or time.monotonic() >= deadline or requirement_acceptance_active()):
            return None
        source_count = len(frozen["response"]["hits"]["hits"])
        for row in rows:
            if (type(row) is not dict or row.get("match_policy") != "relaxed"
                    or type(row.get("__sraf_source_hit_ordinal")) is not int
                    or not 0 <= row["__sraf_source_hit_ordinal"] < source_count
                    or type(row.get("text")) is not str
                    or not 0 < len(row["text"]) <= MAX_ROW_CHARS):
                return None
        result = {"schema": "sraf_arc_a9_zero_baseline_v1",
                  "scope": "isolated_legacy_builder_final_refill_zero_strict",
                  "fixture_digest": packet["input_digest"],
                  "strict_count": 0, "baseline_evidence": rows,
                  "baseline_rows": len(rows),
                  "worker_elapsed_ms": elapsed,
                  "elapsed_scope": "parent_wall_clock_includes_worker_startup_validation_and_ipc",
                  "es_calls": 0, "llm_calls": 0,
                  "live_retrieval": False, "production_authorized": False}
        _encoded(result)
        return result
    except (OSError, ValueError, TypeError, KeyError, AttributeError,
            OverflowError, RecursionError):
        return None
