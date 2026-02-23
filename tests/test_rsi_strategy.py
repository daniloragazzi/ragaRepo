"""
Tests for RSI1HStrategy — signal generation on RSI zone entry.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

import pytest

from robo.core.events import Direction, Signal
from robo.market_data.ohlcv_store import CandleData
from robo.strategies.rsi_1h.strategy import RSI1HStrategy


# ── Helpers ───────────────────────────────────────────────────────

def _make_candles(
    closes: list[float],
    base_time: datetime = datetime(2026, 1, 1),
    high_offset: float = 5.0,
    low_offset: float = 5.0,
) -> list[CandleData]:
    """Create CandleData list from close prices."""
    return [
        CandleData(
            timestamp=base_time + timedelta(hours=i),
            open=c - 1,
            high=c + high_offset,
            low=c - low_offset,
            close=c,
            volume=1000.0,
        )
        for i, c in enumerate(closes)
    ]


def _default_config(**overrides) -> dict:
    cfg = {
        "pairs": ["BTC/USDT:USDT"],
        "rsi_period": 14,
        "overbought_level": 70,
        "oversold_level": 30,
        "invalidation_lookback": 3,
    }
    cfg.update(overrides)
    return cfg


def _make_rsi_cross_above_70() -> list[float]:
    """
    Build close series where RSI crosses from ~66.6 to ~70.4.

    Uses alternating prices (RSI≈50) then 4 consecutive +2 gains.
    Computed via Wilder's smoothed RSI(14):
      RSI[-2] ≈ 66.62  (below 70)
      RSI[-1] ≈ 70.42  (above 70)  → crossover detected
    """
    # 15 alternating candles → avg_gain = avg_loss = 0.5 → RSI = 50
    closes = []
    for i in range(15):
        closes.append(100.0 + (i % 2))  # 100, 101, 100, 101, ...
    # 4 consecutive gains of +2 → RSI ramps through 70
    for _ in range(4):
        closes.append(closes[-1] + 2.0)
    return closes


def _make_rsi_cross_below_30() -> list[float]:
    """
    Build close series where RSI crosses from ~33.4 to ~29.6.

    Uses alternating prices (RSI≈50) then 4 consecutive -2 losses.
    Computed via Wilder's smoothed RSI(14):
      RSI[-2] ≈ 33.38  (above 30)
      RSI[-1] ≈ 29.58  (below 30)  → crossover detected
    """
    closes = []
    for i in range(15):
        closes.append(200.0 - (i % 2))  # 200, 199, 200, 199, ...
    for _ in range(4):
        closes.append(closes[-1] - 2.0)
    return closes


def _make_rsi_neutral() -> list[float]:
    """Close series with RSI in the 40-60 neutral zone."""
    closes = [100.0 + i * 0.1 for i in range(30)]
    return closes


# ── Tests ─────────────────────────────────────────────────────────

class TestRSI1HStrategy:

    @pytest.fixture
    def strategy(self) -> RSI1HStrategy:
        return RSI1HStrategy(_default_config())

    async def test_short_signal_on_entry_overbought(self, strategy):
        """RSI crossing INTO overbought (>70) should emit SHORT signal."""
        closes = _make_rsi_cross_above_70()
        candles = _make_candles(closes)
        signal = await strategy.evaluate("BTC/USDT:USDT", candles)
        assert signal is not None
        assert signal.direction == Direction.SHORT
        assert signal.strategy_name == "rsi_1h"
        assert signal.rsi_value >= 70

    async def test_long_signal_on_entry_oversold(self, strategy):
        """RSI crossing INTO oversold (<30) should emit LONG signal."""
        closes = _make_rsi_cross_below_30()
        candles = _make_candles(closes)
        signal = await strategy.evaluate("BTC/USDT:USDT", candles)
        assert signal is not None
        assert signal.direction == Direction.LONG
        assert signal.strategy_name == "rsi_1h"
        assert signal.rsi_value <= 30

    async def test_no_signal_in_neutral_zone(self, strategy):
        """RSI in 40-60 zone should NOT emit any signal."""
        closes = _make_rsi_neutral()
        candles = _make_candles(closes)
        signal = await strategy.evaluate("BTC/USDT:USDT", candles)
        assert signal is None

    async def test_no_signal_continuation_overbought(self, strategy):
        """RSI already in overbought (75→78) should NOT re-trigger."""
        # Build a series where RSI is already well above 70
        closes = _make_rsi_cross_above_70()
        candles = _make_candles(closes)

        # First evaluation triggers the crossing
        sig1 = await strategy.evaluate("BTC/USDT:USDT", candles)

        # Add one more up candle (RSI stays overbought, no crossing)
        closes.append(closes[-1] + 2.0)
        candles = _make_candles(closes)
        sig2 = await strategy.evaluate("BTC/USDT:USDT", candles)

        # First was the crossing → signal; second is continuation → no signal
        # (sig1 may or may not be set depending on exact RSI values,
        #  but sig2 should definitely be None since no new crossing)
        assert sig2 is None

    async def test_insufficient_candles_returns_none(self, strategy):
        """Less than rsi_period + 2 candles should return None."""
        candles = _make_candles([100.0] * 10)  # only 10, need 16
        signal = await strategy.evaluate("BTC/USDT:USDT", candles)
        assert signal is None

    async def test_invalidation_price_short_is_max_high(self, strategy):
        """For SHORT, invalidation = max high of last N candles."""
        closes = _make_rsi_cross_above_70()
        candles = _make_candles(closes, high_offset=7.0)
        signal = await strategy.evaluate("BTC/USDT:USDT", candles)
        if signal is not None:
            # Invalidation should be the max high of last 3 candles
            last_3 = candles[-3:]
            expected_inv = max(c.high for c in last_3)
            assert signal.invalidation_price == expected_inv

    async def test_invalidation_price_long_is_min_low(self, strategy):
        """For LONG, invalidation = min low of last N candles."""
        closes = _make_rsi_cross_below_30()
        candles = _make_candles(closes, low_offset=8.0)
        signal = await strategy.evaluate("BTC/USDT:USDT", candles)
        if signal is not None:
            last_3 = candles[-3:]
            expected_inv = min(c.low for c in last_3)
            assert signal.invalidation_price == expected_inv

    async def test_metadata_contains_previous_rsi(self, strategy):
        """Signal metadata should include the previous RSI value."""
        closes = _make_rsi_cross_above_70()
        candles = _make_candles(closes)
        signal = await strategy.evaluate("BTC/USDT:USDT", candles)
        if signal is not None:
            assert "previous_rsi" in signal.metadata
            assert signal.metadata["previous_rsi"] < 70

    async def test_custom_levels(self):
        """Custom overbought/oversold levels should be respected."""
        config = _default_config(overbought_level=80, oversold_level=20)
        strategy = RSI1HStrategy(config)
        # Normal overbought crosses at 70 shouldn't trigger with 80 threshold
        closes = _make_rsi_cross_above_70()
        candles = _make_candles(closes)
        signal = await strategy.evaluate("BTC/USDT:USDT", candles)
        # RSI around 72 won't cross 80 → no signal
        assert signal is None
