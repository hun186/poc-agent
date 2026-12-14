"""Private same-invocation ordinary joint review and next-search advice.

A trusted coordinator supplies its own paired parent and ARC budgets and
canonical inputs; there is no public receipt ingestion or persisted token.
One attempt per parent round. No new transport, planner/ES admission, report
stop authority, or production call site. The original grant remains required.
"""
from __future__ import annotations

import math
import time

from agent.es.arc_request_budget import ArcRequestBudget, current_arc_budget
from agent.es.evidence_core.arc_ordinary_facet_deficit import make_ordinary_facet_input
from agent.es.evidence_core.arc_ordinary_joint_facet import (
    OrdinaryJointFacetRequest, select_joint_ordinary_facets,
)
from .arc_ordinary_gain_advisory import OrdinaryGainAdvice, advise_ordinary_next_search
from .request_budget import RequestAdmissionBudget


def review_and_advise_ordinary(*, parent, arc, round_number, hits, baseline,
                               groups, counts, pressure, question, date_from,
                               date_to, index, source_ids, axes, min_evidence,
                               min_sources, deadline, authorize, assess):
    """Consume only the observation produced directly by this exact invocation.

    Return (selection, advice). Failures preserve the original baseline and
    abstain. A returned advice is not an execution token and can go stale;
    actual planner/ES admission still belongs to the existing coordinator.
    The trusted caller must establish ownership and parent/child association.
    """
    abstain = OrdinaryGainAdvice("unobserved")
    try:
        if (type(parent) is not RequestAdmissionBudget
                or type(arc) is not ArcRequestBudget
                or type(round_number) is not int or round_number < 1
                or current_arc_budget() != (arc, round_number)
                or type(deadline) not in (int, float)
                or not math.isfinite(deadline)
                or not callable(authorize) or not callable(assess)):
            return baseline, abstain

        def freeze():
            return make_ordinary_facet_input(
                baseline=baseline, groups=groups, question=question,
                date_from=date_from, date_to=date_to, index=index,
                source_ids=source_ids, axes=axes, min_evidence=min_evidence,
                min_sources=min_sources)

        target = freeze()
        if (target is None or deadline <= time.monotonic()
                or not arc.model_window_open()
                or not parent._claim_ordinary_gain_review(arc, round_number)):
            return baseline, abstain

        def current(*, admission=False):
            return (freeze() == target
                    and current_arc_budget() == (arc, round_number)
                    and deadline > time.monotonic()
                    and arc.model_window_open(admission=admission)
                    and parent._ordinary_gain_review_current(
                        arc, round_number, admission=admission))

        request_seen = None
        def guarded_authorize(request):
            nonlocal request_seen
            if (type(request) is not OrdinaryJointFacetRequest
                    or request.target != target
                    or request.index != index or request.source_ids != source_ids
                    or (request_seen is not None and request is not request_seen)
                    or not current() or authorize(request) is not True
                    or not current()):
                return False
            request_seen = request
            return True

        def guarded_assess(request, timeout):
            # Authorization and preparation may have spent the parent's
            # admission margin. Recheck before actual IO, even when the
            # independently supplied ARC clock still has time.
            if request is not request_seen or not current(admission=True):
                return None
            return assess(request, timeout)

        observations = []
        selection = select_joint_ordinary_facets(
            hits=hits, baseline=baseline, groups=groups, counts=counts,
            pressure=pressure, question=question, date_from=date_from,
            date_to=date_to, index=index, source_ids=source_ids, axes=axes,
            min_evidence=min_evidence, min_sources=min_sources,
            deadline=deadline, authorize=guarded_authorize,
            assess=guarded_assess, _gain_observations=observations)
        if (len(observations) != 1 or request_seen is None or not current()
                or not guarded_authorize(request_seen)):
            return baseline, abstain
        receipt = observations.pop()
        if (receipt.axes != target.axes or receipt.min_evidence != target.min_evidence
                or receipt.min_sources != target.min_sources
                or receipt.baseline_rows != len(baseline)
                or len(selection) != len(baseline) + receipt.added_rows
                or any(a is not b for a, b in zip(selection, baseline))):
            return baseline, abstain
        advice = advise_ordinary_next_search(
            receipt, budget=parent, completed_rounds=round_number)
        if advice.reason == "invalid_observation" or not current():
            return baseline, abstain
        return selection, advice
    except Exception:
        # No private request contents or provider exceptions in the result.
        return baseline, abstain
