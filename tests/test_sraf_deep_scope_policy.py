"""Actual user authentication + SQLite admission and Worker policy rechecks."""
from dataclasses import replace
import json

import pytest

import api.services.auth_store as auth_store_module
from api.services.auth_support import AuthUser
from api.services.auth_tokens import create_token
from api.security.principal import optional_principal
from api.security.models import AuthPrincipal
from api.security.scopes import REGISTERED_SCOPES
from api.services.report_job_store import ReportJobStore, IdempotencyConflict
from api.services.sraf_adaptive_job_runtime import AdaptiveJobIntent, ADAPTIVE_OWNER_BINDING
from api.services.sraf_deep_scope_policy import (
    DeepOwnerGrant, DeepScopePolicy, DeepScopeDenied, DeepQuestionUnsupported,
    compile_explicit_deep_question,
)
from api.routers.report_jobs import _view
from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore


QUESTION = "主題詞：聯合國、外交、合作\n事件期間：2023-08-01~2023-08-31\n分析面向：外交回應、合作進展"


def setup(tmp_path, monkeypatch):
    users = tmp_path / "users.json"
    bootstrap = tmp_path / "bootstrap.json"
    bootstrap.write_text(json.dumps({"superusers": [
        {"username": "owner", "password": "SyntheticOwnerPassword!2026"}]}), encoding="utf-8")
    monkeypatch.setenv("SRA_AUTH_USERS_FILE", str(users))
    monkeypatch.setenv("SRA_BOOTSTRAP_SUPERUSERS_FILE", str(bootstrap))
    monkeypatch.setenv("SRA_AUTH_SECRET", "synthetic-auth-key-" + "z" * 48)
    monkeypatch.setenv("SRA_EDITOR_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    auth = auth_store_module.AuthStore()
    monkeypatch.setattr(auth_store_module, "AUTH_STORE", auth)
    auth.register("other", "SyntheticOtherPassword!2026")
    auth.approve_user("other", "data_reader", approved_by="owner")
    def principal(name):
        row = auth.get_user(name)
        tok = create_token(AuthUser(name, row["role"], "active"), auth.get_user)
        return optional_principal("Bearer " + tok)
    owner = principal("owner")
    other = principal("other")
    policy = DeepScopePolicy((DeepOwnerGrant("owner", auth.get_user("owner")["created_at"],
                                            ("news_test",)),), 2)
    store = ReportJobStore(tmp_path / "jobs.db")
    store.initialize()
    return auth, store, policy, owner, other


def test_actual_authenticated_admission_immutable_scope_and_replay(tmp_path, monkeypatch):
    auth, store, policy, owner, other = setup(tmp_path, monkeypatch)
    prompt = " \n" + QUESTION + "\n "
    job, created = policy.admit(store, principal=owner, prompt=prompt, idempotency_key="a")
    assert created and job.prompt == prompt and job.owner_id == "owner"
    assert NroundCheckpointStore(store.db_path).get_public(job.job_id)["state"] == "QUEUED"
    assert ADAPTIVE_OWNER_BINDING in job.metadata
    view = _view(job)
    assert view["options"] == {} and view["metadata"] == {}
    assert "news_test" not in json.dumps(view)
    replay, created = policy.admit(store, principal=owner, prompt=prompt, idempotency_key="a")
    assert not created and replay.job_id == job.job_id
    with pytest.raises(IdempotencyConflict):
        policy.admit(store, principal=owner, prompt=QUESTION, idempotency_key="a")
    claim = store.claim_next()
    c = AdaptiveJobIntent.from_options(claim.options, claim.prompt).constraints
    assert policy.check_owner_index(claim, "news_test")
    assert not policy.check_owner_index(claim, "secret_index")
    assert policy.check_question_branches(claim, c, ("CANONICAL_MAIN",))
    assert not policy.check_question_branches(claim, c, ("CANONICAL_MAIN", "OTHER"))
    assert not policy.check_question_branches(claim, replace(c, allowed_indexes=("secret_index",)), ("CANONICAL_MAIN",))
    assert not policy.check_owner_index(replace(claim, metadata={}), "news_test")
    assert not policy.check_question_branches(replace(claim, prompt=QUESTION), c, ("CANONICAL_MAIN",))
    auth.reject_user("owner", rejected_by="operator")
    assert not policy.check_owner_index(claim, "news_test")
    assert not policy.check_question_branches(claim, c, ("CANONICAL_MAIN",))


def test_ungranted_service_and_unsupported_question_never_queue(tmp_path, monkeypatch):
    _, store, policy, owner, other = setup(tmp_path, monkeypatch)
    service = AuthPrincipal("service", "owner", None, REGISTERED_SCOPES, "key")
    for denied in (other, service):
        with pytest.raises(DeepScopeDenied):
            policy.admit(store, principal=denied, prompt=QUESTION, idempotency_key="a")
    for bad in (QUESTION + "\n額外指定欄位：SECRET", "分析美國經濟",
                QUESTION.replace("2023-08-01", "昨天"), QUESTION.replace("2023-08-31", "2023-02-30"),
                QUESTION.replace("聯合國", "排除聯合國"), QUESTION.replace("外交、合作", "外交、外交")):
        with pytest.raises(DeepQuestionUnsupported):
            policy.admit(store, principal=owner, prompt=bad, idempotency_key="a")
    assert store.list_owned_summaries(owner_kind="user", owner_id="owner") == []


def test_recreated_account_cannot_use_prior_grant(tmp_path, monkeypatch):
    auth, store, policy, owner, _ = setup(tmp_path, monkeypatch)
    job, _ = policy.admit(store, principal=owner, prompt=QUESTION, idempotency_key="a")
    original = auth.get_user("owner")
    real_get = auth.get_user
    def recreated(name):
        if name == "owner":
            return {**original, "created_at": "2099-01-01T00:00:00+00:00"}
        return real_get(name)
    monkeypatch.setattr(auth, "get_user", recreated)
    assert not policy.check_owner_index(job, "news_test")
    with pytest.raises(DeepScopeDenied):
        policy.admit(store, principal=owner, prompt=QUESTION, idempotency_key="b")
    replacement = DeepScopePolicy((DeepOwnerGrant("owner", recreated("owner")["created_at"],
                                                  ("news_test",)),), 2)
    assert not replacement.check_owner_index(job, "news_test")


def test_exact_literal_contract_and_unbounded_date():
    i = compile_explicit_deep_question(QUESTION.replace("2023-08-01~2023-08-31", "不限"), ("news_test",))
    assert i.constraints.event_date.source == "none"
    assert i.constraints.original_core_terms == ("聯合國", "外交", "合作")
    assert i.target_aspects == ("外交回應", "合作進展")
    with pytest.raises(DeepScopeDenied):
        DeepOwnerGrant("owner", "stamp", ("news*",))



def _egress_fixture(tmp_path, monkeypatch):
    from hashlib import sha256
    from api.services.sraf_deep_model_egress import DeepModelEgressGrant, PrivateModelEgressPolicy
    from api.services.sraf_nround_local_models import LocalDeepModels
    auth, store, scope, owner, _ = setup(tmp_path, monkeypatch)
    scope.admit(store, principal=owner, prompt=QUESTION, idempotency_key="egress")
    job = store.claim_next()
    intent = AdaptiveJobIntent.from_options(job.options, job.prompt)
    models = LocalDeepModels("http://127.0.0.1:11434", "planner:local", "semantic:local",
                            "report:local", 32768)
    common = dict(owner_id=job.owner_id, owner_binding=job.metadata[ADAPTIVE_OWNER_BINDING],
                  question_sha256=sha256(job.prompt.encode()).hexdigest(), endpoint=models.endpoint)
    prep = DeepModelEgressGrant(**common, model=models.planner_model, purpose="preparation")
    batch = DeepModelEgressGrant(**common, model=models.semantic_model, purpose="semantic_batch",
                                 sources=(("news_test", "allowed"),))
    grants = [prep, batch]
    policy = PrivateModelEgressPolicy(scope, models, lambda: tuple(grants))
    return auth, job, intent, policy, grants


def test_independent_preparation_egress_exact_question_and_revocation(tmp_path, monkeypatch):
    from agent.es.query_terms import (
        KEYWORD_EXTRACTION_SYSTEM_PROMPT, SYNONYM_EXPANSION_SYSTEM_PROMPT,
        render_keyword_prompt, render_synonym_prompt, _build_keyword_extraction_input,
    )
    auth, job, intent, policy, grants = _egress_fixture(tmp_path, monkeypatch)
    c = intent.constraints
    prompt = render_keyword_prompt(_build_keyword_extraction_input(job.prompt.strip()))
    synonym = render_synonym_prompt(job.prompt.strip(), ("外交", "合作"))
    check = policy.check_preparation
    assert check(job, c, prompt, KEYWORD_EXTRACTION_SYSTEM_PROMPT)
    assert check(job, c, synonym, SYNONYM_EXPANSION_SYSTEM_PROMPT)
    assert not check(job, c, prompt + " extra", KEYWORD_EXTRACTION_SYSTEM_PROMPT)
    assert not check(job, c, synonym + " extra", SYNONYM_EXPANSION_SYSTEM_PROMPT)
    assert not check(job, c, prompt, "other")
    prep = grants[0]
    for changed in (replace(prep, model="other"), replace(prep, endpoint="http://127.0.0.2:11434/api/chat"),
                    replace(prep, question_sha256="0"*64), replace(prep, owner_binding="0"*64)):
        grants[0] = changed
        assert not check(job, c, prompt, KEYWORD_EXTRACTION_SYSTEM_PROMPT)
    grants[0] = prep
    grants.append(prep)
    assert not check(job, c, prompt, KEYWORD_EXTRACTION_SYSTEM_PROMPT)
    grants.pop()
    grants.pop(0)
    assert policy.scope.check_owner_index(job, "news_test")
    assert not check(job, c, prompt, KEYWORD_EXTRACTION_SYSTEM_PROMPT)
    grants.insert(0, prep)
    auth.reject_user("owner", rejected_by="operator")
    assert not check(job, c, prompt, KEYWORD_EXTRACTION_SYSTEM_PROMPT)


def test_independent_batch_egress_exact_source_text_target_and_revocation(tmp_path, monkeypatch):
    from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
    from agent.adaptive_retrieval.evidence_ledger import PrivateCanonicalEvidence, _digest
    from agent.adaptive_retrieval.semantic_batch import (
        plan_semantic_batches, SemanticBatchLimits, SYSTEM_PROMPT,
    )
    _, job, intent, policy, grants = _egress_fixture(tmp_path, monkeypatch)
    c = intent.constraints
    targets = RequestWideCoverageEvaluator(constraints=c, target_aspects=intent.target_aspects).targets
    passage = PrivateCanonicalEvidence("synthetic evidence", "2023-08-03", (), ())
    sources = (("news_test", "allowed"),)
    rows = ((("a"*64, _digest(sources[0])), passage),)
    batch, = plan_semantic_batches(targets, (passage,), SemanticBatchLimits(120, 32768, 4096))
    check = policy.check_batch
    assert check(job, c, batch, rows, sources, SYSTEM_PROMPT)
    # Differential target masks may legitimately carry only a subset.
    masked, = plan_semantic_batches(targets[1:], (passage,), SemanticBatchLimits(120, 32768, 4096))
    assert check(job, c, masked, rows, sources, SYSTEM_PROMPT)
    foreign = (("news_test", "not-allowed"),)
    assert not check(job, c, batch, ((("a"*64, _digest(foreign[0])), passage),), foreign, SYSTEM_PROMPT)
    assert not check(job, c, batch, rows, foreign, SYSTEM_PROMPT)
    assert not check(job, c, batch, ((rows[0][0], replace(passage, text="altered")),), sources, SYSTEM_PROMPT)
    assert not check(job, c, replace(batch, prompt=batch.prompt.replace(targets[0].label, "ungranted target")),
                     rows, sources, SYSTEM_PROMPT)
    assert not check(job, c, batch, rows, sources, "other")
    grants.pop()
    assert policy.scope.check_owner_index(job, "news_test")
    assert not check(job, c, batch, rows, sources, SYSTEM_PROMPT)


def test_model_egress_snapshot_failure_denies(tmp_path, monkeypatch):
    from agent.es.query_terms import KEYWORD_EXTRACTION_SYSTEM_PROMPT, render_keyword_prompt
    _, job, intent, policy, _ = _egress_fixture(tmp_path, monkeypatch)
    def unavailable():
        raise RuntimeError("synthetic grant source unavailable")
    policy = replace(policy, current_grants=unavailable)
    assert not policy.check_preparation(job, intent.constraints, render_keyword_prompt(job.prompt),
                                        KEYWORD_EXTRACTION_SYSTEM_PROMPT)


def test_explicit_index_egress_requires_opt_in_and_independent_scope(tmp_path, monkeypatch):
    from agent.es.query_terms import KEYWORD_EXTRACTION_SYSTEM_PROMPT, render_keyword_prompt, _build_keyword_extraction_input
    from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
    from agent.adaptive_retrieval.evidence_ledger import PrivateCanonicalEvidence, _digest
    from agent.adaptive_retrieval.semantic_batch import plan_semantic_batches, SemanticBatchLimits, SYSTEM_PROMPT
    from api.services.sraf_deep_model_egress import DeepIndexEgressGrant
    auth, job, intent, policy, grants = _egress_fixture(tmp_path, monkeypatch)
    c = intent.constraints
    document_grants = tuple(grants)
    common = dict(owner_id=job.owner_id, owner_binding=job.metadata[ADAPTIVE_OWNER_BINDING],
                  endpoint=policy.models.endpoint, indexes=("news_test",))
    prep = DeepIndexEgressGrant(**common, model=policy.models.planner_model, purpose="preparation")
    batch_grant = DeepIndexEgressGrant(**common, model=policy.models.semantic_model, purpose="semantic_batch")
    grants[:] = [prep, batch_grant]
    prompt = render_keyword_prompt(_build_keyword_extraction_input(job.prompt.strip()))
    targets = RequestWideCoverageEvaluator(constraints=c, target_aspects=intent.target_aspects).targets
    passage = PrivateCanonicalEvidence("synthetic newly found evidence", "2023-08-03", (), ())
    sources = (("news_test", "new-document-never-prelisted"),)
    rows = ((("a"*64, _digest(sources[0])), passage),)
    batch, = plan_semantic_batches(targets, (passage,), SemanticBatchLimits(120, 32768, 4096))
    assert not policy.check_preparation(job, c, prompt, KEYWORD_EXTRACTION_SYSTEM_PROMPT)
    assert not policy.check_batch(job, c, batch, rows, sources, SYSTEM_PROMPT)
    policy = replace(policy, allow_index_grants=True)
    assert policy.check_preparation(job, c, prompt, KEYWORD_EXTRACTION_SYSTEM_PROMPT)
    assert policy.check_batch(job, c, batch, rows, sources, SYSTEM_PROMPT)
    assert not policy.check_preparation(job, c, prompt + " extra", KEYWORD_EXTRACTION_SYSTEM_PROMPT)
    assert not policy.check_batch(job, c, batch, ((rows[0][0], replace(passage, text="altered")),), sources, SYSTEM_PROMPT)
    foreign = (("other_index", sources[0][1]),)
    assert not policy.check_batch(job, c, batch, ((("a"*64, _digest(foreign[0])), passage),), foreign, SYSTEM_PROMPT)
    for bad in (replace(batch_grant, indexes=("other_index",)),
                replace(batch_grant, owner_binding="0"*64),
                replace(batch_grant, model="different-model"),
                replace(batch_grant, endpoint="http://127.0.0.2:11434/api/chat")):
        grants[1] = bad
        assert not policy.check_batch(job, c, batch, rows, sources, SYSTEM_PROMPT)
    grants[1] = batch_grant
    grants.append(document_grants[1])
    assert not policy.check_batch(job, c, batch, rows, sources, SYSTEM_PROMPT)
    grants.pop()
    grants.append(batch_grant)
    assert not policy.check_batch(job, c, batch, rows, sources, SYSTEM_PROMPT)
    grants.pop()
    grants.pop()
    assert policy.scope.check_owner_index(job, "news_test")
    assert not policy.check_batch(job, c, batch, rows, sources, SYSTEM_PROMPT)
    grants.append(batch_grant)
    auth.reject_user("owner", rejected_by="operator")
    assert not policy.check_preparation(job, c, prompt, KEYWORD_EXTRACTION_SYSTEM_PROMPT)
    assert not policy.check_batch(job, c, batch, rows, sources, SYSTEM_PROMPT)


@pytest.mark.parametrize("indexes", [(), ("news*",), ("news_test", "news_test"), ("..",), ["news_test"]])
def test_index_egress_rejects_ambiguous_dataset_names(indexes):
    from api.services.sraf_deep_model_egress import DeepIndexEgressGrant
    with pytest.raises(ValueError, match="deep_index_egress_grant_invalid"):
        DeepIndexEgressGrant("owner", "a"*64, "http://127.0.0.1:11434/api/chat",
                             "local-model", "semantic_batch", indexes)


def _write_egress_manifest(path, grants):
    import json
    from dataclasses import asdict
    from api.services.sraf_deep_model_egress import DeepIndexEgressGrant
    rows = [{"kind": "index" if type(g) is DeepIndexEgressGrant else "document", **asdict(g)}
            for g in grants]
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps({"version": 1, "grants": rows}), encoding="utf-8")
    temporary.replace(path)


def test_operator_grant_manifest_live_reload_and_fail_closed(tmp_path, monkeypatch):
    from agent.es.query_terms import KEYWORD_EXTRACTION_SYSTEM_PROMPT, render_keyword_prompt, _build_keyword_extraction_input
    from api.services.sraf_deep_model_egress import OperatorEgressGrantFile, DeepIndexEgressGrant
    _, job, intent, policy, grants = _egress_fixture(tmp_path, monkeypatch)
    path = tmp_path / "operator-grants.json"
    reader = OperatorEgressGrantFile(path)
    policy = replace(policy, current_grants=reader, allow_index_grants=True)
    c = intent.constraints
    prompt = render_keyword_prompt(_build_keyword_extraction_input(job.prompt.strip()))
    def allowed():
        return policy.check_preparation(job, c, prompt, KEYWORD_EXTRACTION_SYSTEM_PROMPT)
    assert not allowed()
    _write_egress_manifest(path, grants)
    assert reader() == tuple(grants)
    assert allowed()
    prep = grants[0]
    index = DeepIndexEgressGrant(prep.owner_id, prep.owner_binding, prep.endpoint,
                                prep.model, prep.purpose, ("news_test",))
    _write_egress_manifest(path, [index])
    assert reader() == (index,) and allowed()
    _write_egress_manifest(path, [])
    assert reader() == () and not allowed()
    _write_egress_manifest(path, [index])
    assert allowed()
    path.write_text('{"version": 1, "grants": [', encoding="utf-8")
    assert not allowed()
    _write_egress_manifest(path, [index, index])
    assert not allowed()
    _write_egress_manifest(path, [index])
    assert allowed()
    path.unlink()
    assert not allowed()
    path.mkdir()
    assert not allowed()


@pytest.mark.parametrize("raw", [
    b'{"version":1,"version":1,"grants":[]}', b'{"version":true,"grants":[]}',
    b'{"version":2,"grants":[]}', b'{"version":1,"grants":[],"extra":0}',
    b'{"version":1,"grants":[{"kind":"unknown"}]}', b'\xff',
    b" " * 1048577,
])
def test_operator_grant_manifest_rejects_invalid_or_oversized(tmp_path, raw):
    from api.services.sraf_deep_model_egress import OperatorEgressGrantFile
    path = tmp_path / "grants.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="^deep_egress_manifest_unverified$"):
        OperatorEgressGrantFile(path)()


def test_operator_grant_manifest_rejects_relative_and_symlink(tmp_path):
    from pathlib import Path
    from api.services.sraf_deep_model_egress import OperatorEgressGrantFile
    with pytest.raises(ValueError, match="^deep_egress_manifest_path_invalid$"):
        OperatorEgressGrantFile(Path("relative.json"))
    target = tmp_path / "target.json"
    _write_egress_manifest(target, [])
    link = tmp_path / "link.json"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation unavailable")
    with pytest.raises(ValueError, match="^deep_egress_manifest_unverified$"):
        OperatorEgressGrantFile(link)()


def test_operator_grant_manifest_rejects_group_writable_on_posix(tmp_path):
    import os
    from api.services.sraf_deep_model_egress import OperatorEgressGrantFile
    if os.name != "posix":
        pytest.skip("Windows ACL enforcement is deployment-owned")
    path = tmp_path / "grants.json"
    _write_egress_manifest(path, [])
    path.chmod(0o660)
    with pytest.raises(ValueError, match="^deep_egress_manifest_unverified$"):
        OperatorEgressGrantFile(path)()
