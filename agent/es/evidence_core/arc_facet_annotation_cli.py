"""Private local A9 paired selection annotation preparation.

Inputs are operator-provided ordered selected evidence references, not a live
capture or proof of equal snapshots. Never print references or infer labels.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .arc_acceptance_screen import _valid_policy
from .arc_facet_acceptance import screen_facet_acceptance
from .arc_relax_annotation_cli import _load, _emit, MAX_FILE_BYTES
from .arc_resource_eval import evaluate_resource_cases
from .arc_report_citation_projection import project_report_fixture
from .arc_chat_response_projection import project_chat_manifest
from .arc_semantic_eval import MAX_CASES, MAX_CASE_ROWS, MAX_TOTAL_ROWS

_USAGE = (
    "python -m agent.es.evidence_core.arc_facet_annotation_cli "
    "prepare PRIVATE_ARMS.json PRIVATE_ANNOTATION.json | "
    "prepare-reports PRIVATE_REPORTS.json PRIVATE_ANNOTATION.json | "
    "prepare-chat-files PRIVATE_MANIFEST.json PRIVATE_ANNOTATION.json | "
    "prepare-chat-observations PRIVATE_MANIFEST.json PRIVATE_BUNDLE.json | evaluate PRIVATE_ANNOTATION.json"
)
_CASE_KEYS = {"facet_count", "min_evidence", "min_sources", "baseline", "candidate", "resources"}


def _valid_key(value):
    return (type(value) is str and 0 < len(value) <= 256
            and bool(value.strip()) and not any(ord(c) < 32 for c in value))


def prepare_annotation(fixture):
    """Derive ranks and case-local source/row ordinals from exact supplied keys.

    No fuzzy text matching; each arm must have unique source/evidence pairs.
    Labels, anchor and strong flags are deliberately null until human review.
    """
    if (type(fixture) is not dict or set(fixture) != {"policy", "cases"}
            or not _valid_policy(fixture["policy"])
            or type(fixture["cases"]) is not list
            or not 1 <= len(fixture["cases"]) <= MAX_CASES):
        return None
    prepared = []
    total = 0
    for case in fixture["cases"]:
        if type(case) is not dict or set(case) != _CASE_KEYS:
            return None
        n, ev, src = (case[k] for k in ("facet_count", "min_evidence", "min_sources"))
        if (type(n) is not int or not 1 <= n <= 7
                or type(ev) is not int or not 1 <= ev <= MAX_CASE_ROWS
                or type(src) is not int or not 1 <= src <= MAX_CASE_ROWS):
            return None
        pairs = {}
        sources = {}
        for arm in ("baseline", "candidate"):
            items = case[arm]
            if type(items) is not list or len(items) > MAX_CASE_ROWS:
                return None
            seen = set()
            for rank, item in enumerate(items, 1):
                if (type(item) is not dict or set(item) != {"source_key", "evidence_key"}
                        or not all(_valid_key(v) for v in item.values())):
                    return None
                key = (item["source_key"], item["evidence_key"])
                if key in seen:
                    return None
                seen.add(key)
                if key not in pairs:
                    if len(pairs) >= MAX_CASE_ROWS:
                        return None
                    source = sources.setdefault(key[0], len(sources))
                    pairs[key] = {
                        "ordinal": len(pairs) + 1, "source": source,
                        "baseline_rank": None, "candidate_rank": None,
                        "gold": None, "direct_anchor": None, "strong": None,
                        "facet_gold": [None] * n,
                    }
                pairs[key][arm + "_rank"] = rank
        total += len(pairs)
        if not pairs or total > MAX_TOTAL_ROWS:
            return None
        # References remain local; output evaluation never includes these keys.
        prepared.append({
            "facets": {"facet_count": n, "min_evidence": ev, "min_sources": src,
                       "rows": list(pairs.values())},
            "resources": case["resources"],
            "references": [{"ordinal": row["ordinal"], "source_key": key[0],
                            "evidence_key": key[1]} for key, row in pairs.items()],
        })
    if evaluate_resource_cases([c["resources"] for c in prepared]) is None:
        return None
    return {"policy": fixture["policy"], "cases": prepared}


def evaluate_annotation(annotation):
    """Check reference/ordinal alignment and delegate only label/count data.

    The operator must preserve ranks, references, resource observations and
    case identity from preparation. This is not a tamper-proof receipt.
    """
    if (type(annotation) is not dict or set(annotation) != {"policy", "cases"}
            or type(annotation["cases"]) is not list
            or not 1 <= len(annotation["cases"]) <= MAX_CASES):
        return None
    cases = []
    for case in annotation["cases"]:
        if (type(case) is not dict or set(case) != {"facets", "resources", "references"}
                or type(case["facets"]) is not dict
                or type(case["references"]) is not list):
            return None
        rows = case["facets"].get("rows")
        refs = case["references"]
        if (type(rows) is not list or not 1 <= len(rows) <= MAX_CASE_ROWS
                or len(refs) != len(rows)):
            return None
        seen = set()
        by_source = {}
        by_ordinal = {}
        for row, ref in zip(rows, refs):
            if (type(row) is not dict or type(ref) is not dict
                    or set(ref) != {"ordinal", "source_key", "evidence_key"}
                    or type(ref["ordinal"]) is not int or ref["ordinal"] != row.get("ordinal")
                    or not _valid_key(ref["source_key"]) or not _valid_key(ref["evidence_key"])
                    or type(row.get("source")) is not int):
                return None
            key = (ref["source_key"], ref["evidence_key"])
            source = row["source"]
            if (key in seen or by_source.setdefault(key[0], source) != source
                    or by_ordinal.setdefault(source, key[0]) != key[0]):
                return None
            seen.add(key)
        cases.append({"facets": case["facets"], "resources": case["resources"]})
    return screen_facet_acceptance({"policy": annotation["policy"], "cases": cases})


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    if not ((len(args) == 3 and args[0] in ("prepare", "prepare-reports", "prepare-chat-files", "prepare-chat-observations"))
            or (len(args) == 2 and args[0] == "evaluate")):
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    if args[0] == "prepare-chat-observations":
        # Deferred to avoid a circular dependency; import failures must not
        # be mistaken for malformed operator input.
        from .arc_ordinary_resource_projection import prepare_chat_observation_bundle
    try:
        data = _load(Path(args[1]))
        if args[0] == "evaluate":
            result = evaluate_annotation(data)
            if result is None:
                raise ValueError("invalid_annotation")
            _emit({"status": "EVALUATED_OFFLINE", "result": result}, sys.stdout)
            return 0
        if args[0] == "prepare-reports":
            data = project_report_fixture(data)
        elif args[0] == "prepare-chat-files":
            data = project_chat_manifest(data, Path(args[1]).parent)
        if args[0] == "prepare-chat-observations":
            prepared = prepare_chat_observation_bundle(data, Path(args[1]).parent)
        else:
            prepared = prepare_annotation(data)
        if prepared is None:
            raise ValueError("invalid_arms")
        raw = (json.dumps(prepared, ensure_ascii=True, indent=2, allow_nan=False)
               + "\n").encode("utf-8")
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError("output_size")
    except (OSError, ValueError, TypeError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_FIXTURE"}, sys.stderr)
        return 2
    try:
        fd = os.open(Path(args[2]), os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | getattr(os, "O_BINARY", 0), 0o600)
    except OSError:
        _emit({"status": "OUTPUT_NOT_CREATED"}, sys.stderr)
        return 2
    try:
        with os.fdopen(fd, "wb") as target:
            target.write(raw)
            target.flush()
    except OSError:
        _emit({"status": "OUTPUT_WRITE_FAILED_MAY_BE_PARTIAL"}, sys.stderr)
        return 2
    bundled = args[0] == "prepare-chat-observations"
    annotation = prepared["annotation"] if bundled else prepared
    _emit({"status": "PRIVATE_OBSERVATION_BUNDLE_CREATED" if bundled else "PRIVATE_ANNOTATION_CREATED",
           "cases": len(annotation["cases"]),
           "rows_to_label": sum(len(c["references"]) for c in annotation["cases"])}, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
