"""Joint offline A9 quality, factuality and callback-resource review.

Human packets must match the same original frozen report batch; sidecars
must match its declared inventory and completed-pair metadata. This is an
operator association, not a capture attestation or production acceptance.
"""
from __future__ import annotations

import sys
from pathlib import Path

from .arc_a9_attempt_summary import _inventory, _stratum
from .arc_a9_frozen_review import (
    evaluate_frozen_review, _LEGACY, _SEMANTIC, _ZERO_SEMANTIC,
)
from .arc_report_factuality_review import evaluate_factuality_packet
from .arc_a9_paired_adapter_comparison import compare_paired_adapter_observations
from .arc_relax_annotation_cli import _load, _emit

_MODES = {_LEGACY: "nonzero_heuristic", _SEMANTIC: "nonzero_semantic",
          _ZERO_SEMANTIC: "zero_semantic"}
_USAGE = ("python -m agent.es.evidence_core.arc_a9_joint_review "
          "PRIVATE_PAIRS.json SELECTION_LABELS.json FACTUALITY_LABELS.json "
          "PRIVATE_ADAPTER_OBSERVATIONS.json")


def _match_batch_observations(batch, adapters, policy):
    """Match already-validated batch/observations, including incomplete modes."""
    mode = _MODES[policy]
    pairs = {c["pair"]["fixture_digest"]: c["pair"] for c in batch["cases"]}
    for record in adapters["observations"]:
        identity, obs = record["attempt"], record["observation"]
        # Even incomplete attempts must belong to the same declared policy
        # stratum; a batch cannot silently hide a different experiment mode.
        if _stratum(obs, identity["status"]) != mode:
            return None
        if identity["status"] == "completed":
            pair = pairs[identity["fixture_digest"]]
            if (obs["report_callback_attempts"] != sum(
                    r["report_callback_attempts"] for r in pair["synthesis_observations"].values())
                    or obs["semantic_callback_attempts"] != pair.get("semantic_callback_attempts", 0)):
                return None
    return mode


def evaluate_joint_review(batch, selection_labels, factuality_labels, adapters):
    """Recompute all screens; never accept precomputed summaries as input."""
    if (type(batch) is not dict or set(batch) != {"policy", "cases", "attempts"}
            or type(adapters) is not dict or set(adapters) != {"attempts", "observations"}):
        return None
    inventory = _inventory(batch["attempts"])
    if inventory is None or inventory != _inventory(adapters["attempts"]):
        return None
    selection = evaluate_frozen_review(batch, selection_labels)
    factuality = evaluate_factuality_packet(batch, factuality_labels)
    resources = compare_paired_adapter_observations(adapters)
    if selection is None or factuality is None or resources is None:
        return None
    mode = _match_batch_observations(batch, adapters, selection["candidate_policy"])
    if mode is None:
        return None
    # Local callback resources are deliberately NOT passed into the full
    # resource acceptance policy. No partial measurement can promote it.
    blockers = []
    if selection["acceptance"]["status"] == "BLOCKED":
        blockers.append("selection_or_facet_screen_blocked")
    if factuality["status"] == "BLOCKED":
        blockers.append("factuality_screen_blocked")
    if any(s == "incomplete" for s in inventory.values()):
        blockers.append("declared_attempt_not_completed")
    incomplete = ["full_strategy_resource_totals_unmeasured",
                  "capture_identity_and_same_snapshot_unproven"]
    if selection["acceptance"]["status"] == "INCOMPLETE":
        incomplete.append("selection_resource_screen_incomplete")
    if factuality["status"] == "INCOMPLETE":
        incomplete.append("factuality_screen_incomplete")
    return {
        "schema": "sraf_arc_a9_joint_offline_review_v1",
        "scope": "operator_associated_frozen_batch_human_quality_and_callback_resources",
        "status": "BLOCKED" if blockers else "INCOMPLETE",
        "blockers": blockers, "incomplete": incomplete,
        "candidate_mode": mode,
        "declared_inventory_matched": True,
        "selection_and_facet_review": selection,
        "report_factuality_review": factuality,
        "paired_callback_resources": resources,
        "capture_identity_proven": False,
        "same_snapshot_proven": False,
        "complete_transport_totals": False,
        "production_authorized": False,
    }


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    if len(args) != 4:
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    try:
        result = evaluate_joint_review(*(_load(Path(p)) for p in args))
        if result is None:
            raise ValueError("invalid_joint_review")
    except (OSError, ValueError, TypeError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_JOINT_REVIEW"}, sys.stderr)
        return 2
    _emit({"status": "EVALUATED_OFFLINE", "result": result}, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
