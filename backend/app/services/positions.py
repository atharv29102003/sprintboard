"""Fractional positioning for columns and cards (ADR-003).

Convention (pinned by tests in test_positions.py):

* Positions are always ``>= 1.0``.
* ``prev=None`` means "before the first item" — it behaves as if the
  virtual previous position were ``0.0``.
* ``nxt=None`` means "after the last item" — an append, which is
  ``last + 1.0`` (not a midpoint toward infinity).
* A midpoint between two neighbors is ``(prev + nxt) / 2``.
* A column needs a rebase when any adjacent gap drops below
  ``POSITION_EPSILON``; a rebase resets positions to 1.0, 2.0, 3.0 ...
"""
from __future__ import annotations

from itertools import pairwise

POSITION_EPSILON = 1e-9
_APPEND_STEP = 1.0


def midpoint(prev: float | None, nxt: float | None) -> float:
    """Position to insert between ``prev`` and ``nxt``.

    - ``midpoint(None, nxt)``  -> ``(0 + nxt) / 2``            (prepend)
    - ``midpoint(prev, None)`` -> ``prev + 1.0``               (append)
    - ``midpoint(prev, nxt)``  -> ``(prev + nxt) / 2``         (mid-gap)
    """
    if prev is None and nxt is None:
        # Empty column: the first item starts the sequence at 1.0.
        return 1.0
    if prev is None:
        # Prepend: virtual prev is 0.0.
        assert nxt is not None
        return (0.0 + nxt) / 2.0
    if nxt is None:
        # Append.
        return prev + _APPEND_STEP
    return (prev + nxt) / 2.0


def needs_rebase(values: list[float]) -> bool:
    """True when two adjacent positions are closer than POSITION_EPSILON.

    ``values`` is in stored (sorted) order.
    """
    for a, b in pairwise(values):
        if b - a < POSITION_EPSILON:
            return True
    return False


def rebase(values: list[float]) -> list[float]:
    """Reset an ordered list of positions to 1.0, 2.0, 3.0, ...

    The input order defines the new order; it must already be sorted.
    """
    return [float(i + 1) for i in range(len(values))]
