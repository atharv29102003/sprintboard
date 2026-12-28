"""In-memory per-IP login rate limiter (dev-grade, per ADR-004).

Sliding-window counter. Not shared across processes — fine for a single
uvicorn worker; Postgres/Redis-backed versions would replace this in
multi-process production.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque


class RateLimiter:
    """Allow ``limit`` requests from an IP within ``window`` seconds."""

    def __init__(self, limit: int, window: int, clock=time.monotonic):
        self.limit = limit
        self.window = window
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def is_allowed(self, ip: str) -> bool:
        now = self._clock()
        q = self._hits[ip]
        while q and now - q[0] >= self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True


def get_rate_limiter(settings) -> RateLimiter:
    """Process-wide limiter built from Settings (5 / 60s by default)."""
    return RateLimiter(limit=settings.RATE_LIMIT, window=settings.RATE_WINDOW)
