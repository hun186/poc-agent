"""A9 private frozen-data adapter to the ordinary A6 selection core.

Not a live ES receipt, HTTPS transport, or owner grant. The caller owns
independent authorization for the exact frozen batch and actual destination.
The validated isolated baseline must equal a fresh canonical strict replay.
"""
from __future__ import annotations

from agent.es.arc_request_budget import ArcRequestBudget, ArcUnits, bind_arc_budget, current_arc_budget
from agent.external_capabilities import requirement_acceptance_active
from .arc_ordinary_a6_selection import select_same_round_a6
from .arc_relax_shadow import (
    StrictSliceCounts, MAX_HITS, MAX_ROWS, MAX_CHARS, MAX_ROWS_PER_HIT,
    MAX_ROW_CHARS, TARGET_STRICT,
)
from .arc_tighten_shadow import CandidatePressure
from .builder import collect_snippets, serialize_evidence_snippet
from .models import EvidenceBuildConfig
from .parser import parse_es_hits


def assess_frozen_candidate(case, baseline, *, deadline, live, authorize, assess):
    """Return (selected rows, callback attempts, final grant check) or None.

    A completed negative verdict is a legitimate unchanged comparison.
    Denial, invalid response, unavailable candidate or revocation is not
    counted as a completed semantic experiment. No fallback to heuristic rows.
    """
    if (current_arc_budget() is not None or requirement_acceptance_active()
            or type(baseline) is not list or not 1 <= len(baseline) < TARGET_STRICT
            or not live()):
        return None
    budget = ArcRequestBudget(model_deadline_monotonic=deadline)
    try:
        response = case["response"]
        raw = response["hits"]["hits"]
        pressure = CandidatePressure.from_primary(response)
        if (type(raw) is not list or not 1 <= len(raw) <= MAX_HITS
                or pressure.relation != "eq" or pressure.total != len(raw)
                or pressure.returned != len(raw)):
            return None
        index = raw[0]["_index"]
        ids = tuple(row["_id"] for row in raw)
        if (type(index) is not str or not index or len(index) > 256
                or any(row["_index"] != index for row in raw)
                or any(type(s) is not str or not 0 < len(s) <= 256 for s in ids)
                or len(set(ids)) != len(ids)):
            return None
        groups = [set(g) for g in case["groups"]]
        attempts, granted, assessed = 0, None, False
        denied = False
        approved_count = None

        def check(batch):
            nonlocal granted, denied
            try:
                allowed = (live() and (granted is None or granted is batch)
                           and authorize(batch) is True and live())
            except Exception:
                allowed = False
            if not allowed:
                denied = True
                return False
            granted = batch
            return True

        def evaluate(batch):
            nonlocal attempts, assessed, approved_count
            if attempts or batch is not granted or not live():
                return None
            attempts += 1
            verdicts = assess(batch)
            if (not live() or type(verdicts) is not tuple
                    or len(verdicts) != len(batch.passages)
                    or any(type(v) is not tuple or len(v) != 3
                           or type(v[0]) is not int or type(v[1]) is not bool
                           or type(v[2]) is not bool for v in verdicts)
                    or {v[0] for v in verdicts} != set(range(1, len(batch.passages) + 1))):
                return None
            assessed = True
            approved_count = sum(v[1] and v[2] for v in verdicts)
            return verdicts

        with bind_arc_budget((budget, 1)):
            if not budget.reserve(1, ArcUnits(slices=1, hits=MAX_HITS,
                                             rows=MAX_ROWS, chars=MAX_CHARS)):
                return None
            hits, _ = parse_es_hits(raw, query_for_snippet=case["query"],
                                    config=EvidenceBuildConfig())
            if (len(hits) != len(raw)
                    or any(h.source_hit_ordinal != i or len(h.citations) > MAX_ROWS_PER_HIT
                           for i, h in enumerate(hits))):
                return None
            texts = [c.text for h in hits for c in h.citations]
            if (not 1 <= len(texts) <= MAX_ROWS
                    or any(type(t) is not str or not 0 < len(t) <= MAX_ROW_CHARS for t in texts)
                    or sum(map(len, texts)) > MAX_CHARS):
                return None
            counts = StrictSliceCounts()
            strict = collect_snippets(hits, date_from=case["date_from"],
                date_to=case["date_to"], term_groups=groups,
                min_groups_required=None, arc_counts=counts)
            if [serialize_evidence_snippet(e, include_source_hit_ordinal=True)
                    for e in strict] != baseline or not live():
                return None
            selected = select_same_round_a6(
                hits=hits, baseline=strict, groups=groups, counts=counts,
                pressure=pressure, question=case["question"], date_from=case["date_from"],
                date_to=case["date_to"], index=index, source_ids=ids, deadline=deadline,
                authorize=check, assess=evaluate)
        if (denied or not assessed or attempts != 1 or granted is None
                or len(selected) != len(strict) + approved_count
                or not live() or authorize(granted) is not True or not live()):
            return None
        rows = baseline + [serialize_evidence_snippet(e, include_source_hit_ordinal=True)
                           for e in selected[len(strict):]]
        # Retain the independent grant until both reports are complete.
        return rows, attempts, lambda: live() and authorize(granted) is True and live()
    except Exception:
        return None
    finally:
        budget.seal()
