"""Local projection of existing SRAF report-result citations for A9.

This is a selected-citation comparison, not a capture of exact LLM prompt
bytes, a proof of ES snapshot identity, or an assertion of report factuality.
"""
from __future__ import annotations

import hashlib
import json

from .arc_semantic_eval import MAX_CASES, MAX_CASE_ROWS

_TIME_KEYS = ("time_iso", "time_precision", "date_start", "date_end", "source")
_PRECISIONS = {"year", "month", "day", "hour", "minute", "second", "multiple", "unknown"}
_CASE_KEYS = {"facet_count", "min_evidence", "min_sources", "baseline", "candidate", "resources"}


def _text(value, limit):
    return type(value) is str and 0 < len(value) <= limit and bool(value.strip())


def project_report_citations(report):
    """Return exact ordered citation keys or None for unsupported/incomplete input.

    A source identity is the returned document ID, not an ES hit ordinal.
    Reference numbers may have gaps after semantic review. Actual list order
    must be strictly increasing. Never use rank as evidence identity.
    """
    if (type(report) is not dict or not _text(report.get("question"), 6000)
            or report.get("result_incomplete", False) is not False):
        return None
    usage, citations = report.get("evidence_usage"), report.get("citations")
    if (type(usage) is not dict or usage.get("schema") != "sraf_report_evidence_usage_v1"
            or usage.get("llm_skipped_incomplete") is not False
            or type(citations) is not list or len(citations) > MAX_CASE_ROWS
            or type(usage.get("llm_input")) is not int
            or usage["llm_input"] != len(citations)):
        return None
    if not citations:
        if usage.get("llm_skipped_no_evidence") is not True or usage.get("incoming") != 0:
            return None
    elif usage.get("llm_skipped_no_evidence", False) is not False:
        return None
    projected = []
    seen = set()
    previous = 0
    for row in citations:
        if type(row) is not dict:
            return None
        source, text, ref = row.get("source_id"), row.get("text"), row.get("ref_no")
        date, precision = row.get("date_iso"), row.get("date_precision")
        times = row.get("event_time_candidates", [])
        if (not _text(source, 256) or source != row.get("uuid")
                or any(ord(c) < 32 for c in source)
                or not _text(text, 131072)
                or type(ref) is not int or not previous < ref <= MAX_CASE_ROWS
                or row.get("snippet_index") != ref
                or (date is not None and not _text(date, 64))
                or (precision is not None and (type(precision) is not str or precision not in _PRECISIONS))
                or type(times) is not list or len(times) > 256):
            return None
        previous = ref
        normalized = set()
        for point in times:
            if (type(point) is not dict or set(point) != set(_TIME_KEYS)
                    or not all(_text(point[k], 128) for k in _TIME_KEYS[:-1])
                    or (point["source"] is not None and not _text(point["source"], 128))):
                return None
            normalized.add(tuple(point[k] or "" for k in _TIME_KEYS))
        # Keep exact text and time provenance; different claims from the same
        # document must not collapse. Canonicalize only time-list order.
        canonical = json.dumps([text, date, precision, sorted(normalized)],
                               ensure_ascii=True, separators=(",", ":"))
        evidence = hashlib.sha256(canonical.encode("ascii")).hexdigest()
        key = (source, evidence)
        if key in seen:
            return None
        seen.add(key)
        projected.append({"source_key": source, "evidence_key": evidence})
    return projected


def project_report_fixture(fixture):
    """Adapt paired saved reports to the existing annotation input contract."""
    if (type(fixture) is not dict or set(fixture) != {"policy", "cases"}
            or type(fixture["cases"]) is not list
            or not 1 <= len(fixture["cases"]) <= MAX_CASES):
        return None
    cases = []
    for case in fixture["cases"]:
        if type(case) is not dict or set(case) != _CASE_KEYS:
            return None
        baseline = project_report_citations(case["baseline"])
        candidate = project_report_citations(case["candidate"])
        if (baseline is None or candidate is None
                or case["baseline"]["question"] != case["candidate"]["question"]):
            return None
        cases.append({**case, "baseline": baseline, "candidate": candidate})
    return {"policy": fixture["policy"], "cases": cases}
