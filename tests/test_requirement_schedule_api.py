from datetime import datetime, timezone
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers.editor_dependencies import current_user
from api.services.auth_store import AuthUser
from requirement_scheduler.service import ScheduleService
from requirement_scheduler.models import MaterializedRun
from sra_api.routers.requirement_schedules import router, schedule_service


class Store:
    def __init__(self): self.data = {}; self.version = 0; self.product_owned = False
    def list_schedules(self, **filters):
        rows = list(self.data.values())
        if filters.get("enabled") is not None: rows = [row for row in rows if row["enabled"] == filters["enabled"]]
        if filters.get("requirement_set_id") is not None: rows = [row for row in rows if row["requirement_set_id"] == filters["requirement_set_id"]]
        return rows[filters.get("offset", 0):][:filters.get("limit", 50)]
    def get_schedule(self, sid):
        if sid not in self.data: raise KeyError("schedule_not_found")
        return self.data[sid]
    def create_schedule(self, name, requirement_set_id, actor):
        self.data["s"] = {"schedule_id":"s","name":name,"requirement_set_id":requirement_set_id,"enabled":False,"next_run_at":None}; return self.data["s"]
    def rename_schedule(self, sid, name, actor): self.data[sid]["name"] = name; return self.data[sid]
    def guarded_rename_schedule(self, sid, name, actor):
        if self.product_owned: raise ValueError("requirement_product_owned_schedule")
        return self.rename_schedule(sid, name, actor)
    def create_version(self, schedule_id, config, actor): self.version += 1; return {"schedule_version_id":f"v{self.version}","version_number":self.version,"status":"draft"}
    def guarded_create_version(self, schedule_id, config, actor):
        if self.product_owned: raise ValueError("requirement_product_owned_schedule")
        return self.create_version(schedule_id, config, actor)
    def approve_version(self, **kw): return {"status":"approved","version_number":kw["version_number"]}
    def guarded_approve_version(self, **kw):
        if self.product_owned: raise ValueError("requirement_product_owned_schedule")
        return self.approve_version(**kw)
    def set_enabled(self, **kw): self.data[kw["schedule_id"]]["enabled"] = kw["enabled"]; return self.data[kw["schedule_id"]]
    def guarded_set_enabled(self, **kw):
        if self.product_owned: raise ValueError("requirement_product_owned_schedule")
        return self.set_enabled(**kw)
    def guarded_materialize_run(self, **kw):
        if self.product_owned: raise ValueError("requirement_product_owned_schedule")
        return MaterializedRun(
            {"batch_run_id": "br-1", "schedule_id": kw["schedule_id"]},
            (),
        )


def app(role=None, product_owned=False):
    value=FastAPI(); value.include_router(router); store=Store(); store.product_owned=product_owned; service=ScheduleService(store); value.dependency_overrides[schedule_service]=lambda:service
    if role: value.dependency_overrides[current_user]=lambda:AuthUser(username="u",role=role,status="active")
    return value


def test_auth_and_control_plane_roles():
    assert TestClient(app()).get("/v1/requirement-schedules").status_code == 401
    reader=TestClient(app("data_reader")); assert reader.get("/v1/requirement-schedules").status_code == 200; assert reader.post("/v1/requirement-schedules",json={"name":"x","requirement_set_id":"set"}).status_code == 403
    operator=TestClient(app("db_operator")); assert operator.post("/v1/requirement-schedules",json={"name":"x","requirement_set_id":"set"}).status_code == 201
    assert operator.patch("/v1/requirement-schedules/s",json={"name":"renamed"}).status_code == 200
    body={"timezone":"UTC","recurrence":{"kind":"daily","local_time":"09:00:00"},"run_policy":"all_active","model":"m"}
    assert operator.post("/v1/requirement-schedules/s/versions",json=body).status_code == 201
    assert operator.post("/v1/requirement-schedules/s/versions/1/approve").status_code == 403
    assert operator.patch("/v1/requirement-schedules/s",json={"enabled":True}).status_code == 403
    assert not any("trigger" in getattr(route, "path", "") or "word" in getattr(route, "path", "") for route in app("superuser").routes)


def test_filters_superuser_lifecycle_and_success_denial_audits(monkeypatch):
    events=[]
    monkeypatch.setattr("api.routers.editor_dependencies.append_audit_event", events.append)
    reader=TestClient(app("data_reader"))
    assert reader.post("/v1/requirement-schedules",json={"name":"x","requirement_set_id":"set"}).status_code==403
    assert any(event["action"]=="authz.denied" for event in events)
    events.clear(); client=TestClient(app("superuser"))
    assert client.post("/v1/requirement-schedules",json={"name":"x","requirement_set_id":"set"}).status_code==201
    body={"timezone":"UTC","recurrence":{"kind":"daily","local_time":"09:00:00"},"run_policy":"all_active","model":"m"}
    assert client.post("/v1/requirement-schedules/s/versions",json=body).status_code==201
    assert client.post("/v1/requirement-schedules/s/versions/1/approve").status_code==200
    assert client.patch("/v1/requirement-schedules/s",json={"enabled":True}).status_code==200
    assert client.patch("/v1/requirement-schedules/s",json={"enabled":False}).status_code==200
    assert client.get("/v1/requirement-schedules?enabled=false&requirement_set_id=set&limit=10&offset=0").status_code==200
    # Successful lifecycle evidence is authoritative in the SQL outbox, not a
    # best-effort route-level filesystem append. Denials remain direct JSONL.
    assert events == []



def test_product_owned_schedule_low_level_mutations_are_rejected():
    client = TestClient(app("superuser", product_owned=True))
    body = {
        "timezone": "UTC",
        "recurrence": {"kind": "daily", "local_time": "09:00:00"},
        "run_policy": "all_active",
        "model": "m",
    }

    client.post(
        "/v1/requirement-schedules",
        json={"name": "x", "requirement_set_id": "set"},
    )
    cases = [
        client.patch("/v1/requirement-schedules/s", json={"name": "blocked"}),
        client.patch("/v1/requirement-schedules/s", json={"enabled": True}),
        client.post("/v1/requirement-schedules/s/versions", json=body),
        client.post("/v1/requirement-schedules/s/versions/1/approve"),
        client.post(
            "/v1/requirement-schedules/s/runs",
            json={"trigger_request_id": "manual-1"},
        ),
    ]

    assert all(response.status_code == 409 for response in cases)
    assert all(
        response.json()["detail"]["code"] == "requirement_product_owned_schedule"
        for response in cases
    )

def test_read_exact_schedule_version_config_is_authenticated_and_sanitized(monkeypatch):
    from requirement_scheduler.models import RecurrenceSpec, RunPolicy, ScheduleVersionCreate
    path = "/v1/requirement-schedules/s/versions/v"
    assert TestClient(app()).get(path).status_code == 401
    value = app("data_reader")
    service = value.dependency_overrides[schedule_service]()
    config = ScheduleVersionCreate("Asia/Taipei", RecurrenceSpec.validate(
        {"kind":"weekly","weekdays":[1,3],"local_time":"09:00:00"}), RunPolicy.ALL_ACTIVE, "model-a")
    row = {"schedule_id":"s","schedule_version_id":"v","version_number":1,"status":"draft",
           "config_sha256":"a"*64,"config":config}
    calls = []
    def read(s,v):
        calls.append((s,v))
        return row
    monkeypatch.setattr(service.store,"get_schedule_version_config",read,raising=False)
    client = TestClient(value)
    result = client.get(path)
    assert result.status_code == 200
    assert result.json() == {"schedule_id":"s","schedule_version_id":"v","version_number":1,
        "status":"draft","config_sha256":"a"*64,"timezone":"Asia/Taipei",
        "recurrence":{"kind":"weekly","weekdays":[1,3],"local_time":"09:00:00"},
        "run_policy":"all_active","model":"model-a", "config_schema_version":1,
        "common_instruction":None, "activation_blocked_reason":None}
    assert calls == [("s","v")]
    assert client.get("/v1/requirement-schedules/other/versions/v").status_code == 404
    def corrupt(*args):
        raise ValueError("private data")
    monkeypatch.setattr(service.store,"get_schedule_version_config",corrupt)
    assert client.get(path).json() == {"detail":{"code":"schedule_version_invalid"}}
    def failure(*args):
        raise RuntimeError("private driver")
    monkeypatch.setattr(service.store,"get_schedule_version_config",failure)
    assert client.get(path).json() == {"detail":{"code":"persistence_error"}}

def test_reviewed_sql_schedule_draft_api_roles_and_exact_input(monkeypatch):
    path = "/v1/requirement-schedules/drafts"
    body = {"name":"nightly","requirement_set_id":"set","source_id":"src","snapshot_id":"snap"}
    assert TestClient(app()).post(path,json=body).status_code == 401
    assert TestClient(app("data_reader")).post(path,json=body).status_code == 403
    value = app("db_operator")
    service = value.dependency_overrides[schedule_service]()
    calls = []
    def create(**kwargs):
        calls.append(kwargs)
        return {"schedule_id":"s","name":"nightly","requirement_set_id":"set","enabled":False,
                "active_version_id":None,"next_run_at":None}
    monkeypatch.setattr(service.store,"create_reviewed_sql_schedule_draft",create,raising=False)
    client = TestClient(value)
    assert client.post(path,json={**body,"enabled":True}).status_code == 422
    assert client.post(path,json={**body,"snapshot_id":""}).status_code == 422
    assert not calls
    assert client.post(path,json=body).status_code == 201
    assert calls == [{**body,"actor":"u"}]
    def stale(**kwargs): raise ValueError("schedule_draft_set_changed")
    monkeypatch.setattr(service.store,"create_reviewed_sql_schedule_draft",stale)
    assert client.post(path,json=body).status_code == 409

def test_reviewed_schedule_version_draft_api_roles_and_recurrence(monkeypatch):
    path="/v1/requirement-schedules/s/versions/drafts"
    body={"timezone":"Asia/Taipei","recurrence":{"kind":"daily","local_time":"08:00:00"},
          "run_policy":"all_active","model":"m","requirement_set_id":"set",
          "expected_active_version_id":None,"latest_version_number":0}
    assert TestClient(app()).post(path,json=body).status_code==401
    assert TestClient(app("data_reader")).post(path,json=body).status_code==403
    value=app("db_operator");service=value.dependency_overrides[schedule_service]()
    calls=[]
    def create(**kwargs):
        calls.append(kwargs)
        return {"status":"draft"}
    monkeypatch.setattr(service.store,"guarded_create_reviewed_draft_version",create,raising=False)
    client=TestClient(value)
    for recurrence in (body["recurrence"],{"kind":"weekly","weekdays":[1,5],"local_time":"08:00:00"},
                       {"kind":"monthly","day":31,"local_time":"08:00:00","invalid_day":"last_day"},
                       {"kind":"interval","every":3,"unit":"hours","anchor_at":"2027-01-01T08:00:00+08:00"}):
        assert client.post(path,json={**body,"recurrence":recurrence}).status_code==201
        assert calls[-1]["config"].recurrence.as_dict()==recurrence
        assert calls[-1]["latest_version_number"]==0 and calls[-1]["expected_active_version_id"] is None
    assert client.post(path,json={**body,"enabled":True}).status_code==422
    assert client.post(path,json={**body,"latest_version_number":True}).status_code==422
    assert client.post(path,json={k:v for k,v in body.items() if k!="expected_active_version_id"}).status_code==422
    assert client.post(path,json={**body,"recurrence":{"kind":"weekly","weekdays":[],"local_time":"08:00:00"}}).status_code==400
    assert len(calls)==4
    assert client.post(path, json={**body, "common_instruction": "請使用慧雲資料庫\n請保留原文",
                                   "sql_snapshot": {"source_id": "src", "snapshot_id": "snap"}}).status_code == 201
    assert calls[-1]["sql_snapshot"] == ("src", "snap")
    assert calls[-1]["config"].common_instruction == "請使用慧雲資料庫\n請保留原文"
    def stale(**kw):raise ValueError("schedule_draft_version_changed")
    monkeypatch.setattr(service.store,"guarded_create_reviewed_draft_version",stale)
    assert client.post(path,json=body).status_code==409

def test_reviewed_schedule_approval_requires_superuser_and_exact_digest(monkeypatch):
    path="/v1/requirement-schedules/s/versions/v/approve-reviewed"
    body={"config_sha256":"a"*64,"expected_active_version_id":None}
    assert TestClient(app()).post(path,json=body).status_code==401
    for role in ("data_reader","db_operator"):
        assert TestClient(app(role)).post(path,json=body).status_code==403
    value=app("superuser");service=value.dependency_overrides[schedule_service]();calls=[]
    def approve(**kwargs):
        calls.append(kwargs)
        return {"schedule_id":"s","schedule_version_id":"v","status":"approved","enabled":False,"next_run_at":None}
    monkeypatch.setattr(service.store,"guarded_approve_reviewed_version",approve,raising=False)
    client=TestClient(value)
    assert client.post(path,json={**body,"enabled":True}).status_code==422
    assert client.post(path,json={"config_sha256":"a"*64}).status_code==422
    assert client.post(path,json={**body,"config_sha256":"bad"}).status_code==422
    assert not calls
    assert client.post(path,json=body).status_code==200
    assert {k:v for k,v in calls[0].items() if k!="now_utc"}=={**body,"schedule_id":"s","schedule_version_id":"v","actor":"u"}
    assert client.post(path, json={**body, "sql_snapshot": {"source_id": "src", "snapshot_id": "snap"}}).status_code == 200
    assert calls[-1]["sql_snapshot"] == ("src", "snap")
    def stale(**kwargs):raise ValueError("schedule_approval_changed")
    monkeypatch.setattr(service.store,"guarded_approve_reviewed_version",stale)
    assert client.post(path,json=body).status_code==409

def test_reviewed_schedule_enable_api_roles_and_digest(monkeypatch):
    monkeypatch.setattr("sra_api.routers.requirement_schedules.local_sql_refresh_worker_observed",lambda root: True)
    monkeypatch.setenv("REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED","true")
    monkeypatch.setenv("REQUIREMENT_SOURCE_CONFIG_FILE","fixture.json")
    path="/v1/requirement-schedules/s";body={"review_sha256":"a"*64}
    assert TestClient(app()).get(path+"/enable-review").status_code==401
    for role in ("data_reader","db_operator"):
        client=TestClient(app(role))
        assert client.get(path+"/enable-review").status_code==403
        assert client.post(path+"/enable-reviewed",json=body).status_code==403
    value=app("superuser");service=value.dependency_overrides[schedule_service]();calls=[]
    monkeypatch.setattr(service.store,"review_sql_schedule_enable",lambda sid:{"schedule_id":sid,**body},raising=False)
    def enable(**kw):
        calls.append(kw);return {"schedule_id":"s","enabled":True}
    monkeypatch.setattr(service.store,"guarded_enable_reviewed_sql_schedule",enable,raising=False)
    client=TestClient(value)
    assert client.get(path+"/enable-review").json()=={"schedule_id":"s",**body,"api_refresh_configured":True,"local_worker_refresh_observed":True}
    assert client.post(path+"/enable-reviewed",json={**body,"enabled":True}).status_code==422
    assert client.post(path+"/enable-reviewed",json={"review_sha256":"bad"}).status_code==422
    assert not calls
    assert client.post(path+"/enable-reviewed",json=body).status_code==200
    assert {k:v for k,v in calls[0].items() if k!="now_utc"}=={**body,"schedule_id":"s","actor":"u"}
    def stale(**kw):raise ValueError("schedule_enable_changed")
    monkeypatch.setattr(service.store,"guarded_enable_reviewed_sql_schedule",stale)
    assert client.post(path+"/enable-reviewed",json=body).status_code==409

def test_reviewed_schedule_maintenance_roles_and_distinct_payloads(monkeypatch):
    path="/v1/requirement-schedules/s"
    body={"requirement_set_id":"set","expected_name":"old","expected_active_version_id":"v"}
    assert TestClient(app()).post(path+"/disable-reviewed",json=body).status_code==401
    assert TestClient(app("db_operator")).post(path+"/disable-reviewed",json=body).status_code==403
    assert TestClient(app("data_reader")).post(path+"/rename-reviewed",json={**body,"new_name":"new"}).status_code==403
    for role,operation,payload in (("superuser","disable",body),("db_operator","rename",{**body,"new_name":"new"})):
        value=app(role);service=value.dependency_overrides[schedule_service]();calls=[]
        def mutate(**kw):
            calls.append(kw);return {"enabled":False}
        monkeypatch.setattr(service.store,"guarded_reviewed_maintenance",mutate,raising=False)
        client=TestClient(value)
        assert client.post(path+"/"+operation+"-reviewed",json={**payload,"enabled":True}).status_code==422
        assert client.post(path+"/"+operation+"-reviewed",json=payload).status_code==200
        assert {k:v for k,v in calls[0].items() if k!="now_utc"}=={**payload,"schedule_id":"s","actor":"u"}
        def stale(**kw):raise ValueError("schedule_maintenance_changed")
        monkeypatch.setattr(service.store,"guarded_reviewed_maintenance",stale)
        assert client.post(path+"/"+operation+"-reviewed",json=payload).status_code==409

def test_bounded_schedule_batch_monitor_is_scoped_and_redacted(monkeypatch):
    path="/v1/requirement-schedules/s/runs/b"
    assert TestClient(app()).get(path+"/summary").status_code==401
    assert TestClient(app()).get(path+"/items").status_code==401
    value=app("data_reader");store=value.dependency_overrides[schedule_service]().store
    calls=[]
    def run(**kw):
        calls.append(kw)
        return {"schedule_id":"s","batch_run_id":"b","state":"completed_with_failures","snapshot_id":"snap",
                "phase1a_output_root_fingerprint":"private","trigger_request_id":"private","items":[{"private":True}]}
    def items(**kw):
        calls.append(kw)
        return [{"run_item_id":"i","requirement_id":"r","requirement_version_id":"v","execution_state":"recovery_required",
                 "artifact_relative_path":"private/path","artifact_sha256":"a"*64,"remote_job_id":"private"}]
    monkeypatch.setattr(store,"get_batch_run",run,raising=False)
    monkeypatch.setattr(store,"list_batch_run_items",items,raising=False)
    client=TestClient(value)
    summary=client.get(path+"/summary")
    assert summary.status_code==200 and summary.json()["snapshot_id"]=="snap"
    assert summary.json()["operator_triage"]=="inspect_failed_items"
    assert "private" not in summary.text and "items" not in summary.json()
    assert calls[-1]=={"schedule_id":"s","batch_run_id":"b","include_items":False}
    result=client.get(path+"/items?limit=20&offset=20")
    assert result.status_code==200 and result.json()["items"][0]["artifact_evidence_recorded"] is True
    assert "private" not in result.text and "artifact_sha256" not in result.json()["items"][0]
    assert result.json()["items"][0]["operator_triage"]=="manual_evidence_review"
    assert calls[-1]=={"schedule_id":"s","batch_run_id":"b","limit":20,"offset":20}
    n=len(calls)
    assert client.get("/v1/requirement-schedules/other/runs/b/items").status_code==404
    assert len(calls)==n+1
    assert client.get(path+"/items?limit=101").status_code==422
    assert client.get(path+"/items?offset=-1").status_code==422
    def fail(**kw):raise RuntimeError("private driver")
    monkeypatch.setattr(store,"list_batch_run_items",fail)
    assert client.get(path+"/items").json()=={"detail":{"code":"persistence_error"}}

def test_operator_triage_is_conservative_and_read_only():
    from sra_api.routers.requirement_schedules import _operator_item_triage, _operator_batch_triage
    selected={"selection_status":"selected"}
    for state in ("handoff_pending","submitting","pending","running","reconciling"):
        assert _operator_item_triage({**selected,"execution_state":state})=="observe_existing_work"
    cases={
        "authentication_failed":"authorization_review","authorization_failed":"authorization_review",
        "semantic_conflict":"identity_contract_review","internal_contract_violation":"identity_contract_review",
        "artifact_invalid":"artifact_review","artifact_publication_failed":"artifact_review",
        "deadline_exceeded":"deadline_review","transport_ambiguous":"original_handoff_review",
        "remote_unavailable":"original_handoff_review","reconciliation_unknown":"original_handoff_review",
        "remote_execution_failed":"remote_failure_review","persistence_failed":"persistence_review",
        "unknown":"manual_evidence_review",None:"manual_evidence_review",
    }
    for state in ("failed","recovery_required"):
        for error,expected in cases.items():
            assert _operator_item_triage({**selected,"execution_state":state,"error_code":error})==expected
    completed={**selected,"execution_state":"completed","remote_job_state":"completed",
               "artifact_evidence_recorded":True,"artifact_reconciled_at":"2027-01-01","error_code":None}
    assert _operator_item_triage(completed)=="artifact_recorded"
    for key in ("remote_job_state","artifact_evidence_recorded","artifact_reconciled_at"):
        assert _operator_item_triage({**completed,key:None})=="manual_evidence_review"
    skipped={"selection_status":"skipped","execution_state":"not_selected","expired_at_selection":False}
    assert _operator_item_triage({**skipped,"selection_reason":"unchanged_since_seen"})=="policy_skip"
    assert _operator_item_triage({**skipped,"selection_reason":"unchanged_since_success"})=="policy_skip"
    assert _operator_item_triage({**skipped,"selection_reason":"expired_at_selection","expired_at_selection":True})=="deadline_review"
    assert _operator_item_triage({**skipped,"selection_reason":"unknown"})=="manual_evidence_review"
    assert _operator_item_triage({**selected,"execution_state":"expired","expired_before_handoff":True})=="deadline_review"
    assert _operator_item_triage({"execution_state":"completed"})=="manual_evidence_review"
    assert _operator_batch_triage({"state":"blocked_no_snapshot"})=="snapshot_review"
    assert _operator_batch_triage({"state":"completed_with_failures"})=="inspect_failed_items"
    assert _operator_batch_triage({"state":"completed"})=="inspect_recorded_results"
    assert _operator_batch_triage({"state":"running"})=="observe_existing_work"
    assert _operator_batch_triage({"state":"future_unknown"})=="manual_evidence_review"

def test_reviewed_sql_enable_local_configuration_fence(monkeypatch):
    monkeypatch.setattr("sra_api.routers.requirement_schedules.local_sql_refresh_worker_observed",lambda root: True)
    path="/v1/requirement-schedules/s";body={"review_sha256":"a"*64}
    value=app("superuser");store=value.dependency_overrides[schedule_service]().store
    calls=[]
    monkeypatch.setattr(store,"review_sql_schedule_enable",lambda sid:calls.append("review") or body,raising=False)
    monkeypatch.setattr(store,"guarded_enable_reviewed_sql_schedule",lambda **kw:calls.append("enable") or {"enabled":True},raising=False)
    client=TestClient(value)
    monkeypatch.delenv("REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED",raising=False)
    monkeypatch.setenv("REQUIREMENT_SOURCE_CONFIG_FILE","fixture.json")
    for flag,code in ((None,"schedule_refresh_not_configured"),("false","schedule_refresh_not_configured"),("bad","schedule_refresh_config_invalid")):
        if flag is not None:monkeypatch.setenv("REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED",flag)
        for response in (client.get(path+"/enable-review"),client.post(path+"/enable-reviewed",json=body)):
            assert response.status_code==409 and response.json()=={"detail":{"code":code}}
    monkeypatch.setenv("REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED","true")
    monkeypatch.delenv("REQUIREMENT_SOURCE_CONFIG_FILE",raising=False)
    assert client.get(path+"/enable-review").json()=={"detail":{"code":"schedule_refresh_config_invalid"}}
    assert not calls
    monkeypatch.setenv("REQUIREMENT_SOURCE_CONFIG_FILE","fixture.json")
    assert client.get(path+"/enable-review").json()["api_refresh_configured"] is True
    monkeypatch.setenv("REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED","false")
    assert client.post(path+"/enable-reviewed",json=body).status_code==409
    assert calls==["review"]

def test_reviewed_enable_requires_current_worker_mode_on_both_reads_and_writes(monkeypatch):
    path="/v1/requirement-schedules/s";body={"review_sha256":"a"*64}
    monkeypatch.setenv("REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED","true")
    monkeypatch.setenv("REQUIREMENT_SOURCE_CONFIG_FILE","fixture.json")
    value=app("superuser");store=value.dependency_overrides[schedule_service]().store
    calls=[];ready=[False]
    monkeypatch.setattr("sra_api.routers.requirement_schedules.local_sql_refresh_worker_observed",lambda root:ready[0])
    monkeypatch.setattr(store,"review_sql_schedule_enable",lambda sid:calls.append("review") or body,raising=False)
    monkeypatch.setattr(store,"guarded_enable_reviewed_sql_schedule",lambda **kw:calls.append("enable") or {"enabled":True},raising=False)
    client=TestClient(value)
    status_path = "/v1/requirement-schedules/sql-refresh-status"
    assert TestClient(app()).get(status_path).status_code == 401
    reader = TestClient(app("data_reader"))
    assert reader.get(status_path).json() == {
        "local_sql_refresh_ready": False, "reason": "schedule_refresh_worker_unverified",
    }
    for response in (client.get(path+"/enable-review"),client.post(path+"/enable-reviewed",json=body)):
        assert response.status_code==409 and response.json()=={"detail":{"code":"schedule_refresh_worker_unverified"}}
    assert not calls
    ready[0]=True
    assert reader.get(status_path).json() == {"local_sql_refresh_ready": True, "reason": None}
    assert client.get(path+"/enable-review").json()["local_worker_refresh_observed"] is True
    ready[0]=False
    assert client.post(path+"/enable-reviewed",json=body).status_code==409
    assert calls==["review"]

def test_batch_detail_real_store_projection_exposes_persisted_actor_and_policy():
    from requirement_scheduler.store import ScheduleStore
    from tests.requirement_test_support import ScriptedConnection, ScriptedRegistry

    class Connection(ScriptedConnection):
        def execute(self, sql, *params):
            # Simulate DB-API projection: a field only exists if the actual
            # production SELECT requested it. Exercise real store + route.
            self.calls.append((sql,params))
            columns=sql.split("SELECT ",1)[1].split(" FROM ",1)[0].split(",")
            self.description=[(name,) for name in columns]
            if ".[requirement_batch_runs]" in sql:
                assert params==("s","b")
                row={"schedule_id":"s","batch_run_id":"b","state":"completed",
                     "created_by":"requirement-schedule-worker","run_policy":"all_active"}
                self.many=[[tuple(row.get(name) for name in columns)]]
            else:
                assert params==("b",)
                self.many=[[]]
            return self
        def __init__(self):
            super().__init__()
            self.calls=[]
        def cursor(self):return self
        def fetchall(self):return self.many.pop(0)

    # Each read uses a separate DB connection as in production.
    conn=Connection();items=Connection()
    value=app("data_reader")
    store=ScheduleStore(ScriptedRegistry(conn,items),"control")
    value.dependency_overrides[schedule_service]=lambda:ScheduleService(store)
    result=TestClient(value).get("/v1/requirement-schedules/s/runs/b")
    assert result.status_code==200
    assert result.json()["created_by"]=="requirement-schedule-worker"
    assert result.json()["run_policy"]=="all_active"
    assert result.json()["items"]==[]
    assert conn.closed and items.closed and conn.commits==items.commits==0


def test_version_selection_preview_authenticates_and_binds_the_exact_snapshot(monkeypatch):
    path = "/v1/requirement-schedules/s/versions/v/selection-preview"
    params = {"source_id":"src","snapshot_id":"snap"}
    assert TestClient(app()).get(path, params=params).status_code == 401
    value = app("data_reader")
    service = value.dependency_overrides[schedule_service]()
    def preview(*, schedule_id, schedule_version_id, source_id, snapshot_id, now_utc):
        assert (schedule_id, schedule_version_id, source_id, snapshot_id) == ("s","v","src","snap")
        assert now_utc.utcoffset().total_seconds() == 0
        return {"selection_counts":{"selected_count":1}, "snapshot_id":snapshot_id}
    monkeypatch.setattr(service.store,"preview_sql_schedule_selection",preview,raising=False)
    client = TestClient(value)
    assert client.get(path, params=params).json() == {"selection_counts":{"selected_count":1},"snapshot_id":"snap"}
    assert client.get(path, params={**params,"source_id":"../bad"}).status_code == 422


def test_completed_schedule_word_hint_uses_report_job_authority(monkeypatch):
    from types import SimpleNamespace
    from api.security.models import AuthPrincipal
    from api.security.scopes import REPORT_JOB_DOWNLOAD
    from api.security.principal import optional_principal

    value = app("data_reader")
    store = value.dependency_overrides[schedule_service]().store
    monkeypatch.setattr(store, "get_batch_run", lambda **kw: kw, raising=False)
    item = dict(title="歷史要項", external_item_id="A", selection_status="selected",
                execution_state="completed", remote_job_state="completed", remote_job_id="job123",
                artifact_relative_path="private", artifact_sha256="a"*64, artifact_reconciled_at="2027")
    monkeypatch.setattr(store, "list_batch_run_items", lambda **kw: [item], raising=False)
    job = SimpleNamespace(job_id="job123", options={}, status="completed", owner_kind="user", owner_id="u")
    value.state.report_job_store = SimpleNamespace(get=lambda key: job)
    client = TestClient(value)
    for subject, scopes, expected in [
        ("u", [], None), ("other", [REPORT_JOB_DOWNLOAD], None), ("u", [REPORT_JOB_DOWNLOAD], "job123")
    ]:
        principal = AuthPrincipal("user", subject, "data_reader", frozenset(scopes))
        value.dependency_overrides[optional_principal] = lambda: principal
        result = client.get("/v1/requirement-schedules/s/runs/b/items").json()["items"][0]
        assert result["word_job_id"] == expected
        assert result["title"] == "歷史要項" and result["external_item_id"] == "A"
        assert "remote_job_id" not in result and "private" not in str(result)

    def unavailable(job_id):
        raise OSError("report store offline")

    value.state.report_job_store = SimpleNamespace(get=unavailable)
    result = client.get("/v1/requirement-schedules/s/runs/b/items").json()["items"][0]
    assert result["title"] == "歷史要項" and result["word_job_id"] is None
