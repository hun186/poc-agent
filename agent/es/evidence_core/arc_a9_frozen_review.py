"""Offline human review of saved frozen synthesis pairs.

Pair metadata is operator-supplied, not attested. Keep synthesis-only timing
and callback attempts separate from full resource acceptance. No service IO.
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
from pathlib import Path

from .arc_facet_review_packet import _encoded, _prepare, apply_review_labels
from .arc_facet_annotation_cli import evaluate_annotation
from .arc_report_citation_projection import project_report_citations
from .arc_resource_eval import METRICS, evaluate_resource_cases
from .arc_relax_annotation_cli import _load, _emit
from .arc_semantic_eval import MAX_CASES, MAX_CASE_ROWS

_SCHEMA = "sraf_arc_a9_frozen_review_v1"
_PAIR_KEYS = {"schema", "scope", "fixture_digest", "model", "candidate_policy",
              "reports", "synthesis_observations", "live_retrieval",
              "complete_transport_totals", "production_authorized"}
_SEMANTIC_KEYS = {"semantic_callback_attempts", "semantic_provider_calls",
                  "semantic_prompt_tokens", "semantic_completion_tokens"}
_LEGACY = "offline_heuristic_not_live_semantic_a6"
_SEMANTIC = "frozen_ordinary_a6_dual_verdict_callback"
_ZERO_SCHEMA = "sraf_arc_a9_zero_strict_report_pair_v1"
_ZERO_SCOPE = "frozen_zero_strict_legacy_baseline_vs_semantic_candidate_reports"
_ZERO_SEMANTIC = "ordinary_zero_strict_dual_verdict_callback"
_ZERO_PAIR_KEYS = {
    "schema", "scope", "fixture_digest", "review_digest", "model",
    "candidate_status", "candidate_policy", "baseline_rows", "candidate_rows",
    "baseline_worker_elapsed_ms", "baseline_elapsed_scope",
    "semantic_callback_attempts", "semantic_provider_calls",
    "semantic_prompt_tokens", "semantic_completion_tokens",
    "reports", "synthesis_observations", "live_retrieval",
    "complete_transport_totals", "production_authorized",
}
_USAGE = ("python -m agent.es.evidence_core.arc_a9_frozen_review "
          "prepare PRIVATE_PAIRS.json PRIVATE_PACKET.json | "
          "evaluate PRIVATE_PAIRS.json LABELED_PACKET.json")


def _valid_pair(pair):
    if type(pair) is not dict:
        return False
    zero = pair.get("schema") == _ZERO_SCHEMA
    mode = pair.get("candidate_policy")
    if zero:
        if (set(pair) != _ZERO_PAIR_KEYS
                or pair["scope"] != _ZERO_SCOPE
                or mode != _ZERO_SEMANTIC
                or type(pair["review_digest"]) is not str
                or re.fullmatch(r"[0-9a-f]{64}", pair["review_digest"]) is None
                or pair["candidate_status"] not in ("coverage_sufficient", "coverage_insufficient")
                or type(pair["baseline_rows"]) is not int
                or not 1 <= pair["baseline_rows"] <= MAX_CASE_ROWS
                or type(pair["candidate_rows"]) is not int
                or not 0 <= pair["candidate_rows"] <= 8
                or type(pair["baseline_worker_elapsed_ms"]) is not int
                or not 0 <= pair["baseline_worker_elapsed_ms"] <= 10**12
                or pair["baseline_elapsed_scope"] !=
                   "parent_wall_clock_includes_worker_startup_validation_and_ipc"
                or type(pair["semantic_callback_attempts"]) is not int
                or pair["semantic_callback_attempts"] != 1
                or any(pair[k] is not None for k in (
                    "semantic_provider_calls", "semantic_prompt_tokens",
                    "semantic_completion_tokens"))
                or any(pair[k] is not False for k in (
                    "live_retrieval", "complete_transport_totals", "production_authorized"))
                or (pair["candidate_status"] == "coverage_sufficient"
                    and pair["candidate_rows"] < 1)
                or (pair["candidate_status"] == "coverage_insufficient"
                    and pair["candidate_rows"] != 0)):
            return False
    else:
        if (type(mode) is not str or mode not in (_LEGACY, _SEMANTIC)
                or set(pair) != (_PAIR_KEYS | (_SEMANTIC_KEYS if mode == _SEMANTIC else set()))
                or pair["schema"] != "sraf_arc_a9_frozen_report_pair_v1"
                or pair["scope"] != "isolated_frozen_legacy_builder_then_private_report_synthesis"
                or any(pair[k] is not False for k in ("live_retrieval", "complete_transport_totals",
                                                      "production_authorized"))):
            return False
        if mode == _SEMANTIC and (
                type(pair["semantic_callback_attempts"]) is not int
                or pair["semantic_callback_attempts"] != 1
                or any(pair[k] is not None for k in _SEMANTIC_KEYS - {"semantic_callback_attempts"})):
            return False

    if (type(pair["fixture_digest"]) is not str
            or re.fullmatch(r"[0-9a-f]{64}", pair["fixture_digest"]) is None
            or type(pair["model"]) is not str or not 0 < len(pair["model"]) <= 240
            or pair["model"] != pair["model"].strip()
            or any(ord(c) < 32 for c in pair["model"])):
        return False
    for key in ("reports", "synthesis_observations"):
        if type(pair[key]) is not dict or set(pair[key]) != {"baseline", "candidate"}:
            return False
    for arm in ("baseline", "candidate"):
        report, record = pair["reports"][arm], pair["synthesis_observations"][arm]
        citations = project_report_citations(report)
        if citations is None:
            return False
        if arm == "baseline" and not citations:
            return False
        if zero:
            expected_attempts = (1 if arm == "baseline" or
                                 pair["candidate_status"] == "coverage_sufficient" else 0)
            expected_mode = ("synthesized" if expected_attempts else "evidence_abstention")
            if (type(record) is not dict
                    or set(record) != {"elapsed_ms", "report_callback_attempts", "provider_calls",
                                       "prompt_tokens", "completion_tokens", "report_mode"}
                    or record["report_mode"] != expected_mode
                    or type(record["report_callback_attempts"]) is not int
                    or record["report_callback_attempts"] != expected_attempts):
                return False
            if arm == "candidate":
                if ((pair["candidate_status"] == "coverage_insufficient"
                     and (citations or report.get("evidence_usage", {}).get(
                         "llm_skipped_no_evidence") is not True))
                        or (pair["candidate_status"] == "coverage_sufficient" and not citations)):
                    return False
        else:
            if not citations:
                return False
            if (type(record) is not dict
                    or set(record) != {"elapsed_ms", "report_callback_attempts", "provider_calls",
                                       "prompt_tokens", "completion_tokens"}
                    or type(record["report_callback_attempts"]) is not int
                    or record["report_callback_attempts"] != 1):
                return False
        if (type(record["elapsed_ms"]) is not int
                or not 0 <= record["elapsed_ms"] <= 10**12
                or any(record[k] is not None for k in (
                    "provider_calls", "prompt_tokens", "completion_tokens"))):
            return False
    return pair["reports"]["baseline"]["question"] == pair["reports"]["candidate"]["question"]

def _attempt_summary(data, completed):
    """Operator-declared one-attempt-per-fixture inventory; not attestation."""
    if "attempts" not in data:
        return {"status": "not_recorded", "completed": len(completed),
                "attempted": None, "incomplete": None,
                "inventory_completeness_proven": False}
    attempts = data["attempts"]
    if type(attempts) is not list or not 1 <= len(attempts) <= MAX_CASES:
        return None
    seen, successful = set(), set()
    for item in attempts:
        if (type(item) is not dict or set(item) != {"fixture_digest", "status"}
                or type(item["fixture_digest"]) is not str
                or re.fullmatch(r"[0-9a-f]{64}", item["fixture_digest"]) is None
                or item["fixture_digest"] in seen
                or item["status"] not in ("completed", "incomplete")):
            return None
        digest = item["fixture_digest"]
        seen.add(digest)
        if item["status"] == "completed":
            successful.add(digest)
    if successful != completed:
        return None
    incomplete = len(seen) - len(successful)
    return {"status": "incomplete_attempts" if incomplete else "all_declared_completed",
            "completed": len(successful), "attempted": len(seen),
            "incomplete": incomplete, "inventory_completeness_proven": False}


def _source(data):
    if (type(data) is not dict or set(data) not in (
            {"policy", "cases"}, {"policy", "cases", "attempts"})
            or type(data["cases"]) is not list
            or not 1 <= len(data["cases"]) <= MAX_CASES):
        return None
    digest = hashlib.sha256(_encoded(data)).hexdigest()
    cases, facets, timing, seen, modes, models = [], [], [], set(), set(), set()
    callback_attempts = {"baseline": 0, "candidate": 0}
    semantic_attempts = 0
    for case in data["cases"]:
        if (type(case) is not dict
                or set(case) != {"pair", "facet_names", "min_evidence", "min_sources"}
                or type(case["facet_names"]) is not list or not _valid_pair(case["pair"])):
            return None
        pair = case["pair"]
        if pair["fixture_digest"] in seen:
            return None
        seen.add(pair["fixture_digest"])
        modes.add(pair["candidate_policy"])
        models.add(pair["model"])
        for arm in ("baseline", "candidate"):
            callback_attempts[arm] += pair["synthesis_observations"][arm]["report_callback_attempts"]
        if pair["candidate_policy"] in (_SEMANTIC, _ZERO_SEMANTIC):
            semantic_attempts += pair["semantic_callback_attempts"]
        if len(modes) != 1 or len(models) != 1:
            return None
        # No full-scope elapsed/call/token measurements are available.
        # In particular, the semantic assessment ran before synthesis.
        unknown = {"status": "completed", **dict.fromkeys(METRICS)}
        cases.append({"facet_count": len(case["facet_names"]),
                      "min_evidence": case["min_evidence"], "min_sources": case["min_sources"],
                      **pair["reports"], "resources": {"baseline": dict(unknown),
                                                       "candidate": dict(unknown)}})
        facets.append(case["facet_names"])
        timing.append({arm: {**unknown, "elapsed_ms":
                              pair["synthesis_observations"][arm]["elapsed_ms"]}
                       for arm in ("baseline", "candidate")})
    attempts = _attempt_summary(data, seen)
    if attempts is None:
        return None
    source = {"reports": {"policy": data["policy"], "cases": cases}, "facet_names": facets}
    prepared = _prepare(source)
    if prepared is None:
        return None
    packet = prepared[0]
    original_schema, original_digest = packet["schema"], packet["input_digest"]
    packet["schema"], packet["input_digest"] = _SCHEMA, digest
    _encoded(packet)
    return (source, packet, original_schema, original_digest, timing, next(iter(modes)),
            callback_attempts, semantic_attempts, attempts)


def prepare_frozen_review(data):
    prepared = _source(data)
    return None if prepared is None else prepared[1]


def project_factuality_source(data):
    """Project a validated saved report pair into the existing factuality input."""
    prepared = _source(data)
    return None if prepared is None else prepared[0]


def evaluate_frozen_review(data, labeled):
    prepared = _source(data)
    if prepared is None:
        return None
    (source, packet, schema, digest, timing, mode, callback_attempts,
     semantic_attempts, attempts) = prepared
    if (type(labeled) is not dict or set(labeled) != set(packet)
            or labeled["schema"] != _SCHEMA or labeled["input_digest"] != packet["input_digest"]):
        return None
    annotation = apply_review_labels(source, {**labeled, "schema": schema,
                                               "input_digest": digest})
    if annotation is None:
        return None
    quality = evaluate_annotation(annotation)
    measurements = evaluate_resource_cases(timing)
    if quality is None or measurements is None:
        return None
    # Report quality/resource metrics remain completed-pair-only. An
    # incomplete declared attempt blocks acceptance regardless of that subset.
    if attempts["incomplete"]:
        quality["status"] = "BLOCKED"
    return {"schema": "sraf_arc_a9_frozen_review_result_v1",
            "candidate_policy": mode, "acceptance": quality,
            "attempt_inventory": attempts,
            "synthesis_only_elapsed_ms": measurements["both_completed"]["elapsed_ms"],
            "report_callback_attempts": callback_attempts,
            "semantic_callback_attempts": semantic_attempts
                if mode in (_SEMANTIC, _ZERO_SEMANTIC) else None,
            "complete_transport_totals": False, "production_authorized": False}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    if len(args) != 3 or args[0] not in ("prepare", "evaluate"):
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    try:
        data = _load(Path(args[1]))
        if args[0] == "evaluate":
            result = evaluate_frozen_review(data, _load(Path(args[2])))
            if result is None:
                raise ValueError("invalid_review")
            _emit({"status": "EVALUATED_OFFLINE", "result": result}, sys.stdout)
            return 0
        packet = prepare_frozen_review(data)
        if packet is None:
            raise ValueError("invalid_pair")
        raw = _encoded(packet)
    except (OSError, ValueError, TypeError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_PAIR"}, sys.stderr)
        return 2
    try:
        fd = os.open(Path(args[2]), os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
    except OSError:
        _emit({"status": "OUTPUT_NOT_CREATED_OR_WRITE_FAILED"}, sys.stderr)
        return 2
    _emit({"status": "PRIVATE_FROZEN_REVIEW_CREATED", "cases": len(packet["cases"]),
           "rows": sum(len(c["rows"]) for c in packet["cases"])}, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
