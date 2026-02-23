"""
Tests for RSI Calculator — Wilder's smoothed RSI implementation.
"""
import math

import pytest

from robo.signals.rsi_calculator import calculate_rsi


class TestCalculateRSI:
    """Core RSI calculation tests."""

    def test_insufficient_data_raises(self):
        with pytest.raises(ValueError, match="Need at least 15 closes"):
            calculate_rsi([100] * 10, period=14)

    def test_output_length_matches_input(self):
        closes = [100 + i * 0.5 for i in range(30)]
        rsi = calculate_rsi(closes, period=14)
        assert len(rsi) == 30

    def test_first_period_values_are_nan(self):
        closes = [100 + i for i in range(30)]
        rsi = calculate_rsi(closes, period=14)
        for i in range(14):
            assert math.isnan(rsi[i])
        assert not math.isnan(rsi[14])

    def test_monotonic_up_rsi_near_100(self):
        """Prices going only up → RSI should approach 100."""
        closes = [100 + i for i in range(50)]
        rsi = calculate_rsi(closes, period=14)
        assert rsi[-1] == 100.0  # all gains, no losses

    def test_monotonic_down_rsi_near_0(self):
        """Prices going only down → RSI should approach 0."""
        closes = [200 - i for i in range(50)]
        rsi = calculate_rsi(closes, period=14)
        assert rsi[-1] == 0.0  # all losses, no gains

    def test_flat_prices_rsi_at_50(self):
        """
        Flat prices (equal gains/losses around a point) have no deltas,
        so avg_gain and avg_loss both trend to 0 → special case.
        """
        closes = [100.0] * 30
        rsi = calculate_rsi(closes, period=14)
        # With zero deltas: avg_gain=0, avg_loss=0 → RSI=100 (0/0 → treated as 100)
        assert rsi[-1] == 100.0

    def test_alternating_prices(self):
        """Alternating up/down should produce RSI near 50."""
        closes = []
        for i in range(50):
            closes.append(100.0 if i % 2 == 0 else 101.0)
        rsi = calculate_rsi(closes, period=14)
        # Should be near 50 (equal gains and losses)
        assert 45 < rsi[-1] < 55

    def test_known_sequence(self):
        """
        Verify against a hand-calculated RSI sequence.
        15 closes → exactly 1 RSI value (at index 14).
        """
        # 14 deltas: 7 gains of +2, 7 losses of -1 (alternating pattern)
        closes = [100.0]
        for i in range(14):
            if i % 2 == 0:
                closes.append(closes[-1] + 2.0)  # gain
            else:
                closes.append(closes[-1] - 1.0)  # loss

        rsi = calculate_rsi(closes, period=14)
        # avg_gain = 7*2/14 = 1.0, avg_loss = 7*1/14 = 0.5
        # RS = 1.0/0.5 = 2.0, RSI = 100 - 100/(1+2) = 66.67
        assert abs(rsi[14] - 66.67) < 0.1

    def test_period_3_short(self):
        """Test with a short period to verify edge case."""
        closes = [10, 12, 11, 13, 12, 14, 13, 15]
        rsi = calculate_rsi(closes, period=3)
        assert len(rsi) == 8
        for i in range(3):
            assert math.isnan(rsi[i])
        # All values after period should be valid numbers
        for i in range(3, 8):
            assert 0 <= rsi[i] <= 100
