"""Explicit server-owned deep-job intent and actual ReportJobWorker dispatch.

The existing public API cannot submit this intent. A trusted future admission
boundary must derive it from the original question and independently establish
real user/index and complete-query authorization. Runtime composition is
deliberately mandatory; no permissive defaults, new queue or fallback.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import re
from typing import Any, Callable

from agent.adaptive_retrieval.contracts import DateWindow, QueryConstraints, _bounded_text
from agent.adaptive_retrieval.coordinator import AdaptiveRequestCoordinator
from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
from agent.adaptive_retrieval.planner import AdaptiveRetrievalPlanner
from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
from api.services.report_job_store import ADAPTIVE_JOB_OPTION, ADAPTIVE_OWNER_BINDING, InitialReportRef, ReportJob, ReportJobStore
from api.services.report_job_service import DEFAULT_REPORT_MODEL, create_job
from api.services.sraf_handoff_archive import HandoffArchive
from api.services.sraf_nround_claimed_job_runner import execute_claimed_nround_job


@dataclass(frozen=True, repr=False)
class AdaptiveJobIntent:
    constraints: QueryConstraints
    term_groups: tuple[tuple[str, ...], ...]
    effective_terms: tuple[str, ...]
    target_aspects: tuple[str, ...]

    def __post_init__(self):
        c = self.constraints
        if (type(c) is not QueryConstraints or c.fixed_fields
                or c.analysis_date.source != "none" or not c.original_core_terms
                or type(self.term_groups) is not tuple
                or not 1 <= len(self.term_groups) <= 32
                or type(self.effective_terms) is not tuple
                or not 1 <= len(self.effective_terms) <= 64
                or type(self.target_aspects) is not tuple):
            raise ValueError("unsupported_adaptive_intent")
        for group in self.term_groups:
            if type(group) is not tuple or not 1 <= len(group) <= 32:
                raise ValueError("unsupported_adaptive_intent")
            terms = [_bounded_text(term, limit=100) for term in group]
            if len(set(terms)) != len(terms):
                raise ValueError("unsupported_adaptive_intent")
        for term in self.effective_terms:
            _bounded_text(term, limit=100)
        RequestWideCoverageEvaluator(constraints=c, target_aspects=self.target_aspects)

    def options(self) -> dict:
        # JSON-normalized private intent is part of the existing request hash.
        import json
        return {ADAPTIVE_JOB_OPTION: json.loads(json.dumps(asdict(self), ensure_ascii=False))}

    @classmethod
    def from_options(cls, options: dict, prompt: str) -> AdaptiveJobIntent:
        try:
            if type(options) is not dict or set(options) != {ADAPTIVE_JOB_OPTION}:
                raise ValueError
            item = options[ADAPTIVE_JOB_OPTION]
            if type(item) is not dict or set(item) != {
                "constraints", "term_groups", "effective_terms", "target_aspects"
            }:
                raise ValueError
            raw = dict(item["constraints"])
            if raw.get("question") != prompt:
                raise ValueError
            for key in ("event_date", "analysis_date"):
                raw[key] = DateWindow(**raw[key])
            for key in ("allowed_indexes", "required_entities", "original_core_terms"):
                raw[key] = tuple(raw[key])
            raw["fixed_fields"] = tuple(tuple(p) for p in raw["fixed_fields"])
            intent = cls(QueryConstraints(**raw),
                         tuple(tuple(g) for g in item["term_groups"]),
                         tuple(item["effective_terms"]), tuple(item["target_aspects"]))
            # Reject coercion, unknown keys, malformed array types or drift.
            if intent.options() != options:
                raise ValueError
            return intent
        except Exception:
            raise ValueError("adaptive_intent_unverified") from None


def create_adaptive_job(store: ReportJobStore, *, intent: AdaptiveJobIntent,
                        owner_id: str, idempotency_key: str,
                        max_active_jobs: int, filename: str | None = None,
                        owner_binding: str | None = None,
                        initial_report_ref: InitialReportRef | None = None,
                        handoff_archive: HandoffArchive | None = None):
    """Trusted internal admission only, not a principal authenticator.

    Caller MUST verify the actual user and scope BEFORE calling this helper.
    Service/shared-key identities are not accepted as individual users.
    """
    if (type(intent) is not AdaptiveJobIntent or type(owner_id) is not str
            or not owner_id.strip() or owner_id != owner_id.strip()
            or type(idempotency_key) is not str or not idempotency_key.strip()
            or type(max_active_jobs) is not int or not 1 <= max_active_jobs <= 10000
            or (owner_binding is not None and (type(owner_binding) is not str
                or re.fullmatch(r"[0-9a-f]{64}", owner_binding) is None))):
        raise ValueError("adaptive_admission_unverified")
    return create_job(store, prompt=intent.constraints.question, filename=filename,
                      session_id=None, model=DEFAULT_REPORT_MODEL, options=intent.options(),
                      metadata=({ADAPTIVE_OWNER_BINDING: owner_binding} if owner_binding is not None else {}),
                      idempotency_key=idempotency_key, owner_kind="user",
                      owner_id=owner_id, max_active_jobs=max_active_jobs,
                      register_adaptive=True,
                      **({"initial_report_ref": initial_report_ref} if initial_report_ref is not None else {}),
                      **({"handoff_archive": handoff_archive} if handoff_archive is not None else {}))


@dataclass(frozen=True, repr=False)
class AdaptiveJobRuntime:
    """Installed only by trusted composition, not HTTP data or model output."""

    es_client_factory: Callable[[], Any]
    planner_call: Callable[..., str]
    semantic_assessor: Callable[..., bool]
    check_owner_index: Callable[[ReportJob, str], bool]
    check_question_branches: Callable[[ReportJob, QueryConstraints, tuple[str, ...]], bool]
    report_call: Callable[..., str]
    # Explicit server-selected model for the production composition. None is
    # retained only for existing internal callers using the shared model ID.
    report_model_id: str | None = None
    _report_prompt_bytes: Callable[[str], int] | None = None
    # Private operator/test composition only. No Job option or env grants this.
    _arc_deep_hint_enabled: bool = False
    _arc_deep_candidate_expansion_enabled: bool = False
    _arc_deep_pressure_query_enabled: bool = False
    _arc_deep_feedback_enabled: bool = False
    _arc_deep_semantic_reuse_enabled: bool = False
    _arc_deep_semantic_rank_enabled: bool = False
    _arc_deep_report_tighten_enabled: bool = False
    _arc_deep_evidence_relax_enabled: bool = False
    # Private trusted composition only; not configured by Job/API/env.
    _cooperative_lexical_enabled: bool = False
    # Explicit paired private callbacks; no planner/ordinary transport fallback.
    _preparation_call: Callable[..., str] | None = None
    _check_preparation_egress: Callable[[ReportJob, QueryConstraints, str, str], bool] | None = None
    # Private all-or-none composition. Never derived from HTTP/env/model.
    _semantic_batch_limits: SemanticBatchLimits | None = None
    _semantic_batch_call: Callable[..., str] | None = None
    _check_semantic_batch_egress: Callable[..., bool] | None = None
    _semantic_batch_request_limit: int = 0
    # Explicit private pilot enabling existing history/stop decisions on
    # measured batch receipts. No public option or production startup flag.
    _arc_deep_batch_decision_enabled: bool = False

    def __post_init__(self):
        if (type(self._arc_deep_hint_enabled) is not bool
                or type(self._arc_deep_candidate_expansion_enabled) is not bool
                or type(self._arc_deep_pressure_query_enabled) is not bool
                or type(self._arc_deep_feedback_enabled) is not bool
                or type(self._arc_deep_semantic_reuse_enabled) is not bool
                or type(self._arc_deep_semantic_rank_enabled) is not bool
                or type(self._arc_deep_report_tighten_enabled) is not bool
                or type(self._arc_deep_evidence_relax_enabled) is not bool
                or type(self._cooperative_lexical_enabled) is not bool
                or (self._cooperative_lexical_enabled and (
                    self._arc_deep_candidate_expansion_enabled or self._arc_deep_pressure_query_enabled))
                or ((self._arc_deep_candidate_expansion_enabled or self._arc_deep_pressure_query_enabled
                     or self._arc_deep_feedback_enabled) and not self._arc_deep_hint_enabled)):
            raise ValueError("adaptive_runtime_arc_pilot_invalid")
        if ((self._preparation_call is None) != (self._check_preparation_egress is None)
                or (self._preparation_call is not None and (
                    not self._cooperative_lexical_enabled
                    or not callable(self._preparation_call)
                    or not callable(self._check_preparation_egress)))):
            raise ValueError("adaptive_runtime_preparation_invalid")
        batch = self._semantic_batch_limits is not None
        if (type(self._arc_deep_batch_decision_enabled) is not bool
                or (self._arc_deep_batch_decision_enabled and not (
                    batch and self._arc_deep_hint_enabled and self._arc_deep_feedback_enabled))):
            raise ValueError("adaptive_runtime_batch_decision_invalid")
        if (type(self._semantic_batch_request_limit) is not int
                or (not batch and (self._semantic_batch_request_limit != 0
                    or self._semantic_batch_call is not None
                    or self._check_semantic_batch_egress is not None))
                or (batch and (type(self._semantic_batch_limits) is not SemanticBatchLimits
                    or not callable(self._semantic_batch_call)
                    or not callable(self._check_semantic_batch_egress)
                    or not 1 <= self._semantic_batch_request_limit <= 128))):
            raise ValueError("adaptive_runtime_semantic_batch_invalid")
        if batch:
            from api.services.sraf_nround_local_models import LocalSemanticBatchTransport
            if (type(self._semantic_batch_call) is LocalSemanticBatchTransport
                    and self._semantic_batch_limits is not self._semantic_batch_call.limits):
                raise ValueError("adaptive_runtime_semantic_batch_capacity_mismatch")
        if not all(callable(v) for v in (
            self.es_client_factory, self.planner_call, self.semantic_assessor,
            self.check_owner_index, self.check_question_branches, self.report_call,
        )):
            raise ValueError("adaptive_runtime_unverified")
        if self.report_model_id is not None:
            from api.services.sraf_nround_local_models import _model_name
            if not _model_name(self.report_model_id):
                raise ValueError("adaptive_runtime_model_invalid")
        if self._report_prompt_bytes is not None:
            from api.services.sraf_nround_local_models import LocalDeepModels
            transport = getattr(self.report_call, "__self__", None)
            if (type(transport) is not LocalDeepModels
                    or self.report_call != transport.report_with_capacity
                    or self._report_prompt_bytes != transport.report_prompt_bytes
                    or self.report_model_id != transport.report_model):
                raise ValueError("adaptive_runtime_report_capacity_mismatch")

    def execute(self, store: ReportJobStore, job: ReportJob, reports_root: Path, *, _eta_capture=None) -> None:
        intent = AdaptiveJobIntent.from_options(job.options, job.prompt)
        c = intent.constraints
        if (job.owner_kind != "user" or not job.owner_id
                or job.model != DEFAULT_REPORT_MODEL or job.status != "running"
                or job.phase != "agent_execution"):
            raise ValueError("adaptive_claim_unverified")
        checkpoint = NroundCheckpointStore(store.db_path)
        # Admission registered this row in the SAME transaction as queue creation.
        # Never auto-create missing intent/checkpoint on a claimed job.
        public = checkpoint.get_public(job.job_id)
        if public is None or public["state"] != "QUEUED":
            raise ValueError("adaptive_checkpoint_unverified")
        prepare = self._preparation_call is not None and c.keyword_policy == "flexible"
        budget = RequestAdmissionBudget(max_preparation_calls=2 if prepare else 0,
                                        max_semantic_batch_calls=self._semantic_batch_request_limit)
        def policy_check():
            live = store.get(job.job_id)
            if (live is None or live != job
                    or not all(self.check_owner_index(live, i) is True for i in c.allowed_indexes)
                    or self.check_question_branches(live, c, ("CANONICAL_MAIN",)) is not True):
                raise ValueError("adaptive_policy_denied")
        policy_check()
        def guarded_planner(prompt: str, *, system_prompt: str) -> str:
            policy_check()
            remaining = budget.snapshot()
            timeout = remaining.remaining_seconds - remaining.generation_reserve_seconds
            if timeout < 1:
                raise ValueError("adaptive_planner_deadline")
            result = self.planner_call(prompt, system_prompt=system_prompt, timeout=min(timeout, 60))
            policy_check()
            if budget.snapshot().remaining_seconds <= remaining.generation_reserve_seconds:
                raise ValueError("adaptive_planner_deadline")
            return result
        def guarded_semantic(target, evidence) -> bool:
            policy_check()
            remaining = budget.snapshot()
            timeout = remaining.remaining_seconds - remaining.generation_reserve_seconds
            if timeout < 1:
                raise ValueError("adaptive_semantic_deadline")
            result = self.semantic_assessor(target, evidence, timeout=min(timeout, 60))
            policy_check()
            if budget.snapshot().remaining_seconds <= remaining.generation_reserve_seconds:
                raise ValueError("adaptive_semantic_deadline")
            return result
        planner = AdaptiveRetrievalPlanner(
            guarded_planner, _arc_deep_hint_enabled=self._arc_deep_hint_enabled,
            _arc_deep_candidate_expansion_enabled=self._arc_deep_candidate_expansion_enabled,
            _arc_deep_pressure_query_enabled=self._arc_deep_pressure_query_enabled,
            _arc_deep_feedback_enabled=self._arc_deep_feedback_enabled,
            _arc_deep_facet_feedback_enabled=self._arc_deep_batch_decision_enabled,
            _arc_deep_semantic_stop_enabled=self._arc_deep_batch_decision_enabled,
            _arc_deep_semantic_stagnation_enabled=self._arc_deep_batch_decision_enabled,
            _arc_deep_strategy_memory_enabled=self._arc_deep_batch_decision_enabled,
            _arc_deep_strategy_switch_enabled=(self._arc_deep_batch_decision_enabled
                                               and self._arc_deep_pressure_query_enabled),
            _arc_deep_cost_choice_enabled=(self._arc_deep_batch_decision_enabled
                                           and self._arc_deep_pressure_query_enabled),
            _arc_deep_stagnation_reconsideration_enabled=(self._arc_deep_batch_decision_enabled
                                                          and self._arc_deep_pressure_query_enabled),
            _cooperative_lexical_enabled=self._cooperative_lexical_enabled)

        def make_coordinator(prepared=None):
            return AdaptiveRequestCoordinator(
                constraints=c,
                term_groups=intent.term_groups if prepared is None else prepared.term_groups,
                effective_terms=intent.effective_terms if prepared is None else prepared.effective_terms,
                budget=budget, planner=planner, _prepared_initial=prepared,
                _arc_deep_semantic_reuse_enabled=self._arc_deep_semantic_reuse_enabled,
                _arc_deep_semantic_rank_enabled=self._arc_deep_semantic_rank_enabled,
                _arc_deep_report_tighten_enabled=self._arc_deep_report_tighten_enabled,
                _arc_deep_evidence_relax_enabled=self._arc_deep_evidence_relax_enabled,
            )

        def prepare_initial(check_lease):
            from agent.adaptive_retrieval.query_preparation import prepare_query_terms
            def check_live():
                policy_check()
                if check_lease() is not True:
                    raise ValueError("adaptive_preparation_lease_denied")
            def authorize(scope, prompt, system_prompt):
                check_live()
                if scope is not c:
                    return False
                live = store.get(job.job_id)
                if (live != job or self._check_preparation_egress(
                        live, c, prompt, system_prompt) is not True):
                    return False
                check_live()
                return True
            def call(prompt, *, system_prompt, timeout):
                check_live()
                if not authorize(c, prompt, system_prompt):
                    raise ValueError("adaptive_preparation_denied")
                remaining = budget.snapshot()
                timeout = min(timeout, remaining.remaining_seconds -
                              remaining.generation_reserve_seconds)
                if timeout < 1:
                    raise ValueError("adaptive_preparation_deadline")
                return self._preparation_call(prompt, system_prompt=system_prompt,
                                              timeout=timeout)
            prepared = prepare_query_terms(
                constraints=c, budget=budget, authorize_prompt=authorize,
                model_call=call)
            check_live()
            adopted = make_coordinator(prepared)
            client = self.es_client_factory()
            check_live()
            return adopted, client

        def authorize_semantic_batch(batch, rows, sources, system_prompt):
            policy_check()
            live = store.get(job.job_id)
            if (live != job or self._check_semantic_batch_egress(
                    live, c, batch, rows, sources, system_prompt) is not True):
                return False
            policy_check()
            return True

        coordinator = make_coordinator()
        evaluator = RequestWideCoverageEvaluator(constraints=c, target_aspects=intent.target_aspects)
        outcome = execute_claimed_nround_job(
            report_store=store, checkpoint_store=checkpoint, claimed_job=job,
            coordinator=coordinator, constraints=c, evaluator=evaluator,
            authorized_indexes=c.allowed_indexes,
            es_client=None if prepare else self.es_client_factory(),
            _prepare_initial=prepare_initial if prepare else None,
            semantic_assessor=guarded_semantic if self._semantic_batch_limits is None else None,
            _batch_limits=self._semantic_batch_limits,
            _batch_authorize=authorize_semantic_batch if self._semantic_batch_limits is not None else None,
            _batch_call=self._semantic_batch_call,
            max_semantic_checks_per_round=4096 if self._semantic_batch_limits is not None else 512,
            check_owner_index=self.check_owner_index,
            report_call=self.report_call, report_model_id=self.report_model_id,
            _report_prompt_bytes=self._report_prompt_bytes,
            check_question_branches=self.check_question_branches,
            query_for_snippet=c.question[:2048],
            **({"_eta_capture": _eta_capture} if _eta_capture is not None else {}),
        )
        outcome.generate_and_publish_word(reports_root)
