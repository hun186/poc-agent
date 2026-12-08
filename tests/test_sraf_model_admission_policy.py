"""Offline pure policy tests; no model or deployment acceptance."""
from dataclasses import replace

import pytest

from agent.llm_utils.model_admission_policy import PoolSnapshot, decide_admission


def test_background_cannot_consume_reserved_slot():
    s = PoolSnapshot(4, 1, 0, 3, 0)
    assert decide_admission(s, traffic="background").reason == "foreground_reserve"
    assert decide_admission(s, traffic="foreground").admit


def test_foreground_waiting_blocks_new_background_but_not_foreground():
    s = PoolSnapshot(4, 1, 1, 0, 2)
    assert decide_admission(s, traffic="background").reason == "foreground_waiting"
    assert decide_admission(s, traffic="foreground").admit
    assert decide_admission(replace(s, foreground_waiting=0), traffic="background").admit


def test_single_slot_nonpreemptive_and_idle_background():
    s = PoolSnapshot(1, 0, 0, 0, 0)
    assert decide_admission(s, traffic="background").admit
    assert decide_admission(replace(s, foreground_waiting=1), traffic="background").reason == "foreground_waiting"
    assert decide_admission(replace(s, background_active=1), traffic="foreground").reason == "capacity_busy"


def test_shrunk_pool_does_not_admit_until_drained():
    s = PoolSnapshot(2, 1, 1, 3, 0)
    for traffic in ("foreground", "background"):
        assert decide_admission(s, traffic=traffic).reason == "capacity_busy"


@pytest.mark.parametrize("field,value", [
    ("capacity", True), ("capacity", 0), ("capacity", 129),
    ("foreground_reserve", False), ("foreground_reserve", 0),
    ("foreground_reserve", 4), ("foreground_active", -1),
    ("foreground_active", 1.0), ("background_active", True),
    ("background_active", 65537), ("foreground_waiting", "1"),
    ("foreground_waiting", -1),
])
def test_invalid_snapshots_abstain(field, value):
    s = replace(PoolSnapshot(4, 1, 0, 0, 0), **{field: value})
    for traffic in ("foreground", "background"):
        result = decide_admission(s, traffic=traffic)
        assert not result.admit and result.reason == "invalid_pool"


def test_unknown_and_untrusted_shape():
    for s in (None, {"capacity": 4}, PoolSnapshot(1, 1, 0, 0, 0)):
        assert not decide_admission(s, traffic="foreground").admit
    assert decide_admission(PoolSnapshot(1, 0, 0, 0, 0), traffic="other").reason == "unknown_traffic"


def test_exhaustive_small_capacity_invariants():
    for capacity in range(1, 9):
        reserves = range(1, capacity) if capacity > 1 else (0,)
        for reserve in reserves:
            for fg in range(capacity + 2):
                for bg in range(capacity + 2):
                    for waiting in (0, 1, 3):
                        s = PoolSnapshot(capacity, reserve, fg, bg, waiting)
                        f = decide_admission(s, traffic="foreground")
                        b = decide_admission(s, traffic="background")
                        assert f.admit == (fg + bg < capacity)
                        assert b.admit == (fg + bg < capacity and waiting == 0
                                           and bg < capacity - reserve)
                        if b.admit:
                            assert fg + bg + 1 <= capacity
                            assert bg + 1 <= capacity - reserve
