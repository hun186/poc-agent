import copy
import hashlib
import io
import zipfile

import pytest

from operator_e2e.verify_sql_schedule_batch import (
    ExpectedBatch, VerificationError, validate_base_url, verify_observed_batch,
)
from operator_e2e.requirement_e2e_support import HarnessFailure

E=ExpectedBatch("s","b","set","src","sv","pv","before","2027-01-01T00:00:00+00:00")
P="/v1/requirement-schedules/s"
A="/v1/requirement-snapshots/"
I="/v1/requirement-import-runs/ir"
DUE="2027-01-01T00:00:00Z"
AFTER="2027-01-01T00:00:02Z"
COMPLETE="2027-01-01T00:01:00Z"


def document():
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w") as z:
        z.writestr("[Content_Types].xml","<Types/>");z.writestr("word/document.xml","<document/>")
    return out.getvalue()


class Api:
    def __init__(self):
        self.data=document();self.calls=[]
        digest=hashlib.sha256(self.data).hexdigest()
        members=[{"snapshot_id":"snap","requirement_id":f"r{i}","requirement_version_id":f"v{i}"} for i in range(3)]
        items=[{**x,"run_item_id":f"i{i}","remote_job_id":f"job{i}","selection_status":"selected",
                "execution_state":"completed","remote_job_state":"completed","artifact_sha256":digest,
                "artifact_reconciled_at":COMPLETE} for i,x in enumerate(members)]
        self.rows={P:{"schedule_id":"s","requirement_set_id":"set"},
                   P+"/versions/sv":{"schedule_id":"s","schedule_version_id":"sv","status":"approved","run_policy":"all_active","config_sha256":"a"*64},
                   "/v1/requirement-sources/src":{"source_id":"src","source_type":"sql_query","source_mode":"authoritative_snapshot"},
                   "/v1/requirement-sets":{"items":[{"requirement_set_id":"set","source_id":"src","active_snapshot_id":"later"}]},
                   P+"/runs/b":{"batch_run_id":"b","schedule_id":"s","schedule_version_id":"sv","trigger_type":"scheduled",
                     "scheduled_for":DUE,"snapshot_id":"snap","state":"completed","selected_count":3,"skipped_count":0,
                     "success_count":3,"failure_count":0,"completed_at":COMPLETE,"items":items},
                   A+"before":{"snapshot_id":"before","requirement_set_id":"set","import_profile_version_id":"pv","import_run_id":"old","activated_at":"2026-12-31T00:00:00Z"},
                   A+"snap":{"snapshot_id":"snap","requirement_set_id":"set","import_profile_version_id":"pv","import_run_id":"ir",
                     "source_snapshot_sha256":"b"*64,"activated_at":AFTER},
                   I:{"import_run_id":"ir","source_id":"src","import_profile_version_id":"pv","source_sha256":"b"*64,
                     "actor_id":"requirement-schedule-worker","status":"committed","row_count":3,"accepted_count":3,"rejected_count":0,
                     "started_at":DUE,"completed_at":AFTER},
                   A+"snap/items":{"items":members}}
    def get(self,path):
        self.calls.append(path);return copy.deepcopy(self.rows[path])
    def get_bytes(self,path):
        self.calls.append(path);assert path.startswith("/v1/operator-e2e/batches/b/items/");return self.data


def test_observed_batch_binds_fresh_import_exact_members_and_actual_docx(tmp_path):
    api=Api();out=tmp_path/"fresh"
    receipt=verify_observed_batch(api,E,out)
    assert receipt["result"]=="PASS" and receipt["scope"]=="OBSERVED_BATCH_ONLY"
    assert receipt["full_live_acceptance"] is False and receipt["source_attestation"] is False
    assert receipt["control_plane_writes"]==0 and receipt["artifact_count"]==3
    assert sorted(p.name for p in out.iterdir())==["i0.docx","i1.docx","i2.docx"]
    assert all(p.read_bytes()==api.data for p in out.iterdir())


@pytest.mark.parametrize("path,key,value,code",[
    (P+"/runs/b","trigger_type","manual","batch_identity_mismatch"),
    (P+"/runs/b","snapshot_id","before","fresh_snapshot_missing"),
    (P+"/runs/b","success_count",2,"batch_not_successful"),
    (P+"/versions/sv","run_policy","changed_only","schedule_version_mismatch"),
    (A+"snap","import_profile_version_id","other","snapshot_identity_mismatch"),
    (I,"actor_id","operator","refresh_import_mismatch"),
    (I,"source_sha256","c"*64,"refresh_import_mismatch"),
    (I,"accepted_count",True,"refresh_import_mismatch"),
    (I,"started_at","2026-12-31T00:00:00Z","refresh_time_mismatch"),
    (A+"snap/items","items",[],"snapshot_membership_invalid"),
])
def test_identity_or_refresh_failure_precedes_artifact_download(tmp_path,path,key,value,code):
    api=Api();api.rows[path][key]=value;out=tmp_path/"fresh"
    with pytest.raises(VerificationError,match=code):verify_observed_batch(api,E,out)
    assert not out.exists() and not any("operator-e2e" in c for c in api.calls)


def test_duplicate_remote_jobs_and_wrong_requirement_version_fail(tmp_path):
    for key,value in (("remote_job_id","job0"),("requirement_version_id","wrong")):
        api=Api();api.rows[P+"/runs/b"]["items"][1][key]=value
        with pytest.raises(VerificationError,match="batch_membership_mismatch"):
            verify_observed_batch(api,E,tmp_path/"fresh")


def test_corrupt_artifact_fails_and_no_pass_receipt(tmp_path):
    api=Api();api.data=b"not a docx";out=tmp_path/"fresh"
    with pytest.raises(HarnessFailure):verify_observed_batch(api,E,out)
    assert not (out/"receipt.json").exists()


def test_url_restrictions_and_no_credential_or_path_authority():
    for url in ("https://sraf.example:9002","http://127.0.0.1:9002","http://[::1]:9002","http://localhost"):
        assert validate_base_url(url)==url
    for url in ("http://192.168.1.2:9002","https://u:p@host","https://host/?x=1","https://host/path","file:///tmp/x"):
        with pytest.raises(VerificationError):validate_base_url(url)
    with pytest.raises(VerificationError):ExpectedBatch("../s","b","set","src","sv","pv","before",DUE)

def baseline_fixture():
    api=Api()
    rows=api.rows
    rows[P].update(enabled=False,next_run_at=None,active_version_id="sv")
    rows[P+"/versions/sv"]["model"]="m"
    batch=rows[P+"/runs/b"];batch.update(created_by="requirement-schedule-worker",run_policy="all_active")
    rows[P+"/runs?limit=2&offset=0"]={"items":[{k:batch[k] for k in
        ("batch_run_id","schedule_id","trigger_type","state","scheduled_for")}],"limit":2,"offset":0}
    rows[A+"before"]["source_snapshot_sha256"]="b"*64
    rows[A+"before/items"]={"items":[{**x,"snapshot_id":"before"} for x in rows[A+"snap/items"]["items"]]}
    baseline={"schema":"sraf_sql_schedule_baseline_v1","result":"PASS","scope":"DISABLED_UNUSED_BASELINE_ONLY",
        "observed_at":"2026-12-31T12:00:00Z","schedule_id":"s","set_id":"set","source_id":"src",
        "schedule_version_id":"sv","profile_version_id":"pv","before_snapshot_id":"before",
        "before_import_run_id":"old","source_snapshot_sha256":"b"*64,"config_sha256":"a"*64,
        "profile_sha256":"c"*64,"enable_review_sha256":"d"*64,"model":"m","run_policy":"all_active",
        "member_versions":[{"requirement_id":f"r{i}","requirement_version_id":f"v{i}"} for i in range(3)],
        "control_plane_writes":0,"full_live_acceptance":False,"activation_authorized":False}
    return api,baseline


def test_baseline_bound_stopped_unchanged_demo(tmp_path):
    api,baseline=baseline_fixture()
    receipt=verify_observed_batch(api,E,tmp_path/"fresh",baseline=baseline,baseline_sha256="e"*64)
    assert receipt["scope"]=="OBSERVED_STOPPED_UNCHANGED_DEMO"
    assert receipt["single_stopped_batch_observed"] is True and receipt["baseline_attestation"] is False
    assert receipt["baseline_receipt_sha256"]=="e"*64 and receipt["full_live_acceptance"] is False
    assert api.calls.count(P+"/runs?limit=2&offset=0")==2


@pytest.mark.parametrize("path,key,value,code",[
    (P,"enabled",True,"schedule_not_stopped"),
    (P,"next_run_at",COMPLETE,"schedule_not_stopped"),
    (P+"/runs?limit=2&offset=0","items",[],"unexpected_batch_history"),
    (P+"/versions/sv","model","other","baseline_config_changed"),
    (P+"/runs/b","created_by","operator","baseline_batch_actor_mismatch"),
    (A+"before","source_snapshot_sha256","f"*64,"baseline_source_changed"),
    (A+"before/items","items",[],"snapshot_membership_invalid"),
])
def test_baseline_bound_failures_precede_artifact_reads(tmp_path,path,key,value,code):
    api,baseline=baseline_fixture();api.rows[path][key]=value
    out=tmp_path/"fresh"
    with pytest.raises(VerificationError,match=code):
        verify_observed_batch(api,E,out,baseline=baseline,baseline_sha256="e"*64)
    assert not out.exists() and not any("operator-e2e" in c for c in api.calls)


def test_extra_batch_and_baseline_drift_fail(tmp_path):
    api,baseline=baseline_fixture()
    api.rows[P+"/runs?limit=2&offset=0"]["items"]*=2
    with pytest.raises(VerificationError,match="unexpected_batch_history"):
        verify_observed_batch(api,E,tmp_path/"fresh",baseline=baseline,baseline_sha256="e"*64)
    api,baseline=baseline_fixture();baseline["before_snapshot_id"]="other"
    with pytest.raises(VerificationError,match="baseline_receipt_invalid"):
        verify_observed_batch(api,E,tmp_path/"fresh",baseline=baseline,baseline_sha256="e"*64)


def test_final_stop_reread_fails_after_artifact_download(tmp_path):
    api,baseline=baseline_fixture();get=api.get
    def changed(path):
        row=get(path)
        if path==P and api.calls.count(P)>=3:row["enabled"]=True
        return row
    api.get=changed
    out=tmp_path/"fresh"
    with pytest.raises(VerificationError,match="schedule_not_stopped"):
        verify_observed_batch(api,E,out,baseline=baseline,baseline_sha256="e"*64)
    assert out.exists() and not (out/"receipt.json").exists()


def test_baseline_read_bounded_unique_json(tmp_path):
    from operator_e2e.verify_sql_schedule_batch import read_baseline
    path=tmp_path/"baseline.json"
    path.write_text('{"a":1,"a":2}',encoding="utf-8")
    with pytest.raises(VerificationError,match="baseline_receipt_invalid"):read_baseline(path)
    path.write_bytes(b" "*65537)
    with pytest.raises(VerificationError,match="baseline_receipt_invalid"):read_baseline(path)
    path.write_bytes(b'{"a":1}')
    value,digest=read_baseline(path)
    assert value=={"a":1} and digest==hashlib.sha256(path.read_bytes()).hexdigest()

def test_discovery_binds_operator_occurrence_and_existing_verifier(tmp_path):
    from operator_e2e.verify_sql_schedule_batch import discover_expected_batch
    api,baseline=baseline_fixture()
    expected=discover_expected_batch(api,baseline,DUE)
    from operator_e2e.verify_sql_schedule_batch import instant
    assert {k:v for k,v in vars(expected).items() if k!="scheduled_for"}=={k:v for k,v in vars(E).items() if k!="scheduled_for"}
    assert instant(expected.scheduled_for)==instant(E.scheduled_for)
    assert expected.scheduled_for==DUE
    assert api.calls==[P,P+"/runs?limit=2&offset=0"]
    receipt=verify_observed_batch(api,expected,tmp_path/"fresh",baseline=baseline,baseline_sha256="e"*64)
    assert receipt["scope"]=="OBSERVED_STOPPED_UNCHANGED_DEMO"
    assert receipt["full_live_acceptance"] is False


@pytest.mark.parametrize("change",["unsafe_id","wrong_scope","wrong_time","enabled","extra","manual","incomplete","wrong_schedule"])
def test_discovery_fails_closed_without_artifacts(change):
    from operator_e2e.verify_sql_schedule_batch import discover_expected_batch
    api,baseline=baseline_fixture()
    page=api.rows[P+"/runs?limit=2&offset=0"]
    if change=="unsafe_id":baseline["schedule_id"]="../other"
    if change=="wrong_scope":baseline["scope"]="unknown"
    if change=="enabled":api.rows[P]["enabled"]=True
    if change=="extra":page["items"]*=2
    if change=="manual":page["items"][0]["trigger_type"]="manual"
    if change=="incomplete":page["items"][0]["state"]="running"
    if change=="wrong_schedule":page["items"][0]["schedule_id"]="other"
    due=COMPLETE if change=="wrong_time" else DUE
    with pytest.raises(VerificationError):discover_expected_batch(api,baseline,due)
    assert not any("operator-e2e" in c for c in api.calls)
    if change in ("unsafe_id","wrong_scope"):assert api.calls==[]


def test_discovery_cli_reuses_baseline_and_rejects_mixed_input(tmp_path,monkeypatch):
    import json
    import operator_e2e.verify_sql_schedule_batch as v
    api,baseline=baseline_fixture()
    api.close=lambda:None
    path=tmp_path/"baseline.json";path.write_text(json.dumps(baseline),encoding="utf-8")
    monkeypatch.setattr(v,"load_e2e_environment",lambda *a:{"SRA_E2E_EDITOR_TOKEN":"fixture"})
    monkeypatch.setattr(v,"ReadOnlyApi",lambda *a:api)
    args=["--discover-batch","--baseline",str(path),"--scheduled-for",DUE,"--output-dir",str(tmp_path/"out")]
    assert v.main(args)==0
    result=json.loads((tmp_path/"out"/"receipt.json").read_text())
    assert result["batch_run_id"]=="b" and result["baseline_receipt_sha256"]==hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(SystemExit):v.main(args+["--batch-id","b"])
    with pytest.raises(SystemExit):v.main(["--discover-batch","--scheduled-for",DUE,"--output-dir",str(tmp_path/"other")])
    with pytest.raises(SystemExit):v.main(["--scheduled-for",DUE,"--output-dir",str(tmp_path/"other")])


@pytest.mark.parametrize("first_due", ["2027-01-01T00:00:00Z", "2027-01-01T00:00:01Z"])
def test_v2_observed_batch_validates_expected_output_count_and_skip_reasons(tmp_path, first_due):
    from tools.seed_requirement_demo import DEMO_IDS

    api, baseline = baseline_fixture()
    first_eligible = first_due != DUE
    selected = 1 + first_eligible
    baseline.update(schema="sraf_sql_schedule_baseline_v2", selection_at=DUE,
                    selection_counts={"selected_count":selected, "eligible_count":selected,
                                      "expired_count":2-selected, "missing_deadline_count":1})
    deadlines = (first_due, "2027-01-02T00:00:00Z", None)
    batch = api.rows[P + "/runs/b"]
    batch.update(selected_count=selected, skipped_count=3-selected, success_count=selected)
    reasons = ("all_active" if first_eligible else "expired_at_selection", "all_active", "missing_deadline")
    for i, (item_id, deadline, reason) in enumerate(zip(DEMO_IDS, deadlines, reasons, strict=True)):
        for members in (baseline["member_versions"], api.rows[A + "snap/items"]["items"], api.rows[A + "before/items"]["items"]):
            members[i].update(external_item_id=item_id, expires_at=deadline)
        item = batch["items"][i]
        item.update(selection_reason=reason, expired_at_selection=reason=="expired_at_selection")
        if reason != "all_active":
            item.update(selection_status="skipped", execution_state="not_selected", remote_job_id=None,
                        remote_job_state=None, artifact_sha256=None, artifact_reconciled_at=None, dispatched_at=None)
    result = verify_observed_batch(api, E, tmp_path/"proof", baseline=baseline, baseline_sha256="e"*64)
    assert result["artifact_count"] == selected
    assert result["schema"] == "sraf_sql_observed_batch_v2"
    assert [row["reason"] for row in result["selection_outcomes"]] == list(reasons)
    batch["items"][2]["selection_reason"] = "expired_at_selection"
    with pytest.raises(VerificationError, match="deadline_selection_mismatch"):
        verify_observed_batch(api, E, tmp_path/"bad", baseline=baseline, baseline_sha256="e"*64)
