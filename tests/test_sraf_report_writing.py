"""Fixed Evidence, actual synthesis/Word code and an offline Ollama response."""
from copy import deepcopy
from io import BytesIO
import json

from docx import Document
import pytest
from starlette.requests import Request

from agent.llm_utils import ollama_client
from agent.report_preferences import ReportWritingOverrides, resolve_report_writing
from api.core.presenters.extractors import extract_presentation
from api.core.presenters.markdown_presenter import build_markdown
from api.services.export_word_service import ExportWordService
from tests.test_sraf_report_evidence_trace import _stub_report


def _events():
    topics = ["港務", "能源", "交通", "民生", "通訊"]
    return [
        {"uuid": f"fixture-{i}", "article_title": topics[i % 5],
         "date_iso": f"2026-{1 + i % 12:02d}-15", "subject": topics[i % 5],
         "text": f"{topics[i % 5]}演練紀錄 {i}。文件記載受控演練的分工、通報及觀察，僅供測試。"}
        for i in range(500)
    ]


@pytest.fixture
def fixture_call(monkeypatch):
    monkeypatch.delenv("REPORT_MAX_EVIDENCE_SNIPS", raising=False)
    monkeypatch.delenv("SRAF_REPORT_DIVERSE_EVIDENCE", raising=False)
    monkeypatch.delenv("SRAF_REPORT_EVIDENCE_REVIEW", raising=False)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:9")
    question = "請為主管寫港務與其他演練分析，先列時間脈絡，並以表格比較。"

    def run(rows, *, done_reason="stop", settings=None):
        report, _ = _stub_report(monkeypatch, deepcopy(rows))
        monkeypatch.setattr(report, "refine_question_for_data_agent",
                            lambda *a, **kw: "演練紀錄")
        monkeypatch.setattr(ollama_client, "_default_client", ollama_client.LLMClient(
            base_url="http://127.0.0.1:9", model="offline-model"))
        monkeypatch.setattr(report, "call_llm", ollama_client.call_llm)
        calls = []

        def transport(kind, url, *, json, timeout):
            calls.append(json)
            return {"done": True, "done_reason": done_reason, "prompt_eval_count": 2400,
                    "eval_count": 83, "message": {"content": (
                        "## 摘要\n本次比較演練紀錄。\n\n## 詳細分析\n"
                        "| 主題 | 內容 | 來源 |\n| --- | --- | --- |\n"
                        "| 港務 | 演練分工<br>註記 | 來源1 |\n"
                    )}}

        monkeypatch.setattr(ollama_client, "observed_ollama_json", transport)
        trace = {}
        result = report.ask_with_report(question, trace=trace, report_writing=settings)
        return result, calls, trace

    return question, run


def test_fixed_500_multitheme_separates_evidence_from_generation(fixture_call):
    question, run = fixture_call
    result, [call], trace = run(_events(), done_reason="length")
    system, user = call["messages"]
    prompt = json.loads(user["content"])
    assert prompt["q0"] == question and prompt["q"] == "演練紀錄"
    assert len(prompt["ev"]) == result["evidence_usage"]["llm_input"] == 120
    assert result["evidence_usage"]["incoming"] == 500
    assert len({row["title"] for row in prompt["ev"]}) == 5
    assert len({row["d"] for row in prompt["ev"]}) >= 5
    assert "num_predict" not in call["options"]
    assert "摘要只交代重點" in system["content"]
    assert "附錄有來源清單也不能代替正文" in system["content"]
    assert "只有適用且有證據時" in system["content"]
    assert "核心證據、引用、時間精度及表格規則優先" in system["content"]

    observation = {"status": "truncated", "requested_output_tokens": None,
                   "input_tokens": 2400, "output_tokens": 83, "prompt_revision": 2,
                   "detail": "standard", "structure": "automatic", "presentation": "mixed",
                   "custom_instructions": False}
    assert result["evidence_usage"]["generation"] == observation
    assert trace["llm"]["report"][0]["generation"] == observation
    assert result["answer"].startswith("⚠️ 模型回報")
    assert result["refno_uuid_map"][1] == result["citations"][0]["uuid"] == "fixture-0"
    assert result["evidence_usage"]["citation_labels"]["status"] == "labels_match"

    request = Request({"type": "http", "headers": [], "scheme": "http",
                       "server": ("fixture.test", 80), "path": "/"})
    markdown = build_markdown(extract_presentation(result), request)
    assert "｜" not in result["answer"]
    assert "| 港務 | 演練分工；註記 | 來源1 |" in markdown
    assert "模型回報 Token 數" in markdown and "500 段" in markdown
    assert "來源 / Citations" in markdown and "fixture-0" in markdown

    data, _ = ExportWordService().build_docx_bytes(result)
    doc = Document(BytesIO(data))
    paragraphs = "\n".join(item.text for item in doc.paragraphs)
    assert "引用來源 / Citations" in paragraphs and "資料整備紀錄" in paragraphs
    assert "500 段" in paragraphs and "120 段" in paragraphs and "附錄：推理內容" in paragraphs
    assert "模型回報本次生成已達輸出長度上限" in paragraphs
    assert ["港務", "演練分工；註記", "來源1"] == [c.text.strip() for c in doc.tables[0].rows[1].cells]


def test_duplicate_sparse_and_empty_evidence(fixture_call):
    _, run = fixture_call
    one = _events()[:1]
    result, [call], _ = run(one * 500, done_reason=None)
    assert result["evidence_usage"]["compressed"] == 1
    assert len(json.loads(call["messages"][1]["content"])["ev"]) == 1
    assert result["evidence_usage"]["generation"]["status"] == "unknown"
    assert "模型回報本次生成已達" not in result["answer"]
    sparse, [_], _ = run(one)
    assert sparse["evidence_usage"]["generation"]["status"] == "stopped"
    empty, calls, _ = run([])
    assert calls == []
    assert empty["evidence_usage"]["llm_skipped_no_evidence"]
    assert empty["citations"] == []


@pytest.mark.parametrize("detail", ["concise", "standard", "detailed", "complete"])
def test_writing_options_do_not_change_evidence(fixture_call, detail):
    _, run = fixture_call
    rows = _events()[:8]
    profile = ReportWritingOverrides(detail="complete", structure="timeline", instructions="受眾為主管")
    writing = resolve_report_writing(profile, ReportWritingOverrides(
        detail=detail, presentation="prose", instructions=""))
    _, [baseline], _ = run(rows)
    _, [styled], _ = run(rows, settings=writing)
    assert styled["messages"][0] == baseline["messages"][0]
    assert styled["options"] == baseline["options"]
    payload = json.loads(styled["messages"][1]["content"])
    assert payload.pop("writing") == {
        "detail": detail, "structure": "timeline", "presentation": "prose", "instructions": ""}
    assert payload == json.loads(baseline["messages"][1]["content"])


def test_ollama_observes_the_limit_sent_and_rejects_untrusted_metadata(monkeypatch):
    client = ollama_client.LLMClient(base_url="http://127.0.0.1:9", model="offline-model")
    monkeypatch.setattr(ollama_client, "observed_ollama_json", lambda *a, **kw: {
        "done": False, "done_reason": "length", "eval_count": True, "prompt_eval_count": "private",
        "message": {"content": "first passage"},
    })
    observation = {}
    assert client.chat([{"role": "user", "content": "fixture"}], completion_observation=observation,
                       extra_params={"options": {"num_predict": 321}}) == "first passage"
    assert observation == {"requested_output_tokens": 321, "status": "unknown",
                           "input_tokens": None, "output_tokens": None}
