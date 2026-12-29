from __future__ import annotations
import os
import re
from typing import Literal
from pathlib import Path
from datetime import datetime, timezone
import zipfile
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from agent.report_preferences import ReportWritingOverrides, ReportWritingPreferences
from api.services.report_writing_profile import request_report_writing
from agent.report_candidate_replay import (
    CANDIDATE_MODE, FIXED_MODE, MAX_COMPARISON_EVIDENCE, candidate_snapshot_status,
)
from api.services.report_replay import (
    CAPTURE_OPTION, REPLAY_OPTION, SCOPES as REPLAY_SCOPES,
    owned_snapshot, recent_versions, summary as replay_summary,
)
from api.services.report_job_service import DEFAULT_REPORT_MODEL, create_job, normalized_hash, browser_status_url as _browser_status_url, observed_job_timing, uncalibrated_word_eta
from api.services.report_job_store import (
    ADAPTIVE_JOB_OPTION, CHAT_DEEP_KEY_PREFIX, WRITING_JOB_OPTION,
    IdempotencyConflict, ReportJobAdmissionFull,
)
from api.security.models import AuthPrincipal
from api.security.principal import require_scopes
from api.security.scopes import REPORT_JOB_ADMIN, REPORT_JOB_CREATE, REPORT_JOB_DOWNLOAD, REPORT_JOB_READ, REPORT_LEGACY_DOWNLOAD
from api.services.editor_audit import append_audit_event
from api.services.export_word_service import ExportWordService
from shared.http.download_filename import build_content_disposition
from api.services.sraf_session_namespace import is_reserved_session
from api.services.sraf_deep_scope_policy import binding_for_principal, bound_deep_owner_matches
from api.services.sraf_ordinary_retention import _current_binding
from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
from api.services.sraf_nround_owned_progress import NroundOwnedProgressError, get_owned_nround_progress

router = APIRouter(prefix="/v1/report/jobs", tags=["report jobs"])
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

class ReportJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1)
    filename: str | None = Field(default=None, max_length=180)
    session_id: str | None = Field(default=None, max_length=240)
    model: str = DEFAULT_REPORT_MODEL
    options: dict = Field(default_factory=dict, max_length=0)
    report_preferences: ReportWritingOverrides | None = None
    metadata: dict = Field(default_factory=dict)




def _store(request: Request): return request.app.state.report_job_store

def _max_active_jobs() -> int | None:
    """Optional process-wide admission ceiling; zero keeps legacy behavior."""
    raw = os.getenv("REPORT_JOBS_MAX_ACTIVE", "0")
    try:
        value = int(raw)
    except (ValueError, TypeError) as exc:
        raise RuntimeError("invalid_REPORT_JOBS_MAX_ACTIVE") from exc
    if not 0 <= value <= 10000:
        raise RuntimeError("invalid_REPORT_JOBS_MAX_ACTIVE")
    return value or None
def _view(job):
    result = job.to_dict()
    result.pop("prompt", None); result.pop("request_hash", None); result.pop("idempotency_key", None); result.pop("docx_basename", None)
    result["options"].pop(WRITING_JOB_OPTION, None)
    result["options"].pop(CAPTURE_OPTION, None)
    if result["options"].pop(REPLAY_OPTION, None) is not None:
        result["execution_mode"] = ("same_candidates" if job.options[REPLAY_OPTION].get("mode") == CANDIDATE_MODE
                                    else "fixed_evidence")
    if ADAPTIVE_JOB_OPTION in job.options:
        # Do not return internal retrieval scope, index names or facets.
        result["options"] = {}
        result["metadata"] = {}
        result["execution_mode"] = "adaptive_multiround"
    result["status_url"] = f"/v1/report/jobs/{job.job_id}"
    result["download_url"] = f"/v1/report/jobs/{job.job_id}/word"
    result["browser_status_url"] = _browser_status_url(job.job_id)
    # A stage is an actual Worker checkpoint. Long duration is only a
    # clock-based observation, never proof of stalled SDK, GPU queue or timeout.
    now = datetime.now(timezone.utc)
    active = job.status in ("queued", "running")
    elapsed = None
    if active and job.phase_updated_at:
        try:
            since = datetime.fromisoformat(job.phase_updated_at)
            if since.utcoffset() is not None and since <= now:
                elapsed = round((now - since).total_seconds(), 3)
        except (ValueError, TypeError, OverflowError):
            pass
    result["progress"] = {
        "phase": job.phase,
        "elapsed_seconds": elapsed,
        "long_running": bool(active and elapsed is not None and elapsed >= 30.0),
        "observation": (
            "duration_unavailable" if active and elapsed is None else
            "long_running" if active and elapsed >= 30.0 else
            "active" if active else "terminal"
        ),
        "failure_category": job.failure_category if job.status == "failed" else None,
        "timing": observed_job_timing(job, now=now),
        "eta": uncalibrated_word_eta(job),
    }
    return result

@router.post("", status_code=202, responses={409: {"description": "Idempotency conflict"}})
def submit(payload: ReportJobCreate, request: Request, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"), principal: AuthPrincipal = Depends(require_scopes(REPORT_JOB_CREATE))):
    if is_reserved_session(payload.session_id):
        raise HTTPException(400, "Reserved chat session namespace")
    if idempotency_key and idempotency_key.strip().startswith((CHAT_DEEP_KEY_PREFIX, "report-replay-v1:")):
        raise HTTPException(400, "Reserved Idempotency-Key namespace")
    try:
        override = payload.report_preferences
        job, _ = create_job(_store(request), idempotency_key=idempotency_key,
                            owner_kind=principal.kind, owner_id=principal.subject,
                            max_active_jobs=_max_active_jobs(), writing_override=override,
                            capture_binding=_replay_binding(principal),
                            snapshot_writing=lambda: request_report_writing(principal, override, strict=True),
                            **payload.model_dump(exclude={"report_preferences"}))
    except IdempotencyConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ReportJobAdmissionFull as exc:
        raise HTTPException(429, "Report job queue is full", headers={"Retry-After": "30"}) from exc
    return {"job_id": job.job_id, "status": job.status, "status_url": f"/v1/report/jobs/{job.job_id}", "download_url": f"/v1/report/jobs/{job.job_id}/word", "browser_status_url": _browser_status_url(job.job_id)}

def _authorized(job, principal):
    if REPLAY_OPTION in job.options:
        binding = _replay_binding(principal)
        return (binding is not None and job.owner_kind == "user" and job.owner_id == principal.subject
                and job.options[REPLAY_OPTION].get("owner_binding") == binding)
    if ADAPTIVE_JOB_OPTION in job.options:
        return bound_deep_owner_matches(job, principal)
    return REPORT_JOB_ADMIN in principal.scopes or (job.owner_kind == principal.kind and job.owner_id == principal.subject)

def _audit_admin_cross_owner(job, principal, operation):
    if REPORT_JOB_ADMIN in principal.scopes and (job.owner_kind != principal.kind or job.owner_id != principal.subject):
        append_audit_event({
            "action": "security.report_job_admin_cross_owner_access",
            "principal_kind": principal.kind,
            "subject": principal.subject,
            "job_id": job.job_id,
            "operation": operation,
        })

def _audit_owner_mismatch(job, principal, operation):
    append_audit_event({
        "action": "security.authorization_denied",
        "reason": "job_owner_mismatch",
        "principal_kind": principal.kind,
        "subject": principal.subject,
        "job_id": job.job_id,
        "operation": operation,
    })

@router.get("")
def list_my_jobs(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    status: Literal["queued", "running", "completed", "failed", "interrupted", "cancelled"] | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_scopes(REPORT_JOB_READ)),
    include_titles: bool = False,
):
    """Owner-scoped, read-only list; admin scope never grants global enumeration."""
    # A title can contain report information: require the existing dual
    # download scopes/current user, without changing legacy Job enumeration.
    title_binding = _initial_history_binding(principal) if include_titles else None
    items = _store(request).list_owned_summaries(
        owner_kind=principal.kind,
        owner_id=principal.subject,
        limit=limit,
        offset=offset,
        status=status,
        deep_owner_binding=title_binding or binding_for_principal(principal),
        include_initial_titles=title_binding is not None,
    )
    result = {"items": items, "limit": limit, "offset": offset, "status": status}
    if include_titles:
        if title_binding is not None and _initial_history_binding(principal) != title_binding:
            raise HTTPException(404, "Report history unavailable", headers=_INITIAL_HISTORY_HEADERS)
        return JSONResponse(result, headers=_INITIAL_HISTORY_HEADERS)
    return result


_INITIAL_HISTORY_SCOPES = frozenset({REPORT_JOB_READ, REPORT_JOB_DOWNLOAD, REPORT_LEGACY_DOWNLOAD})
_INITIAL_HISTORY_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                            "X-Content-Type-Options": "nosniff"}


def _initial_history_binding(principal):
    try:
        return _current_binding(principal, required=_INITIAL_HISTORY_SCOPES)
    except Exception:
        return None


@router.get("/initial-reports")
def list_ordinary_initial_reports(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=65535),
    include_titles: bool = False,
    principal: AuthPrincipal = Depends(require_scopes(REPORT_JOB_READ, REPORT_JOB_DOWNLOAD,
                                                      REPORT_LEGACY_DOWNLOAD)),
):
    """Exact current user only; metadata is not a download capability."""
    binding = _initial_history_binding(principal)
    if binding is None:
        raise HTTPException(404, "Initial report history unavailable", headers=_INITIAL_HISTORY_HEADERS)
    try:
        items, has_more = _store(request).list_ordinary_initial(
            owner_id=principal.subject, owner_binding=binding, limit=limit, offset=offset,
            include_titles=include_titles)
    except Exception:
        raise HTTPException(503, "Initial report history unavailable",
                            headers=_INITIAL_HISTORY_HEADERS) from None
    if _initial_history_binding(principal) != binding:
        raise HTTPException(404, "Initial report history unavailable", headers=_INITIAL_HISTORY_HEADERS)
    return JSONResponse({"items": items, "limit": limit, "offset": offset, "has_more": has_more},
                        headers=_INITIAL_HISTORY_HEADERS)


class ReportHistorySearch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keyword: str = Field(min_length=1, max_length=100)
    limit: int = Field(default=20, ge=1, le=100, strict=True)
    offset: int = Field(default=0, ge=0, le=65535, strict=True)
    status: Literal["queued", "running", "completed", "failed", "interrupted", "cancelled"] | None = None


def _history_search_keyword(body):
    from api.services.report_job_store import ReportJobStore
    try:
        return ReportJobStore._history_keyword(body.keyword)
    except ValueError:
        raise HTTPException(422, "Invalid history keyword", headers=_INITIAL_HISTORY_HEADERS) from None


@router.post("/history-search")
def search_my_jobs(
    body: ReportHistorySearch, request: Request,
    principal: AuthPrincipal = Depends(require_scopes(REPORT_JOB_READ)),
):
    """Read-only explicit search; never search prompts or report bodies."""
    keyword = _history_search_keyword(body)
    if body.offset > 10000:
        raise HTTPException(422, "Invalid history offset", headers=_INITIAL_HISTORY_HEADERS)
    title_binding = _initial_history_binding(principal)
    binding = title_binding or binding_for_principal(principal)
    try:
        items = _store(request).list_owned_summaries(
            owner_kind=principal.kind, owner_id=principal.subject, limit=body.limit,
            offset=body.offset, status=body.status, deep_owner_binding=binding,
            include_initial_titles=title_binding is not None, keyword=keyword)
    except Exception:
        raise HTTPException(503, "Report history unavailable", headers=_INITIAL_HISTORY_HEADERS) from None
    if (binding_for_principal(principal) != binding
            or (title_binding is not None and _initial_history_binding(principal) != title_binding)):
        raise HTTPException(404, "Report history unavailable", headers=_INITIAL_HISTORY_HEADERS)
    return JSONResponse({"items": items, "limit": body.limit, "offset": body.offset,
                         "status": body.status, "search_applied": True},
                        headers=_INITIAL_HISTORY_HEADERS)


@router.post("/initial-reports/search")
def search_my_initial_reports(
    body: ReportHistorySearch, request: Request,
    principal: AuthPrincipal = Depends(require_scopes(REPORT_JOB_READ, REPORT_JOB_DOWNLOAD,
                                                      REPORT_LEGACY_DOWNLOAD)),
):
    keyword = _history_search_keyword(body)
    if body.status is not None:
        raise HTTPException(422, "Invalid initial history status", headers=_INITIAL_HISTORY_HEADERS)
    binding = _initial_history_binding(principal)
    if binding is None:
        raise HTTPException(404, "Initial report history unavailable", headers=_INITIAL_HISTORY_HEADERS)
    try:
        items, has_more = _store(request).list_ordinary_initial(
            owner_id=principal.subject, owner_binding=binding, limit=body.limit,
            offset=body.offset, include_titles=True, keyword=keyword)
    except Exception:
        raise HTTPException(503, "Initial report history unavailable",
                            headers=_INITIAL_HISTORY_HEADERS) from None
    if _initial_history_binding(principal) != binding:
        raise HTTPException(404, "Initial report history unavailable", headers=_INITIAL_HISTORY_HEADERS)
    return JSONResponse({"items": items, "limit": body.limit, "offset": body.offset,
                         "has_more": has_more, "search_applied": True},
                        headers=_INITIAL_HISTORY_HEADERS)


@router.get("/initial-reports/{report_id}/word")
def download_ordinary_initial_report(
    report_id: str, request: Request,
    principal: AuthPrincipal = Depends(require_scopes(REPORT_JOB_READ, REPORT_JOB_DOWNLOAD,
                                                      REPORT_LEGACY_DOWNLOAD)),
):
    """Read exact original snapshot, never current session or a new model call."""
    binding = _initial_history_binding(principal)
    if binding is None:
        raise HTTPException(404, "Archived initial report unavailable", headers=_INITIAL_HISTORY_HEADERS)
    out = _store(request).read_ordinary_initial(report_id=report_id, owner_id=principal.subject,
                                                owner_binding=binding)
    if out is None or _initial_history_binding(principal) != binding:
        raise HTTPException(404, "Archived initial report unavailable", headers=_INITIAL_HISTORY_HEADERS)
    try:
        data, filename = ExportWordService().build_docx_bytes(out, filename="initial-report.docx")
    except Exception:
        raise HTTPException(500, "Initial report export failed", headers=_INITIAL_HISTORY_HEADERS) from None
    if _initial_history_binding(principal) != binding:
        raise HTTPException(404, "Archived initial report unavailable", headers=_INITIAL_HISTORY_HEADERS)
    return Response(data, media_type=DOCX, headers={
        **_INITIAL_HISTORY_HEADERS, "Content-Disposition": build_content_disposition(filename),
    })


class ReportRegeneration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["fixed_input", "same_candidates"] = FIXED_MODE
    evidence_limit: int | None = Field(default=None, strict=True, ge=1, le=MAX_COMPARISON_EVIDENCE)

    @model_validator(mode="after")
    def check_evidence_limit(self):
        if (self.mode == CANDIDATE_MODE) != (self.evidence_limit is not None):
            raise ValueError("evidence_limit is required only for same_candidates")
        return self

    report_preferences: ReportWritingOverrides = Field(default_factory=ReportWritingOverrides)


def _replay_binding(principal):
    try:
        return _current_binding(principal, required=frozenset(REPLAY_SCOPES))
    except Exception:
        return None


def _owned_replay_job(store, job_id, principal, binding):
    job = store.get(job_id)
    if (binding is None or job is None or job.owner_kind != "user"
            or job.owner_id != principal.subject
            or (REPLAY_OPTION in job.options and not _authorized(job, principal))):
        raise HTTPException(404, "Report job not found", headers=_INITIAL_HISTORY_HEADERS)
    return job


@router.get("/{job_id}/regeneration")
def regeneration_details(
    job_id: str, request: Request,
    principal: AuthPrincipal = Depends(require_scopes(*REPLAY_SCOPES)),
):
    store = _store(request)
    binding = _replay_binding(principal)
    job = _owned_replay_job(store, job_id, principal, binding)
    replay = job.options.get(REPLAY_OPTION)
    root_id = replay["root_job_id"] if replay else job_id
    original = owned_snapshot(store, root_id, job.owner_id, binding)
    selected = owned_snapshot(store, job_id, job.owner_id, binding) if replay else original
    versions = recent_versions(store, root_id, job.owner_id, binding) if original else []
    if _replay_binding(principal) != binding:
        raise HTTPException(404, "Report job not found", headers=_INITIAL_HISTORY_HEADERS)
    from agent.report_agent import candidate_replay_settings_match, replay_generation_matches
    candidate_status = candidate_snapshot_status(original)
    if candidate_status == "available" and not candidate_replay_settings_match(original):
        candidate_status = "selection_settings_changed"
    return JSONResponse({
        "candidate_comparison": {"status": candidate_status, "max_evidence_limit": MAX_COMPARISON_EVIDENCE},
        "status": ("available" if original and replay_generation_matches(original)
                   else "generation_settings_changed" if original else "snapshot_unavailable"),
        "root_job_id": root_id, "selected_job_id": job_id, "selected_status": job.status,
        "original": replay_summary(original), "selected": replay_summary(selected),
        "versions": versions,
    }, headers=_INITIAL_HISTORY_HEADERS)


@router.post("/{job_id}/regeneration", status_code=202)
def regenerate(
    job_id: str, request: Request, payload: ReportRegeneration,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=128),
    principal: AuthPrincipal = Depends(require_scopes(*REPLAY_SCOPES)),
):
    store = _store(request)
    binding = _replay_binding(principal)
    job = _owned_replay_job(store, job_id, principal, binding)
    parent = job.options.get(REPLAY_OPTION)
    root_id = parent["root_job_id"] if parent else job_id
    original = owned_snapshot(store, root_id, job.owner_id, binding)
    if original is None:
        raise HTTPException(409, "report_input_snapshot_unavailable", headers=_INITIAL_HISTORY_HEADERS)
    selected = owned_snapshot(store, job_id, job.owner_id, binding) if parent else original
    if selected is None:
        raise HTTPException(409, "report_input_snapshot_unavailable", headers=_INITIAL_HISTORY_HEADERS)
    from agent.report_agent import candidate_replay_settings_match, replay_generation_matches

    def freeze_preferences():
        # The store returns an already admitted idempotent Job before invoking
        # this callback. Deployment changes only affect new admission.
        if not replay_generation_matches(original):
            raise HTTPException(409, "report_generation_settings_changed", headers=_INITIAL_HISTORY_HEADERS)
        if payload.mode == CANDIDATE_MODE:
            if candidate_snapshot_status(original) != "available":
                raise HTTPException(409, "report_candidate_snapshot_unavailable", headers=_INITIAL_HISTORY_HEADERS)
            if not candidate_replay_settings_match(original):
                raise HTTPException(409, "report_candidate_settings_changed", headers=_INITIAL_HISTORY_HEADERS)
        return ReportWritingPreferences.model_validate({
            **selected["writing"], **payload.report_preferences.values(),
        })

    if not idempotency_key.strip():
        raise HTTPException(422, "Invalid Idempotency-Key", headers=_INITIAL_HISTORY_HEADERS)
    if _replay_binding(principal) != binding:
        raise HTTPException(404, "Report job not found", headers=_INITIAL_HISTORY_HEADERS)
    key = "report-replay-v1:" + normalized_hash({"key": idempotency_key.strip(), "owner": binding})
    options = {"root_job_id": root_id, "source_job_id": job_id, "owner_binding": binding}
    if payload.mode == CANDIDATE_MODE:
        options.update(mode=CANDIDATE_MODE, evidence_limit=payload.evidence_limit)
    try:
        created, _ = create_job(
            store, prompt=original["result"]["q0"], filename=None, session_id=None,
            model=DEFAULT_REPORT_MODEL, idempotency_key=key, metadata={},
            options={REPLAY_OPTION: options},
            owner_kind="user", owner_id=job.owner_id,
            max_active_jobs=_max_active_jobs(), writing_override=payload.report_preferences,
            snapshot_writing=freeze_preferences,
        )
    except IdempotencyConflict as exc:
        raise HTTPException(409, str(exc), headers=_INITIAL_HISTORY_HEADERS) from exc
    except ReportJobAdmissionFull as exc:
        raise HTTPException(429, "Report job queue is full",
                            headers={**_INITIAL_HISTORY_HEADERS, "Retry-After": "30"}) from exc
    return JSONResponse({"job_id": created.job_id, "status": created.status,
                         "browser_status_url": _browser_status_url(created.job_id)},
                        status_code=202, headers=_INITIAL_HISTORY_HEADERS)


@router.get("/{job_id}", responses={404: {"description": "Not found"}})
def status(job_id: str, request: Request, principal: AuthPrincipal = Depends(require_scopes(REPORT_JOB_READ))):
    job = _store(request).get(job_id)
    if not job: raise HTTPException(404, "Report job not found")
    if not _authorized(job, principal):
        _audit_owner_mismatch(job, principal, "read")
        raise HTTPException(404, "Report job not found")
    _audit_admin_cross_owner(job, principal, "read")
    result = _view(job)
    # Only exact owners may discover the optional count-only checkpoint.
    # An unavailable checkpoint must not disrupt authoritative Job status.
    result["nround_progress_available"] = False
    if job.owner_kind == principal.kind and job.owner_id == principal.subject:
        store = _store(request)
        try:
            result["nround_progress_available"] = get_owned_nround_progress(
                report_store=store, checkpoint_store=NroundCheckpointStore(store.db_path),
                job_id=job_id, owner_kind=principal.kind, owner_id=principal.subject,
                deep_owner_binding=binding_for_principal(principal),
            ) is not None
        except NroundOwnedProgressError:
            pass
    return result

@router.post("/{job_id}/cancel", responses={
    200: {"description": "Queued job cancelled"},
    404: {"description": "Not found"},
    409: {"description": "Already started; running cancellation is not supported"},
})
def cancel(job_id: str, request: Request, principal: AuthPrincipal = Depends(require_scopes(REPORT_JOB_CREATE))):
    job = _store(request).get(job_id)
    if not job or not _authorized(job, principal):
        if job:
            _audit_owner_mismatch(job, principal, "cancel")
        raise HTTPException(404, "Report job not found")
    _audit_admin_cross_owner(job, principal, "cancel")
    if not _store(request).cancel_queued(
        job_id, owner_kind=job.owner_kind, owner_id=job.owner_id
    ):
        raise HTTPException(409, "Only queued report jobs can be cancelled")
    return {"job_id": job_id, "status": "cancelled"}


@router.get("/{job_id}/word", responses={200: {"content": {DOCX: {"schema": {"type": "string", "format": "binary"}}}}, 404: {"description": "Not found"}, 409: {"description": "Not completed"}, 500: {"description": "Artifact unavailable"}})
def download(job_id: str, request: Request, principal: AuthPrincipal = Depends(require_scopes(REPORT_JOB_DOWNLOAD))):
    job = _store(request).get(job_id)
    if not job: raise HTTPException(404, "Report job not found")
    if not _authorized(job, principal):
        _audit_owner_mismatch(job, principal, "download")
        raise HTTPException(404, "Report job not found")
    _audit_admin_cross_owner(job, principal, "download")
    if job.status != "completed": raise HTTPException(409, f"Report job is {job.status}")
    expected = f"{job.job_id}.docx"
    if job.docx_basename != expected: raise HTTPException(500, "Completed report artifact is invalid")
    root = Path(request.app.state.report_jobs_reports_root).resolve()
    path = (root / expected).resolve()
    try:
        path.relative_to(root)
        valid = path.is_file() and zipfile.is_zipfile(path)
    except (ValueError, OSError): valid = False
    if not valid: raise HTTPException(500, "Completed report artifact is unavailable")
    headers = ({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
               if ADAPTIVE_JOB_OPTION in job.options or REPLAY_OPTION in job.options else None)
    return FileResponse(path, media_type=DOCX, filename=job.filename or "report.docx", headers=headers)



@router.get("/{job_id}/initial-word",
            responses={200: {"content": {DOCX: {"schema": {"type": "string", "format": "binary"}}}},
                       404: {"description": "Archived initial report unavailable"}})
def download_initial_word(
    job_id: str, request: Request,
    principal: AuthPrincipal = Depends(require_scopes(REPORT_JOB_DOWNLOAD, REPORT_LEGACY_DOWNLOAD)),
):
    """Retrieve the original archived ordinary report, even before deep completion."""
    store = _store(request)
    job = store.get(job_id)
    if job is None or not bound_deep_owner_matches(job, principal):
        if job is not None:
            _audit_owner_mismatch(job, principal, "initial_download")
        raise HTTPException(404, "Archived initial report unavailable")
    binding = binding_for_principal(principal)
    if binding is None:
        raise HTTPException(404, "Archived initial report unavailable")
    out = store.get_initial_report_snapshot(job_id=job_id, owner_id=principal.subject,
                                            owner_binding=binding)
    if out is None:
        raise HTTPException(404, "Archived initial report unavailable")
    try:
        data, filename = ExportWordService().build_docx_bytes(out, filename="initial-report.docx")
    except Exception:
        raise HTTPException(500, "Initial report export failed") from None
    # Recheck current account generation after export. No signed capability,
    # admin bypass, fallback to latest session, or deep job execution.
    current = store.get(job_id)
    if (current is None or not bound_deep_owner_matches(current, principal)
            or binding_for_principal(principal) != binding):
        raise HTTPException(404, "Archived initial report unavailable")
    return Response(data, media_type=DOCX, headers={
        "Content-Disposition": build_content_disposition(filename),
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    })



@router.get("/{job_id}/initial-report")
def initial_report_availability(
    job_id: str, request: Request,
    principal: AuthPrincipal = Depends(require_scopes(REPORT_JOB_READ, REPORT_JOB_DOWNLOAD,
                                                     REPORT_LEGACY_DOWNLOAD)),
    detail: bool = False,
):
    """Explicit selected-job probe, not part of the recurring status poll.

    Check the actual bounded archive, not just the presence of a reference.
    A positive observation is not a capability or a promise of future delivery.
    """
    store = _store(request)
    job = store.get(job_id)
    if job is None or not bound_deep_owner_matches(job, principal):
        raise HTTPException(404, "Archived initial report unavailable")
    binding = binding_for_principal(principal)
    if binding is None:
        raise HTTPException(404, "Archived initial report unavailable")
    if detail:
        retention = store.get_initial_report_retention(job_id=job_id, owner_id=principal.subject,
                                                       owner_binding=binding)
        available = retention == "retained"
    else:
        available = store.get_initial_report_snapshot(job_id=job_id, owner_id=principal.subject,
                                                      owner_binding=binding) is not None
    current = store.get(job_id)
    if (current is None or not bound_deep_owner_matches(current, principal)
            or binding_for_principal(principal) != binding):
        raise HTTPException(404, "Archived initial report unavailable")
    result = {"available": available}
    if detail:
        result["retention"] = retention
    return JSONResponse(
        content=result,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                 "X-Content-Type-Options": "nosniff"},
    )
