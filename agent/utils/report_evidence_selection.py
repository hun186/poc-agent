"""Opt-in, deterministic, source-diverse Report Evidence selection (#397 P1-d).

Select only from already verified Evidence snippets; never widen date scope,
re-evaluate topic matching, rewrite Event/Timeline dates or fetch more documents.
Default report behavior is unchanged unless the caller explicitly opts in.
"""
from __future__ import annotations

import json
from typing import Any

from config.report_evidence import DEEP_REPORT_PROMPT_CHARS
from shared.citations.citation_id import pick_doc_id


class DeepReportCapacityError(ValueError):
    """No verified evidence fits the report generation budget."""


def fit_deep_report_rows(payload: dict, prompt_bytes: int, *, note_budget: int) -> list[dict]:
    """Fit whole projected rows in exact compact JSON with stable reference IDs."""
    if type(prompt_bytes) is not int or prompt_bytes <= 0:
        raise DeepReportCapacityError("deep_report_no_evidence_fits")

    def encode(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    envelope = encode({**payload, "ev": []})
    bytes_left = prompt_bytes - len(envelope.encode("utf-8"))
    chars_left = DEEP_REPORT_PROMPT_CHARS - len(envelope)
    selected = []
    for row in payload["ev"]:
        note = row.get("note")
        if not isinstance(note, str) or not note.strip(" …\t\r\n"):
            continue
        note_cost = len(note)
        if note_budget > 0:
            note_cost = min(note_cost, note_budget)
            if note_cost < len(note):
                if not note[:note_cost].strip(" …\t\r\n"):
                    continue
                row = {**row, "note": note[:note_cost] + "…"}
        encoded = encode(row)
        separator = int(bool(selected))
        row_bytes = len(encoded.encode("utf-8")) + separator
        row_chars = len(encoded) + separator
        if row_bytes <= bytes_left and row_chars <= chars_left:
            selected.append(row)
            bytes_left -= row_bytes
            chars_left -= row_chars
            if note_budget > 0:
                note_budget -= note_cost
                if note_budget == 0:
                    break
    if not selected:
        raise DeepReportCapacityError("deep_report_no_evidence_fits")
    return selected


def select_source_diverse_evidence(
    snippets: list[dict[str, Any]], limit: int,
) -> list[dict[str, Any]]:
    """Strong-first, round-robin over source documents, stable within each source.

    Preserve the legacy strong-before-weak ordering. Within each strength class,
    take one snippet per distinct document before a second from any document.
    Unidentified snippets are separate groups rather than an invented shared
    source. This is a *count* bound, not a token budget or an assertion of date
    or topic coverage. The caller must supply already date-checked Evidence.
    """
    if limit <= 0 or not snippets:
        return []

    selected: list[dict[str, Any]] = []
    for weak in (False, True):
        groups: dict[tuple[str, str | int], list[dict[str, Any]]] = {}
        for index, snippet in enumerate(snippets):
            if bool(snippet.get("weak_evidence")) != weak:
                continue
            doc_id = pick_doc_id(snippet)
            key: tuple[str, str | int] = (
                ("doc", doc_id) if doc_id else ("missing", index)
            )
            groups.setdefault(key, []).append(snippet)
        if not groups:
            continue

        grouped = list(groups.values())
        depth = 0
        while len(selected) < limit:
            added = False
            for source_snippets in grouped:
                if depth >= len(source_snippets):
                    continue
                selected.append(source_snippets[depth])
                added = True
                if len(selected) == limit:
                    return selected
            if not added:
                break
            depth += 1

    return selected


def select_strong_first_evidence(
    snippets: list[dict[str, Any]], limit: int,
) -> list[dict[str, Any]]:
    """Legacy report count cap, stable strong before weak.

    Keep this exact implementation shared with offline replay. No token
    budget or source-diversity guarantee. Do not mutate the input rows.
    """
    strong = [e for e in snippets if not e.get("weak_evidence")]
    weak = [e for e in snippets if e.get("weak_evidence")]
    picked = strong[:limit]
    if len(picked) < limit:
        picked += weak[:limit - len(picked)]
    return picked
