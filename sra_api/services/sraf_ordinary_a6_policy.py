"""Private server-owned A6 egress policy, not an installed grant or route.

Only the trusted server may bind an authenticated direct user request, an
independent live grant resolver, and its exact question/date scope. The
resolver is not derived from deep grants, model output, or request JSON.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import math
import re
import time

import api.services.auth_store as auth_store_module
from api.security.models import AuthPrincipal
from api.security.scopes import DOCUMENT_READ, MODEL_INVOKE, scopes_for_user_role
from api.services.auth_support import VALID_ROLES
from agent.es.arc_semantic_review_transport import _approved_endpoint
from agent.es.evidence_core.arc_ordinary_a6_selection import OrdinaryA6Batch, OrdinaryA6Passage
from agent.es.evidence_core.arc_relax_shadow import MAX_ADD

_REQUIRED = frozenset({DOCUMENT_READ, MODEL_INVOKE})
_INDEX = re.compile(r"[a-z0-9][a-z0-9_.-]{0,127}\Z")
_TASK = "ordinary_a6_dual_verdict"


def _bounded(value, limit):
    return (type(value) is str and 0 < len(value) <= limit
            and value == value.strip() and not any(ord(c) < 32 or ord(c) == 127 for c in value))


def _day(value):
    return type(value) is str and date.fromisoformat(value).isoformat() == value


@dataclass(frozen=True, repr=False)
class OrdinaryA6OwnerGrant:
    owner_id: str
    account_created_at: str
    index: str
    source_ids: frozenset[str]
    endpoint: str
    model: str
    verify: bool | str

    def __post_init__(self):
        if (not _bounded(self.owner_id, 64)
                or not _bounded(self.account_created_at, 80)
                or not _bounded(self.index, 128) or not _INDEX.fullmatch(self.index)
                or ".." in self.index
                or type(self.source_ids) is not frozenset
                or not 1 <= len(self.source_ids) <= 128
                or any(not _bounded(s, 512) for s in self.source_ids)
                or not _bounded(self.endpoint, 2048) or not _bounded(self.model, 240)
                or not (self.verify is True or _bounded(self.verify, 4096))):
            raise ValueError("ordinary_a6_grant_invalid")


def bind_direct_ordinary_a6_policy(*, principal, authorization, question,
                                  date_from, date_to, deadline, resolve_grant):
    """Return a private callable, or None. Recheck actual credential each time.

    The original bearer remains in request-local memory, never transmitted
    to the model or persisted. Service/delegated credentials are unsupported.
    A separate live server-owned resolver must explicitly grant concrete ES
    document IDs and the destination. No index-wide or admin bypass.
    """
    if (type(principal) is not AuthPrincipal or principal.kind != "user"
            or not _bounded(principal.subject, 64) or not principal.credential_id
            or principal.account_created_at is not None
            or type(principal.scopes) is not frozenset
            or not _REQUIRED.issubset(principal.scopes)
            or type(authorization) is not str or len(authorization) > 8192
            or type(question) is not str or not 0 < len(question) <= 6000
            or type(deadline) not in (int, float) or not callable(resolve_grant)):
        return None
    scheme, separator, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or separator != " " or not token or token != token.strip():
        return None

    def live(grant):
        if (time.monotonic() >= deadline or not math.isfinite(deadline)
                or type(grant) is not OrdinaryA6OwnerGrant
                or grant.owner_id != principal.subject):
            return False
        claims = auth_store_module.parse_token(token)
        if (type(claims) is not dict or claims.get("sub") != principal.subject
                or claims.get("jti") != principal.credential_id
                or claims.get("mock_preview") is True
                or type(claims.get("iat")) is not int
                or type(claims.get("exp")) is not int
                or claims["exp"] <= time.time() or claims["iat"] > time.time()
                or type(claims.get("ver")) is not int):
            return False
        store = auth_store_module.AUTH_STORE
        row = store.get_user(principal.subject)
        if (type(row) is not dict or row.get("status") != "active"
                or row.get("created_at") != grant.account_created_at
                or row.get("role") not in VALID_ROLES
                or row.get("role") != principal.role
                or not _REQUIRED.issubset(scopes_for_user_role(row["role"]))
                or store.is_token_denied(principal.credential_id)
                or not store.is_token_current(principal.subject, claims["ver"])):
            return False
        # Direct tokens carry second-resolution issue time, not a generation.
        # Deny same-second ambiguity as well as tokens predating this account.
        created = datetime.fromisoformat(grant.account_created_at)
        if created.tzinfo is None or claims["iat"] <= created.timestamp():
            return False
        endpoint = _approved_endpoint(grant.index)
        return (endpoint is not None and endpoint.url == grant.endpoint
                and endpoint.model == grant.model and endpoint.verify == grant.verify
                and time.monotonic() < deadline)

    try:
        if not _day(date_from) or not _day(date_to) or date_from > date_to:
            return None
        initial = resolve_grant(principal.subject)
        if not live(initial):
            return None
    except Exception:
        return None

    def same_grant():
        current = resolve_grant(principal.subject)
        return type(current) is OrdinaryA6OwnerGrant and current == initial

    def check(*, task, batch, endpoint, model, verify):
        try:
            if (task != _TASK or type(batch) is not OrdinaryA6Batch
                    or batch.question != question or batch.index != initial.index
                    or batch.date_from != date_from or batch.date_to != date_to
                    or endpoint != initial.endpoint or model != initial.model
                    or type(verify) is not type(initial.verify) or verify != initial.verify
                    or type(batch.passages) is not tuple
                    or not 1 <= len(batch.passages) <= MAX_ADD
                    or any(type(p) is not OrdinaryA6Passage
                           or type(p.source_id) is not str
                           or p.source_id not in initial.source_ids
                           for p in batch.passages)):
                return False
            return (same_grant()
                    and live(initial)
                    and resolve_grant(principal.subject) == initial
                    and time.monotonic() < deadline)
        except Exception:
            return False

    return check
