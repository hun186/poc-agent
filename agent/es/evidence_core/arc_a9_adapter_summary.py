"""Aggregate saved frozen A9 callback-local adapter observations.

Only observed adapter attempts and returned usage; never full arm costs,
provider billing, or proof of capture identity. No private inputs emitted.
"""
from __future__ import annotations

import sys
from pathlib import Path

from .arc_a9_attempt_summary import (
    _STRATA, _stratum, summarize_attempt_observations,
)
from .arc_ordinary_resource_projection import _project, _SCHEMA_V2, _TOKENS
from .arc_relax_annotation_cli import _load, _emit
from .arc_resource_eval import _nearest_rank
from .arc_semantic_eval import MAX_CASES, _ratio

_SLOTS = ("semantic", "baseline_report", "candidate_report")
_USAGE = ("python -m agent.es.evidence_core.arc_a9_adapter_summary "
          "PRIVATE_ADAPTER_OBSERVATIONS.json")


def _validate_sidecar(sidecar, obs, status):
    if (type(sidecar) is not dict or set(sidecar) != {
            "schema", "scope", "callbacks", "complete_transport_totals",
            "production_authorized"}
            or sidecar["schema"] != "sraf_arc_a9_callback_adapter_observation_v1"
            or sidecar["scope"] != "entered_callback_adapter_observation_not_full_arm_or_transport_totals"
            or sidecar["complete_transport_totals"] is not False
            or sidecar["production_authorized"] is not False
            or type(sidecar["callbacks"]) is not dict
            or set(sidecar["callbacks"]) != set(_SLOTS)):
        return None
    slots = sidecar["callbacks"]
    reports = obs["report_callback_attempts"]
    expected = (bool(obs["semantic_callback_attempts"]), reports >= 1, reports == 2)
    for slot, entered in zip(_SLOTS, expected):
        record = slots[slot]
        if not entered:
            if record is not None:
                return None
            continue
        if (type(record) is not dict or record.get("schema") != _SCHEMA_V2
                or _project(record, "completed" if status == "completed" else "failed") is None):
            return None
    # A raised callback cannot be followed by another entered callback.
    ordered = [slots[k] for k in _SLOTS if slots[k] is not None]
    if any(record["outcome"] == "raised" for record in ordered[:-1]):
        return None
    return slots


def _slot_summary(records):
    entered = [r for r in records if r is not None]
    projected = [_project(r, "failed")[0] for r in entered]
    counts = [r["llm_calls"] for r in projected]
    observed_attempts = sum(counts)
    result = {
        "entered_callbacks": len(entered),
        "unentered_callbacks": len(records) - len(entered),
        "raised_callbacks": sum(r["outcome"] == "raised" for r in entered),
        "callbacks_without_observed_llm_adapter": counts.count(0),
        "llm_adapter_attempts": observed_attempts,
        "es_adapter_attempts": sum(r["es_calls"] for r in projected),
        "usage": {},
    }
    for key in _TOKENS:
        entries = [r["ollama_reported_usage"][key] for r in entered]
        known = sum(r["known_attempts"] for r in entries)
        observed = [r["observed_sum"] for r in entries if r["known_attempts"]]
        full = [r["observed_sum"] for n, r in zip(counts, entries)
                if n > 0 and r["known_attempts"] == n]
        partial = sum(0 < r["known_attempts"] < n for n, r in zip(counts, entries))
        result["usage"][key] = {
            "known_adapter_attempts": known,
            "missing_adapter_attempts": observed_attempts - known,
            "observed_adapter_coverage": _ratio(known, observed_attempts),
            "observed_sum_including_partial": sum(observed) if observed else None,
            "fully_observed_callback_records": len(full),
            "partially_observed_callback_records": partial,
            "unobserved_entered_callback_records": len(entered) - len(full) - partial,
            "fully_observed_callback_sum": sum(full) if full else None,
            "fully_observed_callback_p50": _nearest_rank(full, 50),
            "fully_observed_callback_p95": _nearest_rank(full, 95),
        }
    return result


def _group(rows):
    subsets = {"all_attempts": rows,
               "completed_attempts": [r for r in rows if r[0] == "completed"],
               "incomplete_attempts": [r for r in rows if r[0] == "incomplete"]}
    return {name: {"attempts": len(subset),
                   "callbacks": {slot: _slot_summary([slots[slot] for _, slots in subset])
                                 for slot in _SLOTS}}
            for name, subset in subsets.items()}


def summarize_adapter_observations(data):
    """Validate inventory, original attempt records and exact callback slots.

    Sidecars are operator-associated, not cryptographic capture receipts.
    Coverage applies only to instrumented LLM adapter attempts; no observed
    adapters is not proof of no model calls. Partial sums are never used
    in the fully observed callback distribution.
    """
    if (type(data) is not dict or set(data) != {"attempts", "observations"}
            or type(data["observations"]) is not list
            or not 1 <= len(data["observations"]) <= MAX_CASES):
        return None
    records = data["observations"]
    if any(type(r) is not dict or set(r) != {
            "attempt", "observation", "adapter_observation"} for r in records):
        return None
    original = summarize_attempt_observations({
        "attempts": data["attempts"],
        "observations": [{k: r[k] for k in ("attempt", "observation")} for r in records]})
    if original is None:
        return None
    rows, strata = [], {k: [] for k in _STRATA}
    for record in records:
        status, obs = record["attempt"]["status"], record["observation"]
        slots = _validate_sidecar(record["adapter_observation"], obs, status)
        if slots is None:
            return None
        entry = (status, slots)
        rows.append(entry)
        strata[_stratum(obs, status)].append(entry)
    return {"schema": "sraf_arc_a9_callback_adapter_summary_v1",
            "scope": "observed_callback_adapters_not_full_arm_or_provider_cost",
            "attempt_summary": original,
            "overall": _group(rows),
            "by_mode": {k: _group(strata[k]) for k in _STRATA},
            "capture_identity_proven": False,
            "complete_transport_totals": False,
            "production_authorized": False}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    if len(args) != 1:
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    try:
        result = summarize_adapter_observations(_load(Path(args[0])))
        if result is None:
            raise ValueError("invalid_adapter_observations")
    except (OSError, ValueError, TypeError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_ADAPTER_OBSERVATIONS"}, sys.stderr)
        return 2
    _emit({"status": "EVALUATED_OFFLINE", "result": result}, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
