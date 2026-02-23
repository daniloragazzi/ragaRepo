"""
Tests for MSSDetector — swing detection and market structure break.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest

from robo.core.event_bus import EventBus
from robo.core.events import (
    CandleClosedEvent,
    Direction,
    EventType,
    MSSConfirmedEvent,
    Signal,
)
from robo.market_data.ohlcv_store import CandleData, OHLCVStore
from robo.signals.mss_detector import (
    MSSDetector,
    find_all_swing_highs,
    find_all_swing_lows,
    find_swing_high,
    find_swing_low,
)
from robo.signals.signal_manager import SignalManager


# ── Helpers ───────────────────────────────────────────────────────

T0 = datetime(2026, 1, 1, 0, 0)


def _candle(
    ts: datetime,
    high: float,
    low: float,
    close: float,
    o: float = 100.0,
    vol: float = 1000.0,
) -> CandleData:
    return CandleData(timestamp=ts, open=o, high=high, low=low, close=close, volume=vol)


def _signal(
    pair: str = "BTC/USDT:USDT",
    direction: Direction = Direction.SHORT,
) -> Signal:
    return Signal(
        strategy_name="rsi_1h",
        pair=pair,
        direction=direction,
        timeframe="1h",
        signal_price=100.0,
        invalidation_price=110.0,
        rsi_value=72.0,
    )


# ── Swing Detection Tests ────────────────────────────────────────

class TestFindSwingHigh:

    def test_clear_swing_high(self):
        """Peak in the middle with lower highs on each side."""
        candles = []
        highs = [100, 101, 102, 103, 110, 103, 102, 101, 100, 99, 98]
        for i, h in enumerate(highs):
            candles.append(_candle(T0 + timedelta(minutes=5 * i), high=h, low=90, close=95))

        result = find_swing_high(candles, lookback=2)
        assert result == 110

    def test_swing_high_lookback_5(self):
        """Swing high with lookback=5 requires 5 lower candles each side."""
        # Create a V-shape: 5 ascending + peak + 5 descending
        highs = [100, 101, 102, 103, 104, 120, 104, 103, 102, 101, 100]
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=h, low=90, close=95)
            for i, h in enumerate(highs)
        ]
        result = find_swing_high(candles, lookback=5)
        assert result == 120

    def test_no_swing_high_too_few_candles(self):
        """Not enough candles for lookback → None."""
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=100 + i, low=90, close=95)
            for i in range(5)
        ]
        result = find_swing_high(candles, lookback=5)
        assert result is None

    def test_finds_most_recent_swing_high(self):
        """When multiple swing highs exist, returns the most recent."""
        # Two peaks: one at index 3, another at index 9
        highs = [100, 101, 102, 115, 102, 101, 100, 101, 102, 112, 102, 101, 100]
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=h, low=90, close=95)
            for i, h in enumerate(highs)
        ]
        result = find_swing_high(candles, lookback=2)
        assert result == 112  # most recent


class TestFindSwingLow:

    def test_clear_swing_low(self):
        """Trough in the middle with higher lows on each side."""
        lows = [100, 99, 98, 97, 85, 97, 98, 99, 100, 101, 102]
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=110, low=l, close=105)
            for i, l in enumerate(lows)
        ]
        result = find_swing_low(candles, lookback=2)
        assert result == 85

    def test_no_swing_low_too_few_candles(self):
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=110, low=100 - i, close=105)
            for i in range(5)
        ]
        result = find_swing_low(candles, lookback=5)
        assert result is None

    def test_finds_most_recent_swing_low(self):
        lows = [100, 99, 98, 80, 98, 99, 100, 99, 98, 85, 98, 99, 100]
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=110, low=l, close=105)
            for i, l in enumerate(lows)
        ]
        result = find_swing_low(candles, lookback=2)
        assert result == 85


# ── MSS Detector Integration Tests ───────────────────────────────

class TestMSSDetector:

    @pytest.fixture
    def bus(self):
        return EventBus()

    @pytest.fixture
    def store(self):
        return OHLCVStore(max_candles=200)

    @pytest.fixture
    def signal_mgr(self, bus):
        return SignalManager(bus, default_timeout=100)

    async def test_bearish_mss_confirmed(self, bus, store, signal_mgr):
        """
        SHORT signal + price breaks below swing low → MSS CONFIRMED.
        """
        mss_events: list[MSSConfirmedEvent] = []
        bus.subscribe(EventType.MSS_CONFIRMED, lambda e: mss_events.append(e))

        detector = MSSDetector(bus, store, signal_mgr, swing_lookback=2)
        detector.start()

        # Register active SHORT signal
        sig = _signal(direction=Direction.SHORT)
        await signal_mgr._on_signal_generated(sig)

        # Build 5min candles with a clear swing high and swing low
        # Pattern: ascending → peak(110) → descending → trough(85) → slight recovery
        highs = [100, 102, 104, 110, 104, 102, 100, 98, 96, 90, 92, 94]
        lows =  [90,  92,  94,  100, 94,  92,  90,  88, 86, 85, 87, 89]
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=h, low=l, close=(h + l) / 2)
            for i, (h, l) in enumerate(zip(highs, lows))
        ]
        store.add_candles("BTC/USDT:USDT", "5m", candles)

        # Fire a candle that breaks below the swing low (85)
        break_event = CandleClosedEvent(
            pair="BTC/USDT:USDT",
            timeframe="5m",
            timestamp=T0 + timedelta(minutes=60),
            open=88,
            high=89,
            low=83,
            close=84,   # closes below swing low of 85
            volume=1000,
        )
        await detector._on_candle_closed(break_event)

        # Process bus
        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert len(mss_events) == 1
        assert mss_events[0].direction == Direction.SHORT
        assert mss_events[0].swing_low == 85
        # swing_high must be from the SAME impulse leg (peak before trough)
        assert mss_events[0].swing_high == 110

    async def test_bullish_mss_confirmed(self, bus, store, signal_mgr):
        """
        LONG signal + price breaks above swing high → MSS CONFIRMED.
        """
        mss_events: list[MSSConfirmedEvent] = []
        bus.subscribe(EventType.MSS_CONFIRMED, lambda e: mss_events.append(e))

        detector = MSSDetector(bus, store, signal_mgr, swing_lookback=2)
        detector.start()

        sig = _signal(direction=Direction.LONG)
        await signal_mgr._on_signal_generated(sig)

        # Pattern: descending → trough(85) → ascending → peak(110) → slight pullback
        highs = [110, 108, 106, 100, 106, 108, 110, 112, 114, 120, 118, 116]
        lows =  [100, 98,  96,  85,  96,  98,  100, 102, 104, 110, 108, 106]
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=h, low=l, close=(h + l) / 2)
            for i, (h, l) in enumerate(zip(highs, lows))
        ]
        store.add_candles("BTC/USDT:USDT", "5m", candles)

        # Fire a candle that breaks above swing high (120)
        break_event = CandleClosedEvent(
            pair="BTC/USDT:USDT",
            timeframe="5m",
            timestamp=T0 + timedelta(minutes=60),
            open=119,
            high=122,
            low=118,
            close=121,  # closes above swing high of 120
            volume=1000,
        )
        await detector._on_candle_closed(break_event)

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert len(mss_events) == 1
        assert mss_events[0].direction == Direction.LONG
        assert mss_events[0].swing_high == 120
        # swing_low must be from the SAME impulse leg (trough before peak)
        assert mss_events[0].swing_low == 85

    async def test_impulse_leg_pairing_long(self, bus, store, signal_mgr):
        """
        LONG: swing_low used for Fib must be the one BEFORE the broken swing_high,
        not an independent/later swing low.

        Pattern (lookback=2):
          idx:   0    1    2    3    4    5    6    7    8    9   10   11   12
          highs: 110  108  106  100  106  108  110  104  106  115  113  111  109
          lows:  100   98   96   80   96   98  100   90   96  105  103  101   99

        Swing lows (lookback=2): idx=3 (80), idx=7 (90)
        Swing highs (lookback=2): idx=9 (115)

        Break above 115 → MSS confirmed.
        OLD logic would pick swing_low = 90 (most recent, idx=7, fine)
        But the correct impulse leg is: low at idx=7 (90) → high at idx=9 (115)
        NOT: low at idx=3 (80) and high at idx=9 independently.
        """
        mss_events: list[MSSConfirmedEvent] = []
        bus.subscribe(EventType.MSS_CONFIRMED, lambda e: mss_events.append(e))

        detector = MSSDetector(bus, store, signal_mgr, swing_lookback=2)
        detector.start()

        sig = _signal(direction=Direction.LONG)
        await signal_mgr._on_signal_generated(sig)

        highs = [110, 108, 106, 100, 106, 108, 110, 104, 106, 115, 113, 111, 109]
        lows  = [100,  98,  96,  80,  96,  98, 100,  90,  96, 105, 103, 101,  99]
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=h, low=l, close=(h + l) / 2)
            for i, (h, l) in enumerate(zip(highs, lows))
        ]
        store.add_candles("BTC/USDT:USDT", "5m", candles)

        break_event = CandleClosedEvent(
            pair="BTC/USDT:USDT", timeframe="5m",
            timestamp=T0 + timedelta(minutes=65),
            open=114, high=117, low=114, close=116, volume=1000,
        )
        await detector._on_candle_closed(break_event)

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try: await bus_task
        except asyncio.CancelledError: pass

        assert len(mss_events) == 1
        assert mss_events[0].swing_high == 115
        # Must use the swing low BEFORE the swing high (idx=7, 90),
        # not the deeper but earlier one (idx=3, 80)
        assert mss_events[0].swing_low == 90

    async def test_impulse_leg_pairing_short(self, bus, store, signal_mgr):
        """
        SHORT: swing_high used for Fib must be the one BEFORE the broken swing_low,
        not an independent/earlier swing high.

        Pattern (lookback=2):
          idx:   0    1    2    3    4    5    6    7    8    9   10   11   12
          highs: 100  102  104  120  104  102  100  110  104  95   97   99  101
          lows:   90   92   94  110   94   92   90  100   94  85   87   89   91

        Swing highs (lookback=2): idx=3 (120), idx=7 (110)
        Swing lows (lookback=2): idx=9 (85)

        Break below 85 → MSS confirmed.
        swing_high should be 110 (idx=7, before the swing low), not 120.
        """
        mss_events: list[MSSConfirmedEvent] = []
        bus.subscribe(EventType.MSS_CONFIRMED, lambda e: mss_events.append(e))

        detector = MSSDetector(bus, store, signal_mgr, swing_lookback=2)
        detector.start()

        sig = _signal(direction=Direction.SHORT)
        await signal_mgr._on_signal_generated(sig)

        highs = [100, 102, 104, 120, 104, 102, 100, 110, 104,  95,  97,  99, 101]
        lows  = [ 90,  92,  94, 110,  94,  92,  90, 100,  94,  85,  87,  89,  91]
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=h, low=l, close=(h + l) / 2)
            for i, (h, l) in enumerate(zip(highs, lows))
        ]
        store.add_candles("BTC/USDT:USDT", "5m", candles)

        break_event = CandleClosedEvent(
            pair="BTC/USDT:USDT", timeframe="5m",
            timestamp=T0 + timedelta(minutes=65),
            open=86, high=87, low=82, close=83, volume=1000,
        )
        await detector._on_candle_closed(break_event)

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try: await bus_task
        except asyncio.CancelledError: pass

        assert len(mss_events) == 1
        assert mss_events[0].swing_low == 85
        # Must use the swing high BEFORE the swing low (idx=7, 110),
        # not the higher but earlier one (idx=3, 120)
        assert mss_events[0].swing_high == 110

    async def test_min_impulse_ratio_skips_micro_ranges(self, bus, store, signal_mgr):
        """
        When the most recent swing pair has a tiny range (< min_impulse_ratio),
        the detector should walk backwards and use a larger structural pair.

        Pattern (lookback=2, min_impulse_ratio=0.02 = 2%):
          LONG scenario with two swing pairs:
            - Recent micro pair: SH=1005 (idx=11), SL=1001 (idx=9) → range 4 (0.4%)
            - Larger pair:       SH=1030  (idx=5), SL=980  (idx=3) → range 50 (5.0%)

          Close=1006 breaks above both SHs (1005 and 1030? No, 1006 < 1030).
          Actually, 1006 only breaks above 1005 (the micro one).
          With min_impulse_ratio=0.02, the micro pair is skipped.
          But the older SH=1030 is NOT broken (1006 < 1030) → no MSS at all.

          So let's adjust: close=1032 breaks above both.
        """
        mss_events: list[MSSConfirmedEvent] = []
        bus.subscribe(EventType.MSS_CONFIRMED, lambda e: mss_events.append(e))

        # Use min_impulse_ratio=0.02 (2%)
        detector = MSSDetector(bus, store, signal_mgr, swing_lookback=2, min_impulse_ratio=0.02)
        detector.start()

        sig = _signal(direction=Direction.LONG)
        await signal_mgr._on_signal_generated(sig)

        # Build candles with two swing pairs:
        # Larger structure: SL at idx=3 (low=980), SH at idx=5 (high=1030)
        # Micro structure:  SL at idx=9 (low=1001), SH at idx=11 (high=1005)
        highs = [1010, 1008, 1006, 985, 1006, 1030, 1008, 1006, 1004, 1002, 1004, 1005, 1003, 1001, 999]
        lows  = [1000,  998,  996, 980,  996, 1020,  998,  996,  994, 1001,  994, 1000,  993,  991, 989]
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=h, low=l, close=(h + l) / 2)
            for i, (h, l) in enumerate(zip(highs, lows))
        ]
        store.add_candles("BTC/USDT:USDT", "5m", candles)

        # Close at 1032 → breaks above SH=1005 AND SH=1030
        break_event = CandleClosedEvent(
            pair="BTC/USDT:USDT", timeframe="5m",
            timestamp=T0 + timedelta(minutes=75),
            open=1028, high=1033, low=1027, close=1032, volume=1000,
        )
        await detector._on_candle_closed(break_event)

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try: await bus_task
        except asyncio.CancelledError: pass

        assert len(mss_events) == 1
        # Should skip the micro pair (SH=1005/SL=1001, range=4, 0.4%)
        # and use the larger pair (SH=1030/SL=980, range=50, 5.0%)
        assert mss_events[0].swing_high == 1030
        assert mss_events[0].swing_low == 980

    async def test_min_impulse_ratio_no_mss_if_only_micro(self, bus, store, signal_mgr):
        """
        When only micro-range pairs exist and the candle only breaks
        the micro SH, no MSS should fire (significant structure not broken).
        """
        mss_events: list[MSSConfirmedEvent] = []
        bus.subscribe(EventType.MSS_CONFIRMED, lambda e: mss_events.append(e))

        detector = MSSDetector(bus, store, signal_mgr, swing_lookback=2, min_impulse_ratio=0.02)
        detector.start()

        sig = _signal(direction=Direction.LONG)
        await signal_mgr._on_signal_generated(sig)

        # Only one swing pair, micro: SH=1005 (idx=5), SL=1001 (idx=3)
        highs = [1010, 1008, 1006, 1002, 1006, 1005, 1003, 1001, 999, 997, 995]
        lows  = [1000,  998,  996, 1001,  996, 1000,  993,  991, 989, 987, 985]
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=h, low=l, close=(h + l) / 2)
            for i, (h, l) in enumerate(zip(highs, lows))
        ]
        store.add_candles("BTC/USDT:USDT", "5m", candles)

        # Close at 1006 → breaks above SH=1005 only
        break_event = CandleClosedEvent(
            pair="BTC/USDT:USDT", timeframe="5m",
            timestamp=T0 + timedelta(minutes=55),
            open=1003, high=1007, low=1002, close=1006, volume=1000,
        )
        await detector._on_candle_closed(break_event)

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try: await bus_task
        except asyncio.CancelledError: pass

        # No MSS: the only pair is micro (range 4, 0.4% < 2%)
        assert len(mss_events) == 0

    async def test_no_mss_without_active_signal(self, bus, store, signal_mgr):
        """No MSS event when there's no active signal for the pair."""
        mss_events = []
        bus.subscribe(EventType.MSS_CONFIRMED, lambda e: mss_events.append(e))

        detector = MSSDetector(bus, store, signal_mgr, swing_lookback=2)
        detector.start()

        # Add candles but no signal
        highs = [100, 102, 104, 110, 104, 102, 100, 98, 96, 90, 92, 94]
        lows =  [90,  92,  94,  100, 94,  92,  90,  88, 86, 85, 87, 89]
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=h, low=l, close=(h + l) / 2)
            for i, (h, l) in enumerate(zip(highs, lows))
        ]
        store.add_candles("BTC/USDT:USDT", "5m", candles)

        break_event = CandleClosedEvent(
            pair="BTC/USDT:USDT", timeframe="5m",
            timestamp=T0 + timedelta(minutes=60),
            open=88, high=89, low=83, close=84, volume=1000,
        )
        await detector._on_candle_closed(break_event)

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert len(mss_events) == 0

    async def test_no_duplicate_mss_for_same_signal(self, bus, store, signal_mgr):
        """Same signal should not trigger MSS twice."""
        mss_events = []
        bus.subscribe(EventType.MSS_CONFIRMED, lambda e: mss_events.append(e))

        detector = MSSDetector(bus, store, signal_mgr, swing_lookback=2)
        detector.start()

        sig = _signal(direction=Direction.SHORT)
        await signal_mgr._on_signal_generated(sig)

        highs = [100, 102, 104, 110, 104, 102, 100, 98, 96, 90, 92, 94]
        lows =  [90,  92,  94,  100, 94,  92,  90,  88, 86, 85, 87, 89]
        candles = [
            _candle(T0 + timedelta(minutes=5 * i), high=h, low=l, close=(h + l) / 2)
            for i, (h, l) in enumerate(zip(highs, lows))
        ]
        store.add_candles("BTC/USDT:USDT", "5m", candles)

        break_event = CandleClosedEvent(
            pair="BTC/USDT:USDT", timeframe="5m",
            timestamp=T0 + timedelta(minutes=60),
            open=88, high=89, low=83, close=84, volume=1000,
        )

        # Trigger twice
        await detector._on_candle_closed(break_event)
        await detector._on_candle_closed(break_event)

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert len(mss_events) == 1  # only one

    async def test_ignores_non_5m_candles(self, bus, store, signal_mgr):
        """MSS detection should only process 5m candles."""
        mss_events = []
        bus.subscribe(EventType.MSS_CONFIRMED, lambda e: mss_events.append(e))

        detector = MSSDetector(bus, store, signal_mgr, swing_lookback=2)
        detector.start()

        sig = _signal(direction=Direction.SHORT)
        await signal_mgr._on_signal_generated(sig)

        # 1h candle should not trigger MSS check
        event_1h = CandleClosedEvent(
            pair="BTC/USDT:USDT", timeframe="1h",
            timestamp=T0, open=100, high=110, low=80, close=82, volume=1000,
        )
        await detector._on_candle_closed(event_1h)

        assert len(mss_events) == 0
