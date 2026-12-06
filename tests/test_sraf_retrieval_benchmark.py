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


def test_challenge_corpus_is_separate_and_deterministic():
    original = generate_corpus(1000, 42)
    docs, cases, digest = generate_corpus(1000, 42, suite="challenge")
    assert (docs, cases, digest) == generate_corpus(1000, 42, suite="challenge")
    assert digest != original[2]
    assert digest != generate_corpus(1000, 43, suite="challenge")[2]
    assert generate_corpus(1000, 42) == original
    assert [c.scenario for c in cases] == [
        "independent_concepts", "already_sufficient", "sparse_truth"]
    assert [len(c.relevant) for c in cases] == [6, 6, 2]
    assert all(len(c.wrong_date) == 2 for c in cases)
    by_id = {d["uuid"]: d for d in docs}
    for case in cases:
        assert not (case.relevant & case.wrong_date)
        assert all(by_id[i]["multidim_event_json"][0]["Event"][0]["time_iso"] == case.date
                   for i in case.relevant)
        assert all(by_id[i]["multidim_event_json"][0]["Event"][0]["time_iso"] != case.date
                   for i in case.wrong_date)
        assert len({by_id[i]["rawInfo"]["content"] for i in case.relevant}) == len(case.relevant)
    assert cases[0].concept_groups == (("洪水", "淹水"), ("封路", "道路管制"))
    with pytest.raises(ValueError, match="invalid_benchmark_suite"):
        generate_corpus(100, 42, suite="unsupported")


def test_challenge_proposal_preserves_independent_concepts_and_stops_when_sufficient():
    import json
    from types import SimpleNamespace
    from tools.sraf_benchmark_multiround import proposal_callback
    # No truth or scenario label is provided to the controlled planner.
    query = SimpleNamespace(entity="霧川區", core_terms=("洪水", "封路"),
                            expansion=("淹水", "道路管制"),
                            concept_groups=(("洪水", "淹水"), ("封路", "道路管制")))
    propose = proposal_callback(query, cooperative=True)
    history = [{"search_terms": list(query.core_terms), "missing_aspects": ["洪水 封路"]}]

    def call():
        return json.loads(propose("data\n" + json.dumps({"prior_rounds": history}),
                                  system_prompt="test"))

    first = call()
    assert first["replacement_term_groups"] == [["霧川區"], ["洪水", "淹水"], ["封路"]]
    history.append({"search_terms": first["replacement_core_terms"] + first["optional_terms"],
                    "missing_aspects": ["洪水 封路"]})
    second = call()
    assert second["replacement_term_groups"] == [
        ["霧川區"], ["洪水", "淹水"], ["封路", "道路管制"]]
    history[-1]["missing_aspects"] = []
    assert call()["action"] == "stop"


def test_challenge_truth_rejects_single_concept_and_hypothetical_distractors():
    from types import SimpleNamespace
    from tools.sraf_benchmark_multiround import truth_assessor
    docs, cases, _ = generate_corpus(100, 42, suite="challenge")
    for case in cases:
        facet = " ".join(case.core_terms)
        oracle = truth_assessor(case, docs, facet)
        target = SimpleNamespace(kind="aspect", label=facet)
        for d in docs:
            block = d["multidim_event_json"][0]
            passage = SimpleNamespace(text=d["rawInfo"]["content"],
                date_iso=block["Event"][0]["time_iso"])
            assert oracle(target, passage) is (d["uuid"] in case.relevant)


@pytest.mark.parametrize("reason,expected", [
    ("invalid_deep_pair_journal", "invalid_deep_pair_journal"),
    ("invalid_deep_pair_observation", "invalid_deep_pair_observation"),
    ("private_directory_required", "private_directory_required"),
    ("PRIVATE_UNTRUSTED_MESSAGE", "see_isolated_test_contract"),
])
def test_isolated_failure_diagnostic_only_discloses_fixed_reason_and_repo_locations(monkeypatch, capsys, reason, expected):
    import json
    from tools import sraf_retrieval_benchmark as benchmark
    def fail(*args, **kwargs):
        raise ValueError(reason)
    monkeypatch.setattr(benchmark, "run", fail)
    assert benchmark.main(["--run-isolated", "--multi-round"]) == 2
    result = json.loads(capsys.readouterr().err)
    assert result["status"] == "BENCHMARK_FAILED"
    assert result["reason"] == expected
    assert result["source_locations"]
    assert all(row["module"] in benchmark._DIAGNOSTIC_MODULES
               and type(row["line"]) is int and row["line"] > 0
               for row in result["source_locations"])
    assert "PRIVATE_UNTRUSTED_MESSAGE" not in json.dumps(result)
    assert all(not row["module"].startswith("/") for row in result["source_locations"])


def test_controlled_worker_batch_oracle_maps_exact_authorized_ordinals():
    import json
    from types import SimpleNamespace
    from tools.sraf_benchmark_worker_pair import _batch_result
    from tools.sraf_benchmark_multiround import truth_assessor
    docs, cases, _ = generate_corpus(100, 42)
    case = cases[0]
    facet = " ".join(case.core_terms)
    positive = next(d for d in docs if d["uuid"] in case.relevant)
    text = positive["rawInfo"]["content"]
    rows = ((("p1", "s1"), SimpleNamespace(text=text, date_iso=case.date)),
            (("p2", "s2"), SimpleNamespace(text=text, date_iso="2024-01-15")))
    payload = {"targets": [{"id": 0, "kind": "aspect", "label": facet}],
               "evidence": [{"id": 7, "text": text}, {"id": 8, "text": text}]}
    prompt = json.dumps(payload)
    batch = SimpleNamespace(prompt=prompt, count=2, first_id=7)
    assert json.loads(_batch_result(prompt, batch, rows, truth_assessor(case, docs, facet))) == {
        "results": [{"id": 7, "matches": [0]}, {"id": 8, "matches": []}]}
    with pytest.raises(ValueError, match="invalid_worker_batch_binding"):
        _batch_result(prompt, batch, rows[:1], truth_assessor(case, docs, facet))


@pytest.mark.parametrize("case", ["valid", "single_round", "sparse_published", "sufficient_oversearch"])
def test_stress_acceptance_requires_real_multiround_but_not_c_superiority(case):
    from tools.sraf_benchmark_worker_pair import _verify_stress
    def arm(rounds, cooperative, delivered, reason, missing):
        return {"completed_rounds": rounds, "completed_cooperative_rounds": cooperative,
                "callbacks": {"planner": rounds - 1},
                "report_delivered": delivered, "terminal_reason": reason,
                "coverage": {"missing_targets": missing}}
    rows = [
        {"scenario": "independent_concepts",
         "B": arm(2, 0, True, "SUFFICIENT", 0),
         "C": arm(3, 2, False, "NO_EXPECTED_GAIN", 1)},
        {"scenario": "already_sufficient",
         "B": arm(1, 0, True, "SUFFICIENT", 0), "C": arm(1, 0, True, "SUFFICIENT", 0)},
        {"scenario": "sparse_truth",
         "B": arm(2, 0, False, "NO_EXPECTED_GAIN", 2),
         "C": arm(2, 1, False, "NO_EXPECTED_GAIN", 2)},
    ]
    if case == "single_round":
        for row in rows:
            row["C"]["completed_cooperative_rounds"] = 0
    elif case == "sparse_published":
        rows[2]["C"]["report_delivered"] = True
    elif case == "sufficient_oversearch":
        rows[1]["B"]["completed_rounds"] = 2
    if case == "valid":
        _verify_stress(rows, 4)
    else:
        with pytest.raises(ValueError):
            _verify_stress(rows, 4)
    _verify_stress(rows, 2)  # preserve ordinary default profile


def test_ordinary_controlled_code_only_uses_query_side_scope():
    from tools.sraf_benchmark_ordinary_worker import _ordinary_code
    import ast
    code = _ordinary_code("海岬港", ("貨運", "延誤"), "2025-04-12", "sraf-benchmark-test")
    call = ast.parse(code).body[0].value
    assert call.func.id == "es_search_news"
    args = {k.arg: ast.literal_eval(k.value) for k in call.keywords}
    assert args == {"query": "核心關鍵詞組如下：海岬港、貨運、延誤",
                    "date_from": "2025-04-12", "date_to": "2025-04-12",
                    "index_hint": "sraf-benchmark-test",
                    "must_selected": False, "must_high_value": False}


def test_ordinary_es_scope_and_identity_guard():
    from types import SimpleNamespace
    from tools.sraf_benchmark_ordinary_worker import _OrdinaryES
    index = "sraf-benchmark-test"
    counts, seen, violations = {"search": 0}, set(), []
    calls = []
    def search(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(body={"timed_out": False,
            "_shards": {"failed": 0, "total": 1, "successful": 1},
            "hits": {"hits": [{"_index": index, "_id": "known",
                               "_source": {"uuid": "known"}}]}})
    es = _OrdinaryES(SimpleNamespace(search=search), index, {"known"}, counts, seen, violations)
    with pytest.raises(ValueError, match="ordinary_benchmark_scope_denied"):
        es.search(index="other", body={})
    with pytest.raises(ValueError, match="ordinary_benchmark_scope_denied"):
        es.search(index=index, body={"pit": {}})
    assert not calls
    es.search(index=index, body={"query": {}})
    assert len(calls) == counts["search"] == 1 and seen == {"known"}
    es.known = set()
    with pytest.raises(ValueError, match="ordinary_benchmark_source_denied"):
        es.search(index=index, body={})
    assert violations == ["scope", "scope", "search_failure"]


def test_ordinary_benchmark_loopback_guard_rejects_before_transport():
    import socket
    from tools.sraf_benchmark_ordinary_worker import _loopback_only
    violations = []
    with _loopback_only(violations), socket.socket() as sock:
        with pytest.raises(ValueError, match="ordinary_benchmark_network_denied"):
            sock.connect(("127.0.0.1", 19201))
        with pytest.raises(ValueError, match="ordinary_benchmark_network_denied"):
            sock.connect_ex(("192.0.2.1", 19200))
        with pytest.raises(ValueError, match="ordinary_benchmark_network_denied"):
            socket.getaddrinfo("example.invalid", 19200)
    assert len(violations) == 3


def test_ordinary_benchmark_requires_bc_pair():
    from tools.sraf_retrieval_benchmark import main
    with pytest.raises(SystemExit) as exc:
        main(["--run-isolated", "--ordinary-worker"])
    assert exc.value.code == 2
