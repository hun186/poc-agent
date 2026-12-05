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
