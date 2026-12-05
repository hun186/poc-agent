"""Offline paired evaluation of count-only trusted deep retrieval observations.

No log scraping, provider IO, raw case content, production control, or
attestation of equivalent inputs. Operators must isolate each attempt's
records and declare a fixed case inventory before collecting observations.
"""
from __future__ import annotations

import sys
from pathlib import Path

from agent.es.evidence_core.arc_relax_annotation_cli import _load, _emit
from agent.es.evidence_core.arc_resource_eval import _nearest_rank
from agent.es.evidence_core.arc_semantic_eval import MAX_CASES, _ratio
from .coordinator import _TERMINATIONS, _RECOVERABLE_REPORT_STOPS

_KINDS = ("pit_open", "canonical_page", "optional_frequency", "pit_close")
_MODES = ("baseline", "a2_expand", "a5_focus", "a6_expand", "a5_a6_mixed")
_STATES = ("sufficient", "bounded_stop", "other_terminal", "raised", "unknown", "unentered")
_METRICS = ("elapsed_ms", "es_sdk_attempts", "planner_callbacks", "semantic_callbacks")
_GAINS = ("new_canonical_evidence", "new_canonical_sources",
          "new_semantically_supported_evidence", "new_semantically_supported_sources",
          "newly_covered_targets")
_LIMIT = 10**12
# A final callback is possible only on paths that reach the planner.
_FINAL_CALLBACK_REQUIRED = frozenset((
    "NO_NEW_QUERY_PLAN", "DATE_PARSE_SUSPECTED", "LATE_BUDGET_EXHAUSTED",
    "UNTRUSTED_NEXT_ROUND_SCOPE",
))
_FINAL_CALLBACK_OPTIONAL = frozenset((
    "NO_EXPECTED_GAIN", "DIMINISHING_RETURNS", "PLANNER_FAILED_CLOSED",
    "CANCELLED",
))
_USAGE = "python -m agent.adaptive_retrieval.arc_deep_paired_eval PRIVATE_CASE_OBSERVATIONS.json"


def _shape(row, keys):
    return type(row) is dict and set(row) == set(keys)


def _count(value, maximum=_LIMIT):
    return type(value) is int and 0 <= value <= maximum


def _counts(row, keys):
    return _shape(row, keys) and all(_count(row[k]) for k in keys)


def _require(condition):
    if not condition:
        raise ValueError("invalid_deep_pair_observation")


def _resource(row):
    _require(_shape(row, ("schema", "scope", "es_attempts_by_kind", "measurement"))
             and row["schema"] == "sraf_arc_deep_retrieval_resource_v1"
             and row["scope"] == "trusted_deep_retrieval_before_report_generation"
             and _counts(row["es_attempts_by_kind"], _KINDS))
    m = row["measurement"]
    _require(_shape(m, ("status", "elapsed_ms", "es_calls", "llm_calls",
                       "prompt_tokens", "completion_tokens"))
             and m["status"] in ("completed", "failed", "cancelled")
             and _count(m["elapsed_ms"]) and _count(m["es_calls"])
             and m["es_calls"] == sum(row["es_attempts_by_kind"].values())
             and all(m[k] is None for k in ("llm_calls", "prompt_tokens", "completion_tokens")))
    return m


def _callbacks(row):
    _require(_shape(row, ("schema", "scope", "status", "callbacks",
                         "provider_llm_calls", "prompt_tokens", "completion_tokens"))
             and row["schema"] == "sraf_arc_deep_callback_resource_v1"
             and row["scope"] == "trusted_deep_retrieval_callback_boundaries_only"
             and row["status"] in ("completed", "failed", "cancelled")
             and all(row[k] is None for k in ("provider_llm_calls", "prompt_tokens", "completion_tokens"))
             and _shape(row["callbacks"], ("planner", "semantic_witness")))
    for counts in row["callbacks"].values():
        _require(_counts(counts, ("attempted", "returned", "raised", "elapsed_ms",
                                  "input_chars", "output_chars"))
                 and counts["attempted"] == counts["returned"] + counts["raised"])
    return row["callbacks"]


def _rounds(rows, targets):
    _require(type(rows) is list and len(rows) <= 8)
    totals = dict.fromkeys(_GAINS, 0)
    es = dict.fromkeys(_KINDS, 0)
    planner = semantic = 0
    remaining = targets
    for number, row in enumerate(rows, 1):
        _require(_shape(row, ("schema", "scope", "round", "applied_strategy",
            "candidate_sources", *_GAINS, "remaining_targets", "coverage_sufficient",
            "es_attempts_by_kind", "planner_callback_attempts", "semantic_callback_attempts",
            "elapsed_ms_including_prior_planner", "provider_llm_calls", "prompt_tokens",
            "completion_tokens"))
            and row["schema"] == "sraf_arc_deep_round_outcome_v1"
            and row["scope"] == "observed_round_delta_not_causal_quality_comparison"
            and type(row["round"]) is int and row["round"] == number
            and row["applied_strategy"] in _MODES
            and _count(row["candidate_sources"], 1000)
            and all(_count(row[k], 16384) for k in _GAINS)
            and _count(row["remaining_targets"], targets)
            and type(row["coverage_sufficient"]) is bool
            and row["coverage_sufficient"] == (row["remaining_targets"] == 0)
            and remaining > 0
            and remaining - row["remaining_targets"] == row["newly_covered_targets"]
            and _counts(row["es_attempts_by_kind"], _KINDS)
            and type(row["planner_callback_attempts"]) is int
            and row["planner_callback_attempts"] == (0 if number == 1 else 1)
            and row["es_attempts_by_kind"]["pit_open"] == 1
            and row["es_attempts_by_kind"]["pit_close"] == 1
            and row["es_attempts_by_kind"]["canonical_page"] >= 1
            and _count(row["semantic_callback_attempts"])
            and _count(row["elapsed_ms_including_prior_planner"])
            and all(row[k] is None for k in ("provider_llm_calls", "prompt_tokens", "completion_tokens")))
        remaining = row["remaining_targets"]
        for key in _GAINS:
            totals[key] += row[key]
        _require(totals[_GAINS[2]] <= totals[_GAINS[0]]
                 and totals[_GAINS[3]] <= totals[_GAINS[1]])
        for kind in _KINDS:
            es[kind] += row["es_attempts_by_kind"][kind]
        planner += row["planner_callback_attempts"]
        semantic += row["semantic_callback_attempts"]
    return totals, es, planner, semantic, remaining


def _arm(arm, targets):
    _require(_shape(arm, ("attempt_state", "result", "resource", "callbacks", "rounds")))
    state = arm["attempt_state"]
    _require(state in ("returned", "raised", "unknown", "unentered"))
    result, resource, callbacks, rows = (arm[k] for k in ("result", "resource", "callbacks", "rounds"))
    if state == "unentered":
        _require(result is None and resource is None and callbacks is None and rows is None)
    else:
        _require(state == "returned" or result is None)
    m = _resource(resource) if resource is not None else None
    cb = _callbacks(callbacks) if callbacks is not None else None
    if m is not None and cb is not None:
        _require(m["status"] == callbacks["status"])
    if state == "raised":
        _require((m is None or m["status"] != "completed")
                 and (cb is None or callbacks["status"] != "completed"))
    round_data = _rounds(rows, targets) if rows is not None else None
    if round_data is not None:
        totals, es, planner, semantic, remaining = round_data
        if m is not None:
            _require(all(es[k] <= resource["es_attempts_by_kind"][k] for k in _KINDS))
        if cb is not None:
            _require(planner <= cb["planner"]["attempted"]
                     and semantic <= cb["semantic_witness"]["attempted"])
    coverage = None
    if state == "returned":
        # Do not compare coverage if a committed round or its terminal
        # measurement is missing. A caller can mark capture unknown instead.
        _require(m is not None and cb is not None and round_data is not None
                 and _shape(result, ("schema", "rounds_completed", "terminal_reason",
                     "es_calls_admitted_this_round", "pages_completed",
                     "technical_round_chains_complete", "report_job", "word_generated",
                     "live_acceptance"))
                 and result["schema"] == "sraf_nround_trusted_execution_v1"
                 and _count(result["rounds_completed"], 8)
                 and 1 <= result["rounds_completed"] == len(rows)
                 and result["terminal_reason"] in _TERMINATIONS - {"NONE"}
                 and result["technical_round_chains_complete"] is True
                 and _count(result["pages_completed"]) and result["pages_completed"] >= len(rows)
                 and _count(result["es_calls_admitted_this_round"])
                 and result["report_job"] == "NOT_INTEGRATED"
                 and result["word_generated"] is False and result["live_acceptance"] == "NOT_TESTED")
        reason = result["terminal_reason"]
        sufficient = reason == "SUFFICIENT"
        planner_counts = cb["planner"]
        terminal_calls = planner_counts["attempted"] - planner
        # A later committed round requires a returned planner proposal.
        permitted = ((1,) if reason in _FINAL_CALLBACK_REQUIRED else
                     (0, 1) if reason in _FINAL_CALLBACK_OPTIONAL else (0,))
        _require(terminal_calls in permitted
                 and planner_counts["returned"] >= planner
                 and (planner_counts["raised"] == 0 or reason in (
                      "PLANNER_FAILED_CLOSED", "CANCELLED"))
                 and result["pages_completed"] == es["canonical_page"]
                 and result["es_calls_admitted_this_round"] ==
                     rows[-1]["es_attempts_by_kind"]["canonical_page"] + 1)
        _require(sufficient == (remaining == 0)
                 and m["status"] == ("completed" if sufficient else
                    "cancelled" if reason == "CANCELLED" else "failed")
                 and es == resource["es_attempts_by_kind"]
                 and semantic == cb["semantic_witness"]["attempted"])
        state = ("sufficient" if sufficient else "bounded_stop"
                 if reason in _RECOVERABLE_REPORT_STOPS else "other_terminal")
        coverage = {"remaining_targets": remaining,
                    "semantic_evidence": totals[_GAINS[2]],
                    "semantic_sources": totals[_GAINS[3]],
                    "completed_rounds": len(rows)}
    return {"state": state, "coverage": coverage,
            "metrics": {"elapsed_ms": None if m is None else m["elapsed_ms"],
                "es_sdk_attempts": None if m is None else m["es_calls"],
                "planner_callbacks": None if cb is None else cb["planner"]["attempted"],
                "semantic_callbacks": None if cb is None else cb["semantic_witness"]["attempted"]}}


def _summary(pairs, keys):
    output = {}
    for key in keys:
        a = [p[0][key] for p in pairs]
        b = [p[1][key] for p in pairs]
        paired = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
        left = [x for x in a if x is not None]
        right = [y for y in b if y is not None]
        paired_left = [x for x, _ in paired]
        delta = [y - x for x, y in paired]
        n = len(paired)
        output[key] = {"paired_cases": n, "missing_baseline": a.count(None),
            "missing_candidate": b.count(None),
            "observed_baseline_cases": len(left), "observed_candidate_cases": len(right),
            "baseline_total": sum(left) if left else None,
            "candidate_total": sum(right) if right else None,
            "delta_total": sum(delta) if n else None,
            "relative_delta": _ratio(sum(delta), sum(paired_left)) if n else None,
            "baseline_p50": _nearest_rank(left, 50), "candidate_p50": _nearest_rank(right, 50),
            "baseline_p95": _nearest_rank(left, 95), "candidate_p95": _nearest_rank(right, 95),
            "candidate_higher_cases": sum(d > 0 for d in delta),
            "candidate_lower_cases": sum(d < 0 for d in delta)}
    return output


def evaluate_deep_pairs(cases):
    """Declared paired cases, not proof of same snapshot or human factuality.

    Missing observations stay null. Full resource totals use all observed
    attempts, including failure/unknown; compare coverage only when both
    returned complete verified round observations. No per-case IDs emitted.
    """
    try:
        _require(type(cases) is list and 1 <= len(cases) <= MAX_CASES)
        matrix = {s: dict.fromkeys(_STATES, 0) for s in _STATES}
        all_pairs, sufficient_pairs, coverage_pairs = [], [], []
        for position, case in enumerate(cases, 1):
            _require(_shape(case, ("case_ordinal", "required_targets", "baseline", "candidate"))
                     and type(case["case_ordinal"]) is int and case["case_ordinal"] == position
                     and _count(case["required_targets"], 8) and case["required_targets"] >= 1)
            a, b = (_arm(case[k], case["required_targets"]) for k in ("baseline", "candidate"))
            matrix[a["state"]][b["state"]] += 1
            pair = (a["metrics"], b["metrics"])
            all_pairs.append(pair)
            if a["state"] == b["state"] == "sufficient":
                sufficient_pairs.append(pair)
            if a["coverage"] is not None and b["coverage"] is not None:
                coverage_pairs.append((a["coverage"], b["coverage"]))
        return {"schema": "sraf_arc_deep_paired_eval_v1",
            "scope": "declared_paired_trusted_retrieval_observations_not_causal",
            "declared_cases": len(cases), "state_transitions": matrix,
            "both_sufficient_cases": len(sufficient_pairs),
            "both_returned_observed_cases": len(coverage_pairs),
            "all_attempt_resources": _summary(all_pairs, _METRICS),
            "both_sufficient_resources": _summary(sufficient_pairs, _METRICS),
            "both_returned_coverage": _summary(coverage_pairs, (
                "remaining_targets", "semantic_evidence", "semantic_sources", "completed_rounds")),
            "provider_llm_calls": None, "prompt_tokens": None, "completion_tokens": None,
            "same_snapshot_attested": False, "human_factuality_verified": False,
            "production_authorized": False}
    except (ValueError, TypeError, KeyError, OverflowError):
        return None


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    if len(args) != 1:
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    try:
        report = evaluate_deep_pairs(_load(Path(args[0])))
        if report is None:
            raise ValueError("invalid_deep_pair")
    except (OSError, ValueError, TypeError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_DEEP_PAIR_OBSERVATIONS"}, sys.stderr)
        return 2
    _emit({"status": "EVALUATED_OFFLINE", "result": report}, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
