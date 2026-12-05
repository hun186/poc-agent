"""Private offline deep A/B journal, not an execution or authorization API.

Use a quiescent, trusted local POSIX directory. A marker records operator
dispatch intent, not actual dispatch. A matching digest binds declarations,
not the live ES snapshot, model, inputs, or provenance of captured records.
No raw logs, model calls, retrieval, retry, resume, or production activation.
"""
from __future__ import annotations

import hashlib
import re
import sys
import uuid
from pathlib import Path

from agent.es.evidence_core.arc_private_json import (
    _encoded, _private_directory, _read_private, _read_private_bytes, _write_new,
)
from agent.es.evidence_core.arc_relax_annotation_cli import _emit
from agent.es.evidence_core.arc_semantic_eval import MAX_CASES
from .arc_deep_paired_eval import _arm, _shape, evaluate_deep_pairs
from .arc_deep_log_capture import prepare_log_packet

_ARMS = ("baseline", "candidate")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_RUN_ID = re.compile(r"[0-9a-f]{32}\Z")
_FIELDS = ("schema", "snapshot_digest", "common_config_digest",
           "baseline_policy_digest", "candidate_policy_digest", "cases")
_SCHEMA = "sraf_arc_deep_private_plan_v1"
_USAGE = ("python -m agent.adaptive_retrieval.arc_deep_pair_journal "
          "prepare PRIVATE_MANIFEST.json NEW_PRIVATE_DIR | "
          "enter PRIVATE_DIR ORDINAL ARM | "
          "record PRIVATE_DIR ORDINAL ARM PRIVATE_PACKET.json | "
          "record-log PRIVATE_DIR ORDINAL ARM PRIVATE_CAPTURE.json PRIVATE_LOG.txt | inspect PRIVATE_DIR")


def _require(condition):
    if not condition:
        raise ValueError("invalid_deep_pair_journal")


def _digest(value):
    return hashlib.sha256(_encoded(value)).hexdigest()


def _hex(value, pattern=_DIGEST):
    return type(value) is str and pattern.fullmatch(value) is not None


def _validate_plan(plan, *, saved):
    keys = (*_FIELDS, "run_id") if saved else _FIELDS
    _require(_shape(plan, keys) and plan["schema"] == _SCHEMA
             and all(_hex(plan[k]) for k in _FIELDS[1:5])
             and plan["baseline_policy_digest"] != plan["candidate_policy_digest"]
             and (not saved or _hex(plan["run_id"], _RUN_ID))
             and type(plan["cases"]) is list
             and 1 <= len(plan["cases"]) <= MAX_CASES)
    seen = set()
    for ordinal, case in enumerate(plan["cases"], 1):
        _require(_shape(case, ("case_ordinal", "case_digest", "required_targets"))
                 and type(case["case_ordinal"]) is int and case["case_ordinal"] == ordinal
                 and _hex(case["case_digest"]) and case["case_digest"] not in seen
                 and type(case["required_targets"]) is int
                 and 1 <= case["required_targets"] <= 8)
        seen.add(case["case_digest"])
    return plan


def prepare_journal(manifest, directory):
    """Freeze declared experiment inventory in a new private directory."""
    _validate_plan(manifest, saved=False)
    plan = dict(manifest, run_id=uuid.uuid4().hex)
    _encoded(plan)
    directory = Path(directory)
    directory.mkdir(mode=0o700, exist_ok=False)
    _private_directory(directory)
    _write_new(directory / "plan.json", plan)


def _plan(directory):
    _private_directory(directory)
    return _validate_plan(_read_private(directory / "plan.json"), saved=True)


def _binding(plan, ordinal, arm):
    _require(type(ordinal) is int and 1 <= ordinal <= len(plan["cases"])
             and type(arm) is str and arm in _ARMS)
    return {"schema": "sraf_arc_deep_pair_dispatch_intent_v1",
            "plan_digest": _digest(plan), "case_ordinal": ordinal, "arm": arm}


def _paths(directory, ordinal, arm):
    stem = "%03d-%s.json" % (ordinal, arm)
    return directory / ("entered-" + stem), directory / ("result-" + stem)


def _matches(actual, expected):
    # Canonical equality distinguishes bool from int and rejects extra keys.
    return _encoded(actual) == _encoded(expected)


def _empty(state):
    return {"attempt_state": state, "result": None, "resource": None,
            "callbacks": None, "rounds": None}


def _packet(packet, binding, targets):
    _require(_shape(packet, ("binding", "observation"))
             and _matches(packet["binding"], binding))
    observation = packet["observation"]
    _arm(observation, targets)
    _require(observation["attempt_state"] != "unentered")
    return observation


def _inspect(directory, plan):
    allowed = {"plan.json"}
    for i in range(1, len(plan["cases"]) + 1):
        for arm in _ARMS:
            allowed.update(p.name for p in _paths(directory, i, arm))
    names = set()
    for path in directory.iterdir():
        _require(path.name in allowed)
        names.add(path.name)
    cases, markers, saved = [], 0, 0
    for case in plan["cases"]:
        i, targets = case["case_ordinal"], case["required_targets"]
        paired = {"case_ordinal": i, "required_targets": targets}
        for arm in _ARMS:
            marker, result = _paths(directory, i, arm)
            binding = _binding(plan, i, arm)
            if marker.name not in names:
                _require(result.name not in names)
                paired[arm] = _empty("unentered")
                continue
            _require(_matches(_read_private(marker), binding))
            markers += 1
            if result.name not in names:
                paired[arm] = _empty("unknown")
                continue
            paired[arm] = _packet(_read_private(result), binding, targets)
            saved += 1
        cases.append(paired)
    evaluated = evaluate_deep_pairs(cases)
    _require(evaluated is not None)
    return {"schema": "sraf_arc_deep_private_journal_inspection_v1",
            "declared_attempts": len(cases) * 2, "dispatch_intents": markers,
            "saved_observations": saved, "intent_without_observation": markers - saved,
            "no_recorded_intent": len(cases) * 2 - markers,
            "all_observations_saved": saved == len(cases) * 2,
            "capture_identity_proven": False, "same_snapshot_attested": False,
            "production_authorized": False, "evaluation": evaluated}


def enter_attempt(directory, ordinal, arm):
    """Record intent before an independently authorized attempt; no dispatch."""
    directory = Path(directory)
    plan = _plan(directory)
    binding = _binding(plan, ordinal, arm)
    _inspect(directory, plan)
    marker, _ = _paths(directory, ordinal, arm)
    _write_new(marker, binding)


def record_observation(directory, ordinal, arm, packet):
    """Save a pre-bound observation once; never attach unlabelled captures."""
    directory = Path(directory)
    plan = _plan(directory)
    binding = _binding(plan, ordinal, arm)
    _inspect(directory, plan)
    marker, result = _paths(directory, ordinal, arm)
    _require(_matches(_read_private(marker), binding))
    _packet(packet, binding, plan["cases"][ordinal - 1]["required_targets"])
    _write_new(result, packet)


def record_log(directory, ordinal, arm, capture, raw):
    """Validate a bound isolated log and save its count-only packet once."""
    directory = Path(directory)
    plan = _plan(directory)
    binding = _binding(plan, ordinal, arm)
    _require(type(capture) is dict and _matches(capture.get("binding"), binding))
    packet = prepare_log_packet(capture, raw, plan["cases"][ordinal - 1]["required_targets"])
    record_observation(directory, ordinal, arm, packet)


def inspect_journal(directory):
    """Count-only evaluation of all declared arms, including missing records."""
    directory = Path(directory)
    return _inspect(directory, _plan(directory))


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    valid = ((len(args) == 3 and args[0] == "prepare")
             or (len(args) == 4 and args[0] == "enter")
             or (len(args) == 5 and args[0] == "record")
             or (len(args) == 6 and args[0] == "record-log")
             or (len(args) == 2 and args[0] == "inspect"))
    if not valid:
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    try:
        action = args[0]
        if action == "prepare":
            prepare_journal(_read_private(Path(args[1])), args[2])
            output = {"status": "PRIVATE_PLAN_CREATED"}
        elif action == "inspect":
            output = {"status": "INSPECTED_OFFLINE", "result": inspect_journal(args[1])}
        else:
            ordinal = int(args[2])
            _require(str(ordinal) == args[2])
            if action == "enter":
                enter_attempt(args[1], ordinal, args[3])
                output = {"status": "DISPATCH_INTENT_RECORDED_NOT_DISPATCHED"}
            elif action == "record":
                record_observation(args[1], ordinal, args[3], _read_private(Path(args[4])))
                output = {"status": "PRIVATE_OBSERVATION_SAVED"}
            else:
                record_log(args[1], ordinal, args[3], _read_private(Path(args[4])),
                           _read_private_bytes(Path(args[5]), allow_empty=True))
                output = {"status": "PRIVATE_LOG_OBSERVATION_SAVED"}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_JOURNAL_OR_WRITE_FAILED"}, sys.stderr)
        return 2
    _emit(output, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
