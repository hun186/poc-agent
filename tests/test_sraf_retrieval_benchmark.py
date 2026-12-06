"""No-network benchmark corpus and metrics regression."""
import pytest

from tools.sraf_benchmark_corpus import generate_corpus
from tools.sraf_retrieval_benchmark import metrics


def test_corpus_is_deterministic_and_truth_is_separate():
    docs, cases, digest = generate_corpus(1000, 42)
    again, again_cases, again_digest = generate_corpus(1000, 42)
    assert (docs, cases, digest) == (again, again_cases, again_digest)
    assert generate_corpus(1000, 43)[2] != digest
    assert generate_corpus(100, 42)[2] != digest
    by_id = {d["uuid"]: d for d in docs}
    assert len(by_id) == 1000
    assert len(cases) == 3
    labelled = set()
    for case in cases:
        assert len(case.relevant) == 6 and len(case.wrong_date) == 2
        assert not labelled.intersection(case.relevant | case.wrong_date)
        labelled.update(case.relevant | case.wrong_date)
        for identity in case.relevant | case.wrong_date:
            block = by_id[identity]["multidim_event_json"][0]
            assert block["article_date_iso"] == case.date
            assert (block["Event"][0]["time_iso"] == case.date) is (identity in case.relevant)
            assert block["evidence_snippets"][0]["event_ids"] == ["E1"]
        assert len({by_id[i]["rawInfo"]["content"] for i in case.relevant}) == 6
    for d in docs:
        assert set(d) == {"uuid", "communication", "rawInfo", "importDT", "multidim_event_json"}
        assert set(d["multidim_event_json"][0]) == {
            "article_title", "article_date_iso", "core_entities", "Event",
            "Event_Timeline", "Person", "Involved_Parties", "evidence_snippets"}


@pytest.mark.parametrize("n,seed", [(99, 42), (100001, 42), (100, -1), (100, True), (True, 42)])
def test_bounds(n, seed):
    with pytest.raises(ValueError):
        generate_corpus(n, seed)


def test_metrics_measure_actual_ids_including_zero_matches():
    assert metrics(["x", "a", "b"], {"a", "b", "c"}) == {
        "returned": 3, "relevant_returned": 2, "precision": 2/3,
        "recall": 2/3, "reciprocal_rank": 0.5}
    assert metrics([], {"a"}) == {"returned": 0, "relevant_returned": 0,
                                  "precision": 0, "recall": 0, "reciprocal_rank": 0}
    assert metrics(["x"], {"a"})["recall"] == 0
    with pytest.raises(ValueError):
        metrics(["a", "a"], {"a"})


def test_controlled_planner_reacts_to_observed_history_without_truth():
    import json
    from tools.sraf_benchmark_multiround import proposal_callback
    _, cases, _ = generate_corpus(100, 42)
    c = cases[0]
    propose = proposal_callback(c)
    history = [{"search_terms": list(c.core_terms), "missing_aspects": [c.entity]}]
    def call():
        return json.loads(propose("history\n" + json.dumps({"prior_rounds": history}),
                                  system_prompt="test"))
    first = call()
    assert first["optional_terms"] == [c.expansion[0]]
    assert first["target_aspects"] == [c.entity]
    history.append({"search_terms": [c.expansion[0]], "missing_aspects": [" ".join(c.core_terms)]})
    assert call()["optional_terms"] == [c.expansion[1]]
    history.append({"search_terms": [c.expansion[1]], "missing_aspects": [c.entity]})
    assert call()["action"] == "stop"
    history.pop()
    history[-1]["missing_aspects"] = []
    assert call()["action"] == "stop"


def test_truth_oracle_uses_independent_exact_text_linked_date_and_target():
    from types import SimpleNamespace
    from tools.sraf_benchmark_multiround import truth_assessor
    docs, cases, _ = generate_corpus(100, 42)
    c = cases[0]
    facet = " ".join(c.core_terms)
    assess = truth_assessor(c, docs, facet)
    positive = next(d for d in docs if d["uuid"] in c.relevant)
    wrong = next(d for d in docs if d["uuid"] in c.wrong_date)
    def passage(d):
        return SimpleNamespace(text=d["rawInfo"]["content"],
                               date_iso=d["multidim_event_json"][0]["Event"][0]["time_iso"])
    entity = SimpleNamespace(kind="entity", label=c.entity)
    aspect = SimpleNamespace(kind="aspect", label=facet)
    assert assess(entity, passage(positive))
    assert assess(aspect, passage(positive))
    assert not assess(entity, passage(wrong))
    assert not assess(entity, SimpleNamespace(text="unlabelled passage", date_iso=c.date))
    assert not assess(SimpleNamespace(kind="aspect", label="unrelated"), passage(positive))


def test_cooperative_controlled_callback_uses_only_question_vocabulary_and_history():
    import json
    from types import SimpleNamespace
    from tools.sraf_benchmark_multiround import proposal_callback

    # No relevance labels, source documents or truth assessor are available.
    case = SimpleNamespace(entity="海岬港", core_terms=("貨運", "延誤"),
                           expansion=("船期積壓", "泊位等候"))
    old, new = proposal_callback(case), proposal_callback(case, cooperative=True)
    history = [{"search_terms": list(case.core_terms), "missing_aspects": ["貨運 延誤"]}]

    def call(callback):
        return json.loads(callback("data\n" + json.dumps({"prior_rounds": history}),
                                   system_prompt="test"))

    baseline = call(old)
    first = call(new)
    assert baseline["optional_terms"] == ["船期積壓"]
    assert "replacement_core_terms" not in baseline
    assert first["replacement_core_terms"] == ["海岬港"]
    assert first["optional_terms"] == ["貨運", "延誤", "船期積壓"]
    assert first["replacement_term_groups"] == [
        ["海岬港"], ["貨運", "延誤", "船期積壓"]]
    assert first["target_aspects"] == baseline["target_aspects"]
    history.append({"search_terms": first["replacement_core_terms"] + first["optional_terms"],
                    "missing_aspects": ["貨運 延誤"]})
    second = call(new)
    assert second["optional_terms"] == ["貨運", "延誤", "船期積壓", "泊位等候"]
    assert second["replacement_term_groups"][1] == second["optional_terms"]
    history.append({"search_terms": second["replacement_core_terms"] + second["optional_terms"],
                    "missing_aspects": ["貨運 延誤"]})
    assert call(new) == {"action": "stop", "reason_code": "NO_EXPECTED_GAIN",
                         "optional_terms": [], "target_aspects": []}
