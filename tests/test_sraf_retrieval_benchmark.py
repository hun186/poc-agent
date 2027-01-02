"""No-network benchmark corpus and metrics regression."""
from types import SimpleNamespace

import pytest

from tools.sraf_benchmark_corpus import generate_corpus
from tools.sraf_retrieval_benchmark import metrics


@pytest.fixture
def isolated_cli(monkeypatch):
    from tools import sraf_retrieval_benchmark as benchmark

    # The real CLI owns its process environment. Keep its cleanup from
    # disabling ARC observations in later in-process regression tests.
    monkeypatch.setattr(benchmark, "os", SimpleNamespace(environ=dict(benchmark.os.environ)))
    return benchmark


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
def test_isolated_failure_diagnostic_only_discloses_fixed_reason_and_repo_locations(
    monkeypatch, capsys, isolated_cli, reason, expected,
):
    import json
    benchmark = isolated_cli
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

def _matched_receipt_fixture():
    digest = "synthetic-test"
    ordinary = {"corpus_digest": digest, "llm_executed": False, "cases": []}
    pair = {"corpus_digest": digest, "llm_executed": False,
            "same_write_blocked_synthetic_index": True, "coverage_profile": "four_source_stress", "cases": []}
    for case, truth in ((1, 4), (2, 2)):
        delivered = case == 1
        ordinary["cases"].append({"case": case, "A": {
            "report_delivered": delivered, "word_published": True,
            "report_input_sources": 5 if delivered else None,
            "false_positive_sources": 3 if delivered else None,
            "relevant_report_input_sources": 2 if delivered else None,
            "report_source_recall": .5 if delivered else None,
            "semantic_source_recall": None, "completed_rounds": None,
            "elapsed_ms": 10, "es_sdk_attempts": 1,
            "callbacks": {"data_agent": 2, "report": int(delivered), "router": 1, "synonyms": 1}}})
        row = {"case": case, "truth_documents": truth}
        for arm in ("B", "C"):
            success = delivered and arm == "C"
            supported = 4 if success else 2
            row[arm] = {"report_delivered": success,
                        "report_input_sources": supported if success else None,
                        "false_positive_sources": 0 if success else None,
                        "report_source_recall": 1.0 if success else None,
                        "coverage": {"semantic_sources": supported, "false_positive_sources": 0,
                                     "semantic_source_recall": supported / truth},
                        "completed_rounds": 2, "elapsed_ms": 20, "es_sdk_attempts": 5,
                        "callbacks": {"batch": int(arm == "C"), "planner": 1,
                                      "report": int(success), "scalar": 10 if arm == "B" else 0}}
        pair["cases"].append(row)
    return ordinary, pair


def test_matched_receipt_keeps_missing_and_different_measurement_scopes():
    from tools.sraf_retrieval_benchmark import matched_worker_receipt
    ordinary, pair = _matched_receipt_fixture()
    result = matched_worker_receipt(ordinary, pair)
    a, b, c = (result["arms"][key] for key in ("A", "B", "C"))
    assert result["truth_sources"] == 6 and result["full_abc_comparable"] is False
    assert a["word_publications"] == 2 and a["warning_only_word_publications"] == 1
    assert a["semantic"] is None and a["completed_rounds"] is None
    assert a["report_input"]["micro_precision"] == .4
    assert a["report_input"]["micro_recall_observed_cases"] == .5
    assert a["report_input"]["micro_recall_all_cases"] is None
    assert b["report_input"]["sources"] is None and b["report_input"]["micro_precision"] is None
    assert b["semantic"]["micro_recall"] == 4 / 6
    assert c["semantic"]["micro_recall"] == 1
    assert c["report_input"]["micro_recall_observed_cases"] == 1
    assert c["report_input"]["micro_recall_all_cases"] is None
    assert c["controlled_callbacks_by_role"]["batch"] == 2


@pytest.mark.parametrize("mutation", ["digest", "order", "duplicates", "impossible", "missing", "callback"])
def test_matched_receipt_rejects_inconsistent_observations(mutation):
    from tools.sraf_retrieval_benchmark import matched_worker_receipt
    ordinary, pair = _matched_receipt_fixture()
    if mutation == "digest":
        ordinary["corpus_digest"] = "other"
    elif mutation == "order":
        ordinary["cases"].reverse()
    elif mutation == "duplicates":
        ordinary["cases"][1]["case"] = pair["cases"][1]["case"] = 1
    elif mutation == "impossible":
        pair["cases"][0]["C"]["coverage"]["semantic_sources"] = 5
    elif mutation == "missing":
        pair["cases"][1]["B"]["report_input_sources"] = 0
    else:
        ordinary["cases"][0]["A"]["callbacks"]["report"] = 0
    with pytest.raises(ValueError, match="invalid_matched_worker_receipt"):
        matched_worker_receipt(ordinary, pair)



def test_controlled_preparation_responds_only_to_exact_query_side_prompts():
    import json
    from tools.sraf_benchmark_worker_pair import _preparation_response
    question = "請整理杉湖鎮的校舍修繕情形。"
    terms = ("杉湖鎮", "校舍", "修繕")
    keywords = "你是一個「通用查詢關鍵字萃取器」。"
    synonyms = "你是一個「文本檢索查詢關鍵詞同義詞擴充器」。"
    prompt = "使用者查詢如下：\n" + question
    stage, raw = _preparation_response(prompt, keywords, question=question, vocabulary=terms)
    assert stage == "keywords" and json.loads(raw) == list(terms)
    prompt2 = '查詢句子（query）：\n' + question + '\n\n核心關鍵詞（core_terms）：\n["杉湖鎮", "校舍", "修繕"]'
    assert _preparation_response(prompt2, synonyms, question=question, vocabulary=terms) == ("synonyms", "{}")
    for bad_prompt, bad_system in ((prompt+"extra", keywords), (prompt, synonyms),
                                   (prompt2+"extra", synonyms)):
        with pytest.raises(ValueError, match="invalid_worker_preparation_boundary"):
            _preparation_response(bad_prompt, bad_system, question=question, vocabulary=terms)


def test_prepared_worker_requires_challenge_suite():
    from tools.sraf_retrieval_benchmark import main
    with pytest.raises(SystemExit) as exc:
        main(["--run-isolated", "--prepared-worker"])
    assert exc.value.code == 2


def test_natural_admission_worker_requires_challenge_suite():
    from tools.sraf_retrieval_benchmark import main
    with pytest.raises(SystemExit) as exc:
        main(["--run-isolated", "--natural-admission-worker"])
    assert exc.value.code == 2


def test_natural_admission_probe_prompt_uses_existing_compiler_and_rejects_extra_scope():
    from api.services.sraf_deep_scope_policy import compile_deep_question, DeepQuestionUnsupported
    question = "請分析2025年9月10日，杉湖鎮校舍修繕的主要事件。"
    intent = compile_deep_question(question, ("sraf-benchmark-test",))
    assert intent.constraints.question == question
    assert intent.constraints.event_date.start == intent.constraints.event_date.end == "2025-09-10"
    assert intent.constraints.original_core_terms == ("杉湖鎮校舍修繕",)
    assert intent.target_aspects == ("主要事件",)
    assert intent.constraints.required_entities == ()
    with pytest.raises(DeepQuestionUnsupported):
        compile_deep_question(question + "\n只限其他索引", ("sraf-benchmark-test",))


def test_matched_receipt_invalid_reason_is_exact_allowlisted_string():
    from tools.sraf_retrieval_benchmark import matched_worker_receipt
    ordinary, pair = _matched_receipt_fixture()
    ordinary["corpus_digest"] = "other"
    with pytest.raises(ValueError) as exc:
        matched_worker_receipt(ordinary, pair)
    assert str(exc.value) == "invalid_matched_worker_receipt"



def test_natural_stress_requires_challenge_suite():
    from tools.sraf_retrieval_benchmark import main
    with pytest.raises(SystemExit) as exc:
        main(["--run-isolated", "--natural-stress-worker"])
    assert exc.value.code == 2


def test_natural_stress_requires_completed_adaptive_round_not_only_proposal():
    from tools.sraf_benchmark_worker_pair import _verify_natural_stress
    row = {"completed_rounds": 2, "completed_cooperative_rounds": 1,
           "callbacks": {"planner": 1}}
    _verify_natural_stress("independent_concepts", row)
    for key in ("completed_rounds", "completed_cooperative_rounds"):
        with pytest.raises(ValueError, match="worker_benchmark_multiround_not_observed"):
            _verify_natural_stress("independent_concepts", {**row, key: 0})
    with pytest.raises(ValueError, match="worker_benchmark_multiround_not_observed"):
        _verify_natural_stress("independent_concepts", {**row, "callbacks": {"planner": 0}})


def test_natural_stress_requires_safe_sparse_non_delivery():
    from tools.sraf_benchmark_worker_pair import _verify_natural_stress
    row = {"report_delivered": False, "terminal_reason": "NO_EXPECTED_GAIN",
           "coverage": {"missing_targets": 1}}
    _verify_natural_stress("sparse_truth", row)
    for changes in ({"report_delivered": True}, {"terminal_reason": "ERROR"},
                    {"coverage": {"missing_targets": 0}}):
        with pytest.raises(ValueError, match="invalid_worker_benchmark_sparse_stop"):
            _verify_natural_stress("sparse_truth", {**row, **changes})


def test_natural_multifacet_requires_challenge_suite():
    from tools.sraf_retrieval_benchmark import main
    with pytest.raises(SystemExit) as exc:
        main(["--run-isolated", "--natural-multifacet-worker"])
    assert exc.value.code == 2


def test_natural_multifacet_scope_preserves_distinct_aspect_order():
    from api.services.sraf_deep_scope_policy import compile_deep_question
    question = "請分析2025年8月9日，霧川區洪水封路的主要事件、政策措施。"
    intent = compile_deep_question(question, ("sraf-benchmark-test",))
    assert intent.target_aspects == ("主要事件", "政策措施")
    assert intent.constraints.question == question
    assert intent.constraints.original_core_terms == ("霧川區洪水封路",)


def test_multifacet_truth_is_distinct_and_date_bound():
    from types import SimpleNamespace
    from tools.sraf_benchmark_corpus import generate_corpus
    from tools.sraf_benchmark_worker_pair import _multifacet_truth
    docs, cases, _ = generate_corpus(100, 43, suite="challenge")
    case = cases[0]
    truth, assess = _multifacet_truth(case, docs)
    assert truth["政策措施"] < truth["主要事件"] == case.relevant
    assert len(truth["政策措施"]) == 4
    for doc in docs:
        identity = doc["uuid"]
        if identity not in case.relevant:
            continue
        text = doc["rawInfo"]["content"]
        for label, expected in truth.items():
            target = SimpleNamespace(kind="aspect", label=label)
            passage = SimpleNamespace(date_iso=case.date, text=text)
            assert assess(target, passage) == (identity in expected)
            assert not assess(target, SimpleNamespace(date_iso="2024-01-15", text=text))


def test_natural_matched_requires_challenge_suite():
    from tools.sraf_retrieval_benchmark import main
    with pytest.raises(SystemExit) as exc:
        main(["--run-isolated", "--natural-matched-worker"])
    assert exc.value.code == 2


def test_natural_matched_prompt_binding_rejects_mismatch_and_prebound_scope():
    import hashlib
    from copy import deepcopy
    from tools.sraf_benchmark_worker_pair import _natural_question_case, _verify_natural_matched_questions
    from tools.sraf_benchmark_corpus import generate_corpus
    _, cases, digest = generate_corpus(100, 43, suite="challenge")
    natural = [_natural_question_case(case) for case in cases]
    ordinary = {"cases": [], "corpus_digest": digest}
    pair = {"cases": [], "corpus_digest": digest}
    for case in natural:
        question_digest = hashlib.sha256(case.question.encode("utf-8")).hexdigest()
        base = {"question_digest": question_digest,
                "natural_admission": {"compiled_from_original_question": True}}
        ordinary["cases"].append({"case": case.ordinal, "A": {"question_digest": question_digest}})
        pair["cases"].append({"case": case.ordinal, "truth_documents": len(case.relevant),
            "B": deepcopy(base), "C": {**deepcopy(base), "preparation": {
                "executed_first_round_adopted": True}}})
    _verify_natural_matched_questions(ordinary, pair, natural)
    for mutation in ("digest", "scope", "order", "preparation"):
        bad = deepcopy(pair)
        if mutation == "digest":
            bad["cases"][0]["B"]["question_digest"] = "different"
        elif mutation == "scope":
            bad["cases"][0]["B"]["natural_admission"]["compiled_from_original_question"] = False
        elif mutation == "order":
            bad["cases"].reverse()
        else:
            bad["cases"][0]["B"]["preparation"] = {}
        with pytest.raises(ValueError, match="invalid_worker_natural_admission"):
            _verify_natural_matched_questions(ordinary, bad, natural)


def test_natural_http_requires_challenge_suite():
    from tools.sraf_retrieval_benchmark import main
    with pytest.raises(SystemExit) as exc:
        main(["--run-isolated", "--natural-http-worker"])
    assert exc.value.code == 2


def test_natural_http_requires_actual_natural_admission_and_advanced_worker():
    from tools.sraf_benchmark_worker_pair import run_controlled_prepared_worker
    for flags in ({"natural_admission": False}, {"natural_admission": True, "advanced": False}):
        with pytest.raises(ValueError, match="invalid_worker_natural_admission"):
            run_controlled_prepared_worker(None, None, (), (), "", http_admission=True, **flags)


@pytest.mark.parametrize("goal,expected", [
    ("broaden_source_discovery", "道路管制"),
    ("discover_alternative_vocabulary", "道路管制"),
    ("focus_missing_support", "淹水"),
    (None, "淹水"),
])
def test_controlled_guidance_policy_preserves_concept_partition(goal, expected):
    import json
    from types import SimpleNamespace
    from tools.sraf_benchmark_multiround import proposal_callback
    case = SimpleNamespace(entity="霧川區", core_terms=("洪水", "封路"),
                           expansion=("淹水", "道路管制"),
                           concept_groups=(("洪水", "淹水"), ("封路", "道路管制")))
    payload = {"prior_rounds": [{"search_terms": list(case.core_terms),
                                "missing_aspects": ["主要事件"]}],
               "cooperative_lexical_strategy": {"coverage_guidance_read_only": {"goal": goal}}}
    prompt = "data\n" + json.dumps(payload, ensure_ascii=False)
    fixed = json.loads(proposal_callback(case, cooperative=True)(prompt, system_prompt="test"))
    guided = json.loads(proposal_callback(case, cooperative=True, follow_guidance=True)(
        prompt, system_prompt="test"))
    assert fixed["optional_terms"] == ["洪水", "封路", "淹水"]
    assert guided["optional_terms"] == ["洪水", "封路", expected]
    assert guided["replacement_core_terms"] == ["霧川區"]
    assert guided["target_aspects"] == ["主要事件"]
    assert guided["replacement_term_groups"] == [
        ["霧川區"], ["洪水"] + (["淹水"] if expected == "淹水" else []),
        ["封路"] + (["道路管制"] if expected == "道路管制" else [])]


def test_handoff_rebuild_flag_rejects_unbounded_page():
    from tools.sraf_retrieval_benchmark import main
    with pytest.raises(SystemExit) as exc:
        main(["--run-isolated", "--handoff-rebuild", "--top-k", "33"])
    assert exc.value.code == 2


def test_handoff_benchmark_rejects_nonisolated_index_before_io():
    from tools.sraf_benchmark_handoff import compare_rebuild
    class Forbidden:
        def search(self, **kwargs):
            pytest.fail("nonisolated search must not execute")
    _, cases, _ = generate_corpus(100, 42)
    with pytest.raises(ValueError, match="handoff_benchmark_scope"):
        compare_rebuild(Forbidden(), "news_test", cases[0], set(), 10)


@pytest.mark.parametrize("case", ["tie", "live_dominates", "later", "single_target", "exhausted"])
def test_initial_gap_real_es_callback_uses_only_query_vocabulary_and_current_deficits(case):
    import json
    from tools.sraf_benchmark_initial_gap import gap_proposal

    entity, core, expansion = "霧川區", ("洪水", "封路"), ("淹水", "道路管制")
    aspect = " ".join(core)
    missing = [entity, aspect] if case != "single_target" else [entity]
    deficits = [(2, 2), (2, 2)] if case != "live_dominates" else [(3, 3), (1, 1)]
    history = [{"search_terms": list(core), "missing_aspects": missing}]
    if case == "later":
        history.insert(0, {"search_terms": list(core), "missing_aspects": missing})
    if case == "exhausted":
        history[0]["search_terms"].extend(expansion)
    payload = {"prior_rounds": history, "arc_advisory_read_only": {
        "missing_aspect_deficits": [{"missing_aspect_position": i,
                                     "additional_evidence_needed": deficits[i][0],
                                     "additional_distinct_sources_needed": deficits[i][1]}
                                    for i in range(len(missing))]}}
    receipts = [[], []]
    output = [json.loads(gap_proposal(entity, core, expansion, enabled=enabled,
                                     receipt=receipt)("data\n" + json.dumps(payload),
                                                      system_prompt="test"))
              for enabled, receipt in zip((False, True), receipts)]
    if case == "tie":
        assert output[0]["optional_terms"] == [expansion[0]]
        assert output[1]["optional_terms"] == [expansion[1]]
        assert receipts[1][0]["ordering_changed"] is True
    elif case == "exhausted":
        assert output[0] == output[1] == {"action": "stop", "reason_code": "NO_EXPECTED_GAIN",
                                         "optional_terms": [], "target_aspects": []}
    else:
        assert output[0] == output[1]
        assert output[0]["optional_terms"] == [expansion[0]]
        assert receipts[1][0]["ordering_changed"] is False


def test_initial_gap_pair_cli_is_explicit(monkeypatch, capsys, isolated_cli):
    benchmark = isolated_cli
    observed = []
    def run(*args, **kwargs):
        observed.append(kwargs)
        return {}
    monkeypatch.setattr(benchmark, "run", run)
    assert benchmark.main(["--run-isolated"]) == 0
    assert benchmark.main(["--run-isolated", "--initial-gap-pair"]) == 0
    assert [o["initial_gap_pair"] for o in observed] == [False, True]
    capsys.readouterr()


@pytest.mark.parametrize("independent", [False, True])
def test_cooperative_gap_prior_preserves_concept_groups_and_cumulative_vocabulary(independent):
    import json
    from tools.sraf_benchmark_initial_gap import gap_proposal

    entity, core, expansion = "霧川區", ("洪水", "封路"), ("淹水", "道路管制")
    facet = " ".join(core)
    groups = tuple(zip(core, expansion)) if independent else ()
    def execute(enabled):
        receipt = []
        callback = gap_proposal(entity, core, expansion, enabled=enabled, receipt=receipt,
                                cooperative=True, concept_groups=groups)
        history = [{"search_terms": list(core), "missing_aspects": [entity, facet]}]
        def call():
            payload = {"prior_rounds": history, "arc_advisory_read_only": {
                "missing_aspect_deficits": [
                    {"missing_aspect_position": i, "additional_evidence_needed": 2,
                     "additional_distinct_sources_needed": 2} for i in range(2)]}}
            return json.loads(callback("history\n" + json.dumps(payload), system_prompt="test"))
        first = call()
        history.append({"search_terms": first["replacement_core_terms"] + first["optional_terms"],
                        "missing_aspects": [entity, facet]})
        second = call()
        history.append({"search_terms": second["replacement_core_terms"] + second["optional_terms"],
                        "missing_aspects": [entity, facet]})
        assert call()["action"] == "stop"
        assert first["replacement_core_terms"] == second["replacement_core_terms"] == [entity]
        assert first["optional_terms"] == [*core, expansion[int(enabled)]]
        assert second["optional_terms"] == [*core, *expansion]
        assert first["target_aspects"] == [facet if enabled else entity]
        if independent:
            expected = [[entity], [core[0]], [core[1]]]
            expected[1 + int(enabled)].append(expansion[int(enabled)])
            assert first["replacement_term_groups"] == expected
            assert second["replacement_term_groups"] == [[entity], *map(list, groups)]
        else:
            assert first["replacement_term_groups"] == [[entity], first["optional_terms"]]
            assert second["replacement_term_groups"] == [[entity], second["optional_terms"]]
        assert receipt[0]["ordering_changed"] is enabled
        assert not receipt[1]["ordering_changed"]
        return second["replacement_term_groups"]
    assert execute(False) == execute(True)


def test_cooperative_gap_pair_cli_is_explicit(monkeypatch, capsys, isolated_cli):
    benchmark = isolated_cli
    observed = []
    def run(*args, **kwargs):
        observed.append(kwargs)
        return {}
    monkeypatch.setattr(benchmark, "run", run)
    assert benchmark.main(["--run-isolated"]) == 0
    assert benchmark.main(["--run-isolated", "--cooperative-gap-pair"]) == 0
    assert [(o["initial_gap_pair"], o["cooperative_gap_pair"]) for o in observed] == [
        (False, False), (False, True)]
    capsys.readouterr()


def test_ordinary_pit_multipassage_fixture_is_separate_and_truth_is_outside_index():
    from tools.sraf_benchmark_ordinary_pit import generate_ordinary_pit_fixture, SCENARIOS
    docs, cases, digest = generate_ordinary_pit_fixture()
    assert (docs, cases, digest) == generate_ordinary_pit_fixture()
    assert tuple(c.scenario for c in cases) == SCENARIOS
    by_id = {d["uuid"]: d for d in docs}
    assert len(by_id) == len(docs)
    for c in cases:
        assert c.question.startswith("主題：" + c.entity + "\n")
        assert not c.ids & c.wrong
        for identity in c.ids | c.wrong:
            block = by_id[identity]["multidim_event_json"][0]
            assert block["article_date_iso"] == c.date
            assert (block["Event"][0]["time_iso"] == c.date) == (identity in c.ids)
            assert 1 <= len(block["evidence_snippets"]) <= 3
            for snippet in block["evidence_snippets"]:
                assert set(snippet) == {"text", "source_id", "paragraph_id", "event_ids"}
                assert snippet["source_id"] == identity
                if identity in c.ids:
                    assert c.truth[snippet["text"]][0] == identity
        assert any(len(by_id[i]["multidim_event_json"][0]["evidence_snippets"]) > 1
                   for i in c.ids)


def test_ordinary_pit_pair_same_planner_uses_only_observed_hint():
    import json
    from tools.sraf_benchmark_ordinary_pit import _proposal
    receipts = []
    call = _proposal(receipts)
    history = [{"search_terms": ["政策", "出口管制"], "missing_aspects": ["附帶影響", "出口管制"]}]
    payload = {"prior_rounds": history}
    def propose():
        return json.loads(call("data\n" + json.dumps(payload), system_prompt="test"))
    assert propose()["target_aspects"] == ["附帶影響"]
    payload["ordinary_gain_advisory_read_only"] = {
        "scope": "retained_slice_not_request_wide", "preferred_missing_aspects": ["出口管制"],
        "goal": "focus_remaining_support"}
    assert propose()["optional_terms"] == ["出口許可"]
    payload["ordinary_gain_advisory_read_only"]["goal"] = "try_alternative_terms"
    assert propose()["optional_terms"] == ["貿易限制"]
    assert [r["chosen_position"] for r in receipts] == [0, 1, 1]
    payload["ordinary_gain_advisory_read_only"]["preferred_missing_aspects"] = ["政策"]
    with pytest.raises(ValueError, match="ordinary_pit_hint_mismatch"):
        propose()


def test_ordinary_lexical_fixture_keeps_v1_and_has_distinct_positive_negative_truth():
    from tools.sraf_benchmark_ordinary_pit import (
        generate_ordinary_pit_fixture, generate_ordinary_lexical_fixture,
    )
    original, _, digest = generate_ordinary_pit_fixture()
    docs, cases, lexical_digest = generate_ordinary_lexical_fixture()
    assert digest == "89124e0cf158074988e9cb2b414b4f1f7870c836eb25a5b3683e8dc4b489166a"
    assert (docs, cases, lexical_digest) == generate_ordinary_lexical_fixture()
    assert lexical_digest != digest
    assert len({d["uuid"] for d in docs}) == len(docs)
    assert all(d in original for d in docs if not d["uuid"].startswith("ordinary-lexical-"))
    assert [c.scenario for c in cases] == ["lexical_opportunity", "lexical_negative"]
    for case in cases:
        new = [(t, labels) for t, (identity, labels) in case.truth.items()
               if identity.startswith("ordinary-lexical-")]
        assert len(new) == 2
        assert all("政策" not in t and "出口管制" not in t for t, _ in new)
        assert all((labels[3] == "supports") == (case.scenario == "lexical_opportunity")
                   for _, labels in new)
        assert len([i for i in case.wrong if i.startswith("ordinary-lexical-")]) == 2


def test_ordinary_lexical_identity_metrics_distinguish_equal_count_substitution():
    from tools.sraf_benchmark_ordinary_pit import _pair_identity_metrics
    def arm(second):
        return {"complete": True, "first_sources": frozenset({"a"}),
                "final_sources": frozenset({"a", second}),
                "first_support": (frozenset({("e1", "a")}),),
                "final_support": (frozenset({("e1", "a"), ("e2", second)}),)}
    result = _pair_identity_metrics(arm("b"), arm("c"))
    assert result["first_source_parity"] and result["first_canonical_pair_parity"]
    assert not result["final_source_parity"] and not result["final_canonical_pair_parity"]
    assert result["candidate"]["returned_sources"] == {
        "first": 1, "final": 2, "new_after_first": 1, "only_this_arm_final": 1}
    assert result["candidate"]["per_target_canonical_pairs"][0]["only_this_arm_final"] == 1
    assert _pair_identity_metrics(arm("b"), {"complete": False}) is None



def test_lexical_stage_counts_distinguish_parser_loss_and_semantic_rejection():
    from tools.sraf_benchmark_ordinary_pit import _stage_counts
    a, b, c, d = (("s1", "t1"), ("s2", "t2"), ("s3", "t3"), ("s4", "t4"))
    result = _stage_counts({a, b, c, d}, {a, b, c, d}, {b, c, d}, {c, d}, {d}, {"s4"})
    assert result == {
        "authored": 4, "returned_exact_source_text": 4,
        "parser_replay_exact_source_text": 3,
        "actual_semantic_exact_text_assessed": 2,
        "actual_semantic_exact_text_approved": 1,
        "final_supported_authored_sources": 1,
        "returned_not_parsed": 1, "parsed_not_assessed": 1,
        "assessed_not_approved": 1,
    }
    assert all(value == 0 for value in _stage_counts(set(), {a}, {a}, {a}, {a}, {"s1"}).values())


def test_lexical_group_variants_preserve_anchor_and_distinguish_missing_axis():
    from agent.es.evidence_core.topic_match import match_topic
    from tools.sraf_benchmark_ordinary_pit import _lexical_group_variants
    groups = dict(_lexical_group_variants("青岬區"))
    text = "青岬區出口許可：設備申請遭駁回。"
    assert not match_topic(text, "", "", groups["original"])[0]
    assert not match_topic(text, "", "", groups["grouped_aliases"])[0]
    assert match_topic(text, "", "", groups["entity_export_facet"])[0]
    assert match_topic("青岬區出口許可課程預告", "", "", groups["entity_export_facet"])[0]
    assert not match_topic("別區出口許可", "", "", groups["entity_export_facet"])[0]


def test_lexical_group_counterfactual_uses_existing_builder_without_commit(monkeypatch):
    from tools.sraf_benchmark_ordinary_pit import (
        _ENV, _lexical_group_counterfactual, generate_ordinary_lexical_fixture,
    )
    for key, value in _ENV.items():
        monkeypatch.setenv(key, value)
    docs, cases, _ = generate_ordinary_lexical_fixture()
    for case in cases:
        # Unit-only synthetic source rows; hosted benchmark uses actual PIT hits.
        hits = [{"_id": d["uuid"], "_index": "fixture", "_source": d}
                for d in docs if d["uuid"] in case.ids]
        result = _lexical_group_counterfactual(case, hits, "fixture")
        assert result["ledger_committed"] is False
        assert result["actual_provider_calls"] == 0
        for variant in result["variants"].values():
            assert variant["lexical_positive"]["canonical"] <= variant["lexical_positive"]["authored"]
            assert variant["lexical_negative"]["canonical"] <= variant["lexical_negative"]["authored"]
        expected = "lexical_positive" if case.scenario == "lexical_opportunity" else "lexical_negative"
        assert result["variants"]["original"][expected]["date_eligible"] == 2
        assert result["variants"]["original"][expected]["strict_topic_eligible"] == 0
        assert result["variants"]["grouped_aliases"][expected]["strict_topic_eligible"] == 0
        assert result["variants"]["entity_export_facet"][expected]["strict_topic_eligible"] == 2


def test_lexical_facet_semantic_pair_uses_actual_binding_and_rejects_negative(monkeypatch):
    from agent.adaptive_retrieval.private_semantic_binding import PrivateSemanticBindingError
    from tools.sraf_benchmark_ordinary_pit import (
        _ENV, _lexical_facet_semantic_pair, generate_ordinary_lexical_fixture,
    )
    for key, value in _ENV.items():
        monkeypatch.setenv(key, value)
    docs, cases, _ = generate_ordinary_lexical_fixture()
    for case in cases:
        hits = [{"_id": d["uuid"], "_index": "fixture", "_source": d}
                for d in docs if d["uuid"] in case.ids]
        result = _lexical_facet_semantic_pair(case, hits, "fixture")
        assert result["ledger_committed"] is False
        assert result["request_wide_attested"] is False
        assert result["actual_provider_calls"] == 0
        assert result["new_candidate_pairs"] == (
            result["new_both_approved_pairs"] + result["new_rejected_pairs"])
        assert all(v["scalar_callbacks"] == v["canonical_pairs"] * 2 <= 16
                   for v in result["variants"].values())
        if case.scenario == "lexical_negative":
            assert result["new_rejected_pairs"] >= 2
        with pytest.raises(PrivateSemanticBindingError):
            _lexical_facet_semantic_pair(case, hits, "fixture", max_checks=1)



def test_offline_verdict_key_binds_exact_private_inputs():
    from dataclasses import replace
    from agent.adaptive_retrieval.evidence_ledger import PrivateCanonicalEvidence
    from agent.adaptive_retrieval.coverage_evaluator import CoverageTarget
    from tools.sraf_benchmark_ordinary_pit import _offline_verdict_key
    scope = object()
    target = CoverageTarget("aspect", "出口管制")
    passage = PrivateCanonicalEvidence(text="fixture", date_iso="2025-11-11",
                                       matched_event_times=(), event_ids=("E1",))
    pair = ("e", "s")
    key = _offline_verdict_key(scope, target, passage, pair)
    assert key != _offline_verdict_key(object(), target, passage, pair)
    assert key != _offline_verdict_key(scope, CoverageTarget("aspect", "政策"), passage, pair)
    assert key != _offline_verdict_key(scope, target, replace(passage, text="changed"), pair)
    assert key != _offline_verdict_key(scope, target, replace(passage, date_iso="2025-11-12"), pair)
    assert key != _offline_verdict_key(scope, target, replace(passage, event_ids=("E2",)), pair)
    assert key != _offline_verdict_key(scope, target, passage, ("e", "other"))


def test_offline_facet_reuse_matches_full_grant_and_counts_rechecks(monkeypatch):
    from tools.sraf_benchmark_ordinary_pit import (
        _ENV, _lexical_facet_semantic_pair, generate_ordinary_lexical_fixture,
    )
    for key, value in _ENV.items():
        monkeypatch.setenv(key, value)
    docs, cases, _ = generate_ordinary_lexical_fixture()
    for case in cases:
        hits = [{"_id": d["uuid"], "_index": "fixture", "_source": d}
                for d in docs if d["uuid"] in case.ids]
        result = _lexical_facet_semantic_pair(case, hits, "fixture")
        reuse = result["verdict_reuse"]
        assert reuse["full_witness_identity_parity"] and reuse["full_canonical_pair_parity"]
        assert reuse["binding_callbacks"] == result["variants"]["entity_export_facet"]["scalar_callbacks"]
        assert reuse["binding_callbacks"] == reuse["fresh_controlled_verdicts"] + reuse["reused_controlled_verdicts"]
        assert reuse["reused_controlled_verdicts"] > 0
        assert reuse["original_plus_full_facet_controlled_verdicts"] - reuse["original_plus_reuse_facet_controlled_verdicts"] == reuse["reused_controlled_verdicts"]


def test_offline_facet_prefix_stops_only_on_distinct_minima_or_budget():
    from tools.sraf_benchmark_ordinary_pit import _offline_facet_prefix
    a, b, c = ("e1", "s1"), ("e2", "s1"), ("e3", "s2")
    calls = []
    def assess(pair):
        calls.append(pair)
        return True
    approved, tested, rejected, pending, reason = _offline_facet_prefix(
        {a}, {b, c}, assess, min_evidence=2, min_sources=2, max_pairs=2)
    assert calls == [c] and approved == {a, c}
    assert tested == {c} and not rejected and pending == {b}
    assert reason == "MINIMUM_MET"
    calls.clear()
    assert _offline_facet_prefix(
        {a, c}, {b}, assess, min_evidence=2, min_sources=2, max_pairs=1)[-1] == "MINIMUM_MET"
    assert not calls
    assert _offline_facet_prefix(
        {a}, {b}, assess, min_evidence=2, min_sources=2, max_pairs=1)[-1] == "CANDIDATES_EXHAUSTED"
    assert _offline_facet_prefix(
        set(), {a, b, c}, assess, min_evidence=2, min_sources=2, max_pairs=1)[-1] == "PAIR_CAP"


def test_offline_facet_prefix_negative_and_unassessed_are_distinct():
    from tools.sraf_benchmark_ordinary_pit import _offline_facet_prefix
    a, b, c = ("e1", "s1"), ("e2", "s2"), ("e3", "s3")
    approved, tested, rejected, pending, reason = _offline_facet_prefix(
        set(), {a, b, c}, lambda pair: False,
        min_evidence=2, min_sources=1, max_pairs=1)
    assert not approved and tested == rejected == {a}
    assert pending == {b, c} and reason == "PAIR_CAP"


def test_offline_facet_stop_reports_forgone_support_and_minimum_parity(monkeypatch):
    from tools.sraf_benchmark_ordinary_pit import (
        _ENV, _lexical_facet_semantic_pair, generate_ordinary_lexical_fixture,
    )
    for key, value in _ENV.items():
        monkeypatch.setenv(key, value)
    docs, cases, _ = generate_ordinary_lexical_fixture()
    for case in cases:
        hits = [{"_id": d["uuid"], "_index": "fixture", "_source": d}
                for d in docs if d["uuid"] in case.ids]
        result = _lexical_facet_semantic_pair(case, hits, "fixture")
        for name, stop in result["deficit_stop_replay"].items():
            assert stop["new_pairs_tested"] + stop["new_pairs_unassessed"] == stop["new_pairs_available"]
            assert stop["new_pairs_rejected"] + stop["new_pairs_approved"] == stop["new_pairs_tested"]
            assert stop["fresh_controlled_checks"] == 2 * stop["new_pairs_tested"] <= 2 * stop["pair_cap"]
            assert stop["unassessed_pairs_positive_in_reference"] + stop["new_pairs_approved"] == result["new_both_approved_pairs"]
            if name != "one_pair_budget":
                assert stop["minimum_attainment_parity"]
            assert stop["baseline_support_preserved"] and not stop["ledger_committed"]


def test_lexical_policy_tradeoffs_counts_cases_once_and_rejects_unmatched(monkeypatch):
    from copy import deepcopy
    from tools.sraf_benchmark_ordinary_pit import (
        _ENV, _lexical_facet_semantic_pair, _lexical_policy_tradeoffs,
        generate_ordinary_lexical_fixture,
    )
    for key, value in _ENV.items():
        monkeypatch.setenv(key, value)
    docs, cases, _ = generate_ordinary_lexical_fixture()
    receipts = []
    for case in cases:
        hits = [{"_id": d["uuid"], "_index": "fixture", "_source": d}
                for d in docs if d["uuid"] in case.ids]
        result = _lexical_facet_semantic_pair(case, hits, "fixture")
        receipts.append({"scenario": case.scenario, "comparable": True,
                         "facet_semantic_pair": {"baseline": result, "candidate": deepcopy(result)}})
    summary = _lexical_policy_tradeoffs(receipts)
    assert summary["case_count"] == 2
    assert not summary["actual_llm_quality_measured"] and not summary["production_ready"]
    policies = summary["policies"]
    assert policies["full_replay"]["total_controlled_checks"] == 40
    assert policies["exact_reuse"]["total_controlled_checks"] == 28
    assert policies["exact_reuse"]["forgone_reference_positive_pairs"] == 0
    for key in ("one_source", "two_sources", "one_pair_budget"):
        row = policies[key]
        assert row["new_approved_pairs"] + row["forgone_reference_positive_pairs"] == summary["reference_new_positive_pairs"]
    assert _lexical_policy_tradeoffs(receipts[:1]) is None
    receipts[0]["facet_semantic_pair"]["candidate"]["new_candidate_pairs"] += 1
    assert _lexical_policy_tradeoffs(receipts) is None


def test_bound_facet_review_evaluate_rebinds_and_emits_only_aggregates(tmp_path, capsys):
    import json
    from copy import deepcopy
    from agent.es.evidence_core.arc_facet_review_packet import (
        main, prepare_review_packet, apply_review_labels, evaluate_review_packet,
    )
    from agent.es.evidence_core.arc_facet_annotation_cli import evaluate_annotation
    from agent.es.evidence_core.arc_resource_eval import METRICS
    policy = dict(minimum_cases=1, min_full_precision_delta_bps=0,
                  min_top20_precision_delta_bps=0, min_net_relevant_gain=0,
                  max_elapsed_increase_ms=0, max_es_call_increase=0,
                  max_llm_call_increase=0, max_prompt_token_increase=0,
                  max_completion_token_increase=0)
    private = "private-fixture-passage-never-echo"
    report = {
        "question": "private-fixture-question",
        "evidence_usage": {"schema": "sraf_report_evidence_usage_v1",
                           "llm_skipped_incomplete": False, "llm_input": 1},
        "citations": [{"uuid": "private-fixture-source", "source_id": "private-fixture-source",
                       "text": private, "ref_no": 1, "snippet_index": 1,
                       "date_iso": "2025-11-11", "date_precision": "day"}],
    }
    measured = {"status": "completed", **dict.fromkeys(METRICS, 1)}
    source = {"facet_names": [["private-fixture-facet"]],
              "reports": {"policy": policy, "cases": [{
                  "facet_count": 1, "min_evidence": 1, "min_sources": 1,
                  "baseline": report, "candidate": deepcopy(report),
                  "resources": {"baseline": measured, "candidate": dict(measured)},
              }]}}
    packet = prepare_review_packet(source)
    assert packet is not None
    packet["cases"][0]["rows"][0].update(gold="relevant", direct_anchor=True,
                                       strong=True, facet_gold=["supports"])
    expected = evaluate_annotation(apply_review_labels(source, packet))
    assert expected is not None and expected["production_authorized"] is False
    assert evaluate_review_packet(source, packet) == expected
    source_file, label_file = tmp_path / "source.json", tmp_path / "labels.json"
    source_file.write_text(json.dumps(source), encoding="utf-8")
    label_file.write_text(json.dumps(packet), encoding="utf-8")
    assert main(["evaluate", str(source_file), str(label_file)]) == 0
    out = capsys.readouterr()
    assert json.loads(out.out) == {"status": "EVALUATED_OFFLINE", "result": expected}
    assert "private-fixture" not in out.out and not out.err
    assert set(tmp_path.iterdir()) == {source_file, label_file}
    changed = deepcopy(source)
    changed["reports"]["cases"][0]["resources"]["candidate"]["llm_calls"] = 2
    assert evaluate_review_packet(changed, packet) is None
    for key, value in (("text", "modified"), ("facet_gold", [None]), ("ordinal", 2)):
        invalid = deepcopy(packet)
        invalid["cases"][0]["rows"][0][key] = value
        label_file.write_text(json.dumps(invalid), encoding="utf-8")
        assert main(["evaluate", str(source_file), str(label_file)]) == 2
        out = capsys.readouterr()
        assert not out.out and json.loads(out.err) == {"status": "INVALID_OR_UNREADABLE_REVIEW_INPUT"}
        assert "private-fixture" not in out.err


def test_fixed_candidate_trace_pinpoints_core_synonym_and_admin_axis_differences(monkeypatch, caplog):
    """Freeze candidates and truth while varying only the query-side terms."""
    import json

    from agent.es import query_terms
    from agent.tools_es import search_news
    from tools.sraf_retrieval_benchmark import metrics

    def hit(identity, text, date="2026-08-04"):
        return {
            "_index": "fixture-index", "_id": identity,
            "_source": {
                "uuid": identity, "communication": {"subject": "fixture heading"},
                "multidim_event_json": [{
                    "article_date_iso": "2026-08-04",
                    "Event": [{"event_id": "fixture-event", "time_iso": date, "time_precision": "day"}],
                    "Event_Timeline": [],
                    "evidence_snippets": [{"text": text, "event_ids": ["fixture-event"]}],
                }],
            },
        }

    rows = [
        hit("fixture-good", "AZ17 dock calibration reviewdesk"),
        hit("fixture-alias", "AZ17 wharf calibration"),
        hit("fixture-admin", "AZ17 dock reviewdesk"),
        hit("fixture-other", "BZ29 dock calibration"),
        hit("fixture-wrong-date", "AZ17 dock calibration reviewdesk", date="2026-08-05"),
    ]
    sent = []

    def search(body, **_):
        sent.append(body)
        return {"hits": {"total": {"value": len(rows), "relation": "eq"}, "hits": rows},
                "timed_out": False}

    for member in ("SRAF_EVIDENCE_RESCUE", "SRAF_EVIDENCE_SOURCE_REFILL",
                   "SRAF_ARC_ES_FREQUENCY", "SRAF_ARC_STRATEGY", "SRAF_ARC_RELAX",
                   "SRAF_ARC_LLM_PRIORITY"):
        monkeypatch.delenv(member, raising=False)
    monkeypatch.setenv("SRAF_EVIDENCE_TRACE", "1")
    monkeypatch.delenv("SRAF_ARC_MODE", raising=False)
    monkeypatch.setenv("SRAF_ARC_GROUP_FREQUENCY", "shadow")
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    monkeypatch.setattr(search_news, "_safe_es_search", search)
    monkeypatch.setattr(search_news, "resolve_index", lambda _: "fixture-index")
    monkeypatch.setattr(query_terms, "extract_manual_terms_from_query", lambda _: [])
    monkeypatch.setattr(query_terms, "expand_manual_terms", lambda _: [])
    aliases = {}
    monkeypatch.setattr(query_terms, "expand_synonyms_grouped_llm", lambda *_: aliases)
    truth = {"fixture-good", "fixture-alias"}

    def run(core, expected):
        caplog.clear()
        result = search_news.ESSearchNews().forward(
            query=f"核心關鍵詞組如下：{core}", size=5,
            date_from="2026-08-04", date_to="2026-08-04",
        )
        selected = [row["uuid"] for row in result["evidence_snippets"]]
        assert set(selected) == expected
        stages = {
            row["stage"]: row for record in caplog.records
            if record.message.startswith("SRAF_EVIDENCE_STAGE_TRACE=")
            for row in [json.loads(record.message.split("=", 1)[1])]
        }
        builder, = [json.loads(r.message.split("=", 1)[1]) for r in caplog.records
                    if r.message.startswith("SRAF_EVIDENCE_TRACE=")]
        frequency, = [json.loads(r.message.split("=", 1)[1]) for r in caplog.records
                      if r.message.startswith("SRAF_ARC_GROUP_FREQUENCY=")]
        assert stages["primary_es"]["counts"]["returned_hits"] == len(rows)
        assert stages["search_result"]["counts"]["output_evidence"] == len(selected)
        assert stages["search_plan"]["flags"]["explicit_date"] is True
        assert stages["term_preparation"]["reason"] == "explicit_core"
        assert builder["counters"]["strict.date_unmatched"] == 1
        assert builder["counters"]["adaptive_3to2.status.disabled"] == 1
        assert builder["counters"]["legacy.skipped_existing_evidence"] == 1
        assert builder["counters"]["legacy.relax_attempts"] == 0
        assert frequency["builder_trace_id"] == builder["trace_id"]
        assert frequency["search_trace_id"] == stages["primary_es"]["search_trace_id"]
        assert frequency["eligible_hits"] == len(rows) - 1
        records = json.dumps([*stages.values(), builder, frequency])
        assert all(value not in records for value in
                   ("AZ17", "BZ29", "reviewdesk", "fixture-index", "fixture-event", "2026-08-04"))
        return metrics(selected, truth), frequency

    baseline, frequency = run("AZ17、dock、calibration", {"fixture-good"})
    assert baseline["recall"] == 0.5  # one valid result doesn't invoke legacy zero-only fallback
    assert len(frequency["groups"]) == 3
    aliases = {"dock": ["wharf"]}
    exact_alias, _ = run("AZ17、dock、calibration", truth)
    assert exact_alias["recall"] == 1.0
    aliases = {}
    wrong_entity, _ = run("BZ29、dock、calibration", {"fixture-other"})
    assert wrong_entity["relevant_returned"] == 0
    administrative, frequency = run("AZ17、dock、reviewdesk", {"fixture-good", "fixture-admin"})
    assert administrative["precision"] == 0.5
    assert [g["sample_hit_frequency"] for g in frequency["groups"]] == [3, 3, 2]
    assert len(sent) == 4  # Trace and local frequency never add an ES request.
    assert all("2026-08-04" in json.dumps(body) for body in sent)
    assert "wharf" not in json.dumps(sent[0]) and "wharf" in json.dumps(sent[1])
    assert "BZ29" in json.dumps(sent[2]) and "reviewdesk" in json.dumps(sent[3])
