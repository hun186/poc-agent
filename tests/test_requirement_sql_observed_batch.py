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
