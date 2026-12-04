"""Offline aggregate of saved A9 whole-pair attempt observations.

An operator-declared inventory is required. Match every observed attempt
to that inventory; no per-arm costs, provider totals or completeness proof.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from .arc_relax_annotation_cli import _load, _emit
from .arc_resource_eval import _nearest_rank
from .arc_semantic_eval import MAX_CASES, _ratio

_METRICS = ("elapsed_ms", "report_callback_attempts", "semantic_callback_attempts")
_UNKNOWN = ("provider_calls", "prompt_tokens", "completion_tokens")
_STRATA = ("zero_semantic", "nonzero_semantic", "nonzero_heuristic")
_USAGE = ("python -m agent.es.evidence_core.arc_a9_attempt_summary "
          "PRIVATE_ATTEMPT_OBSERVATIONS.json")


def _inventory(items):
    if type(items) is not list or not 1 <= len(items) <= MAX_CASES:
        return None
    result = {}
    for item in items:
        if (type(item) is not dict or set(item) != {"fixture_digest", "status"}
                or type(item["fixture_digest"]) is not str
                or re.fullmatch(r"[0-9a-f]{64}", item["fixture_digest"]) is None
                or item["fixture_digest"] in result
                or item["status"] not in ("completed", "incomplete")):
            return None
        result[item["fixture_digest"]] = item["status"]
    return result


def _stratum(obs, status):
    if (type(obs) is not dict or set(obs) != {
            "schema", "scope", "mode", "semantic_enabled", *_METRICS, *_UNKNOWN,
            "complete_transport_totals", "production_authorized"}
            or obs["schema"] != "sraf_arc_a9_frozen_attempt_observation_v1"
            or obs["scope"] != "entire_frozen_pair_parent_wall_clock_and_callback_attempts"
            or obs["mode"] not in ("zero", "nonzero")
            or type(obs["semantic_enabled"]) is not bool
            or (obs["mode"] == "zero" and not obs["semantic_enabled"])
            or any(obs[k] is not None for k in _UNKNOWN)
            or any(obs[k] is not False for k in (
                "complete_transport_totals", "production_authorized"))
            or any(type(obs[k]) is not int or not 0 <= obs[k] <= limit
                   for k, limit in zip(_METRICS, (10**12, 2, 1)))):
        return None
    reports, semantic = obs["report_callback_attempts"], obs["semantic_callback_attempts"]
    enabled = obs["semantic_enabled"]
    if ((not enabled and semantic)
            or (enabled and reports and semantic != 1)):
        return None
    if status == "completed" and (
            semantic != int(enabled)
            or reports not in ((1, 2) if obs["mode"] == "zero" else (2,))):
        return None
    return obs["mode"] + ("_semantic" if enabled else "_heuristic")


def _metrics(rows):
    return {key: {"total": sum(row[key] for row in rows) if rows else None,
                  "p50": _nearest_rank([row[key] for row in rows], 50),
                  "p95": _nearest_rank([row[key] for row in rows], 95)}
            for key in _METRICS}


def _summarize(rows):
    completed = [obs for status, obs in rows if status == "completed"]
    incomplete = [obs for status, obs in rows if status == "incomplete"]
    return {"attempted": len(rows), "completed": len(completed),
            "incomplete": len(incomplete),
            "incomplete_ratio": _ratio(len(incomplete), len(rows)),
            "all_attempts": _metrics([obs for _, obs in rows]),
            "completed_attempts": _metrics(completed),
            "incomplete_attempts": _metrics(incomplete)}


def summarize_attempt_observations(data):
    """Return count-only aggregate or None for invalid or missing records.

    No reports, digests or callback inputs are emitted. A declared inventory
    with all failures is valid. One attempt per fixture; no claim that all
    real attempts were declared, that workloads match, or that usage is full.
    """
    if type(data) is not dict or set(data) != {"attempts", "observations"}:
        return None
    inventory = _inventory(data["attempts"])
    observations = data["observations"]
    if (inventory is None or type(observations) is not list
            or len(observations) != len(inventory)):
        return None
    seen, rows = set(), []
    strata = {key: [] for key in _STRATA}
    for record in observations:
        if type(record) is not dict or set(record) != {"attempt", "observation"}:
            return None
        identity = _inventory([record["attempt"]])
        if identity is None:
            return None
        digest, status = next(iter(identity.items()))
        if digest in seen or inventory.get(digest) != status:
            return None
        seen.add(digest)
        obs = record["observation"]
        stratum = _stratum(obs, status)
        if stratum is None:
            return None
        rows.append((status, obs))
        strata[stratum].append((status, obs))
    return {
        "schema": "sraf_arc_a9_frozen_attempt_summary_v1",
        "scope": "declared_whole_pair_observations_not_arm_or_provider_cost",
        "overall": _summarize(rows),
        "by_mode": {key: _summarize(strata[key]) for key in _STRATA},
        "declared_inventory_matched": True,
        "inventory_completeness_proven": False,
        **dict.fromkeys(_UNKNOWN),
        "complete_transport_totals": False,
        "production_authorized": False,
    }


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    if len(args) != 1:
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    try:
        result = summarize_attempt_observations(_load(Path(args[0])))
        if result is None:
            raise ValueError("invalid_attempt_observations")
    except (OSError, ValueError, TypeError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_ATTEMPT_OBSERVATIONS"}, sys.stderr)
        return 2
    _emit({"status": "EVALUATED_OFFLINE", "result": result}, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
