"""Verify a schedule's completed Word against its durable Handoff receipt."""
from __future__ import annotations

from io import BytesIO
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import stat
import zipfile
import zlib

from config.deployment_bootstrap import KEY_NAME
from requirement_scheduler.execution import submission_id

_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_SHA256 = re.compile(r"[a-f0-9]{64}")
_MAX_BYTES = 64 * 1024 * 1024


class ScheduleWordError(ValueError):
    """An availability code safe to present to the schedule reader."""


def resolve_word(app, row):
    if row.get("selection_status") != "selected" or row.get("execution_state") != "completed":
        raise ScheduleWordError("word_not_produced")
    item = row.get("run_item_id")
    job_id = row.get("remote_job_id")
    if not isinstance(item, str) or not _SAFE_ID.fullmatch(item):
        raise ScheduleWordError("word_artifact_invalid")
    sid = submission_id(item)
    session = "requirement-handoff:" + sid
    digest = row.get("artifact_sha256")
    if (row.get("remote_job_state") != "completed" or not row.get("artifact_reconciled_at")
            or row.get("error_code") or row.get("submission_id") != sid
            or row.get("workflow_id") != "report_v1" or row.get("legacy_session_id") != session
            or not isinstance(job_id, str) or not _SAFE_ID.fullmatch(job_id)
            or not isinstance(digest, str) or not _SHA256.fullmatch(digest)):
        raise ScheduleWordError("word_artifact_invalid")
    try:
        job = app.state.report_job_store.get(job_id)
        root = Path(app.state.report_jobs_reports_root)
    except Exception:
        raise ScheduleWordError("word_unavailable") from None
    if job is None:
        raise ScheduleWordError("word_artifact_missing")
    if (job.job_id != job_id or job.owner_kind != "service"
            or job.owner_id != os.getenv("REQUIREMENT_HANDOFF_LOGICAL_PRINCIPAL", KEY_NAME)
            or job.session_id != session or job.idempotency_key != sid or job.options != {}
            or job.metadata != {"submission_id": sid, "workflow_id": "report_v1"}):
        raise ScheduleWordError("word_artifact_invalid")
    basename = f"{job_id}.docx"
    filename = job.filename
    if (job.status != "completed" or job.docx_basename != basename or not isinstance(filename, str)
            or any(char in filename for char in ("/", "\\", "\0"))
            or not filename.lower().endswith(".docx")
            or row.get("artifact_relative_path") != f"{item}/{filename}"):
        raise ScheduleWordError("word_artifact_invalid")
    return root / basename, filename, digest


def _file_status(path: Path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise ScheduleWordError("word_artifact_missing") from None
    except OSError:
        raise ScheduleWordError("word_artifact_invalid") from None
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_BYTES:
        raise ScheduleWordError("word_artifact_invalid")
    return info


def word_availability(app, row) -> str:
    try:
        path, _, _ = resolve_word(app, row)
        _file_status(path)
        return "word_available"
    except ScheduleWordError as exc:
        return str(exc)


def read_word(path: Path, digest: str) -> bytes:
    expected = _file_status(path)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(expected, opened):
                raise ValueError
            data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError
        with zipfile.ZipFile(BytesIO(data)) as package:
            names = package.namelist()
            if (len(names) != len(set(names))
                    or not {"[Content_Types].xml", "word/document.xml"}.issubset(names)):
                raise ValueError
            if any(PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts
                   or "\\" in name for name in names):
                raise ValueError
            if sum(entry.file_size for entry in package.infolist()) > 4 * _MAX_BYTES:
                raise ValueError
            if package.testzip() is not None:
                raise ValueError
        return data
    except FileNotFoundError:
        raise ScheduleWordError("word_artifact_missing") from None
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error):
        raise ScheduleWordError("word_artifact_invalid") from None
