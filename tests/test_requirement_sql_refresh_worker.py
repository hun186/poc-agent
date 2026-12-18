"""Default-off source-refresh worker, targeted claim, bounded scan regression."""
from datetime import timedelta
from dataclasses import replace
import json
import pytest

from requirement_scheduler.models import DueOccurrence
from requirement_scheduler.schedule_worker import RequirementScheduleWorker, parse_sql_refresh_enabled
from requirement_scheduler import cli
from requirement_scheduler.store import ScheduleStore
from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry
from tests.test_requirement_refreshed_claim import BINDING, CONFIG, DUE, NOW

SQL = DueOccurrence("s", "sv", NOW, NOW, "src", "sql_query")
EXCEL = DueOccurrence("e", "ev", NOW, NOW, "excel", "manual_upload")


class WorkerStore:
    def __init__(self, pages, fail=None):
        self.pages = iter(pages)
        self.scans = []
        self.claims = []
        self.fail = fail
    def list_due_occurrences(self, **kwargs):
        self.scans.append(kwargs)
        return next(self.pages, ())
    def claim_due(self, **kwargs):
        self.claims.append(kwargs)
        if self.fail and kwargs["expected_due"] == SQL:
            raise ValueError(self.fail)
        return {"batch_run_id": kwargs["expected_due"].schedule_id}


class Importer:
    def __init__(self, error=None):
        self.calls = []
        self.error = error
    def refresh_sql_source(self, source_id, *, actor):
        self.calls.append(source_id)
        if self.error:
            raise self.error
        return {"status": "committed", "source_id": source_id,
                "snapshot_id": BINDING.snapshot_id, "import_run_id": BINDING.import_run_id,
                "profile_version_id": BINDING.profile_version_id,
                "profile_sha256": BINDING.profile_sha256,
                "source_config_sha256": BINDING.source_config_sha256}


def worker(store, importer):
    return RequirementScheduleWorker(store, 2, clock=lambda: NOW, importer=importer)


@pytest.mark.parametrize("error", [None, RuntimeError("sql_read_error"),
    ValueError("sql_refresh_empty"), ValueError("sql_refresh_removal_requires_review")])
def test_sql_refresh_failure_never_claims_old_input_and_excel_continues(error):
    store = WorkerStore([(SQL, EXCEL)])
    importer = Importer(error)
    result = worker(store, importer).run_once()
    assert importer.calls == ["src"]
    assert len(store.claims) == 1
    if error is None:
        assert result == {"batch_run_id": "s"}
        assert store.claims[0]["expected_refresh"] == BINDING
        assert store.claims[0]["expected_due"] == SQL
    else:
        assert result == {"batch_run_id": "e"}
        assert store.claims[0]["expected_due"] == EXCEL
        assert store.claims[0]["expected_refresh"] is None


def test_conflicted_sql_claim_does_not_fall_back_and_later_schedule_runs():
    store = WorkerStore([(SQL, EXCEL)], fail="sql_refresh_occurrence_conflict")
    assert worker(store, Importer()).run_once() == {"batch_run_id": "e"}
    assert [x["expected_due"] for x in store.claims] == [SQL, EXCEL]
    assert store.claims[0]["expected_refresh"] == BINDING


def test_failed_page_advances_scan_and_wraps_without_starvation():
    store = WorkerStore([(SQL,), (EXCEL,), ()])
    w = worker(store, Importer(RuntimeError("sql_read_error")))
    with pytest.raises(RuntimeError, match="^sql_refresh_deferred$"):
        w.run_once()
    assert w.run_once() == {"batch_run_id": "e"}
    assert w.run_once() is None and w._after is None
    assert [x["after"] for x in store.scans] == [None, (NOW, "s"), (NOW, "e")]


def test_unexpected_error_not_swallowed():
    store = WorkerStore([(SQL, EXCEL)])
    with pytest.raises(RuntimeError, match="persistence_error"):
        worker(store, Importer(RuntimeError("persistence_error"))).run_once()
    assert not store.claims


def test_flag_default_off_and_invalid_rejected(monkeypatch):
    monkeypatch.delenv("REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED", raising=False)
    assert not parse_sql_refresh_enabled()
    monkeypatch.setenv("REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED", "true")
    assert parse_sql_refresh_enabled()
    monkeypatch.delenv("REQUIREMENT_SOURCE_CONFIG_FILE", raising=False)
    with pytest.raises(ValueError, match="schedule_worker_config_invalid"):
        cli.build_schedule_worker_from_env()
    monkeypatch.setenv("REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED", "maybe")
    with pytest.raises(ValueError, match="schedule_worker_config_invalid"):
        parse_sql_refresh_enabled()


def test_targeted_sql_cannot_claim_without_exact_refresh():
    connection = ScriptedConnection(one=[(*DUE, "src", "sql_query")])
    store = ScheduleStore(ScriptedRegistry(connection), "control")
    with pytest.raises(ValueError, match="sql_refresh_occurrence_conflict"):
        store.claim_due(now_utc=NOW, actor="worker", expected_due=SQL)
    assert connection.rollbacks == 1 and connection.commits == 0


def test_targeted_excel_rejects_source_drift_to_sql():
    connection = ScriptedConnection(one=[(*DUE, "src", "sql_query")])
    store = ScheduleStore(ScriptedRegistry(connection), "control")
    with pytest.raises(ValueError, match="sql_refresh_occurrence_conflict"):
        store.claim_due(now_utc=NOW, actor="worker", expected_due=replace(SQL, source_type="manual_upload"))
    assert connection.rollbacks == 1


def test_targeted_sql_claim_uses_exact_snapshot_not_first_due():
    connection = ScriptedConnection(one=[(*DUE, "src", "sql_query"), None, None,
        (json.dumps(CONFIG),), None, ("snap-fresh",), None],
        many=[[("req", "rv", 1, 1, None, "ITEM-1")]])
    store = ScheduleStore(ScriptedRegistry(connection), "control")
    result = store.claim_due(now_utc=NOW, actor="worker", expected_due=SQL, expected_refresh=BINDING)
    first_sql, first_params = connection.cursor_value.calls[0]
    assert "AND s.schedule_id=?" in first_sql and first_params == (NOW, "s")
    assert result["schedule_id"] == "s" and connection.commits == 1


def test_scan_keyset_order_and_limit(monkeypatch):
    store = ScheduleStore(None, "control")
    def query(sql, *params):
        assert "TOP 8" in sql and "ORDER BY s.next_run_at,s.schedule_id" in sql
        assert "s.next_run_at>? OR (s.next_run_at=? AND s.schedule_id>?)" in sql
        assert params == (NOW, NOW - timedelta(days=1), NOW - timedelta(days=1), "old")
        return [{"schedule_id": "s", "active_version_id": "sv", "next_run_at": NOW,
                 "timezone": "UTC", "recurrence_json": DUE[4], "source_id": "src", "source_type": "sql_query",
                 "run_policy": DUE[5], "model": DUE[6], "config_sha256": DUE[7]}]
    monkeypatch.setattr(store, "_query", query)
    assert store.list_due_occurrences(now_utc=NOW, after=(NOW - timedelta(days=1), "old")) == (SQL,)
