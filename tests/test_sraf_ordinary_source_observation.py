"""Regression for request-local ordinary ES identity observation."""
from dataclasses import FrozenInstanceError

import pytest

from agent.es.ordinary_scope_receipt import OrdinaryScopeCapture


def capture(**kwargs):
    c = OrdinaryScopeCapture(**kwargs)
    c.begin_tool("ESSearchNews.forward", acceptance=False)
    c.declare_search(index="news_test", date_from=None, date_to=None,
                     core_terms=["test"], body={"query": {"match_all": {}}},
                     manual=False, must_high_value=False, must_selected=False,
                     raw_query="test")
    return c


def page(c, ids=(), **overrides):
    response = {"timed_out": False, "_shards": {"failed": 0},
                "hits": {"hits": [{"_index": "news_test", "_id": i} for i in ids]}}
    response.update(overrides)
    c.observe_transport(index="news_test", body={"query": {"match_all": {}}},
                        real_client=True, response=response)


def finish(c):
    c.end_tool(success=True)
    assert c.seal() is not None
    return c.source_observation()


def test_private_observation_deduplicates_and_is_immutable():
    c = capture()
    assert c.source_observation() is None
    page(c, ["a", "b"])
    page(c, ["a", "c"])
    result = finish(c)
    assert result.sources == (("news_test", "a"), ("news_test", "b"), ("news_test", "c"))
    assert (result.observed_rows, result.observed_transports) == (4, 2)
    assert "news_test" not in repr(result)
    with pytest.raises(FrozenInstanceError):
        result.observed_rows = 5


def test_observed_empty_is_not_missing():
    c = capture()
    page(c)
    assert finish(c).sources == ()


@pytest.mark.parametrize("bad", [
    {"timed_out": True}, {"timed_out": None}, {"_shards": {"failed": 1}},
    {"_shards": {"failed": False}}, {"terminated_early": True},
    {"hits": {"hits": [{"_index": "other", "_id": "a"}]}},
    {"hits": {"hits": [{"_index": "news_test"}]}},
    {"hits": {"hits": [{"_index": "news_test", "_id": "x" * 513}]}},
    {"hits": {"hits": [{"_index": "news_test", "_id": "bad\n"}]}},
])
def test_bad_source_provenance_does_not_change_existing_scope(bad):
    c = capture()
    page(c, ["first"])
    page(c, **bad)
    page(c, ["last"])
    assert finish(c) is None


def test_caps_never_return_partial_inventory():
    c = capture()
    page(c, [str(i) for i in range(129)])
    assert finish(c) is None
    c = capture()
    page(c, ["same"] * 512)
    page(c, ["same"])
    assert finish(c) is None


def test_wrong_scope_and_failed_tool_invalidate():
    c = capture()
    page(c, ["a"])
    c.end_tool(success=False)
    assert c.seal() is None
    assert c.source_observation() is None
    c = capture()
    page(c, ["a"])
    c.invalidate()
    c.end_tool(success=True)
    assert c.seal() is None
    assert c.source_observation() is None


def test_separate_turns_cannot_share_observation():
    one, two = capture(), capture()
    page(one, ["one"])
    page(two, ["two"])
    assert finish(one).sources == (("news_test", "one"),)
    assert finish(two).sources == (("news_test", "two"),)


def observed_hits(c, hits):
    page(c, hits={"hits": hits})


def finish_evidence(c, tool_rows, report_rows):
    c.observe_tool_evidence(tool_rows)
    c.end_tool(success=True)
    c.observe_report_evidence(report_rows)
    assert c.seal() is not None
    return c.evidence_observation()


def row(text="original", ordinal=0, block=0):
    return {"uuid": "shared-uuid", "text": text,
            "__sraf_source_hit_ordinal": ordinal, "__sraf_block_index": block}


def test_actual_builder_witness_and_unchanged_public_projection(monkeypatch):
    from agent.es.ordinary_scope_receipt import bind_ordinary_scope_capture
    from test_sraf_topic_shadow import _hit, _build

    for flag in ("SRAF_TOPIC_MATCH_ADAPTIVE", "SRAF_EVIDENCE_RESCUE",
                 "SRAF_EVIDENCE_SOURCE_REFILL", "SRAF_EVIDENCE_SHARED_SOURCE_BUDGET",
                 "SRAF_EVIDENCE_VALID_FAIR_BUDGET", "SRAF_EVIDENCE_TRACE"):
        monkeypatch.delenv(flag, raising=False)
    hit = _hit()
    baseline = _build([hit])
    c = capture()
    observed_hits(c, [hit])
    with bind_ordinary_scope_capture(c):
        actual = _build([hit])
    assert actual == baseline
    assert len(actual[1]) == 1
    assert "__sraf_source_hit_ordinal" not in actual[1][0]
    result = finish_evidence(c, actual[1], actual[1])
    assert len(result.builder) == len(result.tool_selected) == len(result.report_incoming) == 1
    witness = result.report_incoming[0]
    assert (witness.index, witness.document_id, witness.block_index) == (
        "news_test", "PRIVATE-ES-ID", 0)
    assert len(witness.row_digest) == 64
    assert "PRIVATE" not in repr(result)


def test_exact_three_tiers_and_same_uuid_distinct_sources():
    c = capture()
    hits = [{"_index": "news_test", "_id": "a"}, {"_index": "news_test", "_id": "b"}]
    observed_hits(c, hits)
    rows = [row("first", 0), row("second", 1)]
    c.observe_builder(hits, rows)
    result = finish_evidence(c, rows, [rows[1]])
    assert [w.document_id for w in result.builder] == ["a", "b"]
    assert [w.document_id for w in result.tool_selected] == ["a", "b"]
    assert [w.document_id for w in result.report_incoming] == ["b"]


@pytest.mark.parametrize("case", ["copied_hit", "duplicate", "bad_ordinal",
                                 "changed_tool", "changed_report", "too_large",
                                 "too_many", "nonfinite", "late_transport_failure"])
def test_ambiguous_or_unverified_evidence_never_seals(case):
    c = capture()
    hits = [{"_index": "news_test", "_id": "a"}, {"_index": "news_test", "_id": "b"}]
    observed_hits(c, hits)
    rows = [row()]
    if case == "copied_hit":
        hits = [dict(h) for h in hits]
    elif case == "duplicate":
        rows.append(row(ordinal=1))
    elif case == "bad_ordinal":
        rows = [row(ordinal=2)]
    elif case == "too_large":
        rows = [row("x" * 131073)]
    elif case == "too_many":
        rows = [row(str(i)) for i in range(257)]
    elif case == "nonfinite":
        rows[0]["extra"] = float("nan")
    c.observe_builder(hits, rows)
    if case == "late_transport_failure":
        page(c, timed_out=True)
    tool_rows = [row("altered")] if case == "changed_tool" else rows
    report_rows = [row("altered")] if case == "changed_report" else tool_rows
    assert finish_evidence(c, tool_rows, report_rows) is None


def test_latest_builder_selection_not_stale_previous_page():
    c = capture()
    hits = [{"_index": "news_test", "_id": "a"}, {"_index": "news_test", "_id": "b"}]
    observed_hits(c, hits)
    c.observe_builder(hits[:1], [row("old")])
    c.observe_builder(hits, [row("new", ordinal=1)])
    assert finish_evidence(c, [row("old")], [row("old")]) is None


def prompt_capture(**kwargs):
    c = capture(**kwargs)
    hits = [{"_index": "news_test", "_id": str(i)} for i in range(4)]
    observed_hits(c, hits)
    rows = [{"uuid": "u" + str(i), "text": "original text " + str(i),
             "date_iso": "2023-08-24", "__sraf_source_hit_ordinal": i}
            for i in range(4)]
    c.observe_builder(hits, rows)
    c.observe_tool_evidence(rows)
    c.end_tool(success=True)
    c.observe_report_evidence(rows)
    return c, rows


def test_actual_compression_witness_preserves_legacy_output():
    import json
    from copy import deepcopy
    from agent.utils.citations import compress_evidence
    from agent.utils.evidence_pack import filter_ev_fields

    c, rows = prompt_capture()
    c.observe_prompt_selection(rows[:3])
    baseline = deepcopy(rows[:3])
    expected = compress_evidence(baseline, max_samples=2)
    actual = compress_evidence(rows[:3], max_samples=2,
                               _observe_row=c.observe_compressed_row)
    assert actual == expected
    assert rows[:3] == baseline
    packed = filter_ev_fields(actual, {"ref_no", "note", "d"})
    packed[0]["note"] = packed[0]["note"][:5] + "…"
    c.observe_packed_prompt_rows(packed)
    prompt = json.dumps({"ev": packed[:1]}, ensure_ascii=False)
    c.observe_final_prompt(prompt, review_applied=True)
    assert c.seal() is not None
    result = c.prompt_observation()
    assert len(result.picked) == 3
    assert len(result.compressed) == 2
    assert len(result.final) == len(result.review_removed) == 1
    assert result.final[0].source.document_id == "0"
    assert result.final[0].note_status == "truncated"
    assert len(result.prompt_digest) == 64
    assert "original" not in repr(result)


@pytest.mark.parametrize("case", ["mutated_note", "wrong_ref", "mutated_date",
                                 "missing_without_review", "unknown_final",
                                 "duplicate_final", "changed_after_packing"])
def test_invalid_prompt_lineage_fails_closed(case):
    import json
    from copy import deepcopy
    from agent.utils.citations import compress_evidence

    c, rows = prompt_capture()
    c.observe_prompt_selection(rows)
    compact = compress_evidence(rows, _observe_row=c.observe_compressed_row)
    packed = [{"ref_no": x["ref_no"], "note": x["note"], "d": x["d"]} for x in compact]
    if case == "mutated_note":
        packed[0]["note"] = "unrelated"
    elif case == "wrong_ref":
        packed[0]["ref_no"] = 9
    elif case == "mutated_date":
        packed[0]["d"] = "2020-01-01"
    c.observe_packed_prompt_rows(packed)
    final = deepcopy(packed)
    if case == "missing_without_review":
        final.pop()
    elif case == "unknown_final":
        final[0]["ref_no"] = 99
    elif case == "duplicate_final":
        final.append(final[0])
    elif case == "changed_after_packing":
        final[0]["note"] = "changed"
    c.observe_final_prompt(json.dumps({"ev": final}), review_applied=False)
    assert c.seal() is not None
    assert c.evidence_observation() is not None
    assert c.prompt_observation() is None


def test_full_and_empty_prompt_notes_remain_distinct():
    import json
    from agent.utils.citations import compress_evidence

    c, rows = prompt_capture()
    c.observe_prompt_selection(rows[:2])
    compact = compress_evidence(rows[:2], _observe_row=c.observe_compressed_row)
    packed = [{"ref_no": x["ref_no"], "note": x["note"]} for x in compact]
    packed[1]["note"] = "…"
    c.observe_packed_prompt_rows(packed)
    c.observe_final_prompt(json.dumps({"ev": packed}), review_applied=False)
    assert c.seal() is not None
    assert [x.note_status for x in c.prompt_observation().final] == ["full", "empty"]


@pytest.mark.parametrize("case", ["valid", "truncated", "wrong_question", "wrong_model",
                                  "wrong_digest", "changed_final", "removed_final",
                                  "failed_review", "no_context"])
def test_joint_review_advisory_requires_exact_final_prompt_and_turn(case):
    import json
    from dataclasses import replace
    from agent.utils.citations import compress_evidence
    from agent.utils.report_evidence_review import JointReviewPilot, review_report_evidence

    question = "PRIVATE-QUESTION"
    pilot = JointReviewPilot((("aspect", "PRIVATE-ASPECT"),), "fixture-model",
                             4096, lambda *_: True, lambda *_: True)
    c, rows = prompt_capture(
        content_context=None if case == "no_context" else ("session", "request", question, "turn"),
        _joint_pilot=pilot)
    c.observe_prompt_selection(rows)
    compact = compress_evidence(rows, _observe_row=c.observe_compressed_row)
    packed = [{"ref_no": x["ref_no"], "note": x["note"]} for x in compact]
    if case == "truncated":
        packed[0]["note"] = packed[0]["note"][:5] + "…"
    c.observe_packed_prompt_rows(packed)
    selected = c.joint_review_pilot("other" if case == "wrong_question" else question)
    if case in ("wrong_question", "no_context"):
        assert selected is None
    else:
        assert selected is pilot
        assert c.joint_review_pilot(question) is None
    observed = []
    def llm(prompt, **kw):
        req = json.loads(prompt)
        return json.dumps({"decisions": [
            {"ref_no": item["ref_no"], "relevant": True, "confidence": "high", "matches": [0]}
            for item in req["ev"]]})
    if selected is not None:
        kept, meta = review_report_evidence(question, packed, mode="shadow",
            call_llm_fn=llm, model="fixture-model", _joint_pilot=selected,
            _joint_observations=observed)
        assert kept == packed and len(observed) == 1
        if case == "wrong_digest":
            receipt = observed[0]
            ref, _, ids = receipt.rows[0]
            observed[0] = replace(receipt, rows=((ref, "0"*64, ids), *receipt.rows[1:]))
        c.observe_joint_review(observed, packed,
            status="fallback" if case == "failed_review" else meta["status"],
            model="other" if case == "wrong_model" else "fixture-model")
    final = [dict(row) for row in packed]
    if case == "changed_final":
        final[0]["note"] = "unrelated"
    elif case == "removed_final":
        final.pop()
    c.observe_final_prompt(json.dumps({"ev": final}), review_applied=case == "removed_final")
    assert c.joint_review_observation() is None
    assert c.seal() is not None
    receipt = c.joint_review_observation()
    if case in ("valid", "truncated"):
        assert receipt is not None
        assert receipt.prompt_digest == c.prompt_observation().prompt_digest
        assert tuple(w for w, _ in receipt.final_matches) == c.prompt_observation().final
        assert receipt.safe_audit()["full_notes"] == len(packed) - int(case == "truncated")
        assert receipt.safe_audit()["coverage_sufficient"] is False
        assert "PRIVATE" not in repr(receipt)
    else:
        assert receipt is None


def test_actual_report_agent_joint_review_handoff_is_private_and_no_extra_calls(monkeypatch):
    import json
    from agent.es.ordinary_scope_receipt import bind_ordinary_scope_capture
    from agent.utils.report_evidence_review import JointReviewPilot
    from test_sraf_report_evidence_trace import _snippet, _stub_report

    question = "PRIVATE-QUESTION"
    model = "fixture-model"
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "shadow")
    monkeypatch.setenv("REPORT_EVIDENCE_REVIEW_MODEL_ID", model)
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "10")
    pilot = JointReviewPilot((("aspect", "PRIVATE-ASPECT"),), model,
                             4096, lambda *_: True, lambda *_: True)
    c = capture(content_context=("session", "request", question, "turn"), _joint_pilot=pilot)
    hits = [{"_index": "news_test", "_id": str(i)} for i in range(2)]
    observed_hits(c, hits)
    rows = [_snippet(i) | {"__sraf_source_hit_ordinal": i} for i in range(2)]
    c.observe_builder(hits, rows)
    c.observe_tool_evidence(rows)
    c.end_tool(success=True)
    report, _ = _stub_report(monkeypatch, rows)
    calls = []
    def llm(prompt, **kw):
        calls.append(kw["stage"])
        req = json.loads(prompt)
        if kw["stage"] == "evidence_review":
            assert req["targets"] == [{"id": 0, "kind": "aspect", "label": "PRIVATE-ASPECT"}]
            return json.dumps({"decisions": [
                {"ref_no": x["ref_no"], "relevant": True, "confidence": "high", "matches": [0]}
                for x in req["ev"]]})
        assert "targets" not in req
        return "Synthetic report"
    monkeypatch.setattr(report, "call_llm", llm)
    with bind_ordinary_scope_capture(c):
        result = report.ask_with_report(question)
    assert calls == ["evidence_review", "report"]
    assert c.seal() is not None
    receipt = c.joint_review_observation()
    assert receipt is not None and receipt.safe_audit()["rows"] == 2
    assert "PRIVATE-ASPECT" not in json.dumps(result, ensure_ascii=False)
    assert receipt.review.question_digest == c.content_observation().question_digest
