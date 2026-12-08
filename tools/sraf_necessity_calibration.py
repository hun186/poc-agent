"""Offline necessity evaluation for independently annotated paired reports.

No network, database, model, report generation or deployment. Inputs are
already de-identified, paired annotation receipts; no report prose or source
IDs accepted. Matching digests are linkage checks, not signatures. This tool
cannot establish that a human annotation, actual provider bill, or sampling
claim is authentic. Never interpret its output as permission to suppress jobs.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re

MAX_BYTES = 4 * 1024 * 1024
MAX_CASES = 2000
DECISIONS = ("LOW_PRIORITY_CANDIDATE", "DEEP_RECOMMENDED", "ABSTAIN")
OUTCOMES = ("MATERIAL_GAIN", "NO_MATERIAL_GAIN", "REGRESSION", "UNKNOWN")
STRATA = ("narrow", "multi_aspect", "broad", "unknown")
SPLITS = ("development", "holdout")
COST_KEYS = ("es_attempts", "model_attempts", "input_bytes", "output_bytes", "elapsed_ms")
HASH = re.compile(r"[0-9a-f]{64}\Z")
CASE_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}\Z")
KEYS = {"case_id", "group_digest", "split", "stratum", "scope_digest",
        "initial_digest", "deep_digest", "policy_digest", "recommendation",
        "reviewers", "annotation", "initial_cost", "deep_cost"}
ANNOTATION_KEYS = {"material_new_supported", "material_corrections",
                   "lost_supported", "new_unsupported"}


def _require(condition):
    if not condition:
        raise ValueError("invalid_necessity_calibration_contract")


def _digest(value):
    return type(value) is str and HASH.fullmatch(value) is not None


def _number(value):
    return type(value) is int and 0 <= value <= 1_000_000_000


def _cost(value):
    if value is None:
        return None
    _require(type(value) is dict and set(value) == set(COST_KEYS))
    _require(all(_number(v) for v in value.values()))
    return value


def _annotation(row):
    reviewers = row["reviewers"]
    annotation = row["annotation"]
    _require(type(reviewers) is list and len(reviewers) <= 3
             and all(_digest(v) for v in reviewers)
             and len(set(reviewers)) == len(reviewers))
    if annotation is None:
        return "UNKNOWN", False
    _require(len(reviewers) >= 2 and row["deep_digest"] is not None
             and type(annotation) is dict and set(annotation) == ANNOTATION_KEYS
             and all(_number(v) and v <= 1000 for v in annotation.values()))
    material = bool(annotation["material_new_supported"] or annotation["material_corrections"])
    if annotation["lost_supported"] or annotation["new_unsupported"]:
        return "REGRESSION", material
    return ("MATERIAL_GAIN" if material else "NO_MATERIAL_GAIN"), material


def _summarize(rows):
    matrix = {d: {o: 0 for o in OUTCOMES} for d in DECISIONS}
    low = material_low = unknown_low = regression_low = material_total = 0
    cost_pairs = 0
    cost_totals = {k: {"initial": 0, "deep_incremental": 0,
                       "hypothetical_low_priority_deep": 0} for k in COST_KEYS}
    for row, outcome, material in rows:
        decision = row["recommendation"]
        matrix[decision][outcome] += 1
        material_total += int(material)
        if decision == DECISIONS[0]:
            low += 1
            material_low += int(material)
            unknown_low += int(outcome == "UNKNOWN")
            regression_low += int(outcome == "REGRESSION")
        if row["initial_cost"] is not None and row["deep_cost"] is not None:
            cost_pairs += 1
            for k in COST_KEYS:
                cost_totals[k]["initial"] += row["initial_cost"][k]
                cost_totals[k]["deep_incremental"] += row["deep_cost"][k]
                if decision == DECISIONS[0]:
                    cost_totals[k]["hypothetical_low_priority_deep"] += row["deep_cost"][k]
    # Unknown low-priority outcomes are not counted as safe. Mixed gain and
    # regression remain material-miss risks; regressions separately counted.
    return {"cases": len(rows), "matrix": matrix,
            "low_priority_candidates": low,
            "material_gain_cases_including_mixed_regression": material_total,
            "material_gain_misses": material_low,
            "unknown_low_priority": unknown_low,
            "regression_low_priority": regression_low,
            "observed_low_priority_miss_fraction": material_low / low if low else None,
            "worst_case_unknown_low_priority_miss_fraction":
                (material_low + unknown_low) / low if low else None,
            "material_gain_miss_fraction": material_low / material_total if material_total else None,
            "complete_cost_pairs": cost_pairs,
            "paired_observed_cost_totals": cost_totals if cost_pairs else None,
            "actual_jobs_suppressed": 0}


def evaluate(document):
    """Return separate split/stratum summaries; no tuning or authorization."""
    _require(type(document) is dict and set(document) == {"schema", "cases"}
             and document["schema"] == "sraf_necessity_calibration_v1")
    cases = document["cases"]
    _require(type(cases) is list and 1 <= len(cases) <= MAX_CASES)
    seen, groups, scopes, snapshots, policy, verified = set(), {}, {}, {}, None, []
    for row in cases:
        _require(type(row) is dict and set(row) == KEYS)
        case = row["case_id"]
        _require(type(case) is str and CASE_ID.fullmatch(case) is not None and case not in seen)
        seen.add(case)
        _require(type(row["split"]) is str and row["split"] in SPLITS
                 and type(row["stratum"]) is str and row["stratum"] in STRATA
                 and type(row["recommendation"]) is str and row["recommendation"] in DECISIONS)
        _require(all(_digest(row[k]) for k in ("group_digest", "scope_digest",
                                               "initial_digest", "policy_digest"))
                 and (row["deep_digest"] is None or _digest(row["deep_digest"])))
        # Same related question group, matched scope or report snapshot must
        # not leak into holdout. Multiple rows in a group are not independent.
        for mapping, key in ((groups, "group_digest"), (scopes, "scope_digest"),
                             (snapshots, "initial_digest"), (snapshots, "deep_digest")):
            val = row[key]
            if val is not None:
                _require(mapping.setdefault(val, row["split"]) == row["split"])
        # One frozen decision policy per evaluation; no pooled versions.
        if policy is None:
            policy = row["policy_digest"]
        _require(row["policy_digest"] == policy)
        _cost(row["initial_cost"])
        _cost(row["deep_cost"])
        _require(row["deep_digest"] is not None or row["deep_cost"] is None)
        outcome, material = _annotation(row)
        verified.append((row, outcome, material))
    return {"schema": "sraf_necessity_calibration_summary_v1",
            "scope": "offline_annotation_receipts_not_verified_sampling_or_billing",
            "splits": {split: _summarize([v for v in verified if v[0]["split"] == split])
                       for split in SPLITS},
            "strata": {split: {stratum: _summarize([v for v in verified
                        if v[0]["split"] == split and v[0]["stratum"] == stratum])
                        for stratum in STRATA} for split in SPLITS},
            "group_counts": dict(Counter(groups.values())),
            "calibrated_gain_estimate": None,
            "skip_authorized": False, "production_activation": False}


def _unique_object(pairs):
    out = {}
    for key, val in pairs:
        _require(key not in out)
        out[key] = val
    return out


def load_receipts(path):
    with Path(path).open("rb") as handle:
        raw = handle.read(MAX_BYTES + 1)
    _require(len(raw) <= MAX_BYTES)
    return json.loads(raw, object_pairs_hook=_unique_object)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    args = parser.parse_args(argv)
    try:
        summary = evaluate(load_receipts(args.receipts))
    except (OSError, ValueError, TypeError, RecursionError, UnicodeError):
        parser.exit(2, "Invalid or unreadable necessity calibration receipts.\n")
    print(json.dumps(summary, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
