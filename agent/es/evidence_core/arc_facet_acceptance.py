"""Offline paired facet and measured-resource screen; never rollout authority."""
from .arc_acceptance_screen import screen_selection_acceptance
from .arc_facet_eval import evaluate_facet_cases


def screen_facet_acceptance(fixture):
    """Retain existing selection/resource gates and add facet-specific gates.

    A case holds its facet-labeled selection and actual paired resources.
    No aggregate gain may cancel a facet deficit or lost supporting source.
    No pass attests snapshot identity, human label quality or report factuality.
    """
    if (type(fixture) is not dict or set(fixture) != {"policy", "cases"}
            or type(fixture["cases"]) is not list
            or any(type(c) is not dict or set(c) != {"facets", "resources"}
                   for c in fixture["cases"])):
        return None
    facets = evaluate_facet_cases([c["facets"] for c in fixture["cases"]])
    if facets is None:
        return None
    selection_screen = screen_selection_acceptance({
        "policy": fixture["policy"],
        "cases": [{"selection": [
            {k: v for k, v in row.items() if k != "facet_gold"}
            for row in c["facets"]["rows"]], "resources": c["resources"]}
            for c in fixture["cases"]],
    })
    if selection_screen is None:
        return None

    blockers = {}
    incomplete = {}
    for prefix, key in (("full", "full_selection"), ("top20", "top_20")):
        counts = facets[key]
        for metric in ("facets_with_deficit_regression", "lost_sufficient_facets",
                       "supported_to_zero_facets", "facets_with_support_source_loss"):
            if counts[metric]:
                blockers[prefix + "_" + metric] = counts[metric]
        if counts["facets_with_changed_uncertainty"]:
            incomplete[prefix + "_facets_with_changed_uncertainty"] = counts[
                "facets_with_changed_uncertainty"]
    if facets["full_selection"]["facets_without_labeled_support"]:
        incomplete["facets_without_labeled_support"] = facets[
            "full_selection"]["facets_without_labeled_support"]
    status = ("BLOCKED" if blockers or selection_screen["status"] == "BLOCKED"
              else "INCOMPLETE" if incomplete or selection_screen["status"] == "INCOMPLETE"
              else "MEETS_OFFLINE_THRESHOLDS")
    return {
        "schema": "sraf_arc_facet_offline_acceptance_screen_v1",
        "scope": "operator_labeled_paired_facets_and_measured_resources",
        "status": status,
        "production_authorized": False,
        "cases": facets["cases"],
        "facet_blockers": dict(sorted(blockers.items())),
        "facet_incomplete": dict(sorted(incomplete.items())),
        "facets": facets,
        "selection_resource_screen": selection_screen,
    }
