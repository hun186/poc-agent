"""Local human labeling of the exact union of already saved report citations.

No provider, network, inferred labels or production authority. The private
packet intentionally hides arm membership/rank and source identifiers; order
is deterministic, not randomized or a guarantee of double blinding. Keep
the input, packet and annotation in an operator-owned private directory.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

from .arc_facet_annotation_cli import prepare_annotation, evaluate_annotation
from .arc_report_citation_projection import project_report_fixture
from .arc_relax_annotation_cli import _load, _emit
from .arc_private_json import _encoded

_SCHEMA = "sraf_arc_facet_human_review_v1"
_LABELS = ("gold", "direct_anchor", "strong", "facet_gold")
_USAGE = (
    "python -m agent.es.evidence_core.arc_facet_review_packet "
    "prepare PRIVATE_INPUT.json PRIVATE_PACKET.json | "
    "apply PRIVATE_INPUT.json LABELED_PACKET.json PRIVATE_ANNOTATION.json | "
    "evaluate PRIVATE_INPUT.json LABELED_PACKET.json"
)


def _prepare(source):
    if type(source) is not dict or set(source) != {"reports", "facet_names"}:
        return None
    reports, names = source["reports"], source["facet_names"]
    projected = project_report_fixture(reports)
    annotation = prepare_annotation(projected)
    if annotation is None or type(names) is not list or len(names) != len(annotation["cases"]):
        return None
    packet = {"schema": _SCHEMA, "input_digest": hashlib.sha256(_encoded(source)).hexdigest(),
              "cases": []}
    mappings = []
    for raw_case, keys, case, facets in zip(reports["cases"], projected["cases"],
                                         annotation["cases"], names):
        n = case["facets"]["facet_count"]
        if (type(facets) is not list or len(facets) != n
                or any(type(v) is not str or not 0 < len(v) <= 160
                       or v != v.strip() or any(ord(c) < 32 for c in v) for v in facets)
                or len({v.casefold() for v in facets}) != n):
            return None
        by_key = {}
        for arm in ("baseline", "candidate"):
            for key, citation in zip(keys[arm], raw_case[arm]["citations"]):
                identity = (key["source_key"], key["evidence_key"])
                by_key.setdefault(identity, citation)
        # Do not expose original rank-derived ordinals. Rebuild local review
        # ordinals and source groups from a deterministic key order.
        ordered = sorted(case["references"], key=lambda r: (r["evidence_key"], r["source_key"]))
        groups, review_rows, mapping = {}, [], []
        for i, ref in enumerate(ordered, 1):
            citation = by_key[(ref["source_key"], ref["evidence_key"])]
            group = groups.setdefault(ref["source_key"], len(groups) + 1)
            mapping.append(ref["ordinal"] - 1)
            review_rows.append({
                "ordinal": i, "source_group": group, "text": citation["text"],
                "date_iso": citation.get("date_iso"),
                "date_precision": citation.get("date_precision"),
                "event_time_candidates": sorted(citation.get("event_time_candidates", []),
                    key=lambda v: json.dumps(v, ensure_ascii=True, sort_keys=True)),
                "gold": None, "direct_anchor": None, "strong": None,
                "facet_gold": [None] * n,
            })
        packet["cases"].append({"question": raw_case["baseline"]["question"],
                                "facet_names": facets, "rows": review_rows})
        mappings.append(mapping)
    _encoded(packet)
    return packet, annotation, mappings


def prepare_review_packet(source):
    prepared = _prepare(source)
    return None if prepared is None else prepared[0]


def apply_review_labels(source, labeled):
    """Regenerate the immutable review packet; accept only complete labels.

    Do not take ranks, resource values, reference keys or other metadata from
    the labeler. The digest catches accidental source mismatch, not malicious
    alteration of both local inputs. Actual label truth remains human-owned.
    """
    prepared = _prepare(source)
    if prepared is None:
        return None
    expected, annotation, mappings = prepared
    if (type(labeled) is not dict or set(labeled) != set(expected)
            or labeled["schema"] != _SCHEMA
            or labeled["input_digest"] != expected["input_digest"]
            or type(labeled["cases"]) is not list
            or len(labeled["cases"]) != len(expected["cases"])):
        return None
    for given, original, case, mapping in zip(labeled["cases"], expected["cases"],
                                                annotation["cases"], mappings):
        if (type(given) is not dict or set(given) != set(original)
                or given["question"] != original["question"]
                or given["facet_names"] != original["facet_names"]
                or type(given["rows"]) is not list
                or len(given["rows"]) != len(original["rows"])):
            return None
        for row, expected_row, target in zip(given["rows"], original["rows"], mapping):
            if (type(row) is not dict or set(row) != set(expected_row)
                    or type(row["ordinal"]) is not int or type(row["source_group"]) is not int
                    or any(row[k] != v for k, v in expected_row.items() if k not in _LABELS)):
                return None
            case["facets"]["rows"][target].update({k: row[k] for k in _LABELS})
    if evaluate_annotation(annotation) is None:
        return None
    return annotation


def evaluate_review_packet(source, labeled):
    """Rebind independently supplied labels before aggregate-only evaluation.

    No intermediate annotation file or caller-supplied ranks/resources.
    Does not attest provenance, model execution, labeling truth or rollout.
    """
    annotation = apply_review_labels(source, labeled)
    return None if annotation is None else evaluate_annotation(annotation)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    if not ((len(args) == 3 and args[0] in ("prepare", "evaluate"))
            or (len(args) == 4 and args[0] == "apply")):
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    try:
        source = _load(Path(args[1]))
        if args[0] == "evaluate":
            result = evaluate_review_packet(source, _load(Path(args[2])))
            if result is None:
                raise ValueError("invalid_review")
            _emit({"status": "EVALUATED_OFFLINE", "result": result}, sys.stdout)
            return 0
        prepared = (prepare_review_packet(source) if args[0] == "prepare"
                    else apply_review_labels(source, _load(Path(args[2]))))
        if prepared is None:
            raise ValueError("invalid_review")
        raw = _encoded(prepared)
    except (OSError, ValueError, TypeError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_REVIEW_INPUT"}, sys.stderr)
        return 2
    try:
        fd = os.open(Path(args[-1]), os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | getattr(os, "O_BINARY", 0), 0o600)
    except OSError:
        _emit({"status": "OUTPUT_NOT_CREATED"}, sys.stderr)
        return 2
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
    except OSError:
        _emit({"status": "OUTPUT_WRITE_FAILED_MAY_BE_PARTIAL"}, sys.stderr)
        return 2
    rows = sum(len(c["rows"] if args[0] == "prepare" else c["references"])
               for c in prepared["cases"])
    _emit({"status": "PRIVATE_REVIEW_PACKET_CREATED" if args[0] == "prepare"
           else "PRIVATE_LABELED_ANNOTATION_CREATED",
           "cases": len(prepared["cases"]), "rows": rows}, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
