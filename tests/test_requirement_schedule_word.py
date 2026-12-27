"""Schedule Word access uses real auth and Report Job storage with a control-store fixture."""
from hashlib import sha256
from io import BytesIO
from secrets import token_urlsafe

from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from api.routers import editor_auth, report_jobs
from api.routers.editor import router as editor_router
from api.security.scopes import REPORT_JOB_DOWNLOAD
import api.services.auth_store as auth_store_module
from api.services.report_job_service import create_job
from api.services.report_job_store import ReportJobStore
from config.deployment_bootstrap import KEY_NAME
from requirement_scheduler.execution import submission_id
from requirement_scheduler.service import ScheduleService
from requirement_scheduler.store import ScheduleStore
from sra_api.routers.requirement_schedules import router
from tests.security_test_utils import bearer


ITEMS = "/v1/requirement-schedules/nightly/runs/batch/items"
WORD = ITEMS + "/item/word"


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.delenv("REQUIREMENT_HANDOFF_LOGICAL_PRINCIPAL", raising=False)
    monkeypatch.setenv("SRA_AUTH_USERS_FILE", str(tmp_path / "users.json"))
    monkeypatch.setenv("SRA_BOOTSTRAP_SUPERUSERS_FILE", str(tmp_path / "empty.json"))
    monkeypatch.setenv("SRA_AUTH_SECRET", token_urlsafe(48))
    monkeypatch.setenv("SRA_EDITOR_AUDIT_LOG", str(tmp_path / "events.jsonl"))
    auth = auth_store_module.AuthStore()
    monkeypatch.setattr(auth_store_module, "AUTH_STORE", auth)
    app = FastAPI()
    app.include_router(editor_auth.router)
    app.include_router(report_jobs.router)
    app.include_router(router)
    store = ReportJobStore(tmp_path / "jobs.sqlite3")
    store.initialize()
    app.state.report_job_store = store
    app.state.report_jobs_reports_root = tmp_path
    app.state.requirement_scheduler_enabled = True
    document = Document()
    document.add_paragraph("Historical scheduled fixture")
    stream = BytesIO()
    document.save(stream)
    data = stream.getvalue()
    sid = submission_id("item")

    def make_job(*, owner_kind="service", owner_id=KEY_NAME):
        job, _ = create_job(
            store, prompt="fixture", filename="scheduled.docx", session_id="requirement-handoff:" + sid,
            model="fixture", options={}, metadata={"submission_id": sid, "workflow_id": "report_v1"},
            idempotency_key=sid, owner_kind=owner_kind, owner_id=owner_id,
        )
        assert store.claim_next().job_id == job.job_id
        path = tmp_path / f"{job.job_id}.docx"
        path.write_bytes(data)
        store.complete(job.job_id, "fixture-turn", path.name)
        return job.job_id, path

    job_id, file = make_job()
    private_id, _ = make_job(owner_kind="user", owner_id="private-owner")
    row = dict(schedule_id="nightly", batch_run_id="batch", run_item_id="item",
               selection_status="selected", execution_state="completed", remote_job_state="completed",
               remote_job_id=job_id, artifact_reconciled_at="2026-12-21",
               artifact_relative_path="item/scheduled.docx", artifact_sha256=sha256(data).hexdigest(),
               submission_id=sid, workflow_id="report_v1", legacy_session_id="requirement-handoff:" + sid)

    class History:
        def get_batch_run(self, *, schedule_id, batch_run_id, include_items):
            assert not include_items
            if (schedule_id, batch_run_id) != ("nightly", "batch"):
                raise KeyError("batch_run_not_found")
            # Stopping the schedule leaves historical downloads available.
            return {**row, "enabled": False}

        def list_batch_run_items(self, *, schedule_id, batch_run_id, limit, offset=0, run_item_id=None):
            if (schedule_id, batch_run_id) != ("nightly", "batch") or run_item_id not in (None, "item"):
                return []
            return [dict(row)]

    app.state.requirement_schedule_service = ScheduleService(History())
    client = TestClient(app)

    def login(role):
        password = token_urlsafe(24)
        username = "fixture_" + role
        auth.register(username, password)
        auth.approve_user(username, role, approved_by="fixture")
        response = client.post("/v1/auth/login", json={"username": username, "password": password})
        assert response.status_code == 200
        return {"Authorization": "Bearer " + response.json()["access_token"]}

    return app, client, login, row, file, data, private_id


@pytest.mark.parametrize("role", ["data_reader", "data_editor", "db_operator", "superuser"])
def test_schedule_reader_downloads_disabled_schedule_history(site, role):
    _, client, login, row, _, data, _ = site
    headers = login(role)
    listing = client.get(ITEMS, headers=headers).json()["items"][0]
    assert listing["word_status"] == "word_available"
    assert "remote_job_id" not in listing and "artifact_relative_path" not in listing
    response = client.get(WORD, headers=headers)
    assert response.status_code == 200 and response.content == data
    assert response.headers["cache-control"] == "no-store"
    assert "scheduled.docx" in response.headers["content-disposition"]
    if role == "data_reader":
        assert client.get(f"/v1/report/jobs/{row['remote_job_id']}/word", headers=headers).status_code == 404
        assert client.post("/v1/requirement-schedules", headers=headers,
                           json={"name": "denied", "requirement_set_id": "set"}).status_code == 403


def test_scope_and_private_job_are_not_shareable(site, monkeypatch, tmp_path):
    _, client, login, row, _, _, private_id = site
    assert client.get(WORD).status_code == 401
    assert client.get(WORD, headers=bearer(monkeypatch, tmp_path, [REPORT_JOB_DOWNLOAD])).status_code == 401
    headers = login("data_reader")
    for old, new in (("nightly", "other"), ("batch", "another"), ("item/word", "other/word")):
        assert client.get(WORD.replace(old, new), headers=headers).status_code == 404
    assert client.get(f"/v1/report/jobs/{private_id}/word", headers=headers).status_code == 404
    row["remote_job_id"] = private_id
    assert client.get(WORD, headers=headers).json()["detail"]["code"] == "word_artifact_invalid"
    assert client.get(ITEMS, headers=headers).json()["items"][0]["word_status"] == "word_artifact_invalid"


def test_download_reauthorizes_after_logout(site):
    _, client, login, _, _, _, _ = site
    headers = login("data_reader")
    assert client.get(ITEMS, headers=headers).json()["items"][0]["word_status"] == "word_available"
    assert client.post("/v1/auth/logout", headers=headers).status_code == 200
    assert client.get(WORD, headers=headers).status_code == 401


@pytest.mark.parametrize("change,code", [
    ({"execution_state": "running"}, "word_not_produced"),
    ({"selection_status": "skipped"}, "word_not_produced"),
    ({"legacy_session_id": "other"}, "word_artifact_invalid"),
    ({"artifact_relative_path": "../scheduled.docx"}, "word_artifact_invalid"),
    ({"artifact_sha256": "0" * 64}, "word_artifact_invalid"),
])
def test_download_rechecks_persisted_completion_and_artifact(site, change, code):
    _, client, login, row, _, _, _ = site
    headers = login("data_reader")
    assert client.get(ITEMS, headers=headers).json()["items"][0]["word_status"] == "word_available"
    row.update(change)
    response = client.get(WORD, headers=headers)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == code


@pytest.mark.parametrize("file_state,code", [
    ("missing", "word_artifact_missing"), ("symlink", "word_artifact_invalid"),
    ("malformed", "word_artifact_invalid"),
])
def test_missing_replaced_and_invalid_file(site, tmp_path, file_state, code):
    _, client, login, row, file, data, _ = site
    headers = login("data_reader")
    file.unlink()
    if file_state == "symlink":
        replacement = tmp_path / "replacement.docx"
        replacement.write_bytes(data)
        file.symlink_to(replacement)
    elif file_state == "malformed":
        bad = b"not a Word package"
        file.write_bytes(bad)
        row["artifact_sha256"] = sha256(bad).hexdigest()
    response = client.get(WORD, headers=headers)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == code
    if file_state != "malformed":
        assert client.get(ITEMS, headers=headers).json()["items"][0]["word_status"] == code


def test_exact_item_query_binds_all_three_identifiers(monkeypatch):
    store = ScheduleStore(None, "control")
    def query(sql, *params):
        assert "r.schedule_id=? AND r.batch_run_id=? AND i.run_item_id=?" in sql
        assert "h.run_item_id=i.run_item_id" in sql
        assert params == ("nightly", "batch", "item", 0, 1)
        return []
    monkeypatch.setattr(store, "_query", query)
    assert store.list_batch_run_items(schedule_id="nightly", batch_run_id="batch", run_item_id="item", limit=1) == []


@pytest.mark.parametrize("setting,trusted", [(None, False), ("1", False), ("true", True)])
def test_lan_policy_comes_from_deployment_not_request(monkeypatch, setting, trusted):
    if setting is None:
        monkeypatch.delenv("SRAF_TRUSTED_LAN_HTTP", raising=False)
    else:
        monkeypatch.setenv("SRAF_TRUSTED_LAN_HTTP", setting)
    app = FastAPI()
    app.include_router(editor_router)
    response = TestClient(app).get("/static/sraf_web_session.js", headers={
        "Host": "192.168.1.1", "X-Forwarded-Proto": "http", "X-Forwarded-For": "192.168.1.2",
    })
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert ("/* deployment policy */ true" in response.text) is trusted
