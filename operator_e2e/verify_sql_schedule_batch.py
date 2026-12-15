"""Read-only evidence verification for an already observed three-item SQL demo batch.

Never creates, enables, triggers, disables, resets or repairs a schedule. This is
not FULL_LIVE, source attestation, or proof of the history of worker activity.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import ipaddress
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import requests

from operator_e2e.requirement_e2e_support import load_e2e_environment, validate_downloaded_artifact, HarnessFailure

_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_LIMIT = 32 * 1024 * 1024
_ARTIFACT_LIMIT = 64 * 1024 * 1024


class VerificationError(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise VerificationError(code)


def safe_id(value):
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def sha(value):
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def instant(value):
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError
        return result.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError):
        raise VerificationError("timestamp_invalid") from None


@dataclass(frozen=True)
class ExpectedBatch:
    schedule_id: str
    batch_id: str
    set_id: str
    source_id: str
    schedule_version_id: str
    profile_version_id: str
    before_snapshot_id: str
    scheduled_for: str

    def __post_init__(self):
        for key, value in vars(self).items():
            if key != "scheduled_for":
                require(safe_id(value), "identity_invalid")
        instant(self.scheduled_for)


def validate_base_url(value):
    try:
        url = urlsplit(value)
        require(url.scheme in ("http", "https") and bool(url.hostname) and not url.username
                and not url.password and url.path in ("", "/") and not url.query and not url.fragment,
                "base_url_invalid")
        _ = url.port
        if url.scheme == "http":
            try:
                loopback = ipaddress.ip_address(url.hostname).is_loopback
            except ValueError:
                loopback = url.hostname == "localhost"
            require(loopback, "https_required")
        return value.rstrip("/")
    except VerificationError:
        raise
    except (TypeError, ValueError):
        raise VerificationError("base_url_invalid") from None


class ReadOnlyApi:
    def __init__(self, base_url, token, ca_bundle=None):
        self.base = validate_base_url(base_url)
        require(isinstance(token, str) and bool(token.strip()), "token_required")
        if ca_bundle is not None:
            require(Path(ca_bundle).is_file(), "ca_bundle_invalid")
        self.verify = str(ca_bundle) if ca_bundle is not None else True
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.headers.update({"Authorization": "Bearer " + token.strip(), "Accept": "application/json"})

    def close(self):
        self.session.close()

    def _read(self, path, limit):
        require(path.startswith("/v1/") and "//" not in path and ".." not in path, "path_invalid")
        try:
            with self.session.get(self.base + path, timeout=(5, 60), verify=self.verify,
                                  allow_redirects=False, stream=True) as response:
                require(response.status_code == 200, "api_read_failed")
                size = 0
                chunks = []
                for chunk in response.iter_content(chunk_size=65536):
                    size += len(chunk)
                    require(size <= limit, "response_too_large")
                    chunks.append(chunk)
                return b"".join(chunks)
        except requests.RequestException:
            raise VerificationError("api_read_failed") from None

    def get(self, path):
        try:
            value = json.loads(self._read(path, _LIMIT))
        except (ValueError, UnicodeError) as exc:
            if isinstance(exc, VerificationError):
                raise
            raise VerificationError("response_invalid") from None
        require(isinstance(value, dict), "response_invalid")
        return value

    def get_bytes(self, path):
        return self._read(path, _ARTIFACT_LIMIT)


def three_members(items, snapshot_id):
    require(isinstance(items, list) and len(items) == 3, "snapshot_membership_invalid")
    pairs = set()
    ids = set()
    for item in items:
        require(isinstance(item, dict) and item.get("snapshot_id") == snapshot_id
                and safe_id(item.get("requirement_id")) and safe_id(item.get("requirement_version_id")),
                "snapshot_membership_invalid")
        ids.add(item["requirement_id"])
        pairs.add((item["requirement_id"], item["requirement_version_id"]))
    require(len(ids) == len(pairs) == 3, "snapshot_membership_invalid")
    return pairs


def verify_observed_batch(api, expected: ExpectedBatch, output: Path):
    """Validate exact durable identities, then independently verify three actual DOCX bytes."""
    e = expected
    prefix = "/v1/requirement-schedules/" + e.schedule_id
    schedule = api.get(prefix)
    require(schedule.get("schedule_id") == e.schedule_id and schedule.get("requirement_set_id") == e.set_id,
            "schedule_identity_mismatch")
    version = api.get(prefix + "/versions/" + e.schedule_version_id)
    require(version.get("schedule_id") == e.schedule_id and version.get("schedule_version_id") == e.schedule_version_id
            and version.get("status") in ("approved", "retired") and version.get("run_policy") == "all_active"
            and sha(version.get("config_sha256")), "schedule_version_mismatch")
    source = api.get("/v1/requirement-sources/" + e.source_id)
    require(source.get("source_id") == e.source_id and source.get("source_type") == "sql_query"
            and source.get("source_mode") == "authoritative_snapshot", "source_identity_mismatch")
    sets = api.get("/v1/requirement-sets").get("items")
    require(isinstance(sets, list), "set_identity_mismatch")
    matches = [x for x in sets if isinstance(x, dict) and x.get("requirement_set_id") == e.set_id]
    require(len(matches) == 1 and matches[0].get("source_id") == e.source_id, "set_identity_mismatch")
    batch = api.get(prefix + "/runs/" + e.batch_id)
    require(batch.get("batch_run_id") == e.batch_id and batch.get("schedule_id") == e.schedule_id
            and batch.get("schedule_version_id") == e.schedule_version_id and batch.get("trigger_type") == "scheduled"
            and instant(batch.get("scheduled_for")) == instant(e.scheduled_for), "batch_identity_mismatch")
    require(batch.get("state") == "completed" and all(type(batch.get(k)) is int and batch[k] == n
            for k, n in (("selected_count", 3), ("skipped_count", 0), ("success_count", 3), ("failure_count", 0))),
            "batch_not_successful")
    sid = batch.get("snapshot_id")
    require(safe_id(sid) and sid != e.before_snapshot_id, "fresh_snapshot_missing")
    snap = api.get("/v1/requirement-snapshots/" + sid)
    before = api.get("/v1/requirement-snapshots/" + e.before_snapshot_id)
    for row, identity in ((snap, sid), (before, e.before_snapshot_id)):
        require(row.get("snapshot_id") == identity and row.get("requirement_set_id") == e.set_id
                and row.get("import_profile_version_id") == e.profile_version_id, "snapshot_identity_mismatch")
    run_id = snap.get("import_run_id")
    require(safe_id(run_id) and safe_id(before.get("import_run_id")) and run_id != before["import_run_id"]
            and sha(snap.get("source_snapshot_sha256")), "fresh_import_missing")
    imp = api.get("/v1/requirement-import-runs/" + run_id)
    require(imp.get("import_run_id") == run_id and imp.get("source_id") == e.source_id
            and imp.get("import_profile_version_id") == e.profile_version_id
            and imp.get("source_sha256") == snap["source_snapshot_sha256"]
            and imp.get("actor_id") == "requirement-schedule-worker" and imp.get("status") == "committed"
            and all(type(imp.get(k)) is int and imp[k] == n for k,n in
                    (("row_count",3),("accepted_count",3),("rejected_count",0))), "refresh_import_mismatch")
    # materialized_at may use the worker's captured logical clock before SQL read.
    # Do not assert wall-clock transaction ordering from that logical timestamp.
    require(instant(before.get("activated_at")) < instant(snap.get("activated_at"))
            and instant(e.scheduled_for) <= instant(imp.get("started_at")) <= instant(imp.get("completed_at"))
            and instant(imp.get("started_at")) <= instant(snap.get("activated_at")) <= instant(batch.get("completed_at"))
            and instant(imp.get("completed_at")) <= instant(batch.get("completed_at")), "refresh_time_mismatch")
    members = three_members(api.get("/v1/requirement-snapshots/" + sid + "/items").get("items"), sid)
    items = batch.get("items")
    require(isinstance(items,list) and len(items)==3, "batch_item_count_mismatch")
    pairs, item_ids, remote_ids = set(), set(), set()
    for item in items:
        require(isinstance(item,dict) and all(safe_id(item.get(k)) for k in
                ("run_item_id","requirement_id","requirement_version_id","remote_job_id"))
                and item.get("selection_status")=="selected" and item.get("execution_state")=="completed"
                and item.get("remote_job_state")=="completed" and not item.get("error_code")
                and item.get("artifact_reconciled_at") is not None and sha(item.get("artifact_sha256")),
                "item_not_successful")
        pairs.add((item["requirement_id"],item["requirement_version_id"]))
        item_ids.add(item["run_item_id"]);remote_ids.add(item["remote_job_id"])
    require(pairs==members and len(item_ids)==len(remote_ids)==3, "batch_membership_mismatch")
    output.mkdir(parents=True, exist_ok=False)
    evidence = []
    for item in items:
        identity = item["run_item_id"]
        data = api.get_bytes("/v1/operator-e2e/batches/" + e.batch_id + "/items/" + identity + "/artifact")
        verified = validate_downloaded_artifact(data, identity + ".docx", item["artifact_sha256"], output / (identity + ".docx"))
        evidence.append({"run_item_id": identity, "sha256": verified["actual_sha256"]})
    return {"schema":"sraf_sql_observed_batch_v1","result":"PASS","scope":"OBSERVED_BATCH_ONLY",
            "full_live_acceptance":False,"source_attestation":False,
            "schedule_id":e.schedule_id,"batch_run_id":e.batch_id,"requirement_set_id":e.set_id,
            "source_id":e.source_id,"schedule_version_id":e.schedule_version_id,
            "profile_version_id":e.profile_version_id,"before_snapshot_id":e.before_snapshot_id,
            "snapshot_id":sid,"import_run_id":run_id,"scheduled_for":e.scheduled_for,
            "artifact_count":len(evidence),"artifacts":evidence,"control_plane_writes":0}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("schedule-id","batch-id","set-id","source-id","schedule-version-id","profile-version-id","before-snapshot-id","scheduled-for"):
        parser.add_argument("--"+name,required=True)
    parser.add_argument("--env-file",type=Path,default=Path("operator_e2e/e2e.env.local"))
    parser.add_argument("--ca-bundle",type=Path)
    parser.add_argument("--output-dir",type=Path,required=True)
    args=parser.parse_args(argv)
    api=None
    try:
        expected=ExpectedBatch(**{k:getattr(args,k) for k in ExpectedBatch.__dataclass_fields__})
        env=load_e2e_environment(args.env_file,dict(os.environ))
        require(not args.output_dir.exists(),"output_exists")
        api=ReadOnlyApi(env.get("SRA_E2E_BASE_URL") or "http://127.0.0.1:9002",
                        env.get("SRA_E2E_EDITOR_TOKEN"),args.ca_bundle)
        receipt=verify_observed_batch(api,expected,args.output_dir)
        with (args.output_dir/"receipt.json").open("x",encoding="utf-8") as stream:
            json.dump(receipt,stream,ensure_ascii=False,indent=2)
        print(json.dumps(receipt,ensure_ascii=False))
        return 0
    except VerificationError as exc:
        print(json.dumps({"result":"FAIL","category":str(exc),"full_live_acceptance":False}))
    except HarnessFailure as exc:
        print(json.dumps({"result":"FAIL","category":exc.category,"full_live_acceptance":False}))
    except Exception:
        print(json.dumps({"result":"FAIL","category":"verification_error","full_live_acceptance":False}))
    finally:
        if api is not None:api.close()
    return 3


if __name__=="__main__":
    raise SystemExit(main())
