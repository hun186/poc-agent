"""Capture the ordinary report's post-selection model input for owned replay."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from hashlib import sha256
import json
import math

from .report_preferences import ReportWritingPreferences

MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
VERSION = 1


@dataclass(repr=False)
class ReportInputCapture:
    wire: dict | None = None
    snapshot: bytes | None = None


_capture: ContextVar[ReportInputCapture | None] = ContextVar("report_input_capture", default=None)


@contextmanager
def capture_report_input():
    capture = ReportInputCapture()
    token = _capture.set(capture)
    try:
        yield capture
    finally:
        _capture.reset(token)


def provider_binding(url: str) -> str:
    return sha256(url.encode("utf-8")).hexdigest()


def observe_report_wire(*, url, messages, model, options, timeout):
    capture = _capture.get()
    if capture is None:
        return
    capture.wire = None
    if (type(model) is str and 0 < len(model) <= 128
            and type(timeout) in (int, float) and math.isfinite(timeout) and timeout > 0
            and options == {} and len(messages) == 2
            and [message["role"] for message in messages] == ["system", "user"]):
        capture.wire = {
            "system": messages[0]["content"], "user": messages[1]["content"],
            "model": model, "timeout": timeout, "options": {},
            "provider": provider_binding(url),
        }


def observe_report_result(user_prompt, preferences, result, elapsed):
    capture = _capture.get()
    if capture is None:
        return
    capture.snapshot = None
    wire = capture.wire
    if wire is None or wire["user"] != user_prompt:
        return
    projection = {name: result[name] for name in (
        "question", "q", "q0", "citations", "reasoning", "used_uuids",
        "refno_uuid_map", "evidence_usage", "result_incomplete", "search_status",
    ) if name in result}
    data = {
        "version": VERSION, "wire": wire, "result": projection,
        "writing": (preferences or ReportWritingPreferences()).model_dump(),
        "elapsed": round(elapsed, 3),
    }
    try:
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        if load_snapshot(raw) is not None:
            capture.snapshot = raw
    except (ValueError, RecursionError, TypeError):
        pass


def load_snapshot(raw: bytes) -> dict | None:
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_SNAPSHOT_BYTES:
        return None
    try:
        data = json.loads(raw)
        if data["version"] != VERSION:
            return None
        wire = data["wire"]
        if wire["options"] != {} or not isinstance(wire["system"], str):
            return None
        payload = json.loads(wire["user"])
        result = data["result"]
        rows = payload["ev"]
        refs = [row["ref_no"] for row in rows]
        if (not refs or any(type(ref) is not int or ref < 1 for ref in refs)
                or len(refs) != len(set(refs))
                or len(rows) != result["evidence_usage"]["llm_input"]
                or payload["q0"] != result["q0"] or payload["q"] != result["q"]):
            return None
        mapping = result["refno_uuid_map"]
        citations = result["citations"]
        cited = {str(row["ref_no"]): row["uuid"] for row in citations}
        if set(mapping) != {str(ref) for ref in refs} or mapping != cited or len(citations) != len(refs):
            return None
        if any(not isinstance(uuid, str) or not uuid for uuid in mapping.values()):
            return None
        if "writing" in payload and payload["writing"] != data["writing"]:
            return None
        ReportWritingPreferences.model_validate(data["writing"])
        return {**data, "payload": payload}
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
