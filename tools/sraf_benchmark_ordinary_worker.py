"""Actual ordinary Worker baseline on the disposable ES benchmark only.

Controlled query-side model responses, no relevance labels in model decisions.
Ordinary readiness is not the deep four-source rule. A warning DOCX is not a
synthesized report. Never substitute a deep task or call a real provider.
"""
from __future__ import annotations

from collections import defaultdict, OrderedDict
from contextlib import ExitStack, contextmanager
import hashlib
import json
import socket
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic_ns
from unittest.mock import patch

from tools.sraf_retrieval_benchmark import CLUSTER, SERVER_VERSION, _complete, _require


@contextmanager
def _loopback_only(violations):
    """Process-local benchmark guard; not a production egress sandbox."""
    connect, connect_ex, resolve = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def validate(address):
        if type(address) is not tuple or address[:2] != ("127.0.0.1", 19200):
            violations.append("unexpected_network")
            raise ValueError("ordinary_benchmark_network_denied")

    def checked_connect(sock, address):
        validate(address)
        return connect(sock, address)

    def checked_connect_ex(sock, address):
        validate(address)
        return connect_ex(sock, address)

    def checked_resolve(host, port, *args, **kwargs):
        validate((host, port))
        return resolve(host, port, *args, **kwargs)

    with patch.object(socket.socket, "connect", checked_connect), \
            patch.object(socket.socket, "connect_ex", checked_connect_ex), \
            patch.object(socket, "getaddrinfo", checked_resolve):
        yield


class _OrdinaryES:
    """Forward real indexed searches without allowing arbitrary SDK methods."""
    def __init__(self, client, index, known, counts, seen, violations):
        self.client, self.index, self.known = client, index, known
        self.counts, self.seen, self.violations = counts, seen, violations

    def search(self, **kwargs):
        body = kwargs.get("body")
        if kwargs.get("index") != self.index or type(body) is not dict or "pit" in body:
            self.violations.append("scope")
            raise ValueError("ordinary_benchmark_scope_denied")
        self.counts["search"] += 1
        try:
            response = self.client.search(**kwargs)
            _complete(response.body)
            for hit in response.body["hits"]["hits"]:
                _require(hit["_index"] == self.index and hit["_id"] in self.known
                         and hit["_source"]["uuid"] == hit["_id"],
                         "ordinary_benchmark_source_denied")
                self.seen.add(hit["_id"])
        except Exception:
            self.violations.append("search_failure")
            raise
        return response


def _ordinary_code(entity, core, date, index):
    """Same initial query vocabulary as B/C; no truth IDs, expansion or oracle."""
    query = "核心關鍵詞組如下：" + "、".join((entity, *core))
    return (
        "evidence = es_search_news(query=" + repr(query)
        + ", date_from=" + repr(date) + ", date_to=" + repr(date)
        + ", index_hint=" + repr(index)
        + ", must_selected=False, must_high_value=False)"
    )


def _run_case(client, index, docs, case, root):
    from docx import Document
    from smolagents import ChatMessage, Model
    from agent import agent as ordinary_agent, report_agent, routing
    from agent.data_agent import builder
    from agent.es import es_client, query_terms
    from agent.refiners import query_refiner
    from api.services import report_job_worker, sessions, memory
    from api.services.export_word_service import ExportWordService
    from api.services.report_job_store import ReportJobStore
    import telemetry

    root.mkdir()
    store = ReportJobStore(root / "jobs.db")
    store.initialize()
    job, _ = store.create(job_id="ordinary-" + str(case.ordinal), prompt=case.question,
        filename="ordinary.docx", session_id="ordinary-benchmark-" + str(case.ordinal),
        model="controlled-ordinary:synthetic", options={}, metadata={},
        idempotency_key="case", request_hash="controlled-ordinary-" + str(case.ordinal))
    calls = dict(router=0, data_agent=0, synonyms=0, report=0)
    counts = {"search": 0}
    seen, refs, violations, exports = set(), [], [], []
    known = {d["uuid"] for d in docs}
    guarded = _OrdinaryES(client, index, known, counts, seen, violations)
    # Capture only query-side vocabulary for the controlled CodeAgent model.
    code = _ordinary_code(case.entity, tuple(case.core_terms), case.date, index)

    def deny(*args, **kwargs):
        violations.append("unexpected_model_or_es")
        raise ValueError("ordinary_benchmark_boundary_denied")

    class ControlledModel(Model):
        def generate(self, messages, **kwargs):
            calls["data_agent"] += 1
            if calls["data_agent"] == 1:
                return ChatMessage(role="assistant", content="\x60\x60\x60py\n" + code + "\n\x60\x60\x60")
            if calls["data_agent"] == 2:
                return ChatMessage(role="assistant", content="\x60\x60\x60py\nfinal_answer(evidence)\n\x60\x60\x60")
            return deny()

    def router(prompt, **kwargs):
        if kwargs.get("stage") != "router":
            return deny()
        calls["router"] += 1
        return json.dumps({"mode": "SRA_REPORT", "topic": "none", "reason": "controlled report task"})

    def synonyms(prompt, **kwargs):
        if "同義詞擴充器" not in kwargs.get("system_prompt", ""):
            return deny()
        calls["synonyms"] += 1
        return "{}"

    def report(prompt, **kwargs):
        if kwargs.get("stage") != "report":
            return deny()
        calls["report"] += 1
        rows = json.loads(prompt)["ev"]
        refs[:] = [r["ref_no"] for r in rows]
        _require(bool(refs) and all(type(n) is int and n > 0 for n in refs),
                 "ordinary_benchmark_report_projection")
        return "受控合成驗收；僅確認證據交付：" + "、".join("來源" + str(n) for n in refs) + "。"

    original_export = ExportWordService.build_docx_bytes

    def observe(self, output, filename="agent_output.docx"):
        exports.append(output)
        return original_export(self, output, filename=filename)

    # Freeze optional ordinary features separately from B/C. No production
    # configuration or state is changed; restore all bindings on exit.
    policy = {"SRAF_ARC_MODE": "off", "SRAF_TOPIC_MATCH_ADAPTIVE": "off",
              "SRAF_EVIDENCE_RESCUE": "0", "REPORT_EV_FIELD_SELECTOR_MODE": "rules",
              "SRAF_REPORT_EVIDENCE_REVIEW": "off", "SRAF_REPORT_DIVERSE_EVIDENCE": "0",
              "REPORT_MAX_EVIDENCE_SNIPS": "120", "TOPIC_LLM_URL": "controlled-only",
              "ES_INDEX": index}
    start = monotonic_ns()
    with ExitStack() as stack:
        stack.enter_context(patch.dict("os.environ", policy))
        stack.enter_context(patch.dict(ordinary_agent.INDEX_CONFIG, {"topic_index_map": {}, "default_index": index}))
        for obj, name, value in (
            (es_client, "_ES", guarded), (es_client, "_USING_MOCK_ES", False),
            (es_client, "_build_es", deny), (es_client, "_INDEX_CACHE_READY", True),
            (es_client, "ES_INDEX_DEFAULT", index), (es_client, "ALL_INDEXES", [index]),
            (ordinary_agent, "SESSION_STORE_ENABLED", False),
            (ordinary_agent, "call_llm", deny), (routing, "call_llm", router),
            (query_refiner, "REFINER_REPORT_ENABLED", False), (query_refiner, "call_llm", deny),
            (query_terms, "call_llm", synonyms), (builder, "build_model", ControlledModel),
            (report_agent, "call_llm", report),
            (sessions, "_persist_loaded", True), (sessions, "_sessions", {}),
            (sessions, "_last_structured", {}), (sessions, "_structured_history", defaultdict(OrderedDict)),
            (memory, "_mem_loaded", True), (memory, "_memory", {}),
            (telemetry, "ENABLE_TELEMETRY", False),
            (ExportWordService, "build_docx_bytes", observe),
        ):
            stack.enter_context(patch.object(obj, name, value))
        report_job_worker.ReportJobWorker(store, root / "reports").execute(store.claim_next())
    elapsed = (monotonic_ns() - start) // 1000000
    persisted = store.get(job.job_id)
    files = list((root / "reports").glob("*.docx"))
    _require(not violations and persisted.status == "completed" and persisted.prompt == case.question
             and len(files) == len(exports) == 1 and files[0].name == persisted.docx_basename
             and counts["search"] > 0 and calls["router"] == 1 and calls["data_agent"] == 2,
             "ordinary_benchmark_execution")
    output = exports[0]
    _require(output.get("mode") == "SRA_REPORT" and output.get("data_agent")
             and not any(r.get("stage") == "分析管線" and r.get("status") == "error"
                         for r in output.get("llm_execution", [])),
             "ordinary_benchmark_execution")
    mapping = output.get("refno_uuid_map") or {}
    used = {mapping.get(n) for n in refs}
    citations = {row.get("uuid") for row in output.get("citations", [])}
    _require(used <= citations <= seen <= known, "ordinary_benchmark_truth_binding")
    usage = output.get("evidence_usage") or {}
    synthesized = calls["report"] == 1
    _require((synthesized and bool(used)) or
             (calls["report"] == 0 and not used and
              (usage.get("llm_skipped_no_evidence") or usage.get("llm_skipped_incomplete"))),
             "ordinary_benchmark_delivery")
    doc = Document(files[0])
    rendered = "\n".join(p.text for p in doc.paragraphs) + "\n" + "\n".join(
        cell.text for table in doc.tables for row in table.rows for cell in row.cells)
    _require((not synthesized or "受控合成驗收" in rendered)
             and all(identity in rendered for identity in citations),
             "ordinary_benchmark_delivery")
    return {"job_status": persisted.status, "word_published": True,
            "question_digest": hashlib.sha256(persisted.prompt.encode("utf-8")).hexdigest(),
            "report_delivered": synthesized, "callbacks": calls, "es_sdk_attempts": counts["search"],
            "elapsed_ms": elapsed, "raw_search_sources": len(seen),
            "raw_relevant_sources": len(seen & case.relevant),
            "report_input_sources": len(used) if synthesized else None,
            "relevant_report_input_sources": len(used & case.relevant) if synthesized else None,
            "false_positive_sources": len(used - case.relevant) if synthesized else None,
            "wrong_date_report_sources": len(used & case.wrong_date) if synthesized else None,
            "report_source_recall": len(used & case.relevant)/len(case.relevant) if synthesized else None,
            "semantic_source_recall": None, "completed_rounds": None,
            "readiness_policy": "ordinary_existing_policy_not_deep_minima"}


def run_controlled_ordinary_worker(client, index, docs, cases, corpus_digest):
    violations = []
    with _loopback_only(violations):
        info = client.info().body
        _require(info["cluster_name"] == CLUSTER and info["version"]["number"] == SERVER_VERSION
                 and index.startswith("sraf-benchmark-"), "invalid_controlled_benchmark_scope")
        _require(client.indices.get_settings(index=index).body[index]["settings"]["index"]["blocks"]["write"]
                 == "true", "benchmark_index_not_readonly")
        with TemporaryDirectory(prefix="sraf-ordinary-benchmark-") as tmp:
            rows = [{"case": case.ordinal, "A": _run_case(client, index, docs, case,
                    Path(tmp) / str(case.ordinal))} for case in cases]
        _require(not violations, "ordinary_benchmark_network_denied")
    return {"scope": "actual_ordinary_worker_controlled_models_real_es_committed_word",
            "corpus_digest": corpus_digest, "llm_executed": False,
            "controlled_preparation": "fixed_initial_core_empty_model_synonyms_refiner_off",
            "full_abc_comparable": False, "cases": rows}
