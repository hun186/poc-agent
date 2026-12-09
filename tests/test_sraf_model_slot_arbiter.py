"""Real Python threads with controlled terminal callbacks; no provider IO."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
from time import monotonic

import pytest

from agent.llm_utils.model_slot_arbiter import LocalModelSlotArbiter, SlotUnavailable


def deadline():
    return monotonic() + 10


def wait_for_foreground(pool):
    end = deadline()
    while monotonic() < end:
        if pool.snapshot().foreground_waiting == 1:
            return
        Event().wait(0.005)
    pytest.fail("foreground waiter not observed")


def test_foreground_overtakes_background_single_slot():
    pool = LocalModelSlotArbiter(1, 0)
    fg_entered, fg_release, bg_entered = Event(), Event(), Event()

    def fg():
        with pool.slot(traffic="foreground", deadline=deadline()):
            fg_entered.set()
            assert fg_release.wait(10)

    def bg():
        with pool.slot(traffic="background", deadline=deadline()):
            bg_entered.set()

    with ThreadPoolExecutor(max_workers=2) as ex:
        try:
            with pool.slot(traffic="background", deadline=deadline()):
                b = ex.submit(bg)
                f = ex.submit(fg)
                wait_for_foreground(pool)
                assert not bg_entered.is_set()
            assert fg_entered.wait(10)
            assert not bg_entered.is_set()
        finally:
            fg_release.set()
        f.result(timeout=10)
        b.result(timeout=10)
    assert bg_entered.is_set()
    assert pool.snapshot().foreground_active == pool.snapshot().background_active == 0


def test_cancelled_foreground_unblocks_background_reserve():
    pool = LocalModelSlotArbiter(2, 1)
    cancel = Event()
    def wait():
        with pytest.raises(SlotUnavailable, match="cancelled"):
            with pool.slot(traffic="foreground", deadline=deadline(), cancel=cancel):
                pytest.fail("cancelled waiter entered")
    with ThreadPoolExecutor(max_workers=1) as ex:
        with pool.slot(traffic="foreground", deadline=deadline()):
            with pool.slot(traffic="background", deadline=deadline()):
                f = ex.submit(wait)
                wait_for_foreground(pool)
                cancel.set()
                f.result(timeout=10)
                assert pool.snapshot().foreground_waiting == 0
    with pool.slot(traffic="background", deadline=deadline()):
        assert pool.snapshot().background_active == 1


def test_wait_timeout_and_exception_release():
    pool = LocalModelSlotArbiter(1, 0)
    with pool.slot(traffic="background", deadline=deadline()):
        with pytest.raises(SlotUnavailable, match="admission_deadline"):
            with pool.slot(traffic="foreground", deadline=monotonic() + 0.03):
                pytest.fail("expired waiter entered")
        assert pool.snapshot().foreground_waiting == 0
    with pytest.raises(RuntimeError, match="controlled"):
        with pool.slot(traffic="foreground", deadline=deadline()):
            raise RuntimeError("controlled")
    assert pool.snapshot().foreground_active == 0
    with pool.slot(traffic="background", deadline=deadline()):
        pass


def test_resize_nonpreemptive_and_independent_pools():
    pool = LocalModelSlotArbiter(3, 1)
    other = LocalModelSlotArbiter(1, 0)
    with pool.slot(traffic="background", deadline=deadline()):
        with pool.slot(traffic="background", deadline=deadline()):
            pool.resize(1, 0)
            assert pool.snapshot().background_active == 2
            with pytest.raises(SlotUnavailable, match="admission_deadline"):
                with pool.slot(traffic="foreground", deadline=monotonic() + 0.03):
                    pytest.fail("overcommitted admission")
            with other.slot(traffic="foreground", deadline=deadline()):
                assert other.snapshot().foreground_active == 1
        assert pool.snapshot().background_active == 1
    with pool.slot(traffic="foreground", deadline=deadline()):
        pass


def test_concurrent_reserve_and_capacity():
    pool = LocalModelSlotArbiter(4, 1)
    lock = Lock()
    counts = [0, 0]
    observed = []
    start = Event()
    def run(traffic):
        index = int(traffic == "background")
        assert start.wait(10)
        for _ in range(4):
            with pool.slot(traffic=traffic, deadline=deadline()):
                with lock:
                    counts[index] += 1
                    observed.append(tuple(counts))
                Event().wait(0.001)
                with lock:
                    counts[index] -= 1
    with ThreadPoolExecutor(max_workers=16) as ex:
        fs = [ex.submit(run, "background" if i % 2 else "foreground") for i in range(16)]
        start.set()
        for f in fs:
            f.result(timeout=20)
    assert len(observed) == 64
    assert all(f+b <= 4 and b <= 3 for f,b in observed)
    s = pool.snapshot()
    assert s.foreground_active == s.background_active == s.foreground_waiting == 0


def test_invalid_and_pre_cancelled():
    pool = LocalModelSlotArbiter(2, 1)
    with pytest.raises(ValueError):
        pool.resize(2, 0)
    cancel = Event()
    cancel.set()
    for traffic in ("foreground", "background"):
        with pytest.raises(SlotUnavailable, match="cancelled"):
            with pool.slot(traffic=traffic, deadline=deadline(), cancel=cancel):
                pytest.fail("cancelled admission")
    for bad in (True, float("nan"), float("inf"), -1):
        with pytest.raises(ValueError):
            with pool.slot(traffic="foreground", deadline=bad):
                pass
    assert pool.snapshot().foreground_waiting == 0
