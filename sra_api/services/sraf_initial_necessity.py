"""Private initial-report necessity shadow; never an admission authority.

Only verified ordinary joint review and the exact saved initial are inputs.
No provider calls, writes, scheduling changes, or report-quality assertions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json

from api.core.presenters.evidence_usage import safe_evidence_usage
from api.services.sraf_chat_deep_dispatch import (
    _observed_initial_report_ref, _prepare_joint_handoff_advisory,
)


@dataclass(frozen=True)
class NecessityShadowPolicy:
    min_evidence: int = 2
    min_sources: int = 2

    def __post_init__(self):
        if (type(self.min_evidence) is not int or not 1 <= self.min_evidence <= 20
                or type(self.min_sources) is not int or not 1 <= self.min_sources <= 10):
            raise ValueError("invalid_necessity_shadow_policy")


@dataclass(frozen=True, repr=False)
class NecessityShadowDecision:
    recommendation: str
    reasons: tuple[str, ...]
    # Target index and deficits, prioritized by source then evidence shortage.
    # Labels and source identities are private and never in the audit.
    _gaps: tuple[tuple[int, int, int], ...] = field(repr=False)
    targets: int | None
    full_note_support_pairs: int | None

    def safe_audit(self):
        return {"schema": "sraf_initial_necessity_shadow_v1",
                "recommendation": self.recommendation, "reasons": self.reasons,
                "targets": self.targets,
                "targets_with_deficits": len(self._gaps) if self.targets is not None else None,
                "full_note_support_pairs": self.full_note_support_pairs,
                "coverage_sufficient": False, "request_wide_attested": False,
                "dispatch_changed": False, "calibrated_gain_estimate": None}


def _unknown(reason):
    return NecessityShadowDecision("ABSTAIN", (reason,), (), None, None)


def evaluate_auto_necessity_shadow(state, identity, ordinary, *, policy=None):
    """Explicit opt-in, advisory only, for automatic follow-up decisions.

    Not a permission to skip any report, especially a user-requested deep
    report. Counts are positive proposals, not factual/semantic verification.
    A low-priority candidate means only that these mechanical signals do not
    show a gap; unknown or malformed observations never become zero deficits.
    """
    if type(policy) is not NecessityShadowPolicy:
        return _unknown("shadow_not_enabled")
    advisory = _prepare_joint_handoff_advisory(state, identity, ordinary)
    if advisory is None:
        return _unknown("joint_observation_unavailable")
    candidate = advisory._candidate
    # Evaluate immutable saved bytes, not mutable caller output or a latest
    # session lookup. Recheck that the readback remains the same initial.
    initial = _observed_initial_report_ref(ordinary)
    if (initial is None or initial._snapshot_json is None
            or initial.snapshot_sha256 != candidate.initial_snapshot_digest):
        return _unknown("initial_snapshot_unavailable")
    try:
        saved = json.loads(initial._snapshot_json)
        usage = safe_evidence_usage(saved.get("evidence_usage"))
        citation = usage.get("citation_labels")
        information = usage.get("evidence_information")
        review = usage.get("review")
        final = candidate.prompt.final
        count = len(final)
        if (not usage or not citation or not information or not review
                or not 1 <= count <= 256
                or not 1 <= len(advisory.support) <= 8
                or usage["llm_input"] != count
                or citation["allowed_reference_count"] != count
                or information["rows"] != count
                or review["mode"] != "shadow" or review["status"] != "shadow"
                or review["before"] != count or review["after"] != count
                or review["calls"] != len(advisory._observation.review.batches)
                or review["batches"] != review["calls"]
                or usage["llm_skipped_incomplete"] or usage["llm_skipped_no_evidence"]
                or type(saved.get("answer")) is not str or not saved["answer"].strip()
                or type(saved.get("result_incomplete", False)) is not bool):
            return _unknown("initial_quality_signals_unavailable")
        full = sum(w.note_status == "full" for w in final)
        gaps = []
        total = 0
        for i, (e, s) in enumerate(advisory.support):
            if type(e) is not int or type(s) is not int or not 0 <= s <= e <= full:
                return _unknown("joint_support_invalid")
            total += e
            e_gap, s_gap = max(0, policy.min_evidence-e), max(0, policy.min_sources-s)
            if e_gap or s_gap:
                gaps.append((i, e_gap, s_gap))
        gaps.sort(key=lambda g: (-g[2], -g[1], g[0]))
        reasons = []
        if gaps:
            reasons.append("target_support_deficits")
        if saved.get("result_incomplete", False):
            reasons.append("incomplete_search")
        if citation["status"] != "labels_match":
            reasons.append("citation_labels_not_confirmed")
        if information["status"] != "measured_only":
            reasons.append("information_quantity_warning")
        if review["anomaly"] or review["proposed_removed"]:
            reasons.append("review_warning")
        if full != count:
            reasons.append("partial_notes")
        if usage["incoming"] != count:
            reasons.append("unrepresented_incoming_evidence")
        if usage["weak"]:
            reasons.append("weak_evidence_present")
        # Recheck owner/turn/snapshot and exact joint advisory before returning.
        # These are existing read-only checks; no ES/LLM IO.
        current = _prepare_joint_handoff_advisory(state, identity, ordinary)
        if current is None or current != advisory:
            return _unknown("joint_observation_changed")
        return NecessityShadowDecision(
            "DEEP_RECOMMENDED" if reasons else "LOW_PRIORITY_CANDIDATE",
            tuple(reasons) if reasons else ("no_mechanical_gap_observed",),
            tuple(gaps), len(advisory.support), total)
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError, RecursionError):
        return _unknown("initial_quality_signals_invalid")


def prepare_initial_gap_priority(state, identity, ordinary, *, constraints, policy=None):
    """Private same-process composition; not a durable worker handoff.

    Independently revalidate the saved initial and current owner/target scope.
    The exact constraints instance is supplied by the trusted coordinator
    composition, not a caller-provided HTTP option. Only explicit shadow
    policy is accepted. No grant to send the result to a model.
    """
    from agent.adaptive_retrieval.initial_gap_priority import InitialGapPriority

    if type(policy) is not NecessityShadowPolicy:
        return None
    advisory = _prepare_joint_handoff_advisory(state, identity, ordinary)
    if advisory is None or advisory._candidate.intent.constraints != constraints:
        return None
    decision = evaluate_auto_necessity_shadow(state, identity, ordinary, policy=policy)
    if decision.recommendation != "DEEP_RECOMMENDED" or not decision._gaps:
        return None

    def current():
        return (_prepare_joint_handoff_advisory(state, identity, ordinary) == advisory
                and evaluate_auto_necessity_shadow(
                    state, identity, ordinary, policy=policy) == decision)

    if not current():
        return None
    try:
        return InitialGapPriority(constraints, advisory._observation.review.targets,
                                  decision._gaps, current)
    except ValueError:
        return None
