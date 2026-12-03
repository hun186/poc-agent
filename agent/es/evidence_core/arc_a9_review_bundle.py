"""Assemble saved private A9 attempts into separate human review packets.

No model/ES IO, inferred labels, credentials or live authority. Operator
owns the trusted local parent directory and records every declared attempt.
"""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

from .arc_a9_attempt_summary import _inventory, _stratum
from .arc_a9_frozen_review import prepare_frozen_review
from .arc_a9_isolated_replay import _read_private
from .arc_a9_joint_review import evaluate_joint_review, _match_batch_observations
from .arc_a9_paired_adapter_comparison import compare_paired_adapter_observations
from .arc_acceptance_screen import _valid_policy
from .arc_facet_review_packet import _encoded
from .arc_report_factuality_review import prepare_factuality_packet
from .arc_relax_annotation_cli import _emit
from .arc_semantic_eval import MAX_CASES, MAX_CASE_ROWS

_FILES = ("pairs.json", "adapter_observations.json", "selection_labels.json",
          "factuality_labels.json")
_USAGE = ("python -m agent.es.evidence_core.arc_a9_review_bundle "
          "prepare PRIVATE_MANIFEST.json NEW_PRIVATE_DIR | evaluate PRIVATE_DIR")


def _valid_case_entry(case, payload_key):
    return not (type(case) is not dict or set(case) != {
                payload_key, "facet_names", "min_evidence", "min_sources"}
                or type(case["facet_names"]) is not list
                or not 1 <= len(case["facet_names"]) <= 7
                or any(type(n) is not str or not 0 < len(n) <= 160
                       or n != n.strip() or any(ord(c) < 32 for c in n)
                       for n in case["facet_names"])
                or len({n.casefold() for n in case["facet_names"]}) != len(case["facet_names"])
                or any(type(case[k]) is not int or not 1 <= case[k] <= MAX_CASE_ROWS
                       for k in ("min_evidence", "min_sources")))

def prepare_review_bundle(manifest):
    """Split exact saved observer results; retain failed attempts.

    A manifest explicitly declares its entire inventory and associates each
    saved result with operator-supplied facet criteria. No implicit file scan.
    All-failed batches retain resource observations but have no human labels.
    """
    if (type(manifest) is not dict or set(manifest) != {"policy", "attempts", "cases"}
            or not _valid_policy(manifest["policy"])
            or type(manifest["cases"]) is not list
            or not 1 <= len(manifest["cases"]) <= MAX_CASES):
        return None
    inventory = _inventory(manifest["attempts"])
    if inventory is None or len(inventory) != len(manifest["cases"]):
        return None
    cases, observations = [], []
    for case in manifest["cases"]:
        if not _valid_case_entry(case, "result"):
            return None
        result = case["result"]
        if (type(result) is not dict or set(result) != {
                "pair", "attempt", "observation", "adapter_observation"}):
            return None
        identity = _inventory([result["attempt"]])
        if identity is None:
            return None
        digest, status = next(iter(identity.items()))
        if inventory.get(digest) != status:
            return None
        pair = result["pair"]
        if status == "completed":
            if type(pair) is not dict or pair.get("fixture_digest") != digest:
                return None
            cases.append({"pair": pair, **{k: case[k] for k in (
                "facet_names", "min_evidence", "min_sources")}})
        elif pair is not None:
            return None
        observations.append({k: result[k] for k in (
            "attempt", "observation", "adapter_observation")})
    batch = {"policy": manifest["policy"], "attempts": manifest["attempts"], "cases": cases}
    adapters = {"attempts": manifest["attempts"], "observations": observations}
    if compare_paired_adapter_observations(adapters) is None:
        return None
    if cases:
        selection = prepare_frozen_review(batch)
        factuality = prepare_factuality_packet(batch)
        if selection is None or factuality is None:
            return None
        if _match_batch_observations(batch, adapters, cases[0]["pair"]["candidate_policy"]) is None:
            return None
    else:
        if len({_stratum(r["observation"], r["attempt"]["status"])
                for r in observations}) != 1:
            return None
        selection = factuality = None
    return dict(zip(_FILES, (batch, adapters, selection, factuality)))


def evaluate_bundle(files):
    if type(files) is not dict or set(files) != set(_FILES):
        return None
    batch, adapters, selection, factuality = (files[k] for k in _FILES)
    if (type(batch) is not dict or set(batch) != {"policy", "attempts", "cases"}
            or not _valid_policy(batch["policy"]) or type(batch["cases"]) is not list):
        return None
    if batch["cases"]:
        return evaluate_joint_review(batch, selection, factuality, adapters)
    inventory = _inventory(batch["attempts"])
    if (inventory is None or any(v != "incomplete" for v in inventory.values())
            or selection is not None or factuality is not None
            or type(adapters) is not dict or set(adapters) != {"attempts", "observations"}
            or _inventory(adapters["attempts"]) != inventory):
        return None
    resources = compare_paired_adapter_observations(adapters)
    if resources is None:
        return None
    modes = {_stratum(r["observation"], r["attempt"]["status"])
             for r in adapters["observations"]}
    if len(modes) != 1:
        return None
    return {"schema": "sraf_arc_a9_all_failed_review_v1", "status": "BLOCKED",
            "blockers": ["no_completed_pairs", "declared_attempt_not_completed"],
            "candidate_mode": next(iter(modes)), "selection_and_facet_review": None,
            "report_factuality_review": None, "paired_callback_resources": resources,
            "capture_identity_proven": False, "same_snapshot_proven": False,
            "complete_transport_totals": False, "production_authorized": False}


def _private_directory(path):
    # Trusted local parent, not an adversarial filesystem isolation claim.
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("private_directory_unsupported")
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077):
        raise ValueError("private_directory_required")


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    if not ((len(args) == 3 and args[0] == "prepare")
            or (len(args) == 2 and args[0] == "evaluate")):
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    try:
        if args[0] == "evaluate":
            directory = Path(args[1])
            _private_directory(directory)
            result = evaluate_bundle({k: _read_private(directory / k) for k in _FILES})
            if result is None:
                raise ValueError("invalid_bundle")
            _emit({"status": "EVALUATED_OFFLINE", "result": result}, sys.stdout)
            return 0
        files = prepare_review_bundle(_read_private(args[1]))
        if files is None:
            raise ValueError("invalid_manifest")
        # Validate and encode every bounded output before touching the destination.
        payloads = {k: _encoded(v) for k, v in files.items()}
    except (OSError, ValueError, TypeError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_PRIVATE_BUNDLE"}, sys.stderr)
        return 2
    try:
        directory = Path(args[2])
        directory.mkdir(mode=0o700, exist_ok=False)
        _private_directory(directory)
        for key, raw in payloads.items():
            fd = os.open(directory / key, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
    except (OSError, ValueError):
        _emit({"status": "BUNDLE_NOT_CREATED_OR_PARTIAL"}, sys.stderr)
        return 2
    batch = files["pairs.json"]
    _emit({"status": "PRIVATE_REVIEW_BUNDLE_CREATED",
           "attempts": len(batch["attempts"]), "completed": len(batch["cases"]),
           "human_review_required": bool(batch["cases"])}, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
