"""Offline SRAF core-term alias grouping regressions.

No real Elasticsearch, LLM, service credentials or network traffic.
"""
import json

import pytest

import agent.es.query_terms as query_terms
from agent.es.evidence_core.topic_match import match_topic
from agent.es.query_body import build_main_query_body


def _compute(monkeypatch, original_cores, synonym_map, variants=None):
    monkeypatch.setattr(
        query_terms, "extract_topic_terms_llm", lambda _query: list(original_cores)
    )
    monkeypatch.setattr(query_terms, "extract_manual_terms_from_query", lambda _q: [])
    calls = []

    def fake_expander(_query, cores):
        calls.append(list(cores))
        return synonym_map

    monkeypatch.setattr(query_terms, "expand_synonyms_grouped_llm", fake_expander)
    if variants is None:
        monkeypatch.setattr(query_terms, "expand_zh_script_variants", lambda t: [t])
    else:
        monkeypatch.setattr(
            query_terms, "expand_zh_script_variants",
            lambda t: variants.get(t, [t]),
        )
    output = query_terms.compute_effective_terms("桃園機場事件")
    assert calls == [list(original_cores)]  # existing one expansion call, no new LLM
    return output


def test_llm_explicit_alias_core_does_not_become_second_required_axis(monkeypatch):
    core, grouped, _manual, _matched, effective, axes = _compute(
        monkeypatch,
        ["桃園機場", "桃園國際機場"],
        {"桃園機場": ["桃園國際機場"]},
    )
    assert core == ["桃園機場"]
    assert grouped == {"桃園機場": ["桃園國際機場"]}
    assert effective == ["桃園機場", "桃園國際機場"]
    assert axes == [{"桃園機場", "桃園國際機場"}]
    # Previous grouping produced two required axes and rejected the common name.
    assert not match_topic(
        "桃園機場今日進行整修", None, None,
        [{"桃園機場", "桃園國際機場"}, {"桃園國際機場"}],
    )[0]
    for phrase in ("桃園機場今日進行整修", "桃園國際機場今日進行整修"):
        assert match_topic(phrase, None, None, axes)[0]


def test_single_common_core_can_retrieve_full_official_name_when_llm_supplies_alias(monkeypatch):
    core, grouped, _, _, effective, axes = _compute(
        monkeypatch,
        ["桃園機場"],
        {"桃園機場": ["桃園國際機場", "臺灣桃園國際機場"]},
    )
    assert core == ["桃園機場"]
    assert grouped["桃園機場"] == ["桃園國際機場", "臺灣桃園國際機場"]
    assert effective == ["桃園機場", "桃園國際機場", "臺灣桃園國際機場"]
    assert len(axes) == 1
    assert match_topic("臺灣桃園國際機場最新動態", "", "", axes)[0]
    assert not match_topic("松山機場最新動態", "", "", axes)[0]


def test_official_name_to_common_name_is_symmetric(monkeypatch):
    core, grouped, _, _, _, axes = _compute(
        monkeypatch,
        ["桃園國際機場", "桃園機場"],
        {"桃園國際機場": ["桃園機場"]},
    )
    assert core == ["桃園國際機場"]
    assert grouped == {"桃園國際機場": ["桃園機場"]}
    assert axes == [{"桃園國際機場", "桃園機場"}]
    for phrase in ("桃園機場", "桃園國際機場"):
        assert match_topic(phrase, None, None, axes)[0]


def test_overlapping_llm_representatives_are_transitively_one_axis(monkeypatch):
    core, grouped, _, _, effective, axes = _compute(
        monkeypatch,
        ["桃園機場", "桃園國際機場", "臺灣桃園國際機場"],
        {
            "桃園機場": ["桃園國際機場"],
            "桃園國際機場": ["臺灣桃園國際機場"],
        },
    )
    assert core == ["桃園機場"]
    assert axes == [{"桃園機場", "桃園國際機場", "臺灣桃園國際機場"}]
    assert len(effective) == 3
    assert grouped["桃園機場"] == ["桃園國際機場", "臺灣桃園國際機場"]


def test_aliases_added_before_simplified_traditional_variants(monkeypatch):
    variants = {
        "桃園機場": ["桃園機場", "桃园机场"],
        "桃園國際機場": ["桃園國際機場", "桃园国际机场"],
    }
    core, grouped, _, _, _, axes = _compute(
        monkeypatch,
        ["桃園機場", "桃園國際機場"],
        {"桃園機場": ["桃園國際機場"]},
        variants,
    )
    assert core == ["桃園機場"]
    assert grouped == {
        "桃園機場": ["桃园机场", "桃園國際機場", "桃园国际机场"]
    }
    assert len(axes) == 1
    assert match_topic("桃园国际机场更新作業", "", "", axes)[0]


def test_distinct_subjects_remain_independent_required_axes(monkeypatch):
    core, _, _, _, _, axes = _compute(
        monkeypatch,
        ["桃園機場", "桃園國際機場", "第三航廈"],
        {"桃園機場": ["桃園國際機場"]},
    )
    assert core == ["桃園機場", "第三航廈"]
    assert len(axes) == 2
    assert not match_topic("桃園機場跑道事件", "", "", axes)[0]
    assert match_topic("桃園國際機場第三航廈工程", "", "", axes)[0]
    assert not match_topic("松山機場第三航廈工程", "", "", axes)[0]


def test_no_llm_equivalence_claim_keeps_independent_core_axes(monkeypatch):
    core, grouped, _, _, _, axes = _compute(
        monkeypatch,
        ["桃園機場", "第三航廈"], {},
    )
    assert core == ["桃園機場", "第三航廈"]
    assert grouped == {}
    assert axes == [{"桃園機場"}, {"第三航廈"}]


def test_shared_noncore_alias_does_not_collapse_distinct_entities(monkeypatch):
    core, _, _, _, _, axes = _compute(
        monkeypatch,
        ["甲機構", "乙機構"],
        {"甲機構": ["共同簡稱"], "乙機構": ["共同簡稱"]},
    )
    assert core == ["甲機構", "乙機構"]
    assert axes == [{"甲機構"}, {"乙機構"}]
    assert not match_topic("共同簡稱發布公告", "", "", axes)[0]


def test_query_builder_carries_generated_full_name_into_es_synonym_clauses(monkeypatch):
    cores, _, _, _, all_terms, axes = _compute(
        monkeypatch,
        ["桃園機場", "桃園國際機場"],
        {"桃園機場": ["桃園國際機場"]},
    )
    body = build_main_query_body(
        query="桃園機場",
        must_high_value=False,
        must_selected=False,
        size=5,
        date_from=None,
        date_to=None,
        selected_boost=6.0,
        high_value_boost=2.5,
        recency_boost=False,
        recency_field="importDT",
        recency_scale="30d",
        core_terms=cores,
        syn_terms=["桃園國際機場"],
        all_terms=all_terms,
    )
    serialized = json.dumps(body, ensure_ascii=False)
    assert '"match_phrase": {"multidim_event_json.evidence_snippets.text": "桃園國際機場"}' in serialized
    assert len(axes) == 1
    # This asserts generated DSL only, not live ES mapping/analyzer behavior.


@pytest.mark.parametrize("input_name", ["桃園機場", "桃園國際機場"])
def test_prompt_explicitly_checks_official_and_common_names_both_directions(monkeypatch, input_name):
    monkeypatch.setenv("TOPIC_LLM_URL", "http://unused.invalid")
    prompts = []

    def fake_llm(_user_prompt, system_prompt):
        prompts.append(system_prompt)
        return json.dumps({input_name: []}, ensure_ascii=False)

    monkeypatch.setattr(query_terms, "call_llm", fake_llm)
    assert query_terms.expand_synonyms_grouped_llm(input_name, [input_name]) == {}
    assert len(prompts) == 1
    assert "雙向" in prompts[0]
    assert "官方正式名稱" in prompts[0]
    assert "通稱" in prompts[0]
    assert "俗稱" in prompts[0]
    assert "不確定的名稱不要生成" in prompts[0]
    assert "不得把松山機場或機場捷運列為同義詞" in prompts[0]


def test_arc_a2_latin_alias_requires_token_boundaries():
    from agent.es.evidence_core.cross_language_alias import alias_matches
    assert alias_matches("US", "美國US政策")
    assert alias_matches("US", "ＵＳ government")
    assert not alias_matches("US", "business")
    assert not alias_matches("US", "US2")
    assert alias_matches("export controls", "new EXPORT  CONTROLS announced")
    assert not alias_matches("export controls", "exportcontrols")
    assert alias_matches("出口管制", "宣布出口管制措施")


def test_arc_a2_admission_does_not_merge_axes_or_remove_originals():
    from agent.es.evidence_core.cross_language_alias import admit_aliases
    original = [{"美國", "USA"}, {"出口管制"}, {"中國"}]
    proposed = [["United States", "ＥＣ"], ["Export controls", "EC", "usa"], ["China"]]
    result = admit_aliases(original, proposed)
    assert result == [{"美國", "USA", "United States"},
                      {"出口管制", "Export controls"}, {"中國", "China"}]
    assert original == [{"美國", "USA"}, {"出口管制"}, {"中國"}]


def test_arc_a2_optional_budget_never_evicts_originals():
    from agent.es.evidence_core.cross_language_alias import admit_aliases, MAX_PER_GROUP, MAX_PROPOSALS
    original = [{"原詞", "原始別名"}]
    proposals = [[f"alias{i}" for i in range(MAX_PER_GROUP + 2)]]
    assert len(admit_aliases(original, proposals)[0]) == len(original[0]) + MAX_PER_GROUP
    assert admit_aliases(original, [["alias"] * (MAX_PROPOSALS + 1)]) == original
    assert admit_aliases(original, []) == original
    assert admit_aliases(original, [["", "123", "!!!"]]) == original


def test_arc_a2_casefold_collisions_are_rejected():
    from agent.es.evidence_core.cross_language_alias import admit_aliases, alias_matches
    original = [{"Straße"}, {"道路"}]
    assert alias_matches("Straße", "STRASSE")
    assert admit_aliases(original, [[], ["STRASSE"]]) == original
    assert admit_aliases([{"甲"}, {"乙"}], [["Straße"], ["STRASSE"]]) == [{"甲"}, {"乙"}]


def test_arc_a2_unicode_latin_boundaries():
    from agent.es.evidence_core.cross_language_alias import alias_matches
    assert not alias_matches("US", "Réus")
    assert not alias_matches("Å", "Åland")
    assert not alias_matches("US", "USé")
    assert alias_matches("Å", "瑞典 Å 政策")
    assert alias_matches("US", "美國US政策")
    assert not alias_matches("US", "US２")


def test_arc_a2b_bilingual_proposal_preserves_groups_and_exclusions():
    import json
    from agent.es.arc_bilingual_proposal import build_proposal_input, parse_proposal, SYSTEM_PROMPT
    original = [{"半導體", "半导体"}, {"Export controls"}, {"甲機構"}]
    payload = json.loads(build_proposal_input("半導體出口管制", original))
    assert payload["groups"] == [sorted(g) for g in original]
    assert "中文到英文及英文到中文" in SYSTEM_PROMPT
    assert "繁簡轉換不是異譯" in SYSTEM_PROMPT
    raw = json.dumps([["semiconductor", "EC"], ["出口管制", "ＥＣ"], ["甲機構", "Agency A"]])
    result = parse_proposal(raw, original, excluded={"agency a", "半導體"})
    assert result == [{"半導體", "半导体", "semiconductor"},
                      {"Export controls", "出口管制"}, {"甲機構"}]
    assert original == [{"半導體", "半导体"}, {"Export controls"}, {"甲機構"}]


def test_arc_a2b_invalid_model_payload_is_unavailable_not_empty():
    from agent.es.arc_bilingual_proposal import parse_proposal, build_proposal_input, MAX_QUERY_CHARS
    original = [{"甲"}, {"乙"}]
    for raw in ('{}', '[[]]', '[[],[],[]]', '[[1],[]]', '[[""],[]]', 'not json',
                ' ' * 24001):
        assert parse_proposal(raw, original) is None
    assert parse_proposal('[[],[]]', original) == original
    assert build_proposal_input("甲" * (MAX_QUERY_CHARS + 1), original) is None
    assert build_proposal_input("甲", []) is None
    assert parse_proposal('[[],[]]', original, excluded={"甲"}) == original


@pytest.mark.parametrize("trusted", [False, True])
def test_regional_language_prompt_one_call_and_existing_es_evidence_path(monkeypatch, trusted):
    """Controlled model response verifies wiring, not real translation quality."""
    query = "分析日本經濟與貨幣政策"
    cores = ["日本經濟", "貨幣政策"]
    calls = []
    monkeypatch.setenv("TOPIC_LLM_URL", "http://unused.invalid")
    monkeypatch.setattr(query_terms, "extract_manual_terms_from_query", lambda _q: [])
    # Isolate the alias path; production OpenCC retains its existing behavior.
    monkeypatch.setattr(query_terms, "expand_zh_script_variants", lambda term: [term])

    def transport(prompt, *, system_prompt):
        calls.append((prompt, system_prompt))
        if system_prompt == query_terms.KEYWORD_EXTRACTION_SYSTEM_PROMPT:
            return json.dumps(cores, ensure_ascii=False)
        assert system_prompt == query_terms.SYNONYM_EXPANSION_SYSTEM_PROMPT
        for rule in ("地域感知多語同義詞擴充", "不限中英文", "1～2 種當地語言",
                     "日本経済", "金融政策", "実質賃金", "春闘", "不新增語言欄位",
                     "不確定就省略", "不得因語種選擇改變原本語意軸"):
            assert rule in system_prompt
        assert query in prompt
        return json.dumps({"日本經濟": ["Japanese economy", "日本経済"],
                           "貨幣政策": ["monetary policy", "金融政策"]}, ensure_ascii=False)

    if trusted:
        monkeypatch.setattr(query_terms, "call_llm", lambda *a, **k: pytest.fail("ordinary fallback"))
        output = query_terms.compute_effective_terms(query, model_call=transport)
    else:
        monkeypatch.setattr(query_terms, "call_llm", transport)
        output = query_terms.compute_effective_terms(query)
    core, grouped, _, _, effective, axes = output
    assert len(calls) == 2  # one extraction and one expansion, no language call
    assert core == cores
    assert axes == [{"日本經濟", "Japanese economy", "日本経済"},
                    {"貨幣政策", "monetary policy", "金融政策"}]
    assert match_topic("日本経済と金融政策の動向", "", "", axes)[0]
    assert not match_topic("日本経済の動向", "", "", axes)[0]
    assert not match_topic("日本経済と春闘の動向", "", "", axes)[0]
    body = build_main_query_body(
        query=query, must_high_value=False, must_selected=False, size=5,
        date_from=None, date_to=None, selected_boost=6.0, high_value_boost=2.5,
        recency_boost=False, recency_field="importDT", recency_scale="30d",
        core_terms=core, syn_terms=[v for values in grouped.values() for v in values],
        all_terms=effective,
    )
    serialized = json.dumps(body, ensure_ascii=False)
    for term in ("日本経済", "金融政策"):
        assert '"match_phrase": {"multidim_event_json.evidence_snippets.text": "' + term + '"}' in serialized
    assert "春闘" not in effective
