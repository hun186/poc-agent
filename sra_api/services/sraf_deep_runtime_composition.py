"""Trusted deep runtime composition; no startup or provider IO at import."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import logging
from pathlib import Path
from threading import Lock

from api.services.sraf_deep_startup_config import DeepStartupConfig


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

    def runtime_options(self, models):
        from api.services.sraf_nround_local_models import LocalDeepModels, LocalSemanticBatchTransport

        batch = self.semantic_batch_transport
        if (type(batch) is not LocalSemanticBatchTransport
                or batch.models is not models
                or batch.adaptive_output is not True
                or getattr(self.preparation_call, "__self__", None) is not models
                or getattr(self.preparation_call, "__func__", None) is not LocalDeepModels.prepare
                or not all(callable(v) for v in (
                    self.preparation_call, self.check_preparation_egress,
                    self.check_semantic_batch_egress))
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

    policy = DeepScopePolicy(config.policy.grants, config.policy.max_active_jobs)
    # Only explicit operator opt-in permits metadata IO. No inference or
    # batch-pilot activation, and no change to public/ordinary dispatch.
    models = config.models.discover_contexts() if config.context_discovery else config.models
    # Only a trusted in-process caller can supply the optional composition.
    # Normal API lifespan deliberately does not pass this argument.
    options = {}
    if _private_adaptive_factory is not None:
        if not callable(_private_adaptive_factory):
            raise ValueError("deep_private_adaptive_bindings_invalid")
        bindings = _private_adaptive_factory(models, policy)
        if type(bindings) is not PrivateAdaptiveBindings:
            raise ValueError("deep_private_adaptive_bindings_invalid")
        options = bindings.runtime_options(models)
    connection = build_deep_es_connection(env, project_root=project_root)
    try:
        runtime = AdaptiveJobRuntime(
            es_client_factory=connection.get_client,
            planner_call=models.plan,
            semantic_assessor=models.assess,
            check_owner_index=policy.check_owner_index,
            check_question_branches=policy.check_question_branches,
            report_call=models.report,
            report_model_id=models.report_model,
            **options,
        )
        return DeepRuntimeComposition(policy, runtime, connection)
    except BaseException:
        try:
            connection.close()
        except Exception:
            logging.getLogger("uvicorn.error").error("SRAF deep runtime ES cleanup failed")
        raise
