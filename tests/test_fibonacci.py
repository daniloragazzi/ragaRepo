"""
Tests for Fibonacci retracement entry calculator.
"""
from __future__ import annotations

import pytest

from robo.core.events import Direction
from robo.signals.fibonacci import FibLevels, calculate_fib_levels


class TestFibLevelsLong:
    """LONG: price retraces DOWN from swing_high toward swing_low."""

    def test_basic_long(self):
        fib = calculate_fib_levels(Direction.LONG, swing_high=200, swing_low=100)
        assert fib.direction == Direction.LONG
        assert fib.swing_high == 200
        assert fib.swing_low == 100
        # range = 100
        assert fib.price_50 == pytest.approx(150.0)   # 200 - 50
        assert fib.price_618 == pytest.approx(138.2)   # 200 - 61.8
        assert fib.price_705 == pytest.approx(129.5)   # 200 - 70.5
        assert fib.stop_price == 100  # below swing low

    def test_long_entries_descending(self):
        """50% entry is highest; 70.5% is lowest (deeper pullback)."""
        fib = calculate_fib_levels(Direction.LONG, swing_high=500, swing_low=400)
        assert fib.price_50 > fib.price_618 > fib.price_705

    def test_long_stop_at_swing_low(self):
        fib = calculate_fib_levels(Direction.LONG, swing_high=1000, swing_low=900)
        assert fib.stop_price == 900


class TestFibLevelsShort:
    """SHORT: price retraces UP from swing_low toward swing_high."""

    def test_basic_short(self):
        fib = calculate_fib_levels(Direction.SHORT, swing_high=200, swing_low=100)
        assert fib.direction == Direction.SHORT
        # range = 100
        assert fib.price_50 == pytest.approx(150.0)   # 100 + 50
        assert fib.price_618 == pytest.approx(161.8)   # 100 + 61.8
        assert fib.price_705 == pytest.approx(170.5)   # 100 + 70.5
        assert fib.stop_price == 200  # above swing high

    def test_short_entries_ascending(self):
        """50% entry is lowest; 70.5% is highest (deeper retrace up)."""
        fib = calculate_fib_levels(Direction.SHORT, swing_high=500, swing_low=400)
        assert fib.price_50 < fib.price_618 < fib.price_705

    def test_short_stop_at_swing_high(self):
        fib = calculate_fib_levels(Direction.SHORT, swing_high=1000, swing_low=900)
        assert fib.stop_price == 1000


class TestFibEdgeCases:

    def test_invalid_range_raises(self):
        with pytest.raises(ValueError, match="Invalid swing range"):
            calculate_fib_levels(Direction.LONG, swing_high=100, swing_low=200)

    def test_equal_raises(self):
        with pytest.raises(ValueError, match="Invalid swing range"):
            calculate_fib_levels(Direction.LONG, swing_high=100, swing_low=100)

    def test_small_range(self):
        """Tiny swing range should still produce valid levels."""
        fib = calculate_fib_levels(Direction.LONG, swing_high=100.10, swing_low=100.00)
        rng = 0.10
        assert fib.price_50 == pytest.approx(100.10 - 0.5 * rng)
        assert fib.price_618 == pytest.approx(100.10 - 0.618 * rng)
        assert fib.price_705 == pytest.approx(100.10 - 0.705 * rng)

    def test_frozen_dataclass(self):
        """FibLevels should be immutable."""
        fib = calculate_fib_levels(Direction.LONG, swing_high=200, swing_low=100)
        with pytest.raises(AttributeError):
            fib.price_50 = 999
