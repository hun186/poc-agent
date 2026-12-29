"""Trusted entrypoint joining the safety gates of a claimed N-round Job.

The trusted ReportJobWorker claims through ReportJobStore. Admission registers
the corresponding NroundCheckpointStore sidecar before the worker invokes this
entrypoint. Direct API, Scheduler and OpenWebUI callers have no claim authority.

This helper binds:
  - same-file real SQLite ReportJob and N-round checkpoint;
  - current claimed Job owner/status/original question revalidation;
  - per-owner index/whole-question single-query authorization;
  - atomic sidecar lease issuance and lease-scoped monotonic progress;
  - bounded ES PIT -> canonical Evidence -> semantic witness -> N-round Planner;
  - lease-scoped failure cleanup, never global interrupt.

The internal publication path produces an owner-bound Job DOCX and revalidates
the persisted claim before exporting.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from time import perf_counter, perf_counter_ns
from pathlib import Path
from typing import Any, Callable

from config.report_evidence import (
    DEEP_REPORT_PROMPT_CHARS, legacy_deep_report_evidence_limit, report_evidence_limit,
)
from api.services.report_job_store import ADAPTIVE_OWNER_BINDING, ReportJob, ReportJobStore
from api.services.sraf_nround_claimed_job_scope import (
    PersistedClaimedNroundJobScope,
)
from agent.arc_mode import arc_shadow_enabled
from agent.utils.report_evidence_selection import DeepReportCapacityError
from agent.adaptive_retrieval.arc_deep_planner_hint import hint_scope_enabled
from agent.adaptive_retrieval.contracts import QueryConstraints
from agent.adaptive_retrieval.coordinator import AdaptiveRequestCoordinator
from agent.adaptive_retrieval.coverage_evaluator import (
    CoverageTarget, RequestWideCoverageEvaluator,
)
from agent.adaptive_retrieval.evidence_ledger import PrivateCanonicalEvidence
from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
from agent.adaptive_retrieval.trusted_execution_loop import (
    TrustedNroundExecutionResult, run_trusted_nround,
)


_LOG = logging.getLogger("sraf.arc.deep_report_selection")


class ClaimedNroundJobExecutionError(ValueError):
    """Sanitized error; never expose Job, ES, LLM or SQLite details."""


@dataclass(frozen=True)
class ClaimedNroundRetrieval:
    """Private retrieved results; no external report/Word permission."""

    _private_result: TrustedNroundExecutionResult = field(repr=False)
    _checkpoint_revision: int = field(repr=False)
    _generate: Callable[[], dict[str, Any]] | None = field(default=None, repr=False)
    _publish: Callable[[Path], None] | None = field(default=None, repr=False)

    def generate_and_publish_word(self, reports_root: Path) -> None:
        """Trusted Worker-only, one-shot synthesis and canonical Job publication."""
        if self._publish is None:
            raise ClaimedNroundJobExecutionError("nround_word_not_admitted")
        self._publish(reports_root)

    def generate_report(self) -> dict[str, Any]:
        """Internal bound synthesis; no API/Worker switch or artifact grant."""
        if self._generate is None:
            raise ClaimedNroundJobExecutionError("nround_report_not_admitted")
        return self._generate()

    @property
    def private_result(self) -> TrustedNroundExecutionResult:
        """Accessible only inside the future trusted reporting Worker."""
        return self._private_result

    def safe_audit(self) -> dict[str, int | str | bool]:
        """Retrieval-handoff snapshot only, never current persisted Job status."""
        audit = self._private_result.safe_audit()
        return {
            "schema": "sraf_nround_claimed_job_runner_v1",
            "rounds_completed": int(audit["rounds_completed"]),
            "pages_completed": int(audit["pages_completed"]),
            "terminal_reason": str(audit["terminal_reason"]),
            "checkpoint_revision": self._checkpoint_revision,
            "report_job": "NOT_FINALIZED",
            "word_generated": False,
            "word_download_authorized": False,
            "live_acceptance": "NOT_TESTED",
        }


def execute_claimed_nround_job(
    *,
    report_store: ReportJobStore,
    checkpoint_store: NroundCheckpointStore,
    claimed_job: ReportJob,
    coordinator: AdaptiveRequestCoordinator,
    constraints: QueryConstraints,
    evaluator: RequestWideCoverageEvaluator,
    authorized_indexes: tuple[str, ...],
    es_client: Any,
    semantic_assessor: Callable[[CoverageTarget, PrivateCanonicalEvidence], bool],
    check_owner_index: Callable[[ReportJob, str], bool],
    check_question_branches: Callable[
        [ReportJob, QueryConstraints, tuple[str, ...]], bool
    ],
    query_for_snippet: str,
    max_rounds: int = 8,
    page_size: int = 50,
    max_pages: int = 20,
    request_timeout_seconds: int = 20,
    max_semantic_checks_per_round: int = 512,
    report_call: Callable[..., str] | None = None,
    report_model_id: str | None = None,
    _report_prompt_bytes: Callable[[str], int] | None = None,
    check_frequency_scope: Callable[[ReportJob, QueryConstraints], bool] | None = None,
    check_review_egress: Callable[[ReportJob, QueryConstraints, str, tuple[str, ...], str, str, bool | str], bool] | None = None,
    _prepare_initial: Callable[[Callable[[], bool]], tuple[AdaptiveRequestCoordinator, Any]] | None = None,
    _batch_limits: SemanticBatchLimits | None = None,
    _batch_authorize: Callable[..., bool] | None = None,
    _batch_call: Callable[..., str] | None = None,
    _handoff_context=None,
    _eta_capture=None,
) -> ClaimedNroundRetrieval:
    """Run an explicitly claimed and pre-registered N-round sidecar job.

    Callers are responsible for REAL principal/index RBAC, authorized
    original QueryConstraints, multi-branch coverage and semantic verifier.
    Never pass a model-supplied ReportJob or dummy always-True policies to
    a production Worker. No live activation is performed by this function.
    """
    if _handoff_context is not None:
        # Keep lazy imports outside the execution guard: dependency failures
        # are programming errors, not sanitized job execution failures.
        from api.services.sraf_claimed_handoff import HandoffReuseContext, assess_claimed_handoff
        from api.services.sraf_deep_scope_policy import DeepScopePolicy

    from api.services.sraf_worker_timing_capture import DeepWorkerTimingCapture
    timing = _eta_capture if type(_eta_capture) is DeepWorkerTimingCapture else None
    lease: str | None = None
    job_started = perf_counter_ns()
    preparation_elapsed_ms = 0
    try:
        if (type(report_store) is not ReportJobStore
                or type(checkpoint_store) is not NroundCheckpointStore
                or type(claimed_job) is not ReportJob
                or type(coordinator) is not AdaptiveRequestCoordinator
                or type(constraints) is not QueryConstraints
                or type(evaluator) is not RequestWideCoverageEvaluator
                or (_batch_limits is None and not callable(semantic_assessor))
                or (_batch_limits is None and (_batch_authorize is not None or _batch_call is not None))
                or (_batch_limits is not None and (type(_batch_limits) is not SemanticBatchLimits
                    or semantic_assessor is not None or not callable(_batch_authorize)
                    or not callable(_batch_call)))
                or (report_call is not None and not callable(report_call))
                or (_report_prompt_bytes is not None and (not callable(_report_prompt_bytes)
                    or not report_model_id or not callable(report_call)))
                or (report_model_id is not None and (not callable(report_call)
                    or type(report_model_id) is not str or not 1 <= len(report_model_id) <= 128
                    or report_model_id != report_model_id.strip()))
                or (_prepare_initial is not None and (not callable(_prepare_initial)
                    or es_client is not None))
                or not callable(check_owner_index)
                or not callable(check_question_branches)
                or (check_frequency_scope is not None and not callable(check_frequency_scope))
                or (check_review_egress is not None and not callable(check_review_egress))
                or checkpoint_store.db_path.resolve() !=
                   report_store.db_path.resolve()):
            raise ClaimedNroundJobExecutionError("invalid_claimed_job_context")

        if _handoff_context is not None:
            if (type(_handoff_context) is not HandoffReuseContext
                    or type(_handoff_context.policy) is not DeepScopePolicy
                    or check_owner_index != _handoff_context.policy.check_owner_index
                    or check_question_branches != _handoff_context.policy.check_question_branches
                    or not callable(_handoff_context.check_document)
                    or not callable(_handoff_context.check_model)
                    or type(_handoff_context.model_id) is not str
                    or not 0 < len(_handoff_context.model_id) <= 128
                    or _handoff_context.model_id != _handoff_context.model_id.strip()
                    or _prepare_initial is not None
                    or _batch_limits is None
                    or coordinator._arc_deep_semantic_reuse_enabled is not True):
                raise ClaimedNroundJobExecutionError("handoff_runtime_unverified")

        scope = PersistedClaimedNroundJobScope(
            store=report_store,
            claimed_job=claimed_job,
            constraints=constraints,
            coordinator=coordinator,
            authorized_indexes=authorized_indexes,
            check_owner_index=check_owner_index,
            check_question_branches=check_question_branches,
        )
        # Do NOT auto-register a sidecar: a future trusted scheduler must
        # pre-register N-round intent explicitly. No legacy/unbound claim.
        lease = checkpoint_store.claim_for_running_report_job(
            report_store, claimed_job,
        )
        if lease is None:
            raise ClaimedNroundJobExecutionError("nround_job_lease_not_admitted")

        if _prepare_initial is not None:
            def check_preparation_lease() -> bool:
                return checkpoint_store.verify_preparation_lease(
                    report_store, claimed_job, lease)

            if not check_preparation_lease():
                raise ClaimedNroundJobExecutionError("nround_preparation_lease_denied")
            original = coordinator
            preparation_started = perf_counter_ns()
            candidate, es_client = _prepare_initial(check_preparation_lease)
            preparation_elapsed_ms = (perf_counter_ns() - preparation_started) // 1000000
            if (type(candidate) is not AdaptiveRequestCoordinator
                    or candidate._constraints is not constraints
                    or candidate._budget is not original._budget
                    or candidate._planner is not original._planner
                    or candidate._lexical_strategy.prepared_initial is None
                    or candidate.safe_progress()["phase"] != "CREATED"
                    or not check_preparation_lease()):
                raise ClaimedNroundJobExecutionError("nround_preparation_unverified")
            coordinator = candidate
            scope = PersistedClaimedNroundJobScope(
                store=report_store, claimed_job=claimed_job,
                constraints=constraints, coordinator=coordinator,
                authorized_indexes=authorized_indexes,
                check_owner_index=check_owner_index,
                check_question_branches=check_question_branches,
            )

        def check_active_lease(round_number: int) -> bool:
            return checkpoint_store.verify_active_retrieval_lease(
                report_store, claimed_job, lease, round_number=round_number)

        binding = scope.make_binding(
            check_frequency_scope=check_frequency_scope,
            check_review_egress=check_review_egress,
            check_active_lease=check_active_lease,
        )

        def persist(progress: dict[str, object]) -> bool:
            assert lease is not None
            return checkpoint_store.record_progress_for_running_report_job(
                report_store, claimed_job, lease, progress,
            )

        handoff_lookup = None
        round_authorize, round_call = _batch_authorize, _batch_call
        if _handoff_context is not None:
            ctx = _handoff_context

            def current_model():
                try:
                    return ctx.check_model(claimed_job, ctx.model_id, _batch_call) is True
                except Exception:
                    return False

            def current_documents(sources):
                try:
                    return all(ctx.check_document(claimed_job, *source) is True
                               for source in sources)
                except Exception:
                    return False

            def round_authorize(batch, rows, sources, system):
                # Do not treat loss of document/model authority as permission
                # to buy a fresh callback instead of using a cached verdict.
                return (current_model() and current_documents(sources)
                        and _batch_authorize(batch, rows, sources, system) is True
                        and current_model() and current_documents(sources))

            def round_call(prompt, *, system_prompt, timeout):
                if not current_model():
                    raise ValueError("handoff_model_denied")
                raw = _batch_call(prompt, system_prompt=system_prompt, timeout=timeout)
                if not current_model():
                    raise ValueError("handoff_model_denied")
                return raw

            def handoff_authorize(job, model, batch, rows, sources, system):
                return (job == claimed_job and model == ctx.model_id
                        and round_authorize(batch, rows, sources, system))

            def handoff_call(model, prompt, *, system_prompt, timeout):
                if model != ctx.model_id:
                    raise ValueError("handoff_model_denied")
                return round_call(prompt, system_prompt=system_prompt, timeout=timeout)

            advisory = (assess_claimed_handoff(
                store=report_store, checkpoint=checkpoint_store, job=claimed_job,
                lease=lease, policy=ctx.policy, check_document=ctx.check_document,
                client=es_client, budget=coordinator._budget, limits=_batch_limits,
                model_id=ctx.model_id, authorize_batch=handoff_authorize,
                call_batch=handoff_call,
                min_evidence_per_target=evaluator._min_evidence,
                min_sources_per_target=evaluator._min_sources)
                if (hint_scope_enabled() and current_model()
                    and coordinator._budget.remaining_handoff_semantic_calls()) else None)
            if advisory is not None:
                def lookup(targets, row, concrete):
                    positives = advisory._positive_targets(targets, row, concrete, ctx.model_id)
                    if not positives or not current_model() or not hint_scope_enabled():
                        return frozenset()
                    # The trusted loop independently checks the active claim
                    # before and after this callback, and reauthorizes every
                    # cached exact batch envelope before accepting verdicts.
                    try:
                        archive = report_store._read_handoff_archive(
                            job_id=claimed_job.job_id, owner_id=claimed_job.owner_id,
                            owner_binding=claimed_job.metadata[ADAPTIVE_OWNER_BINDING])
                        if (archive is None or archive.digest != advisory._archive_digest
                                or not current_documents((concrete,))
                                or not current_model()):
                            return frozenset()
                    except Exception:
                        return frozenset()
                    return positives
                handoff_lookup = lookup

        result = run_trusted_nround(
            coordinator=coordinator,
            constraints=constraints,
            evaluator=evaluator,
            authorized_indexes=authorized_indexes,
            es_client=es_client,
            semantic_assessor=semantic_assessor,
            _batch_limits=_batch_limits, _batch_authorize=round_authorize,
            _batch_call=round_call,
            _handoff_reuse_targets=handoff_lookup,
            attest_whole_query_scope=None,
            query_for_snippet=query_for_snippet,
            job_scope_binding=binding,
            max_rounds=max_rounds,
            page_size=page_size,
            max_pages=max_pages,
            request_timeout_seconds=request_timeout_seconds,
            max_semantic_checks_per_round=max_semantic_checks_per_round,
            checkpoint_sink=persist,
        )
        # The receipt is ONLY evidence of isolated retrieval completion,
        # not permission to write a Word, to complete the source ReportJob,
        # or to expose a download route. Recheck the same persisted Job
        # before returning even this private result.
        scope._assert_live()
        public = checkpoint_store.get_public(claimed_job.job_id)
        if (type(public) is not dict
                or public.get("schema") != "sraf_nround_durable_fence_v1"
                or public.get("state") != "RETRIEVAL_STOPPED"
                or public.get("phase") != "TERMINAL"
                or public.get("round_number") !=
                   result.progress["round"]
                or public.get("completed_rounds") != len(result.rounds)
                or public.get("termination") !=
                   result.progress["termination"]
                or public.get("report_generation_authorized") is not False
                or public.get("checkpoint_resume_supported") is not False
                or type(public.get("revision")) is not int):
            raise ClaimedNroundJobExecutionError("unverified_nround_checkpoint")
        # Codex P2: successful PIT authorization is not a lifetime grant.
        # A policy can be revoked while the final semantic provider is busy.
        # Recheck both current owner/index and complete-question branch scope
        # at the actual private Evidence handoff boundary, after the terminal
        # SQLite read and before returning *any* private retrieval result.
        binding._check_live_policy()
        scope._assert_live()
        # The two separate observations above cannot establish a same-DB
        # point-in-time Job + terminal sidecar claim. For a SUFFICIENT result
        # also require the merged #471 atomic, exact-revision handoff fence.
        # This is a read-only retrieval receipt, NOT DOCX permission. Other
        # terminal reasons remain explicitly incomplete/non-Word receipts;
        # an independent policy must decide how to report partial Evidence.
        if result.progress["termination"] == "SUFFICIENT":
            if not checkpoint_store.verify_terminal_for_running_report_job(
                report_store, claimed_job,
                expected_revision=public["revision"],
                completed_rounds=len(result.rounds),
            ):
                raise ClaimedNroundJobExecutionError(
                    "unverified_atomic_nround_terminal")
        revision = public["revision"]
        completed_rounds = len(result.rounds)

        def verify_generation() -> None:
            if (result.progress["termination"] != "SUFFICIENT"
                    or result.progress["ready_for_external_report_generation"] is not True
                    or coordinator.safe_progress() != result.progress):
                raise ClaimedNroundJobExecutionError("nround_report_not_admitted")
            binding._check_live_policy()
            scope._assert_live()
            if not checkpoint_store.verify_terminal_for_running_report_job(
                report_store, claimed_job, expected_revision=revision,
                completed_rounds=completed_rounds,
            ):
                raise ClaimedNroundJobExecutionError("nround_report_not_admitted")

        def generate() -> dict[str, Any]:
            # This closure belongs to the original claimed Job, policy,
            # coordinator and exact terminal revision, never HTTP input.
            from agent import report_agent
            try:
                generation_started = perf_counter_ns()
                report_callbacks = report_callback_ms = 0
                verify_generation()
                sources: dict[str, str] = {}
                # Validate the complete original receipt BEFORE optional
                # selection, so reduction cannot hide ambiguous source IDs.
                for row in result._report_rows:
                    if (not row.doc_id or not row.passage.text.strip()
                            or (row.doc_id in sources
                                and sources[row.doc_id] != row.pair[1])):
                        raise ClaimedNroundJobExecutionError("nround_report_source_unverified")
                    sources[row.doc_id] = row.pair[1]

                def tighten_enabled():
                    return (_report_prompt_bytes is None
                            and coordinator._arc_deep_report_tighten_enabled is True
                            and constraints.keyword_policy == "flexible"
                            and hint_scope_enabled()
                            and arc_shadow_enabled("SRAF_ARC_TIGHTEN"))

                rows = result._report_rows
                selected = rows
                selection_outcome = "not_enabled"
                if tighten_enabled():
                    selection_outcome = "unchanged"
                    try:
                        # Do not claim coverage preservation across the
                        # downstream existing hard row cap. If it cannot
                        # accommodate the full original set, keep baseline.
                        cap = legacy_deep_report_evidence_limit(report_evidence_limit("REPORT_MAX_EVIDENCE_SNIPS"))
                        if len(rows) <= cap:
                            selected = evaluator._select_report_rows(
                                rows, completed_rounds=completed_rounds)
                            if len(selected) < len(rows):
                                selection_outcome = "reduced"
                        else:
                            selection_outcome = "row_cap_baseline"
                    except Exception:
                        selected = rows
                        selection_outcome = "selection_error_baseline"
                if not tighten_enabled():
                    selected = rows
                    if selection_outcome != "not_enabled":
                        selection_outcome = "scope_revoked_baseline"
                snippets = [row.report_snippet() for row in selected]
                if not snippets:
                    raise ClaimedNroundJobExecutionError("nround_report_no_evidence")

                def guarded_report_call(prompt: str, **kwargs) -> str:
                    nonlocal report_callbacks, report_callback_ms
                    if (type(prompt) is not str or len(prompt) > DEEP_REPORT_PROMPT_CHARS
                            or kwargs.get("stage") != "report"):
                        raise ClaimedNroundJobExecutionError("nround_report_input_limit")
                    verify_generation()
                    remaining = coordinator._budget.claim_report_generation(completed_rounds)
                    if remaining < 1:
                        raise ClaimedNroundJobExecutionError("nround_report_budget_denied")
                    kwargs["timeout"] = min(float(kwargs["timeout"]), remaining)
                    if kwargs["timeout"] <= 0:
                        raise ClaimedNroundJobExecutionError("nround_report_budget_denied")
                    callback_started = perf_counter_ns()
                    report_callbacks += 1
                    try:
                        answer = (report_call if report_call is not None else report_agent.call_llm)(prompt, **kwargs)
                    finally:
                        report_callback_ms += (perf_counter_ns() - callback_started) // 1000000
                    verify_generation()
                    if (coordinator._budget.snapshot().remaining_seconds < 1
                            or type(answer) is not str or not answer.strip()):
                        raise ClaimedNroundJobExecutionError("nround_report_result_unverified")
                    return answer

                output = report_agent._generate_report_from_payload(
                    {"question": constraints.question, "question_raw": constraints.question,
                     "time_range": {"date_from": constraints.event_date.start,
                                    "date_to": constraints.event_date.end},
                     "evidence_snippets": snippets},
                    constraints.question, constraints.question, {}, perf_counter(),
                    nround_progress=result.progress, report_call=guarded_report_call,
                    nround_report_model_id=report_model_id,
                    **({"_nround_prompt_bytes": _report_prompt_bytes} if _report_prompt_bytes is not None else {}),
                )
                verify_generation()
                if (not output.get("citations")
                        or not output.get("evidence_usage", {}).get("llm_input")):
                    raise ClaimedNroundJobExecutionError("nround_report_no_evidence")
                # Attach only the trusted count-only observation, after report
                # generation. No telemetry enters the report model prompt.
                try:
                    if (result._execution_receipt is not None
                            and arc_shadow_enabled("SRAF_ARC_DEEP_RESOURCE_METRICS")):
                        from_usage = output["evidence_usage"]
                        generation_elapsed_ms = (perf_counter_ns() - generation_started) // 1000000
                        pre_export_elapsed_ms = (perf_counter_ns() - job_started) // 1000000
                        from_usage["retrieval_execution"] = {
                            **result._execution_receipt,
                            "stages": {
                                "scope": "claimed_runner_before_word_export",
                                "preparation_status": "completed" if _prepare_initial is not None else "not_requested",
                                "preparation_claims": coordinator._budget.preparation_calls_claimed,
                                "preparation_elapsed_ms": preparation_elapsed_ms,
                                "generation_elapsed_ms": generation_elapsed_ms,
                                "report_callbacks": report_callbacks,
                                "report_callback_elapsed_ms": report_callback_ms,
                                "pre_export_elapsed_ms": pre_export_elapsed_ms,
                                "selection_outcome": selection_outcome,
                            },
                            "report_selection": {
                                "available_rows": len(rows),
                                "selected_rows": len(selected),
                                "llm_input_rows": from_usage["llm_input"],
                                "status": "reduced" if len(selected) < len(rows) else "unchanged",
                            },
                        }
                except Exception:
                    pass
                if len(selected) < len(rows):
                    try:
                        _LOG.warning("SRAF_ARC_DEEP_REPORT_SELECTION=%s", json.dumps({
                            "schema": "sraf_arc_deep_report_selection_v1",
                            "scope": "verified_report_input_selection_not_semantic_equivalence",
                            "original_rows": len(rows), "selected_rows": len(selected),
                            "original_text_chars": sum(len(row.passage.text) for row in rows),
                            "selected_text_chars": sum(len(row.passage.text) for row in selected),
                            "selected_sources": len({row.pair[1] for row in selected}),
                            "llm_input_rows": output["evidence_usage"]["llm_input"],
                        }, sort_keys=True, separators=(",", ":")))
                    except Exception:
                        pass
                return output
            except DeepReportCapacityError:
                raise
            except Exception:
                raise ClaimedNroundJobExecutionError("nround_report_generation_failed") from None

        def publish(reports_root: Path) -> None:
            # Never accept externally supplied report text, bytes or Job ID.
            # The real synthesis closure consumes the same one-shot budget.
            from api.services.export_word_service import ExportWordService
            from api.core.presenters.evidence_usage import safe_evidence_usage
            admitted = False
            try:
                if not isinstance(reports_root, Path) or not reports_root.is_dir():
                    raise ClaimedNroundJobExecutionError("nround_word_root_unverified")
                output = generate()
                verify_generation()
                admitted = checkpoint_store.begin_docx_export_for_terminal_job(
                    report_store, claimed_job, expected_revision=revision,
                    completed_rounds=completed_rounds,
                )
                if not admitted:
                    raise ClaimedNroundJobExecutionError("nround_word_not_admitted")
                if timing is not None:
                    timing._mark("docx_export")
                scope.recheck_export_policy()
                export_started = perf_counter_ns()
                content, _ = ExportWordService().build_docx_bytes(output, filename=claimed_job.filename)
                export_elapsed_ms = (perf_counter_ns() - export_started) // 1000000
                scope.recheck_export_policy()
                if (coordinator._budget.snapshot().remaining_seconds < 1
                        or coordinator.safe_progress() != result.progress):
                    raise ClaimedNroundJobExecutionError("nround_word_budget_denied")
                commit_started = perf_counter_ns()
                if not checkpoint_store.commit_docx_for_terminal_job(
                    report_store, claimed_job, expected_revision=revision,
                    completed_rounds=completed_rounds,
                    reports_root=reports_root, content=content,
                    recheck_policy=scope.recheck_export_policy,
                    deadline_valid=lambda: (
                        coordinator._budget.snapshot().remaining_seconds >= 1
                        and coordinator.safe_progress() == result.progress
                    ),
                ):
                    raise ClaimedNroundJobExecutionError("nround_word_commit_denied")
                # A DOCX cannot contain its own final serialization and commit
                # time. Record these only after the actual successful commit;
                # never regenerate the file or change the terminal Job.
                try:
                    if arc_shadow_enabled("SRAF_ARC_DEEP_RESOURCE_METRICS"):
                        observed = safe_evidence_usage(output["evidence_usage"]).get("retrieval_execution", {})
                        stages = observed.get("stages")
                        if stages is not None:
                            _LOG.warning("SRAF_ARC_DEEP_JOB_STAGE_COST=%s", json.dumps({
                                "schema": "sraf_retrieval_job_stage_cost_v1",
                                **stages,
                                "scope": "claimed_runner_to_committed_word_excludes_queue",
                                "retrieval_elapsed_ms": observed["retrieval_elapsed_ms"],
                                "word_build_elapsed_ms": export_elapsed_ms,
                                "word_commit_elapsed_ms": (perf_counter_ns() - commit_started) // 1000000,
                                "total_elapsed_ms": (perf_counter_ns() - job_started) // 1000000,
                                "word_bytes": len(content),
                            }, sort_keys=True, separators=(",", ":")))
                except Exception:
                    pass
            except DeepReportCapacityError:
                # Raised during synthesis, before begin_docx_export.
                raise
            except Exception:
                if admitted:
                    try:
                        checkpoint_store.fail_docx_export_for_terminal_job(
                            report_store, claimed_job, expected_revision=revision,
                            completed_rounds=completed_rounds,
                        )
                    except Exception:
                        pass  # never fail an unrelated or completed Job
                raise ClaimedNroundJobExecutionError("nround_word_publication_failed") from None

        return ClaimedNroundRetrieval(
            _private_result=result,
            _checkpoint_revision=revision,
            _generate=generate if result.progress["termination"] == "SUFFICIENT" else None,
            _publish=publish if result.progress["termination"] == "SUFFICIENT" else None,
        )
    except Exception:
        # Target ONLY this worker's active lease. Do not use global
        # interrupt_running(), which would break unrelated report jobs.
        if lease is not None:
            try:
                checkpoint_store.fail_owned_lease(claimed_job.job_id, lease)
            except Exception:
                pass  # both failure paths are already fail-closed
        if type(coordinator) is AdaptiveRequestCoordinator:
            coordinator.revoke_unpersisted_report_readiness()
        raise ClaimedNroundJobExecutionError(
            "claimed_nround_job_execution_failed") from None
