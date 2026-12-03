"""Process-isolated A9 offline A6 builder/refill pair, not live reports.

One private frozen first-primary case. No service calls, production flag
mutation, semantic approval or full-report resource claims.
"""
from __future__ import annotations

from contextlib import redirect_stdout, redirect_stderr
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

from agent.es.date_refill import refill_date_filtered_evidence

from .arc_relax_replay import _prepare, _run_pipeline_arm, _MAX_CASE_BYTES
from .arc_ordinary_zero_pool import diagnose_zero_pool
from .arc_semantic_review import _unique_pairs
from .arc_tighten_shadow import CandidatePressure

_ROOT = Path(__file__).resolve().parents[3]
_MODULE = "agent.es.evidence_core.arc_a9_isolated_replay"
_MAX_RESULT_BYTES = 8 * 1024 * 1024
_TIMEOUT = 60
_USAGE = "python -m " + _MODULE + " --run PRIVATE_CASE.json"


def _read_private(path):
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("private_input_unsupported")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or not 0 < info.st_size <= _MAX_CASE_BYTES):
            raise ValueError("private_input_required")
        raw = stream.read(_MAX_CASE_BYTES + 1)
    if not 0 < len(raw) <= _MAX_CASE_BYTES:
        raise ValueError("input_size")
    return json.loads(raw, object_pairs_hook=_unique_pairs)


def _child_env():
    # Do not inherit provider credentials, deployment flags or Python path.
    # The interpreter and repository are explicitly selected by this process.
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
    env.update({"PYTHONHASHSEED": "0", "SRAF_ARC_MODE": "off",
                "SRAF_TOPIC_MATCH_ADAPTIVE": "off", "SRAF_EVIDENCE_RESCUE": "0"})
    return env


def _run_child(case, pilot, *, timeout=_TIMEOUT):
    return _run_worker(case, "candidate" if pilot else "baseline", timeout=timeout)


def _run_worker(case, arm, *, timeout=_TIMEOUT):
    if arm not in ("baseline", "candidate", "zero-baseline"):
        raise ValueError("invalid_worker_arm")
    raw = json.dumps(case, ensure_ascii=True, allow_nan=False,
                     separators=(",", ":")).encode("ascii")
    if len(raw) > _MAX_RESULT_BYTES:
        raise ValueError("input_size")
    try:
        result = subprocess.run(
            [sys.executable, "-m", _MODULE, "--worker", arm],
            cwd=_ROOT, env=_child_env(), input=raw,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired:
        raise TimeoutError("arm_timeout") from None
    if result.returncode != 0 or len(result.stdout) > _MAX_RESULT_BYTES:
        return None, "isolated_worker_failed"
    parsed = json.loads(result.stdout, object_pairs_hook=_unique_pairs)
    if (type(parsed) is not dict or set(parsed) != {"rows", "status"}
            or parsed["status"] not in ("prepared", "unexpected_refill",
                                         "final_selection_changed", "pilot_builder_declined")):
        return None, "isolated_worker_failed"
    if parsed["status"] == "prepared" and type(parsed["rows"]) is list:
        return parsed["rows"], "prepared"
    if parsed["rows"] is None and parsed["status"] != "prepared":
        return None, parsed["status"]
    return None, "isolated_worker_failed"


def _worker(arm):
    raw = sys.stdin.buffer.read(_MAX_RESULT_BYTES + 1)
    if not 0 < len(raw) <= _MAX_RESULT_BYTES:
        return 2
    case = json.loads(raw, object_pairs_hook=_unique_pairs)
    # Suppress builder diagnostics in the private protocol; never echo
    # input or exception text. Parent sees only this bounded JSON response.
    with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
        if arm == "zero-baseline":
            if diagnose_zero_pool(case)["status"] != "pool_eligible_for_future_review":
                return 2
        else:
            prepared = _prepare(case)
            if prepared is None or prepared.pilot_status != "pilot_candidate_prepared":
                return 2
        groups = [set(g) for g in case["groups"]]
        pressure = CandidatePressure.from_primary(case["response"])
        rows, status = _run_pipeline_arm(case, groups, pressure, arm == "candidate",
                                         refill=refill_date_filtered_evidence)
        payload = json.dumps({"rows": rows, "status": status},
                             ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    if len(payload) > _MAX_RESULT_BYTES:
        return 2
    print(payload)
    return 0


def evaluate_isolated_case(case, *, arm_runner=_run_child):
    """Run the real legacy A6 offline pipeline with independent arm processes."""
    prepared = _prepare(case, check_pipeline=True, measure_pipeline=True,
                        arm_runner=arm_runner)
    if prepared is None:
        return None
    status = ("MEASURED_OFFLINE_PAIR" if prepared.pipeline_status == "pipeline_parity"
              else "INCOMPLETE" if prepared.pipeline_status == "not_pilot_eligible"
              else "BLOCKED")
    return {"schema": "sraf_arc_a9_isolated_builder_pair_v1",
            "scope": "frozen_nonzero_strict_offline_a6_builder_refill_only",
            "status": status, "pilot_status": prepared.pilot_status,
            "pipeline_status": prepared.pipeline_status,
            "attempts": prepared.pipeline_resources,
            "elapsed_scope": "parent_wall_clock_includes_worker_startup_validation_and_ipc",
            "live_report": "NOT_TESTED", "human_quality": "REQUIRED",
            "production_authorized": False}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    try:
        if len(args) == 2 and args[0] == "--worker" and args[1] in ("baseline", "candidate", "zero-baseline"):
            return _worker(args[1])
        if len(args) != 2 or args[0] != "--run":
            raise ValueError("invalid_arguments")
        case = _read_private(args[1])
        # Parent fixture preparation may also emit diagnostics. Keep them
        # private and keep stdout exclusively aggregate, even on failure.
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            result = evaluate_isolated_case(case)
        if result is None:
            raise ValueError("invalid_case")
    except (OSError, ValueError, TypeError, KeyError, AttributeError,
            OverflowError, RecursionError):
        if args[:1] != ["--worker"]:
            print(json.dumps({"status": "INVALID_OR_UNREADABLE_CASE"}))
        return 2
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0 if result["status"] == "MEASURED_OFFLINE_PAIR" else 2


if __name__ == "__main__":
    raise SystemExit(main())
