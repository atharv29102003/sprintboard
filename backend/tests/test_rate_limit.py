"""Unit tests for the in-memory login rate limiter (Phase 1E)."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.services import rate_limit


def test_basic_allow_and_reject():
    rl = rate_limit.RateLimiter(limit=2, window=10)
    assert rl.is_allowed("1.2.3.4") is True
    assert rl.is_allowed("1.2.3.4") is True
    assert rl.is_allowed("1.2.3.4") is False


def test_is_allowed_returns_bool():
    rl = rate_limit.RateLimiter(limit=1, window=10)
    r = rl.is_allowed("x")
    assert type(r) is bool


def test_admit_returns_admission():
    rl = rate_limit.RateLimiter(limit=1, window=10)
    a = rl.admit("x")
    assert isinstance(a, rate_limit.Admission)
    assert a.allowed is True
    a2 = rl.admit("x")
    assert a2.allowed is False
    assert a2.retry_after >= 1


def test_window_expiry_boundary():
    clock = [0.0]
    rl = rate_limit.RateLimiter(limit=1, window=10, clock=lambda: clock[0])
    assert rl.is_allowed("x") is True
    clock[0] = 9.999
    assert rl.is_allowed("x") is False
    clock[0] = 10.0
    assert rl.is_allowed("x") is True


def test_rejected_does_not_extend_window():
    clock = [0.0]
    rl = rate_limit.RateLimiter(limit=1, window=10, clock=lambda: clock[0])
    assert rl.is_allowed("x") is True
    clock[0] = 5.0
    assert rl.is_allowed("x") is False
    clock[0] = 10.0
    assert rl.is_allowed("x") is True


def test_global_expired_reclaim():
    clock = [0.0]
    rl = rate_limit.RateLimiter(limit=1, window=10, clock=lambda: clock[0], max_buckets=100)
    rl.is_allowed("a")
    rl.is_allowed("b")
    clock[0] = 10.0
    assert rl.is_allowed("c") is True
    assert "a" not in rl._buckets
    assert "b" not in rl._buckets


def test_capacity_fail_closed():
    clock = [0.0]
    rl = rate_limit.RateLimiter(limit=1, window=100, clock=lambda: clock[0], max_buckets=2)
    rl.is_allowed("a")
    rl.is_allowed("b")
    adm = rl.admit("c")
    assert adm.allowed is False
    assert adm.retry_after >= 1
    assert "a" in rl._buckets
    assert "b" in rl._buckets
    assert "c" not in rl._buckets


def test_capacity_retry_after_from_earliest_expiry():
    clock = [0.0]
    rl = rate_limit.RateLimiter(limit=1, window=10, clock=lambda: clock[0], max_buckets=1)
    rl.is_allowed("a")
    clock[0] = 3.0
    adm = rl.admit("b")
    assert adm.allowed is False
    assert adm.retry_after == 7


def test_capacity_whole_bucket_expiry():
    """Retry-After uses the earliest whole-bucket expiry; capacity reopens
    once that bucket fully expires, without evicting still-active buckets."""
    clock = [0.0]
    rl = rate_limit.RateLimiter(limit=2, window=10, clock=lambda: clock[0], max_buckets=2)
    assert rl.is_allowed("a") is True  # t=0
    clock[0] = 1.0
    assert rl.is_allowed("b") is True  # t=1
    clock[0] = 2.0
    assert rl.is_allowed("a") is True  # t=2 (a moved to newest)
    clock[0] = 3.0
    adm = rl.admit("c")
    assert adm.allowed is False
    assert adm.retry_after == 8  # earliest whole-bucket expiry is 11 (b)
    clock[0] = 10.0
    adm2 = rl.admit("c")
    assert adm2.allowed is False
    assert adm2.retry_after == 1
    clock[0] = 11.0
    assert rl.is_allowed("c") is True  # capacity opened as b expired
    assert "a" in rl._buckets  # a never evicted while active


def test_invalid_params():
    with pytest.raises(ValueError):
        rate_limit.RateLimiter(limit=0, window=10)
    with pytest.raises(ValueError):
        rate_limit.RateLimiter(limit=2, window=0)
    with pytest.raises(ValueError):
        rate_limit.RateLimiter(limit=2, window=10, max_buckets=0)


def test_ordering_last_admission():
    clock = [0.0]
    rl = rate_limit.RateLimiter(limit=2, window=100, clock=lambda: clock[0], max_buckets=10)
    rl.is_allowed("a")
    rl.is_allowed("b")
    rl.is_allowed("a")
    assert list(rl._buckets.keys()) == ["b", "a"]


def test_rejection_no_ordering_update():
    clock = [0.0]
    rl = rate_limit.RateLimiter(limit=1, window=100, clock=lambda: clock[0], max_buckets=10)
    rl.is_allowed("a")  # oldest
    rl.is_allowed("b")  # newest
    before = {k: list(v) for k, v in rl._buckets.items()}
    before_keys = list(rl._buckets.keys())
    # reject the OLDEST bucket (a), not the newest
    rl.is_allowed("a")
    assert list(rl._buckets.keys()) == before_keys
    assert {k: list(v) for k, v in rl._buckets.items()} == before
    # advance the clock and reject again: still no mutation
    clock[0] = 50.0
    rl.is_allowed("a")
    assert list(rl._buckets.keys()) == before_keys
    assert {k: list(v) for k, v in rl._buckets.items()} == before


def test_expiry_boundary_immediate():
    clock = [0.0]
    rl = rate_limit.RateLimiter(limit=1, window=10, clock=lambda: clock[0])
    assert rl.is_allowed("x") is True
    clock[0] = 10.0001
    assert rl.is_allowed("x") is True


def test_concurrent_same_client():
    """Concurrent admissions from one IP serialize under one lock."""
    clock = [0.0]
    rl = rate_limit.RateLimiter(limit=3, window=100, clock=lambda: clock[0], max_buckets=100)
    barrier = threading.Barrier(8)
    results: list[bool] = []

    def worker() -> bool:
        barrier.wait(timeout=5)
        return rl.is_allowed("9.9.9.9")

    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(worker) for _ in range(8)]
        results = [f.result(timeout=5) for f in futs]

    assert sum(1 for r in results if r is True) == 3
    assert sum(1 for r in results if r is False) == 5


def test_concurrent_capacity_exhaustion():
    """Concurrent admissions never over-admit and fail closed at capacity."""
    clock = [0.0]
    rl = rate_limit.RateLimiter(limit=1, window=100, clock=lambda: clock[0], max_buckets=2)
    barrier = threading.Barrier(6)
    results: list[bool] = []

    def worker(i: int) -> bool:
        barrier.wait(timeout=5)
        return rl.is_allowed(f"ip-{i}")

    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(worker, i) for i in range(6)]
        results = [f.result(timeout=5) for f in futs]

    # exactly 2 identities admitted, 4 rejected
    assert sum(1 for r in results if r is True) == 2
    assert sum(1 for r in results if r is False) == 4
    assert len(rl._buckets) == 2


def test_get_rate_limiter():
    from app.config import Settings

    rl = rate_limit.get_rate_limiter(Settings(RATE_LIMIT=3, RATE_WINDOW=30, _env_file=None))
    assert rl.limit == 3
    assert rl.window == 30