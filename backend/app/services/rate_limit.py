"""In-memory per-IP login rate limiter (dev-grade, per ADR-004).

Sliding-window counter. Not shared across processes — fine for a single
uvicorn worker; Postgres/Redis-backed versions would replace this in
multi-process production.

Thread safety: all state mutations are guarded by a single lock, and the
monotonic clock is read inside the critical section so concurrent
admissions are serialized.

Memory bound: the bucket table is capped at ``max_buckets`` (default
10000). Expired buckets are reclaimed from the oldest end on every
request; when the table is full a new identity is rejected (fail-closed)
without evicting any active bucket. ``Retry-After`` is derived from the
earliest whole-bucket expiry so clients know when capacity reopens.
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from typing import NamedTuple


class Admission(NamedTuple):
    allowed: bool
    retry_after: int


class RateLimiter:
    """Allow ``limit`` requests from an IP within ``window`` seconds.

    Window semantics: ``(now - window, now]`` — a hit is evicted once
    ``now - hit >= window`` (preserved ``>=`` boundary). Rejected requests
    never record a hit, so they cannot extend the window. Buckets are kept
    in an ``OrderedDict`` ordered by last successful admission.
    """

    def __init__(
        self,
        limit: int,
        window: int,
        clock: Callable[[], float] = time.monotonic,
        max_buckets: int = 10_000,
    ) -> None:
        if limit <= 0:
            raise ValueError("limit must be positive")
        if window <= 0:
            raise ValueError("window must be positive")
        if max_buckets <= 0:
            raise ValueError("max_buckets must be positive")
        self.limit = limit
        self.window = window
        self._clock = clock
        self._max_buckets = max_buckets
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()

    def is_allowed(self, ip: str) -> bool:
        return self.admit(ip).allowed

    def admit(self, ip: str) -> Admission:
        with self._lock:
            now = self._clock()

            # Reclaim globally expired buckets from the oldest end.
            while self._buckets:
                oldest_q = next(iter(self._buckets.values()))
                if not oldest_q or now - oldest_q[-1] >= self.window:
                    self._buckets.popitem(last=False)
                else:
                    break

            # Expire the requesting client's outdated hits.
            q = self._buckets.get(ip)
            if q is not None:
                while q and now - q[0] >= self.window:
                    q.popleft()
                if not q:
                    del self._buckets[ip]
                    q = None

            if q is None:
                # New identity: enforce capacity without evicting active buckets.
                if len(self._buckets) >= self._max_buckets:
                    oldest_q = next(iter(self._buckets.values()))
                    remaining = self.window - (now - oldest_q[-1])
                    retry_after = max(1, math.ceil(remaining))
                    return Admission(False, retry_after)
                q = deque()
                self._buckets[ip] = q

            if len(q) >= self.limit:
                remaining = self.window - (now - q[0])
                retry_after = max(1, math.ceil(remaining))
                return Admission(False, retry_after)

            q.append(now)
            self._buckets.move_to_end(ip)
            return Admission(True, 0)


def get_rate_limiter(settings) -> RateLimiter:
    """Process-wide limiter built from Settings (5 / 60s by default)."""
    return RateLimiter(limit=settings.RATE_LIMIT, window=settings.RATE_WINDOW)
