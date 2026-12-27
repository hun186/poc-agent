"""Authorized settings inspection and controlled report stages with no SQL or ES."""
import json
from time import perf_counter
from types import SimpleNamespace

from fastapi import FastAPI
import httpx
import pytest

from agent import report_agent
from api.routers import system_settings
from api.routers.editor_dependencies import current_user
from config.report_evidence import REPORT_EVIDENCE_DEFAULTS
from tests.test_sraf_report_writing import _events
from tests.test_sraf_report_evidence_trace import _stub_report


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def app():
    value = FastAPI()
    value.include_router(system_settings.router)
    return value


@pytest.mark.anyio
async def test_catalog_is_bounded_and_role_gated(app, monkeypatch, tmp_path):
    monkeypatch.setenv("SRA_EDITOR_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    for name in REPORT_EVIDENCE_DEFAULTS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "250")
    monkeypatch.setenv("REPORT_EV_TITLE_CHAR_LIMIT", "private-value-must-not-be-returned")
    for name in ("MODEL_BASE_URL", "MODEL_ID", "REQUIREMENT_CONTROL_DB_PASSWORD",
                 "SRAF_ARC_REVIEW_ENDPOINT", "ES_URL"):
        monkeypatch.setenv(name, "private-value-must-not-be-returned")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://fixture.test") as client:
        path = "/v1/system-settings"
        assert (await client.get(path)).status_code == 401
        app.dependency_overrides[current_user] = lambda: SimpleNamespace(username="reader", role="data_reader")
        assert (await client.get(path)).status_code == 403
        assert (await client.post(path + "/report-evidence/preview",
                                  json=REPORT_EVIDENCE_DEFAULTS)).status_code == 403
        app.dependency_overrides[current_user] = lambda: SimpleNamespace(username="ops", role="superuser")
        reply = await client.get(path)
        assert reply.status_code == 200
        assert reply.headers["cache-control"] == "no-store"
        assert "private-value" not in reply.text
        data = reply.json()
        rows = {row["name"]: row for row in data["settings"]}
        assert rows["REPORT_EV_TITLE_CHAR_LIMIT"]["value"] is None
        assert rows["REPORT_EV_TITLE_CHAR_LIMIT"]["state"] == "invalid"
        assert rows["REPORT_MAX_EVIDENCE_SNIPS"]["default"] == 120
        assert data["report_counts"] == {"ordinary":250, "restricted":120, "frontend":250}
        assert rows["REQUIREMENT_SCHEDULER_ENABLED"]["value"] == "停用"
        assert rows["REQUIREMENT_PIPELINE_ENABLED"]["value"] == "停用"
        assert "前往 SRAF 登入" in (await client.get("/system-settings")).text

        preview_path = path + "/report-evidence/preview"
        intended = {**REPORT_EVIDENCE_DEFAULTS, "REPORT_MAX_EVIDENCE_SNIPS":500}
        preview = await client.post(preview_path, json=intended)
        assert preview.status_code == 200
        assert preview.headers["cache-control"] == "no-store"
        assert preview.json()["report_counts"] == {"ordinary":500, "restricted":120, "frontend":500}
        assert preview.json()["frontend_raised"] and preview.json()["restricted_capped"]
        assert preview.json()["changes"] == {
            "REPORT_MAX_EVIDENCE_SNIPS":{"from":250, "to":500},
            "REPORT_EV_TITLE_CHAR_LIMIT":{"from":None, "to":0},
        }
        for invalid in (True, 0, 10001, "500", 3.5):
            assert (await client.post(preview_path, json={
                **intended, "REPORT_MAX_EVIDENCE_SNIPS":invalid})).status_code == 422
        assert (await client.post(preview_path, json={**intended, "MODEL_BASE_URL":"denied"})).status_code == 422
        assert (await client.put(path, json=intended)).status_code == 405
        assert (await client.get(path)).json()["report_counts"] == data["report_counts"]


@pytest.mark.parametrize("configured", [120, 250, 500])
def test_fixed_500_reaches_ordinary_cap_and_keeps_restricted_cap(monkeypatch, configured):
    for key in REPORT_EVIDENCE_DEFAULTS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", str(configured))
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS_FRONTEND", "10")
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "off")
    monkeypatch.setenv("REPORT_EV_NOTE_CHAR_LIMIT", "32")
    monkeypatch.setenv("REPORT_EV_TITLE_CHAR_LIMIT", "2")
    monkeypatch.setenv("REPORT_EV_NOTE_TOTAL_BUDGET", "30000")
    rows = _events()
    report, prompts = _stub_report(monkeypatch, rows.copy())
    output = report.ask_with_report("固定演練資料")
    assert output["evidence_usage"]["llm_input"] == configured
    assert all(len(row["note"]) <= 33 and len(row["title"]) <= 3 for row in prompts[0]["ev"])
    assert len(prompts[0]["ev"]) == configured
    assert len(output["citations"]) == configured

    def capture(text, **_):
        prompts.append(json.loads(text))
        return "依演練紀錄整理（來源1）。"

    deep = report_agent._generate_report_from_payload(
        {"question":"固定演練資料", "evidence_snippets":rows.copy(),
         "time_range":{"date_from":None, "date_to":None}},
        "固定演練資料", "演練", {}, perf_counter(), nround_progress={"mode":"offline"},
        report_call=capture,
    )
    assert deep["evidence_usage"]["llm_input"] == 120
    assert len(prompts[-1]["ev"]) == 120
    assert "agg" not in prompts[-1]


def test_total_note_budget_keeps_existing_ellipsis_behavior(monkeypatch):
    monkeypatch.setenv("REPORT_EV_NOTE_CHAR_LIMIT", "0")
    monkeypatch.setenv("REPORT_EV_NOTE_TOTAL_BUDGET", "5")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "2")
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "off")
    report, prompts = _stub_report(monkeypatch, _events()[:2])
    report.ask_with_report("固定演練資料")
    assert [len(row["note"]) for row in prompts[0]["ev"]] == [6, 1]


def test_existing_environment_precedence_is_unchanged(tmp_path, monkeypatch):
    from config import bootstrap
    from config.report_evidence import report_evidence_limit

    name = "REPORT_MAX_EVIDENCE_SNIPS"
    monkeypatch.setenv("APP_ENV", "fixture")
    monkeypatch.setenv(name, "500")
    monkeypatch.setattr(bootstrap, "_BOOTSTRAPPED", False)
    for suffix, value in (("", 120), (".fixture", 150), (".local", 250)):
        (tmp_path / (".env" + suffix)).write_text(f"{name}={value}\n")
    bootstrap.bootstrap_env(project_root=tmp_path)
    assert report_evidence_limit(name) == 500
    monkeypatch.delenv(name)
    bootstrap.bootstrap_env(project_root=tmp_path, force=True)
    assert report_evidence_limit(name) == 250
    (tmp_path / ".env.local").write_text(f"{name}=999\n")
    bootstrap.bootstrap_env(project_root=tmp_path)
    assert report_evidence_limit(name) == 250
