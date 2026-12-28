"""Synthetic model/ES inputs for the explicitly composed deep evidence mode."""
import json
from copy import deepcopy
from io import BytesIO
from time import perf_counter

from docx import Document
import pytest

from agent import report_agent
from agent.utils.report_evidence_selection import DeepReportCapacityError
from api.services.export_word_service import ExportWordService
from api.services.sraf_nround_local_models import DeepModelError, LocalDeepModels
from tests.test_sraf_report_evidence_trace import _stub_report
from tests.test_sraf_report_writing import _events
from test_sraf_nround_local_models import batch_response, wire


def synthesize(rows, model=None, *, frozen=False, callback=None):
    arguments = {"_a9_frozen_replay": True} if frozen else {"nround_progress": {"fixture": True}}
    if model is not None:
        arguments.update(_nround_prompt_bytes=model.report_prompt_bytes, nround_report_model_id=model.report_model)
        callback = model.report_with_capacity
    question = "分析演練及時間脈絡"
    return report_agent._generate_report_from_payload(
        {"question": question, "evidence_snippets": deepcopy(rows),
         "time_range": {"date_from": "2026-01-01", "date_to": "2026-12-31"}},
        question, question, {}, perf_counter(), report_call=callback, **arguments,
    )


@pytest.fixture
def configured(monkeypatch):
    for key, value in {
        "REPORT_MAX_EVIDENCE_SNIPS": "500",
        "REPORT_MAX_EVIDENCE_SNIPS_FRONTEND": "300",
        "REPORT_EV_NOTE_CHAR_LIMIT": "1000",
        "REPORT_EV_TITLE_CHAR_LIMIT": "200",
        "REPORT_EV_NOTE_TOTAL_BUDGET": "120000",
        "SRAF_REPORT_EVIDENCE_REVIEW": "off",
    }.items():
        monkeypatch.setenv(key, value)


@pytest.mark.parametrize("limit", [120, 300, 500])
def test_deep_and_ordinary_match_under_sufficient_synthetic_capacity(monkeypatch, configured, limit, caplog):
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", str(limit))
    rows = _events()[:limit]
    pack = report_agent.pack_ev_for_llm
    report, ordinary_calls = _stub_report(monkeypatch, deepcopy(rows))
    ordinary = report.ask_with_report("分析演練及時間脈絡")
    monkeypatch.setattr(report_agent, "pack_ev_for_llm", pack)
    m = LocalDeepModels("http://127.0.0.1:11434", "plan", "semantic", "report", 262144)
    calls = wire(monkeypatch, batch_response(
        "| 主題 | 證據 |\n|---|---|\n| 演練 | 來源1 |", model="report"))
    deep = synthesize(rows, m)
    request = calls[0][1]["json"]
    system, raw = [message["content"] for message in request["messages"]]
    assert len(raw.encode()) <= m.report_prompt_bytes(system)
    ev = json.loads(raw)["ev"]
    assert len(ev) == len(ordinary_calls[0]["ev"]) == limit
    assert deep["evidence_usage"]["llm_input"] == ordinary["evidence_usage"]["llm_input"] == limit
    assert set(deep["refno_uuid_map"]) == {row["ref_no"] for row in ev}
    assert len(deep["citations"]) == limit
    assert not deep.get("result_incomplete")
    assert '"prompt_tokens": 100' in caplog.text and '"output_tokens": 25' in caplog.text
    assert "演練" not in caplog.text and "fixture-" not in caplog.text
    if limit == 500:
        data, _ = ExportWordService().build_docx_bytes(deep)
        document = Document(BytesIO(data))
        assert any("來源1" in cell.text for table in document.tables for row in table.rows for cell in row.cells)
        assert "fixture-" in "\n".join(paragraph.text for paragraph in document.paragraphs)

    for frozen in (False, True):
        previous = synthesize(rows, frozen=frozen, callback=lambda *a, **kw: "來源1")
        assert previous["evidence_usage"]["llm_input"] == 120


def test_resource_budget_omits_only_rows_that_cannot_fit_and_keeps_citations(monkeypatch, configured):
    rows = _events()
    for row in rows[:400]:
        row["text"] *= 24
    # Repeating identical evidence cannot consume the configured count.
    rows = deepcopy(rows[:20]) + rows
    m = LocalDeepModels("http://127.0.0.1:11434", "plan", "semantic", "report", 32768)
    calls = wire(monkeypatch, batch_response("來源1", model="report"))
    output = synthesize(rows, m)
    system, prompt = [msg["content"] for msg in calls[0][1]["json"]["messages"]]
    sent = json.loads(prompt)["ev"]
    usage = output["evidence_usage"]
    assert usage["incoming"] == 520 and usage["picked"] == 500
    assert 0 < len(sent) == len(output["citations"]) < 500
    assert usage["deep_report_capacity"] == {"count_omitted": 0, "budget_omitted": 500 - len(sent)}
    assert output["result_incomplete"] and "證據未完整納入" in output["answer"]
    assert "輸入預算僅納入" in output["reasoning"] and "日期檢索" not in output["reasoning"]
    assert len(prompt.encode()) <= m.report_prompt_bytes(system)
    assert set(output["refno_uuid_map"]) == {row["ref_no"] for row in sent}
    assert len({citation["uuid"] for citation in output["citations"]}) == len(sent)


def test_no_evidence_fits_stops_before_provider(monkeypatch, configured):
    m = LocalDeepModels("http://127.0.0.1:11434", "plan", "semantic", "report", 16384)
    # A metadata-discovered smaller capacity can leave less than the mandatory reserve.
    monkeypatch.setattr(LocalDeepModels, "context_for", lambda *args: 8192)
    calls = wire(monkeypatch)
    with pytest.raises(DeepReportCapacityError):
        synthesize(_events(), m)
    assert not calls


@pytest.mark.parametrize("prompt_tokens,completion_tokens,reason", [
    (30000, 100, "stop"), (100, 8193, "stop"), (100, None, "stop"), (100, 100, "length"),
])
def test_candidate_rejects_invalid_counters_and_truncated_output(
    monkeypatch, configured, prompt_tokens, completion_tokens, reason,
):
    m = LocalDeepModels("http://127.0.0.1:11434", "plan", "semantic", "report", 32768)
    calls = wire(monkeypatch, batch_response(
        "不可匯出", model="report", prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens, reason=reason))
    with pytest.raises(DeepModelError):
        synthesize(_events()[:3], m)
    assert len(calls) == 1


@pytest.mark.parametrize("capacity_exhausted", [False, True])
def test_worker_keeps_first_round_and_appends_only_verified_second_round(
    tmp_path, monkeypatch, configured, capacity_exhausted,
):
    from api.services.report_job_worker import ReportJobWorker
    from api.services.sraf_adaptive_job_runtime import AdaptiveJobRuntime
    from test_sraf_adaptive_job_runtime import _queue, _submit
    from test_sraf_nround_es_pit_adapter import FakeES, _page
    from test_sraf_shared_evidence_budget import D0, _hit

    monkeypatch.setenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET", "1")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "300")
    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    store = _queue(tmp_path)
    job, _ = _submit(store)

    def hit(name, count, sort, *, different_date=0):
        row = _hit(count, name, inner=False, other_date_every=different_date)
        row["sort"] = [5, 100, sort]
        return row

    a = hit("fixture-first-doc", 145, "a")
    b = hit("fixture-next-doc", 4, "b", different_date=2)
    b["_source"]["multidim_event_json"][0]["evidence_snippets"][2]["text"] += "不相關標記"
    fake = FakeES(_page([a]), _page([a, b]))
    m = LocalDeepModels("http://127.0.0.1:11434", "plan", "semantic", "report", 262144)
    if capacity_exhausted:
        monkeypatch.setattr(LocalDeepModels, "context_for", lambda *args: 8192)
    calls = wire(monkeypatch, batch_response("請見來源1與來源146。", model="report"))
    runtime = AdaptiveJobRuntime(
        lambda: fake,
        lambda *args, **kwargs: json.dumps({
            "action": "search", "reason_code": "COVERAGE_GAP",
            "optional_terms": ["聯合國聲明"], "target_aspects": ["外交回應"],
        }, ensure_ascii=False),
        lambda target, evidence, **kwargs: "不相關標記" not in evidence.text,
        lambda j, index: j.owner_id == "owner" and index == "news_test",
        lambda j, scope, branches: j.prompt == scope.question and branches == ("CANONICAL_MAIN",),
        m.report_with_capacity, report_model_id=m.report_model, _report_prompt_bytes=m.report_prompt_bytes,
    )
    root = tmp_path / "reports"
    ReportJobWorker(store, root, adaptive_runtime=runtime).execute(store.claim_next())
    persisted = store.get(job.job_id)
    assert len(fake.searches) == 2
    if capacity_exhausted:
        assert persisted.status == "failed" and persisted.failure_category == "report_capacity"
        assert not calls and not list(root.glob("*.docx"))
        return

    assert persisted.status == "completed"
    assert len(calls) == 1
    prompt = json.loads(calls[0][1]["json"]["messages"][1]["content"])
    assert prompt["t"] == [D0, D0]
    assert len(prompt["ev"]) == 146
    assert sum("資訊第0筆" in row["note"] for row in prompt["ev"]) == 2
    assert all("不相關標記" not in row["note"] for row in prompt["ev"])
    paragraphs = "\n".join(p.text for p in Document(root / persisted.docx_basename).paragraphs)
    assert "來源146" in paragraphs and "報告 LLM 實際輸入" in paragraphs
