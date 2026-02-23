"""
Tests for PositionSizer — risk-based position sizing.
"""
from __future__ import annotations

import pytest

from robo.core.events import Direction
from robo.risk.sizing import SizeResult, calculate_position_size


class TestCalculatePositionSize:

    def test_basic_long(self):
        """1% of 1000 = 10 USDT risk. Entry=100, Stop=90 → distance=10. Size = 1.0"""
        result = calculate_position_size(
            budget=1000.0, risk_pct=1.0,
            entry_price=100.0, stop_price=90.0,
            direction=Direction.LONG,
        )
        assert isinstance(result, SizeResult)
        assert result.risk_usdt == pytest.approx(10.0)
        assert result.stop_distance == pytest.approx(10.0)
        assert result.total_size == pytest.approx(1.0)

    def test_basic_short(self):
        """SHORT: entry=100, stop=110. Distance=10. Size = 10/10 = 1.0"""
        result = calculate_position_size(
            budget=1000.0, risk_pct=1.0,
            entry_price=100.0, stop_price=110.0,
            direction=Direction.SHORT,
        )
        assert result.total_size == pytest.approx(1.0)
        assert result.stop_distance == pytest.approx(10.0)

    def test_smaller_stop_distance_gives_larger_size(self):
        """Tighter stop → larger position (same dollar risk)."""
        result = calculate_position_size(
            budget=1000.0, risk_pct=1.0,
            entry_price=100.0, stop_price=99.0,
            direction=Direction.LONG,
        )
        assert result.total_size == pytest.approx(10.0)  # 10 / 1 = 10

    def test_larger_budget_scales_size(self):
        result = calculate_position_size(
            budget=10000.0, risk_pct=1.0,
            entry_price=100.0, stop_price=90.0,
            direction=Direction.LONG,
        )
        assert result.total_size == pytest.approx(10.0)  # 100 / 10

    def test_custom_risk_pct(self):
        """0.5% risk on 2000 = 10 USDT."""
        result = calculate_position_size(
            budget=2000.0, risk_pct=0.5,
            entry_price=50.0, stop_price=48.0,
            direction=Direction.LONG,
        )
        assert result.risk_usdt == pytest.approx(10.0)
        assert result.total_size == pytest.approx(5.0)  # 10 / 2

    def test_zero_budget_raises(self):
        with pytest.raises(ValueError, match="Budget must be > 0"):
            calculate_position_size(
                budget=0, risk_pct=1.0,
                entry_price=100, stop_price=90,
                direction=Direction.LONG,
            )

    def test_negative_risk_raises(self):
        with pytest.raises(ValueError, match="risk_pct"):
            calculate_position_size(
                budget=1000, risk_pct=-1.0,
                entry_price=100, stop_price=90,
                direction=Direction.LONG,
            )

    def test_long_stop_above_entry_raises(self):
        with pytest.raises(ValueError, match="LONG: stop .* must be below"):
            calculate_position_size(
                budget=1000, risk_pct=1.0,
                entry_price=100, stop_price=105,
                direction=Direction.LONG,
            )

    def test_short_stop_below_entry_raises(self):
        with pytest.raises(ValueError, match="SHORT: stop .* must be above"):
            calculate_position_size(
                budget=1000, risk_pct=1.0,
                entry_price=100, stop_price=95,
                direction=Direction.SHORT,
            )

    def test_min_size_enforced(self):
        with pytest.raises(ValueError, match="below exchange minimum"):
            calculate_position_size(
                budget=10, risk_pct=1.0,
                entry_price=100, stop_price=90,
                direction=Direction.LONG,
                min_size=1.0,  # would be 0.01, below min
            )

    def test_frozen_result(self):
        result = calculate_position_size(
            budget=1000, risk_pct=1.0,
            entry_price=100, stop_price=90,
            direction=Direction.LONG,
        )
        with pytest.raises(AttributeError):
            result.total_size = 999
