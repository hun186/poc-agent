"""Private opt-in ordinary-only snapshot retention, independent of deep runtime.

No new grant, queue or automatic history migration. Server startup explicitly opts in; the existing scoped user and snapshot checks still apply.
"""
from dataclasses import dataclass
import re

from api.security.models import AuthPrincipal
from api.security.scopes import MODEL_INVOKE, REPORT_JOB_READ, REPORT_LEGACY_DOWNLOAD, scopes_for_user_role
from api.services import auth_store as auth_store_module
from api.services.auth_support import normalize_role, VALID_ROLES
from api.services.report_job_store import ReportJobStore, _INITIAL_ARCHIVE_TOTAL_BYTES
from api.services.sraf_chat_deep_dispatch import _observed_initial_report_ref
from api.services.sraf_deep_scope_policy import binding_for_principal
from api.services.sraf_session_namespace import ScopedChatSession, scoped_session_owned
from api.services.turn_execution import AgentTurnResult

_REQUIRED = frozenset({MODEL_INVOKE, REPORT_JOB_READ, REPORT_LEGACY_DOWNLOAD})


def load_initial_retention_config(env):
    """Operator-only, immutable startup values; no DB/provider IO.

    The byte ceiling governs both paired and standalone new snapshots,
    independently of the standalone flag. It may only lower the existing
    ceiling; a lower setting never removes existing reports.
    """
    flag = env.get("SRAF_ORDINARY_INITIAL_RETENTION_ENABLED", "0")
    if type(flag) is not str or flag not in ("0", "1"):
        raise ValueError("initial_retention_flag_invalid")
    raw = env.get("SRAF_INITIAL_ARCHIVE_MAX_MIB")
    if raw is None:
        return flag == "1", None
    if (type(raw) is not str or re.fullmatch(r"[1-9][0-9]{0,2}", raw) is None
            or int(raw) * 1024 * 1024 > _INITIAL_ARCHIVE_TOTAL_BYTES):
        raise ValueError("initial_retention_capacity_invalid")
    return flag == "1", int(raw) * 1024 * 1024


@dataclass(frozen=True, repr=False)
class OrdinaryRetentionContext:
    principal: AuthPrincipal
    binding: str
    session: ScopedChatSession
    store: ReportJobStore


def _current_binding(principal, *, required=_REQUIRED):
    if (type(principal) is not AuthPrincipal or principal.kind != "user"
            or not required.issubset(principal.scopes) or not principal.credential_id):
        return None
    auth = auth_store_module.AUTH_STORE
    row = auth.get_user(principal.subject)
    if (type(row) is not dict or row.get("status") != "active"
            or row.get("role") not in VALID_ROLES
            or normalize_role(row["role"]) != principal.role
            or not required.issubset(scopes_for_user_role(principal.role))
            or auth.is_token_denied(principal.credential_id)):
        return None
    return binding_for_principal(principal)


def prepare_ordinary_retention(state, principal, scoped):
    try:
        store = getattr(state, "report_job_store", None)
        if (getattr(state, "_ordinary_retention_pilot", False) is not True
                or type(store) is not ReportJobStore
                or type(scoped) is not ScopedChatSession):
            return None
        binding = _current_binding(principal)
        if binding is None or not scoped_session_owned(scoped.key, principal):
            return None
        return OrdinaryRetentionContext(principal, binding, scoped, store)
    except Exception:
        return None


def retain_unpaired_ordinary(state, context, ordinary, response):
    """Best effort only after existing ordinary persistence/trace and dispatch.

    A deep-linked response stays on existing paired path; do not duplicate
    its snapshot. No inference that a deep job was never created if dispatch
    response failed. This archives the exact ordinary turn, not the client key.
    """
    try:
        if (type(context) is not OrdinaryRetentionContext
                or type(ordinary) is not AgentTurnResult
                or ordinary.session_id != context.session.key
                or response["choices"][0]["message"]["context"].get("deep_report") is not None
                or prepare_ordinary_retention(state, context.principal, context.session) != context):
            return None
        ref = _observed_initial_report_ref(ordinary)
        if ref is None or ref._snapshot_json is None:
            return None
        if prepare_ordinary_retention(state, context.principal, context.session) != context:
            return None
        return context.store.retain_ordinary_initial(owner_id=context.principal.subject,
                                                     owner_binding=context.binding, ref=ref)
    except Exception:
        return None
