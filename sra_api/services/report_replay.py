"""Owned fixed-evidence records in the existing Report Job SQLite store."""
from hashlib import sha256

from agent.report_replay import MAX_SNAPSHOT_BYTES, load_snapshot
from api.security.scopes import REPORT_JOB_CREATE, REPORT_JOB_DOWNLOAD, REPORT_JOB_READ

CAPTURE_OPTION = "sraf_report_input_owner_v1"
REPLAY_OPTION = "sraf_report_replay_v1"
SCOPES = (REPORT_JOB_READ, REPORT_JOB_DOWNLOAD, REPORT_JOB_CREATE)


def store_snapshot(con, job_id: str, binding: str, raw: bytes):
    con.execute("""CREATE TABLE IF NOT EXISTS sraf_report_job_inputs (
                  job_id TEXT PRIMARY KEY, owner_binding TEXT NOT NULL,
                  input_json BLOB NOT NULL, input_digest TEXT NOT NULL,
                  FOREIGN KEY(job_id) REFERENCES report_jobs(job_id))""")
    con.execute("INSERT INTO sraf_report_job_inputs VALUES (?, ?, ?, ?)",
                (job_id, binding, raw, sha256(raw).hexdigest()))


def owned_snapshot(store, job_id: str, owner: str, binding: str):
    con = store._connect()
    try:
        if not con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sraf_report_job_inputs'"
        ).fetchone():
            return None
        row = con.execute(
            """SELECT input_json,input_digest
               FROM sraf_report_job_inputs i JOIN report_jobs j ON i.job_id=j.job_id
               WHERE i.job_id=? AND i.owner_binding=? AND j.owner_kind='user'
                 AND j.owner_id=? AND j.status='completed'
                 AND j.docx_basename=j.job_id||'.docx'
                 AND typeof(input_json)='blob' AND length(input_json) BETWEEN 1 AND ?""",
            (job_id, binding, owner, MAX_SNAPSHOT_BYTES),
        ).fetchone()
        if row is None or sha256(row["input_json"]).hexdigest() != row["input_digest"]:
            return None
        return load_snapshot(row["input_json"])
    finally:
        con.close()


def recent_versions(store, root_id: str, owner: str, binding: str):
    con = store._connect()
    try:
        return [dict(row) for row in con.execute(
            """SELECT job_id,status,filename,created_at FROM report_jobs
               WHERE owner_kind='user' AND owner_id=?
                 AND CASE WHEN json_valid(options_json) THEN
                   json_extract(options_json, '$.sraf_report_replay_v1.root_job_id')=? AND
                   json_extract(options_json, '$.sraf_report_replay_v1.owner_binding')=? ELSE 0 END
               ORDER BY created_at DESC,job_id DESC LIMIT 20""",
            (owner, root_id, binding),
        )]
    finally:
        con.close()


def summary(snapshot):
    if snapshot is None:
        return None
    usage = snapshot["result"]["evidence_usage"]
    generation = usage.get("generation", {})
    return {
        "writing": snapshot["writing"],
        "model": snapshot["wire"]["model"], "timeout_seconds": snapshot["wire"]["timeout"],
        "input_evidence": usage["llm_input"], "elapsed_seconds": snapshot["elapsed"],
        "input_tokens": generation.get("input_tokens"), "output_tokens": generation.get("output_tokens"),
        "requested_output_tokens": generation.get("requested_output_tokens"),
        "stop_reason": {"truncated": "length", "stopped": "stop"}.get(generation.get("status")),
        "truncated": {"truncated": True, "stopped": False}.get(generation.get("status")),
    }
