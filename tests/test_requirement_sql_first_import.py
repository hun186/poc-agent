"""Reviewed initial SQL import: no live database or scheduler activation."""
import json
import pytest

from data_ingestion.requirements import service
from data_ingestion.requirements.profile import normalize_rows
from data_ingestion.requirements.store import RequirementStore
from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry, sample_row
from tests.test_requirement_sql_refresh import SOURCE, VERSION, PROFILE, acquired
from tests.test_requirement_api import app
from sra_api.routers.requirements import requirement_service
from fastapi.testclient import TestClient

SOURCE = {**SOURCE, "name": "Demo SQL"}
PAYLOAD = {"profile_version_id": "pv", "profile_sha256": "a"*64,
           "source_sha256": "b"*64,
           "source_config_sha256": service.canonical_sha256(SOURCE["source_config"])}


@pytest.mark.parametrize("mode,reason", [
    ("valid", None), ("changed", "sql_first_import_preview_changed"),
    ("profile_changed", "sql_first_import_preview_changed"),
    ("config_changed", "sql_first_import_preview_changed"),
    ("existing", "sql_first_import_already_exists"),
    ("empty", "sql_refresh_empty"), ("invalid", "sql_refresh_invalid_rows"),
])
def test_first_import_requires_reviewed_nonempty_candidate(monkeypatch, mode, reason):
    calls = []
    class Store:
        def get_source(self, sid):
            return SOURCE
        def get_active_profile_version(self, pid):
            return VERSION
        def get_requirement_set_for_source(self, sid):
            if mode == "existing":
                return {"active_snapshot_id": "prior"}
            raise KeyError("requirement_set_not_found")
        def guarded_first_sql_candidate(self, source, version, raw, candidate, actor):
            calls.append("commit")
            assert len(candidate.rows) == 1
            return {"status": "committed", "snapshot_id": "first"}
    def read(*args, **kwargs):
        calls.append("read")
        return acquired([] if mode == "empty" else [{}] if mode == "invalid" else [sample_row()])
    monkeypatch.setattr(service, "acquire_source", read)
    payload = dict(PAYLOAD)
    if mode == "changed": payload["source_sha256"] = "c"*64
    if mode == "profile_changed": payload["profile_version_id"] = "old"
    if mode == "config_changed": payload["source_config_sha256"] = "c"*64
    importer = service.RequirementImportService(Store())
    if reason:
        with pytest.raises(ValueError, match=reason):
            importer.first_sql_import("s", actor="op", **payload)
        assert "commit" not in calls
        if mode in {"existing", "profile_changed", "config_changed"}: assert not calls
    else:
        assert importer.first_sql_import("s", actor="op", **payload)["snapshot_id"] == "first"
        assert calls == ["read", "commit"]


@pytest.mark.parametrize("mode,reason", [
    ("first", None), ("race", "sql_first_import_already_exists"),
    ("config_drift", "sql_refresh_source_invalid"),
    ("profile_drift", "profile_invalid"),
    ("owned", "requirement_product_owned_source"),
])
def test_first_import_actual_store_transaction(mode, reason):
    raw = acquired([sample_row()])
    candidate = normalize_rows(raw.rows, PROFILE, raw.source_row_numbers)
    config = {"connection_ref":"different", "query_ref":"reviewed"} if mode == "config_drift" else SOURCE["source_config"]
    connection = ScriptedConnection(one=[
        ("owned",) if mode == "owned" else None, None,
        ("p", True, True, "other" if mode == "profile_drift" else "pv", "p", "a"*64, "approved"),
        ("s",), ("set", "snap") if mode == "race" else None,
        ("sql_query", "authoritative_snapshot", json.dumps(config), "p", True),
        None, None,
    ])
    store = RequirementStore(ScriptedRegistry(connection), "control", schedule_schema="sra_schedule")
    if reason:
        with pytest.raises(ValueError, match=reason):
            store.guarded_first_sql_candidate(SOURCE, VERSION, raw, candidate, "op")
        assert connection.rollbacks == 1 and connection.commits == 0
        assert not any(sql.startswith(("INSERT", "UPDATE", "DELETE", "MERGE")) for sql,_ in connection.cursor_value.calls)
    else:
        result = store.guarded_first_sql_candidate(SOURCE, VERSION, raw, candidate, "op")
        assert result["status"] == "committed" and result["accepted_count"] == 1
        assert connection.commits == 1 and connection.rollbacks == 0
        assert any("SET active_snapshot_id" in sql for sql,_ in connection.cursor_value.calls)


def test_first_import_api_authorization_validation_and_safe_errors(monkeypatch):
    path = "/v1/requirement-sources/s/first-sql-import"
    reader = TestClient(app("data_reader"))
    assert reader.post(path, json=PAYLOAD).status_code == 403
    value = app("db_operator")
    importer = value.dependency_overrides[requirement_service]()
    calls = []
    def first(sid, **kwargs):
        calls.append((sid, kwargs))
        return {"status":"committed","snapshot_id":"snap","import_run_id":"run"}
    monkeypatch.setattr(importer, "first_sql_import", first)
    client = TestClient(value)
    assert client.post(path, json={**PAYLOAD, "source_sha256":"bad"}).status_code == 422
    assert client.post(path, json={**PAYLOAD, "actor":"other"}).status_code == 422
    assert not calls
    assert client.post(path, json=PAYLOAD).status_code == 201
    assert calls == [("s", {"actor":"u", **PAYLOAD})]
    def fail(*args, **kwargs):
        raise ValueError("private driver detail")
    monkeypatch.setattr(importer, "first_sql_import", fail)
    response = client.post(path, json=PAYLOAD)
    assert response.status_code == 500 and response.json() == {"detail":{"code":"persistence_error"}}
    def conflict(*args, **kwargs):
        raise ValueError("sql_first_import_preview_changed")
    monkeypatch.setattr(importer, "first_sql_import", conflict)
    assert client.post(path, json=PAYLOAD).status_code == 409
