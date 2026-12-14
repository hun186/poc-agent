"""Optional job-owner and query-scope gate for FUTURE SRAF N-round Workers.

No production API/ReportJobWorker integration; no DB or ES access here.
The trusted Worker MUST load an actual claimed ReportJob and provide
current per-index RBAC and a policy that verifies the question legitimately
fits the ONLY supported canonical query branch. Neither callback is inferred
from the job prompt/LLM output or a complete PIT page chain.

This gate is NOT a standalone security authority: an untrustworthy caller
could construct a fake job, supply permissive policies, or use the legacy
no-binding execution helper. Production integration must restrict that
path and recheck current store owner/status before query start.
"""
from __future__ import annotations

from threading import Lock
from typing import Callable

from api.services.report_job_store import ReportJob
from .contracts import QueryConstraints
from .coordinator import AdaptiveRequestCoordinator
from .round_query_execution import FrozenSingleQueryPlan, CompletedSingleQueryRound


class WorkerScopeBindingError(ValueError):
    """Fixed reason codes; never include owner, question or document text."""


class WorkerScopeBinding:
    """Private one-job immutable query manifest + per-round policy rechecks."""

    def __init__(
        self, *,
        job: ReportJob,
        constraints: QueryConstraints,
        coordinator: AdaptiveRequestCoordinator,
        authorized_indexes: tuple[str, ...],
        check_index_access: Callable[[ReportJob, str], bool],
        check_single_branch_coverage: Callable[
            [ReportJob, QueryConstraints, tuple[str, ...]], bool
        ],
        check_frequency_scope: Callable[[ReportJob, QueryConstraints], bool] | None = None,
        check_review_egress: Callable[[ReportJob, QueryConstraints, str, tuple[str, ...], str, str, bool | str], bool] | None = None,
    ) -> None:
        if (type(job) is not ReportJob
                or job.status != "running"
                or type(job.owner_kind) is not str or not job.owner_kind.strip()
                or type(job.owner_id) is not str or not job.owner_id.strip()
                or type(job.job_id) is not str or not job.job_id.strip()
                or type(job.session_id) is not str or not job.session_id.strip()
                or type(constraints) is not QueryConstraints
                or job.prompt != constraints.question
                or type(coordinator) is not AdaptiveRequestCoordinator
                or coordinator._constraints is not constraints
                or type(authorized_indexes) is not tuple
                or len(set(authorized_indexes)) != len(authorized_indexes)
                or any(type(index) is not str or not index.strip()
                       for index in authorized_indexes)
                or not set(constraints.allowed_indexes).issubset(
                    set(authorized_indexes))
                or not callable(check_index_access)
                or not callable(check_single_branch_coverage)
                or (check_frequency_scope is not None and not callable(check_frequency_scope))
                or (check_review_egress is not None and not callable(check_review_egress))):
            raise WorkerScopeBindingError("invalid_job_scope_binding")
        self._job = job
        self._constraints = constraints
        self._coordinator = coordinator
        self._authorized_indexes = authorized_indexes
        self._check_index = check_index_access
        self._check_branches = check_single_branch_coverage
        self._check_frequency_scope = check_frequency_scope
        self._check_review_egress = check_review_egress
        self._review_sources = None
        self._lock = Lock()
        self._binding_token = object()
        self._attested_rounds: set[int] = set()
        self._preflight_plans: dict[int, FrozenSingleQueryPlan] = {}
        # Retain the exact attested PIT plan for each paid semantic phase.
        self._semantic_plans: dict[int, FrozenSingleQueryPlan] = {}
        # Only explicit private executor capture sets this bounded, current
        # receipt. No public serialization, persistence or transport grant.
        self._ordinary_pit_receipt = None
        self._ordinary_pit_consumed_round = 0

    def _check_live_policy(self) -> None:
        try:
            if (not all(self._check_index(self._job, index) is True
                        for index in self._constraints.allowed_indexes)
                    or self._check_branches(
                        self._job, self._constraints, ("CANONICAL_MAIN",)
                    ) is not True):
                raise WorkerScopeBindingError("job_scope_not_authorized")
        except Exception:
            raise WorkerScopeBindingError("job_scope_not_authorized") from None

    def preflight(self, plan: FrozenSingleQueryPlan) -> None:
        """Must run BEFORE PIT open, and again after ES completes."""
        with self._lock:
            if (type(plan) is not FrozenSingleQueryPlan
                    or plan.constraints is not self._constraints
                    or plan.coordinator is not self._coordinator
                    or plan.authorized_indexes != self._authorized_indexes
                    or plan.branch_code != "CANONICAL_MAIN"
                    or plan._owner_binding_token is not self._binding_token
                    or plan.round_number in self._attested_rounds
                    or plan.round_number in self._preflight_plans):
                raise WorkerScopeBindingError("wrong_job_query_manifest")
            self._check_live_policy()
            if not self._coordinator.authorize_owner_query_preflight(
                    plan.round_number, owner_token=self._binding_token,
                    execution_token=plan._execution_token):
                raise WorkerScopeBindingError("job_query_preflight_too_late")
            # This exact plan, not merely a matching same-round plan, was
            # explicitly authorized before any ES request was issued.
            self._preflight_plans[plan.round_number] = plan
            self._ordinary_pit_receipt = None

    def admit_optional_frequency(self, plan: FrozenSingleQueryPlan, fence) -> bool:
        """Authorize/charge one optional count query, not a canonical page.

        A trusted adapter must call after taking the complete same-round
        fence results, while its PIT is still open. The independent frequency
        policy must explicitly allow the broader date/entity denominator;
        a canonical query permission alone is insufficient. No IO here.
        """
        from agent.es.arc_request_budget import ArcUnits, current_arc_budget
        from .es_page_fence import RoundESPageFence
        from .arc_deep_frequency_plan import build_deep_frequency_plan

        with self._lock:
            if (self._check_frequency_scope is None
                    or type(plan) is not FrozenSingleQueryPlan
                    or type(fence) is not RoundESPageFence
                    or plan._owner_binding_token is not self._binding_token
                    or plan.constraints is not self._constraints
                    or plan.coordinator is not self._coordinator
                    or plan.authorized_indexes != self._authorized_indexes
                    or plan.branch_code != "CANONICAL_MAIN"
                    or self._preflight_plans.get(plan.round_number) is not plan
                    or plan.round_number in self._attested_rounds
                    or fence._coordinator is not self._coordinator
                    or fence._constraints is not self._constraints
                    or fence._round != plan.round_number
                    or fence._execution_token is not plan._execution_token):
                return False
            # The completed/consumed fence is immutable for this purpose:
            # read its completion state under the fence lock.
            with fence._lock:
                if (not fence._consumed or not fence._complete
                        or fence._failed is not None or fence._pending is not None):
                    return False
                pages = fence._page_count
            if build_deep_frequency_plan(plan) is None:
                return False
            scope = current_arc_budget()
            if scope is None or scope[1] != plan.round_number:
                return False
            budget, ordinal = scope
            try:
                self._check_live_policy()
                if self._check_frequency_scope(self._job, self._constraints) is not True:
                    return False
            except Exception:
                return False
            # Authorization callbacks may block; coordinator rechecks active
            # round, exact owner/execution identity and time on admission.
            progress = self._coordinator.safe_progress()
            if (progress["phase"] != "SEARCHING"
                    or progress["round"] != plan.round_number):
                return False
            if not budget.reserve(ordinal, ArcUnits(es_calls=1)):
                return False
            # Conservative nonrefund: ARC slot remains charged if main budget
            # subsequently denies this optional query. Never cancel the round.
            return self._coordinator._admit_optional_frequency(
                plan.round_number, owner_token=self._binding_token,
                execution_token=plan._execution_token, completed_pages=pages,
            )

    def recheck_optional_frequency(self, plan: FrozenSingleQueryPlan, *, after_attest=False) -> bool:
        """Do not publish statistics if policy or active deadline changed."""
        with self._lock:
            if (type(plan) is not FrozenSingleQueryPlan
                    or self._check_frequency_scope is None
                    or plan._owner_binding_token is not self._binding_token
                    or (after_attest is not True and (
                        self._preflight_plans.get(plan.round_number) is not plan
                        or plan.round_number in self._attested_rounds))
                    or (after_attest is True and (
                        self._semantic_plans.get(plan.round_number) is not plan
                        or plan.round_number not in self._attested_rounds))):
                return False
            try:
                self._check_live_policy()
                if self._check_frequency_scope(self._job, self._constraints) is not True:
                    return False
                progress = self._coordinator.safe_progress()
                budget = self._coordinator._budget.snapshot()
                return (progress["phase"] == "SEARCHING"
                        and progress["round"] == plan.round_number
                        and budget.remaining_seconds > budget.generation_reserve_seconds)
            except Exception:
                return False

    def attest(
        self, plan: FrozenSingleQueryPlan, receipt: CompletedSingleQueryRound,
    ) -> bool:
        """Single-use technical check; caller still owns semantic accuracy."""
        with self._lock:
            if (type(plan) is not FrozenSingleQueryPlan
                    or type(receipt) is not CompletedSingleQueryRound
                    or plan.constraints is not self._constraints
                    or plan.coordinator is not self._coordinator
                    or plan.authorized_indexes != self._authorized_indexes
                    or plan.branch_code != "CANONICAL_MAIN"
                    or plan._owner_binding_token is not self._binding_token
                    or plan.round_number != receipt.round_number
                    or self._preflight_plans.get(plan.round_number) is not plan
                    or receipt._execution_token is not plan._execution_token
                    or self._coordinator._single_query_claimed_round != plan.round_number
                    or self._coordinator._single_query_claim_token is not plan._execution_token
                    or self._coordinator._owner_preflight_round != plan.round_number
                    or self._coordinator._owner_preflight_token is not self._binding_token
                    or self._coordinator._owner_preflight_execution_token is not plan._execution_token
                    or self._coordinator._es_slots_this_round < 2
                    or self._coordinator.safe_progress()["phase"] != "SEARCHING"
                    or self._coordinator.safe_progress()["round"] != plan.round_number
                    or plan.round_number in self._attested_rounds
                    or receipt.query_plan_complete is not True
                    or receipt.request_wide_attested is not False
                    or type(receipt.pages_completed) is not int
                    or receipt.pages_completed < 1
                    or type(receipt.unique_sources) is not int
                    or receipt.unique_sources != len(receipt.hits)
                    or any(
                        type(hit) is not dict
                        or hit.get("_index") not in self._constraints.allowed_indexes
                        or type(hit.get("_id")) is not str
                        or type(hit.get("_source")) is not dict
                        for hit in receipt.hits
                    )):
                raise WorkerScopeBindingError("job_query_receipt_unverified")
            self._check_live_policy()
            self._attested_rounds.add(plan.round_number)
            self._semantic_plans[plan.round_number] = plan
            del self._preflight_plans[plan.round_number]
            # Only an explicitly configured trusted egress policy can retain
            # this bounded current-round source identity manifest. No text.
            self._review_sources = None
            if self._check_review_egress is not None:
                from .arc_deep_review import deep_review_enabled
                if (deep_review_enabled()
                        and len(self._constraints.allowed_indexes) == 1
                        and 1 <= len(receipt.hits) <= 128):
                    self._review_sources = (plan, self._constraints.allowed_indexes[0],
                                            frozenset(hit["_id"] for hit in receipt.hits))
            return True

    def _record_ordinary_pit_receipt(self, plan, receipt):
        """Called only by the explicit private executor after complete IO."""
        from agent.es.arc_ordinary_a6_binding import _fingerprint
        from agent.es.evidence_core.arc_relax_shadow import MAX_HITS
        try:
            if (type(plan) is not FrozenSingleQueryPlan
                    or type(receipt) is not CompletedSingleQueryRound
                    or receipt._execution_token is not plan._execution_token
                    or receipt.round_number != plan.round_number
                    or receipt.query_plan_complete is not True
                    or receipt._arc_applied_strategy != "baseline"
                    or type(receipt.hits) is not tuple
                    or not 1 <= len(receipt.hits) <= MAX_HITS
                    or len(self._constraints.allowed_indexes) != 1):
                return
            stamp = _fingerprint(receipt.hits)
            if stamp is None:
                return
            with self._lock:
                if (self._preflight_plans.get(plan.round_number) is not plan
                        or plan._owner_binding_token is not self._binding_token
                        or self._ordinary_pit_receipt is not None
                        or self._coordinator._single_query_claim_token is not plan._execution_token
                        or self._coordinator.safe_progress()["phase"] != "SEARCHING"
                        or self._coordinator.safe_progress()["round"] != plan.round_number):
                    return
                self._ordinary_pit_receipt = (plan, receipt, stamp)
        except Exception:
            # Capture is optional; canonical query success is independent.
            return

    def _claim_ordinary_pit_replay(self, plan, receipt):
        """One attempt for the actual owner-attested captured receipt."""
        with self._lock:
            captured = self._ordinary_pit_receipt
            if (type(plan) is not FrozenSingleQueryPlan
                    or type(receipt) is not CompletedSingleQueryRound
                    or captured is None or captured[0] is not plan or captured[1] is not receipt
                    or self._ordinary_pit_consumed_round == plan.round_number
                    or self._semantic_plans.get(plan.round_number) is not plan
                    or plan._owner_binding_token is not self._binding_token
                    or self._coordinator.safe_progress()["phase"] != "SEARCHING"
                    or self._coordinator.safe_progress()["round"] != plan.round_number):
                return None
            self._ordinary_pit_receipt = None
            self._ordinary_pit_consumed_round = plan.round_number
            self._check_live_policy()
            progress = self._coordinator.safe_progress()
            if progress["phase"] != "SEARCHING" or progress["round"] != plan.round_number:
                return None
            return captured[2]

    def recheck_semantic_authorization(self, plan: FrozenSingleQueryPlan) -> None:
        """Revalidate current owner/index/branch scope around each paid witness.

        This is NOT an independent provider or RBAC implementation. It uses
        the already injected, trusted policy callbacks; the persisted-job
        bridge re-reads real SQLite on every invocation. Reject unauthenticated
        or stale plans before issuing another semantic LLM call.
        """
        with self._lock:
            if (type(plan) is not FrozenSingleQueryPlan
                    or plan._owner_binding_token is not self._binding_token
                    or plan.constraints is not self._constraints
                    or plan.coordinator is not self._coordinator
                    or self._semantic_plans.get(plan.round_number) is not plan
                    or self._coordinator.safe_progress()["phase"] != "SEARCHING"
                    or self._coordinator.safe_progress()["round"] != plan.round_number):
                raise WorkerScopeBindingError("semantic_authorization_not_current")
            self._check_live_policy()

    def recheck_ordinary_planning_authorization(self, plan, record):
        """Private current completed-round planner owner fence, not egress grant."""
        def valid():
            progress = self._coordinator.safe_progress()
            history = self._coordinator.history
            return (type(plan) is FrozenSingleQueryPlan
                    and plan._owner_binding_token is self._binding_token
                    and plan.constraints is self._constraints
                    and plan.coordinator is self._coordinator
                    and self._semantic_plans.get(plan.round_number) is plan
                    and progress["phase"] == "PLANNING"
                    and progress["round"] == plan.round_number
                    and len(history) == plan.round_number and history[-1] is record
                    and self._coordinator._budget.rounds_started == plan.round_number)
        with self._lock:
            if not valid():
                raise WorkerScopeBindingError("ordinary_planning_not_current")
            self._check_live_policy()
            if not valid():
                raise WorkerScopeBindingError("ordinary_planning_not_current")

    def check_optional_review_egress(self, plan, *, index, source_ids, approved) -> bool:
        """Recheck live owner, exact current-round sources and endpoint policy.

        Only the trusted executor passes IDs selected from its canonical
        report-approved rows. Policy must authorize the original question,
        all listed documents, model endpoint and TLS trust configuration.
        An index grant or environment switch alone is insufficient.
        """
        from agent.es.arc_semantic_review_transport import _ApprovedEndpoint
        with self._lock:
            if (self._check_review_egress is None
                    or type(plan) is not FrozenSingleQueryPlan
                    or self._semantic_plans.get(plan.round_number) is not plan
                    or plan._owner_binding_token is not self._binding_token
                    or self._review_sources is None
                    or self._review_sources[0] is not plan
                    or index != self._review_sources[1]
                    or type(approved) is not _ApprovedEndpoint or approved.index != index
                    or type(source_ids) is not tuple or not 1 <= len(source_ids) <= 64
                    or any(type(s) is not str or not 0 < len(s) <= 256 for s in source_ids)
                    or len(set(source_ids)) != len(source_ids)
                    or not set(source_ids).issubset(self._review_sources[2])):
                return False
            try:
                self._check_live_policy()
                if self._check_review_egress(
                        self._job, self._constraints, index, source_ids,
                        approved.url, approved.model, approved.verify) is not True:
                    return False
                progress = self._coordinator.safe_progress()
                budget = self._coordinator._budget.snapshot()
                return (progress["phase"] == "SEARCHING"
                        and progress["round"] == plan.round_number
                        and budget.remaining_seconds - budget.generation_reserve_seconds >= 25)
            except Exception:
                return False

    def clear_optional_review_sources(self, plan):
        with self._lock:
            if self._review_sources is not None and self._review_sources[0] is plan:
                self._review_sources = None

    def safe_audit(self) -> dict[str, int | str | bool]:
        with self._lock:
            return {
                "schema": "sraf_nround_worker_scope_binding_v1",
                "bound_to_running_job": True,
                "owner_index_policy": "TRUSTED_CALLBACK_REQUIRED",
                "single_branch_policy": "TRUSTED_CALLBACK_REQUIRED",
                "branches_per_round": 1,
                "rounds_attested": len(self._attested_rounds),
                "production_worker": "NOT_INTEGRATED",
            }
