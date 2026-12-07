"""Independent trusted model egress grants for the private adaptive pilot.

No startup activation, grant discovery or provider IO. The trusted caller
must supply a current operator-owned grant snapshot, not request or model data.
Scope, exact payload and source manifest checks supplement the existing
Worker's lease, canonical provenance and per-transmission reauthorization.
A private endpoint is not proof of an installed local model.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from agent.adaptive_retrieval.contracts import QueryConstraints, _bounded_text
from agent.adaptive_retrieval.evidence_ledger import PrivateCanonicalEvidence, _digest
from agent.adaptive_retrieval.semantic_batch import SemanticBatch, SYSTEM_PROMPT
from agent.es.evidence_core.arc_private_json import _unique_pairs
from agent.es.query_terms import (
    KEYWORD_EXTRACTION_SYSTEM_PROMPT, SYNONYM_EXPANSION_SYSTEM_PROMPT,
    _build_keyword_extraction_input, render_keyword_prompt, render_synonym_prompt,
)
from api.services.report_job_store import ReportJob, ADAPTIVE_OWNER_BINDING
from api.services.sraf_adaptive_job_runtime import AdaptiveJobIntent
from api.services.sraf_deep_scope_policy import DeepScopePolicy
from api.services.sraf_nround_local_models import LocalDeepModels, _endpoint, _model_name


def _hex(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _source(value):
    return (type(value) is tuple and len(value) == 2
            and type(value[0]) is str
            and re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,127}", value[0]) is not None
            and ".." not in value[0] and type(value[1]) is str
            and 1 <= len(value[1]) <= 256)


@dataclass(frozen=True, repr=False)
class DeepModelEgressGrant:
    owner_id: str
    owner_binding: str
    question_sha256: str
    endpoint: str
    model: str
    purpose: str
    sources: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        if (type(self.owner_id) is not str or not 1 <= len(self.owner_id) <= 64
                or self.owner_id != self.owner_id.strip()
                or not _hex(self.owner_binding) or not _hex(self.question_sha256)
                or _endpoint(self.endpoint) != self.endpoint or not _model_name(self.model)
                or self.purpose not in ("preparation", "semantic_batch")
                or type(self.sources) is not tuple or len(self.sources) > 4096
                or any(not _source(s) for s in self.sources)
                or len(set(self.sources)) != len(self.sources)
                or bool(self.sources) != (self.purpose == "semantic_batch")):
            raise ValueError("deep_egress_grant_invalid")


@dataclass(frozen=True, repr=False)
class DeepIndexEgressGrant:
    """Explicit operator permission for a whole approved dataset.

    Not inferred from read RBAC. Operator must independently certify all
    current and future documents for this destination and purpose. Do not
    use for mixed/unclassified data. Names do not attest index generation,
    alias immutability, dataset classification or provider locality.
    """
    owner_id: str
    owner_binding: str
    endpoint: str
    model: str
    purpose: str
    indexes: tuple[str, ...]

    def __post_init__(self):
        if (type(self.owner_id) is not str or not 1 <= len(self.owner_id) <= 64
                or self.owner_id != self.owner_id.strip()
                or not _hex(self.owner_binding)
                or _endpoint(self.endpoint) != self.endpoint or not _model_name(self.model)
                or self.purpose not in ("preparation", "semantic_batch")
                or type(self.indexes) is not tuple or not 1 <= len(self.indexes) <= 8
                or any(not _source((index, "placeholder")) for index in self.indexes)
                or len(set(self.indexes)) != len(self.indexes)):
            raise ValueError("deep_index_egress_grant_invalid")


@dataclass(frozen=True, repr=False)
class PrivateModelEgressPolicy:
    scope: DeepScopePolicy
    models: LocalDeepModels
    current_grants: Callable[[], tuple[DeepModelEgressGrant | DeepIndexEgressGrant, ...]]
    allow_index_grants: bool = False

    def __post_init__(self):
        if (type(self.scope) is not DeepScopePolicy
                or type(self.models) is not LocalDeepModels
                or not callable(self.current_grants)
                or type(self.allow_index_grants) is not bool):
            raise ValueError("deep_egress_policy_invalid")

    def _authorized(self, job, constraints, purpose, sources=()):
        if (type(job) is not ReportJob or type(constraints) is not QueryConstraints
                or job.status != "running" or job.phase != "agent_execution"
                or not self.scope.check_question_branches(job, constraints, ("CANONICAL_MAIN",))
                or not all(self.scope.check_owner_index(job, i) for i in constraints.allowed_indexes)):
            return False
        grants = self.current_grants()
        allowed_types = ((DeepModelEgressGrant, DeepIndexEgressGrant)
                         if self.allow_index_grants else (DeepModelEgressGrant,))
        if (type(grants) is not tuple or not 1 <= len(grants) <= 256
                or any(type(g) not in allowed_types for g in grants)):
            return False
        digest = sha256(job.prompt.encode("utf-8")).hexdigest()
        model = self.models.planner_model if purpose == "preparation" else self.models.semantic_model
        matches = [g for g in grants if (g.owner_id == job.owner_id
                   and g.owner_binding == job.metadata.get(ADAPTIVE_OWNER_BINDING)
                   and g.endpoint == self.models.endpoint
                   and g.model == model and g.purpose == purpose
                   and (type(g) is DeepIndexEgressGrant or g.question_sha256 == digest))]
        # No implicit union, fallback, or ambiguous document/index authority.
        if len(matches) != 1:
            return False
        grant = matches[0]
        if type(grant) is DeepIndexEgressGrant:
            permitted = (set(constraints.allowed_indexes).issubset(grant.indexes)
                         and all(index in grant.indexes for index, _ in sources))
        else:
            permitted = set(sources).issubset(grant.sources)
        return (permitted and self.scope.check_question_branches(
                    job, constraints, ("CANONICAL_MAIN",)))

    def check_preparation(self, job, constraints, prompt, system_prompt):
        try:
            if (type(prompt) is not str or type(system_prompt) is not str
                    or len(prompt) + len(system_prompt) > 32768
                    or not self._authorized(job, constraints, "preparation")
                    or constraints.keyword_policy != "flexible"):
                return False
            question = constraints.question.strip()
            if system_prompt == KEYWORD_EXTRACTION_SYSTEM_PROMPT:
                return prompt == render_keyword_prompt(_build_keyword_extraction_input(question))
            if system_prompt != SYNONYM_EXPANSION_SYSTEM_PROMPT:
                return False
            # Grant explicitly includes bounded derived lexical terms, not
            # arbitrary additional query text. Unrepresentable terms fail closed.
            prefix = render_synonym_prompt(question, ())[:-2]
            if not prompt.startswith(prefix):
                return False
            terms = json.loads(prompt[len(prefix):])
            return (type(terms) is list and 1 <= len(terms) <= 64
                    and all(_bounded_text(t, limit=100) == t for t in terms)
                    and len(set(terms)) == len(terms)
                    and prompt == render_synonym_prompt(question, terms))
        except Exception:
            return False

    def check_batch(self, job, constraints, batch, rows, sources, system_prompt):
        try:
            if (type(system_prompt) is not str or system_prompt != SYSTEM_PROMPT
                    or type(batch) is not SemanticBatch or type(batch.prompt) is not str
                    or not 1 <= len(batch.prompt) <= 200000
                    or type(batch.count) is not int or not 1 <= batch.count <= 125
                    or type(batch.first_id) is not int or not 1 <= batch.first_id <= 4096
                    or type(batch.target_count) is not int or not 1 <= batch.target_count <= 8
                    or type(rows) is not tuple or len(rows) != batch.count
                    or type(sources) is not tuple or not 1 <= len(sources) <= len(rows)
                    or any(not _source(s) or s[0] not in constraints.allowed_indexes for s in sources)
                    or tuple(sorted(set(sources))) != sources
                    or not self._authorized(job, constraints, "semantic_batch", sources)):
                return False
            source_keys = {_digest(s) for s in sources}
            pairs = set()
            used_sources = set()
            for pair, passage in rows:
                if (type(pair) is not tuple or len(pair) != 2 or not all(_hex(x) for x in pair)
                        or pair in pairs or pair[1] not in source_keys
                        or type(passage) is not PrivateCanonicalEvidence
                        or type(passage.text) is not str or not 1 <= len(passage.text) <= 16000):
                    return False
                pairs.add(pair)
                used_sources.add(pair[1])
            if used_sources != source_keys:
                return False
            payload = json.loads(batch.prompt, object_pairs_hook=_unique_pairs)
            if type(payload) is not dict or set(payload) != {"targets", "evidence"}:
                return False
            targets = payload["targets"]
            intent = AdaptiveJobIntent.from_options(job.options, job.prompt)
            allowed = ([("entity", t) for t in constraints.required_entities]
                       + [("aspect", t) for t in intent.target_aspects])
            if type(targets) is not list or len(targets) != batch.target_count:
                return False
            positions = []
            for i, target in enumerate(targets):
                if (type(target) is not dict or set(target) != {"id", "kind", "label"}
                        or type(target["id"]) is not int or target["id"] != i):
                    return False
                positions.append(allowed.index((target["kind"], target["label"])))
            if positions != sorted(set(positions)):
                return False
            expected = [{"id": batch.first_id + i, "text": row[1].text}
                        for i, row in enumerate(rows)]
            # Canonical byte equality prevents numeric coercion and any extra
            # envelope content. The Worker attests actual fetched provenance.
            return (batch.first_id + batch.count - 1 <= 4096
                    and payload["evidence"] == expected
                    and batch.prompt == json.dumps({"targets": targets, "evidence": expected},
                                                  ensure_ascii=False, separators=(",", ":")))
        except Exception:
            return False
