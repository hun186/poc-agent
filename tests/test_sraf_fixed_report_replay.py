"""Actual owned job/Word replay with a fake ES result and synthetic Ollama wire."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import sqlite3
from types import SimpleNamespace
from time import perf_counter

from docx import Document
import pytest

from agent import report_agent
from agent.report_replay import (
    candidate_tool_capture, capture_report_input, observe_candidate_search, observe_candidate_selection,
)
from agent.tools_es import search_news
from agent.tools_es.common import bind_requirement_acceptance
from agent.report_candidate_replay import CandidateModelBudget, CandidateModelCapacityError
from agent.llm_utils import ollama_client
from api.services import report_job_worker
from api.services.report_job_service import DEFAULT_REPORT_MODEL, create_job
from api.services.report_job_store import ReportJobStore
from tests.test_sraf_report_writing import _events
from tests.test_sraf_report_writing_api import anyio_backend, runtime
from tests.test_sraf_topic_shadow import GROUPS, _hit

JOBS = "/v1/report/jobs"


@pytest.fixture
def reports(monkeypatch, runtime):
    client, app, auth, create_user = runtime
    mock = SimpleNamespace(rows=[], calls=[], retrievals=0, candidate_rows=None,
                           notes={}, budget=CandidateModelBudget(262144, 4096, 1024),
                           metadata_calls=[])
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "500")
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "off")
    monkeypatch.setattr(ollama_client, "_default_client", ollama_client.LLMClient(
        base_url="http://127.0.0.1:9", model="fixture"))
    monkeypatch.setattr(report_agent, "REPORT_MODEL_ID", "fixture-report")
    monkeypatch.setattr(report_agent, "REPORT_LLM_TIMEOUT", 10)

    def wire(_, url, *, json, timeout, direct=False):
        assert url == "http://127.0.0.1:9/api/chat" and timeout == 10
        assert direct is bool(json["options"])
        mock.calls.append(deepcopy(json))
        return {
            "done": True, "done_reason": "length" if len(mock.calls) > 1 else "stop",
            "prompt_eval_count": 1200, "eval_count": 64,
            "message": {"content": "| 主題 | 引用 |\n|---|---|\n| 演練 | 來源1 |"},
        }

    def synthesize(*, payload, report_writing=None, **kwargs):
        mock.retrievals += 1
        prompt = payload.messages[0].content
        dates = {"date_from": "2026-01-01", "date_to": "2026-12-31"}
        tool_rows = mock.rows if mock.candidate_rows is None else mock.candidate_rows
        observe_candidate_search(candidate_tool_capture(), {
            "evidence_snippets": tool_rows, "query_meta": {**dates, **mock.notes},
            "hits": [{"protected_raw_field": "must not persist"}],
        })
        output = report_agent._generate_report_from_payload(
            {"question": prompt, "evidence_snippets": deepcopy(mock.rows),
             "time_range": dates},
            prompt, "固定演練檢索詞", {}, perf_counter(), report_writing=report_writing,
        )
        return SimpleNamespace(output=output, turn_id="fixture-turn")

    def budget(endpoint, model):
        mock.metadata_calls.append((endpoint, model))
        if mock.budget is None:
            raise CandidateModelCapacityError("candidate_model_capacity_unknown")
        return mock.budget

    monkeypatch.setattr(report_job_worker, "discover_candidate_model_budget", budget)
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


@pytest.mark.anyio
async def test_same_candidates_limit_is_owned_isolated_and_tracks_real_wire(runtime, reports, monkeypatch):
    client, _app, _auth, create_user = runtime
    owner, other = await create_user("owner"), await create_user("other")
    mock, store, worker = reports
    mock.rows = deepcopy(_events()) + [deepcopy(_events()[-1])]
    # An extra ES field is outside the stored candidate projection.
    mock.rows[0]["unrelated_raw_es_field"] = "exclude-me"
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "120")
    created = await client.post(JOBS, headers=owner, json={"prompt": "2026年各主題演練"})
    root_id = created.json()["job_id"]
    root = f"{JOBS}/{root_id}"
    worker.execute(store.claim_next())
    original_doc = (await client.get(root + "/word", headers=owner)).content
    with sqlite3.connect(store.db_path) as con:
        raw = con.execute("SELECT input_json FROM sraf_report_job_inputs").fetchone()[0]
    frozen = json.loads(raw)
    assert frozen["candidate"]["status"] == "available"
    assert len(frozen["candidate"]["rows"]) == 501
    assert b"exclude-me" not in raw and b"protected_raw_field" not in raw
    assert len(json.loads(frozen["wire"]["user"])["ev"]) == 120
    details = (await client.get(root + "/regeneration", headers=owner)).json()
    assert details["candidate_comparison"] == {"status": "available", "max_evidence_limit": 500}
    assert details["original"]["candidate_evidence"] == 501
    assert details["original"]["input_evidence"] == 120

    versions = []
    for cap in (120, 300, 500):
        body = {"mode": "same_candidates", "evidence_limit": cap,
                "report_preferences": {"detail": "complete"}}
        headers = {**owner, "Idempotency-Key": f"candidate-{cap}"}
        assert (await client.post(root + "/regeneration", headers={
            **other, "Idempotency-Key": f"candidate-{cap}"}, json=body)).status_code == 404
        response = await client.post(root + "/regeneration", headers=headers, json=body)
        assert response.status_code == 202, response.text
        versions.append(response.json()["job_id"])
        assert (await client.post(root + "/regeneration", headers=headers, json=body)).json() == response.json()
        assert (await client.post(root + "/regeneration", headers=headers,
                                  json={**body, "evidence_limit": cap - 1})).status_code == 409

    for cap, job_id in zip((120, 300, 500), versions):
        worker.execute(store.claim_next())
        wire = mock.calls[-1]
        model_input = json.loads(wire["messages"][1]["content"])
        comparison = (await client.get(f"{JOBS}/{job_id}/regeneration", headers=owner)).json()
        selected = comparison["selected"]
        assert selected["evidence_limit"] == selected["selected_evidence"] == selected["input_evidence"] == cap
        assert selected["appendix_evidence"] == len(model_input["ev"]) == cap
        assert selected["input_sources"] == cap and selected["candidate_sources"] == 500
        assert selected["requested_output_tokens"] == 4096
        assert selected["selection_omissions"]["count_omitted"] == 501 - cap
        assert model_input["t"] == ["2026-01-01", "2026-12-31"]
        assert model_input["agg"] == json.loads(frozen["wire"]["user"])["agg"]
        assert wire["options"] == {"num_ctx": 262144, "num_predict": 4096}
        assert {row["ref_no"] for row in model_input["ev"]} == set(range(1, cap + 1))
        doc = await client.get(f"{JOBS}/{job_id}/word", headers=owner)
        assert doc.status_code == 200
        assert sum(p.style.name == "List Number" for p in Document(BytesIO(doc.content)).paragraphs) == cap
        with sqlite3.connect(store.db_path) as con:
            child = json.loads(con.execute("SELECT input_json FROM sraf_report_job_inputs WHERE job_id=?",
                                           (job_id,)).fetchone()[0])
        assert "candidate" not in child
        assert child["wire"]["user"] == wire["messages"][1]["content"]
        assert len(child["result"]["refno_uuid_map"]) == cap
        assert comparison["root_job_id"] == root_id

    assert len(mock.calls) == 4 and mock.retrievals == 1 and len(mock.metadata_calls) == 3
    assert report_agent.report_evidence_limit("REPORT_MAX_EVIDENCE_SNIPS") == 120
    assert (await client.get(root + "/word", headers=owner)).content == original_doc
    newest = f"{JOBS}/{versions[-1]}/regeneration"
    response = await client.post(newest, headers={**owner, "Idempotency-Key": "fixed"},
                                 json={"report_preferences": {"detail": "concise"}})
    assert response.status_code == 202
    worker.execute(store.claim_next())
    assert json.loads(mock.calls[-1]["messages"][1]["content"])["ev"] == json.loads(frozen["wire"]["user"])["ev"]


@pytest.mark.anyio
async def test_candidate_omissions_and_unknown_capacity(runtime, reports, monkeypatch):
    client, _app, _auth, create_user = runtime
    owner = await create_user("owner")
    mock, store, worker = reports
    mock.rows = [_events()[0]] * 3 + _events()[1:300]
    monkeypatch.setenv("REPORT_EV_NOTE_TOTAL_BUDGET", "1600")
    created = await client.post(JOBS, headers=owner, json={"prompt": "演練"})
    root = JOBS + "/" + created.json()["job_id"]
    worker.execute(store.claim_next())

    async def run(key):
        response = await client.post(root + "/regeneration", headers={**owner, "Idempotency-Key": key},
                                     json={"mode": "same_candidates", "evidence_limit": 400})
        assert response.status_code == 202, response.text
        worker.execute(store.claim_next())
        return JOBS + "/" + response.json()["job_id"]

    system_size = len(report_agent.REPORT_SYSTEM_PROMPT.encode())
    mock.budget = CandidateModelBudget(system_size + 1024 + 4096 + 1800, 4096, 1024)
    version = await run("partial")
    selected = (await client.get(version + "/regeneration", headers=owner)).json()["selected"]
    sent = json.loads(mock.calls[-1]["messages"][1]["content"])["ev"]
    omissions = selected["selection_omissions"]
    assert omissions["duplicate_omitted"] == 2
    assert omissions["note_budget_omitted"] > 0 and omissions["context_omitted"] > 0
    assert (selected["input_evidence"] + sum(omissions[key] for key in (
        "count_omitted", "duplicate_omitted", "note_budget_omitted", "content_omitted", "context_omitted"
    ))) == len(mock.rows)
    assert len(sent) == selected["input_evidence"] and mock.retrievals == 1
    assert len({row["ref_no"] for row in sent}) == len(sent)
    mock.budget = CandidateModelBudget(system_size + 1024 + 4096 + 1, 4096, 1024)
    failed = await run("no-room")
    status = (await client.get(failed, headers=owner)).json()
    assert status["status"] == "failed" and status["failure_category"] == "report_capacity"
    assert len(mock.calls) == 2 and mock.retrievals == 1
    mock.budget = None
    unknown = await run("unknown")
    status = (await client.get(unknown, headers=owner)).json()
    assert status["status"] == "failed" and status["failure_category"] == "report_capacity_unverified"
    assert len(mock.calls) == 2 and mock.retrievals == 1


@pytest.mark.anyio
@pytest.mark.parametrize("case, expected", [
    ("legacy", "missing"),
    ("outside", "unverified_scope"),
    ("incomplete", "incomplete_search"),
    ("too_large", "snapshot_limit"),
    ("review", "unsupported_selection"),
])
async def test_candidate_snapshot_unavailable_keeps_fixed_mode(runtime, reports, monkeypatch, case, expected):
    client, _app, _auth, create_user = runtime
    owner = await create_user("owner")
    mock, store, worker = reports
    mock.rows = _events()[:2]
    if case == "outside":
        mock.candidate_rows = deepcopy(mock.rows)
        mock.rows += [{"uuid": "outside", "text": "out of scope", "date_iso": "2025-01-15"}]
    if case == "incomplete":
        mock.notes["result_incomplete"] = True
    if case == "too_large":
        mock.rows[0]["text"] = "x" * (2 * 1024 * 1024 + 1)
        monkeypatch.setenv("REPORT_EV_NOTE_CHAR_LIMIT", "1000")
    if case == "review":
        # An unsupported selection regime may still produce a fixed-input record.
        monkeypatch.setenv("REPORT_EV_FIELD_SELECTOR_MODE", "other")
    response = await client.post(JOBS, headers=owner, json={"prompt": "演練"})
    root_id = response.json()["job_id"]
    worker.execute(store.claim_next())
    if case == "legacy":
        with sqlite3.connect(store.db_path) as con:
            raw = json.loads(con.execute("SELECT input_json FROM sraf_report_job_inputs").fetchone()[0])
            raw.pop("candidate")
            encoded = json.dumps(raw, ensure_ascii=False).encode()
            con.execute("UPDATE sraf_report_job_inputs SET input_json=?,input_digest=?",
                        (encoded, sha256(encoded).hexdigest()))
    route = f"{JOBS}/{root_id}/regeneration"
    details = (await client.get(route, headers=owner)).json()
    assert details["status"] == "available" and details["candidate_comparison"]["status"] == expected
    headers = {**owner, "Idempotency-Key": "candidate"}
    for invalid in (0, 501, "300", True, None):
        assert (await client.post(route, headers=headers,
                                  json={"mode":"same_candidates","evidence_limit":invalid})).status_code == 422
    response = await client.post(route, headers=headers, json={"mode": "same_candidates", "evidence_limit": 300})
    assert response.status_code == 409 and response.json()["detail"] == "report_candidate_snapshot_unavailable"
    assert not mock.metadata_calls and len(mock.calls) == 1
    assert (await client.post(route, headers=headers, json={})).status_code == 202
    worker.execute(store.claim_next())
    assert len(mock.calls) == 2 and mock.retrievals == 1


def test_candidate_capture_observes_real_tool_thread_and_respects_event_window(monkeypatch):
    hit = _hit()
    terms = ["加薩", "停火", "人道援助"]
    monkeypatch.setattr(search_news, "resolve_index", lambda _: "news_test")
    monkeypatch.setattr(search_news, "compute_effective_terms",
                        lambda _: (terms, {}, False, [], terms, GROUPS))
    monkeypatch.setattr(search_news, "_safe_es_search", lambda *_a, **_kw: {
        "hits": {"hits": [hit], "total": {"value": 1, "relation": "eq"}},
    })
    dates = {"date_from": "2023-08-24", "date_to": "2023-08-24"}
    with capture_report_input(collect_candidates=True) as capture, ThreadPoolExecutor(1) as executor:
        tool = bind_requirement_acceptance(search_news.ESSearchNews())
        result = executor.submit(tool.forward, query="加薩 停火 人道援助", **dates).result(timeout=5)
        observe_candidate_selection({
            "evidence_snippets": result["evidence_snippets"], "time_range": dates,
        }, incomplete=False, settings={"source_diverse": False, "text_limits": [0, 0, 0]})
        candidate = capture.candidate
    assert candidate["status"] == "available"
    assert all(row["date_iso"] == "2023-08-24" for row in candidate["rows"])
    assert all(row["matched_event_time_candidates"][0]["date_start"] == "2023-08-24"
               for row in candidate["rows"])
    assert "WRONG-DATE" not in json.dumps(candidate)
    assert "_source" not in json.dumps(candidate)
