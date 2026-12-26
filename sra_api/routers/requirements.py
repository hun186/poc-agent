from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile

from api.routers.editor_dependencies import authorize_role, current_user, require_db_operator, require_superuser
from api.services.auth_store import ROLE_SUPERUSER, AuthUser
from api.services.editor_audit import append_audit_event
from .requirement_models import ProfileCreate, ProfilePatch, ProfileVersionCreate, SourceCreate, SourcePatch, SqlFirstImportBody, ReviewedSqlProfileApprovalBody, ReviewedSqlSourceEnableBody
from data_ingestion.requirements.store import reviewed_sql_profile_document
from sra_api.services.requirement_inventory_provenance import load_inventory_attestations, source_origin

router = APIRouter(tags=["requirements"])


def requirement_service(request: Request):
    service = getattr(request.app.state, "requirement_import_service", None)
    if service is None:
        code = ("requirement_pipeline_unavailable" if getattr(request.app.state, "requirement_pipeline_enabled", False)
                else "requirement_pipeline_disabled")
        raise HTTPException(status_code=503, detail={"code": code})
    return service


def _error(exc: Exception) -> HTTPException:
    code = str(exc.args[0] if exc.args else exc).split(":", 1)[0]
    if isinstance(exc, KeyError): status = 404
    elif code == "source_path_outside_allowed_root": status = 403
    elif code in {"stale_source_version", "source_version_anomaly", "requirement_product_owned_source"}: status = 409
    elif code in {"source_unavailable", "sql_read_error"}: status = 503
    elif code == "persistence_error": status = 500
    elif isinstance(exc, (ValueError, PermissionError, FileNotFoundError)): status = 400
    else:
        status, code = 500, "persistence_error"
    return HTTPException(status_code=status, detail={"code": code})


def _audit(action: str, user: AuthUser, **values: Any) -> None:
    append_audit_event({"action": action, "username": user.username, **values})


def _require_activation_privilege(user: AuthUser, resource: str) -> None:
    authorize_role(
        user,
        ROLE_SUPERUSER,
        f"requirement_{resource}_enablement",
        f"Only a superuser may change {resource} enablement",
    )


@router.get("/v1/requirement-sources")
def list_sources(service=Depends(requirement_service), user: AuthUser = Depends(current_user)):
    try:
        evidence = load_inventory_attestations().sources_by_identity()
        return {"items": [{**row, "inventory_origin": source_origin(row, evidence)}
                          for row in service.store.list_sources()]}
    except Exception as exc: raise _error(exc) from exc
@router.get("/v1/requirement-sources/{source_id}")
def get_source(source_id: str, service=Depends(requirement_service), user: AuthUser = Depends(current_user)):
    try:
        row = service.store.get_source(source_id)
        evidence = load_inventory_attestations().sources_by_identity()
        return {**row, "inventory_origin": source_origin(row, evidence)}
    except Exception as exc: raise _error(exc) from exc
@router.post("/v1/requirement-sources", status_code=201)
def create_source(payload: SourceCreate, service=Depends(requirement_service), user: AuthUser = Depends(require_db_operator)):
    if payload.enabled: _require_activation_privilege(user, "source")
    try: result = service.store.create_source(**payload.model_dump(mode="json"), actor=user.username)
    except Exception as exc: raise _error(exc) from exc
    _audit("requirement.source.created", user, source_id=result["source_id"]); return result
@router.patch("/v1/requirement-sources/{source_id}")
def patch_source(source_id: str, payload: SourcePatch, service=Depends(requirement_service), user: AuthUser = Depends(require_db_operator)):
    if payload.enabled is not None: _require_activation_privilege(user, "source")
    try: result = service.store.guarded_patch_source(source_id, user.username, **payload.model_dump(exclude_none=True, mode="json"))
    except Exception as exc: raise _error(exc) from exc
    _audit("requirement.source.updated", user, source_id=source_id); return result

@router.get("/v1/requirement-import-profiles")
def list_profiles(service=Depends(requirement_service), user: AuthUser = Depends(current_user)):
    try: return {"items": service.store.list_profiles()}
    except Exception as exc: raise _error(exc) from exc
@router.get("/v1/requirement-import-profiles/{profile_id}")
def get_profile(profile_id: str, service=Depends(requirement_service), user: AuthUser = Depends(current_user)):
    try: return service.store.get_profile(profile_id)
    except Exception as exc: raise _error(exc) from exc
@router.post("/v1/requirement-import-profiles", status_code=201)
def create_profile(payload: ProfileCreate, service=Depends(requirement_service), user: AuthUser = Depends(require_db_operator)):
    if payload.enabled: _require_activation_privilege(user, "profile")
    try: result = service.store.create_profile(**payload.model_dump(), actor=user.username)
    except Exception as exc: raise _error(exc) from exc
    _audit("requirement.profile.created", user, profile_id=result["profile_id"]); return result
@router.patch("/v1/requirement-import-profiles/{profile_id}")
def patch_profile(profile_id: str, payload: ProfilePatch, service=Depends(requirement_service), user: AuthUser = Depends(require_db_operator)):
    if payload.enabled is not None: _require_activation_privilege(user, "profile")
    try: result = service.store.patch_profile(profile_id, user.username, **payload.model_dump(exclude_none=True))
    except Exception as exc: raise _error(exc) from exc
    _audit("requirement.profile.updated", user, profile_id=profile_id); return result
@router.post("/v1/requirement-import-profiles/{profile_id}/versions", status_code=201)
def create_version(profile_id: str, payload: ProfileVersionCreate, service=Depends(requirement_service), user: AuthUser = Depends(require_db_operator)):
    try: result = service.store.create_profile_version(profile_id, payload.profile.model_dump(mode="json"), user.username)
    except Exception as exc: raise _error(exc) from exc
    _audit("requirement.profile.version_created", user, profile_id=profile_id, profile_version_id=result["profile_version_id"]); return {k: v for k, v in result.items() if k != "profile"}
@router.post("/v1/requirement-import-profiles/{profile_id}/versions/{version_number}/approve")
def approve_version(profile_id: str, version_number: int, service=Depends(requirement_service), user: AuthUser = Depends(require_superuser)):
    try: result = service.store.approve_profile_version(profile_id, version_number, user.username)
    except Exception as exc: raise _error(exc) from exc
    _audit("requirement.profile.version_approved", user, profile_id=profile_id, profile_version_id=result["profile_version_id"]); return {k: v for k, v in result.items() if k != "profile"}

def _sql_profile_review_error(exc: Exception) -> HTTPException:
    code = exc.args[0] if len(exc.args) == 1 else None
    if isinstance(code, str):
        if code in {"profile_not_found", "profile_version_not_found"}:
            return HTTPException(404, detail={"code": code})
        if code in {"sql_profile_review_changed", "sql_profile_review_ineligible"}:
            return HTTPException(409, detail={"code": code})
    return HTTPException(500, detail={"code": "persistence_error"})


@router.get("/v1/requirement-import-profiles/{profile_id}/versions/{profile_version_id}/review")
def review_sql_profile_version(profile_id: str, profile_version_id: str,
                               service=Depends(requirement_service),
                               user: AuthUser = Depends(require_superuser)):
    try:
        version = service.store.get_profile_version(profile_version_id)
        if version["profile_id"] != profile_id or version["profile_version_id"] != profile_version_id:
            raise KeyError("profile_version_not_found")
        document = reviewed_sql_profile_document(version["profile"], version["profile_sha256"])
        return {
            "profile_id": profile_id, "profile_version_id": profile_version_id,
            "version_number": version["version_number"], "profile_sha256": version["profile_sha256"],
            "status": version["status"], "profile": document,
        }
    except Exception as exc:
        raise _sql_profile_review_error(exc) from exc


@router.get("/v1/requirement-import-profiles/{profile_id}/versions/{profile_version_id}/active-mapping")
def read_active_sql_mapping(profile_id: str, profile_version_id: str, response: Response,
                            service=Depends(requirement_service),
                            user: AuthUser = Depends(require_db_operator)):
    """Operator read of an enabled, approved active SQL mapping only."""
    try:
        profile = service.store.get_profile(profile_id)
        if (profile["profile_id"] != profile_id or profile["enabled"] is not True
                or profile["active_version_id"] != profile_version_id):
            raise ValueError("sql_profile_review_ineligible")
        version = service.store.get_profile_version(profile_version_id)
        if (version["profile_id"] != profile_id or version["profile_version_id"] != profile_version_id
                or version["status"] != "approved"):
            raise ValueError("sql_profile_review_ineligible")
        document = reviewed_sql_profile_document(version["profile"], version["profile_sha256"])
        # Reobserve the active pointer after the independent version read.
        latest = service.store.get_profile(profile_id)
        if (latest["profile_id"] != profile_id or latest["enabled"] is not True
                or latest["active_version_id"] != profile_version_id):
            raise ValueError("sql_profile_review_changed")
        response.headers["Cache-Control"] = "no-store"
        return {"profile_id": profile_id, "profile_version_id": profile_version_id,
                "version_number": version["version_number"], "profile_sha256": version["profile_sha256"],
                "status": version["status"], "profile": document}
    except Exception as exc:
        raise _sql_profile_review_error(exc) from exc


@router.post("/v1/requirement-import-profiles/{profile_id}/versions/{profile_version_id}/approve-reviewed")
def approve_reviewed_sql_profile_version(profile_id: str, profile_version_id: str,
                                         payload: ReviewedSqlProfileApprovalBody,
                                         service=Depends(requirement_service),
                                         user: AuthUser = Depends(require_superuser)):
    try:
        result = service.store.approve_reviewed_first_sql_profile(
            profile_id, profile_version_id, payload.profile_sha256, user.username,
        )
    except Exception as exc:
        raise _sql_profile_review_error(exc) from exc
    _audit("requirement.profile.version_approved", user, profile_id=profile_id,
           profile_version_id=profile_version_id)
    return result


@router.post("/v1/requirement-import-profiles/{profile_id}/versions/{profile_version_id}/enable-reviewed")
def enable_reviewed_sql_profile_version(profile_id: str, profile_version_id: str,
                                       payload: ReviewedSqlProfileApprovalBody,
                                       service=Depends(requirement_service),
                                       user: AuthUser = Depends(require_superuser)):
    try:
        result = service.store.enable_reviewed_sql_profile(
            profile_id, profile_version_id, payload.profile_sha256, user.username,
        )
    except Exception as exc:
        raise _sql_profile_review_error(exc) from exc
    _audit("requirement.profile.enabled", user, profile_id=profile_id,
           profile_version_id=profile_version_id)
    return result


def _sql_source_enable_error(exc: Exception) -> HTTPException:
    code = exc.args[0] if len(exc.args) == 1 else None
    if isinstance(code, str):
        if code == "source_not_found":
            return HTTPException(404, detail={"code": code})
        if code in {"sql_source_enable_changed", "sql_source_enable_ineligible",
                    "sql_source_registry_invalid", "requirement_product_owned_source"}:
            return HTTPException(409, detail={"code": code})
    return HTTPException(500, detail={"code": "persistence_error"})


@router.get("/v1/requirement-sources/{source_id}/enable-review")
def review_sql_source_enablement(source_id: str, service=Depends(requirement_service),
                                 user: AuthUser = Depends(require_superuser)):
    try:
        return service.store.review_sql_source_enable(source_id)
    except Exception as exc:
        raise _sql_source_enable_error(exc) from exc


@router.post("/v1/requirement-sources/{source_id}/enable-reviewed")
def enable_reviewed_sql_source(source_id: str, payload: ReviewedSqlSourceEnableBody,
                               service=Depends(requirement_service),
                               user: AuthUser = Depends(require_superuser)):
    try:
        result = service.store.enable_reviewed_sql_source(source_id, payload.review_sha256, user.username)
    except Exception as exc:
        raise _sql_source_enable_error(exc) from exc
    _audit("requirement.source.enabled", user, source_id=source_id,
           profile_version_id=result["profile_version_id"])
    return result


async def _upload(file: UploadFile | None) -> tuple[bytes | None, str | None]: return (await file.read(), file.filename) if file else (None, None)
@router.get("/v1/requirement-sources/{source_id}/live-preview")
def live_sql_preview(source_id: str, response: Response,
                     service=Depends(requirement_service), user: AuthUser = Depends(require_db_operator)):
    try:
        result = service.preview_live_sql_rows(source_id)
    except Exception as exc:
        code = exc.args[0] if len(exc.args) == 1 else None
        if isinstance(code, str) and code in {"source_not_found", "profile_not_found", "profile_version_not_found"}:
            raise HTTPException(404, detail={"code": code}) from None
        if isinstance(code, str) and code in {"sql_preview_source_ineligible", "profile_invalid", "source_config_invalid"}:
            raise HTTPException(400, detail={"code": code}) from None
        if code == "sql_read_error":
            raise HTTPException(503, detail={"code": "sql_read_error"}) from None
        raise HTTPException(500, detail={"code": "sql_preview_failed"}) from None
    response.headers["Cache-Control"] = "no-store"
    return result

@router.post("/v1/requirement-sources/{source_id}/preview")
async def preview(source_id: str, profile_version_id: str | None = Query(None), file: UploadFile | None = File(None), service=Depends(requirement_service), user: AuthUser = Depends(require_db_operator)):
    content, filename = await _upload(file)
    try: result = service.preview(source_id, profile_version_id=profile_version_id, upload_bytes=content, upload_filename=filename)
    except Exception as exc: raise _error(exc) from exc
    _audit("requirement.import.previewed", user, source_id=source_id, accepted_count=result["accepted_count"], rejected_count=result["rejected_count"]); return result
@router.post("/v1/requirement-sources/{source_id}/import")
async def commit(source_id: str, file: UploadFile | None = File(None), service=Depends(requirement_service), user: AuthUser = Depends(require_db_operator)):
    content, filename = await _upload(file)
    try: result = service.commit_low_level(source_id, actor=user.username, upload_bytes=content, upload_filename=filename)
    except Exception as exc:
        _audit("requirement.import.failed", user, source_id=source_id, reason_code=str(exc).split(":", 1)[0]); raise _error(exc) from exc
    _audit("requirement.import.committed" if result["status"] == "committed" else "requirement.import.failed", user, source_id=source_id, import_run_id=result["import_run_id"]); return result

@router.post("/v1/requirement-sources/{source_id}/first-sql-import", status_code=201)
def first_sql_import(source_id: str, payload: SqlFirstImportBody,
                     service=Depends(requirement_service),
                     user: AuthUser = Depends(require_db_operator)):
    try:
        result = service.first_sql_import(source_id, actor=user.username, **payload.model_dump())
    except Exception as exc:
        code = exc.args[0] if len(exc.args) == 1 else None
        conflicts = {"sql_first_import_preview_changed", "sql_first_import_already_exists",
                     "requirement_product_owned_source", "stale_source_version",
                     "source_version_anomaly"}
        invalid = {"sql_refresh_source_invalid", "sql_refresh_empty",
                   "sql_refresh_invalid_rows", "profile_invalid", "source_disabled",
                   "source_config_invalid"}
        missing = {"source_not_found", "profile_not_found", "profile_version_not_found"}
        status, reason = 500, "persistence_error"
        if isinstance(code, str):
            if code in conflicts: status, reason = 409, code
            elif code in invalid: status, reason = 400, code
            elif code in missing: status, reason = 404, code
            elif code == "sql_read_error": status, reason = 503, code
        _audit("requirement.first_sql_import.failed", user, source_id=source_id, reason_code=reason)
        raise HTTPException(status_code=status, detail={"code": reason}) from exc
    _audit("requirement.first_sql_import.committed", user, source_id=source_id,
           import_run_id=result["import_run_id"])
    return result


@router.get("/v1/requirement-import-runs/{run_id}")
def get_run(run_id: str, service=Depends(requirement_service), user: AuthUser = Depends(current_user)):
    try: return service.store.get_import_run(run_id)
    except Exception as exc: raise _error(exc) from exc
@router.get("/v1/requirement-sets")
def sets(service=Depends(requirement_service), user: AuthUser = Depends(current_user)):
    try:
        evidence = load_inventory_attestations().packages_by_identity()
        return {"items": [
            {**row, "inventory_origin": evidence.get(
                (row["source_id"], row["requirement_set_id"], row.get("active_snapshot_id")), "unknown"
            )}
            for row in service.store.list_requirement_sets()
        ]}
    except Exception as exc: raise _error(exc) from exc
@router.get("/v1/requirement-sets/{set_id}/snapshots")
def snapshots(set_id: str, service=Depends(requirement_service), user: AuthUser = Depends(current_user)):
    try: return {"items": service.store.list_snapshots(set_id)}
    except Exception as exc: raise _error(exc) from exc
@router.get("/v1/requirement-snapshots/{snapshot_id}")
def snapshot(snapshot_id: str, service=Depends(requirement_service), user: AuthUser = Depends(current_user)):
    try: return service.store.get_snapshot(snapshot_id)
    except Exception as exc: raise _error(exc) from exc
@router.get("/v1/requirement-snapshots/{snapshot_id}/items")
def snapshot_items(snapshot_id: str, service=Depends(requirement_service), user: AuthUser = Depends(current_user)):
    try: return {"items": service.store.list_snapshot_items(snapshot_id)}
    except Exception as exc: raise _error(exc) from exc
