"""Controlled B/C comparison through real ES, actual Worker and committed DOCX.

Only the disposable synthetic benchmark calls this module. A (ordinary
ReportAgent) is deliberately NOT simulated by a one-round deep job. No real
LLM, no provider tokens, no factual report-quality or causal superiority claim.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic_ns
from types import SimpleNamespace
from unittest.mock import patch

from tools.sraf_retrieval_benchmark import _require, CLUSTER, SERVER_VERSION
from tools.sraf_benchmark_multiround import _ENV, proposal_callback, truth_assessor

_POLICY = {**_ENV, "SRAF_ARC_GROUP_FREQUENCY": "shadow", "SRAF_ARC_RANK": "shadow",
           "SRAF_ARC_GROUP_FREQUENCY_MAX_HITS": "128",
           "REPORT_MAX_EVIDENCE_SNIPS": "120", "SRAF_REPORT_DIVERSE_EVIDENCE": "0"}
_SAFE_STOPS = frozenset(("ROUND_BUDGET_EXHAUSTED", "RESOURCE_BUDGET_EXHAUSTED",
                        "DIMINISHING_RETURNS", "NO_EXPECTED_GAIN", "NO_NEW_QUERY_PLAN"))


class _CountedES:
    """Forward only the existing PIT operations; verify every returned identity."""
    def __init__(self, client, index, known, wrong, counts, violations):
        self.client, self.index, self.known, self.wrong = client, index, known, wrong
        self.counts, self.violations = counts, violations

    def options(self, **kwargs):
        return _CountedES(self.client.options(**kwargs), self.index, self.known,
                          self.wrong, self.counts, self.violations)

    def open_point_in_time(self, **kwargs):
        if kwargs.get("index") != self.index:
            self.violations.append("index")
            raise ValueError("invalid_worker_benchmark_scope")
        self.counts["pit_open"] += 1
        return self.client.open_point_in_time(**kwargs)

    def search(self, **kwargs):
        if "index" in kwargs or not kwargs.get("body", {}).get("pit"):
            self.violations.append("search")
            raise ValueError("invalid_worker_benchmark_scope")
        self.counts["search"] += 1
        response = self.client.search(**kwargs)
        for hit in response.body["hits"]["hits"]:
            if (hit["_index"] != self.index or hit["_id"] not in self.known
                    or hit["_id"] in self.wrong or hit["_source"]["uuid"] != hit["_id"]):
                self.violations.append("source")
                raise ValueError("invalid_worker_benchmark_scope")
        return response

    def close_point_in_time(self, **kwargs):
        self.counts["pit_close"] += 1
        return self.client.close_point_in_time(**kwargs)


def _batch_result(prompt, batch, rows, oracle):
    """Same text/date/target oracle as scalar; IDs map to exact authorized rows."""
    payload = json.loads(prompt)
    entries, targets = payload["evidence"], payload["targets"]
    _require(prompt == batch.prompt and len(rows) == len(entries) == batch.count,
             "invalid_worker_batch_binding")
    results = []
    for i, (entry, (_, passage)) in enumerate(zip(entries, rows), batch.first_id):
        _require(entry["id"] == i and entry["text"] == passage.text,
                 "invalid_worker_batch_binding")
        results.append({"id": i, "matches": [
            target["id"] for target in targets
            if oracle(SimpleNamespace(kind=target["kind"], label=target["label"]), passage)
        ]})
    return json.dumps({"results": results}, ensure_ascii=False)


def _preparation_response(prompt, system_prompt, *, question, vocabulary):
    """Controlled answer uses only literal query-side words, never truth or hits."""
    _require(bool(vocabulary) and all(term in question for term in vocabulary),
             "invalid_worker_preparation_boundary")
    if (system_prompt.startswith("你是一個「通用查詢關鍵字萃取器」。")
            and prompt == "使用者查詢如下：\n" + question):
        return "keywords", json.dumps(list(vocabulary), ensure_ascii=False)
    core_list = ", ".join(f'"{term}"' for term in vocabulary)
    if (system_prompt.startswith("你是一個「文本檢索查詢關鍵詞同義詞擴充器」。")
            and prompt == ("查詢句子（query）：\n" + question
                           + "\n\n核心關鍵詞（core_terms）：\n[" + core_list + "]")):
        # Neutral model aliases; real manual/script expansion still runs.
        return "synonyms", "{}"
    raise ValueError("invalid_worker_preparation_boundary")


_MULTI_ASPECTS = ("主要事件", "政策措施")
# Independent hand-authored labels for the frozen challenge case. Policy
# evidence requires an explicit public restriction or announcement, not
# merely a traffic detour. Labels never enter the planner/preparation prompt.
_POLICY_PASSAGES = frozenset((
    "霧川區洪水造成東橋封路，公告至午夜。",
    "霧川區淹水導致道路管制，北段禁止通行。",
    "霧川區淹水導致道路管制，南段暫停通行。",
    "霧川區洪水造成道路管制，兩處隧道封閉。",
))


def _multifacet_truth(case, docs):
    _require(case.scenario == "independent_concepts", "invalid_worker_benchmark_truth")
    relevant = {d["uuid"]: d["rawInfo"]["content"] for d in docs if d["uuid"] in case.relevant}
    policy = {identity for identity, text in relevant.items() if text in _POLICY_PASSAGES}
    _require(len(relevant) == 6 and len(policy) == 4
             and {relevant[i] for i in policy} == _POLICY_PASSAGES,
             "invalid_worker_benchmark_truth")
    truth = {_MULTI_ASPECTS[0]: frozenset(relevant), _MULTI_ASPECTS[1]: frozenset(policy)}
    texts = {label: frozenset(relevant[i] for i in ids) for label, ids in truth.items()}

    def assess(target, passage):
        return (target.kind == "aspect" and target.label in texts
                and passage.date_iso == case.date and passage.text in texts[target.label])

    return truth, assess



@contextmanager
def _isolated_signed_identity(root, index):
    """Temporary real AuthStore and signed bearer credentials; no live accounts."""
    import api.services.auth_store as auth_store_module
    from api.services.auth_support import AuthUser
    from api.services.auth_tokens import create_token
    from api.security.principal import optional_principal
    from api.services.sraf_deep_scope_policy import DeepOwnerGrant, DeepScopePolicy

    bootstrap = root / "bootstrap.json"
    bootstrap.write_text('{"superusers":[]}', encoding="utf-8")
    env = {"SRA_AUTH_USERS_FILE": str(root / "users.json"),
           "SRA_BOOTSTRAP_SUPERUSERS_FILE": str(bootstrap),
           "SRA_BOOTSTRAP_SUPERUSERS": "[]",
           "SRA_BOOTSTRAP_SUPERUSER_USERNAME": "",
           "SRA_BOOTSTRAP_SUPERUSER_PASSWORD": "",
           "SRA_AUTH_SECRET": secrets.token_urlsafe(48),
           "SRA_AUTH_TOKEN_TTL_SECONDS": "600",
           "SRA_LOGIN_AUDIT_FILE": str(root / "login-audit.json"),
           "SRA_EDITOR_AUDIT_LOG": str(root / "audit.jsonl")}
    with patch.dict(os.environ, env):
        auth = auth_store_module.AuthStore()
        with patch.object(auth_store_module, "AUTH_STORE", auth):
            name, other = "isolated-benchmark", "isolated-foreign"
            headers = []
            for username in (name, other):
                auth.register(username, "Aa1!" + secrets.token_urlsafe(24))
                auth.approve_user(username, "superuser", approved_by="isolated-test")
                token = create_token(AuthUser(username, "superuser", "active"), auth.get_user)
                headers.append({"Authorization": "Bearer " + token})
            principal = optional_principal(headers[0]["Authorization"])
            policy = DeepScopePolicy((DeepOwnerGrant(name, auth.get_user(name)["created_at"], (index,)),), 1)
            yield (policy, principal), tuple(headers)


def _http_admit(worker, policy, store, reports, question, headers):
    """Use actual routers and auth dependencies; never override principal."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.routers import report_jobs, nround_progress, nround_admission

    app = FastAPI()
    app.include_router(report_jobs.router)
    app.include_router(nround_progress.router)
    app.include_router(nround_admission.router)
    app.state.report_job_store = store
    app.state.report_job_worker = worker
    app.state.report_jobs_reports_root = reports
    app.state.deep_scope_policy = policy
    owner, foreign = headers
    head = {**owner, "Idempotency-Key": "case"}
    body = {"prompt": question}
    url = "/v1/report/jobs/deep"
    reason = "invalid_worker_natural_admission"
    with TestClient(app) as c:
        _require(c.post(url, json=body).status_code == 401, reason)
        _require(c.post(url, headers={**foreign, "Idempotency-Key": "foreign"},
                        json=body).status_code == 403, reason)
        _require(c.post(url, headers={**owner, "Idempotency-Key": "rejected"},
                        json={"prompt": question + "\n只限其他索引"}).status_code == 422, reason)
        _require(store.list_owned_summaries(owner_kind="user", owner_id="isolated-benchmark") == []
                 and store.list_owned_summaries(owner_kind="user", owner_id="isolated-foreign") == [], reason)
        accepted = c.post(url, headers=head, json=body)
        _require(accepted.status_code == 202 and accepted.json()["status"] == "queued", reason)
        job_id = accepted.json()["job_id"]
        replay = c.post(url, headers=head, json=body)
        _require(replay.status_code == 202 and replay.json()["job_id"] == job_id, reason)
        status = "/v1/report/jobs/" + job_id
        _require(c.get(status, headers=owner).status_code == 200
                 and c.get(status + "/word", headers=owner).status_code == 409, reason)
        for suffix in ("", "/nround-progress", "/word"):
            _require(c.get(status + suffix, headers=foreign).status_code == 404, reason)
    job = store.get(job_id)
    _require(job is not None and job.prompt == question and job.status == "queued", reason)
    return app, job


def _http_readback(app, persisted, reports, headers):
    from fastapi.testclient import TestClient
    owner, foreign = headers
    status = "/v1/report/jobs/" + persisted.job_id
    reason = "invalid_worker_natural_admission"
    with TestClient(app) as c:
        view = c.get(status, headers=owner)
        progress = c.get(status + "/nround-progress", headers=owner)
        _require(view.status_code == 200 and view.json()["status"] == persisted.status
                 and view.json()["metadata"] == {} and view.json()["options"] == {}
                 and view.json()["nround_progress_available"] is True
                 and progress.status_code == 200, reason)
        downloaded = c.get(status + "/word", headers=owner)
        delivered = persisted.status == "completed"
        if delivered:
            _require(downloaded.status_code == 200 and downloaded.headers.get("cache-control") == "no-store"
                     and downloaded.content == (reports / persisted.docx_basename).read_bytes(), reason)
        else:
            _require(downloaded.status_code == 409, reason)
        for suffix in ("", "/nround-progress", "/word"):
            _require(c.get(status + suffix, headers=foreign).status_code == 404
                     and c.get(status + suffix).status_code == 401, reason)
    return {"actual_asgi_routes": True, "actual_signed_bearer": True,
            "same_worker_admission_and_execution": True, "idempotent_replay": True,
            "owner_status_progress_readback": True, "foreign_and_unauthenticated_denied": True,
            "download_matches_committed_word": True if delivered else None,
            "non_delivery_download_denied": True if not delivered else None}


def _run_arm(client, index, docs, case, advanced, root, *, min_support=2, prepare=False,
             admission=None, multi_aspect=False, http_headers=None, guidance_policy=None):
    _require(http_headers is None or (admission is not None and prepare), "invalid_worker_natural_admission")
    _require(admission is None or prepare or not advanced, "invalid_worker_natural_admission")
    _require(not multi_aspect or (admission is not None and prepare), "invalid_worker_natural_admission")
    _require(not prepare or advanced, "invalid_worker_preparation_boundary")
    # Imports only in the isolated experiment. The real Worker, store, report
    # generator and exporter remain in use. No default provider is injected.
    from docx import Document
    from agent import report_agent
    from agent.adaptive_retrieval.contracts import QueryConstraints, DateWindow
    from agent.adaptive_retrieval.coverage_evaluator import RequestWideCoverageEvaluator
    from agent.adaptive_retrieval.coordinator import AdaptiveRequestCoordinator
    from agent.adaptive_retrieval.evidence_ledger import _digest as source_digest
    from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
    from api.services import report_job_worker, sraf_adaptive_job_runtime
    from api.services.export_word_service import ExportWordService
    from api.services.report_job_store import ReportJobStore
    from api.services.sraf_adaptive_job_runtime import (
        AdaptiveJobIntent, AdaptiveJobRuntime, create_adaptive_job)
    from api.core.presenters.evidence_usage import safe_evidence_usage

    root.mkdir()
    store = ReportJobStore(root / "jobs.db")
    store.initialize()
    # Runtime callbacks close over the actual persisted Job/scope, which
    # are bound before any Worker execution. The HTTP path can therefore
    # install the very same Worker used for admission and execution.
    policy, principal = admission if admission is not None else (None, None)
    facet = (" ".join(case.core_terms) if admission is None else
             (_MULTI_ASPECTS[0] if multi_aspect else "主要事件"))
    facet_truth = None
    if multi_aspect:
        facet_truth, oracle = _multifacet_truth(case, docs)
    else:
        oracle = truth_assessor(case, docs, facet)
    _require(guidance_policy is None or (guidance_policy in ("fixed", "guided")
             and advanced and prepare and http_headers is not None),
             "invalid_worker_benchmark_coverage")
    propose = proposal_callback(case, cooperative=advanced,
                                follow_guidance=guidance_policy == "guided")
    proposal_trace = []
    counts = {"pit_open": 0, "search": 0, "pit_close": 0}
    calls = {"planner": 0, "scalar": 0, "batch": 0, "report": 0}
    violations, exports, refs = [], [], []
    counted = _CountedES(client, index, {d["uuid"] for d in docs},
                         case.wrong_date, counts, violations)
    authorized = {}
    preparation_calls, prepared_objects = [], []
    question = case.question
    vocabulary = (case.entity, *case.core_terms)

    def planner(prompt, *, system_prompt, timeout):
        calls["planner"] += 1
        answer = propose(prompt, system_prompt=system_prompt)
        if guidance_policy is not None:
            payload = json.loads(prompt.split("\n", 1)[1])
            guidance = payload.get("cooperative_lexical_strategy", {}).get(
                "coverage_guidance_read_only", {})
            goal = guidance.get("goal")
            _require(goal in (None, "broaden_source_discovery",
                              "discover_alternative_vocabulary", "focus_missing_support"),
                     "invalid_worker_benchmark_coverage")
            proposal_trace.append((goal, json.loads(answer)))
        return answer

    def scalar(target, evidence, *, timeout):
        if advanced:
            violations.append("scalar_fallback")
            raise ValueError("unexpected_worker_benchmark_callback")
        calls["scalar"] += 1
        return oracle(target, evidence)

    def owner(live, name):
        return (live.owner_id == "isolated-benchmark" and live.job_id == job.job_id and name == index
                and (admission is None or policy.check_owner_index(live, name)))

    def branches(live, constraints, names):
        return (owner(live, index) and constraints == scope and names == ("CANONICAL_MAIN",)
                and (admission is None or policy.check_question_branches(live, constraints, names)))

    def authorize_preparation(live, constraints, prompt, system_prompt):
        if not prepare or not branches(live, constraints, ("CANONICAL_MAIN",)) or any(counts.values()):
            violations.append("preparation_scope")
            return False
        _preparation_response(prompt, system_prompt, question=question, vocabulary=vocabulary)
        return True

    def preparation_call(prompt, *, system_prompt, timeout):
        stage, response = _preparation_response(
            prompt, system_prompt, question=question, vocabulary=vocabulary)
        _require(prepare and not any(counts.values()) and timeout >= 1
                 and tuple(preparation_calls + [stage]) in (("keywords",), ("keywords", "synonyms")),
                 "invalid_worker_preparation_boundary")
        preparation_calls.append(stage)
        return response

    def authorize(live, constraints, batch, rows, sources, system_prompt):
        if not branches(live, constraints, ("CANONICAL_MAIN",)):
            return False
        authorized[batch.prompt] = (batch, rows)
        return True

    def batch_call(prompt, *, system_prompt, timeout):
        calls["batch"] += 1
        try:
            batch, rows = authorized.pop(prompt)
            return _batch_result(prompt, batch, rows, oracle)
        except Exception:
            violations.append("batch_binding")
            raise

    def report(prompt, **kwargs):
        calls["report"] += 1
        payload = json.loads(prompt)
        refs[:] = [row["ref_no"] for row in payload["ev"]]
        _require(bool(refs) and all(type(n) is int and n > 0 for n in refs),
                 "invalid_worker_report_projection")
        # Deterministic wording, not an evaluated or actual LLM report.
        return "受控合成驗收；僅確認證據交付：" + "、".join(
            "來源" + str(n) for n in refs) + "。"

    def forbid(*args, **kwargs):
        violations.append("unexpected_provider_or_ordinary_route")
        raise ValueError("unexpected_worker_benchmark_callback")

    original_export = ExportWordService.build_docx_bytes
    def observe_export(self, output, filename="agent_output.docx"):
        # Observe the real output then forward unchanged to the actual exporter.
        exports.append(output)
        return original_export(self, output, filename=filename)

    runtime = AdaptiveJobRuntime(lambda: counted, planner, scalar,
        policy.check_owner_index if http_headers is not None else owner,
        policy.check_question_branches if http_headers is not None else branches, report,
        report_model_id="controlled-report:synthetic",
        _cooperative_lexical_enabled=advanced,
        _preparation_call=preparation_call if prepare else None,
        _check_preparation_egress=authorize_preparation if prepare else None,
        _arc_deep_hint_enabled=advanced, _arc_deep_feedback_enabled=advanced,
        _arc_deep_semantic_reuse_enabled=advanced, _arc_deep_semantic_rank_enabled=advanced,
        _arc_deep_evidence_relax_enabled=advanced, _arc_deep_report_tighten_enabled=advanced,
        _arc_deep_batch_decision_enabled=advanced,
        _semantic_batch_limits=(SemanticBatchLimits(120, 65536, 4096, adaptive_output=True,
                                                   max_recovery_calls=2) if advanced else None),
        _semantic_batch_call=batch_call if advanced else None,
        _check_semantic_batch_egress=authorize if advanced else None,
        _semantic_batch_request_limit=32 if advanced else 0)
    # Experimental threshold only. Bind the actual evaluator used by the
    # Worker, not a replacement coverage algorithm or a production switch.
    # Capture all constructions (intent validation also constructs one).
    evaluators, coordinators = [], []
    def build_evaluator(**kwargs):
        evaluator = RequestWideCoverageEvaluator(
            **kwargs, min_evidence_per_target=min_support,
            min_sources_per_target=min_support)
        evaluators.append(evaluator)
        return evaluator

    def build_coordinator(**kwargs):
        coordinator = AdaptiveRequestCoordinator(**kwargs)
        coordinators.append(coordinator)
        if kwargs.get('_prepared_initial') is not None:
            prepared_objects.append(kwargs['_prepared_initial'])
        return coordinator

    reports = root / "reports"
    worker = report_job_worker.ReportJobWorker(store, reports, adaptive_runtime=runtime)
    http_app = None
    if admission is None:
        scope = QueryConstraints(question=case.question,
            event_date=DateWindow(case.date, case.date, "day", "explicit_user", case.date),
            analysis_date=DateWindow(), allowed_indexes=(index,),
            required_entities=(case.entity,), original_core_terms=case.core_terms)
        facet = " ".join(case.core_terms)
        intent = AdaptiveJobIntent(scope, ((case.entity,), *((term,) for term in case.core_terms)),
                                   (case.entity, *case.core_terms), (facet,))
        job, _ = create_adaptive_job(store, intent=intent, owner_id="isolated-benchmark",
                                     idempotency_key="case", max_active_jobs=1)
    else:
        if http_headers is not None:
            http_app, job = _http_admit(worker, policy, store, reports, case.question, http_headers)
            created = True
        else:
            from api.services.sraf_deep_scope_policy import DeepQuestionUnsupported
            # Verify rejected extra prose cannot silently become a broader job.
            try:
                policy.admit(store, principal=principal, prompt=case.question + "\n只限其他索引",
                             idempotency_key="rejected")
            except DeepQuestionUnsupported:
                pass
            else:
                raise ValueError("invalid_worker_natural_admission")
            _require(store.list_owned_summaries(owner_kind="user", owner_id=principal.subject) == [],
                     "invalid_worker_natural_admission")
            job, created = policy.admit(store, principal=principal, prompt=case.question,
                                        idempotency_key="case")
        intent = AdaptiveJobIntent.from_options(job.options, job.prompt)
        scope = intent.constraints
        _require(created and job.prompt == case.question
                 and scope.question == case.question
                 and scope.allowed_indexes == (index,)
                 and scope.event_date.start == scope.event_date.end == case.date
                 and scope.event_date.source == "explicit_user"
                 and scope.original_core_terms == (case.entity + "".join(case.core_terms),)
                 and intent.target_aspects == (_MULTI_ASPECTS if multi_aspect else ("主要事件",))
                 and not scope.required_entities
                 and policy.check_owner_index(job, index)
                 and not policy.check_owner_index(job, "outside-benchmark")
                 and policy.check_question_branches(job, scope, ("CANONICAL_MAIN",)),
                 "invalid_worker_natural_admission")
        facet = intent.target_aspects[0]
    start = monotonic_ns()
    with patch.object(report_job_worker, "execute_agent_turn", forbid), \
            patch.object(report_agent, "call_llm", forbid), \
            patch.object(ExportWordService, "build_docx_bytes", observe_export), \
            patch.object(sraf_adaptive_job_runtime, "RequestWideCoverageEvaluator", build_evaluator), \
            patch.object(sraf_adaptive_job_runtime, "AdaptiveRequestCoordinator", build_coordinator):
        claimed = store.claim_next()
        _require(claimed is not None and claimed.job_id == job.job_id, "invalid_worker_benchmark_execution")
        worker.execute(claimed)
    elapsed = (monotonic_ns() - start) // 1000000
    persisted = store.get(job.job_id)
    checkpoint = NroundCheckpointStore(store.db_path).get_public(job.job_id)
    _require(not violations and persisted.options == job.options and persisted.prompt == case.question
             and checkpoint is not None,
             "invalid_worker_benchmark_execution")
    files = list(reports.glob("*.docx"))
    # Establish actual completed multi-round coverage even for a task that
    # correctly does not publish a report. No fabricated zero recall.
    active = [e for e in evaluators if e.safe_audit()["round"] > 0]
    _require(len(active) == 1 and len(coordinators) == (2 if prepare else 1),
             "invalid_worker_benchmark_coverage")
    evaluator, coordinator = active[0], coordinators[-1]
    audit = evaluator.safe_audit()
    number = checkpoint["completed_rounds"]
    facets = evaluator._facet_counts_for_round(number)
    _require(audit["round"] == number and audit["request_wide_attested"] is True
             and audit["result_incomplete"] is False and audit["failed_closed"] is False
             and evaluator._min_sources == evaluator._min_evidence == min_support
             and facets is not None and len(facets) == len(evaluator.targets),
             "invalid_worker_benchmark_coverage")
    supported = {source for pairs in evaluator._support.values() for _, source in pairs}
    expected = {source_digest((index, docid)) for docid in case.relevant}
    _require(supported <= expected, "invalid_worker_benchmark_truth")
    facet_observation = None
    if multi_aspect:
        _require(tuple((t.kind, t.label) for t in evaluator.targets) == tuple(
            ("aspect", label) for label in _MULTI_ASPECTS), "invalid_worker_benchmark_truth")
        facet_observation = []
        for i, target in enumerate(evaluator.targets):
            target_truth = {source_digest((index, identity)) for identity in facet_truth[target.label]}
            observed = {source for _, source in evaluator._support[i]}
            _require(observed <= target_truth and len(observed) == facets[i][1],
                     "invalid_worker_benchmark_truth")
            facet_observation.append({"aspect": target.label, "truth_sources": len(target_truth),
                "supported_sources": len(observed), "false_positive_sources": len(observed - target_truth),
                "recall": len(observed) / len(target_truth)})
    executed = coordinator._executed_lexical
    if advanced:
        _require(len(executed) == len(coordinator.history) == number
                 and all(row.record is record for row, record in zip(executed, coordinator.history)),
                 "invalid_worker_benchmark_coverage")
    else:
        _require(not executed, "invalid_worker_benchmark_coverage")
    preparation_observation = None
    if prepare:
        _require(preparation_calls == ["keywords", "synonyms"]
                 and len(prepared_objects) == 1 and not coordinators[0].history
                 and bool(executed), "invalid_worker_preparation_boundary")
        prepared = prepared_objects[0]
        first = executed[0]
        _require(prepared._budget is coordinator._budget
                 and prepared.constraints is coordinator._constraints
                 and prepared.model_calls_claimed == coordinator._budget.preparation_calls_claimed == 2
                 and first.core == prepared.core_terms
                 and first.core != scope.original_core_terms
                 and first.optional == ()
                 and first.groups == tuple(tuple(sorted(g)) for g in prepared.term_groups)
                 and first.effective == prepared.effective_terms,
                 "invalid_worker_preparation_boundary")
        preparation_observation = {"controlled_callbacks_by_role": {"keywords": 1, "synonyms": 1},
                                   "claims": 2, "executed_first_round_adopted": True,
                                   "original_core_count": len(scope.original_core_terms),
                                   "prepared_core_count": len(prepared.core_terms),
                                   "prepared_group_count": len(prepared.term_groups),
                                   "effective_term_count": len(prepared.effective_terms)}
    outcome = {"job_status": persisted.status, "terminal_reason": checkpoint["termination"],
               "completed_rounds": checkpoint["completed_rounds"], "es_sdk_attempts": sum(counts.values()),
               "callbacks": calls, "elapsed_ms": elapsed, "report_delivered": False,
               "coverage": {"required_sources_per_target": min_support,
                   "required_evidence_per_target": min_support,
                   "semantic_sources": len(supported), "semantic_source_recall": len(supported)/len(expected),
                   "false_positive_sources": len(supported - expected),
                   "target_count": len(facets), "missing_targets": audit["missing_targets"],
                   "facet_counts": [list(row) for row in facets]},
               "completed_cooperative_rounds": sum(row.record.number > 1 for row in executed),
               "report_input_sources": None, "false_positive_sources": None,
               "report_source_recall": None, "retrieval_receipt": None}
    if guidance_policy is not None:
        # Distinguish proposed goals from actual executed lexical strategies.
        # No legacy applied-mode label is inferred from a prompt advisory.
        _require(len(proposal_trace) == calls["planner"]
                 and len(executed) - 1 <= len(proposal_trace),
                 "invalid_worker_benchmark_coverage")
        decisions = []
        for i, (goal, proposal) in enumerate(proposal_trace):
            completed = i + 1 < len(executed)
            if completed:
                row = executed[i + 1]
                _require(proposal["action"] == "search"
                         and row.core == tuple(proposal["replacement_core_terms"])
                         and row.optional == tuple(proposal["optional_terms"])
                         and tuple(tuple(sorted(g)) for g in row.groups) ==
                             tuple(tuple(sorted(g)) for g in proposal["replacement_term_groups"]),
                         "invalid_worker_benchmark_coverage")
            decisions.append({"goal": goal, "action": proposal["action"],
                              "completed": completed,
                              "lexical_digest": hashlib.sha256(json.dumps(
                                  {key: proposal[key] for key in (
                                      "replacement_core_terms", "optional_terms", "replacement_term_groups")
                                   if key in proposal}, ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":")).encode("utf-8")).hexdigest()
                                  if proposal["action"] == "search" else None})
        outcome["guidance_observation"] = {"policy": guidance_policy, "decisions": decisions}
    if prepare:
        outcome["preparation"] = preparation_observation
    if admission is not None:
        outcome["question_digest"] = hashlib.sha256(persisted.prompt.encode("utf-8")).hexdigest()
        outcome["natural_admission"] = {
            "compiled_from_original_question": True, "persisted_intent_readback": True,
            "worker_policy_recheck": True, "unsupported_prompt_rejected": True,
            "date_precision": scope.event_date.precision, "topic_count": len(scope.original_core_terms),
            "aspect_count": len(intent.target_aspects), "controlled_principal": http_headers is None}
    if facet_observation is not None:
        outcome["facet_truth_observation"] = facet_observation
    if http_app is not None:
        outcome["http_admission"] = _http_readback(http_app, persisted, reports, http_headers)
    if persisted.status != "completed":
        # Safe lack of sufficient evidence is a valid experimental outcome;
        # unexpected failures are not quietly counted as negative quality.
        _require(persisted.status == "failed" and checkpoint["termination"] in _SAFE_STOPS
                 and checkpoint["completed_rounds"] > 0 and not files
                 and not exports and calls["report"] == 0, "invalid_worker_benchmark_execution")
        return outcome
    _require(checkpoint["termination"] == "SUFFICIENT" and len(files) == len(exports) == 1
             and calls["report"] == 1 and files[0].name == persisted.docx_basename,
             "invalid_worker_benchmark_delivery")
    output = exports[0]
    used = set()
    mapping = output["refno_uuid_map"]
    for ref in refs:
        identity = mapping.get(ref)
        _require(identity in case.relevant, "invalid_worker_benchmark_truth")
        used.add(identity)
    citations = {c["uuid"] for c in output["citations"]}
    _require(bool(used) and used <= citations <= case.relevant,
             "invalid_worker_benchmark_truth")
    usage = safe_evidence_usage(output["evidence_usage"])
    receipt = usage.get("retrieval_execution")
    _require(bool(receipt) and receipt["mode"] == ("batch" if advanced else "scalar")
             and len(receipt["rounds"]) == checkpoint["completed_rounds"]
             and sum(row["es_sdk_attempts"] for row in receipt["rounds"]) == sum(counts.values())
             and sum(row["planner_callbacks"] for row in receipt["rounds"]) == calls["planner"]
             and sum(row["batch_callbacks" if advanced else "scalar_callbacks"]
                     for row in receipt["rounds"]) == calls["batch" if advanced else "scalar"],
             "invalid_worker_benchmark_receipt")
    if prepare:
        _require(receipt["stages"]["preparation_status"] == "completed"
                 and receipt["stages"]["preparation_claims"] == len(preparation_calls),
                 "invalid_worker_preparation_boundary")
    doc = Document(files[0])
    rendered = "\n".join(p.text for p in doc.paragraphs) + "\n" + "\n".join(
        cell.text for table in doc.tables for row in table.rows for cell in row.cells)
    _require("智慧檢索資源觀測" in rendered and "受控合成驗收" in rendered
             and all(identity in rendered for identity in citations),
             "invalid_worker_benchmark_delivery")
    outcome.update(report_delivered=True, report_input_sources=len(used),
        false_positive_sources=len(used - case.relevant), report_source_recall=len(used)/len(case.relevant),
        retrieval_receipt=receipt)
    return outcome


def _verify_stress(rows, min_support):
    """Require actual multi-round execution and distinguish safe stops.

    Do not assert that C wins, or require B to fail a solvable case.
    """
    if min_support != 4:
        return
    _require(any(row["C"]["completed_cooperative_rounds"] > 0
                 and row["C"]["callbacks"]["planner"] > 0 for row in rows)
             and any(row["B"]["completed_rounds"] > 1
                     and row["B"]["callbacks"]["planner"] > 0 for row in rows),
             "worker_benchmark_multiround_not_observed")
    for row in rows:
        for arm in ("B", "C"):
            outcome = row[arm]
            if row["scenario"] == "sparse_truth":
                _require(not outcome["report_delivered"]
                         and outcome["terminal_reason"] in _SAFE_STOPS
                         and outcome["coverage"]["missing_targets"] > 0,
                         "invalid_worker_benchmark_sparse_stop")
            elif row["scenario"] == "already_sufficient":
                _require(outcome["report_delivered"] and outcome["completed_rounds"] == 1
                         and outcome["callbacks"]["planner"] == 0,
                         "invalid_worker_benchmark_sufficient_stop")


def run_controlled_worker_pair(client, index, docs, cases, corpus_digest, *, min_support=2):
    _require(type(min_support) is int and min_support in (2, 4),
             "invalid_worker_benchmark_threshold")
    info = client.info().body
    _require(info["cluster_name"] == CLUSTER and info["version"]["number"] == SERVER_VERSION
             and index.startswith("sraf-benchmark-"), "invalid_controlled_benchmark_scope")
    _require(client.indices.get_settings(index=index).body[index]["settings"]["index"]["blocks"]["write"]
             == "true", "benchmark_index_not_readonly")
    old = {key: os.environ.get(key) for key in _POLICY}
    os.environ.update(_POLICY)
    try:
        rows = []
        with TemporaryDirectory(prefix="sraf-worker-benchmark-") as tmp:
            for case in cases:
                row = {"case": case.ordinal, "scenario": case.scenario,
                       "truth_documents": len(case.relevant)}
                # Alternate execution order to reduce systematic warm-up bias.
                for advanced in ((False, True) if case.ordinal % 2 else (True, False)):
                    name = "C" if advanced else "B"
                    row[name] = _run_arm(client, index, docs, case, advanced,
                                         Path(tmp) / f"{case.ordinal}-{name}", min_support=min_support)
                rows.append(row)
        _verify_stress(rows, min_support)
        return {"scope": "actual_es_actual_worker_committed_word_controlled_callbacks",
                "coverage_profile": "default" if min_support == 2 else "four_source_stress",
                "min_evidence_per_target": min_support, "min_sources_per_target": min_support,
                "actual_multiround_observed": {arm: any(row[arm]["completed_rounds"] > 1 for row in rows)
                                               for arm in ("B", "C")},
                "corpus_digest": corpus_digest, "llm_executed": False,
                "A": {"status": "not_executed", "reason": "ordinary_path_requires_separate_binding"},
                "B": "basic_nround_scalar", "C": "compatible_adaptive_batch_worker",
                "excluded_from_C": ["original_preparation_model_calls", "pressure_query_and_candidate_expansion",
                                    "provider_context_discovery", "real_model_quality"],
                "cases": rows, "full_abc_comparable": False,
                "same_write_blocked_synthetic_index": True}
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _verify_natural_stress(scenario, outcome):
    """Require observed adaptive execution, not merely a proposed strategy."""
    if scenario == "independent_concepts":
        _require(outcome["completed_rounds"] > 1
                 and outcome["completed_cooperative_rounds"] > 0
                 and outcome["callbacks"]["planner"] > 0,
                 "worker_benchmark_multiround_not_observed")
    elif scenario == "sparse_truth":
        _require(not outcome["report_delivered"]
                 and outcome["terminal_reason"] in _SAFE_STOPS
                 and outcome["coverage"]["missing_targets"] > 0,
                 "invalid_worker_benchmark_sparse_stop")
    else:
        raise ValueError("invalid_worker_natural_admission")


def _natural_question_case(case, *, multi_aspect=False):
    year, month, day = (int(part) for part in case.date.split("-"))
    return replace(case, question=f"請分析{year}年{month}月{day}日，"
                   f"{case.entity}{''.join(case.core_terms)}的"
                   f"{'、'.join(_MULTI_ASPECTS) if multi_aspect else '主要事件'}。")


def run_controlled_prepared_worker(client, index, docs, cases, corpus_digest, *, natural_admission=False,
                                   scenario="already_sufficient", multi_aspect=False, advanced=True, http_admission=False):
    _require(not http_admission or (natural_admission and advanced and not multi_aspect),
             "invalid_worker_natural_admission")
    """Separate one-case preparation wiring probe; not a matched A/B/C cohort."""
    _require(scenario == "already_sufficient" or (natural_admission and scenario in
             ("independent_concepts", "sparse_truth")), "invalid_worker_natural_admission")
    _require(advanced or (natural_admission and not multi_aspect), "invalid_worker_natural_admission")
    _require(not multi_aspect or (natural_admission and scenario == "independent_concepts"),
             "invalid_worker_natural_admission")
    from tools.sraf_benchmark_ordinary_worker import _loopback_only
    matches = [case for case in cases if case.scenario == scenario]
    _require(len(matches) == 1, "invalid_worker_preparation_boundary")
    case = matches[0]
    # Retain the original corpus and case truth; the input variant is disclosed.
    natural = replace(case, question=f"請整理{case.date} {case.entity}的"
                      f"{''.join(case.core_terms)}情形，並附上可核對的來源。")
    if natural_admission:
        natural = _natural_question_case(case, multi_aspect=multi_aspect)
    old = {key: os.environ.get(key) for key in _POLICY}
    os.environ.update(_POLICY)
    violations = []
    try:
        with _loopback_only(violations):
            info = client.info().body
            _require(info["cluster_name"] == CLUSTER and info["version"]["number"] == SERVER_VERSION
                     and index.startswith("sraf-benchmark-"), "invalid_controlled_benchmark_scope")
            _require(client.indices.get_settings(index=index).body[index]["settings"]["index"]["blocks"]["write"]
                     == "true", "benchmark_index_not_readonly")
            with TemporaryDirectory(prefix="sraf-prepared-worker-") as tmp:
                if http_admission:
                    with _isolated_signed_identity(Path(tmp), index) as (admission, headers):
                        outcome = _run_arm(client, index, docs, natural, True, Path(tmp) / "C",
                                           min_support=4, prepare=True, admission=admission,
                                           http_headers=headers)
                elif natural_admission:
                    from api.security.models import AuthPrincipal
                    from api.security.scopes import REGISTERED_SCOPES
                    import api.services.auth_store as auth_store_module
                    from api.services.sraf_deep_scope_policy import DeepOwnerGrant, DeepScopePolicy
                    # The server's authentication boundary is controlled; no
                    # actual credential, account mutation, or production store.
                    name = "isolated-benchmark"
                    stamp = "2000-01-01T00:00:00+00:00"
                    account = {"status": "active", "created_at": stamp, "role": "superuser"}
                    auth = SimpleNamespace(
                        get_user=lambda owner: dict(account) if owner == name else None,
                        is_token_denied=lambda credential: credential != "synthetic-boundary")
                    principal = AuthPrincipal("user", name, "superuser", REGISTERED_SCOPES,
                                              "synthetic-boundary", stamp)
                    policy = DeepScopePolicy((DeepOwnerGrant(name, stamp, (index,)),), 1)
                    with patch.object(auth_store_module, "AUTH_STORE", auth):
                        outcome = _run_arm(client, index, docs, natural, advanced, Path(tmp) / ("C" if advanced else "B"),
                                           min_support=4, prepare=advanced, admission=(policy, principal),
                                           multi_aspect=multi_aspect)
                else:
                    outcome = _run_arm(client, index, docs, natural, True, Path(tmp) / "C",
                                       min_support=4, prepare=True)
        _require(not violations, "invalid_worker_preparation_boundary")
        if not advanced:
            _require("preparation" not in outcome and outcome["callbacks"]["batch"] == 0,
                     "invalid_worker_natural_admission")
            return {"B": outcome, "case": case.ordinal, "scenario": scenario,
                    "corpus_digest": corpus_digest, "scope": "actual_natural_admission_basic_worker"}
        if scenario == "already_sufficient":
            _require(outcome["report_delivered"] and outcome["completed_rounds"] == 1
                     and outcome["callbacks"]["planner"] == 0,
                     "invalid_worker_preparation_boundary")
        else:
            _verify_natural_stress(scenario, outcome)
        if multi_aspect:
            _require(outcome["report_delivered"] and outcome["coverage"]["missing_targets"] == 0
                     and all(row["supported_sources"] >= 4 and row["false_positive_sources"] == 0
                             for row in outcome["facet_truth_observation"]),
                     "invalid_worker_benchmark_delivery")
        return {"scope": ("actual_natural_scope_admission_worker_probe_not_matched_abc"
                          if natural_admission else "actual_worker_controlled_preparation_probe_not_matched_abc"),
                "corpus_digest": corpus_digest, "case": case.ordinal, "scenario": scenario,
                "question_variant": "bounded_natural_scope_grammar" if natural_admission else "natural_language_explicit_date",
                "scope_intent_prebound": not natural_admission, "llm_executed": False,
                **({"multi_aspect": True} if multi_aspect else {}),
                **({"http_admission": True} if http_admission else {}),
                "full_abc_comparable": False, "C": outcome}
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _verify_natural_matched_questions(ordinary, pair, natural_cases):
    """Exact persisted prompt identity, case order and shared fixture binding."""
    reason = "invalid_worker_natural_admission"
    _require([row["case"] for row in ordinary["cases"]] ==
             [row["case"] for row in pair["cases"]] ==
             [case.ordinal for case in natural_cases], reason)
    _require(ordinary["corpus_digest"] == pair["corpus_digest"], reason)
    for a, bc, case in zip(ordinary["cases"], pair["cases"], natural_cases):
        expected = hashlib.sha256(case.question.encode("utf-8")).hexdigest()
        _require(a["A"]["question_digest"] == bc["B"]["question_digest"] ==
                 bc["C"]["question_digest"] == expected, reason)
        _require(bc["truth_documents"] == len(case.relevant)
                 and bc["B"]["natural_admission"]["compiled_from_original_question"] is True
                 and bc["C"]["natural_admission"]["compiled_from_original_question"] is True
                 and "preparation" not in bc["B"]
                 and bc["C"]["preparation"]["executed_first_round_adopted"] is True, reason)


def run_controlled_natural_matched(client, index, docs, cases, corpus_digest):
    """Matched natural prompt, actual A/B/C Workers; policies remain distinct."""
    from tools.sraf_benchmark_ordinary_worker import run_controlled_ordinary_worker
    from tools.sraf_retrieval_benchmark import matched_worker_receipt
    _require(tuple(case.scenario for case in cases) ==
             ("independent_concepts", "already_sufficient", "sparse_truth"),
             "invalid_worker_natural_admission")
    natural_cases = tuple(_natural_question_case(case) for case in cases)
    ordinary = run_controlled_ordinary_worker(client, index, docs, natural_cases, corpus_digest)
    rows = []
    for case in cases:
        row = {"case": case.ordinal, "scenario": case.scenario,
               "truth_documents": len(case.relevant)}
        for advanced in ((False, True) if case.ordinal % 2 else (True, False)):
            name = "C" if advanced else "B"
            observation = run_controlled_prepared_worker(
                client, index, docs, cases, corpus_digest, natural_admission=True,
                scenario=case.scenario, advanced=advanced)
            _require(observation["case"] == case.ordinal
                     and observation["corpus_digest"] == corpus_digest,
                     "invalid_worker_natural_admission")
            row[name] = observation[name]
        rows.append(row)
    pair = {"cases": rows, "corpus_digest": corpus_digest, "llm_executed": False,
            "same_write_blocked_synthetic_index": True,
            "coverage_profile": "natural_four_source_stress"}
    _verify_natural_matched_questions(ordinary, pair, natural_cases)
    receipt = matched_worker_receipt(ordinary, pair)
    return {"scope": "matched_natural_questions_actual_worker_controlled_callbacks",
            "same_original_questions": True, "full_abc_comparable": False,
            "ordinary": ordinary, "pair": pair, "receipt": receipt,
            "preparation_claims_separate_from_retrieval_callbacks": {
                "A": None, "B": 0, "C": sum(row["C"]["preparation"]["claims"] for row in rows)},
            "preparation_policy": {"A": ordinary["controlled_preparation"],
                                   "B": "literal_compiled_scope_no_pre_round_preparation",
                                   "C": "guarded_pre_round_preparation"},
            "excluded_from_C": ["pressure_query_and_candidate_expansion",
                                "provider_context_discovery", "real_model_quality"],
            "http_jwt_executed": False, "llm_executed": False}


def run_controlled_guidance_pair(client, index, docs, cases, corpus_digest):
    """Same C runtime/threshold/corpus; only controlled proposal policy varies.

    Both arms receive actual guidance, one ignores it. This is a synthetic
    strategy-wiring experiment, not a causal real-model or token-cost result.
    """
    from tools.sraf_benchmark_ordinary_worker import _loopback_only
    _require(tuple(case.scenario for case in cases) ==
             ("independent_concepts", "already_sufficient", "sparse_truth"),
             "invalid_worker_benchmark_coverage")
    old = {key: os.environ.get(key) for key in _POLICY}
    os.environ.update(_POLICY)
    violations = []
    rows = []
    try:
        with _loopback_only(violations):
            info = client.info().body
            _require(info["cluster_name"] == CLUSTER and info["version"]["number"] == SERVER_VERSION
                     and index.startswith("sraf-benchmark-"), "invalid_controlled_benchmark_scope")
            _require(client.indices.get_settings(index=index).body[index]["settings"]["index"]["blocks"]["write"]
                     == "true", "benchmark_index_not_readonly")
            with TemporaryDirectory(prefix="sraf-guidance-pair-") as tmp:
                for original in cases:
                    case = _natural_question_case(original)
                    row = {"case": case.ordinal, "scenario": case.scenario,
                           "truth_documents": len(case.relevant)}
                    order = ("fixed", "guided") if case.ordinal % 2 else ("guided", "fixed")
                    for arm in order:
                        root = Path(tmp) / f"{case.ordinal}-{arm}"
                        root.mkdir()
                        with _isolated_signed_identity(root, index) as (admission, headers):
                            result = _run_arm(client, index, docs, case, True, root / "job",
                                              min_support=4, prepare=True, admission=admission,
                                              http_headers=headers, guidance_policy=arm)
                        _require(result["coverage"]["false_positive_sources"] == 0,
                                 "invalid_worker_benchmark_truth")
                        if case.scenario == "already_sufficient":
                            _require(result["report_delivered"] and result["completed_rounds"] == 1
                                     and not result["guidance_observation"]["decisions"],
                                     "invalid_worker_benchmark_sufficient_stop")
                        else:
                            _verify_natural_stress(case.scenario, result)
                        row[arm] = result
                    _require(row["fixed"]["question_digest"] == row["guided"]["question_digest"],
                             "invalid_worker_benchmark_coverage")
                    fixed = row["fixed"]["guidance_observation"]["decisions"]
                    guided = row["guided"]["guidance_observation"]["decisions"]
                    row["distinct_completed_lexical_strategy"] = any(
                        a["completed"] and b["completed"] and a["lexical_digest"] != b["lexical_digest"]
                        for a, b in zip(fixed, guided))
                    rows.append(row)
        _require(not violations, "invalid_worker_benchmark_scope")
        # Require the actual experiment to exercise a different executed
        # strategy, not merely receive an advisory or duplicate the baseline.
        _require(any(row["distinct_completed_lexical_strategy"] for row in rows),
                 "invalid_worker_benchmark_coverage")
        return {"scope": "matched_actual_es_worker_controlled_guidance_policy",
                "corpus_digest": corpus_digest, "llm_executed": False,
                "min_sources_per_target": 4, "min_evidence_per_target": 4,
                "same_write_blocked_synthetic_index": True,
                "cases": rows}
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
