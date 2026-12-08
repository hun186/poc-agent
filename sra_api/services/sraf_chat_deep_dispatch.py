"""Opt-in automatic deep admission after the ordinary report is delivered internally.

No additional model calls in the HTTP request; only independent scope
compilation, a bounded SQLite lookup/insert and authenticated status links.
The ordinary scope receipt is never serialized. A missing or mismatched
receipt cannot create a Job; a previously accepted exact turn can be replayed.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re

from api.security.models import AuthPrincipal
from api.services.api_state_store import API_STORE
from api.services.report_job_store import InitialReportRef, _INITIAL_ARCHIVE_MAX_BYTES
from agent.es.ordinary_scope_receipt import (
    OrdinaryScopeReceipt, OrdinaryContentObservation, OrdinaryContentRow,
    OrdinaryEvidenceObservation, OrdinaryPromptObservation, OrdinarySourceObservation,
    OrdinaryJointReviewObservation,
    _canonical_row, _MAX_EVIDENCE_BYTES, _MAX_EVIDENCE_ROWS,
)
from api.services.turn_execution import AgentTurnResult
from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
from agent.utils.report_evidence_review import JointReviewObservation
from api.services.sraf_chat_deep_turn import (
    ChatDeepTurn, prepare_chat_deep_turn, replay_chat_deep_turn, resolve_deep_admission,
    DeepRuntimeUnavailable,
)
from api.services.sraf_deep_scope_policy import compile_deep_question, DeepScopeDenied
from api.services.sraf_adaptive_job_runtime import AdaptiveJobIntent, create_adaptive_job
from api.services.sraf_deep_startup_config import validate_chat_public_base
from api.services.report_job_service import browser_status_url
from api.services.sraf_session_namespace import ScopedChatSession, scoped_session_owned

_STATUS = {
    "queued": "排隊中",
    "running": "執行中",
    "completed": "已完成（登入後可下載）",
    "failed": "執行失敗",
    "interrupted": "已中斷",
    "cancelled": "已取消",
}


def prepare_auto_chat(state, principal: AuthPrincipal, *, turn_tokens: tuple[str, ...],
                      fmt: str, scoped_session: ScopedChatSession | None = None) -> ChatDeepTurn | None:
    """Return an optional private admission context; never fail ordinary chat."""
    if (getattr(state, "deep_chat_auto_base_url", None) is None
            or type(principal) is not AuthPrincipal or principal.kind != "user"
            or fmt != "markdown" or type(scoped_session) is not ScopedChatSession):
        return None
    try:
        validate_chat_public_base(state.deep_chat_auto_base_url)
        return prepare_chat_deep_turn(state, principal, turn_tokens=turn_tokens,
                                      scoped_session=scoped_session)
    except Exception:
        return None


def _scope_matches(receipt: OrdinaryScopeReceipt | None, constraints) -> bool:
    # Exact literal index, date and core terms. No inference from output,
    # router metadata or LLM-rewritten question. Requiring identical scope
    # may abstain when a grant includes more indexes than the ordinary search.
    return (
        type(receipt) is OrdinaryScopeReceipt
        and receipt.indexes == constraints.allowed_indexes
        and (receipt.date_from, receipt.date_to) ==
            (constraints.event_date.start, constraints.event_date.end)
        and receipt.core_terms == constraints.original_core_terms
        and constraints.analysis_date.source == "none"
        and not constraints.fixed_fields
        and not constraints.required_entities
        and constraints.keyword_policy == "flexible"
    )


def _observed_initial_report_ref(ordinary: AgentTurnResult) -> InitialReportRef | None:
    """Read back the exact existing disk snapshot, not merely a save call.

    Throttling, eviction, disabled persistence and mismatched serialization
    must not be represented as a durable pair. Retain bounded canonical
    bytes of the existing snapshot only; do not store the scope receipt or
    grant, or rebuild the initial Word here.
    """
    try:
        if (ordinary.turn_id != ordinary.request_id
                or type(ordinary.turn_id) is not str
                or re.fullmatch(r"[0-9a-f]{32}", ordinary.turn_id) is None):
            return None
        saved = API_STORE.read_raw().get("structured_history", {}).get(
            ordinary.session_id, {}).get(ordinary.turn_id)
        if (type(saved) is not dict or saved.get("mode") != "SRA_REPORT"
                or saved.get("session_id") != ordinary.session_id
                or saved.get("turn_id") != ordinary.turn_id
                or saved.get("request_id") != ordinary.request_id):
            return None
        def canonical(value):
            # JSON roundtrip reflects the existing JSON state format (e.g.
            # integer keys become strings); reject non-finite values.
            normalized = json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
            return json.dumps(normalized, ensure_ascii=False, allow_nan=False,
                              sort_keys=True, separators=(",", ":")).encode("utf-8")
        raw = canonical(saved)
        snapshot_hash = sha256(raw).hexdigest()
        if snapshot_hash != sha256(canonical(ordinary.output)).hexdigest():
            return None
        return InitialReportRef(ordinary.session_id, ordinary.turn_id, snapshot_hash,
                                raw if len(raw) <= _INITIAL_ARCHIVE_MAX_BYTES else None)
    except (OSError, TypeError, ValueError, AttributeError, OverflowError, RecursionError):
        return None


@dataclass(frozen=True, repr=False)
class OrdinaryHandoffCandidate:
    """Private candidate, NOT a durable job payload or egress authorization."""
    owner_id: str
    account_binding: str
    turn_key: str
    session_id: str
    request_id: str
    initial_snapshot_digest: str
    intent: AdaptiveJobIntent
    content: OrdinaryContentObservation
    evidence: OrdinaryEvidenceObservation
    prompt: OrdinaryPromptObservation


def _prepare_ordinary_handoff_candidate(state, identity, ordinary):
    """Independent live owner/scope + exact snapshot check; no dispatch or writes.

    Kept out of admission until durable ownership, replay, current source/model
    permission and worker-side revalidation are implemented. Index grant alone
    does not establish permission to send document content to a model.
    """
    try:
        if (type(identity) is not ChatDeepTurn or type(ordinary) is not AgentTurnResult
                or ordinary.session_id != identity.session_key
                or ordinary.turn_id != ordinary.request_id
                or ordinary.output.get("mode") != "SRA_REPORT"
                or not scoped_session_owned(identity.session_key, identity.principal)
                or getattr(state, "deep_chat_auto_base_url", None) is None):
            return None
        validate_chat_public_base(state.deep_chat_auto_base_url)
        policy, store = resolve_deep_admission(state)
        if policy is not identity.policy or store is not identity.store:
            return None
        grant, binding = policy._verified_principal(identity.principal)
        if binding != identity.account_binding:
            return None
        intent = compile_deep_question(ordinary.user_message, grant.indexes)
        if not _scope_matches(ordinary.ordinary_scope, intent.constraints):
            return None
        content, evidence, prompt, sources = (
            ordinary.ordinary_content, ordinary.ordinary_evidence,
            ordinary.ordinary_prompt, ordinary.ordinary_sources)
        if (type(content) is not OrdinaryContentObservation
                or type(evidence) is not OrdinaryEvidenceObservation
                or type(prompt) is not OrdinaryPromptObservation
                or type(sources) is not OrdinarySourceObservation
                or content.session_id != ordinary.session_id
                or content.request_id != ordinary.request_id
                or content.turn_key != identity.key
                or content.question_digest != sha256(ordinary.user_message.encode("utf-8")).hexdigest()
                or type(content.rows) is not tuple
                or not 0 < len(content.rows) <= _MAX_EVIDENCE_ROWS
                or not prompt.final
                or len(sources.sources) > 128):
            return None
        observed = set(sources.sources)
        total = 0
        seen = set()
        for item in content.rows:
            if type(item) is not OrdinaryContentRow or type(item.canonical_row) is not bytes:
                return None
            raw, w = item.canonical_row, item.witness
            total += len(raw)
            if (total > _MAX_EVIDENCE_BYTES or w.row_digest in seen
                    or (w.index, w.document_id) not in observed
                    or w.index not in intent.constraints.allowed_indexes
                    or sha256(raw).hexdigest() != w.row_digest
                    or _canonical_row(json.loads(raw)) != raw):
                return None
            seen.add(w.row_digest)
        builder = tuple(item.witness for item in content.rows)
        final_sources = tuple(w.source for w in prompt.final)
        final_refs = tuple(w.ref_no for w in prompt.final)
        if (len(set(final_refs)) != len(final_refs)
                or any(type(ref) is not int or ref <= 0 for ref in final_refs)
                or len(set(final_sources)) != len(final_sources)
                or set(final_sources).intersection(prompt.review_removed)
                or set(final_sources).union(prompt.review_removed) != set(prompt.compressed)
                or builder != evidence.builder
                or not set(evidence.tool_selected).issubset(builder)
                or not set(evidence.report_incoming).issubset(evidence.tool_selected)
                or not set(prompt.picked).issubset(evidence.report_incoming)
                or not set(prompt.compressed).issubset(prompt.picked)
                or not set(w.source for w in prompt.final).issubset(prompt.compressed)
                or not set(prompt.review_removed).issubset(prompt.compressed)):
            return None
        if replay_chat_deep_turn(state, identity, prompt=ordinary.user_message) is not None:
            return None
        initial = _observed_initial_report_ref(ordinary)
        if (initial is None or initial._snapshot_json is None
                or policy._verified_principal(identity.principal) != (grant, binding)
                or not scoped_session_owned(identity.session_key, identity.principal)):
            return None
        return OrdinaryHandoffCandidate(
            identity.principal.subject, binding, identity.key, ordinary.session_id,
            ordinary.request_id, initial.snapshot_sha256, intent, content, evidence, prompt)
    except Exception:
        return None


@dataclass(frozen=True, repr=False)
class OrdinaryJointHandoffAdvisory:
    """Count-only planning input; never evidence sufficiency or egress authority."""
    _candidate: OrdinaryHandoffCandidate
    _observation: OrdinaryJointReviewObservation
    # ordered per-target counts, excluding truncated and empty notes
    support: tuple[tuple[int, int], ...]

    def safe_audit(self):
        return {"targets": len(self.support),
                "targets_with_no_full_note_support": sum(e == 0 for e, _ in self.support),
                "full_note_support_pairs": sum(e for e, _ in self.support),
                "coverage_sufficient": False, "request_wide_attested": False}


def _prepare_joint_handoff_advisory(state, identity, ordinary):
    """Independently bind exact owner, saved initial, compiled targets and prompt.

    No new IO beyond the existing read-only admission/snapshot verification.
    Counts are a lower-bound advisory over observed proposals, not truth,
    negative evidence, proof of report coverage, or a reason to suppress jobs.
    """
    candidate = _prepare_ordinary_handoff_candidate(state, identity, ordinary)
    if candidate is None:
        return None
    try:
        observed = ordinary.ordinary_joint_review
        if (type(observed) is not OrdinaryJointReviewObservation
                or (observed.session_id, observed.request_id, observed.question_digest,
                    observed.turn_key, observed.prompt_digest) !=
                   (candidate.session_id, candidate.request_id, candidate.content.question_digest,
                    candidate.turn_key, candidate.prompt.prompt_digest)
                or type(observed.review) is not JointReviewObservation
                or observed.review.question_digest != candidate.content.question_digest
                or type(observed.final_matches) is not tuple
                or tuple(w for w, _ in observed.final_matches) != candidate.prompt.final
                or candidate.prompt.review_removed
                or len(observed.review.rows) != len(observed.final_matches)):
            return None
        evaluator = RequestWideCoverageEvaluator(
            constraints=candidate.intent.constraints, target_aspects=candidate.intent.target_aspects)
        targets = tuple((t.kind, t.label) for t in evaluator.targets)
        if observed.review.targets != targets:
            return None
        reviewed = {ref: ids for ref, _, ids in observed.review.rows}
        if len(reviewed) != len(observed.final_matches):
            return None
        evidence = [set() for _ in targets]
        sources = [set() for _ in targets]
        for witness, matches in observed.final_matches:
            if (type(matches) is not tuple or reviewed.get(witness.ref_no) != matches
                    or any(type(i) is not int or not 0 <= i < len(targets) for i in matches)
                    or tuple(sorted(set(matches))) != matches):
                return None
            if witness.note_status != "full":
                continue
            for i in matches:
                evidence[i].add(witness.source.row_digest)
                sources[i].add((witness.source.index, witness.source.document_id))
        return OrdinaryJointHandoffAdvisory(
            candidate, observed, tuple((len(e), len(s)) for e, s in zip(evidence, sources)))
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError, RecursionError):
        return None


def admit_after_ordinary(state, identity: ChatDeepTurn, ordinary: AgentTurnResult):
    """Trusted post-response builder; return only a verified persisted Job."""
    if (type(identity) is not ChatDeepTurn or type(ordinary) is not AgentTurnResult
            or ordinary.output.get("mode") != "SRA_REPORT"
            or ordinary.session_id != identity.session_key):
        raise DeepScopeDenied("deep_chat_scope_unverified")
    if getattr(state, "deep_chat_auto_base_url", None) is None:
        raise DeepRuntimeUnavailable("deep_runtime_unavailable")
    validate_chat_public_base(state.deep_chat_auto_base_url)
    prompt = ordinary.user_message
    existing = replay_chat_deep_turn(state, identity, prompt=prompt)
    if existing is not None:
        return existing, False
    policy, store = resolve_deep_admission(state)
    if policy is not identity.policy or store is not identity.store:
        raise DeepRuntimeUnavailable("deep_runtime_unavailable")
    grant, binding = policy._verified_principal(identity.principal)
    if binding != identity.account_binding:
        raise DeepScopeDenied("deep_owner_denied")
    intent = compile_deep_question(prompt, grant.indexes)
    if not _scope_matches(ordinary.ordinary_scope, intent.constraints):
        raise DeepScopeDenied("deep_chat_scope_unverified")
    if policy._verified_principal(identity.principal) != (grant, binding):
        raise DeepScopeDenied("deep_owner_denied")
    # Optional association of a verified saved snapshot. Legacy admission
    # remains unchanged if an exact snapshot cannot be observed; never
    # fabricate a pair or backfill on replay.
    initial_ref = _observed_initial_report_ref(ordinary)
    job, created = create_adaptive_job(
        store, intent=intent, owner_id=identity.principal.subject,
        owner_binding=binding, idempotency_key=identity.key,
        max_active_jobs=policy.max_active_jobs,
        **({"initial_report_ref": initial_ref} if initial_ref is not None else {}),
    )
    # Includes same-transaction checkpoint and current owner/scope validation.
    verified = replay_chat_deep_turn(state, identity, prompt=prompt)
    if verified is None or verified.job_id != job.job_id:
        raise DeepScopeDenied("deep_chat_replay_unverified")
    return verified, created


def append_deep_chat_status(response: dict, state, identity, ordinary) -> None:
    """Called only after ordinary rendering, snapshots/session save and trace.

    A failure (including queue-full, invalid scope, storage or URL error)
    must leave ordinary answer and Word intact, without a fake Job ID.
    """
    if identity is None or ordinary.output.get("mode") != "SRA_REPORT":
        return
    try:
        base = validate_chat_public_base(state.deep_chat_auto_base_url)
        message = response["choices"][0]["message"]
        if type(message.get("content")) is not str or type(message.get("context")) is not dict:
            return
        job, created = admit_after_ordinary(state, identity, ordinary)
        relative = browser_status_url(job.job_id)
        if relative is None or job.status not in _STATUS:
            raise ValueError("invalid_deep_status")
        url = base + relative
        prefix = "已建立" if created else "沿用同一訊息先前建立的"
        suffix = (
            "\n\n---\n\n**深度多輪報告（另行執行）**\n\n"
            "上方 Word 為一般版單輪報告。"
            + prefix + "深度報告任務；回覆時的狀態：" + _STATUS[job.status] + "。\n\n"
            + "[查看深度版進度／完成後下載 Word](" + url + ")\n\n"
            "初報正文不會自動變更。點擊連結取得最新進度；可關閉此頁，稍後以相同 SRAF 帳號登入查看；未完成時不提供深度 Word。"
        )
        message["content"] += suffix
        message["context"]["deep_report"] = {
            "job_id": job.job_id, "status": job.status, "browser_status_url": url,
        }
    except Exception:
        # Fixed message only. Never expose internal prompt, scope, index, token
        # or claim that admission succeeded if its verification failed.
        try:
            response["choices"][0]["message"]["content"] += (
                "\n\n深度版本次無法自動確認任務；上方一般版報告不受影響。"
            )
        except Exception:
            pass
