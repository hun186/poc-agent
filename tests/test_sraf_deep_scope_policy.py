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


def _ordinary_a6_policy_fixture(tmp_path, monkeypatch):
    import time
    from datetime import datetime, timezone, timedelta
    from agent.es.evidence_core.arc_ordinary_a6_selection import OrdinaryA6Batch, OrdinaryA6Passage
    from api.services.sraf_ordinary_a6_policy import OrdinaryA6OwnerGrant, bind_direct_ordinary_a6_policy

    auth, _, _, _, _ = setup(tmp_path, monkeypatch)
    # Real AuthStore generation and signed direct-user credential. Avoid
    # same-second creation/issuance ambiguity in this synthetic account.
    data = auth._read()
    stamp = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    data["users"]["owner"]["created_at"] = stamp
    auth._write(data)
    row = auth.get_user("owner")
    token = create_token(AuthUser("owner", row["role"], "active"), auth.get_user)
    authorization = "Bearer " + token
    principal = optional_principal(authorization)
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW", "shadow")
    monkeypatch.setenv("SRAF_ARC_REVIEW_EGRESS", "approved")
    monkeypatch.setenv("SRAF_ARC_REVIEW_VERIFIED_INDEX", "news_test")
    monkeypatch.setenv("SRAF_ARC_REVIEW_ENDPOINT", "https://review.example.invalid/api/chat")
    monkeypatch.setenv("SRAF_ARC_REVIEW_MODEL", "synthetic-model")
    monkeypatch.delenv("SRAF_ARC_REVIEW_CA_FILE", raising=False)
    grant = OrdinaryA6OwnerGrant("owner", stamp, "news_test", frozenset({"doc-1"}),
        "https://review.example.invalid/api/chat", "synthetic-model", True)
    current = [grant]
    batch = OrdinaryA6Batch("news_test", QUESTION,
        (frozenset({"聯合國"}), frozenset({"外交"}), frozenset({"合作"})),
        "2023-08-01", "2023-08-31", 0,
        (OrdinaryA6Passage(1, "doc-1", "synthetic passage", ("event-1",), 1),))
    args = dict(principal=principal, authorization=authorization, question=QUESTION,
        date_from=batch.date_from, date_to=batch.date_to, deadline=time.monotonic()+120,
        resolve_grant=lambda owner: current[0] if owner == "owner" else None)
    policy = bind_direct_ordinary_a6_policy(**args)
    assert callable(policy)
    call = dict(task="ordinary_a6_dual_verdict", batch=batch, endpoint=grant.endpoint,
                model=grant.model, verify=True)
    return auth, token, principal, grant, current, args, policy, call


def test_ordinary_a6_actual_direct_credential_and_separate_source_grant(tmp_path, monkeypatch):
    from api.services.sraf_ordinary_a6_policy import bind_direct_ordinary_a6_policy
    auth, token, principal, grant, current, args, policy, call = _ordinary_a6_policy_fixture(tmp_path, monkeypatch)
    assert policy(**call)
    batch = call["batch"]
    for changes in (
        {"task": "a8"},
        {"batch": replace(batch, question="other")},
        {"batch": replace(batch, date_from="2023-08-02")},
        {"batch": replace(batch, index="other")},
        {"batch": replace(batch, passages=(replace(batch.passages[0], source_id="doc-2"),))},
        {"endpoint": "https://other.example.invalid/api/chat"},
        {"model": "other-model"},
        {"verify": False},
        {"verify": 1},
    ):
        assert not policy(**{**call, **changes})
    for p in (replace(principal, kind="service"), replace(principal, credential_id="wrong"),
              replace(principal, account_created_at=grant.account_created_at),
              replace(principal, scopes=frozenset()), replace(principal, subject="other")):
        assert bind_direct_ordinary_a6_policy(**{**args, "principal": p}) is None
    assert bind_direct_ordinary_a6_policy(**{**args, "resolve_grant": lambda _: None}) is None
    current[0] = replace(grant, source_ids=frozenset({"doc-1", "doc-2"}))
    assert not policy(**call)
    current[0] = grant
    assert policy(**call)
    auth.deny_token(auth_store_module.parse_token(token))
    assert not policy(**call)
    assert bind_direct_ordinary_a6_policy(**args) is None


def test_ordinary_a6_live_account_generation_role_and_endpoint_changes(tmp_path, monkeypatch):
    auth, _, _, grant, current, args, policy, call = _ordinary_a6_policy_fixture(tmp_path, monkeypatch)
    assert policy(**call)
    monkeypatch.setenv("SRAF_ARC_REVIEW_MODEL", "changed-model")
    assert not policy(**call)
    monkeypatch.setenv("SRAF_ARC_REVIEW_MODEL", grant.model)
    assert policy(**call)
    data = auth._read()
    row = data["users"]["owner"]
    row["created_at"] = "2099-01-01T00:00:00+00:00"
    auth._write(data)
    assert not policy(**call)
    row["created_at"] = grant.account_created_at
    row["role"] = "data_reader"
    auth._write(data)
    assert not policy(**call)
    row["role"] = "superuser"
    row["token_version"] = int(row.get("token_version") or 0) + 1
    auth._write(data)
    assert not policy(**call)
