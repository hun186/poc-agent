"""Parse one operator-isolated count-only trusted-loop log, offline.

Only the exact three metric messages are accepted. No timestamps, arbitrary
application logs, raw provider text, inferred results, or source attestation.
The operator must isolate one attempt before capture; a matching hash binds
bytes, not their origin. Missing observations stay unknown.
"""
from __future__ import annotations

import hashlib
import json

from agent.es.evidence_core.arc_private_json import _unique_pairs, _MAX_PRIVATE_BYTES
from .arc_deep_paired_eval import _arm, _shape

_ROUND = "SRAF_ARC_DEEP_ROUND_OUTCOME"
_RESOURCE = "SRAF_ARC_DEEP_RETRIEVAL_RESOURCE"
_CALLBACK = "SRAF_ARC_DEEP_CALLBACK_RESOURCE"
_SCHEMA = "sraf_arc_deep_isolated_log_capture_v1"


def _require(condition):
    if not condition:
        raise ValueError("invalid_isolated_deep_log")


def prepare_log_packet(capture, raw, targets):
    """Construct a validated journal packet from a bound metadata envelope.

    The returned safe_audit must be captured separately from the actual
    result. Raised/unknown have no result. No synthesized terminal audit.
    A strict ordered prefix of completed rounds can survive an interruption.
    """
    _require(_shape(capture, ("schema", "binding", "attempt_state", "result", "log_sha256"))
             and capture["schema"] == _SCHEMA
             and capture["attempt_state"] in ("returned", "raised", "unknown")
             and type(raw) is bytes and len(raw) <= _MAX_PRIVATE_BYTES
             and capture["log_sha256"] == hashlib.sha256(raw).hexdigest())
    # Require full LF-terminated messages (CRLF allowed). A torn final line
    # is not silently dropped. An empty stream has no observations.
    _require(not raw or raw.endswith(b"\n"))
    lines = raw.decode("utf-8").split("\n")[:-1]
    _require(len(lines) <= 10)
    rows, resource, callbacks = [], None, None
    for line in lines:
        if line.endswith("\r"):
            line = line[:-1]
        prefix, separator, payload = line.partition("=")
        _require(separator == "=" and prefix in (_ROUND, _RESOURCE, _CALLBACK)
                 and "\r" not in payload and len(payload) <= 65536)
        row = json.loads(payload, object_pairs_hook=_unique_pairs)
        _require(type(row) is dict)
        if prefix == _ROUND:
            _require(resource is None and callbacks is None and len(rows) < 8)
            rows.append(row)
        elif prefix == _RESOURCE:
            _require(resource is None and callbacks is None)
            resource = row
        else:
            _require(callbacks is None)
            callbacks = row
    observation = {"attempt_state": capture["attempt_state"], "result": capture["result"],
                   "resource": resource, "callbacks": callbacks,
                   "rounds": rows if rows or capture["attempt_state"] == "returned" else None}
    _arm(observation, targets)
    return {"binding": capture["binding"], "observation": observation}
