"""Private pre-round handoff read gate, not an active retrieval or model grant.

The callbacks are trusted server composition only. A future runtime must bind
them to current document authorization and a fresh canonical source rebuild;
no archived content is passed to either callback. No default permissive policy.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Callable

from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
from agent.es.ordinary_scope_receipt import _canonical_row
from api.services.report_job_store import ADAPTIVE_OWNER_BINDING, ReportJob, ReportJobStore
from api.services.report_job_service import normalized_hash
from api.services.sraf_adaptive_job_runtime import AdaptiveJobIntent
from api.services.sraf_deep_scope_policy import DeepScopePolicy
from api.services.sraf_handoff_archive import HandoffArchive, MAX_ROWS, MAX_CONTENT_BYTES


class ClaimedHandoffDenied(ValueError):
    """Current job, lease or account/scope is no longer verified."""


@dataclass(frozen=True, repr=False)
class RevalidatedHandoff:
    archive: HandoffArchive
    sources_checked: int
    rows_checked: int


def _handoff_guards(store, checkpoint, job, lease, policy, intent, check_document):
    def live():
        try:
            if (not checkpoint.verify_preparation_lease(store, job, lease)
                    or store.get(job.job_id) != job
                    or not policy.check_question_branches(job, intent.constraints, ("CANONICAL_MAIN",))
                    or not all(policy.check_owner_index(job, i) is True
                               for i in intent.constraints.allowed_indexes)):
                raise ValueError
        except Exception:
            raise ClaimedHandoffDenied("handoff_claim_denied") from None

    def authorized(index, document):
        live()
        try:
            permitted = check_document(job, index, document) is True
        except Exception:
            permitted = False
        live()
        return permitted

    return live, authorized


def read_revalidated_handoff(
    *, store: ReportJobStore, checkpoint: NroundCheckpointStore,
    job: ReportJob, lease: str, policy: DeepScopePolicy,
    check_document: Callable[[ReportJob, str, str], bool],
    rebuild_source: Callable[[ReportJob, AdaptiveJobIntent, str, str],
                             tuple[tuple[int | None, bytes], ...]] | None = None,
    rebuild_batch: Callable[..., dict] | None = None,
) -> RevalidatedHandoff | None:
    """Return a verified content candidate only before round one.

    None means unavailable or no exact fresh match, NOT sufficient Evidence.
    Lost claim/account/scope raises; a caller must not silently continue with
    the same revoked claim. Exact canonical row equality is not proof of ES
    version identity; rebuild and document policy must be independently bound.
    No source/model egress grant, LLM call, or reuse into the ledger here.
    """
    if (type(store) is not ReportJobStore or type(checkpoint) is not NroundCheckpointStore
            or type(job) is not ReportJob or type(policy) is not DeepScopePolicy
            or not callable(check_document)
            or (rebuild_source is None) == (rebuild_batch is None)
            or (rebuild_source is not None and not callable(rebuild_source))
            or (rebuild_batch is not None and not callable(rebuild_batch))):
        raise ClaimedHandoffDenied("handoff_claim_denied")
    try:
        intent = AdaptiveJobIntent.from_options(job.options, job.prompt)
        binding = job.metadata[ADAPTIVE_OWNER_BINDING]
        if job.request_hash != normalized_hash({
            "prompt": job.prompt, "filename": job.filename, "session_id": None,
            "model": job.model, "options": job.options, "metadata": job.metadata,
        }):
            raise ValueError
    except Exception:
        raise ClaimedHandoffDenied("handoff_claim_denied") from None

    live, authorized = _handoff_guards(store, checkpoint, job, lease, policy, intent, check_document)

    live()
    archive = store._read_handoff_archive(job_id=job.job_id, owner_id=job.owner_id,
                                          owner_binding=binding)
    live()
    if archive is None:
        return None
    try:
        data = json.loads(archive.raw)
        expected = {}
        for row in data["rows"]:
            key = (row["index"], row["id"])
            expected.setdefault(key, set()).add((row["block"], row["digest"]))
        if not 0 < len(expected) <= 128:
            return None
    except Exception:
        return None

    batch_rows = None
    if rebuild_batch is not None:
        # Check every document before and after the batch; the trusted adapter
        # must additionally use the passed guards immediately around each IO.
        for index, document in expected:
            if not authorized(index, document):
                return None
        try:
            batch_rows = rebuild_batch(job, intent, tuple(expected), live, authorized)
        except ClaimedHandoffDenied:
            raise
        except Exception:
            live()
            return None
        live()
        if type(batch_rows) is not dict or set(batch_rows) != set(expected):
            return None
    total_rows = total_bytes = 0
    for (index, document), wanted in expected.items():
        if not authorized(index, document):
            return None
        try:
            rebuilt = (batch_rows[(index, document)] if batch_rows is not None
                       else rebuild_source(job, intent, index, document))
        except Exception:
            live()
            return None
        live()
        if not authorized(index, document):
            return None
        try:
            if type(rebuilt) is not tuple or not 0 < len(rebuilt) <= MAX_ROWS:
                return None
            actual = set()
            for pair in rebuilt:
                if type(pair) is not tuple or len(pair) != 2:
                    return None
                block, raw = pair
                if ((block is not None and (type(block) is not int or block < 0))
                        or type(raw) is not bytes or not 0 < len(raw) <= MAX_CONTENT_BYTES):
                    return None
                total_rows += 1
                total_bytes += len(raw)
                if total_rows > MAX_ROWS or total_bytes > MAX_CONTENT_BYTES:
                    return None
                if _canonical_row(json.loads(raw)) != raw:
                    return None
                entry = (block, sha256(raw).hexdigest())
                if entry in actual:
                    return None
                actual.add(entry)
            if actual != wanted:
                return None
        except Exception:
            return None

    # Recheck each document after the whole bounded rebuild, then check
    # persisted bytes again. No lock spans external callbacks.
    for index, document in expected:
        if not authorized(index, document):
            return None
    reread = store._read_handoff_archive(job_id=job.job_id, owner_id=job.owner_id,
                                         owner_binding=binding)
    live()
    if reread != archive:
        return None
    return RevalidatedHandoff(archive, len(expected), total_rows)


def read_canonical_handoff(
    *, store, checkpoint, job, lease, policy, check_document, client, budget,
):
    """Private opt-in bridge from verified archive to fresh canonical rows.

    Use the concrete targeted adapter, never a caller-provided projection.
    Discard staged rows on any failed archive/claim/content check. Returning
    candidates grants no model egress, completed round, semantic verdict,
    coverage or report readiness. The current runner does not call this.
    """
    from api.services.sraf_handoff_es_rebuild import TargetedHandoffRebuild

    rebuild = TargetedHandoffRebuild(client=client, budget=budget, _collect_projection=True)
    verified = None
    try:
        verified = read_revalidated_handoff(
            store=store, checkpoint=checkpoint, job=job, lease=lease, policy=policy,
            check_document=check_document, rebuild_batch=rebuild)
    finally:
        projection = rebuild._take_projection()
    if verified is None or projection is None:
        return None
    observed = projection.observation
    if (observed.complete or observed.parser_output_rows != verified.rows_checked
            or len(observed.candidate_sources) != verified.sources_checked
            or not observed.evidence_source_pairs
            or {pair for pair, _ in projection.passages} != observed.evidence_source_pairs
            or {row.pair for row in projection.report_rows} != observed.evidence_source_pairs):
        return None
    return projection


@dataclass(frozen=True, repr=False)
class HandoffReuseContext:
    """Explicit trusted runner composition, never derived from Job or HTTP.

    check_model must independently attest the same concrete model/revision,
    destination and configuration, not merely an equal display name.
    """
    policy: DeepScopePolicy
    check_document: Callable[..., bool]
    model_id: str
    check_model: Callable[..., bool]


def _passage_digest(passage):
    from agent.adaptive_retrieval.evidence_ledger import _digest
    return _digest((passage.text, passage.date_iso,
                    passage.matched_event_times, passage.event_ids))


@dataclass(frozen=True, repr=False)
class HandoffFacetAdvisory:
    """Private preliminary semantic support, not request-wide sufficiency."""
    targets: tuple
    witnesses: tuple
    missing_targets: tuple[int, ...]
    batches: int
    _model_id: str
    _archive_digest: str
    _source_map: tuple
    _passage_digests: tuple

    def _positive_targets(self, targets, row, concrete, model_id):
        # No negative verdicts and no partial target-label matching.
        if (model_id != self._model_id or targets != self.targets
                or type(row) is not tuple or len(row) != 2):
            return frozenset()
        pair, passage = row
        if (dict(self._source_map).get(pair[1]) != concrete
                or dict(self._passage_digests).get(pair) != _passage_digest(passage)):
            return frozenset()
        return frozenset(w.target_index for w in self.witnesses
                         if (w.evidence_digest, w.source_digest) == pair)

    def safe_audit(self):
        return {"targets": len(self.targets), "positive_witnesses": len(self.witnesses),
                "missing_targets": len(self.missing_targets), "model_batches": self.batches,
                "request_wide_attested": False, "coverage_sufficient": False}


def assess_claimed_handoff(
    *, store, checkpoint, job, lease, policy, check_document, client, budget,
    limits, model_id, authorize_batch, call_batch,
    min_evidence_per_target=2, min_sources_per_target=2,
):
    """Optional bounded pre-round assessment of freshly revalidated candidates.

    The trusted runtime must supply the actual model/destination permission
    and exact batch egress gate. No implicit model selection, retry, caching,
    coverage/ledger mutation, or authorization inferred from candidate counts.
    The caller may NOT interpret zero missing targets as report readiness.
    """
    from agent.adaptive_retrieval.coverage_evaluator import (
        EvidenceFacetWitness, RequestWideCoverageEvaluator)
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
    from agent.adaptive_retrieval.semantic_batch import (
        SemanticBatchLimits, SYSTEM_PROMPT, plan_semantic_batches, validate_semantic_batch)

    if (type(budget) is not RequestAdmissionBudget or type(limits) is not SemanticBatchLimits
            or type(model_id) is not str or not 0 < len(model_id) <= 128
            or model_id != model_id.strip() or not callable(authorize_batch)
            or not callable(call_batch) or not callable(check_document)
            or type(store) is not ReportJobStore or type(checkpoint) is not NroundCheckpointStore
            or type(job) is not ReportJob or type(policy) is not DeepScopePolicy):
        raise ClaimedHandoffDenied("handoff_semantic_context_denied")
    intent = AdaptiveJobIntent.from_options(job.options, job.prompt)
    evaluator = RequestWideCoverageEvaluator(
        constraints=intent.constraints, target_aspects=intent.target_aspects,
        min_evidence_per_target=min_evidence_per_target, min_sources_per_target=min_sources_per_target)
    live, authorized = _handoff_guards(store, checkpoint, job, lease, policy, intent, check_document)
    live()
    if not budget.remaining_handoff_semantic_calls():
        return None
    def current_archive():
        return store._read_handoff_archive(
            job_id=job.job_id, owner_id=job.owner_id,
            owner_binding=job.metadata[ADAPTIVE_OWNER_BINDING])
    archive = current_archive()
    if archive is None:
        return None
    candidate = read_canonical_handoff(store=store, checkpoint=checkpoint, job=job,
        lease=lease, policy=policy, check_document=check_document, client=client, budget=budget)
    if candidate is None:
        return None
    sources = dict(candidate.source_map)
    rows = tuple(sorted(candidate.passages, key=lambda item: item[0]))
    targets = evaluator.targets
    if (set(sources) != candidate.observation.candidate_sources or not rows
            or len(rows) > MAX_ROWS or len(rows) * len(targets) > 512):
        return None
    # All planned payloads must fit before any model callback. A failed or
    # incomplete batch invalidates the entire advisory, not just its misses.
    try:
        batches = plan_semantic_batches(targets, tuple(row[1] for row in rows), limits)
    except Exception:
        return None
    if not batches or len(batches) > budget.remaining_handoff_semantic_calls():
        return None

    def check(batch, selected, concrete):
        live()
        snap = budget.snapshot()
        if (snap.remaining_seconds <= snap.generation_reserve_seconds
                or current_archive() != archive
                or not all(authorized(*source) for source in concrete)):
            return False
        try:
            permitted = authorize_batch(job, model_id, batch, selected, concrete, SYSTEM_PROMPT) is True
        except Exception:
            permitted = False
        live()
        snap = budget.snapshot()
        return (permitted and snap.remaining_seconds > snap.generation_reserve_seconds
                and current_archive() == archive
                and all(authorized(*source) for source in concrete))

    accepted = set()
    checked = []
    for batch in batches:
        first = batch.first_id - 1
        selected = rows[first:first + batch.count]
        concrete = tuple(sorted({sources[pair[1]] for pair, _ in selected}))
        if not check(batch, selected, concrete):
            return None
        timeout = budget.claim_handoff_semantic_call()
        if not timeout:
            return None
        try:
            raw = call_batch(model_id, batch.prompt, system_prompt=SYSTEM_PROMPT, timeout=timeout)
            verdicts = validate_semantic_batch(raw, batch)
        except Exception:
            live()
            return None
        if not check(batch, selected, concrete):
            return None
        for (pair, _), indices in zip(selected, verdicts):
            accepted.update((i, *pair) for i in indices)
        checked.append((batch, selected, concrete))
    for batch, selected, concrete in checked:
        if not check(batch, selected, concrete):
            return None
    missing = tuple(i for i in range(len(targets))
                    if len({e for t, e, s in accepted if t == i}) < min_evidence_per_target
                    or len({s for t, e, s in accepted if t == i}) < min_sources_per_target)
    live()
    return HandoffFacetAdvisory(targets, tuple(EvidenceFacetWitness(*item)
                                            for item in sorted(accepted)), missing, len(batches),
                               model_id, archive.digest, tuple(sources.items()),
                               tuple((pair, _passage_digest(passage)) for pair, passage in rows))
