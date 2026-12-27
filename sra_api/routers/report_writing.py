"""Self-service account writing preferences, using the existing bearer session."""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response

from agent.report_preferences import ReportWritingOverrides, resolve_report_writing
from api.security.models import AuthPrincipal
from api.security.principal import require_scopes
from api.security.scopes import MODEL_INVOKE
from api.services.report_writing_profile import profile_path, read_profile, write_profile

router = APIRouter(prefix="/v1/report/writing-profile", tags=["report writing"])


def owned_profile_path(principal: AuthPrincipal = Depends(require_scopes(MODEL_INVOKE))) -> Path:
    path = profile_path(principal)
    if path is None:
        raise HTTPException(403, "An SRAF user account is required")
    return path


def view(response: Response, profile: ReportWritingOverrides) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return {
        "profile": profile.values(),
        "defaults": resolve_report_writing().model_dump(),
        "effective": resolve_report_writing(profile).model_dump(),
    }


@router.get("")
def get_profile(response: Response, path: Path = Depends(owned_profile_path)):
    try:
        return view(response, read_profile(path))
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "Report writing profile unavailable") from exc


@router.put("")
def save_profile(profile: ReportWritingOverrides, response: Response,
                 path: Path = Depends(owned_profile_path)):
    try:
        write_profile(path, profile)
    except OSError as exc:
        raise HTTPException(503, "Report writing profile unavailable") from exc
    return view(response, profile)


@router.delete("")
def reset_profile(response: Response, path: Path = Depends(owned_profile_path)):
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise HTTPException(503, "Report writing profile unavailable") from exc
    return view(response, ReportWritingOverrides())
