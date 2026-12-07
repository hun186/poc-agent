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
    identity["principal"] = replace(owner, subject="other")
    assert client.get(url).status_code == 404
    assert client.get(probe).status_code == 404
    identity["principal"] = owner
    with sqlite3.connect(store.db_path) as con:
        con.execute("UPDATE sraf_chat_initial_report_archive SET snapshot_json=? WHERE job_id=?",
                    (b'{"mode":"SRA_REPORT"}', job_id))
    assert store.get_initial_report_snapshot(job_id=job_id, owner_id="owner",
                                             owner_binding=binding) is None
    assert client.get(url).status_code == 404
    assert client.get(probe).json() == {"available": False}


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
