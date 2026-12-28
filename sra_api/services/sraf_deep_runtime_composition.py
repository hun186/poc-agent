"""Trusted deep runtime composition; no startup or provider IO at import."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import logging
from pathlib import Path
from threading import Lock

from config.report_evidence import shared_deep_report_evidence
from api.services.sraf_deep_startup_config import DeepStartupConfig, DeepAdaptiveStartup


class DeepAdaptiveCompositionError(ValueError):
    """Fixed operator adaptive setup error; no sensitive configuration."""


@dataclass(frozen=True, repr=False)
class PrivateAdaptiveBindings:
    """Trusted code only: explicit transports and independent egress decisions.

    This is not an authorization policy or a startup/env feature flag. The
    caller must establish the actual model/destination/source grants before
    supplying these callbacks. Runtime rechecks each exact transmission.
    """
    preparation_call: Callable
    check_preparation_egress: Callable
    semantic_batch_transport: object
    check_semantic_batch_egress: Callable
    semantic_batch_request_limit: int

    def runtime_options(self, models, scope):
        from api.services.sraf_nround_local_models import LocalDeepModels, LocalSemanticBatchTransport
        from api.services.sraf_deep_model_egress import PrivateModelEgressPolicy

        batch = self.semantic_batch_transport
        egress = getattr(self.check_preparation_egress, "__self__", None)
        if (type(batch) is not LocalSemanticBatchTransport
                or batch.models is not models
                or batch.adaptive_output is not True
                or getattr(self.preparation_call, "__self__", None) is not models
                or getattr(self.preparation_call, "__func__", None) is not LocalDeepModels.prepare
                or type(egress) is not PrivateModelEgressPolicy
                or egress.models is not models or egress.scope is not scope
                or getattr(self.check_preparation_egress, "__func__", None)
                   is not PrivateModelEgressPolicy.check_preparation
                or getattr(self.check_semantic_batch_egress, "__self__", None) is not egress
                or getattr(self.check_semantic_batch_egress, "__func__", None)
                   is not PrivateModelEgressPolicy.check_batch
                or type(self.semantic_batch_request_limit) is not int
                or not 1 <= self.semantic_batch_request_limit <= 128):
            raise ValueError("deep_private_adaptive_bindings_invalid")
        # Exactly the compatible benchmark strategy family. No pressure or
        # candidate expansion, no scalar fallback on a denied batch.
        return dict(
            _cooperative_lexical_enabled=True,
            _preparation_call=self.preparation_call,
            _check_preparation_egress=self.check_preparation_egress,
            _arc_deep_hint_enabled=True,
            _arc_deep_feedback_enabled=True,
            _arc_deep_semantic_reuse_enabled=True,
            _arc_deep_semantic_rank_enabled=True,
            _arc_deep_report_tighten_enabled=True,
            _arc_deep_evidence_relax_enabled=True,
            _arc_deep_batch_decision_enabled=True,
            _semantic_batch_limits=batch.limits,
            _semantic_batch_call=batch,
            _check_semantic_batch_egress=self.check_semantic_batch_egress,
            _semantic_batch_request_limit=self.semantic_batch_request_limit,
        )


def build_private_adaptive_bindings(models, scope, *, current_grants: Callable,
                                    report_row_limit: int, prediction_limit: int,
                                    max_batches: int, max_recovery_calls: int,
                                    semantic_batch_request_limit: int,
                                    allow_index_grants: bool = False) -> PrivateAdaptiveBindings:
    """Bind the independent policy and local transports to one exact snapshot.

    The caller supplies the trusted live grant reader and explicit capacities;
    this function neither creates grants nor activates the API lifespan.
    """
    from api.services.sraf_deep_model_egress import PrivateModelEgressPolicy
    from api.services.sraf_nround_local_models import LocalSemanticBatchTransport

    policy = PrivateModelEgressPolicy(scope, models, current_grants,
                                      allow_index_grants=allow_index_grants)
    batch = LocalSemanticBatchTransport(
        models, report_row_limit=report_row_limit, prediction_limit=prediction_limit,
        max_batches=max_batches, max_recovery_calls=max_recovery_calls, adaptive_output=True,
    )
    bindings = PrivateAdaptiveBindings(
        models.prepare, policy.check_preparation, batch, policy.check_batch,
        semantic_batch_request_limit,
    )
    bindings.runtime_options(models, scope)
    return bindings


@dataclass(repr=False)
class DeepRuntimeComposition:
    policy: object
    runtime: object
    connection: object
    _lock: Lock = field(default_factory=Lock, init=False, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)

    def close(self) -> None:
        # Either the Worker thread or startup rollback owns cleanup; both
        # may observe a terminated thread. Never close the SDK twice.
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self.connection.close()
            except Exception:
                logging.getLogger("uvicorn.error").error("SRAF deep runtime ES cleanup failed")


def compose_deep_runtime(config: DeepStartupConfig, env: Mapping[str, str],
                         *, project_root: Path,
                         _private_adaptive_factory: Callable | None = None) -> DeepRuntimeComposition:
    from api.services.sraf_deep_es_connection import build_deep_es_connection
    from api.services.sraf_deep_scope_policy import DeepScopePolicy
    from api.services.sraf_adaptive_job_runtime import AdaptiveJobRuntime

    from api.services.sraf_deep_model_egress import OperatorEgressGrantFile, DeepIndexEgressGrant
    from api.services.sraf_nround_local_models import DeepModelError
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchError

    policy = DeepScopePolicy(config.policy.grants, config.policy.max_active_jobs)
    reader = None
    if config.adaptive is not None:
        if type(config.adaptive) is not DeepAdaptiveStartup or _private_adaptive_factory is not None:
            raise DeepAdaptiveCompositionError("deep_adaptive_config_invalid")
        try:
            reader = OperatorEgressGrantFile(config.adaptive.grant_file)
            initial = reader()
            if not config.adaptive.allow_index_grants and any(type(g) is DeepIndexEgressGrant for g in initial):
                raise ValueError
        except ValueError:
            raise DeepAdaptiveCompositionError("deep_adaptive_grant_manifest_invalid") from None
    # Only explicit operator opt-in permits metadata IO. Validate the
    # manifest before that optional IO; do not cache the initial snapshot.
    models = config.models.discover_contexts() if config.context_discovery else config.models
    options = {}
    if reader is not None:
        try:
            # Same conservative limits used in the composed E2E. Actual
            # batch output budgets remain adaptive to each payload/context.
            bindings = build_private_adaptive_bindings(
                models, policy, current_grants=reader, report_row_limit=120,
                prediction_limit=4096, max_batches=16, max_recovery_calls=0,
                semantic_batch_request_limit=32,
                allow_index_grants=config.adaptive.allow_index_grants,
            )
            options = bindings.runtime_options(models, policy)
        except (DeepModelError, SemanticBatchError, ValueError):
            raise DeepAdaptiveCompositionError("deep_adaptive_capacity_invalid") from None
    elif _private_adaptive_factory is not None:
        if not callable(_private_adaptive_factory):
            raise ValueError("deep_private_adaptive_bindings_invalid")
        bindings = _private_adaptive_factory(models, policy)
        if type(bindings) is not PrivateAdaptiveBindings:
            raise ValueError("deep_private_adaptive_bindings_invalid")
        options = bindings.runtime_options(models, policy)
    connection = build_deep_es_connection(env, project_root=project_root)
    try:
        shared_evidence = shared_deep_report_evidence(env)
        runtime = AdaptiveJobRuntime(
            es_client_factory=connection.get_client,
            planner_call=models.plan,
            semantic_assessor=models.assess,
            check_owner_index=policy.check_owner_index,
            check_question_branches=policy.check_question_branches,
            report_call=models.report_with_capacity if shared_evidence else models.report,
            report_model_id=models.report_model,
            _report_prompt_bytes=models.report_prompt_bytes if shared_evidence else None,
            **options,
        )
        return DeepRuntimeComposition(policy, runtime, connection)
    except BaseException:
        try:
            connection.close()
        except Exception:
            logging.getLogger("uvicorn.error").error("SRAF deep runtime ES cleanup failed")
        raise
