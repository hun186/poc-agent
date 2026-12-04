"""Private human review of report claims, separate from evidence selection.

No automatic claim extraction or truth inference. A reviewer must enumerate
material factual claims and mark whether the supplied citations support them.
A clean screen is not proof of factual truth or completeness.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import os
import sys
from pathlib import Path

from .arc_a9_frozen_review import project_factuality_source, _attempt_summary
from .arc_facet_review_packet import _encoded, _prepare
from .arc_relax_annotation_cli import _load, _emit

_SCHEMA = "sraf_arc_report_factuality_packet_v1"
_CLAIMS = ("supported", "unsupported", "contradicted", "uncertain")
_FACETS = ("adequate", "partial", "missing", "uncertain")
_MAX_CLAIMS = 256
_USAGE = ("python -m agent.es.evidence_core.arc_report_factuality_review "
          "prepare PRIVATE_INPUT.json PRIVATE_PACKET.json | "
          "evaluate PRIVATE_INPUT.json LABELED_PACKET.json\n"
          "PRIVATE_INPUT accepts a report fixture or a saved frozen report-pair batch.")


def _prepare_packet(source):
    original = source
    if type(source) is dict and set(source) in (
            {"policy", "cases"}, {"policy", "cases", "attempts"}):
        # Projection validates the complete saved pair and its citations.
        source = project_factuality_source(source)
        if source is None:
            return None
    elif _prepare(source) is None:
        return None
    # Bind the labels to the complete original input, including pair metadata.
    packet = {"schema": _SCHEMA, "input_digest": hashlib.sha256(_encoded(original)).hexdigest(),
              "cases": []}
    mapping = []
    for case, facets in zip(source["reports"]["cases"], source["facet_names"]):
        reports = []
        for arm in ("baseline", "candidate"):
            report = case[arm]
            answer = report.get("answer")
            if type(answer) is not str or not answer.strip() or len(answer) > 131072:
                return None
            visible = {"answer": answer, "citations": [
                {k: c[k] for k in ("ref_no", "text", "date_iso", "date_precision",
                                    "event_time_candidates") if k in c}
                for c in report["citations"]]}
            reports.append((hashlib.sha256(_encoded(visible)).digest(), arm, visible))
        # Hide explicit arm/strategy, not guaranteed double blinding.
        reports.sort(key=lambda item: item[0])
        mapping.append([arm for _, arm, _ in reports])
        packet["cases"].append({"question": case["baseline"]["question"],
            "facet_names": facets, "reports": [
                {**visible, "ordinal": i, "review_complete": None,
                 "claims": None, "facet_adequacy": [None] * len(facets)}
                for i, (_, _, visible) in enumerate(reports, 1)]})
    _encoded(packet)
    return packet, mapping


def prepare_factuality_packet(source):
    prepared = _prepare_packet(source)
    return None if prepared is None else prepared[0]


def _review(row, expected, n):
    if (type(row) is not dict or set(row) != set(expected)
            or type(row["ordinal"]) is not int
            or any(row[k] != expected[k] for k in expected
                   if k not in ("claims", "review_complete", "facet_adequacy"))
            or row["review_complete"] is not True
            or type(row["claims"]) is not list or len(row["claims"]) > _MAX_CLAIMS
            or type(row["facet_adequacy"]) is not list
            or len(row["facet_adequacy"]) != n
            or any(type(v) is not str or v not in _FACETS for v in row["facet_adequacy"])):
        return None
    counts = dict.fromkeys(_CLAIMS, 0)
    known_refs = {c["ref_no"] for c in expected["citations"]}
    seen = set()
    for claim in row["claims"]:
        if (type(claim) is not dict or set(claim) != {"quote", "verdict", "refs"}
                or type(claim["quote"]) is not str
                or not 0 < len(claim["quote"]) <= 4096
                or claim["quote"] != claim["quote"].strip()
                or claim["quote"] not in expected["answer"]
                or claim["quote"] in seen
                or type(claim["verdict"]) is not str or claim["verdict"] not in _CLAIMS
                or type(claim["refs"]) is not list or len(claim["refs"]) > 256
                or any(type(r) is not int or r not in known_refs for r in claim["refs"])
                or len(set(claim["refs"])) != len(claim["refs"])
                or (claim["verdict"] in ("supported", "contradicted") and not claim["refs"])):
            return None
        seen.add(claim["quote"])
        counts[claim["verdict"]] += 1
    return counts, row["facet_adequacy"]


def evaluate_factuality_packet(source, labeled):
    prepared = _prepare_packet(source)
    if prepared is None:
        return None
    expected, mapping = prepared
    if (type(labeled) is not dict or set(labeled) != set(expected)
            or labeled["schema"] != _SCHEMA
            or labeled["input_digest"] != expected["input_digest"]
            or type(labeled["cases"]) is not list
            or len(labeled["cases"]) != len(expected["cases"])):
        return None
    totals = {arm: Counter(dict.fromkeys(_CLAIMS, 0)) for arm in ("baseline", "candidate")}
    blockers, incomplete = Counter(), Counter()
    ranks = {"missing": 0, "partial": 1, "adequate": 2}
    for given, original, arms in zip(labeled["cases"], expected["cases"], mapping):
        if (type(given) is not dict or set(given) != set(original)
                or given["question"] != original["question"]
                or given["facet_names"] != original["facet_names"]
                or type(given["reports"]) is not list or len(given["reports"]) != 2):
            return None
        reviewed = {}
        for row, fixed, arm in zip(given["reports"], original["reports"], arms):
            result = _review(row, fixed, len(original["facet_names"]))
            if result is None:
                return None
            counts, facets = result
            totals[arm].update(counts)
            if not sum(counts.values()):
                incomplete[arm + "_no_claims_enumerated"] += 1
            if counts["uncertain"]:
                incomplete[arm + "_uncertain_claims"] += counts["uncertain"]
            reviewed[arm] = result
        candidate, facets = reviewed["candidate"]
        for label in ("unsupported", "contradicted"):
            if candidate[label]:
                blockers["candidate_" + label + "_claims"] += candidate[label]
        for a, b in zip(reviewed["baseline"][1], facets):
            if "uncertain" in (a, b):
                incomplete["uncertain_facet"] += 1
            elif ranks[b] < ranks[a]:
                blockers["facet_adequacy_regression"] += 1
            if b == "missing":
                blockers["candidate_missing_facet"] += 1
            elif b == "partial":
                incomplete["candidate_partial_facet"] += 1
    attempts = None
    if set(source) in ({"policy", "cases"}, {"policy", "cases", "attempts"}):
        # _prepare_packet already validated the exact original saved batch.
        attempts = _attempt_summary(source, {c["pair"]["fixture_digest"] for c in source["cases"]})
        if attempts is None:
            return None
        if attempts["incomplete"]:
            blockers["declared_attempt_not_completed"] += attempts["incomplete"]
    return {"schema": "sraf_arc_report_factuality_screen_v1",
            **({"attempt_inventory": attempts} if attempts is not None else {}),
            "scope": "human_enumerated_claim_support_against_returned_citations",
            "status": "BLOCKED" if blockers else "INCOMPLETE" if incomplete else "NO_FLAGGED_REGRESSION",
            "cases": len(mapping), "claims": {k: dict(v) for k, v in totals.items()},
            "blockers": dict(blockers), "incomplete": dict(incomplete),
            "complete_claim_inventory_proven": False, "external_truth_proven": False,
            "production_authorized": False}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    if len(args) != 3 or args[0] not in ("prepare", "evaluate"):
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    try:
        source = _load(Path(args[1]))
        if args[0] == "evaluate":
            result = evaluate_factuality_packet(source, _load(Path(args[2])))
            if result is None:
                raise ValueError("invalid_review")
            _emit({"status": "EVALUATED_OFFLINE", "result": result}, sys.stdout)
            return 0
        packet = prepare_factuality_packet(source)
        if packet is None:
            raise ValueError("invalid_report")
        raw = _encoded(packet)
    except (OSError, ValueError, TypeError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_REVIEW"}, sys.stderr)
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
    _emit({"status": "PRIVATE_FACTUALITY_PACKET_CREATED", "cases": len(packet["cases"])}, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
