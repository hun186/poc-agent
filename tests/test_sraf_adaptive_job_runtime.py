"""Actual Worker dispatch + same-transaction intent registration (offline)."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import sqlite3

import pytest

from api.services.report_job_service import DEFAULT_REPORT_MODEL, create_job
from api.services.report_job_store import ADAPTIVE_JOB_OPTION, ReportJobStore, IdempotencyConflict
from api.services.report_job_worker import ReportJobWorker
from api.services.sraf_adaptive_job_runtime import AdaptiveJobIntent, AdaptiveJobRuntime, create_adaptive_job
from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
from test_sraf_nround_trusted_execution_loop import _setup, _verified_page
from test_sraf_nround_es_pit_adapter import FakeES


def _intent():
    _, constraints, *_ = _setup()
    return AdaptiveJobIntent(constraints, (("甲軸",), ("乙軸",), ("丙軸",)),
                             ("甲軸", "乙軸", "丙軸"), ("外交回應",))


def _queue(tmp_path):
    store = ReportJobStore(tmp_path / "jobs.db")
    store.initialize()
    return store


def _submit(store, key="deep-one", intent=None):
    return create_adaptive_job(store, intent=intent or _intent(), owner_id="owner",
                               idempotency_key=key, max_active_jobs=2)


def test_atomic_admission_replay_and_rollback(tmp_path):
    store = _queue(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        values = list(pool.map(lambda _: _submit(store), range(2)))
    assert sum(int(created) for _, created in values) == 1
    job = values[0][0]
    assert all(row.job_id == job.job_id for row, _ in values)
    ck = NroundCheckpointStore(store.db_path)
    assert ck.get_public(job.job_id)["state"] == "QUEUED"
    with sqlite3.connect(store.db_path) as con:
        con.execute("CREATE TRIGGER refuse_adaptive BEFORE INSERT ON sraf_nround_checkpoints "
                    "BEGIN SELECT RAISE(ABORT, 'PRIVATE_ROLLBACK'); END")
    with pytest.raises(sqlite3.IntegrityError):
        _submit(store, "deep-two")
    with sqlite3.connect(store.db_path) as con:
        assert con.execute("SELECT COUNT(*) FROM report_jobs").fetchone()[0] == 1
    other = replace(_intent(), target_aspects=("其他面向",))
    with pytest.raises(IdempotencyConflict):
        _submit(store, intent=other)


@pytest.mark.parametrize("pilot,mode", [(False, "shadow"), (True, "off"), (True, "shadow")])
@pytest.mark.parametrize("observe", [False, True, "ledger"])
def test_actual_worker_routes_deep_job_to_real_word_without_single_round(tmp_path, monkeypatch, pilot, mode, observe):
    from agent import report_agent
    import api.services.report_job_worker as worker_mod
    from docx import Document
    store = _queue(tmp_path)
    job, _ = _submit(store)
    fake = FakeES(_verified_page("A"), _verified_page("B"))
    calls, planner_inputs, semantic_calls = [], [], []
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", mode)
    for flag in ("GROUP_FREQUENCY", "RANK", "TIGHTEN", "RELAX", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    def forbid(*args, **kwargs):
        raise AssertionError("ordinary Agent must not execute")
    monkeypatch.setattr(worker_mod, "execute_agent_turn", forbid)
    monkeypatch.setattr(report_agent, "call_llm",
                        forbid)
    monkeypatch.setattr(report_agent, "REPORT_MODEL_ID", "ordinary:synthetic")
    def planner(prompt, *, system_prompt, timeout):
        assert 0 < timeout <= 60
        payload = json.loads(prompt.split("\n", 1)[1])
        planner_inputs.append(payload)
        term = ("各國外交立場" if payload.get("arc_advisory_read_only") is not None
                else "聯合國聲明")
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": [term], "target_aspects": ["外交回應"]},
                          ensure_ascii=False)
    def semantic(*args, timeout):
        assert 0 < timeout <= 60
        semantic_calls.append(1)
        return True
    runtime = AdaptiveJobRuntime(lambda: fake, planner, semantic,
                                 lambda j, i: j.owner_id == "owner" and i == "news_test",
                                 lambda j, c, branches: j.prompt == c.question and branches == ("CANONICAL_MAIN",),
                                 lambda *a, **k: calls.append(k["model"]) or "依來源1與來源2分析。",
                                 report_model_id="deep-report:synthetic",
                                 _arc_deep_hint_enabled=pilot)
    root = tmp_path / "reports"
    worker = ReportJobWorker(store, root, adaptive_runtime=runtime)
    claim = store.claim_next()
    from api.services import sraf_worker_timing_capture as timing
    from types import SimpleNamespace
    capture = timing.DeepWorkerTimingCapture()
    ticks = iter((1_000_000, 21_000_000, 31_000_000))
    monkeypatch.setattr(timing, "time", SimpleNamespace(
        monotonic_ns=lambda: next(ticks), time_ns=lambda: 2_000_000_000_000_000_000))
    if observe == "ledger":
        from test_sraf_report_job_progress import _eta_collection_fixture
        from tools.sraf_eta_worker_collection import execute_claim_with_eta_collection
        from tools.sraf_eta_ledger import read_eta_ledger
        epoch = 2_000_000_000_000
        epochs = iter((epoch, epoch+20, epoch+30))
        monkeypatch.setattr(timing, "time", SimpleNamespace(
            monotonic_ns=lambda: next(ticks), time_ns=lambda: next(epochs)*1_000_000))
        db = sqlite3.connect(tmp_path / "eta.sqlite")
        try:
            binding = _eta_collection_fixture(claim, db, mode="adaptive_multiround",
                                              phase="docx_export")
            collection = execute_claim_with_eta_collection(worker, claim, connection=db,
                                                            binding=binding, binding_attested=True)
            assert collection.status == "sample_stored"
            snapshot = read_eta_ledger(db, expected_plan_digest=binding.expected_plan_digest)
            assert snapshot.complete and snapshot.samples[0].duration_ms == 10
            assert snapshot.samples[0].profile.phase == "docx_export"
        finally:
            db.close()
    elif observe:
        worker.execute(claim, _eta_capture=capture)
    else:
        worker.execute(claim)
    persisted = store.get(job.job_id)
    if observe is True:
        result = capture.observation
        assert result.outcome == "word_committed"
        assert result.execution_mode == "adaptive_multiround"
        assert [(p.phase, p.duration_ms) for p in result.phases] == [
            ("agent_execution", 30), ("docx_export", 10)]
        assert job.job_id not in repr(result)
    else:
        assert capture.observation is None
    assert persisted.status == "completed"
    assert calls == ["deep-report:synthetic"]
    assert report_agent.REPORT_MODEL_ID == "ordinary:synthetic"
    assert len(fake.searches) == 2
    assert len(planner_inputs) == 1 and len(semantic_calls) == 8
    advisory = planner_inputs[0].get("arc_advisory_read_only")
    active = pilot and mode == "shadow"
    assert (advisory is not None) is active
    if active:
        assert advisory["round"] == 1
        assert advisory["advice"] == "inspect_low_incremental_gain"
        assert "PRIVATE" not in json.dumps(advisory)
    before, after = (request["body"] for request in fake.searches)
    bfilter = before["query"]["function_score"]["query"]["bool"]["filter"]
    afilter = after["query"]["function_score"]["query"]["bool"]["filter"]
    assert bfilter == afilter
    selected = "各國外交立場" if active else "聯合國聲明"
    other = "聯合國聲明" if active else "各國外交立場"
    assert selected not in json.dumps(before, ensure_ascii=False)
    assert selected in json.dumps(after, ensure_ascii=False)
    assert other not in json.dumps(after, ensure_ascii=False)
    assert selected not in json.dumps(afilter, ensure_ascii=False)
    assert [k for k, _ in fake.calls] == ["open", "search", "close"] * 2
    assert all(args["index"] == "news_test" for k, args in fake.calls if k == "open")
    assert "多輪分析範圍" in "\n".join(p.text for p in Document(root / persisted.docx_basename).paragraphs)


@pytest.mark.parametrize("mode", ["missing_runtime", "denied_policy", "missing_checkpoint", "tampered_intent"])
@pytest.mark.parametrize("observe", [False, True])
def test_deep_worker_fails_closed_without_ordinary_fallback(tmp_path, monkeypatch, mode, observe):
    import api.services.report_job_worker as worker_mod
    store = _queue(tmp_path)
    job, _ = _submit(store)
    def forbidden(*args, **kwargs):
        raise AssertionError("must not invoke provider")
    monkeypatch.setattr(worker_mod, "execute_agent_turn", forbidden)
    runtime = AdaptiveJobRuntime(forbidden, forbidden, forbidden,
                                 lambda *_: False, lambda *_: False, forbidden)
    if mode == "missing_runtime":
        runtime = None
    elif mode in ("missing_checkpoint", "tampered_intent"):
        with sqlite3.connect(store.db_path) as con:
            if mode == "missing_checkpoint":
                con.execute("DELETE FROM sraf_nround_checkpoints WHERE job_id=?", (job.job_id,))
            else:
                con.execute("UPDATE report_jobs SET options_json=? WHERE job_id=?",
                            (json.dumps({ADAPTIVE_JOB_OPTION: {"bad": True}}), job.job_id))
    root = tmp_path / "reports"
    from api.services import sraf_worker_timing_capture as timing
    from types import SimpleNamespace
    capture = timing.DeepWorkerTimingCapture()
    ticks = iter((1_000_000, 11_000_000))
    monkeypatch.setattr(timing, "time", SimpleNamespace(
        monotonic_ns=lambda: next(ticks), time_ns=lambda: 2_000_000_000_000_000_000))
    worker = ReportJobWorker(store, root, adaptive_runtime=runtime)
    worker.execute(store.claim_next(), **({"_eta_capture": capture} if observe else {}))
    assert store.get(job.job_id).status == "failed"
    assert not list(root.glob("*.docx"))
    if observe:
        assert capture.observation.outcome == "failed"
        assert capture.observation.execution_mode == "adaptive_multiround"
        assert [(p.phase, p.duration_ms) for p in capture.observation.phases] == [("agent_execution", 10)]
    else:
        assert capture.observation is None


def test_status_projection_hides_private_intent(tmp_path):
    from api.routers.report_jobs import _view, ReportJobCreate
    from pydantic import ValidationError
    job, _ = _submit(_queue(tmp_path))
    result = _view(job)
    assert result["execution_mode"] == "adaptive_multiround" and result["options"] == {}
    assert "news_test" not in json.dumps(result)
    with pytest.raises(ValidationError):
        ReportJobCreate(prompt=job.prompt, options=job.options)


def test_adaptive_admission_preserves_original_question_and_legacy_trim(tmp_path):
    store = _queue(tmp_path)
    intent = _intent()
    original = " \t" + intent.constraints.question + "\n "
    padded = replace(intent, constraints=replace(intent.constraints, question=original))
    job, created = _submit(store, intent=padded)
    assert created and job.prompt == original
    assert store.get(job.job_id).prompt == original
    assert AdaptiveJobIntent.from_options(job.options, job.prompt) == padded
    replay, created = _submit(store, intent=padded)
    assert not created and replay.job_id == job.job_id
    with pytest.raises(IdempotencyConflict):
        _submit(store, intent=intent)
    ordinary, _ = create_job(store, prompt=original, filename=None, session_id=None,
                             model=DEFAULT_REPORT_MODEL, options={}, metadata={},
                             idempotency_key="ordinary", owner_kind="user", owner_id="owner")
    assert ordinary.prompt == original.strip()


@pytest.mark.parametrize('model', ['', 'cloud:model', ' model', 123])
def test_runtime_rejects_invalid_explicit_deep_report_model(model):
    def forbidden(*a, **k):
        raise AssertionError('no provider work')
    with pytest.raises(ValueError, match='adaptive_runtime_model_invalid'):
        AdaptiveJobRuntime(forbidden, forbidden, forbidden, forbidden, forbidden,
                           forbidden, report_model_id=model)


@pytest.mark.parametrize("bad", [1, "true", None])
def test_runtime_arc_pilot_requires_literal_boolean(bad):
    def forbidden(*a, **k):
        raise AssertionError("no provider work")
    with pytest.raises(ValueError, match="adaptive_runtime_arc_pilot_invalid"):
        AdaptiveJobRuntime(forbidden, forbidden, forbidden, forbidden, forbidden,
                           forbidden, _arc_deep_hint_enabled=bad)


def test_arc_pilot_is_not_an_http_or_persisted_job_option(tmp_path):
    from api.routers.report_jobs import ReportJobCreate
    from pydantic import ValidationError
    store = _queue(tmp_path)
    job, _ = _submit(store)
    assert "_arc_deep_hint_enabled" not in json.dumps(job.options)
    with pytest.raises(ValidationError):
        ReportJobCreate(prompt=job.prompt, options={"_arc_deep_hint_enabled": True})


@pytest.mark.parametrize("bad", [1, "true", None])
def test_worker_cooperative_pilot_requires_literal_boolean(bad):
    with pytest.raises(ValueError, match="adaptive_runtime_arc_pilot_invalid"):
        AdaptiveJobRuntime(*(lambda *a, **k: None for _ in range(6)),
                           _cooperative_lexical_enabled=bad)


@pytest.mark.parametrize("flag", ["_arc_deep_candidate_expansion_enabled",
                                  "_arc_deep_pressure_query_enabled"])
def test_worker_rejects_incompatible_cooperative_pilot(flag):
    with pytest.raises(ValueError, match="adaptive_runtime_arc_pilot_invalid"):
        AdaptiveJobRuntime(*(lambda *a, **k: None for _ in range(6)),
                           _cooperative_lexical_enabled=True,
                           _arc_deep_hint_enabled=True, **{flag: True})


@pytest.mark.parametrize("mode", ["valid", "invalid", "revoked"])
def test_actual_worker_cooperative_lexical_path(tmp_path, monkeypatch, mode):
    from agent.adaptive_retrieval import es_pit_adapter, trusted_execution_loop
    import api.services.report_job_worker as worker_mod
    from docx import Document
    from test_sraf_nround_trusted_execution_loop import _cooperative_page

    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    def forbidden(*args, **kwargs):
        raise AssertionError("ordinary fallback must not execute")
    monkeypatch.setattr(worker_mod, "execute_agent_turn", forbidden)
    store = _queue(tmp_path)
    intent = _intent()
    job, _ = _submit(store, intent=intent)
    fake = FakeES(_verified_page("A"), _cooperative_page())
    queries, grants, assessed, plans, reports = [], [], [], [], []
    active = [True]
    original_query = es_pit_adapter.build_main_query_body
    original_grant = trusted_execution_loop.prepare_private_semantic_grant

    def capture_query(**kwargs):
        queries.append((tuple(kwargs["core_terms"]), tuple(kwargs["effective_terms"])))
        return original_query(**kwargs)

    def capture_grant(**kwargs):
        grants.append((tuple(frozenset(g) for g in kwargs["term_groups"]),
                       tuple(kwargs["effective_terms"])))
        return original_grant(**kwargs)

    def planner(prompt, *, system_prompt, timeout):
        plans.append(json.loads(prompt.split("\n", 1)[1]))
        proposal = {"action": "search", "reason_code": "COVERAGE_GAP",
                    "optional_terms": ["聯合國聲明"], "target_aspects": ["外交回應"],
                    "replacement_core_terms": ["甲軸", "外交回應"],
                    "replacement_term_groups": [["甲軸"], ["外交回應", "聯合國聲明"]]}
        if mode == "invalid":
            proposal["replacement_term_groups"] = [["甲軸"], ["外交回應"]]
        if mode == "revoked":
            active[0] = False
        return json.dumps(proposal, ensure_ascii=False)

    def semantic(target, evidence, *, timeout):
        assessed.append(evidence.text)
        return "甲軸" in evidence.text

    monkeypatch.setattr(es_pit_adapter, "build_main_query_body", capture_query)
    monkeypatch.setattr(trusted_execution_loop, "prepare_private_semantic_grant", capture_grant)
    runtime = AdaptiveJobRuntime(
        lambda: fake, planner, semantic,
        lambda j, i: active[0] and j.owner_id == "owner" and i == "news_test",
        lambda j, c, branches: active[0] and c == intent.constraints
        and j.prompt == c.question and branches == ("CANONICAL_MAIN",),
        lambda *a, **k: reports.append(k["model"]) or "依來源1與來源2分析。",
        report_model_id="deep-report:synthetic",
        _cooperative_lexical_enabled=True,
    )
    root = tmp_path / "reports"
    ReportJobWorker(store, root, adaptive_runtime=runtime).execute(store.claim_next())
    persisted = store.get(job.job_id)
    assert persisted.options == job.options
    assert len(plans) == 1
    first = intent.constraints.original_core_terms
    assert queries[0] == (first, first)
    assert grants[0] == (tuple(frozenset(g) for g in intent.term_groups),
                         intent.effective_terms)
    if mode != "valid":
        assert persisted.status == "failed"
        assert len(fake.searches) == len(queries) == len(grants) == 1
        assert not reports and not list(root.glob("*.docx"))
        return
    second = ("甲軸", "外交回應")
    combined = second + ("聯合國聲明",)
    assert queries == [(first, first), (second, combined)]
    assert grants[-1] == ((frozenset(("甲軸",)),
                           frozenset(("外交回應", "聯合國聲明"))), combined)
    assert any("聯合國聲明" in text for text in assessed)
    assert len(fake.searches) == 2
    filters = [q["body"]["query"]["function_score"]["query"]["bool"]["filter"]
               for q in fake.searches]
    assert filters[0] == filters[1]
    assert reports == ["deep-report:synthetic"]
    assert persisted.status == "completed"
    assert "多輪分析範圍" in "\n".join(
        p.text for p in Document(root / persisted.docx_basename).paragraphs)


def test_cooperative_pilot_not_public_or_persisted(tmp_path):
    from api.routers.report_jobs import ReportJobCreate
    from pydantic import ValidationError
    job, _ = _submit(_queue(tmp_path))
    assert "_cooperative_lexical_enabled" not in json.dumps(job.options)
    with pytest.raises(ValidationError):
        ReportJobCreate(prompt=job.prompt, options={"_cooperative_lexical_enabled": True})


@pytest.mark.parametrize("mode", ["success", "observed", "deny", "revoke", "lease_lost", "invalid", "locked", "default"])
def test_worker_original_preparation_under_owned_lease(tmp_path, monkeypatch, caplog, mode):
    from agent.adaptive_retrieval import es_pit_adapter, trusted_execution_loop
    from agent.es import query_terms
    import api.services.report_job_worker as worker_mod
    from test_sraf_nround_trusted_execution_loop import _cooperative_page
    from docx import Document

    monkeypatch.setenv("SRAF_ARC_MODE", "shadow" if mode == "observed" else "off")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow" if mode == "observed" else "off")
    for flag in ("GROUP_FREQUENCY", "RANK", "TIGHTEN", "RELAX", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    def forbid(*a, **k):
        raise AssertionError("ordinary transport must not execute")
    monkeypatch.setattr(worker_mod, "execute_agent_turn", forbid)
    monkeypatch.setattr(query_terms, "call_llm", forbid)
    store = _queue(tmp_path)
    intent = _intent()
    if mode == "locked":
        intent = replace(intent, constraints=replace(intent.constraints, keyword_policy="user_locked"))
    job, _ = _submit(store, intent=intent)
    checkpoint = NroundCheckpointStore(store.db_path)
    fake = FakeES(_verified_page("A"), _cooperative_page())
    prompts, grants, queries, evidence_groups, plans, reports, factory = [], [], [], [], [], [], []
    allowed = [True]
    original_query = es_pit_adapter.build_main_query_body
    original_grant = trusted_execution_loop.prepare_private_semantic_grant

    def capture_query(**kw):
        queries.append((tuple(kw["core_terms"]), tuple(kw["effective_terms"])))
        return original_query(**kw)
    def capture_grant(**kw):
        evidence_groups.append((tuple(frozenset(g) for g in kw["term_groups"]),
                                tuple(kw["effective_terms"])))
        return original_grant(**kw)

    def authorize(live, scope, prompt, system_prompt):
        assert live.job_id == job.job_id and live.status == "running"
        assert scope == intent.constraints and scope.question == live.prompt
        state = checkpoint.get_public(job.job_id)
        assert state["state"] == "RUNNING" and state["round_number"] == 0
        assert state["es_calls_this_round"] == 0
        grants.append((prompt, system_prompt))
        return mode != "deny" and allowed[0]

    def preparation(prompt, *, system_prompt, timeout):
        assert (prompt, system_prompt) in grants and 0 < timeout <= 60
        assert checkpoint.get_public(job.job_id)["round_number"] == 0
        prompts.append((prompt, system_prompt))
        if mode == "revoke":
            allowed[0] = False
        if mode == "lease_lost":
            checkpoint.interrupt_running()
        if mode == "invalid":
            return "[1]"
        return json.dumps(["甲軸", "乙軸"] if len(prompts) == 1 else
                          {"乙軸": ["丙軸"]}, ensure_ascii=False)

    def planner(prompt, *, system_prompt, timeout):
        plans.append(json.loads(prompt.split("\n", 1)[1]))
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": ["聯合國聲明"], "target_aspects": ["外交回應"],
                           "replacement_core_terms": ["甲軸", "外交回應"],
                           "replacement_term_groups": [["甲軸"], ["外交回應", "聯合國聲明"]]},
                          ensure_ascii=False)

    monkeypatch.setattr(es_pit_adapter, "build_main_query_body", capture_query)
    monkeypatch.setattr(trusted_execution_loop, "prepare_private_semantic_grant", capture_grant)
    runtime = AdaptiveJobRuntime(
        lambda: factory.append(1) or fake, planner,
        lambda target, evidence, timeout: "甲軸" in evidence.text,
        lambda j, i: j.owner_id == "owner" and i == "news_test",
        lambda j, c, branches: c == intent.constraints and branches == ("CANONICAL_MAIN",),
        lambda *a, **k: reports.append(1) or "依來源1與來源2分析。",
        _cooperative_lexical_enabled=True,
        _preparation_call=None if mode == "default" else preparation,
        _check_preparation_egress=None if mode == "default" else authorize,
    )
    root = tmp_path / "reports"
    ReportJobWorker(store, root, adaptive_runtime=runtime).execute(store.claim_next())
    persisted = store.get(job.job_id)
    assert persisted.options == job.options
    if mode in ("deny", "revoke", "lease_lost", "invalid"):
        assert len(prompts) == (0 if mode == "deny" else 1)
        assert persisted.status == "failed"
        assert checkpoint.get_public(job.job_id)["state"] in ("FAILED", "INTERRUPTED")
        assert not factory and not fake.calls and not plans and not reports
        assert not list(root.glob("*.docx"))
        return
    if mode in ("default", "locked"):
        assert not prompts and not grants
        assert queries[0][0] == intent.constraints.original_core_terms
        return
    assert len(prompts) == 2 and len(plans) == 1 and len(factory) == 1
    assert queries[0][0] == ("甲軸", "乙軸")
    from agent.es.zh_variants import expand_zh_script_variants
    expected_groups = (
        frozenset(expand_zh_script_variants("甲軸")),
        frozenset(expand_zh_script_variants("乙軸") + expand_zh_script_variants("丙軸")),
    )
    assert set(queries[0][1]) == set().union(*expected_groups)
    assert evidence_groups[0][1] == queries[0][1]
    assert evidence_groups[0][0] == expected_groups
    assert queries[1][0] == ("甲軸", "外交回應")
    assert plans[0]["cooperative_lexical_strategy"]["previous_executed_strategies"][0]["core_terms"] == ["甲軸", "乙軸"]
    assert persisted.status == "completed" and reports == [1]
    doc = Document(root / persisted.docx_basename)
    rendered = "\n".join(p.text for p in doc.paragraphs) + "\n" + "\n".join(
        cell.text for table in doc.tables for row in table.rows for cell in row.cells)
    assert "多輪分析範圍" in rendered
    stage_logs = [json.loads(row.getMessage().split("=", 1)[1]) for row in caplog.records
                  if row.getMessage().startswith("SRAF_ARC_DEEP_JOB_STAGE_COST=")]
    assert len(stage_logs) == int(mode == "observed")
    if stage_logs:
        assert stage_logs[0]["preparation_status"] == "completed"
        assert stage_logs[0]["preparation_claims"] == len(prompts) == 2
        assert "已核准整備呼叫 2 次" in rendered
        assert "報告回呼 1 次" in rendered


@pytest.mark.parametrize("kwargs", [
    {"_preparation_call": lambda *a: ""},
    {"_check_preparation_egress": lambda *a: True},
    {"_preparation_call": lambda *a: "", "_check_preparation_egress": lambda *a: True},
])
def test_preparation_callbacks_require_explicit_cooperative_pair(kwargs):
    with pytest.raises(ValueError, match="adaptive_runtime_preparation_invalid"):
        AdaptiveJobRuntime(*(lambda *a: None for _ in range(6)), **kwargs)


@pytest.mark.parametrize("mode", ["success", "deny", "revoke", "invalid", "budget", "lease_lost", "recover", "recovery_budget", "recovery_revoke"])
def test_actual_worker_semantic_batches_no_scalar_fallback(tmp_path, monkeypatch, mode):
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits, SYSTEM_PROMPT
    from docx import Document
    import api.services.report_job_worker as worker_mod
    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    def forbid(*args, **kwargs):
        raise AssertionError("scalar or ordinary fallback forbidden")
    monkeypatch.setattr(worker_mod, "execute_agent_turn", forbid)
    store = _queue(tmp_path)
    job, _ = _submit(store)
    checkpoint = NroundCheckpointStore(store.db_path)
    fake = FakeES(_verified_page("A"), _verified_page("B"))
    grants, calls, reports = [], [], []
    active = [True]

    def authorize(live, scope, batch, rows, sources, system_prompt):
        state = checkpoint.get_public(job.job_id)
        assert live == store.get(job.job_id) and live.status == "running"
        assert scope.question == live.prompt and system_prompt == SYSTEM_PROMPT
        assert state["state"] == "RUNNING" and state["round_number"] in (1, 2)
        assert len(rows) == batch.count
        assert 256 <= batch.response_bytes < 4096
        expected = "PRIVATE_DOC_A" if state["round_number"] == 1 else "PRIVATE_DOC_B"
        assert sources == (("news_test", expected),)
        assert all("PRIVATE_DOC" not in row["text"] for row in json.loads(batch.prompt)["evidence"])
        grants.append(batch.prompt)
        return mode != "deny" and active[0]

    def call(prompt, *, system_prompt, timeout):
        assert prompt in grants and 0 < timeout <= 60 and system_prompt == SYSTEM_PROMPT
        payload = json.loads(prompt)
        calls.append(payload)
        if mode == "revoke":
            active[0] = False
        if mode == "lease_lost":
            checkpoint.interrupt_running()
        if mode == "invalid" or (mode in ("recover", "recovery_budget", "recovery_revoke")
                                 and len(calls) == 1):
            if mode == "recovery_revoke":
                active[0] = False
            return "{}"
        return json.dumps({"results": [{"id": row["id"], "matches": [0, 1]}
                                      for row in payload["evidence"]]})

    def planner(prompt, **kwargs):
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": ["聯合國聲明"], "target_aspects": ["外交回應"]},
                          ensure_ascii=False)

    runtime = AdaptiveJobRuntime(
        lambda: fake, planner, forbid,
        lambda j, i: j.owner_id == "owner" and i == "news_test",
        lambda j, c, branches: j.prompt == c.question and branches == ("CANONICAL_MAIN",),
        lambda *a, **k: reports.append(1) or "依來源1與來源2分析。",
        _semantic_batch_limits=SemanticBatchLimits(120, 65536, 4096,
            max_recovery_calls=2 if mode in ("recover", "recovery_budget", "recovery_revoke") else 0,
            adaptive_output=True),
        _semantic_batch_call=call, _check_semantic_batch_egress=authorize,
        _semantic_batch_request_limit=1 if mode in ("budget", "recovery_budget") else 4,
    )
    root = tmp_path / "reports"
    ReportJobWorker(store, root, adaptive_runtime=runtime).execute(store.claim_next())
    persisted = store.get(job.job_id)
    assert persisted.options == job.options
    if mode in ("success", "recover"):
        if mode == "recover":
            assert [len(p["evidence"]) for p in calls] == [2, 1, 1, 2]
            assert [row["id"] for p in calls[1:3] for row in p["evidence"]] == [1, 2]
        else:
            assert len(calls) == 2 and sum(len(p["evidence"]) for p in calls) == 4
        assert len(fake.searches) == 2 and reports == [1]
        assert persisted.status == "completed"
        assert "多輪分析範圍" in "\n".join(
            p.text for p in Document(root / persisted.docx_basename).paragraphs)
    else:
        assert persisted.status == "failed" and not reports and not list(root.glob("*.docx"))
        assert len(calls) == (0 if mode == "deny" else 1)
        assert len(fake.searches) == (2 if mode == "budget" else 1)


@pytest.mark.parametrize("extra", [
    {"_semantic_batch_request_limit": 0},
    {"_semantic_batch_call": None},
    {"_check_semantic_batch_egress": None},
])
def test_batch_runtime_rejects_unverified_combinations(extra):
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
    kwargs = dict(_semantic_batch_limits=SemanticBatchLimits(120, 65536, 4096),
                  _semantic_batch_call=lambda **k: "", _check_semantic_batch_egress=lambda *a: True,
                  _semantic_batch_request_limit=4)
    kwargs.update(extra)
    with pytest.raises(ValueError, match="adaptive_runtime_semantic_batch_invalid"):
        AdaptiveJobRuntime(*(lambda *a: None for _ in range(6)), **kwargs)


def test_worker_rejects_local_batch_capacity_mismatch():
    from api.services.sraf_nround_local_models import LocalDeepModels, LocalSemanticBatchTransport
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
    adapter = LocalSemanticBatchTransport(
        LocalDeepModels("http://127.0.0.1:11434", "p", "s", "r", 32768), 120)
    with pytest.raises(ValueError, match="adaptive_runtime_semantic_batch_capacity_mismatch"):
        AdaptiveJobRuntime(*(lambda *a: None for _ in range(6)),
                           _semantic_batch_limits=SemanticBatchLimits(120, 65536, 4096),
                           _semantic_batch_call=adapter, _check_semantic_batch_egress=lambda *a: True,
                           _semantic_batch_request_limit=4)
    runtime = AdaptiveJobRuntime(*(lambda *a: None for _ in range(6)),
                           _semantic_batch_limits=adapter.limits,
                           _semantic_batch_call=adapter, _check_semantic_batch_egress=lambda *a: True,
                           _semantic_batch_request_limit=4)
    assert runtime._semantic_batch_limits is adapter.limits


@pytest.mark.parametrize("case", ["reuse", "disabled", "modified", "partial", "partial_split", "revoked", "denied", "second_job"])
def test_actual_worker_batch_reuse_completed_exact_rows_only(tmp_path, monkeypatch, caplog, case):
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
    from test_sraf_nround_es_pit_adapter import _page
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow")
    for flag in ("GROUP_FREQUENCY", "RANK", "TIGHTEN", "RELAX", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    store = _queue(tmp_path)
    calls, reports, grants = [], [], []
    def forbid(*args, **kwargs):
        raise AssertionError("scalar fallback forbidden")
    def run(key):
        job, _ = _submit(store, key)
        checkpoint = NroundCheckpointStore(store.db_path)
        repeated = _verified_page("A")["hits"]["hits"][0]
        if case == "modified":
            repeated["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] += "新增資訊"
        fake = FakeES(_verified_page("A"), _page([repeated, *_verified_page("B")["hits"]["hits"]]))
        def authorize(live, scope, batch, rows, sources, system_prompt):
            number = checkpoint.get_public(job.job_id)["round_number"]
            assert live == store.get(job.job_id)
            grants.append((number, sources))
            if number == 2 and ("news_test", "PRIVATE_DOC_A") in sources:
                if case == "revoked":
                    monkeypatch.setenv("SRAF_ARC_STRATEGY", "off")
                if case == "denied":
                    return False
            return True
        def call(prompt, *, system_prompt, timeout):
            number = checkpoint.get_public(job.job_id)["round_number"]
            payload = json.loads(prompt)
            entries = payload["evidence"]
            calls.append((key, number, len(entries)))
            matches = [0] if case in ("partial", "partial_split") and number == 1 else list(range(len(payload["targets"])))
            return json.dumps({"results": [{"id": row["id"], "matches": matches} for row in entries]})
        def planner(prompt, **kwargs):
            return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                               "optional_terms": ["聯合國聲明"], "target_aspects": ["外交回應"]},
                              ensure_ascii=False)
        runtime = AdaptiveJobRuntime(lambda: fake, planner, forbid,
            lambda j, i: j.owner_id == "owner" and i == "news_test",
            lambda j, c, branches: j.prompt == c.question and branches == ("CANONICAL_MAIN",),
            lambda *a, **k: reports.append(key) or "依來源1與來源2分析。",
            _arc_deep_semantic_reuse_enabled=case != "disabled",
            _semantic_batch_limits=SemanticBatchLimits(8 if case == "partial_split" else 120,
                65536, 4096, adaptive_output=True),
            _semantic_batch_call=call, _check_semantic_batch_egress=authorize,
            _semantic_batch_request_limit=3 if case == "partial_split" else 2)
        root = tmp_path / key
        ReportJobWorker(store, root, adaptive_runtime=runtime).execute(store.claim_next())
        persisted = store.get(job.job_id)
        if case in ("revoked", "denied"):
            assert persisted.status == "failed" and not list(root.glob("*.docx"))
        else:
            assert persisted.status == "completed" and list(root.glob("*.docx"))
    run("first")
    if case == "second_job":
        run("second")
    if case == "denied":
        assert calls == [("first", 1, 2)] and not reports
    elif case == "revoked":
        assert not reports and calls == [("first", 1, 2)]
    elif case == "partial_split":
        assert calls == [("first", 1, 2), ("first", 2, 2), ("first", 2, 2)]
        assert reports == ["first"]
        receipts = [json.loads(row.getMessage().split("SRAF_ARC_DEEP_BATCH_REUSE=", 1)[1])
                    for row in caplog.records if row.getMessage().startswith("SRAF_ARC_DEEP_BATCH_REUSE=")]
        assert receipts[1]["partially_reused_rows"] == 2
        assert receipts[1]["positive_verdicts_reused"] == 2
        assert receipts[1]["fresh_logical_checks"] == 6
        assert receipts[1]["batch_calls_claimed"] == 2
        costs = [json.loads(row.getMessage().split("SRAF_ARC_DEEP_BATCH_ROUND_COST=", 1)[1])
                 for row in caplog.records if row.getMessage().startswith("SRAF_ARC_DEEP_BATCH_ROUND_COST=")]
        assert len(costs) == 2
        assert costs[1]["positive_verdicts_reused"] == 2
        assert costs[1]["fresh_logical_checks"] == 6
        assert costs[1]["batch_callback_attempts"] == 2
    else:
        expected = {"disabled": 4, "partial": 4, "modified": 3}.get(case, 2)
        assert calls[:2] == [("first", 1, 2), ("first", 2, expected)]
        assert reports[0] == "first"
        if case == "second_job":
            assert calls[2:] == [("second", 1, 2), ("second", 2, 2)]
        if case != "disabled":
            receipts = [json.loads(row.getMessage().split("SRAF_ARC_DEEP_BATCH_REUSE=", 1)[1])
                        for row in caplog.records if row.getMessage().startswith("SRAF_ARC_DEEP_BATCH_REUSE=")]
            assert receipts[0]["reused_rows"] == 0
            assert receipts[1]["reused_rows"] == 4 - expected
            assert receipts[1]["batch_calls_claimed"] == 1
    assert any(number == 2 and ("news_test", "PRIVATE_DOC_A") in sources for number, sources in grants)


@pytest.mark.parametrize("mode", ["enabled", "off", "recover"])
def test_actual_worker_batch_cost_reaches_next_planner_without_scalar_cost(tmp_path, monkeypatch, caplog, mode):
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off" if mode == "off" else "shadow")
    for flag in ("GROUP_FREQUENCY", "RANK", "TIGHTEN", "RELAX", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    store = _queue(tmp_path)
    job, _ = _submit(store)
    fake = FakeES(_verified_page("A"), _verified_page("B"))
    calls, planner_inputs = [], []
    def forbid(*args, **kwargs):
        raise AssertionError("scalar fallback forbidden")
    def call(prompt, *, system_prompt, timeout):
        payload = json.loads(prompt)
        calls.append((prompt, system_prompt))
        if mode == "recover" and len(calls) == 1:
            return "{}"
        return json.dumps({"results": [{"id": row["id"], "matches": list(range(len(payload["targets"])))}
                                     for row in payload["evidence"]]})
    def planner(prompt, **kwargs):
        payload = json.loads(prompt.split("\n", 1)[1])
        planner_inputs.append(payload)
        outcome = payload.get("arc_advisory_read_only", {}).get("previous_round_outcome", {})
        cost = outcome.get("batch_semantic_cost")
        if mode == "off":
            assert cost is None
        else:
            assert cost["batch_callback_attempts"] == (3 if mode == "recover" else 1)
            assert cost["planned_batches"] == 1
            assert cost["recovery_callback_attempts"] == (2 if mode == "recover" else 0)
            assert cost["canonical_rows"] == 2
            assert cost["fresh_logical_checks"] == 4 and cost["positive_verdicts_reused"] == 0
            assert cost["input_bytes"] == sum(len(p.encode("utf-8")) + len(s.encode("utf-8")) for p, s in calls)
            assert cost["provider_llm_calls"] is None and cost["prompt_tokens"] is None
            assert cost["missing_aspects"] and "PRIVATE" not in json.dumps(cost)
            shared = cost["shared_round_cost"]
            assert shared["es_sdk_attempts"] == 3
            assert shared["planner_callback_attempts"] == 0
            assert shared["unused_batch_slots_at_round_end"] == (1 if mode == "recover" else 3)
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": ["聯合國聲明"], "target_aspects": ["外交回應"]}, ensure_ascii=False)
    runtime = AdaptiveJobRuntime(lambda: fake, planner, forbid,
        lambda j, i: j.owner_id == "owner" and i == "news_test",
        lambda j, c, branches: j.prompt == c.question and branches == ("CANONICAL_MAIN",),
        lambda *a, **k: "依來源1與來源2分析。",
        _arc_deep_hint_enabled=True, _arc_deep_feedback_enabled=True,
        _semantic_batch_limits=SemanticBatchLimits(120, 65536, 4096, adaptive_output=True,
            max_recovery_calls=2 if mode == "recover" else 0),
        _semantic_batch_call=call, _check_semantic_batch_egress=lambda *a: True,
        _semantic_batch_request_limit=4)
    root = tmp_path / "reports"
    ReportJobWorker(store, root, adaptive_runtime=runtime).execute(store.claim_next())
    assert store.get(job.job_id).status == "completed"
    assert len(planner_inputs) == 1 and len(calls) == (4 if mode == "recover" else 2)
    assert bool(list(root.glob("*.docx")))
    observed = [json.loads(row.getMessage().split("SRAF_ARC_DEEP_BATCH_ROUND_COST=", 1)[1])
                for row in caplog.records if row.getMessage().startswith("SRAF_ARC_DEEP_BATCH_ROUND_COST=")]
    assert len(observed) == (0 if mode == "off" else 2)
    from docx import Document
    doc = Document(next(root.glob("*.docx")))
    rendered = "\n".join(p.text for p in doc.paragraphs) + "\n" + "\n".join(
        cell.text for table in doc.tables for row in table.rows for cell in row.cells)
    assert ("智慧檢索資源觀測" in rendered) is (mode != "off")
    if mode != "off":
        assert f"批次回呼 {len(calls)} 次" in rendered
        assert "ES SDK 呼叫 6 次" in rendered
        assert "供應端 Token 未觀測" in rendered
        assert "前置詞彙整備" in rendered and "已核准整備呼叫 0 次" in rendered
        assert "報告回呼 1 次" in rendered and "匯出前任務耗時" in rendered
        assert f"局部切割 {int(mode == 'recover')} 次" in rendered
        assert f"無效回應 {int(mode == 'recover')} 次" in rendered
    stage_logs = [json.loads(row.getMessage().split("=", 1)[1]) for row in caplog.records
                  if row.getMessage().startswith("SRAF_ARC_DEEP_JOB_STAGE_COST=")]
    assert len(stage_logs) == (0 if mode == "off" else 1)
    if stage_logs:
        stage = stage_logs[0]
        assert stage["scope"] == "claimed_runner_to_committed_word_excludes_queue"
        assert stage["report_callbacks"] == 1
        assert stage["word_bytes"] == next(root.glob("*.docx")).stat().st_size
        assert stage["total_elapsed_ms"] >= (stage["pre_export_elapsed_ms"]
                + stage["word_build_elapsed_ms"] + stage["word_commit_elapsed_ms"])
        assert "PRIVATE" not in json.dumps(stage)


def test_batch_round_cost_invalid_or_inconsistent_counts_abstain():
    from agent.adaptive_retrieval.arc_deep_planner_hint import DeepBatchRoundCost
    cost = DeepBatchRoundCost(2, 1, 1, 512, 128, 3, (1, 2), (1, 0))
    assert cost.payload()["fresh_logical_checks"] == 3
    for changes in ({"callback_attempts": 0}, {"input_bytes": 0},
                    {"fresh_by_target": (0, 2)}, {"rows": True},
                    {"callback_attempts": 18}, {"output_bytes": -1}):
        assert replace(cost, **changes).payload() is None
    assert replace(cost, output_bytes=None).payload()["output_bytes"] is None


@pytest.mark.parametrize("case", ["enabled", "disabled", "metrics_off", "progress"])
def test_actual_worker_batch_stagnation_uses_completed_fresh_target_checks(tmp_path, monkeypatch, case):
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
    from test_sraf_nround_es_pit_adapter import _page
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "off" if case == "metrics_off" else "shadow")
    for flag in ("GROUP_FREQUENCY", "RANK", "TIGHTEN", "RELAX", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    store = _queue(tmp_path)
    job, _ = _submit(store)
    checkpoint = NroundCheckpointStore(store.db_path)
    fourth = _page(_verified_page("D")["hits"]["hits"] + _verified_page("E")["hits"]["hits"])
    fake = FakeES(_verified_page("A"), _verified_page("B"), _verified_page("C"), fourth)
    calls, prompts, reports = [], [], []
    def forbid(*args, **kwargs):
        raise AssertionError("scalar fallback forbidden")
    def call(prompt, *, system_prompt, timeout):
        number = checkpoint.get_public(job.job_id)["round_number"]
        calls.append(number)
        payload = json.loads(prompt)
        matches = list(range(len(payload["targets"]))) if number == 4 else (
            [i for i, target in enumerate(payload["targets"]) if target["kind"] == "entity"] if number == 1 else
            [i for i, target in enumerate(payload["targets"]) if target["kind"] == "aspect"]
            if case == "progress" and number == 3 else [])
        return json.dumps({"results": [{"id": row["id"], "matches": matches}
                                     for row in payload["evidence"]]})
    def planner(prompt, **kwargs):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        terms = ("外交聲明", "國際回應", "外交斡旋")
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": [terms[len(prompts)-1]], "target_aspects": ["外交回應"]},
                          ensure_ascii=False)
    runtime = AdaptiveJobRuntime(lambda: fake, planner, forbid,
        lambda j, i: j.owner_id == "owner" and i == "news_test",
        lambda j, c, branches: j.prompt == c.question and branches == ("CANONICAL_MAIN",),
        lambda *a, **k: reports.append(1) or "依來源1與來源2分析。",
        _arc_deep_hint_enabled=True, _arc_deep_feedback_enabled=True,
        _arc_deep_batch_decision_enabled=case != "disabled",
        _semantic_batch_limits=SemanticBatchLimits(120, 65536, 4096, adaptive_output=True),
        _semantic_batch_call=call, _check_semantic_batch_egress=lambda *a: True,
        _semantic_batch_request_limit=4)
    root = tmp_path / "reports"
    ReportJobWorker(store, root, adaptive_runtime=runtime).execute(store.claim_next())
    stopped = case == "enabled"
    assert calls == list(range(1, 4 if stopped else 5))
    assert len(prompts) == (2 if stopped else 3)
    assert len(fake.searches) == len(calls)
    if stopped:
        assert store.get(job.job_id).status == "failed" and not reports
        assert not list(root.glob("*.docx"))
    else:
        assert store.get(job.job_id).status == "completed" and reports == [1]
        assert list(root.glob("*.docx"))
    if case not in ("disabled", "metrics_off"):
        facets = prompts[1]["arc_advisory_read_only"]["facet_marginal_feedback"]
        assert facets["assessment_mode"] == "batch"
        assert facets["shared_round_cost"]["batch_callback_attempts"] == 1
        assert "semantic_callback_attempts" not in facets["shared_round_cost"]
        assert all(row["fresh_logical_checks"] == 2 for row in facets["missing_aspects"])


def test_worker_batch_decision_pilot_requires_batch_and_feedback():
    with pytest.raises(ValueError, match="adaptive_runtime_batch_decision_invalid"):
        AdaptiveJobRuntime(*(lambda *a: None for _ in range(6)),
                           _arc_deep_batch_decision_enabled=True)


@pytest.mark.parametrize("case", ["pilot", "rank_off", "limited", "revoked"])
def test_actual_worker_a4_batch_priority_preserves_all_rows_and_capacity(tmp_path, monkeypatch, case):
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
    from agent.adaptive_retrieval import private_semantic_binding as binding
    from test_sraf_nround_es_pit_adapter import _page
    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    monkeypatch.setenv("SRAF_ARC_GROUP_FREQUENCY", "shadow")
    monkeypatch.setenv("SRAF_ARC_GROUP_FREQUENCY_MAX_HITS", "16" if case == "limited" else "128")
    monkeypatch.setenv("SRAF_ARC_DEEP_RESOURCE_METRICS", "shadow")
    for flag in ("DEEP_FREQUENCY", "REVIEW_DEEP", "TIGHTEN", "RELAX"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    store = _queue(tmp_path)
    intent = _intent()
    intent = replace(intent, constraints=replace(intent.constraints,
        original_core_terms=("甲軸", "乙軸", "丙軸", "丁軸")),
        term_groups=(("甲軸",), ("乙軸",), ("丙軸",), ("丁軸",)),
        effective_terms=("甲軸", "乙軸", "丙軸", "丁軸"))
    original = binding.observe_canonical_round
    rank_snapshots = []
    def capture(*args, **kwargs):
        observation = original(*args, **kwargs)
        ranked = kwargs.get("_private_rank_order")
        if ranked:
            rank_snapshots.append(tuple(ranked))
        return observation
    monkeypatch.setattr(binding, "observe_canonical_round", capture)
    def execute(enabled, key):
        monkeypatch.setenv("SRAF_ARC_RANK", "off" if case == "rank_off" else "shadow")
        job, _ = _submit(store, key, intent)
        hits = []
        for i in range(24):
            hit = _verified_page(f"A{i:02}", count=1)["hits"]["hits"][0]
            hit["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] = (
                ("甲軸乙軸丙軸" if i < 12 else "甲軸乙軸丙軸丁軸") + f"資訊{i:02}")
            hits.append(hit)
        fake = FakeES(_page(hits))
        calls, pairs, reports = [], {}, []
        def forbid(*args, **kwargs):
            raise AssertionError("unexpected planner/scalar fallback")
        def authorize(live, scope, batch, rows, sources, system_prompt):
            pairs[batch.prompt] = tuple(row[0] for row in rows)
            return True
        def call(prompt, *, system_prompt, timeout):
            payload = json.loads(prompt)
            calls.append(pairs[prompt])
            if enabled and case == "revoked" and len(calls) == 1:
                monkeypatch.setenv("SRAF_ARC_RANK", "off")
            return json.dumps({"results": [{"id": row["id"], "matches": list(range(len(payload["targets"])))}
                                         for row in payload["evidence"]]})
        runtime = AdaptiveJobRuntime(lambda: fake, forbid, forbid,
            lambda j, i: j.owner_id == "owner" and i == "news_test",
            lambda j, c, branches: j.prompt == c.question and branches == ("CANONICAL_MAIN",),
            lambda *a, **k: reports.append(1) or "依來源1與來源2分析。",
            _arc_deep_semantic_rank_enabled=enabled,
            _semantic_batch_limits=SemanticBatchLimits(8, 65536, 4096, adaptive_output=True),
            _semantic_batch_call=call, _check_semantic_batch_egress=authorize,
            _semantic_batch_request_limit=12)
        root = tmp_path / key
        ReportJobWorker(store, root, adaptive_runtime=runtime).execute(store.claim_next())
        assert store.get(job.job_id).status == "completed"
        assert reports == [1] and list(root.glob("*.docx"))
        assert len(fake.searches) == 1 and len(calls) == 12
        from docx import Document
        doc = Document(next(root.glob("*.docx")))
        rendered = "\n".join(p.text for p in doc.paragraphs) + "\n" + "\n".join(
            cell.text for table in doc.tables for row in table.rows for cell in row.cells)
        expected_ranked = (12 if enabled and case == "pilot" else
                           1 if enabled and case == "revoked" else 0)
        assert f"排序優先派送 {expected_ranked} 批" in rendered
        assert f"排序撤銷恢復原序 {int(enabled and case == 'revoked')} 波" in rendered
        return calls
    baseline = execute(False, "baseline")
    actual = execute(True, "ranked")
    assert sorted(actual) == sorted(baseline)
    if case in ("rank_off", "limited"):
        assert actual == baseline
    else:
        order = {pair: i for i, pair in enumerate(rank_snapshots[-1])}
        ranked = sorted(baseline, key=lambda group: min(order[pair] for pair in group))
        assert actual[0] == ranked[0]
        assert actual == (ranked if case == "pilot" else
                          [ranked[0], *(group for group in baseline if group != ranked[0])])


@pytest.mark.parametrize("case", ["filled", "partial", "rejected", "cap", "revoked"])
def test_actual_worker_a6_stages_strict_before_optional_and_shares_batch_limits(tmp_path, monkeypatch, caplog, case):
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
    from test_sraf_nround_es_pit_adapter import _page
    for flag in ("MODE", "STRATEGY", "RELAX", "DEEP_RESOURCE_METRICS"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "shadow")
    for flag in ("GROUP_FREQUENCY", "RANK", "TIGHTEN", "BILINGUAL", "DEEP_FREQUENCY", "REVIEW_DEEP"):
        monkeypatch.setenv("SRAF_ARC_" + flag, "off")
    monkeypatch.setenv("SRAF_EVIDENCE_RESCUE", "0")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "0")
    store = _queue(tmp_path)
    old = _intent()
    intent = replace(old, constraints=replace(old.constraints, question="主題：甲軸\n" + old.constraints.question),
                     target_aspects=("乙軸", "丙軸"))
    job, _ = _submit(store, intent=intent)
    checkpoint = NroundCheckpointStore(store.db_path)
    first = _verified_page("A", count=1)["hits"]["hits"]
    second = [_verified_page(name, count=1)["hits"]["hits"][0] for name in ("B", "C", "D")]
    for name, axis in (("E", "乙軸"), ("F", "丙軸")):
        hit = _verified_page(name, count=1)["hits"]["hits"][0]
        hit["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] = "甲軸" + axis + "增補候選"
        second.append(hit)
    third = _verified_page("G", count=2)["hits"]["hits"]
    fake = FakeES(_page(first), _page(second), _page(third))
    calls, prompts, reports = [], [], []
    def forbid(*args, **kwargs):
        raise AssertionError("scalar fallback forbidden")
    def call(prompt, *, system_prompt, timeout):
        number = checkpoint.get_public(job.job_id)["round_number"]
        payload = json.loads(prompt)
        calls.append((number, tuple(row["text"] for row in payload["evidence"])))
        results = []
        for row in payload["evidence"]:
            matches = []
            for i, target in enumerate(payload["targets"]):
                if number != 2:
                    approved = True
                elif "增補候選" in row["text"]:
                    approved = target["kind"] == "entity" or (
                        case != "rejected" and target["label"] in row["text"])
                else:
                    approved = target["kind"] == "entity" or case == "filled" or target["label"] == "乙軸"
                if approved:
                    matches.append(i)
            results.append({"id": row["id"], "matches": matches})
        if case == "revoked" and number == 2:
            monkeypatch.setenv("SRAF_ARC_RELAX", "off")
        return json.dumps({"results": results})
    def planner(prompt, **kwargs):
        prompts.append(json.loads(prompt.split("\n", 1)[1]))
        return json.dumps({"action": "search", "reason_code": "COVERAGE_GAP",
                           "optional_terms": ["補查詞" + str(len(prompts))],
                           "target_aspects": ["乙軸", "丙軸"]}, ensure_ascii=False)
    runtime = AdaptiveJobRuntime(lambda: fake, planner, forbid,
        lambda j, i: j.owner_id == "owner" and i == "news_test",
        lambda j, c, branches: j.prompt == c.question and branches == ("CANONICAL_MAIN",),
        lambda *a, **k: reports.append(1) or "依來源1與來源2分析。",
        _arc_deep_hint_enabled=True, _arc_deep_feedback_enabled=True,
        _arc_deep_evidence_relax_enabled=True,
        _semantic_batch_limits=SemanticBatchLimits(120, 65536, 4096, adaptive_output=True,
            max_batches=1 if case == "cap" else 4),
        _semantic_batch_call=call, _check_semantic_batch_egress=lambda *a: True,
        _semantic_batch_request_limit=8)
    root = tmp_path / "reports"
    ReportJobWorker(store, root, adaptive_runtime=runtime).execute(store.claim_next())
    if case == "revoked":
        assert store.get(job.job_id).status == "failed" and not reports
        assert len(calls) == 2 and not any("增補候選" in text for _, rows in calls for text in rows)
        return
    assert store.get(job.job_id).status == "completed" and reports == [1]
    assert list(root.glob("*.docx"))
    round2 = [rows for number, rows in calls if number == 2]
    assert len(round2[0]) == 3 and all("增補候選" not in text for text in round2[0])
    tested = int(case in ("partial", "rejected"))
    assert len(round2) == 1 + tested
    if tested:
        assert len(round2[1]) == 1 and "丙軸增補候選" in round2[1][0]
    logs = [json.loads(row.getMessage().split("=", 1)[1]) for row in caplog.records
            if row.getMessage().startswith("SRAF_ARC_DEEP_A6_ADMISSION=")]
    assert len(logs) == 1
    assert logs[0]["canonical_added_candidates"] == 2
    assert logs[0]["semantically_tested_candidates"] == tested
    assert logs[0]["semantically_approved_candidates"] == int(case == "partial")
    assert logs[0]["skipped_candidate_budget"] == int(case == "cap")
    costs = [json.loads(row.getMessage().split("=", 1)[1]) for row in caplog.records
             if row.getMessage().startswith("SRAF_ARC_DEEP_BATCH_ROUND_COST=")]
    cost = next(row for row in costs if row["round"] == 2)
    assert cost["canonical_rows"] == 5 and cost["assessed_rows"] == 3 + tested
    assert cost["omitted_optional_rows"] == 2 - tested
    assert cost["fresh_logical_checks"] == 3 * (3 + tested)
    assert cost["batch_callback_attempts"] == 1 + tested
    from docx import Document
    doc = Document(next(root.glob("*.docx")))
    text = "\n".join(p.text for p in doc.paragraphs) + "\n" + "\n".join(
        cell.text for table in doc.tables for row in table.rows for cell in row.cells)
    assert "智慧檢索資源觀測" in text
    assert "批次回呼" in text
    assert f"A6 候選 2／覆核 {tested}／准入 {int(case == 'partial')}" in text
    assert "供應端 Token 未觀測" in text
