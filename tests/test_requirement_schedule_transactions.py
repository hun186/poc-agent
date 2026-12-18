from datetime import datetime, timedelta, timezone

import pytest

from requirement_scheduler.models import RecurrenceSpec, RunPolicy, ScheduleVersionCreate, TriggerIdentity
from requirement_scheduler.store import ScheduleStore

NOW = datetime(2026, 9, 5, tzinfo=timezone.utc)
RECURRENCE = RecurrenceSpec.validate({"kind": "daily", "local_time": "00:00:00"})


def version_columns(policy, common_instruction=None):
    config = ScheduleVersionCreate("UTC", RECURRENCE, policy, "model", common_instruction)
    encoded, digest = ScheduleStore.canonical_config(config)
    return (config.timezone, encoded, config.model, digest)


class TxConnection:
    def __init__(self, *, fail_marker=None, snapshot="snap-1", checkpoints=None, deadline=NOW + timedelta(days=1)):
        self.fail_marker=fail_marker; self.snapshot=snapshot; self.checkpoints=checkpoints or {}
        self.pending_runs=[]; self.pending_items=[]; self.pending_checkpoints={}; self.committed_runs=[]; self.committed_items=[]; self.committed_checkpoints={}
        self.current=None; self.description=[]; self.rollbacks=0; self.deadline=deadline; self.audits=[]
    def cursor(self): return self
    def execute(self, sql, *params):
        if self.fail_marker and self.fail_marker in sql: raise RuntimeError("injected transaction failure")
        if "SELECT active_version_id" in sql: self.current=("sv-1",)
        elif "SELECT run_policy,status" in sql: self.current=("changed_only","approved", *version_columns(RunPolicy.CHANGED_ONLY))
        elif "SELECT src.source_type" in sql: self.current=("manual_upload",)
        elif "SELECT batch_run_id" in sql: self.current=None
        elif "SELECT active_snapshot_id" in sql: self.current=(self.snapshot,) if self.snapshot else None
        elif "SELECT i.requirement_id" in sql:
            self.current=[("internal-1","rv-2",2,9,self.deadline,"EXTERNAL-99")]
        elif "SELECT last_seen_requirement_version_id" in sql:
            self.current=self.checkpoints.get(params[1])
        elif "SELECT execution_state,COUNT(*)" in sql:
            assert "selection_status='selected'" in sql and "GROUP BY execution_state" in sql
            counts = {}
            for item in self.pending_items:
                if item[1] == params[0] and item[6] == "selected":
                    counts[item[9]] = counts.get(item[9], 0) + 1
            self.current = list(counts.items())
        elif "UPDATE [sra_schedule].[requirement_batch_runs] SET success_count" in sql:
            self.terminal_update = params
        elif "INSERT INTO [sra_schedule].[requirement_batch_runs]" in sql: self.pending_runs.append(params)
        elif "INSERT INTO [sra_schedule].[requirement_batch_run_items]" in sql: self.pending_items.append(params)
        elif "INSERT INTO [sra_schedule].[requirement_schedule_audit_outbox]" in sql: self.audits.append(params)
        elif "MERGE [sra_schedule].[requirement_schedule_item_state]" in sql: self.pending_checkpoints[params[1]]=(params[2],params[3])
        return self
    def fetchone(self): return self.current if not isinstance(self.current,list) else (self.current.pop(0) if self.current else None)
    def fetchall(self): return list(self.current or [])
    def commit(self):
        self.committed_runs += self.pending_runs; self.committed_items += self.pending_items; self.committed_checkpoints.update(self.pending_checkpoints)
        self.pending_runs=[]; self.pending_items=[]; self.pending_checkpoints={}
    def rollback(self): self.rollbacks+=1; self.pending_runs=[]; self.pending_items=[]; self.pending_checkpoints={}
    def close(self): pass


class Registry:
    def __init__(self, connections): self.connections=list(connections)
    def open_named_connection(self, _): return self.connections.pop(0)


def test_materialization_binds_snapshot_version_external_identity_and_checkpoint_atomically():
    connection=TxConnection(); store=ScheduleStore(Registry([connection]),"db")
    result=store.materialize_run(schedule_id="s",trigger=TriggerIdentity("scheduled",NOW),now_utc=NOW,actor="worker")
    assert result.run["snapshot_id"]=="snap-1" and result.run["schedule_version_id"]=="sv-1"
    assert result.run["phase1a_batch_id"] == "reqrun-" + result.run["batch_run_id"]
    assert result.items[0]["requirement_id"]=="internal-1" and result.items[0]["requirement_version_id"]=="rv-2"
    assert result.items[0]["requirement_version_number"]==2 and result.items[0]["source_order"]==9
    assert result.items[0]["phase1a_task_id"]=="EXTERNAL-99"
    assert connection.committed_checkpoints=={"internal-1":("rv-2",2)}


def test_changed_only_uses_preupdate_checkpoint_and_no_snapshot_is_blocked():
    unchanged=TxConnection(checkpoints={"internal-1":("rv-2",2,None,None)})
    result=ScheduleStore(Registry([unchanged]),"db").materialize_run(schedule_id="s",trigger=TriggerIdentity("scheduled",NOW),now_utc=NOW,actor="w")
    assert result.run["selected_count"]==0 and result.items[0]["selection_reason"]=="unchanged_since_seen"
    assert result.run["state"] == "completed"
    assert unchanged.terminal_update[:4] == (0, 0, "completed", 0)
    assert unchanged.terminal_update[-1] == result.run["batch_run_id"]
    empty=TxConnection(snapshot=None)
    blocked=ScheduleStore(Registry([empty]),"db").materialize_run(schedule_id="s",trigger=TriggerIdentity("scheduled",NOW),now_utc=NOW,actor="w")
    assert blocked.run["state"]=="blocked_no_snapshot" and blocked.run["phase1a_batch_id"] == "reqrun-" + blocked.run["batch_run_id"]


@pytest.mark.parametrize("marker", ["requirement_batch_runs]", "requirement_batch_run_items]", "MERGE [sra_schedule]"])
def test_materialization_failure_rolls_back_all_evidence(marker):
    connection=TxConnection(fail_marker=marker)
    with pytest.raises(RuntimeError, match="persistence_error"):
        ScheduleStore(Registry([connection]),"db").materialize_run(schedule_id="s",trigger=TriggerIdentity("scheduled",NOW),now_utc=NOW,actor="w")
    assert connection.rollbacks==1 and connection.committed_runs==[] and connection.committed_items==[] and connection.committed_checkpoints=={}

class RaceConnection:
    def __init__(self, reread=False, unrelated=False): self.reread=reread; self.unrelated=unrelated; self.current=None; self.rollbacks=0
    def cursor(self): return self
    def execute(self, sql, *params):
        if self.reread:
            self.current=("br-first",) if "SELECT batch_run_id" in sql else (datetime(2026,9,6,tzinfo=timezone.utc),)
        elif "SELECT TOP 1" in sql:
            timezone_name, recurrence, model, digest = version_columns(RunPolicy.ALL_ACTIVE)
            self.current=("s","sv-1",NOW,timezone_name,recurrence,"all_active",model,digest)
        elif "SELECT batch_run_id" in sql: self.current=None
        elif "SELECT active_snapshot_id" in sql: self.current=None
        elif "INSERT INTO" in sql:
            if self.unrelated: raise RuntimeError("40001 deadlock victim")
            raise RuntimeError("23000 2601 UX_schedule_run_scheduled duplicate key")
        return self
    def fetchone(self): return self.current
    def fetchall(self): return []
    def commit(self): pass
    def rollback(self): self.rollbacks+=1
    def close(self): pass


def test_due_duplicate_race_rereads_first_canonical_run_and_next_time():
    loser=RaceConnection(); reader=RaceConnection(reread=True)
    result=ScheduleStore(Registry([loser,reader]),"db").claim_due(now_utc=NOW,actor="worker")
    assert loser.rollbacks==1 and result["batch_run_id"]=="br-first"
    assert result["next_run_at"]==datetime(2026,9,6,tzinfo=timezone.utc)


def test_due_claim_does_not_swallow_unrelated_database_failure():
    loser=RaceConnection(unrelated=True)
    with pytest.raises(RuntimeError,match="persistence_error"):
        ScheduleStore(Registry([loser]),"db").claim_due(now_utc=NOW,actor="worker")

def test_reviewed_sql_schedule_draft_checks_source_snapshot_and_only_creates_disabled_schedule(monkeypatch):
    from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry
    connection = ScriptedConnection(one=[None,None,("src","sql_query","authoritative_snapshot",True),
                                         ("set","src","snap"),("snap","set")])
    store = ScheduleStore(ScriptedRegistry(connection),"control")
    monkeypatch.setattr(store,"_drain_best_effort",lambda: None)
    result = store.create_reviewed_sql_schedule_draft(name="nightly",requirement_set_id="set",
                                                      source_id="src",snapshot_id="snap",actor="u")
    assert result["enabled"] is False and result["active_version_id"] is None and result["next_run_at"] is None
    calls = connection.cursor_value.calls
    assert "requirement_product_tasks" in calls[0][0] and "requirement_product_requests" in calls[1][0]
    assert "UPDLOCK,HOLDLOCK" in calls[2][0] and "UPDLOCK,HOLDLOCK" in calls[3][0]
    assert "requirement_set_snapshots" in calls[4][0]
    assert "requirement_set_id=? AND name=?" in calls[5][0]
    assert calls[5][1] == ("set", "nightly")
    assert "requirement_schedules" in calls[6][0] and "0,NULL,NULL" in calls[6][0]
    assert not any("requirement_batch_runs" in sql or "requirement_schedule_versions" in sql for sql,_ in calls)
    assert connection.commits == 1 and connection.rollbacks == 0 and connection.closed


@pytest.mark.parametrize("rows,code",[
    ([("task",)],"requirement_product_owned_source"),
    ([None,("request",)],"requirement_product_owned_source"),
    ([None,None,("src","sql_query","authoritative_snapshot",False)],"schedule_draft_set_ineligible"),
    ([None,None,("src","sql_query","authoritative_snapshot",True),("set","src","other")],"schedule_draft_set_changed"),
    ([None,None,("src","sql_query","authoritative_snapshot",True),("set","src","snap"),("snap","other")],"schedule_draft_set_changed"),
    ([None,None,("src","sql_query","authoritative_snapshot",True),("set","src","snap"),("snap","set"),("existing",)],"schedule_draft_name_exists"),
])
def test_reviewed_sql_schedule_draft_rejects_without_writes(rows,code):
    from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry
    connection=ScriptedConnection(one=rows)
    store=ScheduleStore(ScriptedRegistry(connection),"control")
    with pytest.raises(ValueError,match=code):
        store.create_reviewed_sql_schedule_draft(name="n",requirement_set_id="set",source_id="src",snapshot_id="snap",actor="u")
    assert connection.commits == 0 and connection.rollbacks == 1 and connection.closed
    assert not any("INSERT INTO" in sql for sql,_ in connection.cursor_value.calls)

def test_reviewed_version_draft_locks_basis_and_only_inserts_draft(monkeypatch):
    from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry
    from requirement_scheduler.models import RecurrenceSpec, RunPolicy, ScheduleVersionCreate
    conn=ScriptedConnection(one=[None,None,("s","set",False,None),(1,)])
    store=ScheduleStore(ScriptedRegistry(conn),"control")
    monkeypatch.setattr(store,"_drain_best_effort",lambda:None)
    config=ScheduleVersionCreate("Asia/Taipei",RecurrenceSpec.validate({"kind":"daily","local_time":"08:00:00"}),RunPolicy.ALL_ACTIVE,"m")
    result=store.guarded_create_reviewed_draft_version(schedule_id="s",config=config,actor="u",
        requirement_set_id="set",expected_active_version_id=None,latest_version_number=0)
    assert result["status"]=="draft" and result["version_number"]==1
    calls=conn.cursor_value.calls
    assert "requirement_product_tasks" in calls[0][0] and "requirement_product_requests" in calls[1][0]
    assert "UPDLOCK,HOLDLOCK" in calls[2][0] and "UPDLOCK,HOLDLOCK" in calls[3][0]
    assert "requirement_schedule_versions" in calls[4][0] and "'draft'" in calls[4][0]
    assert not any("UPDATE " in sql or "requirement_batch_runs" in sql for sql,_ in calls)
    assert conn.commits==1 and conn.rollbacks==0


@pytest.mark.parametrize("rows,code",[
    ([("task",)],"requirement_product_owned_schedule"),
    ([None,None,("s","set",True,None)],"schedule_draft_version_changed"),
    ([None,None,("s","other",False,None)],"schedule_draft_version_changed"),
    ([None,None,("s","set",False,"active")],"schedule_draft_version_changed"),
    ([None,None,("s","set",False,None),(2,)],"schedule_draft_version_changed"),
])
def test_reviewed_version_draft_rejects_stale_or_owned_basis(rows,code):
    from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry
    from requirement_scheduler.models import RecurrenceSpec, RunPolicy, ScheduleVersionCreate
    conn=ScriptedConnection(one=rows);store=ScheduleStore(ScriptedRegistry(conn),"control")
    config=ScheduleVersionCreate("Asia/Taipei",RecurrenceSpec.validate({"kind":"daily","local_time":"08:00:00"}),RunPolicy.ALL_ACTIVE,"m")
    with pytest.raises(ValueError,match=code):
        store.guarded_create_reviewed_draft_version(schedule_id="s",config=config,actor="u",requirement_set_id="set",
            expected_active_version_id=None,latest_version_number=0)
    assert conn.commits==0 and conn.rollbacks==1
    assert not any("INSERT INTO" in sql for sql,_ in conn.cursor_value.calls)

def _reviewed_approval_version():
    from requirement_scheduler.models import RecurrenceSpec, RunPolicy, ScheduleVersionCreate
    config=ScheduleVersionCreate("Asia/Taipei",RecurrenceSpec.validate({"kind":"daily","local_time":"08:00:00"}),RunPolicy.ALL_ACTIVE,"m")
    encoded,digest=ScheduleStore.canonical_config(config)
    return (1,"draft",config.timezone,encoded,config.run_policy.value,config.model,digest)


@pytest.mark.parametrize("action", ["draft", "approve"])
def test_guided_version_write_rejects_sql_snapshot_drift_under_lock(action):
    from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry

    version = _reviewed_approval_version()
    schedule = [("s", "set", False, None)] if action == "draft" else [(False, None, None, "set"), version]
    rows = [None, None, *schedule, None, None, ("src", "sql_query", "authoritative_snapshot", True),
            ("set", "src", "new-snapshot")]
    connection = ScriptedConnection(one=rows)
    store = ScheduleStore(ScriptedRegistry(connection), "control")
    with pytest.raises(ValueError, match="schedule_draft_set_changed"):
        if action == "draft":
            store.guarded_create_reviewed_draft_version(
                schedule_id="s", config=store._validate_persisted_config(*version[2:]), actor="u",
                requirement_set_id="set", expected_active_version_id=None, latest_version_number=0,
                sql_snapshot=("src", "old-snapshot"),
            )
        else:
            store.guarded_approve_reviewed_version(
                schedule_id="s", schedule_version_id="v", config_sha256=version[-1],
                expected_active_version_id=None, actor="u", now_utc=NOW, sql_snapshot=("src", "old-snapshot"),
            )
    assert connection.commits == 0 and connection.rollbacks == 1
    assert not any(sql.startswith(("UPDATE ", "INSERT ")) for sql, _ in connection.cursor_value.calls)


def test_guided_approval_rejects_draft_superseded_since_review():
    from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry

    version = _reviewed_approval_version()
    connection = ScriptedConnection(one=[
        None, None, (False, None, None, "set"), version, None, None,
        ("src", "sql_query", "authoritative_snapshot", True), ("set", "src", "snap"), ("snap", "set"), (2,),
    ])
    store = ScheduleStore(ScriptedRegistry(connection), "control")
    with pytest.raises(ValueError, match="schedule_approval_changed"):
        store.guarded_approve_reviewed_version(
            schedule_id="s", schedule_version_id="v", config_sha256=version[-1],
            expected_active_version_id=None, actor="u", now_utc=NOW, sql_snapshot=("src", "snap"),
        )
    assert connection.commits == 0 and connection.rollbacks == 1
    assert not any(sql.startswith(("UPDATE ", "INSERT ")) for sql, _ in connection.cursor_value.calls)


def test_reviewed_schedule_approval_locks_and_keeps_schedule_disabled(monkeypatch):
    from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry
    version=_reviewed_approval_version()
    conn=ScriptedConnection(one=[None,None,(False,"old",None),version])
    store=ScheduleStore(ScriptedRegistry(conn),"control")
    monkeypatch.setattr(store,"_drain_best_effort",lambda:None)
    result=store.guarded_approve_reviewed_version(schedule_id="s",schedule_version_id="v",
        config_sha256=version[-1],expected_active_version_id="old",actor="u",now_utc=NOW)
    assert result["status"]=="approved" and result["enabled"] is False and result["next_run_at"] is None
    calls=conn.cursor_value.calls
    assert "requirement_product_tasks" in calls[0][0] and "requirement_product_requests" in calls[1][0]
    assert "UPDLOCK,HOLDLOCK" in calls[2][0] and "UPDLOCK,HOLDLOCK" in calls[3][0]
    assert "status='retired'" in calls[4][0] and "status='approved'" in calls[5][0]
    assert "active_version_id=?,next_run_at=?" in calls[6][0] and calls[6][1][1] is None
    assert conn.commits==1 and conn.rollbacks==0
    assert not any("requirement_batch_runs" in sql for sql,_ in calls)


@pytest.mark.parametrize("case,code",[("owned","requirement_product_owned_schedule"),("enabled","schedule_approval_changed"),
    ("active","schedule_approval_changed"),("due","schedule_approval_changed"),("digest","schedule_approval_changed"),
    ("status","schedule_approval_changed"),("corrupt","recurrence_invalid")])
def test_reviewed_schedule_approval_rejects_changed_or_corrupt_basis(case,code):
    from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry
    version=_reviewed_approval_version();digest=version[-1]
    rows=[None,None,(False,None,None),version]
    if case=="owned":rows[0]=("task",)
    if case=="enabled":rows[2]=(True,None,None)
    if case=="active":rows[2]=(False,"other",None)
    if case=="due":rows[2]=(False,None,NOW)
    if case=="digest":digest="a"*64
    if case=="status":rows[3]=(version[0],"approved",*version[2:])
    if case=="corrupt":rows[3]=(*version[:3],"{}",*version[4:])
    conn=ScriptedConnection(one=rows);store=ScheduleStore(ScriptedRegistry(conn),"control")
    with pytest.raises(ValueError,match=code):
        store.guarded_approve_reviewed_version(schedule_id="s",schedule_version_id="v",
            config_sha256=digest,expected_active_version_id=None,actor="u",now_utc=NOW)
    assert conn.commits==0 and conn.rollbacks==1 and not any("UPDATE " in sql for sql,_ in conn.cursor_value.calls)

def _schedule_enable_rows():
    import json
    from data_ingestion.requirements.models import ImportProfileDocument
    from data_ingestion.requirements.hashing import canonical_sha256
    from tests.requirement_test_support import sample_profile
    version=_reviewed_approval_version()
    doc=ImportProfileDocument.model_validate(sample_profile("sql_rows")).model_dump(mode="json")
    profile=("{}", "p","p",True,"pv","pv","p","sql_rows","authoritative_snapshot",json.dumps(doc),canonical_sha256(doc),"approved")
    profile=(json.dumps({"connection_ref":"upstream","query_ref":"reviewed"}),*profile[1:])
    return [None,None,("s","nightly","set",False,"v",None),
            ("v",version[0],"approved",*version[2:]),("src","snap"),
            None,None,("src","sql_query","authoritative_snapshot",True),("set","src","snap"),("snap","set"),profile]


class _ScheduleEnableRegistry(Registry):
    def __init__(self,connections,query_connection="upstream"):
        super().__init__(connections);self.query_connection=query_connection;self.validated=[]
    def query(self,ref):
        assert ref=="reviewed";return {"connection_ref":self.query_connection,"sql":"SELECT fixture"}
    def validate_named_connection(self,ref):self.validated.append(ref)


def test_reviewed_schedule_enable_rechecks_digest_and_sets_next_due_only(monkeypatch):
    from tests.requirement_test_support import ScriptedConnection
    members = [[("item", "version", 1, 1, NOW + timedelta(days=2), "ext")]]
    read=ScriptedConnection(one=_schedule_enable_rows(),many=members)
    write=ScriptedConnection(one=_schedule_enable_rows(),many=members)
    monkeypatch.setattr("requirement_scheduler.store._now", lambda: NOW)
    registry=_ScheduleEnableRegistry([read,write]);store=ScheduleStore(registry,"control")
    monkeypatch.setattr(store,"_drain_best_effort",lambda:None)
    review=store.review_sql_schedule_enable("s")
    assert read.commits==0 and read.rollbacks==1 and review["enabled"] is False
    result=store.guarded_enable_reviewed_sql_schedule(schedule_id="s",review_sha256=review["review_sha256"],actor="u",now_utc=NOW)
    assert result["enabled"] is True and result["next_run_at"]>NOW and result["schedule_version_id"]=="v"
    assert write.commits==1 and write.rollbacks==0 and registry.validated==["upstream","upstream"]
    calls=write.cursor_value.calls
    assert "SET enabled=1,next_run_at=?" in calls[-2][0]
    assert not any("requirement_batch_runs" in sql or "requirement_schedule_versions] SET" in sql for sql,_ in calls)


@pytest.mark.parametrize("case,code",[("schedule_owned","requirement_product_owned_schedule"),("enabled","schedule_enable_ineligible"),
    ("unapproved","schedule_enable_ineligible"),("source_owned","requirement_product_owned_source"),("snapshot_changed","schedule_draft_set_changed"),
    ("profile_disabled","schedule_enable_ineligible"),("registry","schedule_enable_registry_invalid"),("digest","schedule_enable_changed")])
def test_reviewed_schedule_enable_rejects_ineligible_or_stale(case,code):
    from tests.requirement_test_support import ScriptedConnection
    rows=_schedule_enable_rows()
    if case=="schedule_owned":rows[0]=("task",)
    if case=="enabled":rows[2]=(*rows[2][:3],True,*rows[2][4:])
    if case=="unapproved":rows[3]=(*rows[3][:2],"draft",*rows[3][3:])
    if case=="source_owned":rows[5]=("task",)
    if case=="snapshot_changed":rows[8]=("set","src","other")
    if case=="profile_disabled":rows[10]=(*rows[10][:3],False,*rows[10][4:])
    conn=ScriptedConnection(one=rows);store=ScheduleStore(_ScheduleEnableRegistry([conn],query_connection="other" if case=="registry" else "upstream"),"control")
    with pytest.raises(ValueError,match=code):
        store.guarded_enable_reviewed_sql_schedule(schedule_id="s",review_sha256="a"*64,actor="u",now_utc=NOW)
    assert conn.commits==0 and conn.rollbacks==1 and not any("UPDATE " in sql for sql,_ in conn.cursor_value.calls)

@pytest.mark.parametrize("rename",[False,True])
def test_reviewed_maintenance_changes_only_schedule_and_audit(rename,monkeypatch):
    from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry
    conn=ScriptedConnection(one=[None,None,("s","set","old",not rename,"v",None if rename else NOW)])
    store=ScheduleStore(ScriptedRegistry(conn),"control")
    monkeypatch.setattr(store,"_drain_best_effort",lambda:None)
    result=store.guarded_reviewed_maintenance(schedule_id="s",requirement_set_id="set",expected_name="old",
        expected_active_version_id="v",actor="u",now_utc=NOW,new_name="new" if rename else None)
    assert result=={"schedule_id":"s","requirement_set_id":"set","name":"new" if rename else "old",
                    "enabled":False,"active_version_id":"v","next_run_at":None}
    calls=conn.cursor_value.calls
    assert "requirement_product_tasks" in calls[0][0] and "requirement_product_requests" in calls[1][0]
    assert "UPDLOCK,HOLDLOCK" in calls[2][0]
    assert ("SET name=?" if rename else "SET enabled=0,next_run_at=NULL") in calls[3][0]
    assert not any("requirement_batch_runs" in sql or "requirement_schedule_versions" in sql for sql,_ in calls)
    assert conn.commits==1 and conn.rollbacks==0


@pytest.mark.parametrize("rows,new_name,code",[
    ([("task",)],None,"requirement_product_owned_schedule"),
    ([None,("request",)],"new","requirement_product_owned_schedule"),
    ([None,None,("s","other","old",True,"v",NOW)],None,"schedule_maintenance_changed"),
    ([None,None,("s","set","changed",True,"v",NOW)],None,"schedule_maintenance_changed"),
    ([None,None,("s","set","old",True,"other",NOW)],None,"schedule_maintenance_changed"),
    ([None,None,("s","set","old",False,"v",None)],None,"schedule_maintenance_changed"),
    ([None,None,("s","set","old",True,"v",NOW)],"new","schedule_maintenance_changed"),
    ([None,None,("s","set","old",False,"v",NOW)],"new","schedule_maintenance_changed"),
])
def test_reviewed_maintenance_rejects_stale_or_owned(rows,new_name,code):
    from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry
    conn=ScriptedConnection(one=rows);store=ScheduleStore(ScriptedRegistry(conn),"control")
    with pytest.raises(ValueError,match=code):
        store.guarded_reviewed_maintenance(schedule_id="s",requirement_set_id="set",expected_name="old",
            expected_active_version_id="v",actor="u",now_utc=NOW,new_name=new_name)
    assert conn.commits==0 and conn.rollbacks==1 and not any("UPDATE " in sql for sql,_ in conn.cursor_value.calls)


def test_missing_deadline_is_distinct_from_expiry_and_manual_still_runs_once():
    scheduled = TxConnection(deadline=None)
    store = ScheduleStore(Registry([scheduled]), "db")
    run = store.materialize_run(schedule_id="s", trigger=TriggerIdentity("scheduled", NOW),
                                now_utc=NOW, actor="worker")
    assert run.run["state"] == "completed"
    assert run.run["selection_counts"] == dict(eligible_count=0, missing_deadline_count=1, expired_count=0, selected_count=0)
    item = run.items[0]
    assert item["selection_reason"] == "missing_deadline" and item["expired_at_selection"] is False
    assert item["phase1a_task_id"] is None and scheduled.audits[0][1] == "requirement_schedule.occurrence_selected"

    manual = ScheduleStore(Registry([TxConnection(deadline=None)]), "db").materialize_run(
        schedule_id="s", trigger=TriggerIdentity("manual", trigger_request_id="explicit"),
        now_utc=NOW, actor="operator",
    )
    assert manual.run["selected_count"] == 1


def test_enable_review_with_zero_selected_blocks_enable(monkeypatch):
    from tests.requirement_test_support import ScriptedConnection
    members = [[("item", "version", 1, 1, None, "ext")]]
    read = ScriptedConnection(one=_schedule_enable_rows(), many=members)
    write = ScriptedConnection(one=_schedule_enable_rows(), many=members)
    store = ScheduleStore(_ScheduleEnableRegistry([read, write]), "control")
    monkeypatch.setattr("requirement_scheduler.store._now", lambda: NOW)
    review = store.review_sql_schedule_enable("s")
    assert review["selection_counts"]["missing_deadline_count"] == 1
    with pytest.raises(ValueError, match="schedule_no_selectable_occurrence"):
        store.guarded_enable_reviewed_sql_schedule(
            schedule_id="s", review_sha256=review["review_sha256"], actor="u", now_utc=NOW,
        )
    assert write.commits == 0


def test_version_preview_reads_blocked_schema_without_arming_it():
    from tests.requirement_test_support import ScriptedConnection
    clock, recurrence, model, digest = version_columns(RunPolicy.ALL_ACTIVE, "review only")
    conn = ScriptedConnection(one=[None,None,("set",),(clock,recurrence,"all_active",model,digest),
                                   None,None,("src","sql_query","authoritative_snapshot",True),
                                   ("set","src","snap"),("snap","set"),None,None,None],
                              many=[[("a","va",1,1,NOW+timedelta(days=1),"A"),
                                     ("b","vb",1,2,NOW+timedelta(days=2),"B"),("c","vc",1,3,None,"C")]])
    review = ScheduleStore(Registry([conn]), "db").preview_sql_schedule_selection(
        schedule_id="s", schedule_version_id="v", source_id="src", snapshot_id="snap", now_utc=NOW,
    )
    assert review["selection_counts"] == dict(eligible_count=1, missing_deadline_count=1, expired_count=1, selected_count=1)
    assert review["config_sha256"] == digest and review["snapshot_id"] == "snap"
    assert conn.commits == 0 and conn.rollbacks == 1 and conn.closed
