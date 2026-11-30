"""No-network regression for request-local ORIGINAL question provenance (#406).

These tests exercise the real DataAgent runtime call boundary with a small
fake CodeAgent. The fake only observes scope; it is not a report/ES mock success.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from agent.data_agent import runtime
from agent.tools_es.question_scope import (
    bind_original_report_question, get_original_report_question,
)


def test_question_scope_nested_cleanup_and_exception():
    assert get_original_report_question() is None
    with bind_original_report_question("原始問題：加薩"):
        assert get_original_report_question() == "原始問題：加薩"
        with bind_original_report_question("另一個問題"):
            assert get_original_report_question() == "另一個問題"
        assert get_original_report_question() == "原始問題：加薩"
        with pytest.raises(RuntimeError, match="failed"):
            with bind_original_report_question("臨時問題"):
                assert get_original_report_question() == "臨時問題"
                raise RuntimeError("failed")
        assert get_original_report_question() == "原始問題：加薩"
    assert get_original_report_question() is None


@pytest.mark.parametrize("raw", [None, "", "X" * 8193, 42, [], {}])
def test_missing_oversized_or_invalid_original_does_not_trust_partial(raw):
    with bind_original_report_question(raw):
        assert get_original_report_question() is None
    assert get_original_report_question() is None


def test_concurrent_request_local_questions_cannot_bleed():
    def worker(question: str):
        with bind_original_report_question(question):
            return get_original_report_question()

    originals = [f"原始問題{i}：不同主題" for i in range(80)]
    with ThreadPoolExecutor(max_workers=12) as pool:
        assert list(pool.map(worker, originals)) == originals
    assert get_original_report_question() is None


def test_report_data_agent_scopes_actual_question_not_rewritten_tool_query(monkeypatch):
    seen = []

    class ObservingCodeAgent:
        def run(self, rewritten: str):
            seen.append((rewritten, get_original_report_question()))
            return {"payload": {"query_meta": {}, "evidence_snippets": []}}

    monkeypatch.setattr(runtime, "build_agent", lambda mode: ObservingCodeAgent())
    original = "原始問題：請分析2025年加薩停火與平民保護"
    rewritten = "核心關鍵詞組如下：聯合國、停火談判、平民保護"
    out = runtime.run_data_agent(
        rewritten, mode="report", question_raw=original, trace={},
    )
    assert seen == [(rewritten, original)]
    assert out["query_meta"]["question_raw"] == original
    assert get_original_report_question() is None


def test_report_with_missing_original_and_style_mode_fail_closed(monkeypatch):
    observed = []

    class Observer:
        def run(self, query):
            observed.append(get_original_report_question())
            return {"payload": {"query_meta": {}}}

    monkeypatch.setattr(runtime, "build_agent", lambda mode: Observer())
    with bind_original_report_question("外層不可借用"):
        runtime.run_data_agent(
            "資料代理人改寫詞", mode="report", question_raw=None,
            trace={},
        )
        runtime.run_data_agent(
            "風格資料", mode="style", question_raw="樣式問題",
            trace={},
        )
        assert get_original_report_question() == "外層不可借用"
    assert observed == [None, None]


def test_data_agent_exception_resets_scoped_original(monkeypatch):
    class BrokenAgent:
        def run(self, _query):
            assert get_original_report_question() == "只能作用於本次請求"
            raise RuntimeError("synthetic agent failure")

    monkeypatch.setattr(runtime, "build_agent", lambda mode: BrokenAgent())
    with pytest.raises(RuntimeError, match="synthetic agent failure"):
        runtime.run_data_agent(
            "改寫後查詢", mode="report",
            question_raw="只能作用於本次請求", trace={},
        )
    assert get_original_report_question() is None


def test_routed_report_arc_anchor_uses_current_user_not_wrapped_prompt(monkeypatch):
    from agent import agent as actual
    from agent import report_agent
    from agent.es.evidence_core.question_anchor import derive_explicit_question_anchor
    from agent.tools_es.question_scope import get_arc_user_question
    from agent.tools_es.common import bind_requirement_acceptance, propagate_requirement_acceptance

    seen = []
    class ToolProbe:
        @propagate_requirement_acceptance
        def forward(self):
            raw = get_arc_user_question()
            anchor = derive_explicit_question_anchor(raw, [{"加沙"}, {"停火"}, {"援助"}])
            return raw, get_original_report_question(), anchor is not None

    class Observer:
        def run(self, query):
            tool = bind_requirement_acceptance(ToolProbe())
            with ThreadPoolExecutor(max_workers=1) as pool:
                seen.append(pool.submit(tool.forward).result())
            return {"payload": {"query_meta": {}, "evidence_snippets": []}}

    monkeypatch.setattr(actual, "SESSION_STORE_ENABLED", False)
    monkeypatch.setattr(actual, "route_task_mode", lambda *a, **k: {"mode": "SRA_REPORT", "topic": "none"})
    monkeypatch.setattr(actual, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(report_agent, "refine_question_for_data_agent", lambda *a, **k: "rewritten")
    monkeypatch.setattr(runtime, "build_agent", lambda mode: Observer())
    monkeypatch.setattr(report_agent, "_generate_report_from_payload", lambda *a, **k: {"answer": "synthetic"})
    current = "主題：加沙\n分析停火及援助"
    wrapped = "【對話歷史】\n主題：其他\n\n【目前問題】\n" + current + "\n\n【要求】延續上文"
    result = actual.answer_with_routing(current, query_for_agent=wrapped)
    assert result["mode"] == "SRA_REPORT"
    assert seen == [(current, wrapped, True)]
    assert get_arc_user_question() is None
    # Never infer current-turn authority from a label in a history wrapper.
    actual.answer_with_routing("分析停火及援助", query_for_agent=wrapped)
    assert seen[-1] == ("分析停火及援助", wrapped, False)
    assert get_arc_user_question() is None


@pytest.mark.parametrize("raw", [None, "", "X" * 8193, 42])
def test_arc_current_question_scope_does_not_truncate_or_leak(raw):
    from agent.tools_es.question_scope import bind_arc_user_question, get_arc_user_question
    with bind_arc_user_question("outer"):
        with bind_arc_user_question(raw):
            assert get_arc_user_question() is None
        assert get_arc_user_question() == "outer"
    assert get_arc_user_question() is None
