"""Local A9 Chat response + resource observations + human labels.

Read explicitly named files once per invocation, bind the review packet to
their canonical decoded contents, and reuse existing annotation/measurement
contracts. No provider calls, credentials, snapshot proof or rollout.
"""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

from .arc_chat_response_projection import extract_chat_report
from .arc_facet_review_packet import _encoded, _prepare, apply_review_labels
from .arc_ordinary_resource_projection import (
    prepare_chat_observation_bundle, evaluate_ordinary_observations,
)
from .arc_relax_annotation_cli import _load, _emit, MAX_FILE_BYTES

_SCHEMA = "sraf_arc_chat_human_review_v1"
_USAGE = (
    "python -m agent.es.evidence_core.arc_chat_review_packet "
    "prepare PRIVATE_MANIFEST.json PRIVATE_PACKET.json | "
    "evaluate PRIVATE_MANIFEST.json LABELED_PACKET.json"
)


def _prepare_chat_review(manifest, directory, *, load=_load):
    if type(manifest) is not dict or set(manifest) != {"policy", "cases", "facet_names"}:
        return None
    raw_manifest = {k: manifest[k] for k in ("policy", "cases")}
    cache = {}
    digests = {}
    size = len(_encoded(manifest))

    def once(path):
        nonlocal size
        if path not in cache:
            data = load(path)
            raw = _encoded(data)
            size += len(raw)
            if size > MAX_FILE_BYTES:
                raise ValueError("combined_input_size")
            cache[path] = data
            digests[path.name] = hashlib.sha256(raw).hexdigest()
        return cache[path]

    # Reuse filename, model, question, resource schema and arm association
    # checks. The loader guarantees subsequent extraction sees identical
    # decoded responses, not a second filesystem read.
    bundle = prepare_chat_observation_bundle(raw_manifest, directory, load=once)
    if bundle is None:
        return None
    reports = {"policy": manifest["policy"], "cases": []}
    for case in manifest["cases"]:
        projected = {k: case[k] for k in
                     ("facet_count", "min_evidence", "min_sources", "resources")}
        for arm in ("baseline", "candidate"):
            response = cache[directory / case[arm]["response"]]
            report = extract_chat_report(response, _include_report=True)
            if report is None:
                return None
            projected[arm] = report["report"]
        reports["cases"].append(projected)

    source = {"reports": reports, "facet_names": manifest["facet_names"]}
    prepared = _prepare(source)
    if prepared is None:
        return None
    packet, annotation, _ = prepared
    if annotation != bundle["annotation"]:
        return None
    # Bind every supplied response and observation, including information
    # not shown to the labeler. This is accidental mismatch protection,
    # not a signed receipt, same-run evidence, or independent attestation.
    digest = hashlib.sha256(_encoded({"manifest": manifest, "files": digests})).hexdigest()
    original_schema, original_digest = packet["schema"], packet["input_digest"]
    packet["schema"], packet["input_digest"] = _SCHEMA, digest
    _encoded(packet)
    return packet, source, bundle, original_schema, original_digest


def prepare_chat_review_packet(manifest, directory, *, load=_load):
    prepared = _prepare_chat_review(manifest, directory, load=load)
    return None if prepared is None else prepared[0]


def evaluate_chat_review_packet(manifest, labeled, directory, *, load=_load):
    prepared = _prepare_chat_review(manifest, directory, load=load)
    if prepared is None:
        return None
    packet, source, bundle, schema, digest = prepared
    if (type(labeled) is not dict or set(labeled) != set(packet)
            or labeled["schema"] != _SCHEMA
            or labeled["input_digest"] != packet["input_digest"]):
        return None
    # Delegate immutable field checking and complete human labels to the
    # existing packet contract. Never copy measurement values from labels.
    annotation = apply_review_labels(source, {**labeled, "schema": schema,
                                               "input_digest": digest})
    if annotation is None:
        return None
    return evaluate_ordinary_observations(
        {"annotation": annotation, "observations": bundle["observations"]})


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["--help"], ["-h"]):
        print(_USAGE)
        return 0
    if len(args) != 3 or args[0] not in ("prepare", "evaluate"):
        _emit({"status": "INVALID_ARGUMENTS", "usage": _USAGE}, sys.stderr)
        return 2
    try:
        manifest_path = Path(args[1])
        manifest = _load(manifest_path)
        if args[0] == "evaluate":
            result = evaluate_chat_review_packet(
                manifest, _load(Path(args[2])), manifest_path.parent)
            if result is None:
                raise ValueError("invalid_review")
            _emit({"status": "EVALUATED_OFFLINE", "result": result}, sys.stdout)
            return 0
        packet = prepare_chat_review_packet(manifest, manifest_path.parent)
        if packet is None:
            raise ValueError("invalid_manifest")
        raw = _encoded(packet)
    except (OSError, ValueError, TypeError, RecursionError):
        _emit({"status": "INVALID_OR_UNREADABLE_REVIEW_INPUT"}, sys.stderr)
        return 2
    try:
        fd = os.open(Path(args[2]), os.O_WRONLY | os.O_CREAT | os.O_EXCL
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
    _emit({"status": "PRIVATE_CHAT_REVIEW_PACKET_CREATED",
           "cases": len(packet["cases"]),
           "rows": sum(len(c["rows"]) for c in packet["cases"])}, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
