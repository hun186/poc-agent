from __future__ import annotations

import logging
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from agent.es import mapping_health
from api.main import lifespan


def _valid_mapping(index: str = "news_test") -> dict:
    return {
        index: {
            "mappings": {
                "properties": {
                    "multidim_event_json": {
                        "type": "nested",
                        "properties": {
                            "Event": {"type": "nested", "properties": {}},
                            "Event_Timeline": {"type": "nested", "properties": {}},
                            "Person": {"type": "nested", "properties": {}},
                            "Involved_Parties": {"type": "nested", "properties": {}},
                            "evidence_snippets": {"type": "nested", "properties": {}},
                        },
                    }
                }
            }
        }
    }


def _fake_es(responses: dict[str, object]):
    calls: list[str] = []

    def get_mapping(*, index: str):
        calls.append(index)
        value = responses[index]
        if isinstance(value, Exception):
            raise value
        return value

    return SimpleNamespace(indices=SimpleNamespace(get_mapping=get_mapping)), calls


class _StatusError(Exception):
    def __init__(self, message: str, status_code: int | None):
        super().__init__(message)
        self.status_code = status_code


def test_find_nested_mapping_issues_valid_returns_empty():
    assert mapping_health.find_nested_mapping_issues(_valid_mapping("news_test"), "news_test") == {}


def test_find_nested_mapping_issues_unwraps_object_api_response():
    from elastic_transport import ObjectApiResponse

    response = ObjectApiResponse(meta=None, body=_valid_mapping("news_test"))
    assert mapping_health.find_nested_mapping_issues(response, "news_test") == {}


def test_find_nested_mapping_issues_flags_object_and_missing_paths():
    bad = {
        "legacy_idx": {
            "mappings": {
                "properties": {
                    "multidim_event_json": {
                        "type": "nested",
                        "properties": {
                            "Event": {"type": "object", "properties": {}},
                            "Person": {"properties": {}},
                            "Involved_Parties": {"type": "nested", "properties": {}},
                            "evidence_snippets": {"type": "nested", "properties": {}},
                        },
                    }
                }
            }
        }
    }
    issues = mapping_health.find_nested_mapping_issues(bad, "legacy_idx")
    assert issues == {
        "legacy_idx": [
            "multidim_event_json.Event(actual=object)",
            "multidim_event_json.Event_Timeline(missing)",
            "multidim_event_json.Person(actual=object)",
        ]
    }


def test_find_nested_mapping_issues_alias_flags_only_bad_backing_index():
    resp = {
        **_valid_mapping("news_v2"),
        "news_v1": {
            "mappings": {
                "properties": {
                    "multidim_event_json": {
                        "type": "nested",
                        "properties": {
                            "Event": {"properties": {}},
                            "Event_Timeline": {"type": "nested", "properties": {}},
                            "Person": {"type": "nested", "properties": {}},
                            "Involved_Parties": {"type": "nested", "properties": {}},
                            "evidence_snippets": {"type": "nested", "properties": {}},
                        },
                    }
                }
            }
        },
    }
    assert mapping_health.find_nested_mapping_issues(resp, "news_alias") == {
        "news_v1": ["multidim_event_json.Event(actual=object)"]
    }


@pytest.mark.parametrize(
    "env,default,expected",
    [
        ({"ES_STARTUP_MAPPING_CHECK": "1"}, False, True),
        ({"ES_STARTUP_MAPPING_CHECK": "true"}, False, True),
        ({"ES_STARTUP_MAPPING_CHECK": "0", "ES_LIVE_CHECK": "1"}, True, False),
        ({"ES_STARTUP_MAPPING_CHECK": "false"}, True, False),
        ({"ES_LIVE_CHECK": "1"}, False, True),
        ({}, True, True),
        ({}, False, False),
    ],
)
def test_startup_mapping_check_enabled_precedence(env, default, expected):
    assert mapping_health.startup_mapping_check_enabled(env, default=default) is expected


def test_run_startup_es_mapping_check_skips_when_es_url_unset(caplog):
    result = mapping_health.run_startup_es_mapping_check(environ={}, indexes=["news_test"])
    assert result["status"] == "skipped"
    assert result["reason"] == "es_url_unset"
    assert result["checked"] == 0


def test_run_startup_es_mapping_check_ok_logs_info(caplog):
    es, calls = _fake_es({"news_test": _valid_mapping("news_test")})
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        result = mapping_health.run_startup_es_mapping_check(
            es=es,
            indexes=["news_test", "news_test"],
            environ={"ES_URL": "https://127.0.0.1:9200"},
        )
    assert calls == ["news_test"]
    assert result == {
        "status": "ok",
        "checked": 1,
        "incompatible": {},
        "missing": [],
        "truncated": False,
    }
    assert "[ES mapping check] OK:" in caplog.text


def test_run_startup_es_mapping_check_warns_on_incompatible_index(caplog):
    bad = {
        "legacy_idx": {
            "mappings": {
                "properties": {
                    "multidim_event_json": {
                        "type": "nested",
                        "properties": {
                            "Event": {"type": "object"},
                            "Event_Timeline": {"type": "nested"},
                            "Person": {"type": "nested"},
                            "Involved_Parties": {"type": "nested"},
                            "evidence_snippets": {"type": "nested"},
                        },
                    }
                }
            }
        }
    }
    es, _ = _fake_es({"legacy_idx": bad})
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        result = mapping_health.run_startup_es_mapping_check(
            es=es,
            indexes=["legacy_idx"],
            environ={"ES_URL": "https://127.0.0.1:9200"},
        )
    assert result["status"] == "warning"
    assert result["incompatible"] == {"legacy_idx": ["multidim_event_json.Event(actual=object)"]}
    assert "legacy_idx" in caplog.text
    assert "multidim_event_json.Event(actual=object)" in caplog.text
    assert "_reindex" in caplog.text


def test_run_startup_es_mapping_check_records_404_and_continues(caplog):
    es, calls = _fake_es({
        "missing_idx": _StatusError("not found", 404),
        "good_idx": _valid_mapping("good_idx"),
    })
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        result = mapping_health.run_startup_es_mapping_check(
            es=es,
            indexes=["missing_idx", "good_idx"],
            environ={"ES_URL": "https://127.0.0.1:9200"},
        )
    assert calls == ["missing_idx", "good_idx"]
    assert result["status"] == "warning"
    assert result["missing"] == ["missing_idx"]
    assert result["checked"] == 2
    assert "missing_idx" in caplog.text


def test_run_startup_es_mapping_check_sanitizes_transport_errors_and_stops_early(caplog):
    es, calls = _fake_es({
        "first_idx": _StatusError("TOP_SECRET_PASSWORD leaked", 401),
        "second_idx": _valid_mapping("second_idx"),
    })
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        result = mapping_health.run_startup_es_mapping_check(
            es=es,
            indexes=["first_idx", "second_idx"],
            environ={"ES_URL": "https://127.0.0.1:9200"},
        )
    assert calls == ["first_idx"]
    assert result["status"] == "unreachable"
    assert result["checked"] == 0
    assert "TOP_SECRET_PASSWORD" not in caplog.text
    assert "_StatusError" in caplog.text
    assert "status=401" in caplog.text


def _prepare_lifespan_env(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORT_JOBS_DB_PATH", str(tmp_path / "jobs.sqlite"))
    monkeypatch.setenv("REPORT_JOBS_REPORTS_ROOT", str(tmp_path / "reports"))
    monkeypatch.setenv("REQUIREMENT_PIPELINE_ENABLED", "false")
    monkeypatch.setenv("REQUIREMENT_SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("SRAF_DEEP_REPORT_ENABLED", "0")
    monkeypatch.setenv("SRAF_HANDOFF_ENABLED", "0")
    monkeypatch.setenv("SRA_SIGNED_URL_SECRET", "synthetic-secret-" + "x" * 40)
    monkeypatch.delenv("ES_LIVE_CHECK", raising=False)
    monkeypatch.delenv("ES_STARTUP_MAPPING_CHECK", raising=False)


def test_lifespan_runs_mapping_check_only_when_enabled(tmp_path, monkeypatch):
    import api.main as api_main

    _prepare_lifespan_env(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(
        api_main,
        "run_startup_es_mapping_check",
        lambda **kwargs: calls.append(kwargs) or {"status": "ok"},
    )

    app_off = FastAPI(lifespan=lifespan)
    with TestClient(app_off):
        pass
    assert calls == []

    monkeypatch.setenv("ES_STARTUP_MAPPING_CHECK", "1")
    app_env = FastAPI(lifespan=lifespan)
    with TestClient(app_env):
        pass
    assert len(calls) == 1

    monkeypatch.delenv("ES_STARTUP_MAPPING_CHECK", raising=False)
    app_default = FastAPI(lifespan=lifespan)
    app_default.state.default_es_startup_mapping_check = True
    with TestClient(app_default):
        pass
    assert len(calls) == 2
