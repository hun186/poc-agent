"""Internal SQL refresh contract; synthetic DB-API, no live control DB."""
import json
import pytest

from data_ingestion.requirements import service
from data_ingestion.requirements.models import AcquiredSource, ImportProfileDocument
from data_ingestion.requirements.profile import normalize_rows
from data_ingestion.requirements.store import RequirementStore
from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry, sample_profile, sample_row

SOURCE = {"source_id": "s", "source_type": "sql_query",
          "source_mode": "authoritative_snapshot", "enabled": True,
          "source_config": {"connection_ref": "upstream", "query_ref": "reviewed"},
          "import_profile_id": "p"}
PROFILE = ImportProfileDocument.model_validate(sample_profile("sql_rows"))
VERSION = {"profile_id": "p", "profile_version_id": "pv", "profile_sha256": "a" * 64,
           "status": "approved", "profile": PROFILE}


def acquired(rows):
    return AcquiredSource(rows=rows, source_row_numbers=list(range(1, len(rows) + 1)),
                          source_sha256="b" * 64, source_uri_display="sql:reviewed")


@pytest.mark.parametrize("rows,error", [
    ([], "sql_refresh_empty"),
    ([{}], "sql_refresh_invalid_rows"),
    ([sample_row(DeadlineDT="2026-02-30")], "sql_refresh_invalid_rows"),
    ([sample_row()], None),
])
def test_refresh_reads_after_base_capture_and_never_commits_bad_source(monkeypatch, rows, error):
    calls = []
    class Store:
        def get_source(self, source_id):
            return SOURCE.copy()
        def get_active_profile_version(self, profile_id):
            return VERSION
        def get_requirement_set_for_source(self, source_id):
            calls.append("base")
            return {"active_snapshot_id": "base"}
        def guarded_refresh_candidate(self, source, version, raw, candidate, actor, **kwargs):
            assert calls == ["base", "read"]
            assert kwargs == {"expected_base_snapshot_id": "base"}
            calls.append("commit")
            return {"status": "committed", "snapshot_id": "fresh", "import_run_id": "run-fresh"}
    def read(*args, **kwargs):
        calls.append("read")
        return acquired(rows)
    monkeypatch.setattr(service, "acquire_source", read)
    importer = service.RequirementImportService(Store())
    if error:
        with pytest.raises(ValueError, match=error):
            importer.refresh_sql_source("s", actor="worker")
        assert calls == ["base", "read"]
    else:
        result = importer.refresh_sql_source("s", actor="worker")
        assert result["snapshot_id"] == "fresh" and result["import_run_id"] == "run-fresh"
        assert result["source_id"] == "s" and result["profile_version_id"] == "pv"
        assert result["source_config_sha256"] == service.canonical_sha256(SOURCE["source_config"])
        assert calls == ["base", "read", "commit"]


def test_read_failure_does_not_fall_back_to_old_snapshot(monkeypatch):
    class Store:
        def get_source(self, source_id): return SOURCE.copy()
        def get_active_profile_version(self, profile_id): return VERSION
        def get_requirement_set_for_source(self, source_id): return {"active_snapshot_id": "base"}
    def fail(*args, **kwargs):
        raise RuntimeError("sql_read_error")
    monkeypatch.setattr(service, "acquire_source", fail)
    with pytest.raises(RuntimeError, match="sql_read_error"):
        service.RequirementImportService(Store()).refresh_sql_source("s", actor="worker")


@pytest.mark.parametrize("mode,error", [
    ("snapshot_race", "requirement_input_conflict"),
    ("source_drift", "sql_refresh_source_invalid"),
    ("removal", "sql_refresh_removal_requires_review"),
])
def test_actual_store_refresh_guards_precede_any_mutation(mode, error):
    raw = acquired([sample_row()])
    candidate = normalize_rows(raw.rows, PROFILE, raw.source_row_numbers)
    assert not candidate.has_errors
    # Product ownership checks, approved profile lock, enabled source, base, source config.
    source_config = {"connection_ref": "different", "query_ref": "reviewed"} if mode == "source_drift" else SOURCE["source_config"]
    connection = ScriptedConnection(one=[
        None, None,
        ("p", True, True, "pv", "p", "a"*64, "approved"),
        ("s",), ("set", "newer" if mode == "snapshot_race" else "base"),
        ("sql_query", "authoritative_snapshot", json.dumps(source_config), "p", True),
    ], many=[[("missing-item",)]])
    store = RequirementStore(ScriptedRegistry(connection), "control", schedule_schema="sra_schedule")
    with pytest.raises(ValueError, match=error):
        store.guarded_refresh_candidate(SOURCE, VERSION, raw, candidate, "worker",
                                        expected_base_snapshot_id="base")
    assert connection.commits == 0 and connection.rollbacks == 1 and connection.closed
    assert all(not sql.lstrip().startswith(("INSERT", "UPDATE", "DELETE", "MERGE"))
               for sql, _ in connection.cursor_value.calls)


def test_actual_store_refresh_reuses_unchanged_version_and_publishes_fresh_snapshot():
    raw = acquired([sample_row()])
    candidate = normalize_rows(raw.rows, PROFILE, raw.source_row_numbers)
    row = candidate.rows[0]
    connection = ScriptedConnection(one=[
        None, None,
        ("p", True, True, "pv", "p", "a"*64, "approved"),
        ("s",), ("set", "base"),
        ("sql_query", "authoritative_snapshot", json.dumps(SOURCE["source_config"]), "p", True),
        ("req-existing",),
        ("rv-existing", 1, row.source_updated_at, row.source_payload_hash, row.source_row_hash),
    ], many=[[(row.external_item_id,)]])
    store = RequirementStore(ScriptedRegistry(connection), "control", schedule_schema="sra_schedule")
    result = store.guarded_refresh_candidate(SOURCE, VERSION, raw, candidate, "worker",
                                            expected_base_snapshot_id="base")
    assert result["status"] == "committed" and result["snapshot_id"] != "base"
    assert connection.commits == 1 and connection.rollbacks == 0
    calls = connection.cursor_value.calls
    assert not any(sql.startswith("INSERT") and "[requirement_versions]" in sql for sql, _ in calls)
    assert any(sql.startswith("INSERT") and "[requirement_snapshot_items]" in sql and "rv-existing" in params for sql, params in calls)


@pytest.mark.parametrize(("previous", "current"), [
    ("2026-09-10 18:00:00", None),
    (None, "2026-09-10 18:00:00"),
    ("2026-09-10 18:00:00", "2026-09-09 18:00:00"),
    ("2026-09-10 18:00:00", "2026-09-11 18:00:00"),
])
def test_refresh_saves_deadline_changes_in_new_immutable_versions(previous, current):
    original = normalize_rows([sample_row(DeadlineDT=previous)], PROFILE).rows[0]
    raw = acquired([sample_row(DeadlineDT=current, UPDT="2026-09-05 09:00:00")])
    candidate = normalize_rows(raw.rows, PROFILE, raw.source_row_numbers)
    row = candidate.rows[0]
    connection = ScriptedConnection(one=[
        None, None, ("p", True, True, "pv", "p", "a"*64, "approved"),
        ("s",), ("set", "base"),
        ("sql_query", "authoritative_snapshot", json.dumps(SOURCE["source_config"]), "p", True),
        ("req-existing",),
        ("rv-existing", 1, original.source_updated_at, original.source_payload_hash, original.source_row_hash),
    ], many=[[(row.external_item_id,)]])
    store = RequirementStore(ScriptedRegistry(connection), "control", schedule_schema="sra_schedule")
    result = store.guarded_refresh_candidate(SOURCE, VERSION, raw, candidate, "worker", expected_base_snapshot_id="base")
    assert result["snapshot_id"] != "base" and connection.commits == 1
    writes = [(sql, params) for sql, params in connection.cursor_value.calls if sql.startswith(("INSERT", "UPDATE"))]
    version = next(params for sql, params in writes if sql.startswith("INSERT") and "[requirement_versions]" in sql)
    assert version[2] == 2 and version[6] == row.expires_at and row.expires_at != original.expires_at
    assert not any(sql.startswith("UPDATE") and "[requirement_versions]" in sql for sql, _ in writes)
