"""Bounded candidate projection for ordinary, owner-scoped Report Jobs."""
import json
from dataclasses import dataclass

from shared.citations.citation_id import pick_doc_id

MAX_CANDIDATE_ROWS = 5000
MAX_CANDIDATE_BYTES = 2 * 1024 * 1024
MAX_COMPARISON_EVIDENCE = 500
CANDIDATE_MODE = "same_candidates"
FIXED_MODE = "fixed_input"
CANDIDATE_VERSION = 1
CANDIDATE_UNAVAILABLE = frozenset({
    "missing", "incomplete_search", "snapshot_limit", "unverified_scope", "unsupported_selection",
})

_FIELDS = (
    "uuid", "source_id", "doc_id", "id", "paragraph_id", "subject", "text",
    "article_title", "article_date_iso", "date_iso", "structured_time_context",
    "weak_evidence", "match_scope", "group_hits",
)
_TIME_FIELDS = ("time_iso", "time_precision", "date_start", "date_end", "source")


def project_candidates(rows):
    """Return every row in order, or a reason the complete set cannot be used."""
    if not isinstance(rows, list) or not rows:
        return "unverified_scope", None
    if len(rows) > MAX_CANDIDATE_ROWS:
        return "snapshot_limit", None
    projected = []
    remaining = MAX_CANDIDATE_BYTES
    for row in rows:
        if not isinstance(row, dict):
            return "unverified_scope", None
        item = {key: row[key] for key in _FIELDS if key in row}
        if any(type(value) not in (str, int, bool, type(None)) for value in item.values()):
            return "unverified_scope", None
        if not pick_doc_id(item) or not isinstance(item.get("text"), str) or not item["text"].strip():
            return "unverified_scope", None
        if any(isinstance(value, str) and len(value) > remaining for value in item.values()):
            return "snapshot_limit", None
        for key in ("event_time_candidates", "matched_event_time_candidates"):
            if key not in row:
                continue
            points = row[key]
            if not isinstance(points, list) or len(points) > 128:
                return "unverified_scope", None
            if any(not isinstance(point, dict) or any(
                type(point.get(field)) is not str or len(point[field]) > 128
                for field in _TIME_FIELDS
            ) for point in points):
                return "unverified_scope", None
            item[key] = [{field: point[field] for field in _TIME_FIELDS} for point in points]
        try:
            remaining -= len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode()) + 1
        except UnicodeEncodeError:
            return "unverified_scope", None
        if remaining < 0:
            return "snapshot_limit", None
        projected.append(item)
    return "available", projected


def candidate_snapshot_status(snapshot):
    if snapshot is None:
        return "missing"
    candidate = snapshot.get("candidate")
    if not isinstance(candidate, dict):
        return "missing"
    status = candidate.get("status")
    if status in CANDIDATE_UNAVAILABLE:
        return status
    rows = candidate.get("rows")
    if (status != "available" or candidate.get("version") != CANDIDATE_VERSION
            or not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CANDIDATE_ROWS
            or len(rows) != snapshot["result"]["evidence_usage"].get("incoming")
            or not isinstance(candidate.get("settings"), dict)):
        return "missing"
    return "available"


class CandidateModelCapacityError(ValueError):
    """Cannot establish a bounded candidate-model submission."""


@dataclass(frozen=True)
class CandidateModelBudget:
    context: int
    output: int
    overhead: int

    def prompt_bytes(self, system_prompt):
        return self.context - self.output - self.overhead - len(system_prompt.encode())

    def options(self):
        return {"num_ctx": self.context, "num_predict": self.output}
