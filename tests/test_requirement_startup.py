from __future__ import annotations

from functools import partial
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time

from docx import Document
import pytest
import requests

from tests.test_run_sra_api_launcher import LAUNCHER, ROOT


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("lsof"), reason="launcher requires Linux /proc and lsof")
@pytest.mark.parametrize("mode", ["core", "missing", "invalid", "credentials", "unreachable", "worker_exit"])
def test_real_launcher_keeps_core_http_available_with_optional_sql_unavailable(tmp_path, mode):
    # All state is test-local. The DB-API network boundary rejects every connection.
    password = secrets.token_urlsafe(24)
    registry = tmp_path / "site-registry.json"
    access_log = tmp_path / "sql-access.log"
    if mode == "invalid":
        registry.write_text("{bad", encoding="utf-8")
    elif mode in {"credentials", "unreachable", "worker_exit"}:
        registry.write_text(json.dumps({"connections": {"requirement_control": {
            "server": "fixture.invalid", "database": "fixture",
            "trusted_connection": mode != "credentials",
        }}}), encoding="utf-8")

    (tmp_path / "sitecustomize.py").write_text("""
import os
from pathlib import Path
import sys
import time
import pyodbc

open_path = Path.open
stat_path = Path.stat
def observe_stat(path, *args, **kwargs):
    if path.name in {"site-registry.json", "missing-private-source.json"}:
        with open_path(Path(os.environ["SQL_ACCESS_LOG"]), "a") as log:
            log.write("check SQL configuration\\n")
    return stat_path(path, *args, **kwargs)
Path.stat = observe_stat

def unavailable(*args, **kwargs):
    with open_path(Path(os.environ["SQL_ACCESS_LOG"]), "a") as log:
        log.write("connect\\n")
    time.sleep(1)
    raise pyodbc.OperationalError("fixture offline")
pyodbc.connect = unavailable
pyodbc.drivers = lambda: ["ODBC Driver 18 for SQL Server"]

if os.environ["TEST_MODE"] == "worker_exit":
    from requirement_scheduler.store import ScheduleStore
    from data_ingestion.requirements.store import RequirementStore
    def lease_contended(*args):
        raise RuntimeError("lease_unavailable")
    # Only the SQL store boundary is simulated. Both worker entrypoints,
    # launcher readiness, dispatch and the HTTP scheduler dependency run normally.
    RequirementStore.initialize = ScheduleStore.initialize = lambda self: None
    ScheduleStore.list_schedules = lambda self, **kwargs: []
    ScheduleStore.claim_due = lambda self, **kwargs: None
    ScheduleStore.acquire_lease = lease_contended

if os.environ["TEST_MODE"] == "core" and Path(sys.argv[0]).name == "uvicorn":
    import api.main
    from api.routers import chat, export
    from api.services.turn_execution import AgentTurnResult
    def fixture_turn(**kwargs):
        assert kwargs["payload"].messages[-1].content == "Fixture question"
        return AgentTurnResult(
            session_id="fixture", turn_id="fixture-turn", request_id="fixture-turn",
            user_message="Fixture question",
            output={"mode": "SRA_REPORT", "answer": "# Fixture report", "citations": []},
            trace={"timing": {}},
        )
    chat.execute_agent_turn = export.execute_agent_turn = fixture_turn
    chat.save_session_and_memory = lambda **kwargs: None
    chat.save_trace = lambda trace: None
    chat.API_STORE.save_all_throttled = lambda **kwargs: None
""", encoding="utf-8")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    env = {
        "PATH": os.pathsep.join((str(Path(sys.executable).parent), os.environ["PATH"])),
        "HOME": str(tmp_path),
        "PYTHONPATH": os.pathsep.join((str(tmp_path), str(ROOT))),
        "BASE_DIR": str(tmp_path),
        "PORT": str(port),
        "APP_ENV": "test",
        "ES_STARTUP_MAPPING_CHECK": "0",
        "REQUIREMENT_PIPELINE_ENABLED": str(mode != "core").lower(),
        "REQUIREMENT_SCHEDULER_ENABLED": str(mode != "core").lower(),
        "REQUIREMENT_SQL_REGISTRY_FILE": str(registry),
        "REQUIREMENT_SOURCE_CONFIG_FILE": str(tmp_path / "missing-private-source.json") if mode == "core" else "",
        "SRA_AUTH_USERS_FILE": str(tmp_path / "users.json"),
        "SRA_BOOTSTRAP_SUPERUSERS_FILE": str(tmp_path / "bootstrap.json"),
        "SRA_BOOTSTRAP_SUPERUSER_USERNAME": "fixture-owner",
        "SRA_BOOTSTRAP_SUPERUSER_PASSWORD": password,
        "SRA_SERVICE_KEYS_FILE": str(tmp_path / "keys.json"),
        "TEST_MODE": mode,
        "SQL_ACCESS_LOG": str(access_log),
    }
    process = subprocess.Popen(["bash", str(LAUNCHER)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        with requests.Session() as client:
            client.trust_env = False
            base_url = f"http://127.0.0.1:{port}"
            request = partial(client.request, timeout=3, allow_redirects=False)
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    assert request("GET", base_url + "/healthz").json() == {"ok": True}
                    break
                except requests.ConnectionError:
                    time.sleep(0.1)
            else:
                log = tmp_path / "SRA-API_output.txt"
                pytest.fail(log.read_text() if log.exists() else "launcher never started the API")

            login = request("POST", base_url + "/v1/auth/login", json={"username": "fixture-owner", "password": password})
            assert login.status_code == 200, login.text
            client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
            assert request("GET", base_url + "/v1/auth/me").status_code == 200
            assert request("GET", base_url + "/v1/models").status_code == 200

            if mode == "worker_exit":
                schedule_url = base_url + "/v1/requirement-schedules"
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if request("GET", schedule_url).status_code == 200:
                        break
                    time.sleep(0.1)
                else:
                    pytest.fail("managed scheduler never opened dispatch")
                handoff = tmp_path / ".run_sra_api_handoff.identity"
                identity = dict(row.split("=", 1) for row in handoff.read_text().splitlines())
                os.kill(int(identity["pid"]), signal.SIGKILL)
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    if request("GET", schedule_url).status_code == 503:
                        break
                    time.sleep(0.05)
                else:
                    pytest.fail("managed scheduler did not withdraw dispatch after the worker exited")
                assert request("GET", base_url + "/healthz").json() == {"ok": True}
                assert request("GET", base_url + "/v1/auth/me").status_code == 200
                assert process.poll() is None
                return

            status = "disabled" if mode == "core" else "unavailable"
            for path, extension in (("requirement-sources", "pipeline"), ("requirement-schedules", "scheduler")):
                response = request("GET", f"{base_url}/v1/{path}")
                assert response.status_code == 503
                assert response.json()["detail"]["code"] == f"requirement_{extension}_{status}"
            assert not any(
                (tmp_path / f".run_sra_api_{role}.identity").exists() for role in ("schedule", "handoff")
            )
            if mode == "core":
                assert not access_log.exists()
                assert not (tmp_path / ".sra_runtime").exists()
                messages = [{"role": "assistant", "content": None},
                            {"role": "user", "content": [{"type": "text", "text": "Fixture question"}]}]
                chat = request("POST", base_url + "/v1/chat/completions", json={"messages": messages})
                assert chat.status_code == 200 and "Fixture report" in chat.text
                word = request("POST", base_url + "/v1/report/word", json={"messages": messages})
                assert word.status_code == 200, word.text
                assert "Fixture report" in [p.text for p in Document(BytesIO(word.content)).paragraphs]
            elif mode == "unreachable":
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and "connect" not in access_log.read_text():
                    time.sleep(0.05)
                assert "connect" in access_log.read_text()
                assert request("GET", base_url + "/healthz").json() == {"ok": True}
            elif access_log.exists():
                assert "connect" not in access_log.read_text()
            assert process.poll() is None
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
