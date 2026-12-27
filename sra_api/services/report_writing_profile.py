"""Account-owned writing defaults stored independently of credentials and SQL."""
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import HTTPException

from agent.report_preferences import ReportWritingOverrides, resolve_report_writing
from api.security.models import AuthPrincipal
from api.services import auth_store

WRITING_JOB_OPTION = "sraf_report_writing_v1"


def profile_path(principal: AuthPrincipal) -> Path | None:
    if principal.kind != "user" or not principal.profile_generation:
        return None
    identity = json.dumps([principal.subject, principal.profile_generation])
    key = sha256(identity.encode()).hexdigest()
    users = auth_store.AUTH_STORE.path
    return users.with_name(users.name + ".report-writing") / (key + ".json")


def read_profile(path: Path) -> ReportWritingOverrides:
    try:
        return ReportWritingOverrides.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return ReportWritingOverrides()


def write_profile(path: Path, profile: ReportWritingOverrides) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Replace one account's whole document atomically; no shared read/modify/write.
    with NamedTemporaryFile(dir=path.parent, delete=False, mode="wb") as output:
        temporary = Path(output.name)
        try:
            output.write(profile.model_dump_json(exclude_none=True).encode())
            output.flush()
            os.fsync(output.fileno())
            output.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def request_report_writing(
    principal: AuthPrincipal, override: ReportWritingOverrides | None, *,
    use_profile: bool = True, strict: bool = False,
):
    path = profile_path(principal) if use_profile else None
    try:
        profile = read_profile(path) if path is not None else None
    except (OSError, ValueError) as exc:
        if strict:
            raise HTTPException(503, "Report writing profile unavailable") from exc
        profile = None
    # Preserve deliberately selected defaults in a job snapshot, including
    # a one-time empty instruction that clears the account setting.
    if not any(layer is not None and layer.values() for layer in (profile, override)):
        return None
    return resolve_report_writing(profile, override)
