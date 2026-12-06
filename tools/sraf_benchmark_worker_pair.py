"""Controlled B/C comparison through real ES, actual Worker and committed DOCX.

Only the disposable synthetic benchmark calls this module. A (ordinary
ReportAgent) is deliberately NOT simulated by a one-round deep job. No real
LLM, no provider tokens, no factual report-quality or causal superiority claim.
"""
from __future__ import annotations

import json
import os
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


def _run_arm(client, index, docs, case, advanced, root):
    # Imports only in the isolated experiment. The real Worker, store, report
    # generator and exporter remain in use. No default provider is injected.
    from docx import Document
    from agent import report_agent
    from agent.adaptive_retrieval.contracts import QueryConstraints, DateWindow
    from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
    from api.services import report_job_worker
    from api.services.export_word_service import ExportWordService
    from api.services.report_job_store import ReportJobStore
    from api.services.sraf_adaptive_job_runtime import (
        AdaptiveJobIntent, AdaptiveJobRuntime, create_adaptive_job)
    from api.core.presenters.evidence_usage import safe_evidence_usage

    scope = QueryConstraints(question=case.question,
        event_date=DateWindow(case.date, case.date, "day", "explicit_user", case.date),
        analysis_date=DateWindow(), allowed_indexes=(index,),
        required_entities=(case.entity,), original_core_terms=case.core_terms)
    facet = " ".join(case.core_terms)
    intent = AdaptiveJobIntent(scope, ((case.entity,), *((term,) for term in case.core_terms)),
                               (case.entity, *case.core_terms), (facet,))
    root.mkdir()
    store = ReportJobStore(root / "jobs.db")
    store.initialize()
    job, _ = create_adaptive_job(store, intent=intent, owner_id="isolated-benchmark",
                                 idempotency_key="case", max_active_jobs=1)
    oracle = truth_assessor(case, docs, facet)
    propose = proposal_callback(case, cooperative=advanced)
    counts = {"pit_open": 0, "search": 0, "pit_close": 0}
    calls = {"planner": 0, "scalar": 0, "batch": 0, "report": 0}
    violations, exports, refs = [], [], []
    counted = _CountedES(client, index, {d["uuid"] for d in docs},
                         case.wrong_date, counts, violations)
    authorized = {}

    def planner(prompt, *, system_prompt, timeout):
        calls["planner"] += 1
        return propose(prompt, system_prompt=system_prompt)

    def scalar(target, evidence, *, timeout):
        if advanced:
            violations.append("scalar_fallback")
            raise ValueError("unexpected_worker_benchmark_callback")
        calls["scalar"] += 1
        return oracle(target, evidence)

    def owner(live, name):
        return live.owner_id == "isolated-benchmark" and live.job_id == job.job_id and name == index

    def branches(live, constraints, names):
        return owner(live, index) and constraints == scope and names == ("CANONICAL_MAIN",)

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

    runtime = AdaptiveJobRuntime(lambda: counted, planner, scalar, owner, branches, report,
        report_model_id="controlled-report:synthetic",
        _cooperative_lexical_enabled=advanced,
        _arc_deep_hint_enabled=advanced, _arc_deep_feedback_enabled=advanced,
        _arc_deep_semantic_reuse_enabled=advanced, _arc_deep_semantic_rank_enabled=advanced,
        _arc_deep_evidence_relax_enabled=advanced, _arc_deep_report_tighten_enabled=advanced,
        _arc_deep_batch_decision_enabled=advanced,
        _semantic_batch_limits=(SemanticBatchLimits(120, 65536, 4096, adaptive_output=True,
                                                   max_recovery_calls=2) if advanced else None),
        _semantic_batch_call=batch_call if advanced else None,
        _check_semantic_batch_egress=authorize if advanced else None,
        _semantic_batch_request_limit=32 if advanced else 0)
    reports = root / "reports"
    start = monotonic_ns()
    with patch.object(report_job_worker, "execute_agent_turn", forbid), \
            patch.object(report_agent, "call_llm", forbid), \
            patch.object(ExportWordService, "build_docx_bytes", observe_export):
        ReportJobWorker = report_job_worker.ReportJobWorker
        ReportJobWorker(store, reports, adaptive_runtime=runtime).execute(store.claim_next())
    elapsed = (monotonic_ns() - start) // 1000000
    persisted = store.get(job.job_id)
    checkpoint = NroundCheckpointStore(store.db_path).get_public(job.job_id)
    _require(not violations and persisted.options == job.options and checkpoint is not None,
             "invalid_worker_benchmark_execution")
    files = list(reports.glob("*.docx"))
    outcome = {"job_status": persisted.status, "terminal_reason": checkpoint["termination"],
               "completed_rounds": checkpoint["completed_rounds"], "es_sdk_attempts": sum(counts.values()),
               "callbacks": calls, "elapsed_ms": elapsed, "report_delivered": False,
               "report_input_sources": None, "false_positive_sources": None,
               "report_source_recall": None, "retrieval_receipt": None}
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


def run_controlled_worker_pair(client, index, docs, cases, corpus_digest):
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
                                         Path(tmp) / f"{case.ordinal}-{name}")
                rows.append(row)
        return {"scope": "actual_es_actual_worker_committed_word_controlled_callbacks",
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
