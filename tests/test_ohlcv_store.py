"""
Tests for OHLCVStore — in-memory candle cache with close detection.
"""
from datetime import datetime, timedelta

import pytest

from robo.market_data.ohlcv_store import CandleData, OHLCVStore


def _candle(ts: datetime, close: float = 100.0) -> CandleData:
    """Helper to create a candle with sensible defaults."""
    return CandleData(
        timestamp=ts, open=100.0, high=105.0, low=95.0,
        close=close, volume=1000.0,
    )


T0 = datetime(2026, 1, 1, 0, 0)


class TestAddCandles:
    """Tests for historical (bulk) candle loading."""

    def test_stores_all_candles(self):
        store = OHLCVStore(max_candles=100)
        candles = [_candle(T0 + timedelta(hours=i)) for i in range(5)]
        store.add_candles("BTC/USDT", "1h", candles)
        assert store.count("BTC/USDT", "1h") == 5

    def test_evicts_oldest_when_full(self):
        store = OHLCVStore(max_candles=3)
        candles = [_candle(T0 + timedelta(hours=i)) for i in range(5)]
        store.add_candles("BTC/USDT", "1h", candles)
        assert store.count("BTC/USDT", "1h") == 3
        closed = store.get_closed("BTC/USDT", "1h")
        # Oldest surviving candle should be index 2
        assert closed[0].timestamp == T0 + timedelta(hours=2)

    def test_multiple_pairs_independent(self):
        store = OHLCVStore()
        store.add_candles("BTC/USDT", "1h", [_candle(T0)])
        store.add_candles("ETH/USDT", "1h", [_candle(T0)])
        assert store.count("BTC/USDT", "1h") == 1
        assert store.count("ETH/USDT", "1h") == 1

    def test_same_pair_different_tf_independent(self):
        store = OHLCVStore()
        store.add_candles("BTC/USDT", "5m", [_candle(T0)])
        store.add_candles("BTC/USDT", "1h", [_candle(T0), _candle(T0 + timedelta(hours=1))])
        assert store.count("BTC/USDT", "5m") == 1
        assert store.count("BTC/USDT", "1h") == 2


class TestUpdate:
    """Tests for live WebSocket candle close detection."""

    def test_first_update_returns_none(self):
        store = OHLCVStore()
        result = store.update("BTC/USDT", "5m", _candle(T0))
        assert result is None

    def test_same_timestamp_returns_none(self):
        store = OHLCVStore()
        store.update("BTC/USDT", "5m", _candle(T0, close=100))
        result = store.update("BTC/USDT", "5m", _candle(T0, close=102))
        assert result is None

    def test_new_timestamp_returns_closed_candle(self):
        store = OHLCVStore()
        t1 = T0
        t2 = T0 + timedelta(minutes=5)

        store.update("BTC/USDT", "5m", _candle(t1, close=100))
        # Update the forming candle
        store.update("BTC/USDT", "5m", _candle(t1, close=102))
        # New timestamp → previous candle closed
        closed = store.update("BTC/USDT", "5m", _candle(t2, close=103))

        assert closed is not None
        assert closed.timestamp == t1
        assert closed.close == 102  # last update value

    def test_closed_candle_added_to_buffer(self):
        store = OHLCVStore()
        t1 = T0
        t2 = T0 + timedelta(minutes=5)

        store.update("BTC/USDT", "5m", _candle(t1))
        store.update("BTC/USDT", "5m", _candle(t2))

        closed = store.get_closed("BTC/USDT", "5m")
        assert len(closed) == 1
        assert closed[0].timestamp == t1

    def test_forming_not_in_closed_buffer(self):
        store = OHLCVStore()
        t1 = T0
        t2 = T0 + timedelta(minutes=5)

        store.update("BTC/USDT", "5m", _candle(t1))
        store.update("BTC/USDT", "5m", _candle(t2))

        forming = store.get_forming("BTC/USDT", "5m")
        assert forming is not None
        assert forming.timestamp == t2

    def test_dedup_skips_already_closed_timestamps(self):
        """After historical load, WS candles with old timestamps are skipped."""
        store = OHLCVStore()
        # Historical load: T0, T0+5m, T0+10m
        candles = [_candle(T0 + timedelta(minutes=5 * i)) for i in range(3)]
        store.add_candles("BTC/USDT", "5m", candles)

        # WS sends candle with timestamp of T0+5m (already closed)
        result = store.update("BTC/USDT", "5m", _candle(T0 + timedelta(minutes=5)))
        assert result is None
        # Buffer should still have exactly 3
        assert store.count("BTC/USDT", "5m") == 3

    def test_ws_after_history_detects_new_close(self):
        """WS candle newer than history triggers close detection correctly."""
        store = OHLCVStore()
        # Historical: T0 through T0+10m (3 candles)
        candles = [_candle(T0 + timedelta(minutes=5 * i)) for i in range(3)]
        store.add_candles("BTC/USDT", "5m", candles)

        t_new = T0 + timedelta(minutes=15)
        t_next = T0 + timedelta(minutes=20)

        # First WS candle (forming)
        store.update("BTC/USDT", "5m", _candle(t_new, close=110))
        # Next WS candle → closes the previous
        closed = store.update("BTC/USDT", "5m", _candle(t_next, close=112))

        assert closed is not None
        assert closed.timestamp == t_new
        assert closed.close == 110
        assert store.count("BTC/USDT", "5m") == 4  # 3 historical + 1 closed

    def test_multiple_closes_in_sequence(self):
        """Multiple sequential timestamp changes all detected."""
        store = OHLCVStore()
        times = [T0 + timedelta(minutes=5 * i) for i in range(5)]

        closed_list = []
        for t in times:
            c = store.update("BTC/USDT", "5m", _candle(t))
            if c is not None:
                closed_list.append(c)

        # First candle becomes forming, each subsequent timestamp closes the previous
        # 5 updates → 4 closes (first one has nothing to close)
        assert len(closed_list) == 4
        assert store.count("BTC/USDT", "5m") == 4


class TestReadAccess:
    """Tests for read methods."""

    def test_get_closes_returns_close_prices(self):
        store = OHLCVStore()
        candles = [
            CandleData(T0 + timedelta(hours=i), 100, 105, 95, 100 + i, 1000)
            for i in range(3)
        ]
        store.add_candles("BTC/USDT", "1h", candles)
        assert store.get_closes("BTC/USDT", "1h") == [100, 101, 102]

    def test_get_closes_with_limit(self):
        store = OHLCVStore()
        candles = [
            CandleData(T0 + timedelta(hours=i), 100, 105, 95, 100 + i, 1000)
            for i in range(5)
        ]
        store.add_candles("BTC/USDT", "1h", candles)
        assert store.get_closes("BTC/USDT", "1h", limit=2) == [103, 104]

    def test_get_highs_and_lows(self):
        store = OHLCVStore()
        c1 = CandleData(T0, 100, 110, 90, 105, 1000)
        c2 = CandleData(T0 + timedelta(hours=1), 105, 115, 95, 108, 1000)
        store.add_candles("BTC/USDT", "1h", [c1, c2])
        assert store.get_highs("BTC/USDT", "1h") == [110, 115]
        assert store.get_lows("BTC/USDT", "1h") == [90, 95]

    def test_latest_closed(self):
        store = OHLCVStore()
        candles = [_candle(T0 + timedelta(hours=i)) for i in range(3)]
        store.add_candles("BTC/USDT", "1h", candles)
        assert store.latest_closed("BTC/USDT", "1h").timestamp == T0 + timedelta(hours=2)

    def test_empty_store_returns_defaults(self):
        store = OHLCVStore()
        assert store.get_closed("BTC/USDT", "1h") == []
        assert store.get_closes("BTC/USDT", "1h") == []
        assert store.latest_closed("BTC/USDT", "1h") is None
        assert store.get_forming("BTC/USDT", "1h") is None
        assert store.count("BTC/USDT", "1h") == 0

    def test_pairs_timeframes(self):
        store = OHLCVStore()
        store.add_candles("BTC/USDT", "1h", [_candle(T0)])
        store.add_candles("ETH/USDT", "5m", [_candle(T0)])
        pts = store.pairs_timeframes()
        assert ("BTC/USDT", "1h") in pts
        assert ("ETH/USDT", "5m") in pts
        assert len(pts) == 2
