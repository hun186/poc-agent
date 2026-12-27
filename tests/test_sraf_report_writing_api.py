"""Real bearer users, isolated JSON Profiles and SQLite Word Jobs."""
from datetime import datetime, timezone
from io import BytesIO

from docx import Document
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from api.routers import chat, editor_auth, export, report_jobs, report_writing
from api.security.principal import _bound_profile_generation
from api.services import auth_store, report_job_worker
from api.services.report_job_store import ReportJobStore, WRITING_JOB_OPTION
from api.services.turn_execution import AgentTurnResult
from tests.security_test_utils import bearer


PROFILE = "/v1/report/writing-profile"
JOBS = "/v1/report/jobs"
MESSAGES = {"messages": [{"role": "user", "content": "請整理固定演練證據"}]}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("SRA_AUTH_USERS_FILE", str(tmp_path / "users.json"))
    monkeypatch.setenv("SRA_BOOTSTRAP_SUPERUSERS_FILE", str(tmp_path / "missing-bootstrap.json"))
    monkeypatch.setenv("SRA_AUTH_SECRET", "report-writing-fixture-" + "z" * 48)
    monkeypatch.setenv("SRA_EDITOR_AUDIT_LOG", str(tmp_path / "editor-audit.jsonl"))
    monkeypatch.setenv("SRA_LOGIN_AUDIT_FILE", str(tmp_path / "logins.json"))
    store = auth_store.AuthStore()
    monkeypatch.setattr(auth_store, "AUTH_STORE", store)
    app = FastAPI()
    for router in (editor_auth, report_jobs, report_writing, export, chat):
        app.include_router(router.router)
    app.state.report_job_store = ReportJobStore(tmp_path / "jobs.sqlite3")
    app.state.report_job_store.initialize()
    app.state.report_jobs_reports_root = tmp_path / "reports"

    async def create_user(name):
        password = "ReportFixturePassword!2026"
        store.register(name, password)
        store.approve_user(name, "data_reader", approved_by="fixture")
        login = await client.post("/v1/auth/login", json={"username": name, "password": password})
        assert login.status_code == 200
        return {"Authorization": "Bearer " + login.json()["access_token"]}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://fixture.test") as client:
        yield client, app, store, create_user


@pytest.mark.anyio
async def test_account_profiles_are_isolated_and_recreated_account_starts_at_defaults(runtime, monkeypatch, tmp_path):
    client, _, auth, create_user = runtime
    one = await create_user("writer")
    other = await create_user("reader")
    assert (await client.get(PROFILE)).status_code == 401
    service = bearer(monkeypatch, tmp_path, ["model:invoke"])
    assert (await client.get(PROFILE, headers=service)).status_code == 403
    empty = await client.get(PROFILE, headers=one)
    assert empty.headers["cache-control"] == "no-store"
    assert empty.json()["profile"] == {}
    assert empty.json()["effective"] == empty.json()["defaults"]
    assert empty.json()["defaults"]["detail"] == "standard"
    assert (await client.put(PROFILE, headers=one, json={"detail": "invented"})).status_code == 422
    assert (await client.put(PROFILE, headers=one, json={"owner": "reader"})).status_code == 422
    assert (await client.put(PROFILE, headers=one, json={"instructions": "x" * 2001})).status_code == 422
    value = {"detail": "complete", "instructions": "僅給主管"}
    assert (await client.put(PROFILE, headers=one, json=value)).json()["profile"] == value
    assert (await client.get(PROFILE, headers=other)).json()["profile"] == {}
    assert (await client.delete(PROFILE, headers=one)).json()["effective"]["detail"] == "standard"
    assert (await client.get(PROFILE, headers=one)).json()["profile"] == {}
    assert (await client.put(PROFILE, headers=one, json=value)).status_code == 200
    stale = one
    auth.delete_user("writer")
    one = await create_user("writer")
    assert (await client.get(PROFILE, headers=one)).json()["profile"] == {}
    assert (await client.put(PROFILE, headers=one, json={"detail": "concise"})).status_code == 200
    assert (await client.get(PROFILE, headers=stale)).status_code in (401, 403)
    assert (await client.put(PROFILE, headers=stale, json=value)).status_code in (401, 403)
    assert (await client.get(PROFILE, headers=one)).json()["profile"] == {"detail": "concise"}


@pytest.mark.anyio
async def test_ordinary_jobs_freeze_preferences_and_replay_after_profile_update(runtime, monkeypatch):
    client, app, auth, create_user = runtime
    user = await create_user("writer")
    other = await create_user("reader")
    assert (await client.put(PROFILE, headers=user, json={
        "detail": "complete", "structure": "timeline", "instructions": "原先給主管",
    })).status_code == 200
    headers = {**user, "Idempotency-Key": "writing-job-fixture"}
    draft = {"prompt": "產生報告", "report_preferences": {"detail": "concise", "instructions": ""}}
    first = await client.post(JOBS, headers=headers, json=draft)
    assert first.status_code == 202
    job_id = first.json()["job_id"]
    assert (await client.put(PROFILE, headers=user, json={"detail": "detailed"})).status_code == 200
    assert (await client.post(JOBS, headers=headers, json=draft)).json()["job_id"] == job_id
    [profile] = auth.path.with_name(auth.path.name + ".report-writing").glob("*.json")
    profile.write_text("{invalid", encoding="utf-8")
    assert (await client.get(PROFILE, headers=user)).status_code == 503
    replay = await client.post(JOBS, headers=headers, json=draft)
    assert replay.status_code == 202 and replay.json()["job_id"] == job_id
    unaccepted = await client.post(JOBS, headers={**user, "Idempotency-Key": "new-report"}, json=draft)
    assert unaccepted.status_code == 503
    assert len((await client.get(JOBS, headers=user)).json()["items"]) == 1
    assert (await client.post(JOBS, headers=headers, json={**draft, "report_preferences": {
        "detail": "standard"}})).status_code == 409
    assert (await client.post(JOBS, headers=user, json={
        "prompt": "fixture", "options": {WRITING_JOB_OPTION: {"detail": "complete"}}
    })).status_code == 422
    assert (await client.get(JOBS + "/" + job_id, headers=user)).json()["options"] == {}
    assert (await client.get(JOBS + "/" + job_id, headers=other)).status_code == 404
    seen = []

    def execute(**kwargs):
        seen.append(kwargs["report_writing"].model_dump())
        return AgentTurnResult("fixture", "turn", "turn", "fixture",
                               {"answer": "受控 Word 測試報告"}, {})

    monkeypatch.setattr(report_job_worker, "execute_agent_turn", execute)
    store = app.state.report_job_store
    worker = report_job_worker.ReportJobWorker(store, app.state.report_jobs_reports_root)
    worker.execute(store.claim_next())
    assert seen == [{"detail": "concise", "structure": "timeline",
                     "presentation": "mixed", "instructions": ""}]
    downloaded = await client.get(JOBS + "/" + job_id + "/word", headers=user)
    assert downloaded.status_code == 200
    assert any("受控 Word 測試報告" in p.text for p in Document(BytesIO(downloaded.content)).paragraphs)
    assert (await client.delete(PROFILE, headers=user)).status_code == 200
    response = await client.post(JOBS, headers=user, json={
        "prompt": "保留明確選擇", "report_preferences": {"detail": "standard"},
    })
    assert response.status_code == 202
    job = store.get(response.json()["job_id"])
    assert job.options[WRITING_JOB_OPTION]["detail"] == "standard"


@pytest.mark.anyio
async def test_synchronous_word_and_ordinary_chat_preferences(runtime, monkeypatch):
    client, app, _, create_user = runtime
    user = await create_user("writer")
    assert (await client.put(PROFILE, headers=user, json={
        "detail": "detailed", "structure": "topics"})).status_code == 200
    seen = []

    def execute(**kwargs):
        seen.append(kwargs.get("report_writing"))
        return AgentTurnResult("fixture", "turn", "turn", "fixture",
                               {"answer": "受控報告", "mode": "SRA_REPORT"}, {})

    monkeypatch.setattr(export, "execute_agent_turn", execute)
    monkeypatch.setattr(chat, "execute_agent_turn", execute)
    monkeypatch.setattr(chat, "save_trace", lambda *_: None)
    monkeypatch.setattr(chat, "save_session_and_memory", lambda **_: None)
    monkeypatch.setattr(chat.API_STORE, "save_all_throttled", lambda **_: None)
    word = await client.post("/v1/report/word", headers=user, json=MESSAGES)
    assert word.status_code == 200
    assert seen[-1].detail == "detailed" and seen[-1].structure == "topics"
    url = "/v1/chat/completions"
    ordinary = await client.post(url, headers=user, json=MESSAGES)
    assert ordinary.status_code == 200 and seen[-1] is None
    scoped = {**user, "x-sraf-openwebui-chat-id": "own-chat"}
    assert (await client.post(url, headers=scoped, json=MESSAGES)).status_code == 200
    assert seen[-1].detail == "detailed"
    assert (await client.post(url, headers=scoped, json={
        **MESSAGES, "report_preferences": {"detail": "concise"}
    })).status_code == 200
    assert seen[-1].detail == "concise" and seen[-1].structure == "topics"
    monkeypatch.setattr(chat, "prepare_auto_chat", lambda *a, **kw: object())
    previous = len(seen)
    assert (await client.post(url, headers=scoped, json={
        **MESSAGES, "report_preferences": {"detail": "concise"}
    })).status_code == 422
    assert len(seen) == previous


def test_legacy_bearer_profile_binding_uses_unambiguous_issue_time():
    created = datetime.fromtimestamp(1_700_000_000.1, tz=timezone.utc).isoformat()
    user = {"created_at": created}
    assert _bound_profile_generation({"iat": 1_700_000_001}, user) == created
    assert _bound_profile_generation({"iat": 1_700_000_000}, user) is None
    assert _bound_profile_generation({"iat": 1_700_000_001, "profile_generation": "old"}, user) is None
