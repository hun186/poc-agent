"""Capture the ordinary report's post-selection model input for owned replay."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
from threading import Lock

from .report_candidate_replay import (
    CANDIDATE_VERSION, project_candidates,
)
from .report_preferences import ReportWritingPreferences

MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
VERSION = 1


@dataclass(repr=False)
class ReportInputCapture:
    collect_candidates: bool = False
    search: tuple | None = None
    search_lock: Lock = field(default_factory=Lock)
    candidate: dict | None = None
    wire: dict | None = None
    snapshot: bytes | None = None


_capture: ContextVar[ReportInputCapture | None] = ContextVar("report_input_capture", default=None)


@contextmanager
def capture_report_input(*, collect_candidates=False):
    capture = ReportInputCapture(collect_candidates=collect_candidates)
    token = _capture.set(capture)
    try:
        yield capture
    finally:
        _capture.reset(token)


def candidate_tool_capture():
    capture = _capture.get()
    return capture if capture is not None and capture.collect_candidates else None


def observe_candidate_search(capture, result):
    """Capture one completed, date-scoped ES tool result before the Data Agent sees it."""
    if capture is None:
        return
    with capture.search_lock:
        if capture.search is not None:
            capture.search = ("unverified_scope", None, None)
            return
        meta = result.get("query_meta") if isinstance(result, dict) else None
        if not isinstance(meta, dict) or result.get("error"):
            capture.search = ("unverified_scope", None, None)
            return
        if meta.get("result_incomplete") or result.get("result_incomplete"):
            capture.search = ("incomplete_search", None, None)
            return
        status, rows = project_candidates(result.get("evidence_snippets"))
        capture.search = (status, rows, [meta.get("date_from"), meta.get("date_to")])


def observe_candidate_selection(payload, *, incomplete, settings):
    capture = candidate_tool_capture()
    if capture is None:
        return
    with capture.search_lock:
        status, rows, dates = capture.search or ("unverified_scope", None, None)
        capture.search = ("unverified_scope", None, None)
    if incomplete:
        status = "incomplete_search"
    elif status == "available":
        time_range = payload.get("time_range") or {}
        actual = ([time_range.get("date_from"), time_range.get("date_to")]
                  if isinstance(time_range, dict) else None)
        status, projected = project_candidates(payload.get("evidence_snippets"))
        if status == "available" and (dates != actual or rows != projected):
            status = "unverified_scope"
        if status == "available" and settings is None:
            status = "unsupported_selection"
    capture.candidate = {"status": status}
    if status == "available":
        capture.candidate.update(version=CANDIDATE_VERSION, rows=rows, settings=settings)


def _valid_wire_options(options):
    if options == {}:
        return True
    if type(options) is not dict or set(options) != {"num_ctx", "num_predict"}:
        return False
    context, output = options["num_ctx"], options["num_predict"]
    return (type(context) is int and type(output) is int and 0 < output <= 8192
            and output + 1024 < context <= 262144)


def provider_binding(url: str) -> str:
    return sha256(url.encode("utf-8")).hexdigest()


def observe_report_wire(*, url, messages, model, options, timeout):
    capture = _capture.get()
    if capture is None:
        return
    capture.wire = None
    if (type(model) is str and 0 < len(model) <= 128
            and type(timeout) in (int, float) and math.isfinite(timeout) and timeout > 0
            and _valid_wire_options(options) and len(messages) == 2
            and [message["role"] for message in messages] == ["system", "user"]):
        capture.wire = {
            "system": messages[0]["content"], "user": messages[1]["content"],
            "model": model, "timeout": timeout, "options": dict(options),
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
    if capture.candidate is not None:
        data["candidate"] = capture.candidate
    try:
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        if len(raw) > MAX_SNAPSHOT_BYTES and "candidate" in data:
            data["candidate"] = {"status": "snapshot_limit"}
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
        if not _valid_wire_options(wire["options"]) or not isinstance(wire["system"], str):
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
    except (ValueError, KeyError, TypeError, RecursionError, AttributeError):
        return None
