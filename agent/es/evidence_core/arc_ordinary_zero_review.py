"""Private offline zero-strict dual-verdict coverage review.

This is not a model caller, an egress grant, or a live takeover path.
The operator supplies independently obtained verdicts. Only aggregate
coverage is returned; original report fallback remains unchanged.
"""
from __future__ import annotations

import hashlib
import json
from collections import deque

from .arc_ordinary_zero_pool import _inspect_zero_pool
from .arc_facet_review_packet import _encoded

_SCHEMA = "sraf_arc_ordinary_zero_review_v1"
_MAX_REVIEW = 8
_LABELS = ("entity", "facet")


def _allocate(candidates):
    # One candidate per required facet first, preferring a previously
    # unused document. Spend the remaining bounded slots round-robin.
    queues = {}
    for axis, row, source_id in candidates:
        queues.setdefault(axis, deque()).append((axis, row, source_id))
    axes = sorted(queues)
    selected, docs = [], set()

    def take(axis):
        queue = queues[axis]
        novel = next((i for i, item in enumerate(queue)
                      if item[1].uuid not in docs), None)
        if novel is None:
            item = queue.popleft()
        else:
            item = queue[novel]
            del queue[novel]
        selected.append(item)
        docs.add(item[1].uuid)

    for axis in axes:
        take(axis)
    while len(selected) < _MAX_REVIEW:
        progress = False
        for axis in axes:
            if len(selected) >= _MAX_REVIEW:
                break
            if queues[axis]:
                take(axis)
                progress = True
        if not progress:
            break
    return selected


def _prepare(case, *, staged=None):
    # Snapshot the JSON input once. The digest binds the entire fixture,
    # including source IDs, and the exact resulting ordered review rows.
    frozen = json.loads(_encoded(case))
    candidates = []
    observation = _inspect_zero_pool(frozen, prepared=candidates)
    if observation["status"] != "pool_eligible_for_future_review":
        return None
    selected = _allocate(candidates)
    docs = {}
    rows = []
    for i, (axis, ev, source_id) in enumerate(selected, 1):
        group = docs.setdefault(ev.uuid, len(docs) + 1)
        rows.append({"ordinal": i, "group_ordinal": axis + 1,
                     "source_group": group, "source_id": source_id,
                     "text": ev.text, "event_ids": list(ev.event_ids),
                     "matched_event_time_candidates": ev.matched_event_time_candidates,
                     "entity": None, "facet": None})
    facets = [f["group_ordinal"] for f in observation["facets"]]
    if (not 1 <= len(rows) <= _MAX_REVIEW or len(docs) < 2
            or {r["group_ordinal"] for r in rows} != set(facets)):
        return None
    packet = {"schema": _SCHEMA, "question": frozen["question"],
              "date_from": frozen["date_from"], "date_to": frozen["date_to"],
              "groups": frozen["groups"],
              "index": frozen["response"]["hits"]["hits"][0]["_index"],
              "required_facets": facets, "rows": rows}
    packet["input_digest"] = hashlib.sha256(
        _encoded({"fixture": frozen, "packet": packet})).hexdigest()
    _encoded(packet)
    if staged is not None:
        staged.extend(selected)
    return packet


def prepare_zero_review(case):
    """Private operator packet; never send it to a provider automatically."""
    try:
        return _prepare(case)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return None


def evaluate_zero_review(case, labeled):
    """Require all dual verdicts, all facets and >=2 approved document UUIDs.

    An incomplete or malformed experiment is not a negative verdict.
    Only independently approved rows count toward the coverage gate.
    The result is diagnostic, not permission to replace a live fallback.
    """
    return _evaluate_prepared(prepare_zero_review(case), labeled)


def _evaluate_prepared(expected, labeled):
    # Shared exact-field validation for operator labels and the private
    # offline executor, which owns a freshly prepared immutable snapshot.
    if (expected is None or type(labeled) is not dict or set(labeled) != set(expected)
            or type(labeled["rows"]) is not list
            or len(labeled["rows"]) != len(expected["rows"])
            or any(labeled[k] != v for k, v in expected.items() if k != "rows")):
        return None
    approved = []
    for given, fixed in zip(labeled["rows"], expected["rows"]):
        if (type(given) is not dict or set(given) != set(fixed)
                or any(type(given[k]) is not int for k in
                       ("ordinal", "group_ordinal", "source_group"))
                or any(given[k] != v for k, v in fixed.items() if k not in _LABELS)
                or any(type(given[k]) is not bool for k in _LABELS)):
            return None
        if given["entity"] and given["facet"]:
            approved.append(fixed)
    docs = {r["source_group"] for r in approved}
    missing = len(set(expected["required_facets"]) - {r["group_ordinal"] for r in approved})
    return {"schema": "sraf_arc_ordinary_zero_review_result_v1",
            "scope": "offline_operator_supplied_dual_verdicts",
            "status": "coverage_sufficient" if not missing and len(docs) >= 2
                      else "coverage_insufficient",
            "reviewed_rows": len(expected["rows"]), "approved_rows": len(approved),
            "approved_documents": len(docs), "missing_facets": missing,
            "facets": [{"group_ordinal": axis,
                        "approved_rows": sum(r["group_ordinal"] == axis for r in approved),
                        "approved_documents": len({r["source_group"] for r in approved
                                                   if r["group_ordinal"] == axis})}
                       for axis in expected["required_facets"]],
            "production_authorized": False, "live_fallback_changed": False}
