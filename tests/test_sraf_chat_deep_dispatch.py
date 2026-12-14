"""Actual Chat HTTP, auth and durable admission, synthetic ordinary model boundary."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent.es.ordinary_scope_receipt import OrdinaryScopeReceipt
from api.routers import chat
from api.security.models import AuthPrincipal
from api.security.scopes import REGISTERED_SCOPES
from api.security.principal import current_principal
from api.services.sraf_deep_scope_policy import active_account_binding
from api.services.turn_execution import AgentTurnResult
from api.services.sraf_deep_startup_config import load_deep_startup_config, DeepStartupConfigError
from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
from test_sraf_chat_deep_turn import configured
from test_sraf_deep_startup_config import valid


PROMPT = "請分析2023年8月期間，聯合國的外交回應、合作進展。"
RECEIPT = OrdinaryScopeReceipt(("news_test",), "2023-08-01", "2023-08-31", ("聯合國",))
URL = "/v1/chat/completions"


@pytest.fixture
def http(tmp_path, monkeypatch):
    auth, state, owner, other = configured(tmp_path, monkeypatch)
    app = FastAPI()
    app.include_router(chat.router)
    for k, v in vars(state).items():
        setattr(app.state, k, v)
    app.state.deep_chat_auto_base_url = "https://sraf.example.test"
    identity = {"principal": owner, "receipt": RECEIPT, "mode": "SRA_REPORT", "fail": False}
    events = []
    app.dependency_overrides[current_principal] = lambda: identity["principal"]
    monkeypatch.setattr(chat, "get_sessions", lambda: {})
    monkeypatch.setattr(chat, "get_last_structured", lambda: {})
    monkeypatch.setattr(chat, "get_memory", lambda: {})
    monkeypatch.setattr(chat, "get_structured_history", lambda: {})
    monkeypatch.setattr(chat, "resolve_session_key", lambda *a: "synthetic-session")
    monkeypatch.setattr(chat, "extract_user_and_history",
        lambda payload, *a: (payload.messages[-1].content, payload.messages[-1].content, [], []))
    monkeypatch.setattr(chat, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(chat, "save_trace", lambda *a, **k: events.append("trace"))
    monkeypatch.setattr(chat, "new_trace", lambda **k: {"timing": {}})
    monkeypatch.setattr(chat, "build_citations", lambda *a: [])
    monkeypatch.setattr(chat, "render_markdown", lambda *a: "一般版正文\n[⬇ 下載為 Word](https://sraf.example.test/ordinary)")
    monkeypatch.setattr(chat, "save_session_and_memory", lambda **k: events.append("session"))
    def save(**k):
        if identity["fail"]:
            raise RuntimeError("synthetic ordinary persistence failure")
        events.append("state")
    monkeypatch.setattr(chat.API_STORE, "save_all_throttled", save)
    def execute(**kw):
        events.append("ordinary")
        prompt = kw["payload"].messages[-1].content
        scoped = kw.get("scoped_chat_session")
        return AgentTurnResult(scoped.key if scoped else "synthetic-session", "synthetic-turn", "synthetic-request",
            prompt, {"mode":identity["mode"],"answer":"ordinary"}, {},
            identity["receipt"] if kw.get("capture_ordinary_scope") else None)
    monkeypatch.setattr(chat, "execute_agent_turn", execute)
    monkeypatch.setattr(chat, "sign_resource", lambda *a, **k: "synthetic-word-signature")
    return TestClient(app), app, identity, events, auth


def post(client, key="turn-a", prompt=PROMPT, fmt="markdown", chat_id="chat-fixture"):
    headers = {} if key is None else {"Idempotency-Key":key}
    if chat_id is not None:
        headers["X-SRAF-OpenWebUI-Chat-Id"] = chat_id
    return client.post(URL, json={"messages":[{"role":"user","content":prompt}],"format":fmt},headers=headers)


def message(result):
    assert result.status_code == 200, result.text
    return result.json()["choices"][0]["message"]


def jobs(app):
    binding = active_account_binding("owner")
    assert binding is not None
    return app.state.report_job_store.list_owned_summaries(
        owner_kind="user", owner_id="owner", deep_owner_binding=binding)


def test_actual_chat_persists_then_admits_and_replays(http, monkeypatch):
    client, app, identity, events, _ = http
    from api.services import sraf_chat_deep_dispatch as dispatch
    real = dispatch.create_adaptive_job
    def checked(*a, **k):
        assert events[-4:] == ["ordinary","session","state","trace"]
        events.append("deep")
        return real(*a, **k)
    monkeypatch.setattr(dispatch, "create_adaptive_job", checked)
    m = message(post(client))
    deep = m["context"]["deep_report"]
    assert deep["status"] == "queued"
    assert deep["browser_status_url"] == "https://sraf.example.test/report-jobs#job=" + deep["job_id"]
    assert "一般版正文" in m["content"] and "下載為 Word" in m["content"]
    assert "排隊中" in m["content"] and deep["browser_status_url"] in m["content"]
    assert "回覆時的狀態" in m["content"]
    assert "初報正文不會自動變更" in m["content"]
    assert "點擊連結取得最新進度" in m["content"]
    assert "synthetic-word-signature" in m["context"]["word_export"]["url"]
    assert "news_test" not in str(m) and "adaptive_owner_binding" not in str(m)
    assert NroundCheckpointStore(app.state.report_job_store.db_path).get_public(deep["job_id"])["state"] == "QUEUED"
    # Retry after ordinary session context exists: no new receipt or job.
    identity["receipt"] = None
    m2 = message(post(client))
    assert m2["context"]["deep_report"]["job_id"] == deep["job_id"]
    assert "沿用" in m2["content"] and len(jobs(app)) == 1
    changed = message(post(client,prompt=PROMPT+" "))
    assert "deep_report" not in changed["context"] and len(jobs(app)) == 1


@pytest.mark.parametrize("bad", ["missing","index","dates","terms","service","no_key","disabled","json","pure","unsupported","untrusted_base"])
def test_ordinary_unchanged_when_deep_not_admitted(http, bad):
    client, app, identity, events, _ = http
    key, prompt, fmt = "turn-a", PROMPT, "markdown"
    if bad == "missing":
        identity["receipt"] = None
    elif bad == "index":
        identity["receipt"] = replace(RECEIPT, indexes=("other_index",))
    elif bad == "dates":
        identity["receipt"] = replace(RECEIPT, date_to="2023-09-01")
    elif bad == "terms":
        identity["receipt"] = replace(RECEIPT, core_terms=("聯合國","北約"))
    elif bad == "service":
        identity["principal"] = AuthPrincipal("service","owner",None,REGISTERED_SCOPES,"synthetic")
    elif bad == "no_key":
        key = None
    elif bad == "disabled":
        app.state.deep_chat_auto_base_url = None
    elif bad == "json":
        fmt = "json"
    elif bad == "pure":
        identity["mode"] = "PURE_LLM"
    elif bad == "unsupported":
        prompt = "任意未核對問句"
    elif bad == "untrusted_base":
        app.state.deep_chat_auto_base_url = "https://example.test@evil.test"
    m = message(post(client,key=key,prompt=prompt,fmt=fmt,
                     chat_id=None if bad == "service" else "chat-fixture"))
    assert "deep_report" not in m["context"]
    assert "word_export" in m["context"] and not jobs(app)
    assert "report-jobs#job=" not in m["content"]


def test_queue_full_or_ordinary_failure_does_not_fake_deep_link(http):
    client, app, identity, events, _ = http
    for key in ("a","b"):
        assert "deep_report" in message(post(client,key=key))["context"]
    m = message(post(client,key="c"))
    assert "deep_report" not in m["context"] and "一般版正文" in m["content"]
    assert len(jobs(app)) == 2
    identity["fail"] = True
    assert post(client,key="d").status_code == 500
    assert len(jobs(app)) == 2


@pytest.mark.parametrize("base", [None,"javascript:alert(1)","https://x.test@evil.test","https://x.test/?token=secret",
    "https://x.test/#frag","https://x.test/../api","https://x.test/evil)","https://x.test:0"])
def test_auto_opt_in_requires_safe_explicit_public_base(base):
    env = valid()
    env["SRAF_DEEP_CHAT_AUTO_ENABLED"] = "1"
    if base is not None:
        env["PUBLIC_API_BASE"] = base
    with pytest.raises(DeepStartupConfigError):
        load_deep_startup_config(env)


def test_auto_disabled_by_default_and_safe_base_frozen():
    env = valid()
    assert load_deep_startup_config(env).chat_auto_base_url is None
    env.update(SRAF_DEEP_CHAT_AUTO_ENABLED="1", PUBLIC_API_BASE="http://127.0.0.1:9002/sraf/")
    assert load_deep_startup_config(env).chat_auto_base_url == "http://127.0.0.1:9002/sraf"
    env["PUBLIC_API_BASE"] = "http://[::1]:9002/"
    assert load_deep_startup_config(env).chat_auto_base_url == "http://[::1]:9002"


def test_legacy_session_never_auto_admits_and_scoped_turn_is_independent(http):
    client, app, identity, events, _ = http
    legacy = message(post(client, chat_id=None))
    assert "word_export" in legacy["context"] and "deep_report" not in legacy["context"]
    assert not jobs(app)
    first = message(post(client, chat_id="chat-a"))["context"]["deep_report"]
    second = message(post(client, chat_id="chat-b"))["context"]["deep_report"]
    assert first["job_id"] != second["job_id"]
    assert len(jobs(app)) == 2
    assert message(post(client, chat_id="chat-a"))["context"]["deep_report"]["job_id"] == first["job_id"]


def test_scope_receipt_from_different_session_cannot_admit(http, monkeypatch):
    client, app, identity, events, _ = http
    original = chat.execute_agent_turn
    monkeypatch.setattr(chat, "execute_agent_turn", lambda **kw:
        replace(original(**kw), session_id="wrong-session"))
    result = message(post(client))
    assert "word_export" in result["context"] and "deep_report" not in result["context"]
    assert not jobs(app)



def test_verified_initial_snapshot_pair_is_atomic_owner_bound_and_immutable(http, monkeypatch):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services.report_job_store import ReportJobStore
    from hashlib import sha256
    import json

    client, app, identity, events, _ = http
    original = chat.execute_agent_turn
    disk = {}
    current = {"turn": "a" * 32}
    def execute(**kw):
        turn = original(**kw)
        tid = current["turn"]
        out = dict(turn.output, session_id=turn.session_id, turn_id=tid, request_id=tid)
        disk["structured_history"] = {turn.session_id: {tid: out.copy()}}
        return replace(turn, turn_id=tid, request_id=tid, output=out)
    monkeypatch.setattr(chat, "execute_agent_turn", execute)
    monkeypatch.setattr(dispatch.API_STORE, "read_raw", lambda: disk)
    m = message(post(client))
    job_id = m["context"]["deep_report"]["job_id"]
    binding = active_account_binding("owner")
    store = ReportJobStore(app.state.report_job_store.db_path)
    store.initialize()
    def read(owner="owner", bound=binding):
        return store.get_initial_report_ref(job_id=job_id, owner_id=owner, owner_binding=bound)
    ref = read()
    assert ref is not None and ref.turn_id == "a" * 32
    saved = disk["structured_history"][ref.session_id][ref.turn_id]
    assert ref.snapshot_sha256 == sha256(json.dumps(saved, ensure_ascii=False, sort_keys=True,
                                                    separators=(",", ":")).encode()).hexdigest()
    assert ref.session_id == m["context"]["word_export"]["session_id"]
    assert ref.turn_id == m["context"]["word_export"]["turn_id"]
    assert read(owner="other") is None
    assert read(bound="0" * 64) is None
    assert ref.snapshot_sha256 not in str(m)
    current["turn"] = "b" * 32
    identity["receipt"] = None
    assert message(post(client))["context"]["deep_report"]["job_id"] == job_id
    assert read() == ref  # never rebind to retry's newer initial snapshot
    disk.clear()
    assert read() == ref
    assert store.get_initial_report_snapshot(job_id=job_id, owner_id="owner",
                                             owner_binding=binding) == saved
    assert store.get_initial_report_snapshot(job_id=job_id, owner_id="other",
                                             owner_binding=binding) is None
    assert store.get_initial_report_snapshot(job_id=job_id, owner_id="owner",
                                             owner_binding="0" * 64) is None
    from api.routers import report_jobs
    from api.security.scopes import REPORT_LEGACY_DOWNLOAD
    from io import BytesIO
    from docx import Document
    import sqlite3
    app.include_router(report_jobs.router)
    url = "/v1/report/jobs/" + job_id + "/initial-word"
    # A queued deep report must not block the original initial Word.
    probe = "/v1/report/jobs/" + job_id + "/initial-report"
    available = client.get(probe)
    assert available.status_code == 200 and available.json() == {"available": True}
    detail = client.get(probe + "?detail=true")
    assert detail.status_code == 200 and detail.json() == {"available": True, "retention": "retained"}
    assert detail.headers["cache-control"] == "no-store"
    assert detail.headers["referrer-policy"] == "no-referrer"
    assert ref.snapshot_sha256 not in detail.text and ref.session_id not in detail.text
    assert available.headers["cache-control"] == "no-store"
    assert available.headers["referrer-policy"] == "no-referrer"
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "ordinary" in "\n".join(p.text for p in Document(BytesIO(response.content)).paragraphs)
    owner = identity["principal"]
    identity["principal"] = replace(owner, scopes=owner.scopes - {REPORT_LEGACY_DOWNLOAD})
    assert client.get(url).status_code == 403
    assert client.get(probe).status_code == 403
    assert client.get(probe + "?detail=true").status_code == 403
    identity["principal"] = replace(owner, subject="other")
    assert client.get(url).status_code == 404
    assert client.get(probe).status_code == 404
    assert client.get(probe + "?detail=true").status_code == 404
    identity["principal"] = owner
    with sqlite3.connect(store.db_path) as con:
        con.execute("UPDATE sraf_chat_initial_report_archive SET snapshot_json=? WHERE job_id=?",
                    (b'{"mode":"SRA_REPORT"}', job_id))
    assert store.get_initial_report_snapshot(job_id=job_id, owner_id="owner",
                                             owner_binding=binding) is None
    assert client.get(url).status_code == 404
    assert client.get(probe).json() == {"available": False}
    assert client.get(probe + "?detail=true").json() == {"available": False, "retention": "unverified"}
    with sqlite3.connect(store.db_path) as con:
        con.execute("DELETE FROM sraf_chat_initial_report_archive WHERE job_id=?", (job_id,))
    assert client.get(probe + "?detail=true").json() == {"available": False, "retention": "reference_only"}
    with sqlite3.connect(store.db_path) as con:
        con.execute("DELETE FROM sraf_chat_initial_report_refs WHERE job_id=?", (job_id,))
    assert client.get(probe + "?detail=true").json() == {"available": False, "retention": "no_verified_reference"}
    assert client.get(url).status_code == 404


@pytest.mark.parametrize("case", ["missing", "different", "wrong_turn"])
def test_unverified_initial_snapshot_preserves_legacy_admission_without_pair(http, monkeypatch, case):
    from api.services import sraf_chat_deep_dispatch as dispatch
    client, app, identity, events, _ = http
    original = chat.execute_agent_turn
    disk = {}
    def execute(**kw):
        turn = original(**kw)
        tid = "a" * 32
        out = dict(turn.output, session_id=turn.session_id, turn_id=tid, request_id=tid)
        if case != "missing":
            saved = dict(out, answer="different") if case == "different" else dict(out, turn_id="b" * 32)
            disk["structured_history"] = {turn.session_id: {tid: saved}}
        return replace(turn, turn_id=tid, request_id=tid, output=out)
    monkeypatch.setattr(chat, "execute_agent_turn", execute)
    monkeypatch.setattr(dispatch.API_STORE, "read_raw", lambda: disk)
    m = message(post(client))
    job_id = m["context"]["deep_report"]["job_id"]
    assert app.state.report_job_store.get_initial_report_ref(
        job_id=job_id, owner_id="owner", owner_binding=active_account_binding("owner")) is None


def test_initial_ref_insert_failure_rolls_back_job_and_checkpoint(http, monkeypatch):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services.report_job_store import InitialReportRef, ReportJobStore
    import sqlite3
    client, app, identity, events, _ = http
    monkeypatch.setattr(dispatch, "_observed_initial_report_ref",
        lambda turn: InitialReportRef(turn.session_id, "a" * 32, "b" * 64))
    def fail(con, job_id, ref):
        ReportJobStore._check_initial_ref_schema(con, create=True)
        raise sqlite3.OperationalError("synthetic pair insert failure")
    monkeypatch.setattr(ReportJobStore, "_register_initial_report_ref", staticmethod(fail))
    m = message(post(client))
    assert "deep_report" not in m["context"] and "一般版正文" in m["content"]
    assert not jobs(app)
    with sqlite3.connect(app.state.report_job_store.db_path) as con:
        for table in ("sraf_chat_initial_report_refs", "sraf_nround_checkpoints"):
            if con.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                assert con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


@pytest.mark.parametrize("limit", ["single", "total"])
def test_initial_archive_limit_does_not_evict_or_fake_retention(http, monkeypatch, limit):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services import report_job_store as store_module
    client, app, identity, events, _ = http
    original = chat.execute_agent_turn
    disk = {}
    def execute(**kw):
        turn = original(**kw)
        tid = "a" * 32
        out = dict(turn.output, session_id=turn.session_id, turn_id=tid, request_id=tid)
        disk["structured_history"] = {turn.session_id: {tid: out.copy()}}
        return replace(turn, turn_id=tid, request_id=tid, output=out)
    monkeypatch.setattr(chat, "execute_agent_turn", execute)
    monkeypatch.setattr(dispatch.API_STORE, "read_raw", lambda: disk)
    if limit == "single":
        monkeypatch.setattr(dispatch, "_INITIAL_ARCHIVE_MAX_BYTES", 1)
    else:
        monkeypatch.setattr(store_module, "_INITIAL_ARCHIVE_TOTAL_BYTES", 1)
    job_id = message(post(client))["context"]["deep_report"]["job_id"]
    kwargs = dict(job_id=job_id, owner_id="owner", owner_binding=active_account_binding("owner"))
    store = app.state.report_job_store
    assert store.get_initial_report_ref(**kwargs) is not None
    assert store.get_initial_report_snapshot(**kwargs) is None
    assert store.get_initial_report_retention(**kwargs) == "reference_only"


def test_initial_archive_insert_failure_rolls_back_pair_and_job(http, monkeypatch):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services.report_job_store import InitialReportRef, ReportJobStore
    import sqlite3
    client, app, identity, events, _ = http
    monkeypatch.setattr(dispatch, "_observed_initial_report_ref",
        lambda turn: InitialReportRef(turn.session_id, "a" * 32, "b" * 64, b"invalid"))
    m = message(post(client))
    assert "deep_report" not in m["context"] and "一般版正文" in m["content"]
    assert not jobs(app)
    with sqlite3.connect(app.state.report_job_store.db_path) as con:
        for table in ("sraf_chat_initial_report_refs", "sraf_chat_initial_report_archive", "sraf_nround_checkpoints"):
            if con.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                assert con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def _canonical_handoff_hits():
    from copy import deepcopy
    from test_sraf_topic_shadow import _hit

    hits = []
    for i, doc in enumerate(("a", "b")):
        hit = deepcopy(_hit())
        hit["_id"] = doc
        hit["_source"]["uuid"] = "canonical-" + doc
        hit["_source"]["multidim_event_json"][0]["evidence_snippets"] = [
            {"text": "聯合國 外交回應 合作進展 " + str(i), "event_ids": ["E1"]}]
        hits.append(hit)
    return hits


def _handoff_fixture(tmp_path, monkeypatch, *, canonical=False, joint=False, truncated=False, joint_all=False):
    import json
    from agent.es.ordinary_scope_receipt import OrdinaryScopeCapture
    from agent.utils.citations import compress_evidence
    from api.services import sraf_chat_deep_dispatch as dispatch
    from test_sraf_chat_deep_turn import scoped_turn

    auth, state, owner, other = configured(tmp_path, monkeypatch)
    state.deep_chat_auto_base_url = "https://sraf.example.test"
    identity = scoped_turn(state, owner, turn_tokens=("handoff-fixture",))
    tid = "a" * 32
    pilot = None
    if joint:
        from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
        from agent.utils.report_evidence_review import JointReviewPilot
        from api.services.sraf_deep_scope_policy import compile_deep_question
        intent = compile_deep_question(PROMPT, ("news_test",))
        targets = RequestWideCoverageEvaluator(
            constraints=intent.constraints, target_aspects=intent.target_aspects).targets
        pilot = JointReviewPilot(tuple((t.kind, t.label) for t in targets),
                                 "fixture-model", 4096, lambda *_: True, lambda *_: True)
    c = OrdinaryScopeCapture(content_context=(identity.session_key, tid, PROMPT, identity.key),
                             _joint_pilot=pilot)
    c.begin_tool("ESSearchNews.forward", acceptance=False)
    body = {"query": {"match_all": {}}}
    c.declare_search(index="news_test", date_from=RECEIPT.date_from, date_to=RECEIPT.date_to,
                     core_terms=list(RECEIPT.core_terms), body=body, manual=False,
                     must_high_value=False, must_selected=False, raw_query="聯合國")
    hits = (_canonical_handoff_hits() if canonical else
            [{"_index": "news_test", "_id": "a"}, {"_index": "news_test", "_id": "b"}])
    c.observe_transport(index="news_test", body=body, real_client=True,
                        response={"timed_out": False, "_shards": {"failed": 0},
                                  "hits": {"hits": hits}})
    rows = [{"uuid": "u" + str(i), "text": "fixture evidence " + str(i),
             "date_iso": "2023-08-24", "__sraf_source_hit_ordinal": i} for i in range(2)]
    if canonical:
        from agent.es.evidence_core.builder import build_hits_and_evidence
        from api.services.sraf_deep_scope_policy import compile_deep_question
        intent = compile_deep_question(PROMPT, ("news_test",))
        _, rows, _ = build_hits_and_evidence(
            hits, date_from=RECEIPT.date_from, date_to=RECEIPT.date_to,
            allowed_years=None, effective_terms=list(intent.effective_terms),
            term_groups=[set(g) for g in intent.term_groups],
            query_for_snippet=PROMPT[:2048], original_question=PROMPT,
            include_source_hit_ordinal=True)
        assert {r["__sraf_source_hit_ordinal"] for r in rows} == {0, 1}
    c.observe_builder(hits, rows)
    c.observe_tool_evidence(rows)
    c.end_tool(success=True)
    c.observe_report_evidence(rows)
    picked = rows if joint_all else rows[:1]
    c.observe_prompt_selection(picked)
    compact = compress_evidence(picked, _observe_row=c.observe_compressed_row)
    packed = compact if canonical else [{"ref_no": x["ref_no"], "note": x["note"]} for x in compact]
    if truncated:
        packed[0]["note"] = packed[0]["note"][:5] + "…"
    c.observe_packed_prompt_rows(packed)
    if joint:
        from agent.utils.report_evidence_review import review_report_evidence
        observed = []
        def llm(prompt, **kw):
            req = json.loads(prompt)
            return json.dumps({"decisions": [
                {"ref_no": x["ref_no"], "relevant": True, "confidence": "high",
                 "matches": list(range(len(req["targets"])))} for x in req["ev"]]})
        _, meta = review_report_evidence(PROMPT, packed, mode="shadow", model="fixture-model",
            call_llm_fn=llm, _joint_pilot=c.joint_review_pilot(PROMPT), _joint_observations=observed)
        c.observe_joint_review(observed, packed, status=meta["status"], model="fixture-model")
    c.observe_final_prompt(json.dumps({"ev": packed}), review_applied=False)
    scope = c.seal()
    assert scope == RECEIPT
    out = {"mode": "SRA_REPORT", "answer": "ordinary", "session_id": identity.session_key,
           "turn_id": tid, "request_id": tid}
    disk = {"structured_history": {identity.session_key: {tid: out.copy()}}}
    monkeypatch.setattr(dispatch.API_STORE, "read_raw", lambda: disk)
    ordinary = AgentTurnResult(identity.session_key, tid, tid, PROMPT, out, {},
                               scope, c.source_observation(), c.evidence_observation(),
                               c.prompt_observation(), c.content_observation(),
                               c.joint_review_observation())
    # Contents remain bound to the builder snapshot despite later ref_no or
    # caller mutations, and retain candidates not used in the report prompt.
    rows[1]["text"] = "mutated after observation"
    return auth, state, identity, ordinary, disk, other


def test_private_handoff_content_candidate_is_bound_and_does_not_admit(tmp_path, monkeypatch):
    import json
    from api.services import sraf_chat_deep_dispatch as dispatch
    from hashlib import sha256

    _, state, identity, ordinary, _, _ = _handoff_fixture(tmp_path, monkeypatch)
    candidate = dispatch._prepare_ordinary_handoff_candidate(state, identity, ordinary)
    assert candidate is not None
    assert candidate.account_binding == identity.account_binding
    assert candidate.turn_key == identity.key
    assert candidate.initial_snapshot_digest == dispatch._observed_initial_report_ref(ordinary).snapshot_sha256
    assert len(candidate.content.rows) == 2 and len(candidate.prompt.final) == 1
    assert json.loads(candidate.content.rows[1].canonical_row)["text"] == "fixture evidence 1"
    assert "ref_no" not in json.loads(candidate.content.rows[0].canonical_row)
    assert all(sha256(x.canonical_row).hexdigest() == x.witness.row_digest
               for x in candidate.content.rows)
    assert "fixture evidence" not in repr(candidate)
    assert "fixture evidence" not in repr(ordinary)
    assert state.report_job_store.list_owned_summaries(owner_kind="user", owner_id="owner") == []


@pytest.mark.parametrize("case", ["wrong_request", "wrong_message", "wrong_owner", "changed_question",
                                 "mutated_bytes", "missing_snapshot", "changed_snapshot",
                                 "missing_prompt", "wrong_index", "revoked", "runtime_changed"])
def test_private_handoff_candidate_rejects_mismatch(tmp_path, monkeypatch, case):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from test_sraf_chat_deep_turn import scoped_turn

    auth, state, identity, ordinary, disk, other = _handoff_fixture(tmp_path, monkeypatch)
    if case == "wrong_request":
        ordinary = replace(ordinary, ordinary_content=replace(ordinary.ordinary_content, request_id="b"*32))
    elif case == "wrong_message":
        identity = scoped_turn(state, identity.principal, turn_tokens=("other-message",))
    elif case == "wrong_owner":
        identity = replace(identity, principal=other)
    elif case == "changed_question":
        ordinary = replace(ordinary, user_message=PROMPT + " ")
    elif case == "mutated_bytes":
        content = ordinary.ordinary_content
        ordinary = replace(ordinary, ordinary_content=replace(content, rows=(
            replace(content.rows[0], canonical_row=b"{}"), *content.rows[1:])))
    elif case == "missing_snapshot":
        disk.clear()
    elif case == "changed_snapshot":
        disk["structured_history"][ordinary.session_id][ordinary.turn_id]["answer"] = "different"
    elif case == "missing_prompt":
        ordinary = replace(ordinary, ordinary_prompt=None)
    elif case == "wrong_index":
        ordinary = replace(ordinary, ordinary_sources=replace(ordinary.ordinary_sources,
                            sources=(("other_index", "a"), ("news_test", "b"))))
    elif case == "revoked":
        auth.reject_user("owner", rejected_by="operator")
    elif case == "runtime_changed":
        state.deep_scope_policy = replace(state.deep_scope_policy, max_active_jobs=1)
    assert dispatch._prepare_ordinary_handoff_candidate(state, identity, ordinary) is None
    assert state.report_job_store.list_owned_summaries(owner_kind="user", owner_id="owner") == []


def test_private_candidate_is_not_rebuilt_for_existing_message(tmp_path, monkeypatch):
    from api.services import sraf_chat_deep_dispatch as dispatch

    _, state, identity, ordinary, _, _ = _handoff_fixture(tmp_path, monkeypatch)
    job, created = dispatch.admit_after_ordinary(state, identity, ordinary)
    assert created
    assert dispatch._prepare_ordinary_handoff_candidate(state, identity, ordinary) is None
    replay, created = dispatch.admit_after_ordinary(state, identity, ordinary)
    assert not created and replay.job_id == job.job_id


def _archive_fixture(tmp_path, monkeypatch):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services.sraf_handoff_archive import encode_candidate

    auth, state, identity, ordinary, disk, other = _handoff_fixture(tmp_path, monkeypatch)
    candidate = dispatch._prepare_ordinary_handoff_candidate(state, identity, ordinary)
    assert candidate is not None
    ref = dispatch._observed_initial_report_ref(ordinary)
    archive = encode_candidate(candidate)
    return state.report_job_store, identity, candidate, ref, archive


def _create_archive_job(store, identity, candidate, ref, archive):
    from api.services.sraf_adaptive_job_runtime import create_adaptive_job

    return create_adaptive_job(store, intent=candidate.intent,
        owner_id=identity.principal.subject, owner_binding=identity.account_binding,
        idempotency_key=identity.key, max_active_jobs=2,
        initial_report_ref=ref, handoff_archive=archive)


def test_atomic_handoff_archive_survives_reopen_and_is_private(tmp_path, monkeypatch):
    from api.services.report_job_store import ReportJobStore
    import json

    store, identity, candidate, ref, archive = _archive_fixture(tmp_path, monkeypatch)
    job, created = _create_archive_job(store, identity, candidate, ref, archive)
    assert created
    reopened = ReportJobStore(store.db_path)
    args = dict(job_id=job.job_id, owner_id=identity.principal.subject,
                owner_binding=identity.account_binding)
    assert reopened._read_handoff_archive(**args) == archive
    assert reopened.get_initial_report_snapshot(**args)["answer"] == "ordinary"
    assert NroundCheckpointStore(store.db_path).get_public(job.job_id)["state"] == "QUEUED"
    assert len(json.loads(archive.raw)["rows"]) == 2
    assert "fixture evidence" not in str(job.to_dict())
    assert reopened._read_handoff_archive(**dict(args, owner_id="other")) is None
    assert reopened._read_handoff_archive(**dict(args, owner_binding="f"*64)) is None
    replay, created = _create_archive_job(reopened, identity, candidate, ref, archive)
    assert not created and replay.job_id == job.job_id
    assert reopened._read_handoff_archive(**args) == archive


@pytest.mark.parametrize("case", ["content_cap", "initial_cap", "schema", "insert_failure"])
def test_explicit_handoff_bundle_rolls_back_on_failure(tmp_path, monkeypatch, case):
    import sqlite3
    from api.services import report_job_store as storage

    store, identity, candidate, ref, archive = _archive_fixture(tmp_path, monkeypatch)
    if case == "content_cap":
        monkeypatch.setattr(storage, "MAX_TOTAL_BYTES", 1)
    elif case == "initial_cap":
        monkeypatch.setattr(storage, "_INITIAL_ARCHIVE_TOTAL_BYTES", 1)
    elif case == "schema":
        with sqlite3.connect(store.db_path) as con:
            con.execute("CREATE TABLE sraf_chat_evidence_handoff (bad TEXT)")
    elif case == "insert_failure":
        original = storage.ReportJobStore._register_handoff_archive
        def fail(con, job_id, ref, archive):
            original(con, job_id, ref, archive)
            raise RuntimeError("fixture rollback")
        monkeypatch.setattr(storage.ReportJobStore, "_register_handoff_archive", staticmethod(fail))
    with pytest.raises((ValueError, RuntimeError)):
        _create_archive_job(store, identity, candidate, ref, archive)
    with sqlite3.connect(store.db_path) as con:
        for table in ("report_jobs", "sraf_nround_checkpoints", "sraf_chat_initial_report_refs",
                      "sraf_chat_initial_report_archive", "sraf_chat_evidence_handoff"):
            if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                assert con.execute("SELECT count(*) FROM " + table).fetchone()[0] == 0


@pytest.mark.parametrize("case", ["bytes", "hash", "initial", "job_scope"])
def test_handoff_archive_read_rejects_corruption(tmp_path, monkeypatch, case):
    import sqlite3
    store, identity, candidate, ref, archive = _archive_fixture(tmp_path, monkeypatch)
    job, _ = _create_archive_job(store, identity, candidate, ref, archive)
    with sqlite3.connect(store.db_path) as con:
        if case == "bytes":
            con.execute("UPDATE sraf_chat_evidence_handoff SET archive_json=?", (b"{}",))
        elif case == "hash":
            con.execute("UPDATE sraf_chat_evidence_handoff SET archive_sha256=?", ("0"*64,))
        elif case == "initial":
            con.execute("DELETE FROM sraf_chat_initial_report_archive")
        elif case == "job_scope":
            con.execute("UPDATE report_jobs SET options_json='{}'")
    assert store._read_handoff_archive(job_id=job.job_id, owner_id=identity.principal.subject,
                                       owner_binding=identity.account_binding) is None


def test_legacy_job_replay_never_backfills_handoff(tmp_path, monkeypatch):
    store, identity, candidate, ref, archive = _archive_fixture(tmp_path, monkeypatch)
    job, created = _create_archive_job(store, identity, candidate, ref, None)
    assert created
    replay, created = _create_archive_job(store, identity, candidate, ref, archive)
    assert not created and replay.job_id == job.job_id
    assert store._read_handoff_archive(job_id=job.job_id, owner_id=identity.principal.subject,
                                       owner_binding=identity.account_binding) is None


def test_handoff_archive_rejects_wrong_initial_before_insert(tmp_path, monkeypatch):
    store, identity, candidate, ref, archive = _archive_fixture(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="handoff_archive_unverified"):
        _create_archive_job(store, identity, candidate, replace(ref, snapshot_sha256="0"*64), archive)
    assert store.list_owned_summaries(owner_kind="user", owner_id=identity.principal.subject) == []


def _claimed_handoff_fixture(tmp_path, monkeypatch):
    import json
    from agent.es.ordinary_scope_receipt import _canonical_row
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services.sraf_handoff_archive import encode_candidate

    auth, state, identity, ordinary, _, _ = _handoff_fixture(tmp_path, monkeypatch)
    candidate = dispatch._prepare_ordinary_handoff_candidate(state, identity, ordinary)
    archive = encode_candidate(candidate)
    store = state.report_job_store
    queued, _ = _create_archive_job(store, identity, candidate,
        dispatch._observed_initial_report_ref(ordinary), archive)
    job = store.claim_next()
    assert job.job_id == queued.job_id
    checkpoint = NroundCheckpointStore(store.db_path)
    lease = checkpoint.claim_for_running_report_job(store, job)
    assert lease
    # Synthetic fresh-source boundary: no ES or model calls. The expected
    # fixture is explicitly reconstructed, not read from archived payload.
    fresh = {
        ("news_test", name): ((None, _canonical_row({
            "uuid": "u" + str(i), "text": "fixture evidence " + str(i),
            "date_iso": "2023-08-24"})),)
        for i, name in enumerate(("a", "b"))
    }
    return auth, state, job, checkpoint, lease, archive, fresh


def test_claimed_handoff_revalidation_reads_exact_fresh_rows(tmp_path, monkeypatch):
    from api.services.sraf_claimed_handoff import read_revalidated_handoff

    _, state, job, checkpoint, lease, archive, fresh = _claimed_handoff_fixture(tmp_path, monkeypatch)
    calls = []
    def rebuild(live, intent, index, document):
        assert live == job and intent.constraints.question == job.prompt
        calls.append((index, document))
        return fresh[(index, document)]
    result = read_revalidated_handoff(
        store=state.report_job_store, checkpoint=checkpoint, job=job,
        lease=lease, policy=state.deep_scope_policy,
        check_document=lambda live, index, document: (index, document) in fresh,
        rebuild_source=rebuild)
    assert result is not None
    assert result.archive == archive and result.rows_checked == 2 and result.sources_checked == 2
    assert calls == [("news_test", "a"), ("news_test", "b")]
    assert checkpoint.verify_preparation_lease(state.report_job_store, job, lease)
    assert "fixture evidence" not in repr(result)


@pytest.mark.parametrize("case", ["changed", "missing", "duplicate", "extra",
                                 "denied", "denied_after", "callback_error", "corrupt"])
def test_claimed_handoff_abstains_without_fresh_match(tmp_path, monkeypatch, case):
    import sqlite3
    from api.services.sraf_claimed_handoff import read_revalidated_handoff

    _, state, job, checkpoint, lease, archive, fresh = _claimed_handoff_fixture(tmp_path, monkeypatch)
    calls = []
    def check(live, index, document):
        return case != "denied" and not (case == "denied_after" and calls)
    def rebuild(live, intent, index, document):
        calls.append(document)
        rows = fresh[(index, document)]
        if case == "changed":
            return ((None, b"{}"),)
        if case == "missing":
            return ()
        if case == "duplicate":
            return rows + rows
        if case == "extra":
            return rows + ((None, b"{}"),)
        if case == "callback_error":
            raise RuntimeError("fixture source unavailable")
        return rows
    if case == "corrupt":
        with sqlite3.connect(state.report_job_store.db_path) as con:
            con.execute("UPDATE sraf_chat_evidence_handoff SET archive_json=?", (b"{}",))
    result = read_revalidated_handoff(
        store=state.report_job_store, checkpoint=checkpoint, job=job,
        lease=lease, policy=state.deep_scope_policy,
        check_document=check, rebuild_source=rebuild)
    assert result is None
    if case in ("denied", "corrupt"):
        assert not calls


@pytest.mark.parametrize("case", ["wrong_lease", "revoked_before", "revoked_during", "interrupted"])
def test_claimed_handoff_never_continues_revoked_claim(tmp_path, monkeypatch, case):
    from api.services.sraf_claimed_handoff import read_revalidated_handoff, ClaimedHandoffDenied

    auth, state, job, checkpoint, lease, archive, fresh = _claimed_handoff_fixture(tmp_path, monkeypatch)
    calls = []
    if case == "wrong_lease":
        lease = "a" * 43
    elif case == "revoked_before":
        auth.reject_user("owner", rejected_by="operator")
    def rebuild(live, intent, index, document):
        calls.append(document)
        if case == "revoked_during":
            auth.reject_user("owner", rejected_by="operator")
        elif case == "interrupted":
            state.report_job_store.recover_running()
        return fresh[(index, document)]
    with pytest.raises(ClaimedHandoffDenied):
        read_revalidated_handoff(
            store=state.report_job_store, checkpoint=checkpoint, job=job,
            lease=lease, policy=state.deep_scope_policy,
            check_document=lambda *args: True, rebuild_source=rebuild)
    assert len(calls) == (0 if case in ("wrong_lease", "revoked_before") else 1)


def test_handoff_pre_round_es_budget_preserves_normal_search_slots():
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
    budget = RequestAdmissionBudget(max_es_calls=6, max_handoff_es_calls=4)
    assert budget.claim_handoff_es_call() > 0
    assert budget.claim_handoff_es_call() > 0
    assert budget.claim_handoff_es_call() == 0
    assert budget.handoff_es_calls_claimed == 2
    assert budget.rounds_started == 0
    assert budget.admit("round")
    assert budget.snapshot().remaining_es_calls == 4
    assert budget.claim_handoff_es_call() == 0
    assert budget.admit("es")
    assert RequestAdmissionBudget().claim_handoff_es_call() == 0


def test_claimed_handoff_batch_callback_receives_only_source_ids_and_guards(tmp_path, monkeypatch):
    from api.services.sraf_claimed_handoff import read_revalidated_handoff
    _, state, job, checkpoint, lease, archive, fresh = _claimed_handoff_fixture(tmp_path, monkeypatch)
    calls = []
    def rebuild(live_job, intent, sources, live, authorized):
        live()
        assert live_job == job and intent.constraints.question == job.prompt
        assert sources == tuple(fresh)
        assert all(authorized(*key) for key in sources)
        calls.append(sources)
        return fresh.copy()
    result = read_revalidated_handoff(
        store=state.report_job_store, checkpoint=checkpoint, job=job,
        lease=lease, policy=state.deep_scope_policy,
        check_document=lambda live, index, document: (index, document) in fresh,
        rebuild_batch=rebuild)
    assert result is not None and result.archive == archive
    assert len(calls) == 1


@pytest.mark.parametrize("case", ["ok", "missing", "partial", "duplicate",
                                 "wrong_index", "transport_error", "denied",
                                 "budget", "revoked_during"])
def test_targeted_es_rebuild_actual_query_builder_and_evidence_builder(tmp_path, monkeypatch, case):
    from copy import deepcopy
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
    from agent.es.evidence_core.builder import build_hits_and_evidence
    from agent.es.ordinary_scope_receipt import _canonical_row
    from api.services.sraf_adaptive_job_runtime import AdaptiveJobIntent
    from api.services.sraf_handoff_es_rebuild import TargetedHandoffRebuild
    from test_sraf_topic_shadow import _hit

    _, state, job, checkpoint, lease, archive, fresh = _claimed_handoff_fixture(tmp_path, monkeypatch)
    intent = AdaptiveJobIntent.from_options(job.options, job.prompt)
    c = intent.constraints
    hit = deepcopy(_hit())
    hit["_id"] = "a"
    other = deepcopy(hit)
    other["_id"] = "b"
    hits = [hit, other]
    calls = []
    revoked = [False]
    class Client:
        def options(self, **kw):
            assert kw["max_retries"] == 0 and kw["retry_on_timeout"] is False
            assert 0 < kw["request_timeout"] <= 20
            return self
        def search(self, **kw):
            calls.append(kw)
            assert kw["index"] == "news_test"
            assert kw["allow_partial_search_results"] is False
            assert kw["ignore_unavailable"] is False
            assert kw["allow_no_indices"] is False
            assert kw["body"]["track_total_hits"] is True
            assert {"ids": {"values": ["a", "b"]}} in kw["body"]["query"]["function_score"]["query"]["bool"]["filter"]
            if case == "transport_error":
                raise RuntimeError("fixture transport failed")
            if case == "revoked_during":
                revoked[0] = True
            returned = deepcopy(hits)
            if case == "missing":
                returned.pop()
            elif case == "duplicate":
                returned[1] = returned[0]
            elif case == "wrong_index":
                returned[0]["_index"] = "other"
            return {"timed_out": False, "_shards": {"total": 1, "successful": 1,
                     "failed": int(case == "partial")}, "hits": {
                     "total": {"relation": "eq", "value": len(returned)}, "hits": returned}}
    def live():
        if revoked[0]:
            raise ValueError("revoked")
    budget = RequestAdmissionBudget(max_handoff_es_calls=0 if case == "budget" else 4)
    rebuild = TargetedHandoffRebuild(client=Client(), budget=budget)
    sources = (("news_test", "a"), ("news_test", "b"))
    if case == "ok":
        actual = rebuild(job, intent, sources, live, lambda *args: True)
        _, rows, _ = build_hits_and_evidence(hits, date_from=c.event_date.start,
            date_to=c.event_date.end, allowed_years=None,
            effective_terms=list(intent.effective_terms), term_groups=[set(g) for g in intent.term_groups],
            query_for_snippet=c.question[:2048], original_question=c.question,
            include_source_hit_ordinal=True)
        expected = {key: [] for key in sources}
        for row in rows:
            expected[sources[row["__sraf_source_hit_ordinal"]]].append(
                (row.get("__sraf_block_index"), _canonical_row(row)))
        assert rows  # non-vacuous actual canonical Evidence parity
        assert actual == {key: tuple(value) for key, value in expected.items()}
    else:
        with pytest.raises((ValueError, RuntimeError)):
            rebuild(job, intent, sources, live, lambda *args: case != "denied")
    count = 0 if case in ("denied", "budget") else 1
    assert len(calls) == budget.handoff_es_calls_claimed == count


@pytest.mark.parametrize("case", ["valid", "changed", "revoked", "corrupt"])
def test_canonical_handoff_bridge_real_builder_and_claim(tmp_path, monkeypatch, case):
    import sqlite3
    from agent.adaptive_retrieval.evidence_ledger import (
        observe_canonical_round, RequestWideEvidenceLedger)
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services.sraf_claimed_handoff import read_canonical_handoff, ClaimedHandoffDenied
    from api.services.sraf_handoff_archive import encode_candidate

    auth, state, identity, ordinary, _, _ = _handoff_fixture(
        tmp_path, monkeypatch, canonical=True)
    candidate = dispatch._prepare_ordinary_handoff_candidate(state, identity, ordinary)
    assert candidate is not None
    store = state.report_job_store
    queued, _ = _create_archive_job(store, identity, candidate,
        dispatch._observed_initial_report_ref(ordinary), encode_candidate(candidate))
    job = store.claim_next()
    assert job.job_id == queued.job_id
    checkpoint = NroundCheckpointStore(store.db_path)
    lease = checkpoint.claim_for_running_report_job(store, job)
    assert lease
    hits = _canonical_handoff_hits()
    calls = []
    class Client:
        def options(self, **kwargs):
            return self
        def search(self, **kwargs):
            calls.append(kwargs)
            if case == "revoked":
                auth.reject_user("owner", rejected_by="operator")
            if case == "changed":
                hits[0]["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] += " altered"
            return {"timed_out": False, "_shards": {"total": 1, "successful": 1, "failed": 0},
                    "hits": {"total": {"relation": "eq", "value": 2}, "hits": hits}}
    if case == "corrupt":
        with sqlite3.connect(store.db_path) as con:
            con.execute("UPDATE sraf_chat_evidence_handoff SET archive_json=?", (b"{}",))
    budget = RequestAdmissionBudget(max_handoff_es_calls=4)
    def read():
        return read_canonical_handoff(
            store=store, checkpoint=checkpoint, job=job, lease=lease,
            policy=state.deep_scope_policy, check_document=lambda live, index, doc:
                index == "news_test" and doc in ("a", "b"),
            client=Client(), budget=budget)
    if case == "revoked":
        with pytest.raises(ClaimedHandoffDenied):
            read()
    elif case != "valid":
        assert read() is None
    else:
        result = read()
        assert result is not None and result.observation.complete is False
        intent = candidate.intent
        c = intent.constraints
        private, report = {}, {}
        direct = observe_canonical_round(
            hits, date_from=c.event_date.start, date_to=c.event_date.end,
            term_groups=[set(g) for g in intent.term_groups],
            effective_terms=list(intent.effective_terms),
            query_for_snippet=c.question[:2048], original_question=c.question,
            complete=True, private_evidence=private, private_report_rows=report)
        assert direct.evidence_source_pairs
        assert result.observation == replace(direct, complete=False)
        assert dict(result.passages) == private
        assert {r.pair: r for r in result.report_rows} == report
        ledger = RequestWideEvidenceLedger()
        with pytest.raises(ValueError, match="unattested_coverage_sufficiency"):
            ledger.append(result.observation, search_terms=intent.effective_terms,
                          missing_aspects=(), coverage_sufficient=True, request_wide_attested=True)
        assert ledger.history == ()
        assert checkpoint.verify_preparation_lease(store, job, lease)
    assert budget.rounds_started == 0
    assert len(calls) == budget.handoff_es_calls_claimed == (0 if case == "corrupt" else 1)


def test_handoff_semantic_budget_is_shared_and_default_off():
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget

    assert RequestAdmissionBudget(max_semantic_batch_calls=8).claim_handoff_semantic_call() == 0
    budget = RequestAdmissionBudget(max_semantic_batch_calls=3, max_handoff_semantic_calls=2)
    assert budget.remaining_handoff_semantic_calls() == 2
    assert budget.claim_handoff_semantic_call() > 0
    assert budget.claim_handoff_semantic_call() > 0
    assert budget.claim_handoff_semantic_call() == 0
    assert budget.semantic_batches_claimed == 2 and budget.rounds_started == 0
    assert budget.admit("round")
    assert budget.claim_semantic_batch(1) > 0
    assert budget.claim_semantic_batch(1) == 0


@pytest.mark.parametrize("case", ["positive", "negative", "egress_denied", "revoked",
                                 "bad_response", "disabled", "capacity", "egress_after"])
def test_claimed_handoff_semantic_advisory_is_not_round_or_coverage(tmp_path, monkeypatch, case):
    import json
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services.sraf_claimed_handoff import assess_claimed_handoff, ClaimedHandoffDenied
    from api.services.sraf_handoff_archive import encode_candidate

    auth, state, identity, ordinary, _, _ = _handoff_fixture(
        tmp_path, monkeypatch, canonical=True)
    candidate = dispatch._prepare_ordinary_handoff_candidate(state, identity, ordinary)
    assert candidate is not None
    store = state.report_job_store
    queued, _ = _create_archive_job(store, identity, candidate,
        dispatch._observed_initial_report_ref(ordinary), encode_candidate(candidate))
    job = store.claim_next()
    assert job.job_id == queued.job_id
    checkpoint = NroundCheckpointStore(store.db_path)
    lease = checkpoint.claim_for_running_report_job(store, job)
    es_calls, model_calls = [], []
    class Client:
        def options(self, **kwargs):
            return self
        def search(self, **kwargs):
            es_calls.append(kwargs)
            return {"timed_out": False, "_shards": {"total": 1, "successful": 1, "failed": 0},
                    "hits": {"total": {"relation": "eq", "value": 2}, "hits": _canonical_handoff_hits()}}
    def authorize(live_job, model, batch, rows, sources, system):
        assert live_job == job and model == "fixture-model"
        assert set(sources) <= {("news_test", "a"), ("news_test", "b")}
        assert batch.count == len(rows) and system
        assert [row["text"] for row in json.loads(batch.prompt)["evidence"]] == [r[1].text for r in rows]
        return case != "egress_denied" and not (case == "egress_after" and model_calls)
    def call(model, prompt, *, system_prompt, timeout):
        assert model == "fixture-model" and timeout > 0
        model_calls.append(prompt)
        if case == "revoked":
            auth.reject_user("owner", rejected_by="operator")
        if case == "bad_response":
            return "{}"
        payload = json.loads(prompt)
        return json.dumps({"results": [{"id": e["id"], "matches": [] if case == "negative"
                           else list(range(len(payload["targets"])))} for e in payload["evidence"]]})
    budget = RequestAdmissionBudget(max_handoff_es_calls=4, max_semantic_batch_calls=4,
                                    max_handoff_semantic_calls=0 if case == "disabled" else 1)
    def run():
        return assess_claimed_handoff(
            store=store, checkpoint=checkpoint, job=job, lease=lease,
            policy=state.deep_scope_policy,
            check_document=lambda live, index, doc: index == "news_test" and doc in ("a", "b"),
            client=Client(), budget=budget, model_id="fixture-model",
            limits=SemanticBatchLimits(report_row_limit=4 if case == "capacity" else 100,
                                       context_bytes=32768, response_bytes=4096),
            authorize_batch=authorize, call_batch=call)
    if case == "revoked":
        with pytest.raises(ClaimedHandoffDenied):
            run()
    else:
        result = run()
        if case in ("positive", "negative"):
            assert result is not None
            assert result.safe_audit()["coverage_sufficient"] is False
            assert result.safe_audit()["request_wide_attested"] is False
            assert len(result.missing_targets) == (0 if case == "positive" else len(result.targets))
            assert result.batches == 1
            assert checkpoint.verify_preparation_lease(store, job, lease)
        else:
            assert result is None
    assert budget.rounds_started == 0
    assert len(es_calls) == (0 if case == "disabled" else 1)
    assert len(model_calls) == budget.semantic_batches_claimed == (
        0 if case in ("disabled", "capacity", "egress_denied") else 1)


@pytest.mark.parametrize("case", ["reuse", "disabled", "changed", "model_changed", "document_changed"])
def test_claimed_runner_reuses_only_current_exact_handoff_positives(tmp_path, monkeypatch, case):
    _run_handoff_cost_case(tmp_path, monkeypatch, case)


def _run_handoff_cost_case(tmp_path, monkeypatch, case, *, enabled=None):
    import json
    from time import perf_counter_ns

    if enabled is None:
        enabled = case != "disabled"
    from agent.adaptive_retrieval.coordinator import AdaptiveRequestCoordinator
    from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
    from agent.adaptive_retrieval.planner import AdaptiveRetrievalPlanner
    from agent.adaptive_retrieval.request_budget import RequestAdmissionBudget
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services.sraf_claimed_handoff import HandoffReuseContext
    from api.services.sraf_handoff_archive import encode_candidate
    from api.services.sraf_nround_claimed_job_runner import execute_claimed_nround_job, ClaimedNroundJobExecutionError
    from test_sraf_nround_es_pit_adapter import FakeES, _page

    monkeypatch.setenv("SRAF_ARC_MODE", "shadow")
    monkeypatch.setenv("SRAF_ARC_STRATEGY", "shadow")
    auth, state, identity, ordinary, _, _ = _handoff_fixture(
        tmp_path, monkeypatch, canonical=True)
    candidate = dispatch._prepare_ordinary_handoff_candidate(state, identity, ordinary)
    assert candidate is not None
    store = state.report_job_store
    queued, _ = _create_archive_job(store, identity, candidate,
        dispatch._observed_initial_report_ref(ordinary), encode_candidate(candidate))
    job = store.claim_next()
    assert job.job_id == queued.job_id
    checkpoint = NroundCheckpointStore(store.db_path)
    intent = candidate.intent
    scope = intent.constraints
    budget = RequestAdmissionBudget(max_handoff_es_calls=4,
        max_semantic_batch_calls=4, max_handoff_semantic_calls=1 if enabled else 0)
    def planner(*args, **kwargs):
        pytest.fail("two distinct sources should complete the real first round")
    coordinator = AdaptiveRequestCoordinator(
        constraints=scope, term_groups=intent.term_groups, effective_terms=intent.effective_terms,
        budget=budget, planner=AdaptiveRetrievalPlanner(planner),
        _arc_deep_semantic_reuse_enabled=True)
    evaluator = RequestWideCoverageEvaluator(constraints=scope, target_aspects=intent.target_aspects)
    fresh = _canonical_handoff_hits()
    for i, hit in enumerate(fresh):
        hit["sort"] = [5.0, 100, i]
    if case == "changed":
        fresh[0]["_source"]["multidim_event_json"][0]["evidence_snippets"][0]["text"] += " altered"
    calls, targeted = [], []
    input_bytes, output_bytes = [], []
    model_current = [True]
    doc_current = [True]
    class Client(FakeES):
        def search(self, **kwargs):
            if "index" in kwargs:
                targeted.append(kwargs)
                return {"timed_out": False, "_shards": {"total": 1, "successful": 1, "failed": 0},
                    "hits": {"total": {"relation": "eq", "value": 2}, "hits": _canonical_handoff_hits()}}
            return super().search(**kwargs)
        def open_point_in_time(self, **kwargs):
            if case == "model_changed":
                model_current[0] = False
            if case == "document_changed":
                doc_current[0] = False
            return super().open_point_in_time(**kwargs)
    client = Client(_page(fresh))
    def call(prompt, *, system_prompt, timeout):
        calls.append(prompt)
        input_bytes.append(len(prompt.encode("utf-8")) + len(system_prompt.encode("utf-8")))
        payload = json.loads(prompt)
        raw = json.dumps({"results": [{"id": e["id"], "matches": list(range(len(payload["targets"])))}
                           for e in payload["evidence"]]})
        output_bytes.append(len(raw.encode("utf-8")))
        return raw
    def authorize(batch, rows, sources, system):
        assert batch.count == len(rows)
        return True
    context = HandoffReuseContext(
        state.deep_scope_policy,
        lambda live, index, doc: doc_current[0] and index == "news_test" and doc in ("a", "b"),
        "fixture-model-revision",
        lambda live, model, transport: model_current[0] and model == "fixture-model-revision" and transport is call)
    def run():
        return execute_claimed_nround_job(
        report_store=store, checkpoint_store=checkpoint, claimed_job=job,
        coordinator=coordinator, constraints=scope, evaluator=evaluator,
        authorized_indexes=scope.allowed_indexes, es_client=client, semantic_assessor=None,
        check_owner_index=context.policy.check_owner_index,
        check_question_branches=context.policy.check_question_branches,
        query_for_snippet=scope.question[:2048],
        _batch_limits=SemanticBatchLimits(report_row_limit=100, context_bytes=32768, response_bytes=4096),
        _batch_authorize=authorize, _batch_call=call, _handoff_context=context)
    if case in ("model_changed", "document_changed"):
        with pytest.raises(ClaimedNroundJobExecutionError):
            run()
        assert not coordinator.history
        assert len(calls) == budget.semantic_batches_claimed == 1
        assert len(targeted) == 1
        return
    started = perf_counter_ns()
    result = run()
    elapsed_ms = (perf_counter_ns() - started) / 1000000
    assert len(result.private_result.rounds) == budget.rounds_started == 1
    assert coordinator.safe_progress()["termination"] == "SUFFICIENT"
    assert len(client.searches) == 1
    assert len(targeted) == int(enabled)
    assert len(calls) == budget.semantic_batches_claimed == (2 if enabled and case == "changed" else 1)
    if enabled and case == "changed":
        assert len(json.loads(calls[1])["evidence"]) == 1
    assert "fixture-model-revision" not in repr(result)
    payloads = [json.loads(p) for p in calls]
    return ({
        "es_attempts": 24 - budget.snapshot().remaining_es_calls,
        "targeted_es_attempts": len(targeted), "pit_closes": sum(k == "close" for k, _ in client.calls),
        "model_attempts": len(calls), "logical_checks": sum(len(p["evidence"]) * len(p["targets"]) for p in payloads),
        "input_bytes": sum(input_bytes), "output_bytes": sum(output_bytes),
        "rounds": budget.rounds_started, "elapsed_ms": round(elapsed_ms, 3),
        "report_rows": len(result.private_result._report_rows),
    }, coordinator.history, frozenset(result.private_result._report_rows))


@pytest.mark.parametrize("case", ["reuse", "changed"])
def test_handoff_matched_total_cost(tmp_path, monkeypatch, case):
    """A/B: same final source data, same deterministic verdicts, full cost."""
    import json
    results = []
    for enabled in (False, True):
        path = tmp_path / ("enabled" if enabled else "baseline")
        path.mkdir()
        with monkeypatch.context() as patch:
            results.append(_run_handoff_cost_case(path, patch, case, enabled=enabled))
    (baseline, baseline_history, baseline_rows), (candidate, candidate_history, candidate_rows) = results
    assert baseline_rows and baseline_rows == candidate_rows
    assert baseline_history == candidate_history
    assert baseline["rounds"] == candidate["rounds"] == 1
    assert candidate["targeted_es_attempts"] == 1
    assert candidate["es_attempts"] == baseline["es_attempts"] + 1
    assert candidate["pit_closes"] == baseline["pit_closes"]
    if case == "reuse":
        assert candidate["model_attempts"] == baseline["model_attempts"]
        assert candidate["logical_checks"] == baseline["logical_checks"]
    else:
        assert candidate["model_attempts"] == baseline["model_attempts"] + 1
        assert candidate["logical_checks"] > baseline["logical_checks"]
    print("SRAF_HANDOFF_MATCHED_COST=" + json.dumps({
        "scenario": case, "baseline": baseline, "handoff": candidate,
        "exact_report_projection_parity": True, "exact_history_parity": True,
        "transport": "synthetic_es_and_model", "production_data": False,
        "actual_llm": False, "scope": "claimed_retrieval_only",
    }, sort_keys=True))


def test_handoff_dependency_failure_is_not_sanitized_as_job_failure(monkeypatch):
    import builtins
    from api.services.sraf_nround_claimed_job_runner import execute_claimed_nround_job

    original = builtins.__import__
    def importing(name, *args, **kwargs):
        if name == "api.services.sraf_claimed_handoff":
            raise ImportError("synthetic missing handoff dependency")
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", importing)
    with pytest.raises(ImportError, match="synthetic missing handoff dependency"):
        execute_claimed_nround_job(
            report_store=None, checkpoint_store=None, claimed_job=None,
            coordinator=None, constraints=None, evaluator=None, authorized_indexes=(),
            es_client=None, semantic_assessor=None, check_owner_index=None,
            check_question_branches=None, query_for_snippet="", _handoff_context=object())


@pytest.mark.parametrize("case", ["valid", "truncated", "missing", "wrong_target", "wrong_prompt", "revoked"])
def test_private_joint_handoff_advisory_bound_to_current_initial_and_compiled_targets(tmp_path, monkeypatch, case):
    from dataclasses import replace
    from api.services import sraf_chat_deep_dispatch as dispatch

    auth, state, identity, ordinary, _, _ = _handoff_fixture(
        tmp_path, monkeypatch, joint=case != "missing", truncated=case == "truncated")
    if case != "missing":
        receipt = ordinary.ordinary_joint_review
        assert receipt is not None
        if case == "wrong_target":
            ordinary = replace(ordinary, ordinary_joint_review=replace(receipt,
                review=replace(receipt.review, targets=(("aspect", "wrong target"),))))
        elif case == "wrong_prompt":
            ordinary = replace(ordinary, ordinary_joint_review=replace(receipt, prompt_digest="0"*64))
        elif case == "revoked":
            auth.reject_user("owner", rejected_by="operator")
    advisory = dispatch._prepare_joint_handoff_advisory(state, identity, ordinary)
    if case in ("valid", "truncated"):
        assert advisory is not None and advisory.support
        assert all(x == ((1, 1) if case == "valid" else (0, 0)) for x in advisory.support)
        assert advisory.safe_audit()["coverage_sufficient"] is False
        assert advisory.safe_audit()["request_wide_attested"] is False
    else:
        assert advisory is None
    assert state.report_job_store.list_owned_summaries(owner_kind="user", owner_id="owner") == []


def _necessity_usage(count=2):
    return {
        "schema": "sraf_report_evidence_usage_v1", "selection_mode": "strong_first",
        "llm_skipped_incomplete": False, "llm_skipped_no_evidence": False,
        "incoming": 2, "strong": 2, "weak": 0, "picked": count, "compressed": count,
        "llm_input": count, "incoming_identified_sources": 2,
        "picked_identified_sources": count, "llm_input_identified_sources": count,
        "max_for_llm": 120, "prompt_chars": 100, "truncated_notes": 0, "truncated_titles": 0,
        "review": {"schema": "sraf_report_evidence_review_v1", "mode": "shadow",
                   "status": "shadow", "reason": "none", "anomaly": False,
                   "before": count, "after": count, "proposed_removed": 0, "removed": 0,
                   "calls": 1, "batches": 1, "input_chars": 100, "elapsed_ms": 1,
                   "batch_items_limit": 125, "batch_char_limit": 24000},
        "citation_labels": {"schema": "sraf_report_citation_labels_v1",
                            "status": "labels_match", "labels_seen": count,
                            "unique_labels": count, "unmapped_labels": 0,
                            "allowed_reference_count": count},
        "evidence_information": {"schema": "sraf_report_evidence_information_v1",
                                 "status": "measured_only", "rows": count,
                                 "total_visible_chars": 500, "short_notes": 0, "date_only_notes": 0},
    }


@pytest.mark.parametrize("case,expected,reason", [
    ("clean", "LOW_PRIORITY_CANDIDATE", "no_mechanical_gap_observed"),
    ("sparse", "DEEP_RECOMMENDED", "target_support_deficits"),
    ("truncated", "DEEP_RECOMMENDED", "partial_notes"),
    ("incomplete", "DEEP_RECOMMENDED", "incomplete_search"),
    ("citation", "DEEP_RECOMMENDED", "citation_labels_not_confirmed"),
    ("short", "DEEP_RECOMMENDED", "information_quantity_warning"),
    ("review_warning", "DEEP_RECOMMENDED", "review_warning"),
    ("weak", "DEEP_RECOMMENDED", "weak_evidence_present"),
    ("missing", "ABSTAIN", "joint_observation_unavailable"),
    ("disabled", "ABSTAIN", "shadow_not_enabled"),
    ("metrics", "ABSTAIN", "initial_quality_signals_unavailable"),
    ("count_mismatch", "ABSTAIN", "initial_quality_signals_unavailable"),
    ("revoked", "ABSTAIN", "joint_observation_unavailable"),
])
def test_initial_necessity_shadow_is_read_only_and_never_suppresses_dispatch(
        tmp_path, monkeypatch, case, expected, reason):
    import copy
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services.sraf_initial_necessity import (
        NecessityShadowPolicy, evaluate_auto_necessity_shadow)

    auth, state, identity, ordinary, disk, _ = _handoff_fixture(
        tmp_path, monkeypatch, joint=case != "missing",
        joint_all=case != "sparse", truncated=case == "truncated")
    usage = _necessity_usage(1 if case == "sparse" else 2)
    if case == "incomplete":
        ordinary.output["result_incomplete"] = True
    elif case == "citation":
        usage["citation_labels"].update(status="no_labels", labels_seen=0, unique_labels=0)
    elif case == "short":
        usage["evidence_information"].update(status="limited_text")
    elif case == "review_warning":
        usage["review"].update(anomaly=True, reason="high_rejection_rate", proposed_removed=1)
    elif case == "weak":
        usage.update(strong=1, weak=1)
    elif case == "metrics":
        usage.pop("citation_labels")
    elif case == "count_mismatch":
        usage["evidence_information"]["rows"] = 1
    elif case == "revoked":
        auth.reject_user("owner", rejected_by="operator")
    ordinary.output["evidence_usage"] = usage
    disk["structured_history"][ordinary.session_id][ordinary.turn_id] = copy.deepcopy(ordinary.output)
    before = copy.deepcopy(ordinary.output)
    decision = evaluate_auto_necessity_shadow(state, identity, ordinary,
        policy=None if case == "disabled" else NecessityShadowPolicy())
    audit = decision.safe_audit()
    assert audit["recommendation"] == expected and reason in audit["reasons"]
    assert audit["coverage_sufficient"] is False
    assert audit["request_wide_attested"] is False
    assert audit["dispatch_changed"] is False
    assert audit["calibrated_gain_estimate"] is None
    assert (audit["targets"] is None) == (expected == "ABSTAIN")
    assert ordinary.output == before
    assert state.report_job_store.list_owned_summaries(owner_kind="user", owner_id="owner") == []
    if case in ("clean", "sparse", "disabled", "metrics"):
        job, created = dispatch.admit_after_ordinary(state, identity, ordinary)
        assert created and job.job_id
        assert job.status == "queued"


def test_necessity_policy_rejects_invalid_thresholds():
    from api.services.sraf_initial_necessity import NecessityShadowPolicy
    for kwargs in ({"min_evidence": True}, {"min_evidence": 0}, {"min_sources": 11}):
        with pytest.raises(ValueError, match="invalid_necessity_shadow_policy"):
            NecessityShadowPolicy(**kwargs)


# Hand-authored counterexamples, not sampled model outputs. The reference
# fact sets are fixed independently of the shadow rule and its thresholds.
# Equal initial mechanical signals deliberately admit different outcomes.
_NECESSITY_GAIN_CASES = (
    # id, initial signals, initial claims, deep claims (None = unverified)
    ("redundant", "clean", ("response", "cooperation"), ("response", "cooperation")),
    ("hidden_condition", "clean", ("response", "cooperation"), ("response", "cooperation", "condition")),
    ("hidden_correction", "clean", ("response", "wrong_deadline"), ("response", "deadline")),
    ("new_error", "clean", ("response", "cooperation"), ("response", "cooperation", "wrong_deadline")),
    ("deep_unverified", "clean", ("response", "cooperation"), None),
    ("sparse_gain", "sparse", ("response",), ("response", "cooperation")),
    ("sparse_redundant", "sparse", ("response",), ("response",)),
    ("partial_gain", "incomplete", ("response", "cooperation"), ("response", "cooperation", "condition")),
    ("warning_redundant", "citation", ("response", "cooperation"), ("response", "cooperation")),
    ("unknown_gain", "missing", ("response",), ("response", "cooperation")),
    ("unknown_outcome", "missing", ("response",), None),
)
_NECESSITY_GOLD_FACTS = frozenset(("response", "cooperation", "condition", "deadline"))
_NECESSITY_MATERIAL_FACTS = frozenset(("cooperation", "condition", "deadline"))
_NECESSITY_FIXTURE_TEXT = {
    "response": "模擬聯合國外交回應已公布。",
    "cooperation": "模擬合作計畫已獲確認。",
    "condition": "模擬合作計畫仍有必要的生效條件。",
    "deadline": "模擬期限為八月底。",
    "wrong_deadline": "模擬期限為九月底。",
}


def _label_synthetic_marginal_gain(initial, deep):
    """Reference annotation on scripted facts, independent of Evidence counts.

    No positive gain credit for lost supported facts or newly unsupported
    claims; unknown outcomes never count as safe skips. Correcting an
    unsupported claim counts as material even without additional facts.
    """
    if deep is None:
        return "UNKNOWN", False
    initial, deep = set(initial), set(deep)
    good = _NECESSITY_GOLD_FACTS
    new_valid = (deep - initial) & good
    removed_error = (initial - deep) - good
    lost_valid = (initial - deep) & good
    introduced_error = (deep - initial) - good
    material = bool(new_valid & _NECESSITY_MATERIAL_FACTS or removed_error)
    if lost_valid or introduced_error:
        return "REGRESSION", material
    return ("MATERIAL_GAIN" if material else "NO_MATERIAL_GAIN"), material


def test_necessity_shadow_matched_gain_counterexamples(tmp_path, monkeypatch):
    """Actual shadow on paired synthetic initial/deep factual annotations.

    This is an adversarial decision test, not a retrieval/model/report E2E,
    statistical quality calibration or actual compute savings experiment.
    """
    import copy
    import json
    from collections import Counter
    from api.services.sraf_initial_necessity import (
        NecessityShadowPolicy, evaluate_auto_necessity_shadow)

    matrix = Counter()
    critical_misses = 0
    for case, signals, initial_claims, deep_claims in _NECESSITY_GAIN_CASES:
        path = tmp_path / case
        path.mkdir()
        with monkeypatch.context() as patch:
            _, state, identity, ordinary, disk, _ = _handoff_fixture(
                path, patch, joint=signals != "missing", joint_all=signals != "sparse")
            usage = _necessity_usage(1 if signals == "sparse" else 2)
            if signals == "incomplete":
                ordinary.output["result_incomplete"] = True
            if signals == "citation":
                usage["citation_labels"].update(status="no_labels", labels_seen=0, unique_labels=0)
            ordinary.output["answer"] = " ".join(_NECESSITY_FIXTURE_TEXT[x] for x in initial_claims)
            ordinary.output["evidence_usage"] = usage
            disk["structured_history"][ordinary.session_id][ordinary.turn_id] = copy.deepcopy(ordinary.output)
            before = copy.deepcopy(ordinary.output)
            # Run the production candidate logic before inspecting outcome.
            decision = evaluate_auto_necessity_shadow(
                state, identity, ordinary, policy=NecessityShadowPolicy())
            label, material = _label_synthetic_marginal_gain(initial_claims, deep_claims)
            matrix[(decision.recommendation, label)] += 1
            critical_misses += int(decision.recommendation == "LOW_PRIORITY_CANDIDATE" and material)
            assert decision.safe_audit()["dispatch_changed"] is False
            assert decision.safe_audit()["calibrated_gain_estimate"] is None
            assert ordinary.output == before
            assert state.report_job_store.list_owned_summaries(owner_kind="user", owner_id="owner") == []

    assert matrix == Counter({
        ("LOW_PRIORITY_CANDIDATE", "NO_MATERIAL_GAIN"): 1,
        ("LOW_PRIORITY_CANDIDATE", "MATERIAL_GAIN"): 2,
        ("LOW_PRIORITY_CANDIDATE", "REGRESSION"): 1,
        ("LOW_PRIORITY_CANDIDATE", "UNKNOWN"): 1,
        ("DEEP_RECOMMENDED", "MATERIAL_GAIN"): 2,
        ("DEEP_RECOMMENDED", "NO_MATERIAL_GAIN"): 2,
        ("ABSTAIN", "MATERIAL_GAIN"): 1,
        ("ABSTAIN", "UNKNOWN"): 1,
    })
    assert critical_misses == 2
    low = sum(n for (d, _), n in matrix.items() if d == "LOW_PRIORITY_CANDIDATE")
    # Deliberately NOT an acceptance gate for skip: a passing test proves
    # the counterexample exists. Unknown and regression are separate bins.
    print("SRAF_NECESSITY_GAIN_COUNTEREXAMPLES=" + json.dumps({
        "cases": len(_NECESSITY_GAIN_CASES),
        "matrix": {d: {o: matrix[d, o] for o in
                      ("MATERIAL_GAIN", "NO_MATERIAL_GAIN", "REGRESSION", "UNKNOWN")}
                   for d in ("LOW_PRIORITY_CANDIDATE", "DEEP_RECOMMENDED", "ABSTAIN")},
        "hypothetical_low_priority_count": low,
        "material_gain_misses": critical_misses,
        "actual_jobs_suppressed": 0,
        "shadow_only": True,
        "reference": "hand_authored_synthetic_fact_annotations",
        "actual_deep_report_generated": False,
        "actual_llm": False,
        "calibrated": False,
    }, sort_keys=True))


@pytest.mark.parametrize("case", ["valid", "stale", "revoked", "missing", "clean", "disabled", "wrong_scope"])
def test_initial_gap_priority_factory_binds_verified_initial_and_live_owner(tmp_path, monkeypatch, case):
    import copy
    from dataclasses import replace
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services.sraf_initial_necessity import (
        NecessityShadowPolicy, prepare_initial_gap_priority)
    from api.services.sraf_deep_scope_policy import compile_deep_question

    auth, state, identity, ordinary, disk, _ = _handoff_fixture(
        tmp_path, monkeypatch, joint=case != "missing", joint_all=case == "clean")
    ordinary.output["evidence_usage"] = _necessity_usage(2 if case == "clean" else 1)
    disk["structured_history"][ordinary.session_id][ordinary.turn_id] = copy.deepcopy(ordinary.output)
    constraints = compile_deep_question(PROMPT, ("news_test",)).constraints
    if case == "wrong_scope":
        constraints = replace(constraints, allowed_indexes=("other",))
    priority = prepare_initial_gap_priority(state, identity, ordinary, constraints=constraints,
        policy=None if case == "disabled" else NecessityShadowPolicy())
    if case in ("valid", "stale", "revoked"):
        assert priority is not None and priority.constraints is constraints
        assert priority.gaps
        assert priority.is_current()
        if case == "stale":
            disk["structured_history"][ordinary.session_id][ordinary.turn_id]["answer"] = "changed"
        if case == "revoked":
            auth.reject_user("owner", rejected_by="operator")
        assert priority.is_current() is (case == "valid")
    else:
        assert priority is None
    assert state.report_job_store.list_owned_summaries(owner_kind="user", owner_id="owner") == []


@pytest.mark.parametrize("policy,aged,allow_adaptive,expected", [
    (None, False, True, "auto"),
    (300, False, True, "ordinary"),
    (300, True, True, "auto"),
    (300, True, False, "ordinary"),
    (300, False, False, "ordinary"),
])
def test_auto_deep_claim_priority_aging_and_hold(tmp_path, monkeypatch, policy, aged,
                                                 allow_adaptive, expected):
    from datetime import datetime, timedelta, timezone
    from api.services import sraf_chat_deep_dispatch as dispatch

    _, state, identity, ordinary, _, _ = _handoff_fixture(tmp_path, monkeypatch)
    auto, created = dispatch.admit_after_ordinary(state, identity, ordinary)
    assert created
    store = state.report_job_store
    normal, created = store.create(job_id="rpt_priority_normal", prompt="ordinary",
        filename=None, session_id="s", model="m", options={},
        metadata={"priority": "background"}, idempotency_key="ordinary-priority",
        request_hash="ordinary-priority", owner_kind="service", owner_id="scheduler")
    assert created
    # Only modify timestamps in the disposable test DB, without sleeping.
    now = datetime.now(timezone.utc)
    with store._connect() as con:
        for job, age in ((auto, 600 if aged else 20), (normal, 10)):
            con.execute("UPDATE report_jobs SET created_at=? WHERE job_id=?",
                        ((now - timedelta(seconds=age)).isoformat(), job.job_id))
    selected = store.claim_next(allow_adaptive=allow_adaptive,
                               _auto_deep_max_wait_seconds=policy)
    assert selected.job_id == (auto.job_id if expected == "auto" else normal.job_id)
    assert selected.status == "running"
    other = normal if expected == "auto" else auto
    assert store.get(other.job_id).status == "queued"
    # Idempotent replay never creates or reprioritizes a new Job.
    replay, created = dispatch.admit_after_ordinary(state, identity, ordinary)
    assert not created and replay.job_id == auto.job_id
    if not allow_adaptive:
        assert store.claim_next(allow_adaptive=False,
                               _auto_deep_max_wait_seconds=policy) is None


def test_auto_deep_claim_priority_keeps_explicit_deep_and_atomic_claim(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timedelta, timezone
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services.sraf_adaptive_job_runtime import create_adaptive_job, AdaptiveJobIntent

    _, state, identity, ordinary, _, _ = _handoff_fixture(tmp_path, monkeypatch)
    auto, created = dispatch.admit_after_ordinary(state, identity, ordinary)
    assert created
    store = state.report_job_store
    explicit, created = create_adaptive_job(store,
        intent=AdaptiveJobIntent.from_options(auto.options, auto.prompt),
        owner_id=auto.owner_id, owner_binding=auto.metadata["adaptive_owner_binding"],
        idempotency_key="explicit-priority", max_active_jobs=10)
    assert created
    now = datetime.now(timezone.utc)
    with store._connect() as con:
        for job, age in ((auto, 20), (explicit, 10)):
            con.execute("UPDATE report_jobs SET created_at=? WHERE job_id=?",
                        ((now - timedelta(seconds=age)).isoformat(), job.job_id))
    first = store.claim_next(_auto_deep_max_wait_seconds=300)
    assert first.job_id == explicit.job_id
    with ThreadPoolExecutor(2) as pool:
        claimed = list(pool.map(lambda _: store.claim_next(
            _auto_deep_max_wait_seconds=300), range(2)))
    assert [j.job_id for j in claimed if j is not None] == [auto.job_id]
    assert store.get(first.job_id).status == "running"
    assert store.get(auto.job_id).status == "running"


@pytest.mark.parametrize("case", ["retained", "default_off", "paired", "missing", "capacity", "revoked", "store_error"])
def test_ordinary_only_private_retention_without_fake_job(http, monkeypatch, case):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services import report_job_store as storage
    from api.services.report_job_store import ReportJobStore
    import sqlite3
    client, app, identity, events, auth = http
    app.state._ordinary_retention_pilot = case != "default_off"
    if case != "paired":
        app.state.deep_chat_auto_base_url = None
    original = chat.execute_agent_turn
    disk = {}
    def execute(**kw):
        turn = original(**kw)
        tid = "c"*32
        out = dict(turn.output, session_id=turn.session_id, turn_id=tid, request_id=tid)
        if case != "missing":
            disk["structured_history"] = {turn.session_id: {tid: out.copy()}}
        if case == "revoked":
            auth.reject_user("owner", rejected_by="operator")
        return replace(turn, turn_id=tid, request_id=tid, output=out)
    monkeypatch.setattr(chat, "execute_agent_turn", execute)
    monkeypatch.setattr(dispatch.API_STORE, "read_raw", lambda: disk)
    if case == "capacity":
        monkeypatch.setattr(storage, "_INITIAL_ARCHIVE_TOTAL_BYTES", 1)
    if case == "store_error":
        def fail(*a, **k):
            raise sqlite3.OperationalError("synthetic disk failure")
        monkeypatch.setattr(ReportJobStore, "retain_ordinary_initial", fail)
    msg = message(post(client))
    assert "一般版正文" in msg["content"]
    assert ("deep_report" in msg["context"]) == (case == "paired")
    store = ReportJobStore(app.state.report_job_store.db_path)
    with sqlite3.connect(store.db_path) as con:
        table = con.execute("SELECT 1 FROM sqlite_master WHERE name='sraf_ordinary_initial_archive'").fetchone()
        rows = con.execute("SELECT report_id,owner_binding FROM sraf_ordinary_initial_archive").fetchall() if table else []
        assert con.execute("SELECT COUNT(*) FROM report_jobs").fetchone()[0] == (case == "paired")
    if case == "retained":
        assert len(rows) == 1
        report_id, binding = rows[0]
        assert report_id not in str(msg)
        snapshot = store.read_ordinary_initial(report_id=report_id, owner_id="owner", owner_binding=binding)
        assert snapshot == next(iter(next(iter(disk["structured_history"].values())).values()))
        assert store.read_ordinary_initial(report_id=report_id, owner_id="other", owner_binding=binding) is None
        assert store.read_ordinary_initial(report_id=report_id, owner_id="owner", owner_binding="0"*64) is None
        disk.clear()
        assert store.read_ordinary_initial(report_id=report_id, owner_id="owner", owner_binding=binding) == snapshot
        with sqlite3.connect(store.db_path) as con:
            con.execute("UPDATE sraf_ordinary_initial_archive SET snapshot_json=?", (b"{}",))
        assert store.read_ordinary_initial(report_id=report_id, owner_id="owner", owner_binding=binding) is None
    else:
        assert not rows


def test_ordinary_archive_exact_replay_conflict_and_shared_cap(http, monkeypatch):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services import report_job_store as storage
    import sqlite3
    client, app, identity, events, auth = http
    app.state._ordinary_retention_pilot = True
    app.state.deep_chat_auto_base_url = None
    original = chat.execute_agent_turn
    disk = {}
    observed = []
    def execute(**kw):
        turn = original(**kw)
        tid = "d"*32
        out = dict(turn.output, session_id=turn.session_id, turn_id=tid, request_id=tid)
        disk["structured_history"] = {turn.session_id: {tid: out.copy()}}
        result = replace(turn, turn_id=tid, request_id=tid, output=out)
        observed.append(result)
        return result
    monkeypatch.setattr(chat, "execute_agent_turn", execute)
    monkeypatch.setattr(dispatch.API_STORE, "read_raw", lambda: disk)
    message(post(client))
    store = app.state.report_job_store
    ref = dispatch._observed_initial_report_ref(observed[-1])
    kwargs = dict(owner_id="owner", owner_binding=active_account_binding("owner"))
    rid = store.retain_ordinary_initial(ref=ref, **kwargs)
    assert rid == store.retain_ordinary_initial(ref=ref, **kwargs)
    import json
    from hashlib import sha256
    altered = dict(observed[-1].output, answer="different")
    raw = json.dumps(altered, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="ordinary_initial_conflict"):
        store.retain_ordinary_initial(ref=replace(ref, snapshot_sha256=sha256(raw).hexdigest(),
                                                 _snapshot_json=raw), **kwargs)
    # Existing ordinary bytes count against paired capacity too.
    monkeypatch.setattr(storage, "_INITIAL_ARCHIVE_TOTAL_BYTES", len(ref._snapshot_json))
    with store._connect() as con:
        con.execute("BEGIN IMMEDIATE")
        store._register_initial_snapshot(con, "synthetic-pair", ref)
        assert con.execute("SELECT COUNT(*) FROM sraf_chat_initial_report_archive").fetchone()[0] == 0
    with sqlite3.connect(store.db_path) as con:
        assert con.execute("SELECT COUNT(*) FROM sraf_ordinary_initial_archive").fetchone()[0] == 1


def test_ordinary_initial_history_owner_paging_and_exact_word(http, monkeypatch):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.routers import report_jobs
    from api.security.models import AuthPrincipal
    from api.security.scopes import REPORT_LEGACY_DOWNLOAD
    from io import BytesIO
    from docx import Document
    import sqlite3

    client, app, identity, events, auth = http
    app.include_router(report_jobs.router)
    app.state._ordinary_retention_pilot = True
    app.state.deep_chat_auto_base_url = None
    path = "/v1/report/jobs/initial-reports"
    assert client.get(path).json() == {"items": [], "limit": 20, "offset": 0, "has_more": False}
    original = chat.execute_agent_turn
    disk = {}
    counter = [0]
    def execute(**kw):
        turn = original(**kw)
        counter[0] += 1
        tid = ("%032x" % counter[0])
        out = dict(turn.output, session_id=turn.session_id, turn_id=tid, request_id=tid,
                   answer="# 國際能源供應情勢 %s\n\nordinary-%s" % (counter[0], counter[0]))
        disk["structured_history"] = {turn.session_id: {tid: out.copy()}}
        return replace(turn, turn_id=tid, request_id=tid, output=out)
    monkeypatch.setattr(chat, "execute_agent_turn", execute)
    monkeypatch.setattr(dispatch.API_STORE, "read_raw", lambda: disk)
    message(post(client))
    message(post(client))
    disk.clear()
    store = app.state.report_job_store
    with sqlite3.connect(store.db_path) as con:
        assert con.execute("SELECT COUNT(*) FROM report_jobs").fetchone()[0] == 0
        con.execute("UPDATE sraf_ordinary_initial_archive SET created_at=?",
                    ("2026-12-13T00:00:00+00:00",))
    first = client.get(path + "?limit=1")
    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-store"
    page = first.json()
    assert page["has_more"] and len(page["items"]) == 1
    item = page["items"][0]
    assert set(item) == {"report_id", "created_at", "execution_mode", "retention"}
    assert item["execution_mode"] == "ordinary" and item["retention"] == "metadata_only"
    titles = client.get(path + "?limit=1&include_titles=true").json()["items"]
    assert len(titles) == 1 and titles[0]["report_id"] == item["report_id"]
    assert titles[0]["display_title"] in ("國際能源供應情勢 1", "國際能源供應情勢 2")
    rid = item["report_id"]
    second = client.get(path + "?limit=1&offset=1").json()
    assert not second["has_more"] and second["items"][0]["report_id"] != rid
    assert client.get(path + "?limit=101").status_code == 422
    assert client.get(path + "?offset=65536").status_code == 422
    word = path + "/" + rid + "/word"
    snapshot = store.read_ordinary_initial(report_id=rid, owner_id="owner",
                                           owner_binding=active_account_binding("owner"))
    response = client.get(word)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert snapshot["answer"].split("\n")[-1] in "\n".join(p.text for p in Document(BytesIO(response.content)).paragraphs)
    owner = identity["principal"]
    identity["principal"] = replace(owner, scopes=owner.scopes - {REPORT_LEGACY_DOWNLOAD})
    assert client.get(path).status_code == 403 and client.get(word).status_code == 403
    identity["principal"] = AuthPrincipal("service", "owner", None, owner.scopes, "synthetic")
    assert client.get(path).status_code == 404 and client.get(word).status_code == 404
    identity["principal"] = owner
    with sqlite3.connect(store.db_path) as con:
        con.execute("UPDATE sraf_ordinary_initial_archive SET snapshot_json=? WHERE report_id=?", (b"{}", rid))
    assert client.get(path).status_code == 200  # metadata is not a content check
    assert client.get(word).status_code == 404
    assert client.get(path + "/invalid/word").status_code == 404


def test_ordinary_initial_history_binding_and_revocation_during_export(http, monkeypatch):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.routers import report_jobs
    from api.services.report_job_store import InitialReportRef
    from api.services.sraf_session_namespace import bind_openwebui_session
    from api.services.auth_tokens import create_token
    from api.services.auth_support import AuthUser
    from api.security.principal import optional_principal
    import json
    from hashlib import sha256

    client, app, identity, events, auth = http
    app.include_router(report_jobs.router)
    owner = identity["principal"]
    binding = active_account_binding("owner")
    session = bind_openwebui_session(owner, ("archive",)).key
    tid = "e"*32
    raw = json.dumps({"mode":"SRA_REPORT","session_id":session,"turn_id":tid,
                      "request_id":tid,"answer":"private original"}, sort_keys=True,
                     ensure_ascii=False,separators=(",",":")).encode()
    ref = InitialReportRef(session, tid, sha256(raw).hexdigest(), raw)
    rid = app.state.report_job_store.retain_ordinary_initial(owner_id="owner",
                                                            owner_binding=binding, ref=ref)
    path = "/v1/report/jobs/initial-reports"
    word = path + "/" + rid + "/word"
    other_row = auth.get_user("other")
    other = optional_principal("Bearer " + create_token(
        AuthUser("other", other_row["role"], "active"), auth.get_user))
    identity["principal"] = other
    assert client.get(path).json()["items"] == []
    assert client.get(word).status_code == 404
    identity["principal"] = owner
    export = report_jobs.ExportWordService.build_docx_bytes
    def revoked(self, *a, **k):
        result = export(self, *a, **k)
        auth.reject_user("owner", rejected_by="operator")
        return result
    monkeypatch.setattr(report_jobs.ExportWordService, "build_docx_bytes", revoked)
    assert client.get(word).status_code == 404
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("out,expected", [
    ({"answer":"# 國際能源供應情勢\n正文"}, "國際能源供應情勢"),
    ({"answer":"## 摘要\n正文", "query_meta":{"core_terms":["能源","供應"]}}, "主題詞：能源、供應"),
    ({"answer":"正文\n# 後段標題","question":"private question"}, None),
    ({"answer":"# <script>\n正文"}, None),
    ({"answer":"# abc\u202eDEF\n正文"}, None),
    ({"answer":"# "+"長"*101+"\n正文"}, None),
    ({"answer":"正文", "data_agent":{"runs":[{"query_meta":{"core_terms":["聯合國","外交"]}}]}}, "主題詞：聯合國、外交"),
    ({"answer":"正文","citations":[{"title":"private source"}]}, None),
])
def test_initial_history_literal_title_rules(out, expected):
    from api.services.report_job_store import _initial_display_title
    assert _initial_display_title(out) == expected


def test_paired_initial_history_title_requires_current_download_scopes(http, monkeypatch):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.routers import report_jobs
    from api.security.scopes import REPORT_LEGACY_DOWNLOAD
    import sqlite3
    client, app, identity, events, auth = http
    app.include_router(report_jobs.router)
    original = chat.execute_agent_turn
    disk = {}
    def execute(**kw):
        turn = original(**kw)
        tid = "f"*32
        out = dict(turn.output, session_id=turn.session_id, turn_id=tid, request_id=tid,
                   answer="# 聯合國外交回應\n報告正文")
        disk["structured_history"] = {turn.session_id: {tid: out.copy()}}
        return replace(turn, turn_id=tid, request_id=tid, output=out)
    monkeypatch.setattr(chat, "execute_agent_turn", execute)
    monkeypatch.setattr(dispatch.API_STORE, "read_raw", lambda: disk)
    jid = message(post(client))["context"]["deep_report"]["job_id"]
    path = "/v1/report/jobs"
    assert "display_title" not in client.get(path).json()["items"][0]
    row = client.get(path+"?include_titles=true").json()["items"][0]
    assert row["job_id"] == jid and row["display_title"] == "聯合國外交回應"
    owner = identity["principal"]
    identity["principal"] = replace(owner, scopes=owner.scopes - {REPORT_LEGACY_DOWNLOAD})
    assert "display_title" not in client.get(path+"?include_titles=true").json()["items"][0]
    identity["principal"] = owner
    with sqlite3.connect(app.state.report_job_store.db_path) as con:
        con.execute("UPDATE sraf_initial_report_titles SET snapshot_sha256=?", ("0"*64,))
    assert client.get(path+"?include_titles=true").json()["items"][0]["display_title"] is None


def test_initial_history_search_literal_before_pagination_and_owner(http):
    from api.routers import report_jobs
    from api.services.report_job_store import InitialReportRef
    from api.services.sraf_session_namespace import bind_openwebui_session
    from hashlib import sha256
    import json
    import sqlite3

    client, app, identity, events, auth = http
    app.include_router(report_jobs.router)
    owner = identity["principal"]
    binding = active_account_binding("owner")
    session = bind_openwebui_session(owner, ("search-archive",)).key
    store = app.state.report_job_store
    ids = {}
    for i, title in enumerate(("能源%_供應", "能源一般", "外交", "能源%_分析"), 1):
        tid = "%032x" % i
        raw = json.dumps({"mode":"SRA_REPORT","session_id":session,"turn_id":tid,
                          "request_id":tid,"answer":"# "+title+"\\nBODY_PRIVATE"},
                         ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
        # Actual newline in saved report, not a two-character escape.
        out = json.loads(raw)
        out["answer"] = "# "+title+"\nBODY_PRIVATE"
        raw = json.dumps(out,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
        ids[title] = store.retain_ordinary_initial(owner_id="owner",owner_binding=binding,
                    ref=InitialReportRef(session,tid,sha256(raw).hexdigest(),raw))
    path="/v1/report/jobs/initial-reports/search"
    def search(keyword, **kw):
        result=client.post(path,json={"keyword":keyword,**kw})
        assert result.status_code==200, result.text
        assert result.headers["cache-control"]=="no-store"
        assert result.json()["search_applied"] is True
        return result.json()
    first=search("%_",limit=1)
    second=search("%_",limit=1,offset=1)
    assert first["has_more"] and not second["has_more"]
    assert {first["items"][0]["report_id"],second["items"][0]["report_id"]}=={ids["能源%_供應"],ids["能源%_分析"]}
    assert search("BODY_PRIVATE")["items"]==[]
    assert search(ids["外交"])["items"][0]["report_id"]==ids["外交"]
    assert client.post(path,json={"keyword":" "}).status_code==422
    assert client.post(path,json={"keyword":"能源","status":"running"}).status_code==422
    with sqlite3.connect(store.db_path) as con:
        con.execute("UPDATE sraf_initial_report_titles SET snapshot_sha256=? WHERE record_id=?",("0"*64,ids["能源%_供應"]))
    assert [x["report_id"] for x in search("%_")["items"]]==[ids["能源%_分析"]]


def test_paired_history_search_cannot_match_hidden_title(http, monkeypatch):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.routers import report_jobs
    from api.security.scopes import REPORT_LEGACY_DOWNLOAD
    client, app, identity, events, auth = http
    app.include_router(report_jobs.router)
    original=chat.execute_agent_turn
    disk={}
    def execute(**kw):
        turn=original(**kw)
        tid="f"*32
        out=dict(turn.output,session_id=turn.session_id,turn_id=tid,request_id=tid,
                 answer="# 專屬能源標題\n正文")
        disk["structured_history"]={turn.session_id:{tid:out.copy()}}
        return replace(turn,turn_id=tid,request_id=tid,output=out)
    monkeypatch.setattr(chat,"execute_agent_turn",execute)
    monkeypatch.setattr(dispatch.API_STORE,"read_raw",lambda:disk)
    jid=message(post(client))["context"]["deep_report"]["job_id"]
    path="/v1/report/jobs/history-search"
    def search(keyword,**kw):
        result=client.post(path,json={"keyword":keyword,**kw})
        assert result.status_code==200,result.text
        assert result.json()["search_applied"] is True
        return result.json()["items"]
    assert search("專屬能源")[0]["job_id"]==jid
    assert search("專屬能源",status="completed")==[]
    assert search(PROMPT)==[]
    owner=identity["principal"]
    identity["principal"]=replace(owner,scopes=owner.scopes-{REPORT_LEGACY_DOWNLOAD})
    assert search("專屬能源")==[]
    assert search(jid)[0]["job_id"]==jid


def test_configured_archive_capacity_preserves_existing_and_pair_reference(http, monkeypatch):
    from api.services import sraf_chat_deep_dispatch as dispatch
    from api.services.report_job_store import ReportJobStore
    import sqlite3

    client, app, identity, events, auth = http
    db = app.state.report_job_store.db_path
    store = ReportJobStore(db, initial_archive_total_bytes=1024 * 1024)
    app.state.report_job_store = store
    app.state._ordinary_retention_pilot = True
    original = chat.execute_agent_turn
    disk = {}
    calls = [0]
    def execute(**kw):
        turn = original(**kw)
        calls[0] += 1
        tid = "%032x" % calls[0]
        out = dict(turn.output, session_id=turn.session_id, turn_id=tid,
                   request_id=tid, answer="a" * 600000)
        disk["structured_history"] = {turn.session_id: {tid: out.copy()}}
        return replace(turn, turn_id=tid, request_id=tid, output=out)
    monkeypatch.setattr(chat, "execute_agent_turn", execute)
    monkeypatch.setattr(dispatch.API_STORE, "read_raw", lambda: disk)
    base_url = app.state.deep_chat_auto_base_url
    app.state.deep_chat_auto_base_url = None
    assert "一般版正文" in message(post(client, key="capacity-first"))["content"]
    binding = active_account_binding("owner")
    page, _ = store.list_ordinary_initial(owner_id="owner", owner_binding=binding)
    assert len(page) == 1
    rid = page[0]["report_id"]
    # Same SQLite archive cap applies to paired snapshots via normal admission.
    app.state.deep_chat_auto_base_url = base_url
    paired = message(post(client, key="capacity-paired", chat_id="capacity-other"))
    jid = paired["context"]["deep_report"]["job_id"]
    assert store.get_initial_report_retention(job_id=jid, owner_id="owner",
                                             owner_binding=binding) == "reference_only"
    # Lowering the setting below current usage does not evict or deny reads.
    lower = ReportJobStore(db, initial_archive_total_bytes=1)
    app.state.report_job_store = lower
    app.state.deep_chat_auto_base_url = None
    assert "一般版正文" in message(post(client, key="capacity-lower"))["content"]
    assert lower.read_ordinary_initial(report_id=rid, owner_id="owner",
                                       owner_binding=binding)["answer"] == "a" * 600000
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT COUNT(*) FROM sraf_ordinary_initial_archive").fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM sraf_chat_initial_report_archive").fetchone()[0] == 0
