"""
Tests for CandleAggregator — timeframe utilities and candle resampling.
"""
from datetime import datetime, timedelta

import pytest

from robo.market_data.candle_aggregator import (
    TF_MINUTES,
    aggregate_candles,
    align_timestamp,
    tf_to_minutes,
    tf_to_timedelta,
)
from robo.market_data.ohlcv_store import CandleData


# ── tf_to_minutes ─────────────────────────────────────────────────

class TestTfToMinutes:
    def test_known_timeframes(self):
        assert tf_to_minutes("1m") == 1
        assert tf_to_minutes("5m") == 5
        assert tf_to_minutes("15m") == 15
        assert tf_to_minutes("1h") == 60
        assert tf_to_minutes("4h") == 240
        assert tf_to_minutes("1d") == 1440
        assert tf_to_minutes("1w") == 10080

    def test_unknown_raises(self):
        with pytest.raises(ValueError, match="Unknown timeframe"):
            tf_to_minutes("2d")


class TestTfToTimedelta:
    def test_returns_timedelta(self):
        td = tf_to_timedelta("1h")
        assert td == timedelta(hours=1)

    def test_5m(self):
        td = tf_to_timedelta("5m")
        assert td == timedelta(minutes=5)


# ── align_timestamp ───────────────────────────────────────────────

class TestAlignTimestamp:
    def test_align_5m(self):
        dt = datetime(2026, 1, 1, 14, 23, 17)
        assert align_timestamp(dt, "5m") == datetime(2026, 1, 1, 14, 20, 0)

    def test_align_15m(self):
        dt = datetime(2026, 1, 1, 14, 23, 17)
        assert align_timestamp(dt, "15m") == datetime(2026, 1, 1, 14, 15, 0)

    def test_align_1h(self):
        dt = datetime(2026, 1, 1, 14, 23, 17)
        assert align_timestamp(dt, "1h") == datetime(2026, 1, 1, 14, 0, 0)

    def test_align_4h(self):
        dt = datetime(2026, 1, 1, 14, 23, 17)
        assert align_timestamp(dt, "4h") == datetime(2026, 1, 1, 12, 0, 0)

    def test_align_1d(self):
        dt = datetime(2026, 1, 1, 14, 23, 17)
        assert align_timestamp(dt, "1d") == datetime(2026, 1, 1, 0, 0, 0)

    def test_align_1w_weekday(self):
        # 2026-02-22 is a Sunday (weekday=6)
        dt = datetime(2026, 2, 22, 10, 30)
        aligned = align_timestamp(dt, "1w")
        assert aligned == datetime(2026, 2, 16, 0, 0, 0)  # Monday

    def test_align_already_aligned(self):
        dt = datetime(2026, 1, 1, 14, 0, 0)
        assert align_timestamp(dt, "1h") == dt


# ── aggregate_candles ─────────────────────────────────────────────

def _candle(ts: datetime, o: float, h: float, l: float, c: float, v: float) -> CandleData:
    return CandleData(timestamp=ts, open=o, high=h, low=l, close=c, volume=v)


class TestAggregateCandles:
    def test_5m_to_1h(self):
        """Aggregate twelve 5m candles into one 1h candle."""
        base = datetime(2026, 1, 1, 14, 0)
        candles = [
            _candle(base + timedelta(minutes=5 * i), 100 + i, 110 + i, 90 + i, 101 + i, 100)
            for i in range(12)
        ]
        result = aggregate_candles(candles, "1h")
        assert len(result) == 1
        agg = result[0]
        assert agg.timestamp == datetime(2026, 1, 1, 14, 0)
        assert agg.open == 100      # first candle's open
        assert agg.close == 112     # last candle's close
        assert agg.high == 121      # max high
        assert agg.low == 90        # min low
        assert agg.volume == 1200   # sum volume

    def test_spanning_two_hours(self):
        """5m candles spanning 14:00–15:04 produce 2 hourly candles."""
        base = datetime(2026, 1, 1, 14, 0)
        candles = [
            _candle(base + timedelta(minutes=5 * i), 100, 105, 95, 100, 100)
            for i in range(14)  # 0..65 minutes → 14:00 and 15:00 buckets
        ]
        result = aggregate_candles(candles, "1h")
        assert len(result) == 2
        assert result[0].timestamp == datetime(2026, 1, 1, 14, 0)
        assert result[1].timestamp == datetime(2026, 1, 1, 15, 0)
        assert result[0].volume == 1200  # 12 candles in first hour
        assert result[1].volume == 200   # 2 candles in second hour

    def test_empty_input(self):
        assert aggregate_candles([], "1h") == []

    def test_single_candle(self):
        c = _candle(datetime(2026, 1, 1, 14, 5), 100, 110, 90, 105, 500)
        result = aggregate_candles([c], "1h")
        assert len(result) == 1
        assert result[0].open == 100
        assert result[0].close == 105
