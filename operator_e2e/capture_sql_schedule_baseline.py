"""Capture a disabled, unused SQL demo schedule baseline using GET only.

This is an observation of persisted identities, not permission to enable or
proof of live readiness. Strict reader/DBA and rollout gates remain separate.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from operator_e2e.requirement_e2e_support import load_e2e_environment
from operator_e2e.verify_sql_schedule_batch import (
    ReadOnlyApi, VerificationError, instant, require, safe_id, sha, three_members,
)
from tools.seed_requirement_demo import load_fixture


def capture_baseline(api, *, schedule_id, source_id, expected_model):
    require(safe_id(schedule_id) and safe_id(source_id), "identity_invalid")
    require(isinstance(expected_model,str) and bool(expected_model.strip())
            and len(expected_model)<=240, "model_invalid")
    _, _, fixture = load_fixture()
    prefix = "/v1/requirement-schedules/" + schedule_id

    def review():
        x = api.get(prefix + "/enable-review")
        require(x.get("schedule_id")==schedule_id and x.get("source_id")==source_id
                and x.get("enabled") is False and x.get("api_refresh_configured") is True
                and x.get("local_worker_refresh_observed") is True
                and all(safe_id(x.get(k)) for k in ("requirement_set_id","schedule_version_id",
                    "snapshot_id","profile_id","profile_version_id"))
                and all(sha(x.get(k)) for k in ("review_sha256","config_sha256","profile_sha256"))
                and x.get("source_config")=={"connection_ref":"requirement_upstream",
                    "query_ref":"requirement_upstream_all"}
                and x.get("run_policy")=="all_active" and x.get("model")==expected_model,
                "enable_basis_mismatch")
        return {k:x[k] for k in ("schedule_id","source_id","requirement_set_id","schedule_version_id",
            "snapshot_id","profile_id","profile_version_id","review_sha256","config_sha256",
            "profile_sha256","model","run_policy")}

    def unused():
        x=api.get(prefix+"/runs?limit=1&offset=0")
        require(x.get("items")==[] and x.get("limit")==1 and x.get("offset")==0,
                "schedule_has_runs")

    first=review()
    unused()
    sid=first["snapshot_id"]
    snap=api.get("/v1/requirement-snapshots/"+sid)
    require(snap.get("snapshot_id")==sid and snap.get("requirement_set_id")==first["requirement_set_id"]
            and snap.get("import_profile_version_id")==first["profile_version_id"]
            and safe_id(snap.get("import_run_id")) and sha(snap.get("source_snapshot_sha256")),
            "snapshot_identity_mismatch")
    activated=instant(snap.get("activated_at"))
    run=api.get("/v1/requirement-import-runs/"+snap["import_run_id"])
    require(run.get("import_run_id")==snap["import_run_id"] and run.get("source_id")==source_id
            and run.get("import_profile_version_id")==first["profile_version_id"]
            and run.get("source_sha256")==snap["source_snapshot_sha256"] and run.get("status")=="committed"
            and all(type(run.get(k)) is int and run[k]==n for k,n in
                    (("row_count",3),("accepted_count",3),("rejected_count",0))),
            "baseline_import_mismatch")
    items=api.get("/v1/requirement-snapshots/"+sid+"/items").get("items")
    members=three_members(items,sid)
    # The pinned demo has no deadlines. Do not clear or edit a real deadline.
    require(all(isinstance(x.get("external_item_id"),str) and "expires_at" in x
                and x["expires_at"] is None for x in items)
            and {x["external_item_id"] for x in items}==set(fixture),
            "demo_members_or_deadline_mismatch")
    unused()
    require(review()==first,"enable_basis_changed")
    now=datetime.now(timezone.utc)
    require(activated<=now,"baseline_timestamp_invalid")
    return {"schema":"sraf_sql_schedule_baseline_v1","result":"PASS",
            "scope":"DISABLED_UNUSED_BASELINE_ONLY","observed_at":now.isoformat(),
            "schedule_id":schedule_id,"source_id":source_id,"set_id":first["requirement_set_id"],
            "schedule_version_id":first["schedule_version_id"],"profile_version_id":first["profile_version_id"],
            "before_snapshot_id":sid,"before_import_run_id":snap["import_run_id"],
            "source_snapshot_sha256":snap["source_snapshot_sha256"],"config_sha256":first["config_sha256"],
            "profile_sha256":first["profile_sha256"],"enable_review_sha256":first["review_sha256"],
            "member_versions":[{"requirement_id":rid,"requirement_version_id":vid} for rid,vid in sorted(members)],
            "model":first["model"],"run_policy":first["run_policy"],
            "control_plane_writes":0,"full_live_acceptance":False,"activation_authorized":False}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schedule-id",required=True)
    parser.add_argument("--source-id",required=True)
    parser.add_argument("--expected-model",required=True)
    parser.add_argument("--env-file",type=Path,default=Path("operator_e2e/e2e.env.local"))
    parser.add_argument("--ca-bundle",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args(argv)
    api=None
    try:
        require(not args.output.exists(),"output_exists")
        env=load_e2e_environment(args.env_file,dict(os.environ))
        api=ReadOnlyApi(env.get("SRA_E2E_BASE_URL") or "http://127.0.0.1:9002",
                        env.get("SRA_E2E_EDITOR_TOKEN"),args.ca_bundle)
        receipt=capture_baseline(api,schedule_id=args.schedule_id,source_id=args.source_id,
                                 expected_model=args.expected_model)
        with args.output.open("x",encoding="utf-8") as stream:
            json.dump(receipt,stream,ensure_ascii=False,indent=2)
        print(json.dumps(receipt,ensure_ascii=False))
        return 0
    except VerificationError as exc:
        print(json.dumps({"result":"FAIL","category":str(exc),"activation_authorized":False}))
    except Exception:
        print(json.dumps({"result":"FAIL","category":"baseline_capture_error","activation_authorized":False}))
    finally:
        if api is not None:api.close()
    return 3


if __name__=="__main__":
    raise SystemExit(main())
