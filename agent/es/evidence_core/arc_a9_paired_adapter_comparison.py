"""Paired comparisons of observed frozen A9 model callback resources.

Only completed pairs are comparable here. Incomplete consumption remains
in the adapter summary. Never infer full arm or provider totals.
"""
from __future__ import annotations

import sys
from pathlib import Path

from .arc_a9_adapter_summary import summarize_adapter_observations
from .arc_a9_attempt_summary import _STRATA, _stratum
from .arc_ordinary_resource_projection import _project
from .arc_relax_annotation_cli import _load, _emit
from .arc_resource_eval import METRICS, _summary

_NAMES = dict(zip(METRICS, ("callback_elapsed_ms", "es_adapter_attempts",
                            "llm_adapter_attempts", "observed_prompt_tokens",
                            "observed_completion_tokens")))
_USAGE = ("python -m agent.es.evidence_core.arc_a9_paired_adapter_comparison "
          "PRIVATE_ADAPTER_OBSERVATIONS.json")


def _arm(records):
    # Empty is an absent callback, not a measured zero-cost provider.
    if not records:
        return dict.fromkeys(METRICS)
    rows = [_project(record, "completed")[0] for record in records]
    # Each entered slot must have complete observed token coverage for
    # that field. In particular an uninstrumented callback is unknown.
    return {metric: (sum(row[metric] for row in rows)
                     if all(row[metric] is not None for row in rows) else None)
            for metric in METRICS}


def _paired(rows):
    report_pairs, strategy_pairs = [], []
    incomplete = abstentions = 0
    for record in rows:
        if record["attempt"]["status"] != "completed":
            incomplete += 1
            continue
        slots = record["adapter_observation"]["callbacks"]
        baseline = _arm([slots["baseline_report"]])
        candidate = slots["candidate_report"]
        semantic = slots["semantic"]
        if candidate is None:
            # Valid zero-strict abstention: no report-to-report comparison.
            abstentions += 1
        else:
            report_pairs.append({"baseline": baseline, "candidate": _arm([candidate])})
        strategy_pairs.append({"baseline": baseline, "candidate": _arm(
            [r for r in (semantic, candidate) if r is not None])})

    def view(pairs):
        return {"cases": len(pairs),
                "metrics": {_NAMES[k]: v for k, v in _summary(pairs).items()}}

    return {"declared_attempts": len(rows),
            "incomplete_excluded_from_paired_comparison": incomplete,
            "completed_pairs": len(strategy_pairs),
            "completed_candidate_abstentions": abstentions,
            "report_callbacks_only": view(report_pairs),
            "candidate_semantic_plus_report_callbacks": view(strategy_pairs)}


def compare_paired_adapter_observations(data):
    """Reuse strict inventory/sidecar validation and pairwise arithmetic.

    Report-only requires two entered report callbacks; the second scope
    includes candidate semantic work, including valid no-report abstention.
    Elapsed sums cover entered callbacks, not pipeline elapsed or full arms.
    Token pairs require complete coverage of instrumented LLM attempts in
    every entered slot on both sides; unobserved provider work is possible.
    Results stay stratified by mode and never change acceptance or rollout.
    """
    validated = summarize_adapter_observations(data)
    if validated is None:
        return None
    strata = {key: [] for key in _STRATA}
    for record in data["observations"]:
        strata[_stratum(record["observation"], record["attempt"]["status"])].append(record)
    return {"schema": "sraf_arc_a9_paired_callback_adapter_comparison_v1",
            "scope": "completed_frozen_pairs_entered_callbacks_only_not_full_arm_cost",
            "by_mode": {key: _paired(rows) for key, rows in strata.items()},
            "attempt_and_adapter_summary": validated,
            "capture_identity_proven": False, "complete_transport_totals": False,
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
        result = compare_paired_adapter_observations(_load(Path(args[0])))
        if result is None:
            raise ValueError("invalid_paired_adapter_observations")
    except (OSError, ValueError, TypeError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_PAIRED_ADAPTER_OBSERVATIONS"}, sys.stderr)
        return 2
    _emit({"status": "EVALUATED_OFFLINE", "result": result}, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
