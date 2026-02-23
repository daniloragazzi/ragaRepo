"""
Tests for SignalManager — signal lifecycle management.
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
    Signal,
)
from robo.signals.signal_manager import SignalManager


# ── Helpers ───────────────────────────────────────────────────────

def _signal(
    pair: str = "BTC/USDT:USDT",
    direction: Direction = Direction.SHORT,
    inv_price: float = 50000.0,
) -> Signal:
    return Signal(
        strategy_name="rsi_1h",
        pair=pair,
        direction=direction,
        timeframe="1h",
        signal_price=48000.0,
        invalidation_price=inv_price,
        rsi_value=72.0,
    )


def _candle_event(
    pair: str = "BTC/USDT:USDT",
    high: float = 49000.0,
    low: float = 47000.0,
    close: float = 48000.0,
    tf: str = "5m",
) -> CandleClosedEvent:
    return CandleClosedEvent(
        pair=pair,
        timeframe=tf,
        timestamp=datetime.utcnow(),
        open=48000.0,
        high=high,
        low=low,
        close=close,
        volume=100.0,
    )


# ── Tests ─────────────────────────────────────────────────────────

class TestSignalManager:

    @pytest.fixture
    def bus(self):
        return EventBus()

    @pytest.fixture
    def mgr(self, bus):
        return SignalManager(bus, default_timeout=5)

    async def test_registers_signal(self, mgr):
        """Signal is registered and retrievable."""
        sig = _signal()
        await mgr._on_signal_generated(sig)
        assert mgr.active_count() == 1
        assert mgr.get_active_signal("rsi_1h", "BTC/USDT:USDT") is sig

    async def test_replaces_existing_signal(self, mgr, bus):
        """New signal for same strategy+pair replaces the old one."""
        sig1 = _signal(inv_price=50000)
        sig2 = _signal(inv_price=51000)

        cancelled = []
        bus.subscribe(EventType.SIGNAL_CANCELLED, lambda e: cancelled.append(e))

        await mgr._on_signal_generated(sig1)
        await mgr._on_signal_generated(sig2)

        # Process bus events
        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert mgr.active_count() == 1
        assert mgr.get_active_signal("rsi_1h", "BTC/USDT:USDT") is sig2
        assert len(cancelled) == 1

    async def test_timeout_cancels_signal(self, mgr, bus):
        """Signal cancelled after max candles elapsed."""
        sig = _signal()
        await mgr._on_signal_generated(sig)

        cancelled = []
        bus.subscribe(EventType.SIGNAL_CANCELLED, lambda e: cancelled.append(e))

        # Send 5 candle events (timeout=5)
        for _ in range(5):
            await mgr._on_candle_closed(_candle_event())

        # Process bus
        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert mgr.active_count() == 0
        assert len(cancelled) == 1
        assert cancelled[0]["reason"] == "timeout"

    async def test_price_invalidation_short(self, mgr, bus):
        """SHORT signal cancelled when high exceeds invalidation price."""
        sig = _signal(direction=Direction.SHORT, inv_price=50000)
        await mgr._on_signal_generated(sig)

        cancelled = []
        bus.subscribe(EventType.SIGNAL_CANCELLED, lambda e: cancelled.append(e))

        # Price exceeds invalidation
        await mgr._on_candle_closed(_candle_event(high=50001))

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert mgr.active_count() == 0
        assert cancelled[0]["reason"] == "price_invalidation"

    async def test_price_invalidation_long(self, mgr, bus):
        """LONG signal cancelled when low drops below invalidation price."""
        sig = _signal(direction=Direction.LONG, inv_price=45000)
        await mgr._on_signal_generated(sig)

        cancelled = []
        bus.subscribe(EventType.SIGNAL_CANCELLED, lambda e: cancelled.append(e))

        await mgr._on_candle_closed(_candle_event(low=44999))

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert mgr.active_count() == 0
        assert cancelled[0]["reason"] == "price_invalidation"

    async def test_no_invalidation_within_range(self, mgr):
        """Signal survives when price stays within range."""
        sig = _signal(direction=Direction.SHORT, inv_price=50000)
        await mgr._on_signal_generated(sig)

        # Price stays below invalidation
        await mgr._on_candle_closed(_candle_event(high=49999))

        assert mgr.active_count() == 1

    async def test_ignores_non_5m_candles(self, mgr):
        """Only 5min candles should be processed for timeout/invalidation."""
        sig = _signal()
        await mgr._on_signal_generated(sig)

        # 1h candle should be ignored
        await mgr._on_candle_closed(_candle_event(tf="1h"))

        assert mgr.active_count() == 1

    async def test_get_all_active(self, mgr):
        """get_all_active returns all non-invalidated signals."""
        sig1 = _signal(pair="BTC/USDT:USDT")
        sig2 = _signal(pair="ETH/USDT:USDT")
        await mgr._on_signal_generated(sig1)
        await mgr._on_signal_generated(sig2)

        actives = mgr.get_all_active()
        assert len(actives) == 2

    async def test_different_pairs_tracked_independently(self, mgr):
        """Signals for different pairs are tracked separately."""
        sig_btc = _signal(pair="BTC/USDT:USDT", inv_price=50000)
        sig_eth = _signal(pair="ETH/USDT:USDT", inv_price=3000)
        await mgr._on_signal_generated(sig_btc)
        await mgr._on_signal_generated(sig_eth)

        # Invalidate only BTC
        await mgr._on_candle_closed(_candle_event(pair="BTC/USDT:USDT", high=50001))

        assert mgr.active_count() == 1
        assert mgr.get_active_signal("rsi_1h", "ETH/USDT:USDT") is sig_eth
