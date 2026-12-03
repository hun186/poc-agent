"""Local adapter for already-authorized, saved nonstream Chat JSON responses.

No HTTP, session-store reads, credentials, or automatic report execution.
Outer OpenAI-compatible usage is a placeholder, never measured resources.
"""
from __future__ import annotations

import json
import re

from .arc_relax_annotation_cli import _load
from .arc_report_citation_projection import project_report_citations
from .arc_semantic_eval import MAX_CASES, MAX_TOTAL_ROWS
from .arc_semantic_review import _unique_pairs

_CASE_KEYS = {"facet_count", "min_evidence", "min_sources", "baseline", "candidate", "resources"}


def _bounded_text(value, limit):
    return type(value) is str and 0 < len(value) <= limit and bool(value.strip())


def extract_chat_report(response, *, _include_report=False):
    """Extract inner format=json SRA_REPORT, not lossy outer context citations."""
    if (type(response) is not dict or response.get("object") != "chat.completion"
            or not _bounded_text(response.get("model"), 128)
            or type(response.get("choices")) is not list or len(response["choices"]) != 1):
        return None
    choice = response["choices"][0]
    if (type(choice) is not dict or type(choice.get("index")) is not int
            or choice["index"] != 0 or choice.get("finish_reason") != "stop"
            or type(choice.get("message")) is not dict):
        return None
    message = choice["message"]
    content = message.get("content")
    if message.get("role") != "assistant" or not _bounded_text(content, 2 * 1024 * 1024):
        return None
    try:
        report = json.loads(content, object_pairs_hook=_unique_pairs)
    except (ValueError, TypeError, RecursionError):
        return None
    if type(report) is not dict or report.get("mode") != "SRA_REPORT":
        return None
    meta = report.get("query_meta")
    if (type(meta) is not dict or not _bounded_text(meta.get("user_question"), 6000)
            or not _bounded_text(meta.get("query_for_agent"), 6000)):
        return None
    rows = project_report_citations(report)
    if rows is None:
        return None
    result = {
        "model": response["model"], "user_question": meta["user_question"],
        "query_for_agent": meta["query_for_agent"], "question": report["question"],
        "rows": rows,
    }
    if _include_report:
        # Private review adapter needs actual citation text/time, but not
        # report prose, signed URLs, outer context or unrelated metadata.
        result["report"] = {"question": report["question"],
            "evidence_usage": {k: v for k, v in report["evidence_usage"].items()
                               if k in ("schema", "llm_skipped_incomplete",
                                        "llm_skipped_no_evidence", "incoming", "llm_input")},
            "citations": [{k: v for k, v in row.items()
                           if k in ("source_id", "uuid", "ref_no", "snippet_index",
                                    "text", "date_iso", "date_precision", "event_time_candidates")}
                          for row in report["citations"]]}
    return result


def _filename(value):
    # Only explicit filenames alongside the manifest; no directory traversal,
    # URL, glob, session store lookup or implicit discovery.
    return (type(value) is str and value not in (".", "..")
            and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", value) is not None)


def project_chat_manifest(manifest, directory, *, load=_load):
    """Build A9 paired keys from separate saved responses with one manifest.

    Files and manifest are operator-owned local inputs. Response labels and
    query equality are necessary checks, not authorization/snapshot proof.
    Preserve explicit measured resources including nulls; never use outer usage.
    """
    if (type(manifest) is not dict or set(manifest) != {"policy", "cases"}
            or type(manifest["cases"]) is not list
            or not 1 <= len(manifest["cases"]) <= MAX_CASES):
        return None
    cases = []
    total = 0
    for case in manifest["cases"]:
        if (type(case) is not dict or set(case) != _CASE_KEYS
                or not _filename(case["baseline"]) or not _filename(case["candidate"])
                or case["baseline"] == case["candidate"]):
            return None
        arms = []
        for arm in ("baseline", "candidate"):
            path = directory / case[arm]
            if path.is_symlink():
                return None
            projected = extract_chat_report(load(path))
            if projected is None:
                return None
            arms.append(projected)
        baseline, candidate = arms
        if any(baseline[k] != candidate[k] for k in
               ("model", "user_question", "query_for_agent", "question")):
            return None
        total += len(baseline["rows"]) + len(candidate["rows"])
        if total > 2 * MAX_TOTAL_ROWS:
            return None
        cases.append({**case, "baseline": baseline["rows"], "candidate": candidate["rows"]})
    return {"policy": manifest["policy"], "cases": cases}
