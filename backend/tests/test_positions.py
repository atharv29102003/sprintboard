"""Task 2: fractional position math (Review Focus #3, #5 depend on these)."""
from __future__ import annotations

import pytest

from app.services.positions import (
    POSITION_EPSILON,
    midpoint,
    needs_rebase,
    rebase,
)


def test_midpoint_between_two_neighbors():
    assert midpoint(1.0, 2.0) == pytest.approx(1.5)


def test_midpoint_prepend_uses_virtual_zero():
    # Prepend: virtual prev is 0.0, so first-of-(2.0) becomes 1.0.
    assert midpoint(None, 2.0) == pytest.approx(1.0)


def test_midpoint_append_is_max_plus_one():
    assert midpoint(5.0, None) == pytest.approx(6.0)


def test_midpoint_empty_column_starts_at_one():
    assert midpoint(None, None) == pytest.approx(1.0)


def test_needs_rebase_when_gap_below_epsilon():
    assert needs_rebase([1.0, 1.0 + 1e-10]) is True


def test_no_rebase_when_gaps_are_healthy():
    assert needs_rebase([1.0, 1.5, 2.0, 6.0]) is False


def test_rebase_resets_to_sequential_floats():
    assert rebase([3.1, 3.2, 3.3]) == [1.0, 2.0, 3.0]


def test_rebase_empty_and_single():
    assert rebase([]) == []
    assert rebase([42.0]) == [1.0]


def test_epsilon_constant_value():
    assert POSITION_EPSILON == 1e-9
