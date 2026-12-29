from __future__ import annotations
import hashlib, json, re, uuid
from datetime import datetime, timezone
from typing import Any, Callable
from .report_job_store import InitialReportRef, ReportJobStore
from .sraf_handoff_archive import HandoffArchive
from .report_replay import CAPTURE_OPTION
from agent.report_preferences import ReportWritingOverrides, ReportWritingPreferences

DEFAULT_REPORT_MODEL = "SRA-Structured Retrieval Agent"

def sanitize_filename(value: str | None) -> str | None:
    if not value:
        return None
    name = re.sub(r"[\\/\x00-\x1f]+", "_", value).strip(" ._")[:180]
    if not name:
        name = "report.docx"
    if not name.lower().endswith(".docx"):
        name += ".docx"
    return name

def normalized_hash(data: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

def create_job(store: ReportJobStore, *, prompt: str, filename: str | None, session_id: str | None,
               model: str, options: dict, metadata: dict, idempotency_key: str | None,
               owner_kind: str | None = None, owner_id: str | None = None,
               max_active_jobs: int | None = None, register_adaptive: bool = False,
               initial_report_ref: InitialReportRef | None = None,
               handoff_archive: HandoffArchive | None = None,
               writing_override: ReportWritingOverrides | None = None,
               snapshot_writing: Callable[[], ReportWritingPreferences | None] | None = None,
               capture_binding: str | None = None):
    logical = sanitize_filename(filename)
    session = session_id.strip() if session_id and session_id.strip() else f"report-job-{uuid.uuid4().hex}"
    normalized = {"prompt": prompt if register_adaptive else prompt.strip(), "filename": logical, "session_id": session_id.strip() if session_id and session_id.strip() else None,
                  "model": model, "options": options, "metadata": metadata}
    # Hash the caller's request, not mutable Profile state. A retry retains
    # the original Job and its already-snapshotted effective preferences.
    if writing_override is not None and writing_override.values():
        normalized["report_preferences"] = writing_override.values()
    stored_options = {**options, CAPTURE_OPTION: capture_binding} if capture_binding else options
    return store.create(job_id=f"rpt_{uuid.uuid4().hex}", request_hash=normalized_hash(normalized),
                        idempotency_key=idempotency_key.strip() if idempotency_key else None,
                        prompt=normalized["prompt"], filename=logical, session_id=session, model=model,
                        options=stored_options, metadata=metadata, owner_kind=owner_kind, owner_id=owner_id,
                         max_active_jobs=max_active_jobs, register_adaptive=register_adaptive,
                         **({"snapshot_writing": snapshot_writing} if snapshot_writing is not None else {}),
                         **({"initial_report_ref": initial_report_ref} if initial_report_ref is not None else {}),
                         **({"handoff_archive": handoff_archive} if handoff_archive is not None else {}))


_SAFE_BROWSER_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


def browser_status_url(job_id: str) -> str | None:
    """Browser prefill only: never contains a token or bypasses Job ownership."""
    if not isinstance(job_id, str) or not _SAFE_BROWSER_JOB_ID.fullmatch(job_id):
        return None
    return f"/report-jobs#job={job_id}"


def _utc_timestamp(value):
    if type(value) is not str or not value or len(value) > 80:
        return None
    try:
        dt = datetime.fromisoformat(value)
        return dt.astimezone(timezone.utc) if dt.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


def observed_job_timing(job, *, now: datetime):
    """Persisted UTC clock differences, not monotonic calibration receipts.

    No history scan, profile inference, provider calls or estimate activation.
    Reject missing, inconsistent and future times instead of clamping to zero.
    """
    timing = {"queue_elapsed_seconds": None, "execution_elapsed_seconds": None,
              "total_elapsed_seconds": None}
    created = _utc_timestamp(job.created_at)
    started = _utc_timestamp(job.started_at)
    finished = _utc_timestamp(job.finished_at)
    if created is None or created > now:
        return timing
    terminal = job.status in ("completed", "failed", "cancelled", "interrupted")
    if job.status == "queued":
        if job.started_at is not None or job.finished_at is not None:
            return timing
        end = now
    elif job.status == "running":
        if started is None or job.finished_at is not None:
            return timing
        end = now
    elif terminal:
        if finished is None or finished > now:
            return timing
        if job.status in ("completed", "interrupted") and started is None:
            return timing
        if job.status == "cancelled" and job.started_at is not None:
            return timing
        end = finished
    else:
        return timing
    if end < created or (job.started_at is not None and started is None):
        return timing
    if started is not None and not created <= started <= end:
        return timing
    def seconds(a, b):
        return round((b - a).total_seconds(), 3)
    timing["queue_elapsed_seconds"] = seconds(created, started or end)
    timing["total_elapsed_seconds"] = seconds(created, end)
    if started is not None:
        timing["execution_elapsed_seconds"] = seconds(started, end)
    return timing


def uncalibrated_word_eta(job):
    """Explicit abstention; #756 remains an offline candidate estimator.

    The status path lacks independently attested complete live cohorts and
    current exact model/configuration/workload/load profiles. No numeric
    estimate is exposed even for a completed retrieval checkpoint.
    """
    terminal = job.status in ("completed", "failed", "cancelled", "interrupted")
    reason = ("job_terminal" if terminal else
              "queue_not_calibrated" if job.status == "queued" else
              "live_cohort_unavailable" if job.status == "running" else
              "job_state_unverified")
    return {"schema": "sraf_word_eta_status_v1",
            "status": "not_applicable" if terminal else "unknown",
            "reason": reason, "estimate_scope": "word_completion",
            "lower_ms": None, "upper_ms": None,
            "completion_guaranteed": False}
