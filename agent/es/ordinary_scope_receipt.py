"""Private request-local observation of the ordinary report's real ES scope.

A receipt describes the one supported search branch, not semantic coverage,
authorization, actual index alias membership, evidence completeness or report
quality. Never put the receipt in output, trace, logs or a durable job.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import json
import re
from threading import Lock

from agent.utils.report_evidence_review import (
    JOINT_SYSTEM_PROMPT, JointReviewObservation, JointReviewPilot, _compact, _hash_text,
)


_INDEX = re.compile(r"[a-z0-9][a-z0-9_.-]{0,127}\Z")
_MAX_TRANSPORTS = 32
_MAX_OBSERVED_SOURCES = 128
_MAX_OBSERVED_ROWS = 512
_MAX_EVIDENCE_ROWS = 256
_MAX_EVIDENCE_BYTES = 131072
_PRIVATE_KEYS = frozenset(("__sraf_source_hit_ordinal", "__sraf_block_index"))


@dataclass(frozen=True, repr=False)
class OrdinaryScopeReceipt:
    indexes: tuple[str, ...]
    date_from: str | None
    date_to: str | None
    core_terms: tuple[str, ...]


@dataclass(frozen=True, repr=False)
class OrdinarySourceObservation:
    """Observed concrete ES hit identities only, not evidence or an access grant.

    A complete observation of returned pages is not proof of exhaustive search.
    Consumers must independently bind the turn, verify current authorization and
    revalidate evidence before reuse. Never serialize this in ordinary output.
    """
    sources: tuple[tuple[str, str], ...]
    observed_rows: int
    observed_transports: int


@dataclass(frozen=True, repr=False)
class OrdinaryEvidenceWitness:
    index: str
    document_id: str
    block_index: int | None
    row_digest: str


@dataclass(frozen=True, repr=False)
class OrdinaryEvidenceObservation:
    builder: tuple[OrdinaryEvidenceWitness, ...]
    tool_selected: tuple[OrdinaryEvidenceWitness, ...]
    report_incoming: tuple[OrdinaryEvidenceWitness, ...]


@dataclass(frozen=True, repr=False)
class OrdinaryPromptRowWitness:
    source: OrdinaryEvidenceWitness
    ref_no: int
    prompt_row_digest: str
    note_status: str  # full / truncated / empty


@dataclass(frozen=True, repr=False)
class OrdinaryPromptObservation:
    picked: tuple[OrdinaryEvidenceWitness, ...]
    compressed: tuple[OrdinaryEvidenceWitness, ...]
    final: tuple[OrdinaryPromptRowWitness, ...]
    review_removed: tuple[OrdinaryEvidenceWitness, ...]
    prompt_digest: str


@dataclass(frozen=True, repr=False)
class OrdinaryJointReviewObservation:
    """Exact initial-prompt subset advisory; never a deep semantic grant."""
    session_id: str
    request_id: str
    question_digest: str
    turn_key: str
    prompt_digest: str
    review: JointReviewObservation
    final_matches: tuple[tuple[OrdinaryPromptRowWitness, tuple[int, ...]], ...]

    def safe_audit(self):
        return {"rows": len(self.final_matches),
                "full_notes": sum(w.note_status == "full" for w, _ in self.final_matches),
                "targets": len(self.review.targets),
                "positive_matches": sum(len(ids) for _, ids in self.final_matches),
                "coverage_sufficient": False, "request_wide_attested": False}


@dataclass(frozen=True, repr=False)
class OrdinaryContentRow:
    witness: OrdinaryEvidenceWitness
    canonical_row: bytes


@dataclass(frozen=True, repr=False)
class OrdinaryContentObservation:
    session_id: str
    request_id: str
    question_digest: str
    turn_key: str
    rows: tuple[OrdinaryContentRow, ...]


def _canonical_row(row):
    if type(row) is not dict or len(row) > 32:
        raise ValueError
    # Bound the walk before JSON serialization; caller controls retention.
    budget = _MAX_EVIDENCE_BYTES
    nodes = 0

    def check(value, depth):
        nonlocal budget, nodes
        nodes += 1
        if depth > 8 or nodes > 4096:
            raise ValueError
        if type(value) is str:
            if len(value) > budget:
                raise ValueError
            budget -= len(value.encode("utf-8"))
        elif type(value) in (list, dict):
            if len(value) > 512:
                raise ValueError
            if type(value) is dict:
                for k, v in value.items():
                    if type(k) is not str:
                        raise ValueError
                    check(k, depth + 1)
                    check(v, depth + 1)
            else:
                for item in value:
                    check(item, depth + 1)
        elif value is not None and type(value) not in (int, float, bool):
            raise ValueError
        if budget < 0:
            raise ValueError

    public = {k: v for k, v in row.items() if k not in _PRIVATE_KEYS}
    check(public, 0)
    encoded = json.dumps(public, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(encoded) > _MAX_EVIDENCE_BYTES:
        raise ValueError
    return encoded


def _row_digest(row):
    encoded = _canonical_row(row)
    return sha256(encoded).hexdigest(), len(encoded)


def _indexes(value):
    if type(value) is not str:
        raise ValueError
    items = tuple(value.split(","))
    if (not 1 <= len(items) <= 8 or len(set(items)) != len(items)
            or any(not _INDEX.fullmatch(x) or ".." in x for x in items)):
        raise ValueError
    return items


def _date_pair(first, last):
    if first is None and last is None:
        return
    if type(first) is not str or type(last) is not str:
        raise ValueError
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    if start.isoformat() != first or end.isoformat() != last or start > end:
        raise ValueError


def _query_hash(body):
    query = body.get("query")
    if type(query) is not dict:
        raise ValueError
    return sha256(json.dumps(query, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode()).digest()


class OrdinaryScopeCapture:
    """Bounded, one-use collector shared only across this turn's tool threads."""
    def __init__(self, *, content_context=None, _joint_pilot=None):
        self._lock = Lock()
        self._content_context = None
        self._builder_content = None
        self._content_observation = None
        self._joint_pilot = _joint_pilot if type(_joint_pilot) is JointReviewPilot else None
        self._joint_pending = None
        self._joint_observation = None
        self._joint_requested = False
        try:
            if (type(content_context) is tuple and len(content_context) == 4
                    and all(type(v) is str and 0 < len(v) <= 8192 for v in content_context)):
                session, request, question, turn_key = content_context
                self._content_context = (session, request, sha256(question.encode("utf-8")).hexdigest(), turn_key)
        except (ValueError, UnicodeError):
            pass
        self._started = self._finished = self._transports = 0
        self._invalid = self._sealed = False
        self._scope = None
        self._digest = None
        self._source_invalid = False
        self._source_rows = 0
        self._sources = {}
        self._source_observation = None
        self._transport_hits = {}
        self._builder_witnesses = None
        self._tool_witnesses = None
        self._evidence_observation = None
        self._prompt_picked = None
        self._prompt_compressed = {}
        self._prompt_compact_bytes = 0
        self._prompt_packed = None
        self._prompt_invalid = False
        self._prompt_observation = None

    def invalidate(self):
        with self._lock:
            self._invalid = True

    def begin_tool(self, name, *, acceptance):
        with self._lock:
            self._started += 1
            if self._sealed or self._started != 1 or name != "ESSearchNews.forward" or acceptance:
                self._invalid = True

    def end_tool(self, *, success):
        with self._lock:
            self._finished += 1
            if not success or self._sealed or self._finished != 1:
                self._invalid = True

    def declare_search(self, *, index, date_from, date_to, core_terms, body,
                       manual, must_high_value, must_selected, raw_query):
        with self._lock:
            try:
                if (self._sealed or self._invalid or self._started != 1
                        or self._scope is not None or manual is not False
                        or not (must_high_value is False or must_high_value is None)
                        or not (must_selected is False or must_selected is None)
                        or type(raw_query) is not str):
                    raise ValueError
                # The ordinary query builder infers years from query text if
                # no explicit date is supplied. Do not infer/guess that scope.
                if date_from is None and date_to is None and re.search(r"(?:19|20)\d{2}", raw_query):
                    raise ValueError
                _date_pair(date_from, date_to)
                if type(core_terms) not in (list, tuple):
                    raise ValueError
                terms = tuple(core_terms)
                if (not 1 <= len(terms) <= 8 or any(type(x) is not str or
                        not 1 <= len(x) <= 100 or x != x.strip() for x in terms)
                        or len({x.casefold() for x in terms}) != len(terms)):
                    raise ValueError
                self._scope = OrdinaryScopeReceipt(_indexes(index), date_from, date_to, terms)
                self._digest = _query_hash(body)
            except Exception:
                self._invalid = True

    def observe_transport(self, *, index, body, real_client, response):
        with self._lock:
            try:
                self._transports += 1
                if (self._sealed or self._invalid or self._scope is None
                        or self._transports > _MAX_TRANSPORTS or real_client is not True
                        or _indexes(index) != self._scope.indexes
                        or _query_hash(body) != self._digest
                        or type(response) is not dict or type(response.get("hits")) is not dict
                        or type(response["hits"].get("hits")) is not list):
                    raise ValueError
            except Exception:
                self._invalid = True
                return
            # Source observation is deliberately independent of scope validity:
            # missing provenance must not change existing ordinary admission.
            if self._source_invalid:
                return
            try:
                hits = response["hits"]["hits"]
                shards = response.get("_shards")
                if (response.get("timed_out") is not False
                        or type(shards) is not dict
                        or type(shards.get("failed")) is not int
                        or shards["failed"] != 0
                        or response.get("terminated_early", False) is not False
                        or self._source_rows + len(hits) > _MAX_OBSERVED_ROWS):
                    raise ValueError
                for hit in hits:
                    if type(hit) is not dict:
                        raise ValueError
                    concrete, doc_id = hit.get("_index"), hit.get("_id")
                    if (type(concrete) is not str or concrete not in self._scope.indexes
                            or type(doc_id) is not str or not 1 <= len(doc_id) <= 512
                            or len(doc_id.encode("utf-8")) > 512
                            or any(ord(ch) < 32 or ord(ch) == 127 for ch in doc_id)):
                        raise ValueError
                    key = (concrete, doc_id)
                    self._transport_hits[id(hit)] = (hit, key)
                    if key not in self._sources:
                        if len(self._sources) >= _MAX_OBSERVED_SOURCES:
                            raise ValueError
                        self._sources[key] = None
                self._source_rows += len(hits)
            except Exception:
                self._source_invalid = True
                self._sources.clear()
                self._transport_hits.clear()

    def observe_builder(self, es_hits, evidence_rows):
        """Witness the latest actual builder output before tool/Agent mutation."""
        with self._lock:
            self._builder_witnesses = None
            self._builder_content = None
            try:
                if (self._sealed or self._invalid or self._source_invalid
                        or self._started != 1 or self._finished != 0
                        or type(es_hits) is not list or len(es_hits) > _MAX_OBSERVED_ROWS
                        or type(evidence_rows) is not list
                        or len(evidence_rows) > _MAX_EVIDENCE_ROWS):
                    return
                result = {}
                content = []
                total = 0
                for row in evidence_rows:
                    ordinal = row.get("__sraf_source_hit_ordinal")
                    block = row.get("__sraf_block_index")
                    if (type(ordinal) is not int or not 0 <= ordinal < len(es_hits)
                            or (block is not None and (type(block) is not int or block < 0))):
                        raise ValueError
                    hit = es_hits[ordinal]
                    seen = self._transport_hits.get(id(hit))
                    if (seen is None or seen[0] is not hit
                            or seen[1] != (hit.get("_index"), hit.get("_id"))):
                        raise ValueError
                    raw = _canonical_row(row)
                    digest, size = sha256(raw).hexdigest(), len(raw)
                    total += size
                    if total > _MAX_EVIDENCE_BYTES or digest in result:
                        # Identical rows are ambiguous even when UUIDs match.
                        raise ValueError
                    result[digest] = OrdinaryEvidenceWitness(*seen[1], block, digest)
                    if self._content_context is not None:
                        content.append(OrdinaryContentRow(result[digest], raw))
                self._builder_witnesses = result
                self._builder_content = tuple(content) if self._content_context is not None else None
            except Exception:
                self._builder_witnesses = None
                self._builder_content = None

    def observe_tool_evidence(self, rows):
        """Match the final selected tool rows to exact latest builder witnesses."""
        with self._lock:
            self._tool_witnesses = None
            try:
                if (self._sealed or self._invalid or self._source_invalid
                        or self._started != 1 or self._finished != 0
                        or self._builder_witnesses is None
                        or type(rows) is not list or len(rows) > _MAX_EVIDENCE_ROWS):
                    return
                result = {}
                total = 0
                for row in rows:
                    digest, size = _row_digest(row)
                    total += size
                    if (total > _MAX_EVIDENCE_BYTES or digest in result
                            or digest not in self._builder_witnesses):
                        raise ValueError
                    result[digest] = self._builder_witnesses[digest]
                self._tool_witnesses = result
            except Exception:
                self._tool_witnesses = None

    def observe_report_evidence(self, rows):
        """Reconcile Data Agent output without trusting model-authored IDs."""
        with self._lock:
            self._evidence_observation = None
            try:
                if (self._sealed or self._invalid or self._source_invalid
                        or self._finished != 1 or self._tool_witnesses is None
                        or type(rows) is not list or len(rows) > _MAX_EVIDENCE_ROWS):
                    return
                result = []
                seen = set()
                total = 0
                for row in rows:
                    digest, size = _row_digest(row)
                    total += size
                    if (total > _MAX_EVIDENCE_BYTES or digest in seen
                            or digest not in self._tool_witnesses):
                        raise ValueError
                    seen.add(digest)
                    result.append(self._tool_witnesses[digest])
                self._evidence_observation = OrdinaryEvidenceObservation(
                    tuple(self._builder_witnesses.values()),
                    tuple(self._tool_witnesses.values()), tuple(result))
            except Exception:
                self._evidence_observation = None

    def observe_prompt_selection(self, rows):
        """Bind exact pre-compression rows, before ref_no is written back."""
        with self._lock:
            try:
                if (self._sealed or self._prompt_invalid or self._invalid
                        or self._source_invalid or self._evidence_observation is None
                        or self._prompt_picked is not None
                        or type(rows) is not list or len(rows) > _MAX_EVIDENCE_ROWS):
                    raise ValueError
                incoming = {w.row_digest: w for w in self._evidence_observation.report_incoming}
                selected = {}
                total = 0
                for row in rows:
                    digest, size = _row_digest(row)
                    total += size
                    if digest not in incoming or digest in selected or total > _MAX_EVIDENCE_BYTES:
                        raise ValueError
                    selected[digest] = incoming[digest]
                self._prompt_picked = selected
            except Exception:
                self._prompt_invalid = True

    def observe_compressed_row(self, source, compact):
        """Observe actual compression output while source is still unmodified."""
        with self._lock:
            if self._prompt_invalid:
                return
            try:
                if self._sealed or self._prompt_picked is None:
                    raise ValueError
                digest, _ = _row_digest(source)
                ref = compact.get("ref_no")
                note = source.get("text")
                if (digest not in self._prompt_picked or type(ref) is not int
                        or ref != len(self._prompt_compressed) + 1
                        or type(note) is not str or compact.get("note") != note
                        or any(v[0].row_digest == digest for v in self._prompt_compressed.values())):
                    raise ValueError
                # Immutable bounded snapshot; later packing must be an exact
                # projection except for the existing prefix truncations.
                _, size = _row_digest(compact)
                self._prompt_compact_bytes += size
                if self._prompt_compact_bytes > _MAX_EVIDENCE_BYTES:
                    raise ValueError
                snapshot = json.loads(json.dumps(compact, ensure_ascii=False, allow_nan=False))
                self._prompt_compressed[ref] = (self._prompt_picked[digest], snapshot)
            except Exception:
                self._prompt_invalid = True

    def observe_packed_prompt_rows(self, rows):
        """Validate field selection and note/title truncation before review."""
        with self._lock:
            try:
                if (self._sealed or self._prompt_invalid or self._prompt_picked is None
                        or self._prompt_packed is not None or type(rows) is not list
                        or len(rows) != len(self._prompt_compressed)):
                    raise ValueError
                packed = {}
                total = 0
                for row in rows:
                    ref = row.get("ref_no")
                    if type(ref) is not int or ref not in self._prompt_compressed or ref in packed:
                        raise ValueError
                    source, original = self._prompt_compressed[ref]
                    note = row.get("note")
                    original_note = original["note"]
                    if type(note) is not str:
                        raise ValueError
                    if note == original_note:
                        status = "full" if note.strip(" …\\t\\r\\n") else "empty"
                    elif note == "…":
                        status = "empty"
                    elif note.endswith("…") and original_note.startswith(note[:-1]):
                        status = "truncated" if note[:-1].strip() else "empty"
                    else:
                        raise ValueError
                    for key, value in row.items():
                        if key == "note":
                            continue
                        if key not in original:
                            raise ValueError
                        if json.dumps(value, sort_keys=True, allow_nan=False) != json.dumps(original[key], sort_keys=True, allow_nan=False):
                            if (key != "title" or type(value) is not str
                                    or type(original[key]) is not str
                                    or not value.endswith("…")
                                    or not original[key].startswith(value[:-1])):
                                raise ValueError
                    # Structured Event time cannot be dropped by field selection.
                    if original.get("tp") and any(k not in row for k in ("tp", "d", "times")
                                                  if original.get(k) is not None):
                        raise ValueError
                    digest, size = _row_digest(row)
                    total += size
                    if total > _MAX_EVIDENCE_BYTES:
                        raise ValueError
                    packed[ref] = OrdinaryPromptRowWitness(source, ref, digest, status)
                self._prompt_packed = packed
            except Exception:
                self._prompt_invalid = True

    def joint_review_pilot(self, question):
        """One explicit trusted pilot, only after real packed-row lineage."""
        with self._lock:
            if (self._joint_requested or self._joint_pilot is None
                    or self._sealed or self._invalid or self._source_invalid
                    or self._prompt_invalid or self._content_context is None
                    or self._prompt_packed is None or not self._prompt_packed
                    or type(question) is not str
                    or len(question) > 2000
                    or _hash_text(question) != self._content_context[2]):
                return None
            self._joint_requested = True
            return self._joint_pilot

    def observe_joint_review(self, observations, rows, *, status, model):
        """Validate exact allowed review projection against packed witnesses."""
        with self._lock:
            self._joint_pending = None
            try:
                if (self._sealed or self._invalid or self._source_invalid
                        or self._prompt_invalid or not self._joint_requested
                        or self._joint_pilot is None or self._content_context is None
                        or self._prompt_packed is None or status != "shadow"
                        or type(observations) is not list or len(observations) != 1
                        or type(rows) is not list or len(rows) != len(self._prompt_packed)):
                    return
                receipt = observations[0]
                if (type(receipt) is not JointReviewObservation
                        or receipt.question_digest != self._content_context[2]
                        or receipt.model != model or model != self._joint_pilot.model
                        or receipt.targets != self._joint_pilot.targets
                        or receipt.system_digest != _hash_text(JOINT_SYSTEM_PROMPT)
                        or type(receipt.batches) is not tuple or not 1 <= len(receipt.batches) <= 4
                        or any(type(d) is not str or not re.fullmatch("[0-9a-f]{64}", d)
                               for d in receipt.batches)
                        or type(receipt.rows) is not tuple or len(receipt.rows) != len(rows)):
                    return
                entries = {}
                total = 0
                for row, entry in zip(rows, receipt.rows):
                    ref, digest, matches = entry
                    if (type(ref) is not int or ref in entries
                            or row.get("ref_no") != ref or ref not in self._prompt_packed
                            or type(matches) is not tuple
                            or any(type(i) is not int or not 0 <= i < len(receipt.targets)
                                   for i in matches)
                            or tuple(sorted(set(matches))) != matches):
                        return
                    packed_digest, size = _row_digest(row)
                    total += size
                    witness = self._prompt_packed[ref]
                    projected = {k: row[k] for k in
                                 ("ref_no", "note", "title", "d", "tp", "times", "weak") if k in row}
                    if (total > _MAX_EVIDENCE_BYTES or packed_digest != witness.prompt_row_digest
                            or digest != _hash_text(_compact(projected))):
                        return
                    entries[ref] = (witness, matches)
                self._joint_pending = (receipt, entries)
            except (ValueError, TypeError, AttributeError, KeyError, OverflowError, RecursionError, UnicodeError):
                self._joint_pending = None

    def joint_review_observation(self):
        with self._lock:
            if (not self._sealed or self._invalid or self._source_invalid
                    or self._prompt_invalid or self._content_observation is None):
                return None
            return self._joint_observation

    def observe_final_prompt(self, prompt, *, review_applied):
        """Record exact report-call input after the call returns; not output quality."""
        with self._lock:
            self._prompt_observation = None
            self._joint_observation = None
            try:
                if (self._sealed or self._prompt_invalid or self._prompt_packed is None
                        or type(review_applied) is not bool or type(prompt) is not str
                        or len(prompt) > 524288):
                    return
                encoded = prompt.encode("utf-8")
                if len(encoded) > 524288:
                    return
                rows = json.loads(prompt)["ev"]
                if type(rows) is not list or len(rows) > _MAX_EVIDENCE_ROWS:
                    return
                seen = set()
                final = []
                for row in rows:
                    ref = row.get("ref_no")
                    if type(ref) is not int or ref in seen or ref not in self._prompt_packed:
                        raise ValueError
                    w = self._prompt_packed[ref]
                    if _row_digest(row)[0] != w.prompt_row_digest:
                        raise ValueError
                    seen.add(ref)
                    final.append(w)
                removed = tuple(w.source for ref, w in self._prompt_packed.items() if ref not in seen)
                if removed and not review_applied:
                    raise ValueError
                self._prompt_observation = OrdinaryPromptObservation(
                    tuple(self._prompt_picked.values()),
                    tuple(v[0] for v in self._prompt_compressed.values()),
                    tuple(final), removed, sha256(encoded).hexdigest())
                if self._joint_pending is not None and self._content_context is not None:
                    receipt, entries = self._joint_pending
                    # Shadow must preserve all reviewed rows; no silent partial
                    # adoption or inference that the answer cited each passage.
                    if (not review_applied and not removed and set(entries) == seen
                            and all(entries[w.ref_no][0] == w for w in final)):
                        self._joint_observation = OrdinaryJointReviewObservation(
                            *self._content_context, self._prompt_observation.prompt_digest,
                            receipt, tuple(entries[w.ref_no] for w in final))
            except Exception:
                self._prompt_observation = None

    def prompt_observation(self):
        with self._lock:
            if not self._sealed or self._invalid or self._source_invalid or self._prompt_invalid:
                return None
            return self._prompt_observation

    def evidence_observation(self):
        with self._lock:
            if not self._sealed or self._invalid or self._source_invalid:
                return None
            return self._evidence_observation

    def content_observation(self):
        with self._lock:
            if not self._sealed or self._invalid or self._source_invalid or self._prompt_invalid:
                return None
            return self._content_observation

    def seal(self):
        with self._lock:
            if self._sealed:
                return None
            self._sealed = True
            if (not self._invalid and not self._source_invalid and not self._prompt_invalid
                    and self._content_context is not None and self._builder_content is not None
                    and self._evidence_observation is not None and self._prompt_observation is not None
                    and self._started == self._finished == 1
                    and tuple(x.witness for x in self._builder_content) == self._evidence_observation.builder):
                self._content_observation = OrdinaryContentObservation(*self._content_context, self._builder_content)
            self._builder_content = None
            self._joint_pilot = None
            self._joint_pending = None
            self._content_context = None
            self._transport_hits.clear()
            self._builder_witnesses = None
            self._tool_witnesses = None
            self._prompt_compressed.clear()
            self._prompt_picked = None
            self._prompt_packed = None
            if (self._invalid or self._started != 1 or self._finished != 1
                    or not 1 <= self._transports <= _MAX_TRANSPORTS):
                self._invalid = True
                return None
            if not self._source_invalid:
                self._source_observation = OrdinarySourceObservation(
                    tuple(self._sources), self._source_rows, self._transports)
            self._sources.clear()
            return self._scope

    def source_observation(self):
        """Read only after a valid scope seal; never reconstruct from citations."""
        with self._lock:
            if not self._sealed or self._invalid or self._source_invalid:
                return None
            return self._source_observation


_CAPTURE: ContextVar[OrdinaryScopeCapture | None] = ContextVar("ordinary_scope_capture", default=None)


def current_ordinary_scope_capture():
    return _CAPTURE.get()


@contextmanager
def bind_ordinary_scope_capture(capture):
    token = _CAPTURE.set(capture)
    try:
        yield
    finally:
        _CAPTURE.reset(token)
