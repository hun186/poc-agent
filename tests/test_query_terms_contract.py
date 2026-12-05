import json

import pytest

import agent.es.query_terms as query_terms
import agent.tools_es.common as es_common
from agent.data_agent.report_prompts import REPORT_DATA_SYSTEM
from agent.data_agent.style_prompts import STYLE_DATA_CODE_SYSTEM


def _disable_nonsemantic_expansion(monkeypatch):
    monkeypatch.setattr(query_terms, "extract_manual_terms_from_query", lambda _q: [])
    monkeypatch.setattr(query_terms, "expand_synonyms_grouped_llm", lambda _q, _terms: {})
    monkeypatch.setattr(query_terms, "expand_zh_script_variants", lambda term: [term])


def test_parse_explicit_report_core_terms_is_ordered_trimmed_and_deduplicated():
    query = " 核心關鍵詞組如下 : 甲主題、 、乙制度，甲主題, 丙技術、 "

    assert query_terms._parse_explicit_core_terms_query(query) == [
        "甲主題",
        "乙制度",
        "丙技術",
    ]
    assert query_terms._parse_explicit_core_terms_query("核心關鍵詞組如下：  ") == []


def test_explicit_report_query_skips_topic_extraction_and_retains_terms(monkeypatch):
    _disable_nonsemantic_expansion(monkeypatch)
    monkeypatch.setattr(
        query_terms,
        "extract_topic_terms_llm",
        lambda _q: (_ for _ in ()).throw(AssertionError("extractor must not run")),
    )

    result = query_terms.compute_effective_terms(
        "核心關鍵詞組如下：甲主題、乙制度、丙技術"
    )

    assert result[0] == ["甲主題", "乙制度", "丙技術"]
    assert result[4] == ["甲主題", "乙制度", "丙技術"]
    assert len(result) == 6


def test_natural_language_query_keeps_topic_extraction_path(monkeypatch):
    _disable_nonsemantic_expansion(monkeypatch)
    received = []

    def fake_extract(query):
        received.append(query)
        return ["甲主題"]

    monkeypatch.setattr(query_terms, "extract_topic_terms_llm", fake_extract)

    result = query_terms.compute_effective_terms("請整理甲主題的資料")

    assert received == ["請整理甲主題的資料"]
    assert result[0] == ["甲主題"]


def test_style_structured_prefix_is_not_report_explicit_format():
    assert (
        query_terms._parse_explicit_core_terms_query(
            "風格仿寫關鍵詞組如下：甲文種、乙主題"
        )
        is None
    )


def test_style_primary_and_fallback_contract_remains_in_prompt():
    assert "primary_terms = style_terms + topic_terms" in STYLE_DATA_CODE_SYSTEM
    assert "if len(hits) < 5:" in STYLE_DATA_CODE_SYSTEM
    assert "query=fallback_query" in STYLE_DATA_CODE_SYSTEM
    assert "index_hint=index_hint" in STYLE_DATA_CODE_SYSTEM


def test_synonym_expander_rejects_llm_created_representative_key(monkeypatch):
    monkeypatch.setenv("TOPIC_LLM_URL", "http://unused.invalid")
    monkeypatch.setattr(
        query_terms,
        "call_llm",
        lambda *_args, **_kwargs: json.dumps(
            {"模型自行新增的詞": ["甲主題"]}, ensure_ascii=False
        ),
    )

    assert query_terms.expand_synonyms_grouped_llm("甲主題資料", ["甲主題"]) == {}


def test_synonym_expander_keeps_legal_key_and_cleans_values(monkeypatch):
    monkeypatch.setenv("TOPIC_LLM_URL", "http://unused.invalid")
    monkeypatch.setattr(
        query_terms,
        "call_llm",
        lambda *_args, **_kwargs: json.dumps(
            {"甲主題": ["", "甲主題", "甲主題別名", " 甲主題別名 "]},
            ensure_ascii=False,
        ),
    )

    assert query_terms.expand_synonyms_grouped_llm("甲主題資料", ["甲主題"]) == {
        "甲主題": ["甲主題別名"]
    }


def test_report_prompt_preserves_manual_keyword_control_contract():
    assert "至少保留 A、B" in REPORT_DATA_SYSTEM
    assert "core_terms 限定為 A、B" in REPORT_DATA_SYSTEM
    assert "不得把 C 放入 core_terms" in REPORT_DATA_SYSTEM
    assert "沒有最低數量要求" in REPORT_DATA_SYSTEM
    assert "受控的一階語義擴充" in REPORT_DATA_SYSTEM


def test_index_hint_resolution_remains_independent_of_keyword_processing(monkeypatch):
    received = []
    monkeypatch.setattr(
        es_common,
        "_resolve_es_index",
        lambda index_hint: received.append(index_hint) or ["甲索引", "乙索引"],
    )

    assert es_common.resolve_index("甲索引,乙索引") == "甲索引,乙索引"
    assert received == ["甲索引,乙索引"]


def test_trusted_preparation_reuses_exact_ordinary_prompts_and_terms(monkeypatch):
    question = "請分析桃園機場與第三航廈工程"
    responses = [
        json.dumps(["桃園機場", "第三航廈"], ensure_ascii=False),
        json.dumps({"桃園機場": ["桃園國際機場"]}, ensure_ascii=False),
    ]
    ordinary_calls, trusted_calls = [], []

    def transport(receipts):
        def call(prompt, *, system_prompt):
            receipts.append((prompt, system_prompt))
            return responses[len(receipts) - 1]
        return call

    monkeypatch.setenv("TOPIC_LLM_URL", "http://unused.invalid")
    monkeypatch.setattr(query_terms, "call_llm", transport(ordinary_calls))
    ordinary = query_terms.compute_effective_terms(question)
    monkeypatch.delenv("TOPIC_LLM_URL")
    monkeypatch.setattr(query_terms, "call_llm", lambda *_a, **_kw: pytest.fail("legacy transport"))
    trusted = query_terms.compute_effective_terms(question, model_call=transport(trusted_calls))
    assert trusted == ordinary
    assert trusted_calls == ordinary_calls
    assert len(trusted_calls) == 2
    assert "桃園國際機場" in trusted[4]


def test_trusted_explicit_core_query_still_skips_extraction(monkeypatch):
    monkeypatch.delenv("TOPIC_LLM_URL", raising=False)
    monkeypatch.setattr(query_terms, "call_llm", lambda *_a, **_kw: pytest.fail("legacy transport"))
    calls = []

    def transport(prompt, *, system_prompt):
        calls.append((prompt, system_prompt))
        return '{"甲主題":["甲主題別名"]}'

    result = query_terms.compute_effective_terms("核心關鍵詞組如下：甲主題", model_call=transport)
    assert len(calls) == 1
    assert "甲主題別名" in result[4]


@pytest.mark.parametrize("responses", [
    [RuntimeError("denied")],
    ["{}"],
    ["[123]"],
    ['["甲主題", null]'],
    ['["甲主題", {"term":"乙"}]'],
    ['["甲主題"]', RuntimeError("revoked")],
    ['["甲主題"]', "[]"],
    ['["甲主題"]', ""],
    ['["甲主題"]', '{"甲主題":"not-an-array"}'],
    ['["甲主題"]', '{"error":"revoked"}'],
    ['["甲主題"]', '{"甲主題":["別名",123]}'],
    ['["甲主題"]', '{"甲主題":[null]}'],
    ['["甲主題"]', '{"甲主題":{"alias":"別名"}}'],
])
def test_trusted_preparation_failure_propagates_without_legacy_fallback(monkeypatch, responses):
    monkeypatch.setenv("TOPIC_LLM_URL", "http://unused.invalid")
    monkeypatch.setattr(query_terms, "call_llm", lambda *_a, **_kw: pytest.fail("legacy fallback"))
    calls = []

    def transport(prompt, *, system_prompt):
        result = responses[len(calls)]
        calls.append(prompt)
        if isinstance(result, Exception):
            raise result
        return result

    with pytest.raises((ValueError, RuntimeError)):
        query_terms.compute_effective_terms("請分析甲主題", model_call=transport)
    assert len(calls) == len(responses)


def test_ordinary_nested_response_cleanup_remains_permissive(monkeypatch):
    monkeypatch.setenv("TOPIC_LLM_URL", "http://unused.invalid")
    monkeypatch.setattr(query_terms, "call_llm", lambda *_a, **_kw: '["甲主題",123]')
    assert query_terms.extract_topic_terms_llm("甲主題資料") == ["甲主題"]
    monkeypatch.setattr(query_terms, "call_llm", lambda *_a, **_kw:
                        '{"甲主題":["別名",123],"乙主題":"invalid"}')
    assert query_terms.expand_synonyms_grouped_llm(
        "甲主題與乙主題資料", ["甲主題", "乙主題"]) == {"甲主題": ["別名"]}


def test_trusted_valid_empty_and_cleaned_string_shapes(monkeypatch):
    monkeypatch.setattr(query_terms, "call_llm", lambda *_a, **_kw: pytest.fail("legacy transport"))
    assert query_terms.extract_topic_terms_llm(
        "甲主題資料", model_call=lambda *_a, **_kw: "[]") == []
    assert query_terms.expand_synonyms_grouped_llm(
        "甲主題資料", ["甲主題"], model_call=lambda *_a, **_kw: "{}") == {}
    assert query_terms.expand_synonyms_grouped_llm(
        "甲主題資料", ["甲主題"],
        model_call=lambda *_a, **_kw: '{"甲主題":["", "別名", " 別名 "]}') == {"甲主題": ["別名"]}
