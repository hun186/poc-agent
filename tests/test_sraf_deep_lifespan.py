"""Real FastAPI lifespan, auth, SQLite and Worker; synthetic config, no provider IO."""
import json
from threading import Event
from pathlib import Path

import certifi
from elasticsearch import Elasticsearch
from elastic_transport import Transport
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from api.main import lifespan
from api.routers import nround_admission
from api.services.report_job_worker import ReportJobWorker
from api.services.sraf_deep_startup_config import DeepStartupConfigError
from api.services.sraf_deep_es_connection import DeepESConfigError
from api.services.sraf_deep_scope_policy import DeepScopePolicy
from api.services.sraf_adaptive_job_runtime import AdaptiveJobRuntime
from test_sraf_deep_scope_policy import setup, QUESTION
from test_sraf_deep_startup_config import valid


def prepare(tmp_path, monkeypatch):
    auth, _, _, owner, _ = setup(tmp_path, monkeypatch)
    monkeypatch.setenv("REPORT_JOBS_DB_PATH", str(tmp_path / "lifespan.sqlite"))
    monkeypatch.setenv("REPORT_JOBS_REPORTS_ROOT", str(tmp_path / "reports"))
    monkeypatch.setenv("REQUIREMENT_PIPELINE_ENABLED", "false")
    monkeypatch.setenv("REQUIREMENT_SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("REQUIREMENT_E2E_EXTERNAL_MODE", "auto")
    monkeypatch.setenv("SRA_SIGNED_URL_SECRET", "synthetic-lifespan-" + "s" * 48)
    for k, v in valid().items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("SRAF_DEEP_ADAPTIVE_ENABLED", "0")
    monkeypatch.setenv("SRAF_DEEP_OWNER_GRANTS_JSON", json.dumps([{
        "owner_id": "owner", "account_created_at": auth.get_user("owner")["created_at"],
        "indexes": ["news_test"],
    }]))
    monkeypatch.setenv("ES_URL", "https://127.0.0.1:9200")
    monkeypatch.setenv("ES_USERNAME", "synthetic-reader")
    monkeypatch.setenv("ES_PASSWORD", "synthetic-password")
    monkeypatch.setenv("SRAF_DEEP_ES_CA_CERT", certifi.where())
    def forbid(*a, **k):
        raise AssertionError("provider IO forbidden in synthetic lifespan test")
    monkeypatch.setattr(Transport, "perform_request", forbid)
    import requests
    monkeypatch.setattr(requests.Session, "post", forbid)
    app = FastAPI(lifespan=lifespan)
    app.include_router(nround_admission.router)
    from api.services.auth_support import AuthUser
    from api.services.auth_tokens import create_token
    token = create_token(AuthUser("owner", auth.get_user("owner")["role"], "active"), auth.get_user)
    return app, {"Authorization": "Bearer " + token, "Idempotency-Key": "synthetic"}


def test_real_lifespan_composes_exact_policy_runtime_and_local_models(tmp_path, monkeypatch):
    app, headers = prepare(tmp_path, monkeypatch)
    closed = []
    original_close = Elasticsearch.close
    def close(self):
        closed.append(self)
        return original_close(self)
    monkeypatch.setattr(Elasticsearch, "close", close)
    # Prevent consumption of the admitted job, not creation of the real thread.
    monkeypatch.setattr(ReportJobWorker, "execute", lambda self, job: None)
    with TestClient(app) as c:
        policy = app.state.deep_scope_policy
        worker = app.state.report_job_worker
        runtime = worker.adaptive_runtime
        assert type(policy) is DeepScopePolicy
        assert type(runtime) is AdaptiveJobRuntime
        assert worker.store is app.state.report_job_store
        assert worker.thread.is_alive()
        assert runtime.check_owner_index.__self__ is policy
        assert runtime.check_question_branches.__self__ is policy
        assert runtime.report_model_id == "synthetic-report"
        assert runtime.report_call.__self__ is runtime.planner_call.__self__
        assert runtime.report_call.__self__ is runtime.semantic_assessor.__self__
        # Production baseline must not inherit private benchmark activation.
        assert not any((
            runtime._cooperative_lexical_enabled,
            runtime._arc_deep_hint_enabled,
            runtime._arc_deep_feedback_enabled,
            runtime._arc_deep_candidate_expansion_enabled,
            runtime._arc_deep_pressure_query_enabled,
            runtime._arc_deep_semantic_reuse_enabled,
            runtime._arc_deep_semantic_rank_enabled,
            runtime._arc_deep_report_tighten_enabled,
            runtime._arc_deep_evidence_relax_enabled,
            runtime._arc_deep_batch_decision_enabled,
        ))
        assert runtime._preparation_call is None
        assert runtime._check_preparation_egress is None
        assert runtime._semantic_batch_limits is None
        assert runtime._semantic_batch_call is None
        assert runtime._check_semantic_batch_egress is None
        assert runtime._semantic_batch_request_limit == 0
        es = runtime.es_client_factory()
        assert type(es) is Elasticsearch
        assert c.post("/v1/report/jobs/deep", headers=headers,
                      json={"prompt": QUESTION}).status_code == 202
    assert app.state.deep_scope_policy is None
    assert not worker.thread.is_alive()
    assert closed == [es]
    # A new disabled lifespan has no deep runtime or inherited policy.
    monkeypatch.setenv("SRAF_DEEP_REPORT_ENABLED", "0")
    with TestClient(app) as c:
        assert app.state.deep_scope_policy is None
        assert app.state.report_job_worker.adaptive_runtime is None
        assert c.post("/v1/report/jobs/deep", headers=headers,
                      json={"prompt": QUESTION}).status_code == 503
    assert closed == [es]


@pytest.mark.parametrize("bad", ["flag", "es"])
def test_explicit_invalid_config_fails_before_job_store_initialization(tmp_path, monkeypatch, bad):
    app, _ = prepare(tmp_path, monkeypatch)
    if bad == "flag":
        monkeypatch.setenv("SRAF_DEEP_REPORT_ENABLED", "yes")
        exc = DeepStartupConfigError
    else:
        monkeypatch.setenv("ES_URL", "http://127.0.0.1:9200")
        exc = DeepESConfigError
    with pytest.raises(exc):
        with TestClient(app):
            pytest.fail("bad enabled configuration started API")
    assert app.state.deep_scope_policy is None
    assert not (tmp_path / "lifespan.sqlite").exists()


def test_worker_start_failure_closes_connection(tmp_path, monkeypatch):
    app, _ = prepare(tmp_path, monkeypatch)
    closed = []
    original_close = Elasticsearch.close
    def close(self):
        closed.append(self)
        return original_close(self)
    monkeypatch.setattr(Elasticsearch, "close", close)
    def broken(self):
        raise RuntimeError("synthetic startup failure")
    monkeypatch.setattr(ReportJobWorker, "start", broken)
    with pytest.raises(RuntimeError, match="synthetic startup failure"):
        with TestClient(app):
            pytest.fail("worker failed startup")
    assert len(closed) == 1
    assert app.state.deep_scope_policy is None


def test_shutdown_does_not_close_es_under_running_worker(tmp_path, monkeypatch):
    app, headers = prepare(tmp_path, monkeypatch)
    entered, release = Event(), Event()
    closed = []
    original_close = Elasticsearch.close
    original_stop = ReportJobWorker.stop
    def close(self):
        closed.append(self)
        return original_close(self)
    def execute(self, job):
        entered.set()
        release.wait(15)
    monkeypatch.setattr(Elasticsearch, "close", close)
    monkeypatch.setattr(ReportJobWorker, "execute", execute)
    monkeypatch.setattr(ReportJobWorker, "stop", lambda self: original_stop(self, timeout=0))
    worker = None
    try:
        with TestClient(app) as c:
            worker = app.state.report_job_worker
            assert c.post("/v1/report/jobs/deep", headers=headers,
                          json={"prompt": QUESTION}).status_code == 202
            assert entered.wait(5)
        assert app.state.deep_scope_policy is None
        assert worker.thread.is_alive()
        assert closed == []
        with pytest.raises(RuntimeError, match="report_worker_previous_lifespan_active"):
            with TestClient(app):
                pytest.fail("overlapping worker started")
    finally:
        release.set()
        if worker is not None:
            worker.thread.join(5)
    assert not worker.thread.is_alive()
    assert len(closed) == 1


@pytest.mark.parametrize("bad,expected", [
    ("flag", "DEGRADED_CONFIG"),
    ("es", "DEGRADED_ES_CONFIG"),
    ("adaptive", "DEGRADED_ADAPTIVE_CONFIG"),
])
def test_opt_in_ordinary_only_holds_deep_queue_and_serves_ordinary(tmp_path, monkeypatch, bad, expected):
    from api.services.report_job_store import ReportJobStore
    from test_sraf_adaptive_job_runtime import _submit
    app, headers = prepare(tmp_path, monkeypatch)
    monkeypatch.setenv("SRAF_DEEP_STARTUP_FAILURE_POLICY", "ordinary_only")
    store = ReportJobStore(tmp_path / "lifespan.sqlite")
    store.initialize()
    deep, _ = _submit(store)
    ordinary, _ = store.create(
        job_id="ordinary-fixture", prompt="ordinary", filename="ordinary.docx",
        session_id="ordinary-session", model="ordinary-model", options={}, metadata={},
        idempotency_key="ordinary-key", request_hash="ordinary-hash")
    if bad == "flag":
        monkeypatch.setenv("SRAF_DEEP_REPORT_ENABLED", "yes")
    elif bad == "adaptive":
        monkeypatch.setenv("SRAF_DEEP_ADAPTIVE_ENABLED", "1")
        monkeypatch.setenv("SRAF_DEEP_ADAPTIVE_GRANT_FILE", str(tmp_path / "missing.json"))
    else:
        monkeypatch.setenv("SRAF_DEEP_ES_URL", "")
    executed = Event()
    observed = []
    def execute(worker, job):
        observed.append(job.job_id)
        worker.store.fail(job.job_id, "synthetic", "synthetic")
        executed.set()
    monkeypatch.setattr(ReportJobWorker, "execute", execute)
    with TestClient(app) as c:
        assert app.state.deep_startup_status == expected
        assert app.state.deep_scope_policy is None
        assert app.state.deep_chat_auto_base_url is None
        assert app.state.report_job_worker.adaptive_runtime is None
        assert c.post("/v1/report/jobs/deep", headers=headers,
                      json={"prompt": QUESTION}).status_code == 503
        assert executed.wait(5)
        assert observed == [ordinary.job_id]
        assert store.get(deep.job_id).status == "queued"
        from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
        assert NroundCheckpointStore(store.db_path).get_public(deep.job_id)["state"] == "QUEUED"
    # Restoring configuration resumes only via the normal exact runtime.
    monkeypatch.setenv("SRAF_DEEP_REPORT_ENABLED", "1")
    monkeypatch.setenv("SRAF_DEEP_ADAPTIVE_ENABLED", "0")
    monkeypatch.delenv("SRAF_DEEP_ES_URL", raising=False)
    executed.clear()
    with TestClient(app):
        assert app.state.deep_startup_status == "CONFIGURED"
        assert executed.wait(5)
        assert observed == [ordinary.job_id, deep.job_id]


def test_unknown_failure_policy_does_not_silently_degrade(tmp_path, monkeypatch):
    app, _ = prepare(tmp_path, monkeypatch)
    monkeypatch.setenv("SRAF_DEEP_STARTUP_FAILURE_POLICY", "typo")
    with pytest.raises(RuntimeError, match="deep_startup_failure_policy_invalid"):
        with TestClient(app):
            pytest.fail("invalid policy started service")


def test_unexpected_composition_bug_still_aborts_startup(tmp_path, monkeypatch):
    app, _ = prepare(tmp_path, monkeypatch)
    monkeypatch.setenv("SRAF_DEEP_STARTUP_FAILURE_POLICY", "ordinary_only")
    from api.services import sraf_deep_runtime_composition
    def broken(*a, **k):
        raise RuntimeError("synthetic unexpected bug")
    monkeypatch.setattr(sraf_deep_runtime_composition, "compose_deep_runtime", broken)
    with pytest.raises(RuntimeError, match="synthetic unexpected bug"):
        with TestClient(app):
            pytest.fail("unexpected bug silently swallowed")


def test_explicit_ordinary_only_disabled_deep_holds_existing_queue(tmp_path, monkeypatch):
    from api.services.report_job_store import ReportJobStore
    from test_sraf_adaptive_job_runtime import _submit
    app, headers = prepare(tmp_path, monkeypatch)
    monkeypatch.setenv("SRAF_DEEP_STARTUP_FAILURE_POLICY", "ordinary_only")
    monkeypatch.setenv("SRAF_DEEP_REPORT_ENABLED", "0")
    store = ReportJobStore(tmp_path / "lifespan.sqlite")
    store.initialize()
    deep, _ = _submit(store)
    ordinary, _ = store.create(job_id="ordinary-disabled-fixture", prompt="ordinary",
        filename="ordinary.docx", session_id="ordinary-session", model="ordinary-model",
        options={}, metadata={}, idempotency_key="ordinary-key", request_hash="ordinary-hash")
    executed = Event()
    observed = []
    def execute(worker, job):
        observed.append(job.job_id)
        worker.store.fail(job.job_id, "synthetic", "synthetic")
        executed.set()
    monkeypatch.setattr(ReportJobWorker, "execute", execute)
    with TestClient(app) as c:
        assert app.state.deep_startup_status == "DISABLED"
        assert c.post("/v1/report/jobs/deep", headers=headers,
                      json={"prompt": QUESTION}).status_code == 503
        assert executed.wait(5)
        assert observed == [ordinary.job_id]
        assert store.get(deep.job_id).status == "queued"



@pytest.mark.parametrize("mode", ["valid", "missing_authorizer", "wrong_models",
                                  "fixed_output", "bad_budget", "wrong_type",
                                  "wrong_preparation", "wrong_preparation_models",
                                  "wrong_policy_models", "wrong_policy_scope",
                                  "split_policy", "generic_authorizer"])
def test_private_compatible_composition_requires_complete_exact_bindings(
        tmp_path, monkeypatch, mode):
    import os
    from dataclasses import replace
    from api.services.sraf_deep_runtime_composition import (
        compose_deep_runtime, PrivateAdaptiveBindings,
    )
    from api.services.sraf_deep_startup_config import load_deep_startup_config
    from api.services.sraf_nround_local_models import LocalSemanticBatchTransport
    from api.services.sraf_deep_model_egress import PrivateModelEgressPolicy

    prepare(tmp_path, monkeypatch)
    env = dict(os.environ)
    env["SRAF_DEEP_CONTEXT_DISCOVERY"] = "0"
    config = load_deep_startup_config(env)
    seen = []

    def forbid(*args, **kwargs):
        raise AssertionError("composition must not transmit or authorize")
    def deny(*args, **kwargs):
        return False

    def factory(models, policy):
        seen.append((models, policy))
        batch = LocalSemanticBatchTransport(
            replace(models) if mode == "wrong_models" else models,
            report_row_limit=120, adaptive_output=mode != "fixed_output",
        )
        if mode == "wrong_type":
            return {}
        preparation = (forbid if mode == "wrong_preparation" else
                       replace(models).prepare if mode == "wrong_preparation_models" else models.prepare)
        egress = PrivateModelEgressPolicy(
            replace(policy) if mode == "wrong_policy_scope" else policy,
            replace(models) if mode == "wrong_policy_models" else models,
            lambda: (),
        )
        batch_policy = replace(egress) if mode == "split_policy" else egress
        return PrivateAdaptiveBindings(
            preparation, None if mode == "missing_authorizer" else
            deny if mode == "generic_authorizer" else egress.check_preparation,
            batch, batch_policy.check_batch, 0 if mode == "bad_budget" else 32,
        )

    if mode != "valid":
        with pytest.raises(ValueError, match="^deep_private_adaptive_bindings_invalid$"):
            compose_deep_runtime(config, env, project_root=tmp_path,
                                 _private_adaptive_factory=factory)
        assert len(seen) == 1
        return

    composition = compose_deep_runtime(
        config, env, project_root=tmp_path, _private_adaptive_factory=factory)
    try:
        runtime = composition.runtime
        assert seen == [(config.models, composition.policy)]
        assert runtime.check_owner_index.__self__ is composition.policy
        assert runtime.check_question_branches.__self__ is composition.policy
        assert runtime.planner_call.__self__ is config.models
        assert runtime.report_call.__self__ is config.models
        assert runtime.semantic_assessor.__self__ is config.models
        assert runtime._semantic_batch_call.models is config.models
        assert runtime._semantic_batch_limits is runtime._semantic_batch_call.limits
        assert runtime._semantic_batch_limits.adaptive_output is True
        assert runtime._semantic_batch_request_limit == 32
        assert runtime._preparation_call.__self__ is config.models
        assert runtime._preparation_call.__func__ is type(config.models).prepare
        egress = runtime._check_preparation_egress.__self__
        assert type(egress) is PrivateModelEgressPolicy
        assert egress.models is config.models and egress.scope is composition.policy
        assert runtime._check_semantic_batch_egress.__self__ is egress
        assert runtime._check_preparation_egress.__func__ is PrivateModelEgressPolicy.check_preparation
        assert runtime._check_semantic_batch_egress.__func__ is PrivateModelEgressPolicy.check_batch
        assert all((
            runtime._cooperative_lexical_enabled, runtime._arc_deep_hint_enabled,
            runtime._arc_deep_feedback_enabled, runtime._arc_deep_semantic_reuse_enabled,
            runtime._arc_deep_semantic_rank_enabled, runtime._arc_deep_report_tighten_enabled,
            runtime._arc_deep_evidence_relax_enabled, runtime._arc_deep_batch_decision_enabled,
        ))
        assert not runtime._arc_deep_pressure_query_enabled
        assert not runtime._arc_deep_candidate_expansion_enabled
        assert type(runtime.es_client_factory()) is Elasticsearch
    finally:
        composition.close()


@pytest.mark.parametrize("mode", ["missing_grant", "revoked_after_first_response"])
def test_composed_private_worker_denies_or_revokes_before_es(tmp_path, monkeypatch, mode):
    import os
    from hashlib import sha256
    from api.security.principal import optional_principal
    from api.services.report_job_store import ReportJobStore, ADAPTIVE_OWNER_BINDING
    from api.services.sraf_deep_runtime_composition import (
        compose_deep_runtime, build_private_adaptive_bindings,
    )
    from api.services.sraf_deep_startup_config import load_deep_startup_config
    from api.services.sraf_deep_model_egress import DeepModelEgressGrant
    from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
    from test_sraf_nround_local_models import wire, Response
    import api.services.report_job_worker as worker_mod
    from agent.es import query_terms

    _, headers = prepare(tmp_path, monkeypatch)
    env = dict(os.environ)
    env["SRAF_DEEP_CONTEXT_DISCOVERY"] = "0"
    config = load_deep_startup_config(env)
    grants = []
    reads = []
    forbidden = []
    def current_grants():
        reads.append(len(grants))
        return tuple(grants)
    def forbid(*args, **kwargs):
        forbidden.append(1)
        raise AssertionError("no ES or ordinary fallback after denial")
    monkeypatch.setattr(Transport, "perform_request", forbid)
    monkeypatch.setattr(worker_mod, "execute_agent_turn", forbid)
    monkeypatch.setattr(query_terms, "call_llm", forbid)

    class RevokingResponse(Response):
        def iter_content(self, **kwargs):
            yield from super().iter_content(**kwargs)
            grants.clear()

    calls = wire(monkeypatch, RevokingResponse('["外交","合作"]'))
    composition = compose_deep_runtime(
        config, env, project_root=tmp_path,
        _private_adaptive_factory=lambda models, scope: build_private_adaptive_bindings(
            models, scope, current_grants=current_grants,
            report_row_limit=120, prediction_limit=4096, max_batches=16,
            max_recovery_calls=2, semantic_batch_request_limit=32,
        ),
    )
    try:
        store = ReportJobStore(tmp_path / "private-worker.sqlite")
        store.initialize()
        principal = optional_principal(headers["Authorization"])
        job, created = composition.policy.admit(
            store, principal=principal, prompt=QUESTION, idempotency_key="private-egress")
        assert created
        if mode == "revoked_after_first_response":
            grants.append(DeepModelEgressGrant(
                owner_id=job.owner_id, owner_binding=job.metadata[ADAPTIVE_OWNER_BINDING],
                question_sha256=sha256(job.prompt.encode()).hexdigest(),
                endpoint=config.models.endpoint, model=config.models.planner_model,
                purpose="preparation",
            ))
        root = tmp_path / "private-reports"
        ReportJobWorker(store, root, adaptive_runtime=composition.runtime).execute(store.claim_next())
        assert store.get(job.job_id).status == "failed"
        assert NroundCheckpointStore(store.db_path).get_public(job.job_id)["state"] in ("FAILED", "INTERRUPTED")
        assert len(calls) == (1 if mode == "revoked_after_first_response" else 0)
        assert reads and reads[-1] == 0
        assert not forbidden
        assert not list(root.glob("*.docx"))
    finally:
        composition.close()


@pytest.mark.parametrize("mode", ["complete", "index_grant_complete", "index_file_complete", "index_file_revoked", "second_source_denied", "batch_revoked", "startup_file_complete", "startup_file_revoked", "startup_duplicate_arc_off", "startup_duplicate_arc_shadow"])
def test_private_composed_lifespan_natural_question_to_word(tmp_path, monkeypatch, mode, caplog):
    """Real app lifespan and Worker thread; synthetic ES and model wire only."""
    from hashlib import sha256
    from time import monotonic, sleep
    from docx import Document
    from api.routers import report_jobs
    from api.services import sraf_deep_runtime_composition as composition_mod
    from api.services.sraf_deep_model_egress import DeepModelEgressGrant, DeepIndexEgressGrant, OperatorEgressGrantFile
    from test_sraf_deep_scope_policy import _write_egress_manifest
    from api.services.sraf_deep_scope_policy import active_account_binding
    from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
    from agent.adaptive_retrieval.semantic_batch import SYSTEM_PROMPT
    from agent.es import query_terms
    from agent import report_agent
    from test_sraf_nround_local_models import Response, batch_response
    from test_sraf_nround_es_pit_adapter import FakeES, _page
    from test_sraf_shared_evidence_budget import _hit
    import api.services.report_job_worker as worker_mod
    import requests

    app, headers = prepare(tmp_path, monkeypatch)
    app.include_router(report_jobs.router)
    monkeypatch.setenv("SRAF_DEEP_CONTEXT_DISCOVERY", "0")
    duplicate_mode = mode in ("startup_duplicate_arc_off", "startup_duplicate_arc_shadow")
    shadow_mode = mode == "startup_duplicate_arc_shadow"
    # Compare the same duplicate-containing fixture through actual startup,
    # with and without compatible ARC sidecars. No pressure/candidate
    # expansion or additional model/ES providers are authorized.
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow" if shadow_mode else "off")
    for flag in ("GROUP_FREQUENCY", "RANK", "TIGHTEN", "RELAX", "STRATEGY", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow" if shadow_mode else "off")
    for flag in ("DEEP_FREQUENCY", "REVIEW_DEEP", "RANK_DEEP", "ES_FREQUENCY", "REVIEW", "REVIEW_SCOPE", "LLM_PRIORITY"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    question = "請分析2023年8月期間，聯合國的外交回應。"

    def page(name, term):
        hit = _hit(2, name, inner=False)
        for i, snippet in enumerate(hit["_source"]["multidim_event_json"][0]["evidence_snippets"]):
            snippet["text"] = f"聯合國外交回應與{term}，合成事實{name}第{i}筆。"
        hit["sort"] = [5.0, 100, name]
        return _page([hit])

    first = page("fixture-a", "外交聲明")
    second = page("fixture-b", "合作聲明")
    if duplicate_mode:
        from copy import deepcopy
        second["hits"]["hits"].insert(0, deepcopy(first["hits"]["hits"][0]))
    fake = FakeES(first, second)
    # Construct the actual dedicated ES SDK, intercept only its options/IO.
    # Do not change open_point_in_time signature (startup validates that).
    sdk_calls = []
    monkeypatch.setattr(Elasticsearch, "options",
                        lambda self, **kw: sdk_calls.append(kw) or fake.options(**kw))
    forbidden = []
    def forbid(*args, **kwargs):
        forbidden.append(1)
        raise AssertionError("external or ordinary fallback forbidden")
    monkeypatch.setattr(Transport, "perform_request", forbid)
    monkeypatch.setattr(worker_mod, "execute_agent_turn", forbid)
    monkeypatch.setattr(query_terms, "call_llm", forbid)
    monkeypatch.setattr(report_agent, "call_llm", forbid)

    grants = []
    grant_reads = []
    compositions = []
    original_compose = composition_mod.compose_deep_runtime
    startup_mode = mode in ("startup_file_complete", "startup_file_revoked") or duplicate_mode
    file_mode = mode in ("index_file_complete", "index_file_revoked") or startup_mode
    index_mode = mode == "index_grant_complete" or file_mode
    manifest_path = tmp_path / "operator-grants.json"
    reader = OperatorEgressGrantFile(manifest_path)
    def current_grants():
        snapshot = reader() if file_mode else tuple(grants)
        grant_reads.append(len(snapshot))
        return snapshot

    def compose(config, env, *, project_root):
        def factory(models, scope):
            common = dict(owner_id="owner", owner_binding=active_account_binding("owner"),
                          question_sha256=sha256(question.encode()).hexdigest(), endpoint=models.endpoint)
            if index_mode:
                index_common = {k: v for k, v in common.items() if k != "question_sha256"}
                grants.extend((
                    DeepIndexEgressGrant(**index_common, model=models.planner_model,
                        purpose="preparation", indexes=("news_test",)),
                    DeepIndexEgressGrant(**index_common, model=models.semantic_model,
                        purpose="semantic_batch", indexes=("news_test",)),
                ))
            else:
                grants.extend((
                    DeepModelEgressGrant(**common, model=models.planner_model, purpose="preparation"),
                    DeepModelEgressGrant(**common, model=models.semantic_model, purpose="semantic_batch",
                        sources=(("news_test", "fixture-a"),) if mode == "second_source_denied" else
                                (("news_test", "fixture-a"), ("news_test", "fixture-b"))),
                ))
            if file_mode:
                _write_egress_manifest(manifest_path, grants)
            return composition_mod.build_private_adaptive_bindings(
                models, scope, current_grants=current_grants, report_row_limit=120,
                prediction_limit=4096, max_batches=16, max_recovery_calls=0,
                semantic_batch_request_limit=32, allow_index_grants=index_mode,
            )
        result = original_compose(config, env, project_root=project_root,
                                  _private_adaptive_factory=factory)
        compositions.append(result)
        return result

    if startup_mode:
        # Actual startup opt-in, NO injected composition or authorization callback.
        monkeypatch.setenv("SRAF_DEEP_ADAPTIVE_ENABLED", "1")
        monkeypatch.setenv("SRAF_DEEP_ADAPTIVE_INDEX_GRANTS", "1")
        monkeypatch.setenv("SRAF_DEEP_ADAPTIVE_GRANT_FILE", str(manifest_path))
        common = dict(owner_id="owner", owner_binding=active_account_binding("owner"),
                      endpoint="http://127.0.0.1:11434/api/chat", indexes=("news_test",))
        grants.extend((
            DeepIndexEgressGrant(**common, model="synthetic-plan", purpose="preparation"),
            DeepIndexEgressGrant(**common, model="synthetic-semantic", purpose="semantic_batch"),
        ))
        _write_egress_manifest(manifest_path, grants)
    else:
        # Retain test-only injection for the earlier private composition cases.
        monkeypatch.setattr(composition_mod, "compose_deep_runtime", compose)
    calls = []
    batch_payloads = []
    planner_payloads = []
    report_inputs = []
    compressed_references = []
    original_compress = report_agent.compress_evidence

    def capture_compressed(*args, **kwargs):
        rows = original_compress(*args, **kwargs)
        # The wire projection may intentionally omit document IDs. Record
        # the actual compression map before projection, not a guessed ID.
        compressed_references.append({row["ref_no"]: row["id"] for row in rows})
        return rows

    monkeypatch.setattr(report_agent, "compress_evidence", capture_compressed)

    class Session:
        trust_env = True
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def post(self, url, **kw):
            assert self.trust_env is False and kw["allow_redirects"] is False
            data = kw["json"]
            assert url == "http://127.0.0.1:11434/api/chat"
            system, prompt = [m["content"] for m in data["messages"]]
            if system == query_terms.KEYWORD_EXTRACTION_SYSTEM_PROMPT:
                assert data["model"] == "synthetic-plan" and not fake.calls
                calls.append("keywords")
                return Response('["聯合國","外交回應"]')
            if system == query_terms.SYNONYM_EXPANSION_SYSTEM_PROMPT:
                assert data["model"] == "synthetic-plan" and not fake.calls
                calls.append("synonyms")
                return Response('{"聯合國":[],"外交回應":["外交聲明"]}')
            if system == SYSTEM_PROMPT:
                assert data["model"] == "synthetic-semantic"
                payload = json.loads(prompt)
                assert all("聯合國" in row["text"] for row in payload["evidence"])
                calls.append("batch")
                batch_payloads.append(payload)
                if mode == "batch_revoked":
                    grants.pop()
                if mode in ("index_file_revoked", "startup_file_revoked"):
                    _write_egress_manifest(manifest_path, grants[:1])
                result = {"results": [{"id": row["id"],
                           "matches": list(range(len(payload["targets"])))}
                          for row in payload["evidence"]]}
                return batch_response(json.dumps(result), model="synthetic-semantic")
            if data["model"] == "synthetic-plan":
                assert calls[-1] == "batch"
                calls.append("planner")
                planner_payloads.append(json.loads(prompt.split("\n", 1)[1]))
                return Response(json.dumps({
                    "action": "search", "reason_code": "COVERAGE_GAP",
                    "optional_terms": ["合作聲明"], "target_aspects": ["外交回應"],
                    "replacement_core_terms": ["聯合國", "外交回應"],
                    "replacement_term_groups": [["聯合國"], ["外交回應", "合作聲明"]],
                }, ensure_ascii=False))
            assert data["model"] == "synthetic-report"
            calls.append("report")
            report_inputs.append(json.loads(prompt))
            return Response("合成驗收報告：依來源1及來源2整理外交回應。")

    monkeypatch.setattr(requests, "Session", Session)
    with TestClient(app) as client:
        worker = app.state.report_job_worker
        store = app.state.report_job_store
        assert worker.thread.is_alive() and worker.store is store
        if startup_mode:
            runtime = worker.adaptive_runtime
            egress = runtime._check_preparation_egress.__self__
            assert type(egress.current_grants) is OperatorEgressGrantFile
            assert egress.current_grants.path == manifest_path
            assert egress.scope is app.state.deep_scope_policy
            assert egress is runtime._check_semantic_batch_egress.__self__
            assert runtime._cooperative_lexical_enabled
            assert not runtime._arc_deep_candidate_expansion_enabled
            assert not runtime._arc_deep_pressure_query_enabled
        else:
            assert worker.adaptive_runtime is compositions[0].runtime
            assert app.state.deep_scope_policy is compositions[0].policy
        admission = client.post("/v1/report/jobs/deep", headers=headers, json={"prompt": question})
        assert admission.status_code == 202, admission.text
        job_id = admission.json()["job_id"]
        deadline = monotonic() + 12
        while monotonic() < deadline:
            status = client.get(f"/v1/report/jobs/{job_id}", headers=headers)
            assert status.status_code == 200
            if status.json()["status"] in ("completed", "failed", "cancelled"):
                break
            sleep(0.05)
        persisted = store.get(job_id)
        checkpoint = NroundCheckpointStore(store.db_path).get_public(job_id)
        assert not forbidden
        assert startup_mode or grant_reads
        assert calls[:2] == ["keywords", "synonyms"]
        assert sdk_calls
        downloaded = client.get(f"/v1/report/jobs/{job_id}/word", headers=headers)
        if mode in ("complete", "index_grant_complete", "index_file_complete", "startup_file_complete") or duplicate_mode:
            assert persisted.status == "completed", (status.json(), calls, checkpoint)
            assert calls == ["keywords", "synonyms", "batch", "planner", "batch", "report"]
            assert len(fake.searches) == 2
            if duplicate_mode:
                assert len(planner_payloads) == 1
                proposal = planner_payloads[0]
                assert "cooperative_lexical_strategy" in proposal
                assert "fixture-a" not in json.dumps(proposal)
                assert "fixture-b" not in json.dumps(proposal)
                advisory = proposal.get("arc_advisory_read_only")
                assert (advisory is not None) is shadow_mode
                guidance = proposal["cooperative_lexical_strategy"].get("coverage_guidance_read_only")
                if shadow_mode:
                    assert "pressure_query_guidance" not in advisory
                    assert "candidate_expansion_guidance" not in advisory
                    assert guidance["goal"] == "broaden_source_discovery"
                    assert guidance["source_only_missing_aspect_positions"] == [0]
                else:
                    assert guidance is None
                # Same canonical duplicate appears in the second ES page.
                # Reuse can omit already-positive evidence; it must not
                # eliminate new source B from the model or final report.
                sizes = [len(p["evidence"]) for p in batch_payloads]
                assert sizes == ([2, 2] if shadow_mode else [2, 4])
                assert all("fixture-b" in row["text"] for row in batch_payloads[-1]["evidence"]
                           if shadow_mode)
                receipts = [json.loads(r.getMessage().split("SRAF_ARC_DEEP_BATCH_REUSE=", 1)[1])
                            for r in caplog.records if r.getMessage().startswith("SRAF_ARC_DEEP_BATCH_REUSE=")]
                assert len(receipts) == 2
                assert receipts[-1]["canonical_rows"] == 4
                assert receipts[-1]["reused_rows"] == (2 if shadow_mode else 0)
                assert receipts[-1]["fresh_rows"] == (2 if shadow_mode else 4)
                assert receipts[-1]["positive_verdicts_reused"] == (2 if shadow_mode else 0)
            assert len(report_inputs) == 1 and len(compressed_references) == 1
            wire_rows = report_inputs[0]["ev"]
            assert len(wire_rows) == 4
            refs = {row["ref_no"] for row in wire_rows}
            assert refs == {1, 2, 3, 4}
            assert set(compressed_references[0]) == refs
            from collections import Counter
            assert Counter(compressed_references[0].values()) == {"fixture-a": 2, "fixture-b": 2}
            # The two-source assertion is independent of the four reference IDs.
            path = tmp_path / "reports" / persisted.docx_basename
            assert downloaded.status_code == 200 and downloaded.content == path.read_bytes()
            assert "多輪分析範圍" in "\n".join(p.text for p in Document(path).paragraphs)
        else:
            assert persisted.status == "failed", (status.json(), calls, checkpoint)
            assert downloaded.status_code == 409 and not list((tmp_path / "reports").glob("*.docx"))
            assert not report_inputs and not compressed_references and "report" not in calls
            assert calls.count("batch") == 1
            assert len(fake.searches) == (2 if mode == "second_source_denied" else 1)
        print("SRAF_COMPOSED_E2E=" + json.dumps({
            "mode": mode, "status": persisted.status, "search_calls": len(fake.searches),
            "model_wire_calls": calls, "download_status": downloaded.status_code,
            "semantic_wire_rows": sum(len(p["evidence"]) for p in batch_payloads),
            "arc_shadow": shadow_mode, "synthetic": True,
        }, sort_keys=True))
    assert not worker.thread.is_alive()
    if not startup_mode:
        assert compositions[0]._closed
    assert app.state.deep_scope_policy is None


@pytest.mark.parametrize("bad", ["missing", "malformed", "index_without_opt_in"])
def test_actual_adaptive_startup_rejects_unverified_manifest(tmp_path, monkeypatch, bad):
    from api.services.sraf_deep_runtime_composition import DeepAdaptiveCompositionError
    from api.services.sraf_deep_model_egress import DeepIndexEgressGrant
    from api.services.sraf_deep_scope_policy import active_account_binding
    from test_sraf_deep_scope_policy import _write_egress_manifest
    app, _ = prepare(tmp_path, monkeypatch)
    path = tmp_path / "operator-grants.json"
    monkeypatch.setenv("SRAF_DEEP_ADAPTIVE_ENABLED", "1")
    monkeypatch.setenv("SRAF_DEEP_ADAPTIVE_GRANT_FILE", str(path))
    monkeypatch.setenv("SRAF_DEEP_ADAPTIVE_INDEX_GRANTS", "0")
    if bad == "malformed":
        path.write_text("broken", encoding="utf-8")
    elif bad == "index_without_opt_in":
        _write_egress_manifest(path, [DeepIndexEgressGrant(
            "owner", active_account_binding("owner"), "http://127.0.0.1:11434/api/chat",
            "synthetic-plan", "preparation", ("news_test",))])
    with pytest.raises(DeepAdaptiveCompositionError, match="deep_adaptive_grant_manifest_invalid"):
        with TestClient(app):
            pytest.fail("unverified adaptive startup")
    assert app.state.deep_scope_policy is None
    assert not (tmp_path / "lifespan.sqlite").exists()


@pytest.mark.parametrize("flag,expected", [("0", False), ("1", True)])
def test_initial_retention_real_lifespan_independent_of_deep(tmp_path, monkeypatch, flag, expected):
    app, _ = prepare(tmp_path, monkeypatch)
    monkeypatch.setenv("SRAF_DEEP_REPORT_ENABLED", "0")
    monkeypatch.setenv("SRAF_ORDINARY_INITIAL_RETENTION_ENABLED", flag)
    monkeypatch.setenv("SRAF_INITIAL_ARCHIVE_MAX_MIB", "64")
    with TestClient(app):
        assert app.state._ordinary_retention_pilot is expected
        assert app.state.deep_scope_policy is None
        assert app.state.report_job_store._initial_archive_limit() == 64 * 1024 * 1024
    assert app.state._ordinary_retention_pilot is False
    monkeypatch.delenv("SRAF_ORDINARY_INITIAL_RETENTION_ENABLED")
    monkeypatch.delenv("SRAF_INITIAL_ARCHIVE_MAX_MIB")
    with TestClient(app):
        assert app.state._ordinary_retention_pilot is False
        assert app.state.report_job_store._initial_archive_limit() == 512 * 1024 * 1024


@pytest.mark.parametrize("key,value", [
    ("SRAF_ORDINARY_INITIAL_RETENTION_ENABLED", "yes"),
    ("SRAF_INITIAL_ARCHIVE_MAX_MIB", "0"),
    ("SRAF_INITIAL_ARCHIVE_MAX_MIB", "513"),
    ("SRAF_INITIAL_ARCHIVE_MAX_MIB", "1.5"),
    ("SRAF_INITIAL_ARCHIVE_MAX_MIB", " 64"),
])
def test_invalid_initial_retention_config_fails_before_database(tmp_path, monkeypatch, key, value):
    app, _ = prepare(tmp_path, monkeypatch)
    monkeypatch.setenv("SRAF_DEEP_REPORT_ENABLED", "0")
    monkeypatch.delenv("SRAF_ORDINARY_INITIAL_RETENTION_ENABLED", raising=False)
    monkeypatch.delenv("SRAF_INITIAL_ARCHIVE_MAX_MIB", raising=False)
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match="initial_retention_(flag|capacity)_invalid"):
        with TestClient(app):
            pytest.fail("invalid retention configuration started")
    assert app.state._ordinary_retention_pilot is False
    assert not (tmp_path / "lifespan.sqlite").exists()
