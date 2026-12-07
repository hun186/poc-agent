from __future__ import annotations
import hashlib, json, re, uuid
from typing import Any
from .report_job_store import InitialReportRef, ReportJobStore
from .sraf_handoff_archive import HandoffArchive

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
               handoff_archive: HandoffArchive | None = None):
    logical = sanitize_filename(filename)
    session = session_id.strip() if session_id and session_id.strip() else f"report-job-{uuid.uuid4().hex}"
    normalized = {"prompt": prompt if register_adaptive else prompt.strip(), "filename": logical, "session_id": session_id.strip() if session_id and session_id.strip() else None,
                  "model": model, "options": options, "metadata": metadata}
    return store.create(job_id=f"rpt_{uuid.uuid4().hex}", request_hash=normalized_hash(normalized),
                        idempotency_key=idempotency_key.strip() if idempotency_key else None,
                        prompt=normalized["prompt"], filename=logical, session_id=session, model=model,
                        options=options, metadata=metadata, owner_kind=owner_kind, owner_id=owner_id,
                         max_active_jobs=max_active_jobs, register_adaptive=register_adaptive,
                         **({"initial_report_ref": initial_report_ref} if initial_report_ref is not None else {}),
                         **({"handoff_archive": handoff_archive} if handoff_archive is not None else {}))


_SAFE_BROWSER_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


def browser_status_url(job_id: str) -> str | None:
    """Browser prefill only: never contains a token or bypasses Job ownership."""
    if not isinstance(job_id, str) or not _SAFE_BROWSER_JOB_ID.fullmatch(job_id):
        return None
    return f"/report-jobs#job={job_id}"
