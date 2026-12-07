"""Regression for request-local ordinary ES identity observation."""
from dataclasses import FrozenInstanceError

import pytest

from agent.es.ordinary_scope_receipt import OrdinaryScopeCapture


def capture():
    c = OrdinaryScopeCapture()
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
