"""Inspect a stopped private A9 batch journal without provider work.

Only for a quiescent, trusted local operator directory. No resume, retry,
attestation, repair of corrupt records, or acceptance of a partial batch.
"""
from __future__ import annotations

import sys
from pathlib import Path

from .arc_a9_attempt_summary import _inventory, _stratum
from .arc_a9_batch_runner import _write_new
from .arc_a9_frozen_review import _valid_pair
from .arc_a9_isolated_replay import _read_private
from .arc_a9_joint_review import _MODES, _match_batch_observations
from .arc_a9_paired_adapter_comparison import compare_paired_adapter_observations
from .arc_a9_review_bundle import _private_directory, _valid_case_entry, prepare_review_bundle
from .arc_acceptance_screen import _valid_policy
from .arc_facet_review_packet import _encoded
from .arc_relax_annotation_cli import _emit
from .arc_semantic_eval import MAX_CASES

_USAGE = ("python -m agent.es.evidence_core.arc_a9_batch_inspection "
          "inspect PRIVATE_BATCH_DIR | rebuild PRIVATE_BATCH_DIR NEW_PRIVATE_REVIEW_DIR")


def _read_journal(directory):
    directory = Path(directory)
    _private_directory(directory)
    plan = _read_private(directory / "plan.json")
    if (type(plan) is not dict or set(plan) != {
            "schema", "policy", "mode", "semantic_enabled", "cases"}
            or plan["schema"] != "sraf_arc_a9_private_batch_plan_v1"
            or not _valid_policy(plan["policy"])
            or plan["mode"] not in ("zero", "nonzero")
            or type(plan["semantic_enabled"]) is not bool
            or (plan["mode"] == "zero" and not plan["semantic_enabled"])
            or type(plan["cases"]) is not list
            or not 1 <= len(plan["cases"]) <= MAX_CASES
            or any(not _valid_case_entry(c, "fixture_digest") for c in plan["cases"])):
        return None
    inventory = _inventory([{"fixture_digest": c["fixture_digest"], "status": "incomplete"}
                            for c in plan["cases"]])
    if inventory is None:
        return None
    mode = plan["mode"] + ("_semantic" if plan["semantic_enabled"] else "_heuristic")
    allowed = {"plan.json", "manifest.json", "review"}
    for i in range(1, len(inventory) + 1):
        allowed.update(("entered-%03d.json" % i, "result-%03d.json" % i))
    names = set()
    for path in directory.iterdir():
        if path.name not in allowed:
            return None
        names.add(path.name)
    entries, observations, models = [], [], set()
    states = dict.fromkeys(("completed", "incomplete", "entered_unknown", "unentered"), 0)
    stopped = False
    for i, case in enumerate(plan["cases"], 1):
        mark, name = "entered-%03d.json" % i, "result-%03d.json" % i
        digest = case["fixture_digest"]
        if mark not in names:
            if name in names:
                return None
            states["unentered"] += 1
            stopped = True
            continue
        if stopped or _read_private(directory / mark) != {
                "fixture_digest": digest, "state": "dispatch_intent"}:
            return None
        if name not in names:
            states["entered_unknown"] += 1
            stopped = True
            continue
        result = _read_private(directory / name)
        if (type(result) is not dict or set(result) != {
                "pair", "attempt", "observation", "adapter_observation"}
                or _inventory([result["attempt"]]) is None
                or result["attempt"]["fixture_digest"] != digest
                or _stratum(result["observation"], result["attempt"]["status"]) != mode):
            return None
        status, pair = result["attempt"]["status"], result["pair"]
        if status == "completed":
            if (not _valid_pair(pair) or pair["fixture_digest"] != digest
                    or _MODES[pair["candidate_policy"]] != mode):
                return None
            models.add(pair["model"])
            if len(models) != 1:
                return None
            if _match_batch_observations(
                    {"cases": [{"pair": pair}]},
                    {"observations": [result]}, pair["candidate_policy"]) is None:
                return None
        else:
            if pair is not None:
                return None
            stopped = True
        states[status] += 1
        entries.append({"result": result, **{k: case[k] for k in (
            "facet_names", "min_evidence", "min_sources")}})
        observations.append({k: result[k] for k in (
            "attempt", "observation", "adapter_observation")})
    attempts = [r["attempt"] for r in observations]
    resource = None
    if observations:
        resource = compare_paired_adapter_observations(
            {"attempts": attempts, "observations": observations})
        if resource is None:
            return None
    all_saved = len(entries) == len(inventory)
    manifest = {"policy": plan["policy"], "attempts": attempts, "cases": entries}
    if "manifest.json" in names:
        if not all_saved or _encoded(_read_private(directory / "manifest.json")) != _encoded(manifest):
            return None
    if "review" in names:
        if not all_saved or "manifest.json" not in names:
            return None
        _private_directory(directory / "review")
    # The existing review directory may contain operator-edited labels.
    # Inspection never reads or replaces them, and cannot attest their state.
    summary = {"schema": "sraf_arc_a9_private_batch_inspection_v1",
               "status": "ALL_RESULTS_SAVED" if all_saved else "BLOCKED_PARTIAL_BATCH",
               "candidate_mode": mode, "planned": len(inventory),
               "saved_results": len(entries), **states,
               "manifest_present_and_matched": "manifest.json" in names,
               "review_directory_present": "review" in names,
               "saved_results_only_resources": resource,
               "all_planned_results_saved": all_saved,
               "capture_identity_proven": False, "same_snapshot_proven": False,
               "complete_transport_totals": False, "production_authorized": False}
    return summary, manifest if all_saved else None


def inspect_private_batch(directory):
    """Count-only structural inspection; missing or corrupt records fail closed."""
    try:
        inspected = _read_journal(directory)
        return None if inspected is None else inspected[0]
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return None


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    if not ((len(args) == 2 and args[0] == "inspect")
            or (len(args) == 3 and args[0] == "rebuild")):
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    try:
        inspected = _read_journal(args[1])
        if inspected is None:
            raise ValueError("invalid_journal")
        summary, manifest = inspected
        if args[0] == "inspect":
            _emit({"status": "INSPECTED_OFFLINE", "result": summary}, sys.stdout)
            return 0
        if manifest is None:
            _emit({"status": "REBUILD_BLOCKED_PARTIAL_BATCH"}, sys.stderr)
            return 2
        bundle = prepare_review_bundle(manifest)
        if bundle is None:
            raise ValueError("invalid_bundle")
        for value in bundle.values():
            _encoded(value)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_PRIVATE_BATCH"}, sys.stderr)
        return 2
    try:
        # Rebuild elsewhere; never alter the source journal or old labels.
        target = Path(args[2])
        if target.resolve().is_relative_to(Path(args[1]).resolve()):
            raise ValueError("target_inside_source")
        target.mkdir(mode=0o700, exist_ok=False)
        _private_directory(target)
        for name, value in bundle.items():
            _write_new(target / name, value)
    except (OSError, ValueError):
        _emit({"status": "REBUILD_NOT_CREATED_OR_PARTIAL"}, sys.stderr)
        return 2
    _emit({"status": "PRIVATE_REVIEW_BUNDLE_REBUILT",
           "attempts": summary["planned"], "completed": summary["completed"]}, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
