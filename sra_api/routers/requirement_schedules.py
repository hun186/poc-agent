from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from api.routers.report_jobs import DOCX, _authorized as report_job_authorized
from api.security.principal import optional_principal
from api.security.scopes import REPORT_JOB_DOWNLOAD
from api.routers.editor_dependencies import authorize_role, current_user, require_db_operator, require_superuser
from api.services.auth_store import ROLE_DB_OPERATOR, ROLE_SUPERUSER, AuthUser
from api.services.editor_audit import append_audit_event
from requirement_scheduler.models import (
    COMMON_INSTRUCTION_BLOCKED, COMMON_INSTRUCTION_MAX_LENGTH, RecurrenceSpec, RunPolicy,
    ScheduleVersionCreate, TriggerIdentity,
)
from requirement_scheduler.schedule_worker import parse_sql_refresh_enabled
from shared.requirement_runtime import dispatch_allowed
from shared.http.download_filename import build_content_disposition
from sra_api.services.requirement_report_word import ScheduleWordError, read_word, resolve_word, word_availability
from sra_api.services.requirement_schedule_refresh_evidence import local_sql_refresh_worker_observed

router = APIRouter(tags=["requirement-schedules"])


class ScheduleCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=240)
    requirement_set_id: str = Field(min_length=1, max_length=64)


class ReviewedSqlScheduleDraftBody(ScheduleCreateBody):
    source_id: str = Field(min_length=1, max_length=64)
    snapshot_id: str = Field(min_length=1, max_length=64)


class SchedulePatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=240)
    enabled: bool | None = None


class ScheduleVersionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timezone: str
    recurrence: dict[str, Any]
    run_policy: RunPolicy
    model: str = Field(min_length=1, max_length=240)
    common_instruction: str | None = Field(default=None, strict=True, max_length=COMMON_INSTRUCTION_MAX_LENGTH)

    def to_schedule_config(self) -> ScheduleVersionCreate:
        return ScheduleVersionCreate(self.timezone, RecurrenceSpec.validate(self.recurrence),
                                     self.run_policy, self.model, self.common_instruction)


class SqlSnapshotReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(min_length=1, max_length=64)
    snapshot_id: str = Field(min_length=1, max_length=64)

    def identity(self) -> tuple[str, str]:
        return self.source_id, self.snapshot_id


class ReviewedScheduleVersionBody(ScheduleVersionBody):
    requirement_set_id: str = Field(min_length=1, max_length=64)
    expected_active_version_id: str | None = Field(..., min_length=1, max_length=64)
    latest_version_number: int = Field(ge=0, strict=True)
    sql_snapshot: SqlSnapshotReview | None = None


class ReviewedScheduleApprovalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_active_version_id: str | None = Field(..., min_length=1, max_length=64)
    sql_snapshot: SqlSnapshotReview | None = None


class ReviewedSqlScheduleEnableBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ReviewedScheduleMaintenanceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement_set_id: str = Field(min_length=1, max_length=64)
    expected_name: str = Field(min_length=1, max_length=240)
    expected_active_version_id: str | None = Field(..., min_length=1, max_length=64)


class ReviewedScheduleRenameBody(ReviewedScheduleMaintenanceBody):
    new_name: str = Field(min_length=1, max_length=240)


class ManualRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trigger_request_id: str = Field(min_length=1,max_length=128)


def schedule_service(request: Request):
    service = getattr(request.app.state, "requirement_schedule_service", None)
    if service is None or not dispatch_allowed(getattr(request.app.state, "requirement_scheduler_runtime", "")):
        code = ("requirement_scheduler_unavailable" if getattr(request.app.state, "requirement_scheduler_enabled", False)
                else "requirement_scheduler_disabled")
        raise HTTPException(503, detail={"code": code})
    return service


def _error(exc: Exception) -> HTTPException:
    code = str(exc.args[0] if exc.args else exc).strip("'").split(":", 1)[0]
    if isinstance(exc, KeyError): status = 404
    elif code == COMMON_INSTRUCTION_BLOCKED: status = 409
    elif code in {"schedule_enabled", "schedule_version_not_approved", "schedule_version_conflict", "requirement_product_owned_schedule", "requirement_product_owned_source", "schedule_draft_name_exists", "schedule_draft_set_changed", "schedule_draft_set_ineligible", "schedule_draft_version_changed", "schedule_approval_changed", "schedule_enable_changed", "schedule_enable_ineligible", "schedule_no_selectable_occurrence", "schedule_enable_registry_invalid", "schedule_maintenance_changed"}: status = 409
    elif code == "persistence_error": status = 500
    elif isinstance(exc, ValueError): status = 400
    else: status, code = 500, "persistence_error"
    return HTTPException(status, detail={"code": code})


@router.get("/v1/requirement-schedules")
def list_schedules(
    overview: bool = False,
    search: str = Query(default="", max_length=240),
    enabled: bool | None = None,
    requirement_set_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    service=Depends(schedule_service), user: AuthUser = Depends(current_user),
):
    try:
        options = {"overview": True, "search": search.strip()} if overview else {}
        items = service.store.list_schedules(
            enabled=enabled, requirement_set_id=requirement_set_id, limit=limit, offset=offset, **options
        )
        return {"items": items, "limit": limit, "offset": offset}
    except Exception as exc: raise _error(exc) from exc


@router.get("/v1/requirement-schedules/sql-refresh-status")
def get_sql_refresh_status(service=Depends(schedule_service), user: AuthUser = Depends(current_user)):
    """Return the same local SQL refresh check used by reviewed enablement."""
    try:
        _require_local_sql_refresh_configuration()
    except HTTPException as exc:
        return {"local_sql_refresh_ready": False, "reason": exc.detail["code"]}
    return {"local_sql_refresh_ready": True, "reason": None}


@router.get("/v1/requirement-schedules/{schedule_id}")
def get_schedule(schedule_id: str, service=Depends(schedule_service), user: AuthUser = Depends(current_user)):
    try: return service.store.get_schedule(schedule_id)
    except Exception as exc: raise _error(exc) from exc


@router.get("/v1/requirement-schedules/{schedule_id}/versions/{schedule_version_id}")
def get_schedule_version(schedule_id: str, schedule_version_id: str,
                         service=Depends(schedule_service), user: AuthUser = Depends(current_user)):
    """Read the exact persisted version, using the store's canonical digest validator."""
    try:
        row = service.store.get_schedule_version_config(schedule_id, schedule_version_id)
        if row["schedule_id"] != schedule_id or row["schedule_version_id"] != schedule_version_id:
            raise KeyError("schedule_version_not_found")
        config = row["config"]
        return {
            "schedule_id": schedule_id, "schedule_version_id": schedule_version_id,
            "version_number": row["version_number"], "status": row["status"],
            "config_sha256": row["config_sha256"], **config.api_fields(),
        }
    except KeyError:
        raise HTTPException(404, detail={"code": "schedule_version_not_found"}) from None
    except ValueError:
        raise HTTPException(409, detail={"code": "schedule_version_invalid"}) from None
    except Exception:
        raise HTTPException(500, detail={"code": "persistence_error"}) from None


@router.get("/v1/requirement-schedules/{schedule_id}/versions/{schedule_version_id}/selection-preview")
def preview_sql_schedule_selection(
    schedule_id: str, schedule_version_id: str,
    source_id: str = Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
    snapshot_id: str = Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
    service=Depends(schedule_service), user: AuthUser = Depends(current_user),
):
    try:
        return service.store.preview_sql_schedule_selection(
            schedule_id=schedule_id, schedule_version_id=schedule_version_id,
            source_id=source_id, snapshot_id=snapshot_id,
            now_utc=datetime.now(timezone.utc).replace(microsecond=0),
        )
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/v1/requirement-schedules", status_code=201)
def create_schedule(payload: ScheduleCreateBody, service=Depends(schedule_service), user: AuthUser = Depends(require_db_operator)):
    try: result = service.store.create_schedule(**payload.model_dump(), actor=user.username)
    except Exception as exc: raise _error(exc) from exc
    return result


@router.post("/v1/requirement-schedules/drafts", status_code=201)
def create_reviewed_sql_draft(payload: ReviewedSqlScheduleDraftBody,
                              service=Depends(schedule_service), user: AuthUser = Depends(require_db_operator)):
    try:
        return service.store.create_reviewed_sql_schedule_draft(**payload.model_dump(), actor=user.username)
    except Exception as exc:
        raise _error(exc) from exc


def _require_local_sql_refresh_configuration() -> None:
    """Local API configuration fence, not attestation of another process."""
    try:
        enabled = parse_sql_refresh_enabled()
    except ValueError:
        raise HTTPException(409, detail={"code": "schedule_refresh_config_invalid"}) from None
    if not enabled:
        raise HTTPException(409, detail={"code": "schedule_refresh_not_configured"})
    if not os.getenv("REQUIREMENT_SOURCE_CONFIG_FILE", "").strip():
        raise HTTPException(409, detail={"code": "schedule_refresh_config_invalid"})
    if not local_sql_refresh_worker_observed(Path(__file__).resolve().parents[2]):
        raise HTTPException(409, detail={"code": "schedule_refresh_worker_unverified"})


@router.get("/v1/requirement-schedules/{schedule_id}/enable-review")
def review_sql_schedule_enable(schedule_id: str, service=Depends(schedule_service),
                               user: AuthUser = Depends(require_superuser)):
    _require_local_sql_refresh_configuration()
    try:
        review = service.store.review_sql_schedule_enable(schedule_id)
        return {**review, "api_refresh_configured": True, "local_worker_refresh_observed": True}
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/v1/requirement-schedules/{schedule_id}/enable-reviewed")
def enable_reviewed_sql_schedule(schedule_id: str, payload: ReviewedSqlScheduleEnableBody,
                                 service=Depends(schedule_service), user: AuthUser = Depends(require_superuser)):
    _require_local_sql_refresh_configuration()
    try:
        return service.store.guarded_enable_reviewed_sql_schedule(
            schedule_id=schedule_id, review_sha256=payload.review_sha256, actor=user.username,
            now_utc=datetime.now(timezone.utc).replace(microsecond=0),
        )
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/v1/requirement-schedules/{schedule_id}/disable-reviewed")
def disable_reviewed_schedule(schedule_id: str, payload: ReviewedScheduleMaintenanceBody,
                              service=Depends(schedule_service), user: AuthUser = Depends(require_superuser)):
    try:
        return service.store.guarded_reviewed_maintenance(
            schedule_id=schedule_id, **payload.model_dump(), actor=user.username,
            now_utc=datetime.now(timezone.utc).replace(microsecond=0),
        )
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/v1/requirement-schedules/{schedule_id}/rename-reviewed")
def rename_reviewed_schedule(schedule_id: str, payload: ReviewedScheduleRenameBody,
                             service=Depends(schedule_service), user: AuthUser = Depends(require_db_operator)):
    try:
        return service.store.guarded_reviewed_maintenance(
            schedule_id=schedule_id, **payload.model_dump(), actor=user.username,
            now_utc=datetime.now(timezone.utc).replace(microsecond=0),
        )
    except Exception as exc:
        raise _error(exc) from exc


@router.patch("/v1/requirement-schedules/{schedule_id}")
def patch_schedule(schedule_id: str, payload: SchedulePatchBody, service=Depends(schedule_service), user: AuthUser = Depends(current_user)):
    authorize_role(user, ROLE_DB_OPERATOR, "requirement_schedule_mutation", "Only a database operator may change schedules")
    if payload.enabled is not None:
        authorize_role(user, ROLE_SUPERUSER, "requirement_schedule_enablement", "Only a superuser may change schedule enablement")
    try:
        result = service.store.get_schedule(schedule_id)
        if payload.name is not None:
            result = service.store.guarded_rename_schedule(
                schedule_id, payload.name, user.username
            )
        if payload.enabled is not None:
            result = service.store.guarded_set_enabled(
                schedule_id=schedule_id,
                enabled=payload.enabled,
                actor=user.username,
                now_utc=datetime.now(timezone.utc).replace(microsecond=0),
            )
    except Exception as exc: raise _error(exc) from exc
    return result


@router.post("/v1/requirement-schedules/{schedule_id}/versions", status_code=201)
def create_version(schedule_id: str, payload: ScheduleVersionBody, service=Depends(schedule_service), user: AuthUser = Depends(require_db_operator)):
    try:
        config = payload.to_schedule_config()
        result = service.store.guarded_create_version(
            schedule_id=schedule_id, config=config, actor=user.username
        )
    except Exception as exc: raise _error(exc) from exc
    return result


@router.post("/v1/requirement-schedules/{schedule_id}/versions/drafts", status_code=201)
def create_reviewed_version_draft(schedule_id: str, payload: ReviewedScheduleVersionBody,
                                  service=Depends(schedule_service), user: AuthUser = Depends(require_db_operator)):
    try:
        config = payload.to_schedule_config()
        return service.store.guarded_create_reviewed_draft_version(
            schedule_id=schedule_id, config=config, actor=user.username,
            requirement_set_id=payload.requirement_set_id,
            expected_active_version_id=payload.expected_active_version_id,
            latest_version_number=payload.latest_version_number,
            **({"sql_snapshot": payload.sql_snapshot.identity()} if payload.sql_snapshot else {}),
        )
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/v1/requirement-schedules/{schedule_id}/versions/{schedule_version_id}/approve-reviewed")
def approve_reviewed_schedule_version(schedule_id: str, schedule_version_id: str,
                                      payload: ReviewedScheduleApprovalBody,
                                      service=Depends(schedule_service), user: AuthUser = Depends(require_superuser)):
    try:
        return service.store.guarded_approve_reviewed_version(
            schedule_id=schedule_id, schedule_version_id=schedule_version_id,
            config_sha256=payload.config_sha256, expected_active_version_id=payload.expected_active_version_id,
            actor=user.username, now_utc=datetime.now(timezone.utc).replace(microsecond=0),
            **({"sql_snapshot": payload.sql_snapshot.identity()} if payload.sql_snapshot else {}),
        )
    except Exception as exc:
        raise _error(exc) from exc


@router.post("/v1/requirement-schedules/{schedule_id}/versions/{version_number}/approve")
def approve_version(schedule_id: str, version_number: int, service=Depends(schedule_service), user: AuthUser = Depends(require_superuser)):
    try:
        result = service.store.guarded_approve_version(
            schedule_id=schedule_id,
            version_number=version_number,
            actor=user.username,
            now_utc=datetime.now(timezone.utc).replace(microsecond=0),
        )
    except Exception as exc: raise _error(exc) from exc
    return result

@router.post("/v1/requirement-schedules/{schedule_id}/runs",status_code=201)
def create_manual_run(schedule_id: str,payload: ManualRunBody,service=Depends(schedule_service),user: AuthUser=Depends(require_db_operator)):
    try:
        result=service.store.guarded_materialize_run(schedule_id=schedule_id,trigger=TriggerIdentity("manual",trigger_request_id=payload.trigger_request_id),now_utc=datetime.now(timezone.utc).replace(microsecond=0),actor=user.username)
        return {"run":result.run,"items":result.items}
    except Exception as exc: raise _error(exc) from exc

@router.get("/v1/requirement-schedules/{schedule_id}/runs")
def list_runs(schedule_id: str,limit: int=Query(default=50,ge=1,le=100),offset: int=Query(default=0,ge=0),service=Depends(schedule_service),user: AuthUser=Depends(current_user)):
    try: return {"items":service.store.list_batch_runs(schedule_id=schedule_id,limit=limit,offset=offset),"limit":limit,"offset":offset}
    except Exception as exc: raise _error(exc) from exc

@router.get("/v1/requirement-schedules/{schedule_id}/runs/{batch_run_id}")
def get_run(schedule_id: str,batch_run_id: str,service=Depends(schedule_service),user: AuthUser=Depends(current_user)):
    try: return service.store.get_batch_run(schedule_id=schedule_id,batch_run_id=batch_run_id)
    except Exception as exc: raise _error(exc) from exc

_RUN_MONITOR_FIELDS = (
    "batch_run_id", "schedule_id", "schedule_version_id", "snapshot_id", "trigger_type",
    "scheduled_for", "state", "selected_count", "skipped_count", "success_count",
    "eligible_count", "missing_deadline_count", "expired_count",
    "failure_count", "error_code", "deadline_elapsed_during_execution",
    "created_at", "materialized_at", "handoff_started_at", "handed_off_at", "reconciled_at", "completed_at",
)
_ITEM_MONITOR_FIELDS = (
    "title", "external_item_id",
    "run_item_id", "requirement_id", "requirement_version_id", "requirement_version_number",
    "source_order", "selection_status", "selection_reason", "execution_state",
    "remote_job_state", "error_code", "expired_at_selection", "expired_before_handoff",
    "deadline_elapsed_during_execution", "handoff_started_at", "dispatched_at",
    "remote_completed_at", "artifact_reconciled_at", "completed_at",
)


def _operator_item_triage(item: dict[str, Any]) -> str:
    """Conservative read-only guidance, never a retry or reset authorization."""
    state, selection, error = (item.get(k) for k in ("execution_state", "selection_status", "error_code"))
    if selection == "skipped" and state == "not_selected":
        if item.get("selection_reason") == "missing_deadline":
            return "deadline_review"
        if item.get("expired_at_selection") is True and item.get("selection_reason") == "expired_at_selection":
            return "deadline_review"
        if item.get("expired_at_selection") is False and item.get("selection_reason") in ("unchanged_since_success", "unchanged_since_seen"):
            return "policy_skip"
        return "manual_evidence_review"
    if selection != "selected":
        return "manual_evidence_review"
    if state == "completed":
        if (item.get("artifact_evidence_recorded") is True and item.get("remote_job_state") == "completed"
                and item.get("artifact_reconciled_at") is not None and not error):
            return "artifact_recorded"
        return "manual_evidence_review"
    if state == "expired" and item.get("expired_before_handoff") is True:
        return "deadline_review"
    if state in ("failed", "recovery_required"):
        if error in ("authentication_failed", "authorization_failed"):
            return "authorization_review"
        if error in ("semantic_conflict", "internal_contract_violation"):
            return "identity_contract_review"
        if error in ("artifact_invalid", "artifact_publication_failed"):
            return "artifact_review"
        if error in ("deadline_exceeded", "missing_deadline"):
            return "deadline_review"
        if error in ("transport_ambiguous", "remote_unavailable", "reconciliation_unknown"):
            return "original_handoff_review"
        if error == "remote_execution_failed":
            return "remote_failure_review"
        if error == "persistence_failed":
            return "persistence_review"
        return "manual_evidence_review"
    if state in ("handoff_pending", "submitting", "pending", "running", "reconciling"):
        # This row may still be owned by the existing fenced Worker.
        return "observe_existing_work"
    return "manual_evidence_review"


def _operator_batch_triage(row: dict[str, Any]) -> str:
    state = row.get("state")
    if state == "blocked_no_snapshot":
        return "snapshot_review"
    if state == "completed_with_failures":
        return "inspect_failed_items"
    if state == "completed":
        if row.get("error_code") == "no_selectable_items":
            return "no_selectable_items"
        return "inspect_recorded_results"
    if state in ("handoff_pending", "running"):
        return "observe_existing_work"
    return "manual_evidence_review"


def _monitor_run(store, schedule_id, batch_run_id):
    row = store.get_batch_run(schedule_id=schedule_id, batch_run_id=batch_run_id, include_items=False)
    if row["schedule_id"] != schedule_id or row["batch_run_id"] != batch_run_id:
        raise KeyError("batch_run_not_found")
    return row


def _may_download_schedule_word(user, principal):
    return bool(principal and principal.kind == "user" and principal.subject == user.username
                and not user.mock_preview and REPORT_JOB_DOWNLOAD in principal.scopes)


@router.get("/v1/requirement-schedules/{schedule_id}/runs/{batch_run_id}/summary")
def get_run_monitor_summary(schedule_id: str, batch_run_id: str,
                            service=Depends(schedule_service), user: AuthUser = Depends(current_user)):
    try:
        row = _monitor_run(service.store, schedule_id, batch_run_id)
        return {**{key: row.get(key) for key in _RUN_MONITOR_FIELDS},
                "operator_triage": _operator_batch_triage(row)}
    except KeyError:
        raise HTTPException(404, detail={"code": "batch_run_not_found"}) from None
    except Exception:
        raise HTTPException(500, detail={"code": "persistence_error"}) from None


@router.get("/v1/requirement-schedules/{schedule_id}/runs/{batch_run_id}/items")
def list_run_monitor_items(schedule_id: str, batch_run_id: str, request: Request,
                           principal=Depends(optional_principal),
                           limit: int=Query(default=20, ge=1, le=100), offset: int=Query(default=0, ge=0),
                           service=Depends(schedule_service), user: AuthUser = Depends(current_user)):
    try:
        _monitor_run(service.store, schedule_id, batch_run_id)
        rows = service.store.list_batch_run_items(schedule_id=schedule_id, batch_run_id=batch_run_id,
                                                  limit=limit, offset=offset)
        if len(rows) > limit:
            raise RuntimeError("persistence_error")
        items = []
        for row in rows:
            item = {key: row.get(key) for key in _ITEM_MONITOR_FIELDS}
            # Stored evidence presence is not filesystem validation; never return its path.
            digest = row.get("artifact_sha256")
            item["artifact_evidence_recorded"] = bool(
                row.get("artifact_relative_path") and isinstance(digest, str)
                and len(digest) == 64 and all(ch in "0123456789abcdef" for ch in digest)
            )
            item["operator_triage"] = _operator_item_triage(item)
            if row.get("selection_status") != "selected" or row.get("execution_state") != "completed":
                item["word_status"] = "word_not_produced"
            elif not _may_download_schedule_word(user, principal):
                item["word_status"] = "word_forbidden"
            else:
                item["word_status"] = word_availability(request.app, row)
            if item["operator_triage"] == "artifact_recorded":
                item["word_job_id"] = _downloadable_job(request, principal, row.get("remote_job_id"))
            items.append(item)
        return {"schedule_id": schedule_id, "batch_run_id": batch_run_id,
                "items": items, "limit": limit, "offset": offset}
    except KeyError:
        raise HTTPException(404, detail={"code": "batch_run_not_found"}) from None
    except Exception:
        raise HTTPException(500, detail={"code": "persistence_error"}) from None


@router.get("/v1/requirement-schedules/{schedule_id}/runs/{batch_run_id}/items/{run_item_id}/word",
            responses={200: {"content": {DOCX: {"schema": {"type": "string", "format": "binary"}}}}},
            response_class=Response)
def download_schedule_word(schedule_id: str, batch_run_id: str, run_item_id: str, request: Request,
                           user: AuthUser = Depends(current_user), principal=Depends(optional_principal),
                           service=Depends(schedule_service)):
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}
    if not _may_download_schedule_word(user, principal):
        append_audit_event({"action": "authz.denied", "username": user.username, "reason": "schedule_word"})
        raise HTTPException(403, detail={"code": "word_forbidden"}, headers=headers)
    try:
        _monitor_run(service.store, schedule_id, batch_run_id)
        rows = service.store.list_batch_run_items(schedule_id=schedule_id, batch_run_id=batch_run_id,
                                                  run_item_id=run_item_id, limit=1)
    except KeyError:
        rows = []
    except Exception:
        raise HTTPException(503, detail={"code": "word_unavailable"}, headers=headers) from None
    if len(rows) != 1 or tuple(rows[0].get(key) for key in ("schedule_id", "batch_run_id", "run_item_id")) != (
        schedule_id, batch_run_id, run_item_id,
    ):
        raise HTTPException(404, detail={"code": "schedule_word_not_found"}, headers=headers)
    try:
        path, filename, digest = resolve_word(request.app, rows[0])
        data = read_word(path, digest)
    except ScheduleWordError as exc:
        code = str(exc)
        raise HTTPException(503 if code == "word_unavailable" else 409,
                            detail={"code": code}, headers=headers) from None
    append_audit_event({"action": "requirement_schedule.word_download", "username": user.username,
                        "schedule_id": schedule_id, "batch_run_id": batch_run_id, "run_item_id": run_item_id})
    return Response(data, media_type=DOCX, headers={**headers, "Content-Disposition": build_content_disposition(filename)})


def _downloadable_job(request, principal, job_id):
    # This hint never confers access. The existing Word route checks again at download.
    if not job_id or not principal or REPORT_JOB_DOWNLOAD not in principal.scopes:
        return None
    try:
        job = request.app.state.report_job_store.get(job_id)
        if job and job.job_id == job_id and job.status == "completed" and report_job_authorized(job, principal):
            return job_id
    except Exception:
        # An unavailable report store must not hide schedule history.
        return None
    return None
