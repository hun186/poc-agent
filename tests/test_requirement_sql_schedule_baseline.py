import copy
import pytest

from operator_e2e.capture_sql_schedule_baseline import capture_baseline
from operator_e2e.verify_sql_schedule_batch import VerificationError
from tools.seed_requirement_demo import load_fixture

P="/v1/requirement-schedules/s"
R=P+"/enable-review"
L=P+"/runs?limit=1&offset=0"
S="/v1/requirement-snapshots/snap"
I="/v1/requirement-import-runs/ir"


class Api:
    def __init__(self):
        _,_,fixture=load_fixture()
        self.calls=[]
        self.rows={
            R:{"schedule_id":"s","source_id":"src","enabled":False,"api_refresh_configured":True,
               "local_worker_refresh_observed":True,"requirement_set_id":"set","schedule_version_id":"sv",
               "snapshot_id":"snap","profile_id":"p","profile_version_id":"pv","review_sha256":"a"*64,
               "config_sha256":"b"*64,"profile_sha256":"c"*64,"source_config":{
                   "connection_ref":"requirement_upstream","query_ref":"requirement_upstream_all"},
               "run_policy":"all_active","model":"m"},
            L:{"items":[],"limit":1,"offset":0},
            S:{"snapshot_id":"snap","requirement_set_id":"set","import_profile_version_id":"pv",
               "import_run_id":"ir","source_snapshot_sha256":"d"*64,"activated_at":"2026-01-01T00:00:00Z"},
            I:{"import_run_id":"ir","source_id":"src","import_profile_version_id":"pv","source_sha256":"d"*64,
               "status":"committed","row_count":3,"accepted_count":3,"rejected_count":0},
            S+"/items":{"items":[{"snapshot_id":"snap","requirement_id":f"r{i}",
                "requirement_version_id":f"v{i}","external_item_id":key,"expires_at":None}
                for i,key in enumerate(fixture)]}
        }
    def get(self,path):
        self.calls.append(path)
        return copy.deepcopy(self.rows[path])


def capture(api):
    return capture_baseline(api,schedule_id="s",source_id="src",expected_model="m")


def test_disabled_unused_baseline_rechecks_identity_without_mutation():
    api=Api()
    result=capture(api)
    assert result["scope"]=="DISABLED_UNUSED_BASELINE_ONLY"
    assert result["before_snapshot_id"]=="snap" and result["before_import_run_id"]=="ir"
    assert result["set_id"]=="set" and result["schedule_version_id"]=="sv"
    assert result["activation_authorized"] is False and result["full_live_acceptance"] is False
    assert result["control_plane_writes"]==0 and len(result["member_versions"])==3
    assert api.calls==[R,L,S,I,S+"/items",L,R]


@pytest.mark.parametrize("path,key,value,code",[
    (R,"enabled",True,"enable_basis_mismatch"),
    (R,"local_worker_refresh_observed",False,"enable_basis_mismatch"),
    (R,"source_id","other","enable_basis_mismatch"),
    (R,"model","other","enable_basis_mismatch"),
    (R,"run_policy","changed_only","enable_basis_mismatch"),
    (R,"source_config",{"connection_ref":"other"},"enable_basis_mismatch"),
    (L,"items",[{"batch_run_id":"old"}],"schedule_has_runs"),
    (S,"import_profile_version_id","other","snapshot_identity_mismatch"),
    (I,"status","failed","baseline_import_mismatch"),
    (I,"accepted_count",2,"baseline_import_mismatch"),
])
def test_wrong_basis_fails(path,key,value,code):
    api=Api();api.rows[path][key]=value
    with pytest.raises(VerificationError,match=code):capture(api)


@pytest.mark.parametrize("key,value",[("external_item_id","unknown"),("expires_at","2027-01-01T00:00:00Z")])
def test_pinned_demo_members_and_null_deadlines(key,value):
    api=Api();api.rows[S+"/items"]["items"][0][key]=value
    with pytest.raises(VerificationError,match="demo_members_or_deadline_mismatch"):capture(api)


def test_review_drift_after_snapshot_rejected():
    api=Api();get=api.get
    def drift(path):
        row=get(path)
        if path==R and api.calls.count(R)==2:row["snapshot_id"]="new"
        return row
    api.get=drift
    with pytest.raises(VerificationError,match="enable_basis_changed"):capture(api)


def test_v2_baseline_requires_the_exact_reviewed_cutoff_and_reports_selection():
    from tools.seed_requirement_demo import demo_deadlines

    api = Api()
    dates = demo_deadlines("2030-01-01T08:00:00+08:00", "2030-01-02T00:00:00Z")
    for item in api.rows[S + "/items"]["items"]:
        date = dates[item["external_item_id"]]
        item["expires_at"] = date.isoformat() if date else None
    api.rows[R].update(
        deadline_policy="finite_source_deadline_required", selection_at="2030-01-01T00:00:00Z",
        selection_counts={"eligible_count":1, "selected_count":1, "expired_count":1, "missing_deadline_count":1},
    )
    receipt = capture_baseline(api, schedule_id="s", source_id="src", expected_model="m", deadlines=dates)
    assert receipt["schema"] == "sraf_sql_schedule_baseline_v2"
    assert receipt["selection_counts"]["selected_count"] == 1 and len(receipt["member_versions"]) == 3
    api.rows[R]["selection_counts"]["selected_count"] = 3
    with pytest.raises(VerificationError, match="deadline_selection_mismatch"):
        capture_baseline(api, schedule_id="s", source_id="src", expected_model="m", deadlines=dates)
