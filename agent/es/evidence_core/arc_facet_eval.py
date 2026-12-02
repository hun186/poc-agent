"""Offline human-labeled per-facet comparison of paired report evidence.

No source text, provider IO, live decision, or corpus recall claim.
The operator must establish equal inputs, scope, snapshot, and label quality.
"""
from collections import Counter

from .arc_selection_eval import evaluate_selection_cases
from .arc_semantic_eval import MAX_CASES, MAX_CASE_ROWS, MAX_TOTAL_ROWS

_LABELS = ("supports", "not_support", "uncertain")
_MAX_FACETS = 7


def evaluate_facet_cases(cases):
    """Each row has the normal selection fields plus a complete facet_gold list.

    Facet positions are local to a case. Sources are paired local ordinals.
    Floors are operator-specified; uncertain is never positive support.
    Count changes per facet, not just total rows; no thresholds authorize rollout.
    """
    if (type(cases) is not list or not 1 <= len(cases) <= MAX_CASES
            or any(type(c) is not dict or set(c) != {
                "facet_count", "min_evidence", "min_sources", "rows"} for c in cases)):
        return None
    selections = []
    total_rows = 0
    for case in cases:
        n, ev, src, rows = (case[k] for k in
                            ("facet_count", "min_evidence", "min_sources", "rows"))
        if (type(n) is not int or not 1 <= n <= _MAX_FACETS
                or type(ev) is not int or not 1 <= ev <= MAX_CASE_ROWS
                or type(src) is not int or not 1 <= src <= MAX_CASE_ROWS
                or type(rows) is not list or not 1 <= len(rows) <= MAX_CASE_ROWS):
            return None
        total_rows += len(rows)
        if total_rows > MAX_TOTAL_ROWS:
            return None
        selection = []
        for row in rows:
            if type(row) is not dict:
                return None
            labels = row.get("facet_gold")
            if (type(labels) is not list or len(labels) != n
                    or any(type(v) is not str or v not in _LABELS for v in labels)
                    or ("supports" in labels and row.get("gold") != "relevant")):
                return None
            selection.append({k: v for k, v in row.items() if k != "facet_gold"})
        selections.append(selection)
    quality = evaluate_selection_cases(selections)
    if quality is None:
        return None

    def measure(limit):
        totals = Counter()
        for case in cases:
            rows = case["rows"]
            evidence_floor, source_floor = case["min_evidence"], case["min_sources"]
            case_regressed = False
            case_improved = False
            for facet in range(case["facet_count"]):
                totals["facets"] += 1
                universe = [r for r in rows if r["facet_gold"][facet] == "supports"]
                totals["facets_without_labeled_support"] += int(not universe)
                selected = {}
                sources = {}
                uncertainty = {}
                for arm in ("baseline", "candidate"):
                    def included(r):
                        rank = r[arm + "_rank"]
                        return rank is not None and (limit is None or rank <= limit)
                    chosen = [r for r in universe if included(r)]
                    selected[arm] = {r["ordinal"] for r in chosen}
                    sources[arm] = {r["source"] for r in chosen}
                    uncertainty[arm] = {r["ordinal"] for r in rows
                                        if r["facet_gold"][facet] == "uncertain" and included(r)}
                    totals[arm + "_support_rows"] += len(chosen)
                    totals[arm + "_support_sources"] += len(sources[arm])
                    totals[arm + "_uncertain_rows"] += len(uncertainty[arm])
                a, b = len(selected["baseline"]), len(selected["candidate"])
                sa, sb = len(sources["baseline"]), len(sources["candidate"])
                a_gap = (max(0, evidence_floor - a), max(0, source_floor - sa))
                b_gap = (max(0, evidence_floor - b), max(0, source_floor - sb))
                totals["baseline_sufficient_facets"] += int(a_gap == (0, 0))
                totals["candidate_sufficient_facets"] += int(b_gap == (0, 0))
                totals["newly_sufficient_facets"] += int(a_gap != (0, 0) and b_gap == (0, 0))
                totals["lost_sufficient_facets"] += int(a_gap == (0, 0) and b_gap != (0, 0))
                totals["zero_to_supported_facets"] += int(a == 0 and b > 0)
                totals["supported_to_zero_facets"] += int(a > 0 and b == 0)
                totals["facets_with_support_row_loss"] += int(bool(selected["baseline"] - selected["candidate"]))
                totals["facets_with_support_source_loss"] += int(bool(sources["baseline"] - sources["candidate"]))
                totals["facets_with_changed_uncertainty"] += int(uncertainty["baseline"] != uncertainty["candidate"])
                regressed = any(y > x for x, y in zip(a_gap, b_gap))
                improved = any(y < x for x, y in zip(a_gap, b_gap))
                totals["facets_with_deficit_regression"] += int(regressed)
                totals["facets_with_deficit_improvement"] += int(improved)
                case_regressed |= regressed
                case_improved |= improved
            totals["cases_with_deficit_regression"] += int(case_regressed)
            totals["cases_with_deficit_improvement"] += int(case_improved)
        return dict(sorted(totals.items()))

    return {"schema": "sraf_arc_facet_paired_eval_v1",
            "scope": "operator_labeled_report_evidence_not_corpus",
            "production_authorized": False,
            "cases": len(cases), "rows": total_rows,
            "full_selection": measure(None), "top_20": measure(20),
            "selection": quality}
