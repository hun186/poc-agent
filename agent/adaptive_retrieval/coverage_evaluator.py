"""Isolated, provenance-bound request-wide N-round coverage accounting.

Only canonical topic/date-verified Evidence from observe_canonical_round can
supply identity pairs. An independent TRUSTED semantic verifier must bind a
target (entity / analysis aspect) to each specific Evidence+source identity.
This module cannot itself decide whether raw prose supports an aspect, parse
dates or attest that an ES request fetched all planned branches.

No ES, LLM, SQL, API, network, filesystem, checkpoint or DOCX operations.
Never publish targets or internal SHA digests through safe_audit(). Not wired
into the live SRAF API or ReportJobWorker.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock
from typing import Callable

from agent.es.evidence_core.arc_relax_shadow import FacetRelaxPlan, FacetRelaxTarget
from agent.es.evidence_core.text_norm import normalize_for_match
from .contracts import QueryConstraints, _bounded_text
from .evidence_ledger import CanonicalReportEvidence, RoundObservation, MAX_EVIDENCE, MAX_ROUNDS


@dataclass(frozen=True)
class CoverageTarget:
    """Server-owned entity or question aspect; labels are PRIVATE."""
    kind: str
    label: str

    def __post_init__(self) -> None:
        if self.kind not in ("entity", "aspect"):
            raise ValueError("invalid_coverage_target")
        _bounded_text(self.label, limit=120)


@dataclass(frozen=True)
class EvidenceFacetWitness:
    """Trusted assessor proposal bound to one canonical Evidence/source pair."""
    target_index: int
    evidence_digest: str
    source_digest: str

    def __post_init__(self) -> None:
        if (type(self.target_index) is not int
                or not 0 <= self.target_index < 8
                or any(type(value) is not str or len(value) != 64
                       or any(c not in "0123456789abcdef" for c in value)
                       for value in (self.evidence_digest, self.source_digest))):
            raise ValueError("invalid_coverage_witness")


@dataclass(frozen=True)
class CoverageAssessment:
    """Private assessment for a FUTURE trusted coordinator/worker bridge."""
    round_number: int
    missing_aspects: tuple[str, ...]
    coverage_sufficient: bool
    request_wide_attested: bool
    result_incomplete: bool
    verified_evidence: int
    verified_sources: int
    required_targets: int
    # Private ordered deficits, aligned with missing_aspects (not target IDs).
    # Never persisted or included in safe_audit. Legacy constructors abstain.
    missing_target_deficits: tuple[tuple[int, int], ...] = field(
        default=(), repr=False, compare=False)

    def safe_audit(self) -> dict[str, int | bool | str]:
        """Expose counts only; no target text, evidence keys or source IDs."""
        return {
            "schema": "sraf_nround_coverage_provenance_v1",
            "round": self.round_number,
            "required_targets": self.required_targets,
            "missing_targets": len(self.missing_aspects),
            "coverage_sufficient": self.coverage_sufficient,
            "request_wide_attested": self.request_wide_attested,
            "result_incomplete": self.result_incomplete,
            "verified_evidence": self.verified_evidence,
            "verified_sources": self.verified_sources,
            "semantic_verifier": "EXTERNAL_TRUSTED_CALLBACK",
            "live_job": "NOT_INTEGRATED",
        }


class RequestWideCoverageEvaluator:
    """Bounded cross-round de-duplication for trusted semantic Evidence witnesses.

    The caller must verify:
    1) QueryConstraints really represent authorized original user constraints.
    2) The complete observation corresponds to ALL intended ES queries/pages.
    3) semantic_verifier independently checks the private text's *meaning*
       for the supplied (target, evidence digest, source digest). This module
       checks canonical identity membership but has no text/meaning access.
    Any unavailable attestation fails closed, never infers sufficient coverage
    from hit counts, model guesses, duplicate passages or single sources.
    """

    def __init__(
        self, *,
        constraints: QueryConstraints,
        target_aspects: tuple[str, ...],
        min_evidence_per_target: int = 2,
        min_sources_per_target: int = 2,
    ) -> None:
        if (type(constraints) is not QueryConstraints
                or type(target_aspects) is not tuple
                or len(target_aspects) > 8
                or type(min_evidence_per_target) is not int
                or type(min_sources_per_target) is not int
                or not 1 <= min_evidence_per_target <= 20
                or not 1 <= min_sources_per_target <= 10):
            raise ValueError("invalid_coverage_policy")
        targets = (
            tuple(CoverageTarget("entity", text)
                  for text in constraints.required_entities)
            + tuple(CoverageTarget("aspect", text) for text in target_aspects)
        )
        if not targets or len(targets) > 8:
            raise ValueError("invalid_coverage_targets")
        folded = [(t.kind, t.label.casefold()) for t in targets]
        if len(folded) != len(set(folded)):
            raise ValueError("duplicate_coverage_target")
        self._constraints = constraints
        self._targets = targets
        self._min_evidence = min_evidence_per_target
        self._min_sources = min_sources_per_target
        self._support: dict[int, set[tuple[str, str]]] = {
            index: set() for index in range(len(targets))
        }
        self._rounds = 0
        self._failed = False
        self._failure_reason = "NONE"
        self._lock = Lock()
        self._last: CoverageAssessment | None = None

    @property
    def targets(self) -> tuple[CoverageTarget, ...]:
        """PRIVATE worker-only target names; not a public audit."""
        return self._targets

    def assess_round(
        self, *,
        round_number: int,
        observation: RoundObservation,
        witnesses: tuple[EvidenceFacetWitness, ...],
        semantic_verifier: Callable[[CoverageTarget, EvidenceFacetWitness], bool] | None,
        request_wide_attested: bool,
    ) -> CoverageAssessment:
        """Append one complete round; never mutate on rejected semantic claims."""
        with self._lock:
            if (self._failed or type(round_number) is not int
                    or round_number != self._rounds + 1
                    or round_number > MAX_ROUNDS
                    or type(observation) is not RoundObservation
                    or type(witnesses) is not tuple
                    or len(witnesses) > MAX_EVIDENCE
                    or type(request_wide_attested) is not bool):
                raise ValueError("invalid_coverage_round")
            if not observation.complete or not request_wide_attested:
                self._failed = True
                self._failure_reason = "ROUND_INCOMPLETE_OR_UNATTESTED"
                result = CoverageAssessment(
                    round_number, tuple(t.label for t in self._targets),
                    False, False, True, 0, 0, len(self._targets),
                )
                self._last = result
                return result
            if witnesses and not callable(semantic_verifier):
                self._failed = True
                self._failure_reason = "SEMANTIC_VERIFIER_MISSING"
                raise ValueError("semantic_verifier_required")
            proposed: dict[int, set[tuple[str, str]]] = {
                i: set(pairs) for i, pairs in self._support.items()
            }
            seen: set[EvidenceFacetWitness] = set()
            try:
                for witness in witnesses:
                    if (type(witness) is not EvidenceFacetWitness
                            or witness.target_index >= len(self._targets)
                            or (witness.evidence_digest, witness.source_digest)
                            not in observation.evidence_source_pairs):
                        raise ValueError("unverified_coverage_provenance")
                    if witness in seen:
                        continue
                    seen.add(witness)
                    valid = semantic_verifier(
                        self._targets[witness.target_index], witness)
                    if valid is not True and valid is not False:
                        raise ValueError("unverified_coverage_semantics")
                    if valid:
                        proposed[witness.target_index].add(
                            (witness.evidence_digest, witness.source_digest))
            except Exception:
                self._failed = True
                self._failure_reason = "SEMANTIC_OR_PROVENANCE_REJECTED"
                raise ValueError("coverage_verification_failed") from None
            missing: list[str] = []
            deficits: list[tuple[int, int]] = []
            for index, target in enumerate(self._targets):
                pairs = proposed[index]
                evidence_gap = max(0, self._min_evidence - len({e for e, _ in pairs}))
                source_gap = max(0, self._min_sources - len({src for _, src in pairs}))
                if evidence_gap or source_gap:
                    missing.append(target.label)
                    deficits.append((evidence_gap, source_gap))
            all_evidence = {
                evid for pairs in proposed.values() for evid, _ in pairs
            }
            all_sources = {
                source for pairs in proposed.values() for _, source in pairs
            }
            assessment = CoverageAssessment(
                round_number, tuple(missing), not missing, True, False,
                len(all_evidence), len(all_sources), len(self._targets),
                missing_target_deficits=tuple(deficits),
            )
            self._support = proposed
            self._last = assessment
            self._rounds += 1
            return assessment

    def _a6_support_snapshot(self, *, previous_round):
        """Private immutable prior semantic support; no provisional mutation."""
        with self._lock:
            last = self._last
            pristine = (type(previous_round) is int and previous_round == 0
                        and self._rounds == 0 and last is None
                        and not any(self._support.values()))
            if (self._failed or not (pristine or (
                    last is not None and not last.coverage_sufficient
                    and last.request_wide_attested and not last.result_incomplete
                    and type(previous_round) is int
                    and last.round_number == previous_round and self._rounds == previous_round))):
                return None
            return (tuple(frozenset(self._support[i]) for i in range(len(self._targets))),
                    self._min_evidence, self._min_sources)

    def _a6_facet_plan(self, *, previous_round, groups, source_keys, row_capacity):
        """Allocate from attested prior support, or pristine round-zero deficits."""
        with self._lock:
            last = self._last
            initial = (type(previous_round) is int and previous_round == 0
                       and self._rounds == 0 and last is None
                       and not any(self._support.values()))
            prior_valid = (type(previous_round) is int and previous_round > 0
                           and last is not None and not last.coverage_sufficient
                           and last.request_wide_attested and not last.result_incomplete
                           and last.round_number == previous_round
                           and self._rounds == previous_round)
            if (self._failed or not (initial or prior_valid)
                    or type(groups) is not list or not 3 <= len(groups) <= 16
                    or type(source_keys) is not tuple or len(source_keys) > 1000
                    or type(row_capacity) is not int or not 1 <= row_capacity <= 2048
                    or len(self._constraints.required_entities) != 1):
                return None
            axes = [{normalize_for_match(term) for term in group} for group in groups]
            anchor = normalize_for_match(self._constraints.required_entities[0])
            anchor_axes = [i for i, group in enumerate(axes) if anchor in group]
            if len(anchor_axes) != 1:
                return None
            targets = []
            for index, target in enumerate(self._targets):
                if target.kind != "aspect":
                    continue
                label = normalize_for_match(target.label)
                mapped = [i for i, group in enumerate(axes) if label and label in group]
                if len(mapped) != 1 or mapped[0] == anchor_axes[0]:
                    continue
                pairs = self._support[index]
                evidence_gap = max(0, self._min_evidence - len({ev for ev, _ in pairs}))
                known_sources = {src for _, src in pairs}
                source_gap = max(0, self._min_sources - len(known_sources))
                if evidence_gap or source_gap:
                    targets.append(FacetRelaxTarget(
                        mapped[0], index, evidence_gap, source_gap,
                        frozenset(i for i, key in enumerate(source_keys) if key not in known_sources)))
            # Ambiguous many-to-one mappings do not establish a facet axis.
            unique = tuple(t for t in targets if sum(x.axis == t.axis for x in targets) == 1)
            if not unique:
                return None
            if initial and len(unique) != sum(t.kind == "aspect" for t in self._targets):
                return None
            ordered = tuple(sorted(unique, key=lambda t: (-t.source_gap, -t.evidence_gap, t.axis)))
            return FacetRelaxPlan(
                ordered, row_capacity,
                prior_entity_supported=bool(self._support[0]),
                initial_zero_only=initial)

    def _select_report_rows(self, rows, *, completed_rounds):
        """Private A5 bounded reduction, never modify the witness ledger.

        Only consider a complete, sufficient assessment and the entire exact
        approved pair set. Keep each target/source/temporal/quality signature,
        all source identities and each target's distinct evidence/source
        minima. Distinct prose may still carry distinct nuance; this is a
        conservative coverage pilot, not semantic equivalence or truth proof.
        """
        with self._lock:
            last = self._last
            if (self._failed or last is None or not last.coverage_sufficient
                    or not last.request_wide_attested or last.result_incomplete
                    or last.missing_aspects or type(completed_rounds) is not int
                    or last.round_number != completed_rounds
                    or type(rows) is not tuple or not 40 <= len(rows) <= 120
                    or any(type(row) is not CanonicalReportEvidence for row in rows)):
                return rows
            support = self._support
            by_pair = {}
            for index, pairs in support.items():
                for pair in pairs:
                    by_pair.setdefault(pair, set()).add(index)
            if len(by_pair) != len(rows) or set(by_pair) != {row.pair for row in rows}:
                return rows
            if len({row.pair[1] for row in rows}) < 8:
                return rows
            # Keep at least one exact signature, in the established row
            # order. Do not merge time buckets, Event IDs, source identities,
            # or differently supported targets, and never replace a strong
            # witness with a weak or differently matched one.
            seen = set()
            keep = []
            removed = 0
            limit = min(len(rows) // 4, len(rows) - 20)
            for row in rows:
                p = row.passage
                signature = (row.pair[1], row.doc_id, row.title, row.subject,
                             p.date_iso, p.matched_event_times, p.event_ids,
                             row.structured, row.weak, row.scope, row.group_hits,
                             row.match_policy, tuple(sorted(by_pair[row.pair])))
                if signature in seen and removed < limit:
                    removed += 1
                    continue
                seen.add(signature)
                keep.append(row)
            if not removed:
                return rows
            retained = {row.pair for row in keep}
            for pairs in support.values():
                selected = pairs & retained
                if (len({ev for ev, _ in selected}) < self._min_evidence
                        or {src for _, src in selected} != {src for _, src in pairs}
                        or len({src for _, src in selected}) < self._min_sources):
                    return rows
            return tuple(keep)

    def _facet_counts_for_round(self, number):
        """Private count-only snapshot in immutable evaluator target order."""
        with self._lock:
            last = self._last
            if (type(number) is not int or not 0 <= number <= MAX_ROUNDS
                    or self._failed or self._rounds != number):
                return None
            if number == 0:
                if last is not None or any(self._support.values()):
                    return None
            elif (last is None or last.round_number != number
                    or not last.request_wide_attested or last.result_incomplete):
                return None
            rows = []
            for i in range(len(self._targets)):
                pairs = self._support[i]
                evidence = len({e for e, _ in pairs})
                sources = len({s for _, s in pairs})
                rows.append((evidence, sources, max(0, self._min_evidence - evidence),
                             max(0, self._min_sources - sources)))
            return tuple(rows)

    def _deficit_total_for_round(self, number):
        """Private bounded count, including partial facet progress."""
        with self._lock:
            last = self._last
            if (self._failed or last is None or last.round_number != number
                    or not last.request_wide_attested or last.result_incomplete
                    or len(last.missing_target_deficits) != len(last.missing_aspects)):
                return None
            return sum(a + b for a, b in last.missing_target_deficits)

    def safe_audit(self) -> dict[str, int | bool | str]:
        with self._lock:
            if self._last is None:
                result: dict[str, int | bool | str] = {
                    "schema": "sraf_nround_coverage_provenance_v1",
                    "round": 0,
                    "required_targets": len(self._targets),
                    "missing_targets": len(self._targets),
                    "coverage_sufficient": False,
                    "request_wide_attested": False,
                    "result_incomplete": True,
                    "verified_evidence": 0,
                    "verified_sources": 0,
                    "semantic_verifier": "EXTERNAL_TRUSTED_CALLBACK",
                    "live_job": "NOT_INTEGRATED",
                }
            else:
                result = self._last.safe_audit()
            # A prior successful round must NOT conceal an aborted later
            # semantic/provenance verification. Keep previous counts for
            # diagnostics but NEVER present stale sufficiency as current proof.
            result["failed_closed"] = self._failed
            result["failure_reason"] = self._failure_reason
            if self._failed:
                result["coverage_sufficient"] = False
                result["request_wide_attested"] = False
                result["result_incomplete"] = True
                result["missing_targets"] = len(self._targets)
            return result
