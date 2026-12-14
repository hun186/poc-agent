"""Trusted in-memory binding of canonical Evidence text to semantic witnesses.

Isolated, no production Job, no IO on import. The canonical parser is run
once while building the PRIVATE text lookup, and only date/topic/source
validated rows can be offered to a separately injected trusted assessor.
The assessor may be a real provider in a future Worker, but this module
does not call any provider, ES, SQL or filesystem itself.

An approved witness is only a *semantic callback result*, not proof of the
callback's truthfulness, request-wide ES completeness or report readiness.
Do not log raw evidence, target labels, source hashes or model prompts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from agent.arc_mode import arc_shadow_enabled
from agent.es.evidence_core.arc_relax_shadow import FacetRelaxPlan, MAX_FACET_ADD
from agent.es.evidence_core.cross_language_alias import alias_matches
from .arc_deep_planner_hint import hint_scope_enabled
from .contracts import QueryConstraints
from .semantic_batch import BatchSemanticAssessor, _BatchRoundState
from .coverage_evaluator import (
    CoverageTarget, EvidenceFacetWitness, RequestWideCoverageEvaluator,
)
from .evidence_ledger import (
    CanonicalReportEvidence, PrivateCanonicalEvidence, RoundObservation, observe_canonical_round,
)


class PrivateSemanticBindingError(ValueError):
    """Fixed reason only; never leak the private Evidence or callback failure."""


@dataclass(frozen=True)
class CanonicalSemanticGrant:
    """Temporary trusted handoff; witnesses are private and never serialized."""

    observation: RoundObservation = field(repr=False)
    witnesses: tuple[EvidenceFacetWitness, ...] = field(repr=False)
    targets: tuple[CoverageTarget, ...] = field(repr=False)
    _approved: frozenset[tuple[int, str, str]] = field(repr=False)
    _report_rows: tuple[CanonicalReportEvidence, ...] = field(default=(), repr=False)
    _arc_a6_pairs: frozenset = field(default=frozenset(), repr=False)
    _arc_a6_tested_count: int = field(default=0, repr=False)
    _arc_a6_budget_skipped: int = field(default=0, repr=False)
    _arc_a6_test_budget: int = field(default=0, repr=False)
    _arc_a6_conditional_skips: tuple[int, ...] = field(default=(), repr=False)
    _rank_observation: str = field(default="not_requested", repr=False)

    def semantic_verifier(
        self, target: CoverageTarget, witness: EvidenceFacetWitness,
    ) -> bool:
        if (type(witness) is not EvidenceFacetWitness
                or type(target) is not CoverageTarget
                or witness.target_index >= len(self.targets)
                or target is not self.targets[witness.target_index]):
            return False
        return (witness.target_index, witness.evidence_digest,
                witness.source_digest) in self._approved

    def _sufficient_from_current_grant(
        self, evaluator: RequestWideCoverageEvaluator,
    ) -> bool:
        """Conservative private proof to omit optional work, never to commit.

        Only current canonical approved witnesses count. Prior-round support
        is deliberately ignored: false means keep the existing optional path,
        not that request-wide coverage is insufficient. The coordinator still
        independently replays the canonical observation and commits coverage.
        No assessor, provider, ledger mutation or new authorization here.
        """
        if (type(evaluator) is not RequestWideCoverageEvaluator
                or self.observation.complete is not True
                or len(self.targets) != len(evaluator.targets)
                or not all(a is b for a, b in zip(self.targets, evaluator.targets))):
            return False
        evidence = [set() for _ in self.targets]
        sources = [set() for _ in self.targets]
        for witness in self.witnesses:
            if (type(witness) is not EvidenceFacetWitness
                    or not 0 <= witness.target_index < len(self.targets)
                    or (witness.evidence_digest, witness.source_digest)
                    not in self.observation.evidence_source_pairs
                    or not self.semantic_verifier(self.targets[witness.target_index], witness)):
                return False
            evidence[witness.target_index].add(witness.evidence_digest)
            sources[witness.target_index].add(witness.source_digest)
        return all(len(e) >= evaluator._min_evidence and len(s) >= evaluator._min_sources
                   for e, s in zip(evidence, sources))

    def safe_audit(self) -> dict[str, int | bool | str]:
        return {
            "schema": "sraf_nround_private_semantic_binding_v1",
            "canonical_evidence": len(self.observation.verified_evidence),
            "canonical_sources": len(self.observation.verified_sources),
            "tested_facets": len(self.targets),
            "approved_witnesses": len(self.witnesses),
            "request_wide_attested": False,
            "external_semantic_verifier": "TRUSTED_CALLER_INJECTED",
            "live_job": "NOT_INTEGRATED",
        }


def semantic_rank_scope_enabled():
    return (hint_scope_enabled() and arc_shadow_enabled("SRAF_ARC_RANK")
            and arc_shadow_enabled("SRAF_ARC_GROUP_FREQUENCY"))


def _ordered_semantic_pairs(captured, rank_order):
    # Revocation switches the remaining work to original digest order.
    # A ranked permutation cannot authorize or omit any canonical pair.
    baseline = sorted(captured)
    if (not rank_order or len(rank_order) != len(baseline)
            or set(rank_order) != set(baseline) or not semantic_rank_scope_enabled()):
        yield from baseline
        return
    pending = set(baseline)
    for pair in rank_order:
        if not semantic_rank_scope_enabled():
            break
        pending.remove(pair)
        yield pair
    yield from sorted(pending)


def prepare_private_semantic_grant(
    *,
    constraints: QueryConstraints,
    evaluator: RequestWideCoverageEvaluator,
    es_hits: list[dict],
    term_groups: list[set[str]],
    effective_terms: list[str],
    query_for_snippet: str,
    complete: bool,
    assessor: Callable[[CoverageTarget, PrivateCanonicalEvidence], bool] | None,
    max_semantic_checks: int = 512,
    deep_rank_frequency=None,
    _pair_assessor=None,
    _arc_semantic_rank_enabled: bool = False,
    _arc_deep_a6_scope=None,
    _arc_a6_conditional_scope=None,
    _batch_assessor: BatchSemanticAssessor | None = None,
    _batch_remaining_calls=None,
) -> CanonicalSemanticGrant:
    """Produce witnesses bound to canonical source+text, not arbitrary ES hits.

    Caller MUST attest the full trusted query plan independently, and must
    inject an assessor that actually checks target support against each
    private canonical passage. This helper does NOT make that determination
    or grant request-wide completeness automatically.

    Refuse to call the assessor for incomplete rounds or if there would be
    more than max_semantic_checks calls (including rejected proposals).
    """
    if (type(constraints) is not QueryConstraints
            or type(evaluator) is not RequestWideCoverageEvaluator
            or evaluator._constraints is not constraints
            or (_batch_assessor is None and not callable(assessor))
            or (_batch_assessor is not None and (
                type(_batch_assessor) is not BatchSemanticAssessor or assessor is not None
                or _pair_assessor is not None
                or (_arc_deep_a6_scope is not None and not callable(_batch_remaining_calls))))
            or (_batch_remaining_calls is not None and (
                _batch_assessor is None or not callable(_batch_remaining_calls)))
            or (_pair_assessor is not None and not callable(_pair_assessor))
            or type(_arc_semantic_rank_enabled) is not bool
            or (_arc_a6_conditional_scope is not None and (
                not callable(_arc_a6_conditional_scope) or _arc_deep_a6_scope is None))
            or type(complete) is not bool or not complete
            or type(max_semantic_checks) is not int
            or not 1 <= max_semantic_checks <= (4096 if _batch_assessor is not None else 2048)):
        raise PrivateSemanticBindingError("untrusted_semantic_binding_context")
    # This temporary lookup never leaves the trusted function or persists.
    captured: dict[tuple[str, str], PrivateCanonicalEvidence] = {}
    report_rows: dict[tuple[str, str], CanonicalReportEvidence] = {}
    rank_order = [] if _arc_semantic_rank_enabled is True and semantic_rank_scope_enabled() else None
    a6_pairs = set()
    a6_tested = 0
    a6_budget_skipped = 0
    a6_test_budget = 0
    try:
        obs = observe_canonical_round(
            es_hits,
            date_from=constraints.event_date.start,
            date_to=constraints.event_date.end,
            term_groups=term_groups,
            effective_terms=effective_terms,
            query_for_snippet=query_for_snippet,
            original_question=constraints.question,
            complete=True,
            private_evidence=captured, private_report_rows=report_rows,
            **({"_private_rank_order": rank_order} if rank_order is not None else {}),
            **({"_arc_deep_a6_scope": _arc_deep_a6_scope, "_private_a6_pairs": a6_pairs}
               if _arc_deep_a6_scope is not None else {}),
            **({"deep_rank_frequency": deep_rank_frequency} if deep_rank_frequency is not None else {}),
        )
        if set(captured) != obs.evidence_source_pairs:
            raise ValueError("incomplete_capture")
        rank_observation = ("not_requested" if not _arc_semantic_rank_enabled else
            "scope_disabled" if rank_order is None else
            "permutation_available" if rank_order and len(rank_order) == len(captured)
            and set(rank_order) == set(captured) else "no_valid_permutation")
        targets = evaluator.targets
        conditional_skips = [0] * len(targets)
        if len(captured) * len(targets) > max_semantic_checks:
            raise ValueError("semantic_checks_over_budget")
        accepted: set[tuple[int, str, str]] = set()
        entities = {i for i, target in enumerate(targets) if target.kind == "entity"}
        facets = {i for i, target in enumerate(targets) if target.kind == "aspect"}
        plan = (_arc_deep_a6_scope[2] if a6_pairs and len(_arc_deep_a6_scope) == 3 else None)
        if (type(plan) is FacetRelaxPlan and plan.initial_zero_only
                and not obs._arc_zero_strict_takeover):
            plan = None
        if a6_pairs and (len(entities) != 1 or not facets
                or (plan is not None and type(plan) is not FacetRelaxPlan)
                or len(a6_pairs) > (MAX_FACET_ADD if plan is not None else 2)):
            raise ValueError("invalid_private_a6_targets")

        def check_pair(pair, *, intended=None):
            private = captured[pair]
            approved_indices = set()
            # Only dynamic A6 candidates have an existing exact mandatory
            # entity + intended-facet AND gate. For a rejected candidate no
            # other positive verdict can authorize any witness. Strict and
            # low-count A6 paths retain their original full assessment.
            conditional = (intended is not None and _arc_a6_conditional_scope is not None
                           and _arc_a6_conditional_scope() is True and a6_scope_live())
            required = (*sorted(entities), intended) if conditional else ()
            order = (*required, *(i for i in range(len(targets)) if i not in required))
            for position, index in enumerate(order):
                if conditional and not a6_scope_live():
                    raise ValueError("a6_current_support_revoked")
                target = targets[index]
                # Private trusted-loop hook receives ONLY a freshly canonical
                # source/evidence pair and exact current target/passage.
                approved = (assessor(target, private) if _pair_assessor is None
                            else _pair_assessor(target, private, pair))
                if type(approved) is not bool:
                    raise ValueError("untrusted_semantic_verdict")
                if approved:
                    approved_indices.add(index)
                elif index in required:
                    if not a6_scope_live():
                        raise ValueError("a6_current_support_revoked")
                    if _arc_a6_conditional_scope() is True:
                        # The existing AND gate will reject this candidate;
                        # skip only callbacks incapable of changing that gate.
                        # Record omitted witness opportunities, not avoided
                        # provider calls (a witness might have been cached).
                        for skipped_index in order[position + 1:]:
                            conditional_skips[skipped_index] += 1
                        return approved_indices
            return approved_indices

        def accept_pair(pair, indices):
            accepted.update((i, *pair) for i in indices)

        def a6_scope_live():
            return hint_scope_enabled() and arc_shadow_enabled("SRAF_ARC_RELAX")

        batch_round = (_BatchRoundState(_batch_assessor, targets, _batch_remaining_calls)
                       if _batch_assessor is not None and a6_pairs else None)

        def check_batch_pairs(pairs, *, optional=False):
            pairs = tuple(sorted(pairs))
            ordered = tuple((pair, captured[pair]) for pair in pairs)
            # Never turn an incomplete original permutation into a valid
            # strict subset order. Only filter a fully verified permutation.
            ranked = ()
            if rank_order and len(rank_order) == len(captured) and set(rank_order) == set(captured):
                membership = set(pairs)
                ranked = tuple(pair for pair in rank_order if pair in membership)
            verdicts = _batch_assessor.assess(targets, ordered,
                **({"_rank_order": ranked, "_rank_live": semantic_rank_scope_enabled} if ranked else {}),
                **({"_round_state": batch_round, "_optional": optional} if batch_round is not None else {}))
            if verdicts is None and optional:
                return None
            if len(verdicts) != len(ordered):
                raise ValueError("incomplete_semantic_batch")
            return tuple((pair, indices) for (pair, _), indices in zip(ordered, verdicts))

        if _batch_assessor is not None and plan is None:
            # Strict rows first. Legacy/low-count candidates retain the
            # same full-target AND gate; insufficient remaining optional
            # allowance is an omission, not a negative semantic verdict.
            for pair, indices in check_batch_pairs(set(captured) - a6_pairs):
                accept_pair(pair, indices)
            a6_test_budget = len(a6_pairs)
            for pair in sorted(a6_pairs):
                if not a6_scope_live():
                    raise ValueError("a6_current_support_revoked")
                result = check_batch_pairs((pair,), optional=True)
                if result is None:
                    a6_budget_skipped = len(a6_pairs) - a6_tested
                    break
                a6_tested += 1
                indices = result[0][1]
                if not a6_scope_live():
                    raise ValueError("a6_current_support_revoked")
                if entities.issubset(indices) and facets.intersection(indices):
                    accept_pair(pair, indices)
        elif plan is None:
            a6_test_budget = len(a6_pairs)
            # Keep the legacy and low-count pilot ordering/behavior unchanged.
            for pair in _ordered_semantic_pairs(captured, rank_order):
                indices = check_pair(pair)
                if pair in a6_pairs:
                    a6_tested += 1
                    if not entities.issubset(indices) or not facets.intersection(indices):
                        continue
                accept_pair(pair, indices)
        else:
            # Recalculate *provisional* support from real prior witnesses plus
            # the current baseline's positive verdicts. Never change the
            # evaluator before the independent canonical replay commits.
            snapshot = evaluator._a6_support_snapshot(previous_round=_arc_deep_a6_scope[1] - 1)
            if snapshot is None or not a6_scope_live():
                raise ValueError("a6_current_support_unavailable")
            prior, min_evidence, min_sources = snapshot
            seen_evidence = [{ev for ev, _ in pairs} for pairs in prior]
            seen_sources = [{src for _, src in pairs} for pairs in prior]

            def record_pair(pair, indices):
                accept_pair(pair, indices)
                for i in indices:
                    seen_evidence[i].add(pair[0])
                    seen_sources[i].add(pair[1])

            def could_help(pair, index):
                return ((len(seen_evidence[index]) < min_evidence
                         and pair[0] not in seen_evidence[index])
                        or (len(seen_sources[index]) < min_sources
                            and pair[1] not in seen_sources[index]))

            # All original canonical passages are assessed, even when
            # coverage is sufficient. Only optional A6 rows can be skipped.
            # Do not truncate the original rank iterator early.
            if _batch_assessor is not None:
                for pair, indices in check_batch_pairs(set(captured) - a6_pairs):
                    record_pair(pair, indices)
            else:
                for pair in _ordered_semantic_pairs(captured, rank_order):
                    if pair not in a6_pairs:
                        record_pair(pair, check_pair(pair))

            # Preserve the full canonical pool for replay. Its size is
            # still bounded by the original all-pair admission cap. The
            # verification allowance is separately capped by the ORIGINAL
            # prior deficit quotas; extra alternatives do not buy more calls.
            a6_test_budget = min(len(a6_pairs), sum(
                max(t.evidence_gap, t.source_gap) for t in plan.targets))
            pending = {}
            tested_per_target = {t.target_index: 0 for t in plan.targets}
            for pair in sorted(a6_pairs):
                text = captured[pair].text
                intended = {t.target_index for t in plan.targets
                            if any(alias_matches(term, text) for term in term_groups[t.axis])}
                if len(intended) != 1 or not intended.issubset(facets):
                    raise ValueError("invalid_private_a6_facet_candidate")
                pending[pair] = next(iter(intended))

            def novel_source(pair, i):
                # Source diversity remains valuable after the minimum is
                # reached, provided the candidate still repairs a deficit.
                return pair[1] not in seen_sources[i]

            while pending:
                if not a6_scope_live():
                    raise ValueError("a6_current_support_revoked")
                useful = [(pair, i) for pair, i in pending.items()
                          if any(could_help(pair, target) for target in entities | {i})]
                if not useful:
                    break
                if a6_tested >= a6_test_budget:
                    a6_budget_skipped = len(useful)
                    break
                # Reallocate unused quota to remaining gaps, balancing
                # attempts by facet and preferring currently novel sources.
                # No per-facet paid quota survives a rejected witness.
                pair, index = min(useful, key=lambda item: (
                    not could_help(item[0], item[1]),
                    tested_per_target[item[1]],
                    not novel_source(item[0], item[1]),
                    item[1], item[0]))
                if _batch_assessor is not None:
                    result = check_batch_pairs((pair,), optional=True)
                    if result is None:
                        # Shared round capacity exhausted; do not buy an
                        # independent quota or count unassessed rows negative.
                        a6_budget_skipped = len(useful)
                        break
                    indices = result[0][1]
                else:
                    indices = check_pair(pair, intended=index)
                del pending[pair]
                a6_tested += 1
                tested_per_target[index] += 1
                if not a6_scope_live():
                    raise ValueError("a6_current_support_revoked")
                if entities.issubset(indices) and index in indices:
                    record_pair(pair, indices)

        if batch_round is not None:
            batch_round.finish()
            if not a6_scope_live():
                raise ValueError("a6_current_support_revoked")

        # A report may consume only a passage actually approved for at least
        # one target. Do not reconstruct it later from raw ES hits.
        selected = tuple(report_rows[pair] for pair in
                         sorted({(ev, src) for _, ev, src in accepted}))
    except Exception:
        raise PrivateSemanticBindingError("private_semantic_verification_failed") from None
    finally:
        # The grant exposes only identities; private text is no longer needed
        # by this bridge once the injected checker has completed.
        captured.clear()
        report_rows.clear()
    witnesses = tuple(
        EvidenceFacetWitness(index, ev, src)
        for index, ev, src in sorted(accepted)
    )
    return CanonicalSemanticGrant(
        observation=obs, witnesses=witnesses, targets=targets,
        _approved=frozenset(accepted), _report_rows=selected,
        _arc_a6_pairs=frozenset(a6_pairs), _arc_a6_tested_count=a6_tested,
        _arc_a6_budget_skipped=a6_budget_skipped, _arc_a6_test_budget=a6_test_budget,
        _arc_a6_conditional_skips=tuple(conditional_skips) if any(conditional_skips) else (),
        _rank_observation=rank_observation,
    )
