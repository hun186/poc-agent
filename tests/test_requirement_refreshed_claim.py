"""Exact-refresh admission transaction tests, not a live SQL or worker test."""
from datetime import datetime, timezone, timedelta
from dataclasses import replace
import json

import pytest

from data_ingestion.requirements.hashing import canonical_sha256
from requirement_scheduler.models import RecurrenceSpec, RefreshedOccurrence, RunPolicy, ScheduleVersionCreate
from requirement_scheduler.store import ScheduleStore
from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
CONFIG = {"connection_ref": "upstream", "query_ref": "reviewed"}
BINDING = RefreshedOccurrence("s", "sv", NOW, NOW, "src", "snap-fresh", "run-fresh",
                              "pv", "a" * 64, canonical_sha256(CONFIG))
RECURRENCE, DIGEST = ScheduleStore.canonical_config(ScheduleVersionCreate("UTC", RecurrenceSpec.validate(
    {"kind": "daily", "local_time": "00:00:00"}), RunPolicy.ALL_ACTIVE, "model"))
DUE = ("s", "sv", NOW, "UTC", RECURRENCE, "all_active", "model", DIGEST)


def claim(connection, binding=BINDING):
    return ScheduleStore(ScriptedRegistry(connection), "control").claim_due(
        now_utc=NOW, actor="worker", expected_refresh=binding)


@pytest.mark.parametrize("mode", ["no_due", "wrong_schedule", "wrong_version", "wrong_due",
                                  "wrong_occurrence", "missing_binding", "config_changed",
                                  "already_materialized", "snapshot_changed"])
def test_refreshed_claim_rejects_drift_without_run_or_advance(mode):
    binding = BINDING
    due = DUE
    if mode == "no_due":
        due = None
    if mode == "wrong_schedule":
        binding = replace(binding, schedule_id="other")
    if mode == "wrong_version":
        binding = replace(binding, schedule_version_id="other")
    if mode == "wrong_due":
        binding = replace(binding, persisted_due=NOW - timedelta(days=1))
    if mode == "wrong_occurrence":
        binding = replace(binding, scheduled_for=NOW - timedelta(days=1))
    config_row = None if mode == "missing_binding" else (json.dumps(
        {"connection_ref": "changed", "query_ref": "reviewed"} if mode == "config_changed" else CONFIG),)
    connection = ScriptedConnection(one=[
        due, None, None, config_row,
        ("existing",) if mode == "already_materialized" else None,
        ("newer",) if mode == "snapshot_changed" else ("snap-fresh",),
    ])
    with pytest.raises(ValueError, match="^sql_refresh_occurrence_conflict$"):
        claim(connection, binding)
    assert connection.commits == 0 and connection.rollbacks == 1 and connection.closed
    assert all(not sql.lstrip().startswith(("INSERT", "UPDATE", "MERGE", "DELETE"))
               for sql, _ in connection.cursor_value.calls)


def test_refreshed_claim_binds_exact_snapshot_and_existing_version_in_same_transaction():
    connection = ScriptedConnection(one=[DUE, None, None, (json.dumps(CONFIG),),
                                         None, ("snap-fresh",), None],
                                    many=[[("req", "rv", 1, 1, None, "ITEM-1")]])
    result = claim(connection)
    assert result["scheduled_for"] == NOW and result["next_run_at"] == NOW + timedelta(days=1)
    assert connection.commits == 1 and connection.rollbacks == 0
    calls = connection.cursor_value.calls
    sql, params = next((s, p) for s, p in calls if "SELECT src.source_config_json" in s)
    assert params == ("s", "src", "pv", "a" * 64, "snap-fresh", "run-fresh")
    for marker in ("UPDLOCK,HOLDLOCK", "ir.status='committed'", "src.enabled=1",
                   "sn.snapshot_id=?", "pv.status='approved'", "ir.rejected_count=0"):
        assert marker in sql
    run = next(p for s, p in calls if s.startswith("INSERT") and "[requirement_batch_runs]" in s)
    assert run[6] == "snap-fresh"
    item = next(p for s, p in calls if s.startswith("INSERT") and "[requirement_batch_run_items]" in s)
    assert item[3] == "rv" and item[6:11] == ("skipped", "missing_deadline", None, "not_selected", False)
    assert any(s.startswith("UPDATE") and "SET next_run_at" in s for s, _ in calls)


def test_refreshed_claim_does_not_bypass_product_ownership():
    connection = ScriptedConnection(one=[DUE, ("product-task",)])
    with pytest.raises(ValueError, match="requirement_product_owned_schedule"):
        claim(connection)
    assert connection.rollbacks == 1 and connection.commits == 0


@pytest.mark.parametrize("near_offset, expected_count", [(1,2),(0,1),(-1,1)])
def test_worker_automatically_claims_fresh_three_item_occurrence(near_offset, expected_count):
    from requirement_scheduler.schedule_worker import RequirementScheduleWorker

    connection = ScriptedConnection(
        one=[(*DUE,"src","sql_query"), None, None, (json.dumps(CONFIG),), None, ("snap-fresh",), None, None, None],
        many=[[("a","va",1,1,NOW+timedelta(seconds=near_offset),"ITEM-A"),
               ("b","vb",1,2,NOW+timedelta(minutes=10),"ITEM-B"),
               ("c","vc",1,3,None,"ITEM-C")]],
    )
    store = ScheduleStore(ScriptedRegistry(connection), "control")
    due_scan = []
    metadata = dict(zip(
        ("schedule_id","active_version_id","next_run_at","timezone","recurrence_json","run_policy","model","config_sha256"), DUE,
    ), source_id="src", source_type="sql_query")
    def query(sql, *params):
        due_scan.append((sql,params))
        return [metadata]
    store._query = query
    class Importer:
        def refresh_sql_source(self, source_id, *, actor):
            assert due_scan and source_id == "src" and actor == "requirement-schedule-worker"
            return {"source_id":"src","status":"committed","snapshot_id":"snap-fresh","import_run_id":"run-fresh",
                    "profile_version_id":"pv","profile_sha256":"a"*64,"source_config_sha256":canonical_sha256(CONFIG)}
    result = RequirementScheduleWorker(store, 1, clock=lambda: NOW, importer=Importer()).run_once()
    assert result["scheduled_for"] == NOW and result["next_run_at"] == NOW + timedelta(days=1)
    calls = connection.cursor_value.calls
    rows = [params for sql,params in calls if sql.startswith("INSERT") and "[requirement_batch_run_items]" in sql]
    assert [row[7] for row in rows] == ["all_active" if expected_count == 2 else "expired_at_selection","all_active","missing_deadline"]
    assert sum(row[6] == "selected" for row in rows) == expected_count and connection.commits == 1
    assert any(sql.startswith("INSERT") and "requirement_schedule_audit_outbox" in sql for sql,_ in calls)


def test_snapshot_only_claim_filters_sql_schedules():
    connection = ScriptedConnection(one=[None])
    store = ScheduleStore(ScriptedRegistry(connection), "control")
    assert store.claim_due(now_utc=NOW, actor="worker") is None
    sql, params = connection.cursor_value.calls[0]
    assert "AND NOT EXISTS" in sql and "src.source_type='sql_query'" in sql and params == (NOW,)
