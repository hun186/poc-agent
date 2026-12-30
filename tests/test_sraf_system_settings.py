"""Authorized settings inspection and controlled report stages with no SQL or ES."""
import json
from time import perf_counter
from types import SimpleNamespace

from fastapi import FastAPI
import httpx
import pytest

from agent import report_agent, report_config
from agent.es.es_client import es_request_timeout
from api.routers import system_settings
from api.routers.editor_dependencies import current_user
from config import bootstrap, report_evidence_file
from config.report_evidence import REPORT_EVIDENCE_DEFAULTS
from tests.test_sraf_report_writing import _events
from tests.test_sraf_report_evidence_trace import _stub_report


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "_DOTENV_STARTUP", (
        tmp_path / ".env.local", dict.fromkeys(REPORT_EVIDENCE_DEFAULTS, "default"),
    ))
    value = FastAPI()
    value.include_router(system_settings.router)
    return value


@pytest.mark.anyio
async def test_catalog_is_bounded_and_role_gated(app, monkeypatch, tmp_path):
    monkeypatch.delenv("SRAF_DEEP_REPORT_SHARED_EVIDENCE", raising=False)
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
        app.dependency_overrides[current_user] = lambda: SimpleNamespace(username="reader", role="data_reader", mock_preview=False)
        assert (await client.get(path)).status_code == 403
        assert (await client.post(path + "/report-evidence/preview",
                                  json=REPORT_EVIDENCE_DEFAULTS)).status_code == 403
        app.dependency_overrides[current_user] = lambda: SimpleNamespace(username="ops", role="superuser", mock_preview=False)
        reply = await client.get(path)
        assert reply.status_code == 200
        assert reply.headers["cache-control"] == "no-store"
        assert "private-value" not in reply.text
        data = reply.json()
        rows = {row["name"]: row for row in data["settings"]}
        assert rows["REPORT_EV_TITLE_CHAR_LIMIT"]["value"] is None
        assert rows["REPORT_EV_TITLE_CHAR_LIMIT"]["state"] == "invalid"
        assert rows["REPORT_MAX_EVIDENCE_SNIPS"]["default"] == 120
        assert data["report_counts"] == {"ordinary":250, "deep":120, "restricted":120, "frontend":250}
        assert rows["REQUIREMENT_SCHEDULER_ENABLED"]["value"] == "停用"
        assert rows["REQUIREMENT_PIPELINE_ENABLED"]["value"] == "停用"
        assert data["groups"] == list(system_settings.SETTINGS_GROUPS)
        assert {row["name"] for row in rows.values() if row["kind"] == "editable"} == set(REPORT_EVIDENCE_DEFAULTS)
        assert rows["REPORT_TIMEOUT"]["group"] == system_settings.COMPATIBILITY
        assert rows["MAX_PAGE_SIZE"]["kind"] == "constant"
        for name in ("REQUIREMENT_SCHEDULE_WORKER_POLL_INTERVAL", "REQUIREMENT_HANDOFF_POLL_INTERVAL"):
            assert rows[name]["state"] == "unknown" and rows[name]["value"] is None
        assert "前往 SRAF 登入" in (await client.get("/system-settings")).text

        preview_path = path + "/report-evidence/preview"
        intended = {**REPORT_EVIDENCE_DEFAULTS, "REPORT_MAX_EVIDENCE_SNIPS":500}
        preview = await client.post(preview_path, json=intended)
        assert preview.status_code == 200
        assert preview.headers["cache-control"] == "no-store"
        assert preview.json()["report_counts"] == {"ordinary":500, "deep":120, "restricted":120, "frontend":500}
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
        monkeypatch.setenv("SRAF_DEEP_REPORT_SHARED_EVIDENCE", "1")
        candidate = (await client.get(path)).json()
        assert candidate["report_counts"] == {**data["report_counts"], "deep":250}
        assert "SRAF_DEEP_REPORT_SHARED_EVIDENCE" not in REPORT_EVIDENCE_DEFAULTS
        assert (await client.post(preview_path, json=intended)).json()["report_counts"]["deep"] == 500


@pytest.mark.parametrize("configured", [120, 250, 500])
def test_fixed_500_reaches_ordinary_cap_and_keeps_restricted_cap(monkeypatch, configured, tmp_path):
    for key in REPORT_EVIDENCE_DEFAULTS:
        # bootstrap writes to os.environ directly; register undo even if absent.
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "off")
    monkeypatch.setattr(bootstrap, "_BOOTSTRAPPED", False)
    monkeypatch.setattr(bootstrap, "_DOTENV_STARTUP", None)
    monkeypatch.setenv("APP_ENV", "fixture")
    report_evidence_file.save_evidence_file(tmp_path / ".env.local", {
        "REPORT_MAX_EVIDENCE_SNIPS": configured,
        "REPORT_MAX_EVIDENCE_SNIPS_FRONTEND": 10,
        "REPORT_EV_NOTE_CHAR_LIMIT": 32,
        "REPORT_EV_TITLE_CHAR_LIMIT": 2,
        "REPORT_EV_NOTE_TOTAL_BUDGET": 30000,
    }, "missing")
    bootstrap.bootstrap_env(project_root=tmp_path)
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
    monkeypatch.setattr(bootstrap, "_DOTENV_STARTUP", None)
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


@pytest.mark.anyio
async def test_save_tracks_overlay_restart_and_process_boundaries(app, monkeypatch, tmp_path):
    config = tmp_path / ".env.local"
    original = b"# keep CRLF\r\nOTHER_SETTING='unrelated-value'\r\nREPORT_MAX_EVIDENCE_SNIPS=120\r\n"
    config.write_bytes(original)
    config.chmod(0o640)
    ordinary = "REPORT_MAX_EVIDENCE_SNIPS"
    frontend = "REPORT_MAX_EVIDENCE_SNIPS_FRONTEND"
    for name in REPORT_EVIDENCE_DEFAULTS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(ordinary, "250")
    monkeypatch.setenv(frontend, "175")
    sources = {**dict.fromkeys(REPORT_EVIDENCE_DEFAULTS, "default"),
               ordinary: "local", frontend: "environment"}
    monkeypatch.setattr(bootstrap, "_DOTENV_STARTUP", (config, sources))
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(username="admin", role="superuser",
                                                                     mock_preview=False)
    app.state.report_job_worker = SimpleNamespace(thread=SimpleNamespace(is_alive=lambda: True))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture.test") as client:
        path = "/v1/system-settings"
        saved_path = path + "/report-evidence"
        response = await client.get(path)
        assert "unrelated-value" not in response.text
        initial = response.json()["report_evidence"]
        draft = {"revision":initial["revision"], "settings":{ordinary:500, frontend:150}}
        preview = await client.post(saved_path + "/preview", json=draft["settings"])
        assert preview.json()["overridden"] == [frontend]
        assert preview.json()["report_counts"] == {"ordinary":500, "deep":120, "restricted":120, "frontend":500}
        assert config.read_bytes() == original

        app.dependency_overrides[current_user] = lambda: SimpleNamespace(username="mock", role="superuser",
                                                                         mock_preview=True)
        assert (await client.put(saved_path, json=draft)).status_code == 403
        app.dependency_overrides[current_user] = lambda: SimpleNamespace(username="admin", role="superuser",
                                                                         mock_preview=False)
        assert (await client.put(saved_path, json={**draft, "settings":{"MODEL_BASE_URL":"bad"}})).status_code == 422
        assert (await client.put(saved_path, json={**draft, "settings":{ordinary:True}})).status_code == 422
        assert (await client.put(saved_path, json=draft)).json() == {"status":"saved"}
        assert (config.stat().st_mode & 0o777) == 0o640
        assert config.read_bytes().startswith(original)
        data = (await client.get(path)).json()
        state = data["report_evidence"]
        assert state["fields"][ordinary] == {
            "saved":500, "saved_state":"set", "source":"local", "overridden":False, "pending":True}
        assert state["fields"][frontend] == {
            "saved":150, "saved_state":"set", "source":"environment", "overridden":True, "pending":False}
        assert state["environment_values"] == {frontend:175}
        assert data["report_counts"]["ordinary"] == 250
        processes = {row["name"]:row for row in data["processes"]}
        assert processes["report_job"]["values"] == processes["api"]["values"]
        assert processes["report_job"]["observation"] == "shared_environment"
        assert processes["api"]["consistency"] == processes["report_job"]["consistency"] == "different"
        assert processes["schedule"]["status"] == "disabled"
        assert processes["handoff"]["values"] is None
        assert processes["independent"]["status"] == "not_observed"
        assert (await client.put(saved_path, json=draft)).status_code == 409

        # Fresh process overlay matches the saved number while OS overrides persist.
        monkeypatch.setenv(ordinary, "500")
        matching = (await client.get(path)).json()
        assert matching["report_evidence"]["consistency"] == "overridden"
        monkeypatch.setenv(frontend, "150")
        synced = (await client.get(path)).json()
        assert synced["report_evidence"]["consistency"] == "matching"
        app.state.requirement_scheduler_enabled = True
        app.state.requirement_scheduler_runtime = "blocked"
        status = (await client.get(path)).json()
        assert status["processes"][2]["status"] == "unavailable"
        assert status["processes"][3]["values"] is None
        assert status["processes"][2]["observation"] == status["processes"][3]["observation"] == "dispatch_readiness"

        reset = {"revision":state["revision"], "settings":REPORT_EVIDENCE_DEFAULTS}
        assert (await client.put(saved_path, json=reset)).status_code == 200
        assert report_evidence_file.read_evidence_file(config).managed == REPORT_EVIDENCE_DEFAULTS
        assert config.read_bytes().startswith(original)
        assert config.read_bytes().count(b"# BEGIN SRAF report evidence settings") == 1

        def fail(*_):
            raise PermissionError("private storage name")
        monkeypatch.setattr(report_evidence_file.os, "replace", fail)
        before = config.read_bytes()
        latest = (await client.get(path)).json()["report_evidence"]
        unavailable = await client.put(saved_path, json={**draft, "revision":latest["revision"]})
        assert unavailable.status_code == 503
        assert "private storage name" not in unavailable.text
        assert config.read_bytes() == before


def test_settings_writer_refuses_symlinks_and_edited_footer(tmp_path):
    target = tmp_path / "existing"
    target.write_text("UNRELATED=keep\n")
    alias = tmp_path / ".env.local"
    alias.symlink_to(target)
    name = "REPORT_MAX_EVIDENCE_SNIPS"
    with pytest.raises(report_evidence_file.EvidenceFileUnavailable):
        report_evidence_file.save_evidence_file(alias, {name:500}, "missing")
    assert target.read_text() == "UNRELATED=keep\n"
    alias.unlink()
    alias.write_text("UNRELATED=keep\n" + name + "=250\n" + name + "\n")
    assert name not in report_evidence_file.read_evidence_file(alias).saved
    original = report_evidence_file.read_evidence_file(alias)
    report_evidence_file.save_evidence_file(alias, {name:500}, original.revision)
    with alias.open("a") as out:
        out.write("EXTERNAL_EDIT=keep\n")
    before = alias.read_bytes()
    with pytest.raises(report_evidence_file.EvidenceFileUnavailable):
        report_evidence_file.save_evidence_file(alias, {name:250}, original.revision)
    assert alias.read_bytes() == before


@pytest.mark.parametrize("new,old,expected", [
    (None, None, (300.0, None)), (None, "44.5", (44.5, "REPORT_TIMEOUT")),
    ("", "44.5", (44.5, "REPORT_TIMEOUT")), ("wrong", "44.5", (44.5, "REPORT_TIMEOUT")),
    ("0", "-3", (300.0, None)), ("9", "44.5", (9.0, "REPORT_LLM_TIMEOUT")),
])
def test_report_timeout_alias_preserves_prior_precedence(monkeypatch, capsys, new, old, expected):
    for name, value in (("REPORT_LLM_TIMEOUT", new), ("REPORT_TIMEOUT", old)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    assert report_config._report_timeout() == expected
    assert "wrong" not in capsys.readouterr().out


def test_common_es_timeout_keeps_default_integer_and_invalid_behavior(monkeypatch):
    monkeypatch.delenv("ES_TIMEOUT", raising=False)
    assert es_request_timeout() == 30
    monkeypatch.setenv("ES_TIMEOUT", "45")
    assert es_request_timeout() == 45
    monkeypatch.setenv("ES_TIMEOUT", "invalid")
    with pytest.raises(ValueError):
        es_request_timeout()


@pytest.mark.anyio
async def test_catalog_shows_resolved_alias_and_leaves_other_worker_values_unknown(app, monkeypatch):
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(username="admin", role="superuser",
                                                                     mock_preview=False)
    monkeypatch.setattr(system_settings, "REPORT_TIMEOUT_SOURCE_KEY", "REPORT_TIMEOUT")
    monkeypatch.setattr(system_settings, "REPORT_LLM_TIMEOUT", 45)
    bootstrap.dotenv_startup()[1]["REPORT_TIMEOUT"] = "environment"
    monkeypatch.setenv("REQUIREMENT_SCHEDULE_WORKER_POLL_INTERVAL", "9")
    monkeypatch.setenv("REQUIREMENT_HANDOFF_POLL_INTERVAL", "15")
    app.state.requirement_scheduler_enabled = True
    app.state.requirement_scheduler_runtime = "fixture-dispatch"
    monkeypatch.setattr("api.services.report_evidence_settings.dispatch_allowed", lambda _: True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://fixture.test") as client:
        result = (await client.get("/v1/system-settings")).json()
    rows = {row["name"]: row for row in result["settings"]}
    resolved = rows["REPORT_LLM_TIMEOUT"]
    assert (resolved["active_key"], resolved["source"], resolved["value"]) == ("REPORT_TIMEOUT", "environment", 45)
    assert rows["REPORT_TIMEOUT"]["value"] == "目前採用舊名稱"
    assert rows["REQUIREMENT_SCHEDULE_WORKER_POLL_INTERVAL"]["value"] is None
    assert rows["REQUIREMENT_HANDOFF_POLL_INTERVAL"]["value"] is None
    processes = {p["name"]: p for p in result["processes"]}
    for name in ("schedule", "handoff"):
        assert processes[name]["status"] == "ready"
        assert processes[name]["observation"] == "dispatch_readiness"
        assert processes[name]["values"] is None
    assert processes["report_job"]["observation"] == "unconfirmed"
