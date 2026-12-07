"""Private bounded ordinary Evidence archive codec, not an authorization grant.

No external inputs, no Worker use. Callers must independently authorize the
current principal and source/model egress before any later use.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re

from agent.es.ordinary_scope_receipt import _canonical_row

MAX_ARCHIVE_BYTES = 512 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
MAX_CONTENT_BYTES = 131072
MAX_ROWS = 256
_HEX = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True, repr=False)
class HandoffArchive:
    raw: bytes
    digest: str


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def encode_candidate(candidate):
    # Import only on trusted invocation; the dispatch module imports the store.
    from api.services.sraf_chat_deep_dispatch import OrdinaryHandoffCandidate
    if type(candidate) is not OrdinaryHandoffCandidate:
        raise ValueError("handoff_candidate_unverified")
    def ids(rows):
        return [w.row_digest for w in rows]
    raw = _json({
        "schema": 1, "owner": candidate.owner_id, "binding": candidate.account_binding,
        "key": candidate.turn_key, "session": candidate.session_id,
        "turn": candidate.request_id, "initial": candidate.initial_snapshot_digest,
        "question": candidate.content.question_digest,
        "intent": sha256(_json(candidate.intent.options())).hexdigest(),
        "rows": [{"index": x.witness.index, "id": x.witness.document_id,
                  "block": x.witness.block_index, "digest": x.witness.row_digest,
                  "row": json.loads(x.canonical_row)} for x in candidate.content.rows],
        "tool": ids(candidate.evidence.tool_selected),
        "incoming": ids(candidate.evidence.report_incoming),
        "picked": ids(candidate.prompt.picked),
        "compressed": ids(candidate.prompt.compressed),
        "removed": ids(candidate.prompt.review_removed),
        "final": [{"digest": x.source.row_digest, "ref": x.ref_no,
                   "row_digest": x.prompt_row_digest, "note": x.note_status}
                  for x in candidate.prompt.final],
        "prompt": candidate.prompt.prompt_digest,
    })
    if len(raw) > MAX_ARCHIVE_BYTES:
        raise ValueError("handoff_archive_limit")
    return HandoffArchive(raw, sha256(raw).hexdigest())


def validate_archive(archive, *, owner, binding, key, prompt, options, ref):
    """Verify exact job and initial ref plus canonical bounded row lineage.

    Unkeyed digests detect mismatch/corruption, not a malicious DB writer.
    Returns bool only; no public evidence access.
    """
    try:
        if (type(archive) is not HandoffArchive or type(archive.raw) is not bytes
                or not 0 < len(archive.raw) <= MAX_ARCHIVE_BYTES
                or archive.digest != sha256(archive.raw).hexdigest()):
            return False
        data = json.loads(archive.raw)
        if (type(data) is not dict or set(data) != {
                "schema", "owner", "binding", "key", "session", "turn", "initial",
                "question", "intent", "rows", "tool", "incoming", "picked",
                "compressed", "removed", "final", "prompt"}
                or type(data["schema"]) is not int or data["schema"] != 1
                or (data["owner"], data["binding"], data["key"], data["session"],
                    data["turn"], data["initial"]) !=
                   (owner, binding, key, ref.session_id, ref.turn_id, ref.snapshot_sha256)
                or data["question"] != sha256(prompt.encode("utf-8")).hexdigest()
                or data["intent"] != sha256(_json(options)).hexdigest()
                or not _HEX.fullmatch(data["prompt"]) or _json(data) != archive.raw):
            return False
        indexes = options["sraf_adaptive_intent_v1"]["constraints"]["allowed_indexes"]
        rows = data["rows"]
        if type(rows) is not list or not 0 < len(rows) <= MAX_ROWS:
            return False
        seen = set()
        total = 0
        for item in rows:
            if (type(item) is not dict or set(item) != {"index", "id", "block", "digest", "row"}
                    or item["index"] not in indexes or type(item["id"]) is not str
                    or not 0 < len(item["id"].encode("utf-8")) <= 512
                    or any(ord(ch) < 32 or ord(ch) == 127 for ch in item["id"])
                    or (item["block"] is not None and
                        (type(item["block"]) is not int or item["block"] < 0))
                    or item["digest"] in seen):
                return False
            raw = _canonical_row(item["row"])
            total += len(raw)
            if (total > MAX_CONTENT_BYTES or _json(item["row"]) != raw
                    or sha256(raw).hexdigest() != item["digest"]):
                return False
            seen.add(item["digest"])
        previous = seen
        for stage in ("tool", "incoming", "picked", "compressed"):
            rows = data[stage]
            if (type(rows) is not list or len(rows) > MAX_ROWS
                    or len(set(rows)) != len(rows) or not set(rows).issubset(previous)):
                return False
            previous = set(rows)
        removed = data["removed"]
        final = data["final"]
        if (type(removed) is not list or len(removed) > MAX_ROWS
                or len(set(removed)) != len(removed)
                or type(final) is not list or not 0 < len(final) <= MAX_ROWS):
            return False
        final_ids, refs = set(), set()
        for row in final:
            if (type(row) is not dict or set(row) != {"digest", "ref", "row_digest", "note"}
                    or type(row["ref"]) is not int or not 1 <= row["ref"] <= MAX_ROWS
                    or row["ref"] in refs or row["digest"] in final_ids
                    or not _HEX.fullmatch(row["row_digest"])
                    or row["note"] not in ("full", "truncated", "empty")):
                return False
            refs.add(row["ref"])
            final_ids.add(row["digest"])
        return not final_ids.intersection(removed) and final_ids.union(removed) == previous
    except Exception:
        return False
