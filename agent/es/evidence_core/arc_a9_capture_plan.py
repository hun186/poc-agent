"""Convert explicitly selected saved primary captures into a private A9 plan.

Local preflight only: never retrieves, invokes a model, changes flags,
silently drops a case, or attests a production snapshot/egress grant.
"""
from __future__ import annotations

from contextlib import redirect_stdout, redirect_stderr
import os
from pathlib import Path
import re
import sys

from .arc_a9_batch_runner import _prepare_plan, _write_new
from .arc_a9_review_bundle import _private_directory, _valid_case_entry
from .arc_a9_isolated_replay import _read_private
from .arc_acceptance_screen import _valid_policy
from .arc_facet_review_packet import _encoded
from .arc_ordinary_zero_pool import diagnose_zero_pool
from .arc_relax_replay import _prepare
from .arc_relax_annotation_cli import _emit
from .arc_semantic_eval import MAX_CASES
from .arc_tighten_shadow import CandidatePressure

_USAGE = ("python -m agent.es.evidence_core.arc_a9_capture_plan "
          "PRIVATE_CAPTURE_MANIFEST.json NEW_PRIVATE_PLAN.json")
_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\.json\Z")


def prepare_capture_plan(manifest, directory):
    """Return (private plan or None, count-only preflight) for valid manifest.

    Each entry selects one exact capture output (the existing one-case JSON
    list). A nonzero case must meet legacy pilot eligibility; a zero case
    must meet the existing zero-pool diagnostic. Neither is full replay
    parity or an actual semantic verdict. Any ineligible case blocks export.
    """
    if (type(manifest) is not dict or set(manifest) != {"policy", "mode", "cases"}
            or not _valid_policy(manifest["policy"])
            or manifest["mode"] not in ("zero", "nonzero")
            or type(manifest["cases"]) is not list
            or not 1 <= len(manifest["cases"]) <= MAX_CASES):
        return None
    directory = Path(directory)
    _private_directory(directory)
    names, cases, reasons = set(), [], {}
    mode = manifest["mode"]
    for item in manifest["cases"]:
        if (not _valid_case_entry(item, "capture")
                or type(item["capture"]) is not str
                or not _FILENAME.fullmatch(item["capture"])
                or item["capture"] in names):
            return None
        names.add(item["capture"])
        capture = _read_private(directory / item["capture"])
        if (type(capture) is not list or len(capture) != 1
                or type(capture[0]) is not dict):
            return None
        fixture = capture[0]
        pressure = CandidatePressure.from_primary(fixture.get("response"))
        reason = "eligible"
        if (pressure.relation != "eq" or pressure.total != pressure.returned
                or pressure.returned < 1):
            reason = "primary_not_exhausted_or_invalid"
        elif (type(fixture.get("question")) is not str
              or not 0 < len(fixture["question"]) <= 6000
              or fixture["question"] != fixture["question"].strip()):
            reason = "question_invalid"
        elif mode == "zero":
            result = diagnose_zero_pool(fixture)
            if result["status"] != "pool_eligible_for_future_review":
                reason = "zero_pool_ineligible"
        else:
            result = _prepare(fixture)
            if result is None or result.pilot_status != "pilot_candidate_prepared":
                reason = "nonzero_pilot_ineligible"
        reasons[reason] = reasons.get(reason, 0) + 1
        cases.append({"fixture": fixture, **{k: item[k] for k in (
            "facet_names", "min_evidence", "min_sources")}})
    plan = {"policy": manifest["policy"], "mode": mode, "cases": cases}
    # Reuse the exact batch preflight including unique canonical digests
    # and complete aggregate size bound, even for blocked case sets.
    if _prepare_plan(plan) is None:
        return None
    eligible = reasons.get("eligible", 0)
    summary = {"schema": "sraf_arc_a9_capture_plan_preflight_v1",
               "status": "READY_FOR_PRIVATE_REPLAY" if eligible == len(cases) else "BLOCKED",
               "mode": mode, "planned": len(cases), "eligible": eligible,
               "ineligible": len(cases) - eligible, "reason_counts": reasons,
               "replay_parity_proven": False, "capture_identity_proven": False,
               "same_snapshot_proven": False, "production_authorized": False}
    return (plan if eligible == len(cases) else None), summary


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    if len(args) != 2:
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    try:
        source, target = map(Path, args)
        _private_directory(source.parent)
        _private_directory(target.parent)
        if os.path.lexists(target):
            raise ValueError("output_exists")
        manifest = _read_private(source)
        # Existing parser may emit diagnostics; CLI must only emit counts.
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            prepared = prepare_capture_plan(manifest, source.parent)
        if prepared is None:
            raise ValueError("invalid_plan")
        plan, summary = prepared
        if plan is None:
            _emit(summary, sys.stdout)
            return 2
        _encoded(plan)
        _write_new(target, plan)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_CAPTURE_PLAN_OR_WRITE_FAILED"}, sys.stderr)
        return 2
    _emit(summary, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
