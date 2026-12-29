"""Actual owned job/Word replay with a fake ES result and synthetic Ollama wire."""
from copy import deepcopy
from io import BytesIO
import json
import sqlite3
from types import SimpleNamespace
from time import perf_counter

from docx import Document
import pytest

from agent import report_agent
from agent.llm_utils import ollama_client
from api.services import report_job_worker
from api.services.report_job_service import DEFAULT_REPORT_MODEL, create_job
from api.services.report_job_store import ReportJobStore
from tests.test_sraf_report_writing import _events
from tests.test_sraf_report_writing_api import anyio_backend, runtime

JOBS = "/v1/report/jobs"


@pytest.fixture
def reports(monkeypatch, runtime):
    client, app, auth, create_user = runtime
    mock = SimpleNamespace(rows=[], calls=[], retrievals=0)
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "500")
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "off")
    monkeypatch.setattr(ollama_client, "_default_client", ollama_client.LLMClient(
        base_url="http://127.0.0.1:9", model="fixture"))
    monkeypatch.setattr(report_agent, "REPORT_MODEL_ID", "fixture-report")
    monkeypatch.setattr(report_agent, "REPORT_LLM_TIMEOUT", 10)

    def wire(_, url, *, json, timeout):
        assert url == "http://127.0.0.1:9/api/chat" and timeout == 10
        mock.calls.append(deepcopy(json))
        return {
            "done": True, "done_reason": "length" if len(mock.calls) > 1 else "stop",
            "prompt_eval_count": 1200, "eval_count": 64,
            "message": {"content": "| 主題 | 引用 |\n|---|---|\n| 演練 | 來源1 |"},
        }

    def synthesize(*, payload, report_writing=None, **kwargs):
        mock.retrievals += 1
        prompt = payload.messages[0].content
        output = report_agent._generate_report_from_payload(
            {"question": prompt, "evidence_snippets": deepcopy(mock.rows),
             "time_range": {"date_from": "2026-01-01", "date_to": "2026-12-31"}},
            prompt, "固定演練檢索詞", {}, perf_counter(), report_writing=report_writing,
        )
        return SimpleNamespace(output=output, turn_id="fixture-turn")

    monkeypatch.setattr(ollama_client, "observed_ollama_json", wire)
    monkeypatch.setattr(report_job_worker, "execute_agent_turn", synthesize)
    store = app.state.report_job_store
    worker = report_job_worker.ReportJobWorker(store, app.state.report_jobs_reports_root)
    return mock, store, worker


@pytest.mark.anyio
@pytest.mark.parametrize("count,duplicate,expected", [
    (120, False, 120), (300, False, 300), (500, False, 500), (500, True, 1), (2, False, 2),
])
async def test_regeneration_keeps_exact_wire_input_and_version_history(runtime, reports, count, duplicate, expected):
    client, _app, auth, create_user = runtime
    owner = await create_user("owner")
    other = await create_user("other")
    auth.approve_user("other", "superuser", approved_by="fixture")
    admin = await client.post("/v1/auth/login", json={"username": "other", "password":"ReportFixturePassword!2026"})
    assert admin.status_code == 200
    other = {"Authorization": "Bearer " + admin.json()["access_token"]}
    mock, store, worker = reports
    mock.rows = [_events()[0]] * count if duplicate else _events()[:count]
    created = await client.post(JOBS, headers=owner, json={"prompt":"完整原始問題", "filename":"原始報告.docx"})
    assert created.status_code == 202, created.text
    job_id = created.json()["job_id"]
    worker.execute(store.claim_next())
    root = f"{JOBS}/{job_id}"
    original = await client.get(root + "/word", headers=owner)
    assert original.status_code == 200
    details = await client.get(root + "/regeneration", headers=owner)
    assert details.status_code == 200 and details.json()["status"] == "available", details.text
    assert details.json()["original"]["input_evidence"] == expected
    assert "完整原始問題" not in details.text and "http://127" not in details.text
    assert (await client.get(root + "/regeneration", headers=other)).status_code == 404
    body = {"report_preferences":{"detail":"complete","structure":"timeline",
                                 "presentation":"tables","instructions":"用主管簡報口吻"}}
    headers = {**owner,"Idempotency-Key":"same-request"}
    version = await client.post(root + "/regeneration", headers=headers, json=body)
    assert version.status_code == 202, version.text
    child_id = version.json()["job_id"]
    assert child_id != job_id
    assert (await client.post(root + "/regeneration", headers=headers, json=body)).json()["job_id"] == child_id
    assert (await client.post(root + "/regeneration", headers=headers,
                              json={"report_preferences":{"detail":"concise"}})).status_code == 409
    assert (await client.post(root + "/regeneration", headers={**other,"Idempotency-Key":"no"}, json=body)).status_code == 404
    worker.execute(store.claim_next())
    assert mock.retrievals == 1 and len(mock.calls) == 2
    initial, revised = (json.loads(call["messages"][1]["content"]) for call in mock.calls)
    assert initial.pop("writing", None) != revised.pop("writing")
    assert initial == revised and len(initial["ev"]) == expected
    assert initial["q0"] == "完整原始問題" and initial["q"] == "固定演練檢索詞"
    child = f"{JOBS}/{child_id}"
    comparison = await client.get(child + "/regeneration", headers=owner)
    assert comparison.json()["selected"]["writing"] == body["report_preferences"]
    assert comparison.json()["root_job_id"] == job_id
    assert comparison.json()["selected"]["stop_reason"] == "length"
    assert comparison.json()["selected"]["truncated"] is True
    assert comparison.json()["original"]["stop_reason"] == "stop"
    assert comparison.json()["selected"]["output_tokens"] == 64
    assert comparison.json()["versions"][0]["job_id"] == child_id
    for route in ("", "/word", "/regeneration"):
        assert (await client.get(child + route, headers=other)).status_code == 404

    recreated = await client.get(child + "/word", headers=owner)
    assert recreated.status_code == 200 and recreated.content != original.content
    assert (await client.get(root + "/word", headers=owner)).content == original.content
    doc = Document(BytesIO(recreated.content))
    assert any("來源1" in cell.text for table in doc.tables for row in table.rows for cell in row.cells)
    with sqlite3.connect(store.db_path) as con:
        records = {row[0]:json.loads(row[1])["result"] for row in con.execute(
            "SELECT job_id,input_json FROM sraf_report_job_inputs")}
    assert records[child_id]["refno_uuid_map"] == records[job_id]["refno_uuid_map"]
    assert records[child_id]["citations"] == records[job_id]["citations"]


@pytest.mark.anyio
async def test_no_evidence_legacy_and_account_recreation_fail_closed(runtime, reports):
    client, _app, auth, create_user = runtime
    owner = await create_user("owner")
    mock, store, worker = reports

    async def complete(rows):
        mock.rows = rows
        reply = await client.post(JOBS, headers=owner, json={"prompt":"受控資料"})
        worker.execute(store.claim_next())
        return reply.json()["job_id"]

    empty = await complete([])
    assert not mock.calls
    assert (await client.get(f"{JOBS}/{empty}/regeneration", headers=owner)).json()["status"] == "snapshot_unavailable"
    assert (await client.post(f"{JOBS}/{empty}/regeneration", headers={**owner,"Idempotency-Key":"empty"},
                              json={})).status_code == 409
    root = await complete(_events()[:2])
    queued = await client.post(f"{JOBS}/{root}/regeneration", headers={**owner,"Idempotency-Key":"pending"},json={})
    assert queued.status_code == 202
    auth.delete_user("owner")
    owner = await create_user("owner")
    assert (await client.get(f"{JOBS}/{root}/regeneration", headers=owner)).json()["status"] == "snapshot_unavailable"
    child = queued.json()["job_id"]
    assert (await client.get(f"{JOBS}/{child}", headers=owner)).status_code == 404
    worker.execute(store.claim_next())
    assert store.get(child).status == "failed" and len(mock.calls) == 1


@pytest.mark.anyio
async def test_changed_generation_settings_keep_original_available(runtime, reports, monkeypatch):
    client, _app, _auth, create_user = runtime
    owner = await create_user("writer")
    mock, store, worker = reports
    mock.rows = _events()[:2]
    reply = await client.post(JOBS, headers=owner, json={"prompt":"資料摘要"})
    worker.execute(store.claim_next())
    root = f"{JOBS}/{reply.json()['job_id']}"
    existing_headers = {**owner, "Idempotency-Key": "already-admitted"}
    queued = await client.post(root + "/regeneration", headers=existing_headers, json={})
    assert queued.status_code == 202
    monkeypatch.setattr(report_agent, "REPORT_LLM_TIMEOUT", 20)
    comparison = await client.get(root + "/regeneration", headers=owner)
    assert comparison.json()["status"] == "generation_settings_changed"
    assert comparison.json()["original"]["timeout_seconds"] == 10
    refused = await client.post(root + "/regeneration", headers={**owner,"Idempotency-Key":"changed"}, json={})
    assert refused.status_code == 409 and refused.json()["detail"] == "report_generation_settings_changed"
    retried = await client.post(root + "/regeneration", headers=existing_headers, json={})
    assert retried.status_code == 202 and retried.json()["job_id"] == queued.json()["job_id"]
    assert (await client.get(root + "/word", headers=owner)).status_code == 200
    assert len(mock.calls) == 1 and store.claim_next().job_id == queued.json()["job_id"]
    assert store.claim_next() is None


@pytest.mark.anyio
async def test_reopen_existing_v2_database_with_legacy_word_and_fixed_replay(runtime, reports):
    client, app, _auth, create_user = runtime
    owner = await create_user("writer")
    mock, store, worker = reports
    mock.rows = _events()[:2]
    legacy, _ = create_job(
        store, prompt="原有報告", filename="history.docx", session_id=None,
        model=DEFAULT_REPORT_MODEL, options={}, metadata={}, idempotency_key="legacy",
        owner_kind="user", owner_id="writer",
    )
    worker.execute(store.claim_next())
    history = f"{JOBS}/{legacy.job_id}"
    original_word = await client.get(history + "/word", headers=owner)
    assert original_word.status_code == 200
    with sqlite3.connect(store.db_path) as con:
        assert con.execute("PRAGMA user_version").fetchone() == (2,)
        legacy_row = con.execute("SELECT * FROM report_jobs WHERE job_id=?", (legacy.job_id,)).fetchone()
        assert con.execute("SELECT 1 FROM sqlite_master WHERE name='sraf_report_job_inputs'").fetchone() is None

    root = (await client.post(JOBS, headers=owner, json={
        "prompt": "新報告", "report_preferences": {"instructions": "原版指令"},
    })).json()["job_id"]
    worker.execute(store.claim_next())
    selection = f"{JOBS}/{root}/regeneration"
    key = {**owner, "Idempotency-Key": "regenerate-after-reopen"}
    preferences = {"report_preferences": {"instructions": ""}}
    queued = await client.post(selection, headers=key, json=preferences)
    assert queued.status_code == 202

    reopened = ReportJobStore(store.db_path)
    reopened.initialize()
    app.state.report_job_store = reopened
    assert (await client.get(history + "/regeneration", headers=owner)).json()["status"] == "snapshot_unavailable"
    assert (await client.get(history + "/word", headers=owner)).content == original_word.content
    assert (await client.post(selection, headers=key, json=preferences)).json()["job_id"] == queued.json()["job_id"]
    report_job_worker.ReportJobWorker(reopened, app.state.report_jobs_reports_root).execute(reopened.claim_next())
    child = queued.json()["job_id"]
    compared = (await client.get(f"{JOBS}/{child}/regeneration", headers=owner)).json()
    assert compared["selected"]["input_evidence"] == 2
    assert compared["original"]["writing"]["instructions"] == "原版指令"
    assert compared["selected"]["writing"]["instructions"] == ""
    assert (await client.get(f"{JOBS}/{child}/word", headers=owner)).status_code == 200
    with sqlite3.connect(store.db_path) as con:
        assert con.execute("PRAGMA user_version").fetchone() == (2,)
        assert con.execute("SELECT * FROM report_jobs WHERE job_id=?", (legacy.job_id,)).fetchone() == legacy_row
        assert {row[0] for row in con.execute("SELECT job_id FROM sraf_report_job_inputs")} == {root, child}
