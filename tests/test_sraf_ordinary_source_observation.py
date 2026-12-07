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
