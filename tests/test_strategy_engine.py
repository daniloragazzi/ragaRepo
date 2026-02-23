"""
Tests for StrategyRegistry and StrategyEngine.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Optional

import pytest

from robo.core.event_bus import EventBus
from robo.core.events import (
    CandleClosedEvent,
    Direction,
    EventType,
    Signal,
)
from robo.market_data.ohlcv_store import CandleData, OHLCVStore
from robo.strategies.base_strategy import BaseStrategy
from robo.strategies.strategy_engine import StrategyEngine, StrategyRegistry


# ── Stub Strategy ─────────────────────────────────────────────────

class _StubStrategy(BaseStrategy):
    """Strategy stub that returns a pre-configured signal or None."""

    def __init__(
        self,
        name: str = "stub",
        timeframe: str = "1h",
        pairs: list[str] | None = None,
        signal: Signal | None = None,
    ):
        self.name = name
        self.timeframe = timeframe
        self.pairs = pairs or ["BTC/USDT:USDT"]
        self._signal = signal
        self.evaluate_calls: list[tuple[str, int]] = []

    async def evaluate(self, pair: str, candles: list[CandleData]) -> Optional[Signal]:
        self.evaluate_calls.append((pair, len(candles)))
        return self._signal


T0 = datetime(2026, 1, 1)


def _candle(ts: datetime) -> CandleData:
    return CandleData(timestamp=ts, open=100, high=110, low=90, close=105, volume=1000)


# ── Registry Tests ────────────────────────────────────────────────

class TestStrategyRegistry:

    def test_register_and_get(self):
        reg = StrategyRegistry()
        s = _StubStrategy(name="test_s")
        reg.register(s)
        assert reg.get("test_s") is s
        assert reg.count() == 1

    def test_duplicate_raises(self):
        reg = StrategyRegistry()
        reg.register(_StubStrategy(name="dup"))
        with pytest.raises(ValueError, match="already registered"):
            reg.register(_StubStrategy(name="dup"))

    def test_get_missing_returns_none(self):
        reg = StrategyRegistry()
        assert reg.get("nope") is None

    def test_get_by_timeframe(self):
        reg = StrategyRegistry()
        s1h = _StubStrategy(name="s1h", timeframe="1h")
        s5m = _StubStrategy(name="s5m", timeframe="5m")
        reg.register(s1h)
        reg.register(s5m)
        assert reg.get_by_timeframe("1h") == [s1h]
        assert reg.get_by_timeframe("5m") == [s5m]
        assert reg.get_by_timeframe("15m") == []

    def test_all(self):
        reg = StrategyRegistry()
        s1 = _StubStrategy(name="a")
        s2 = _StubStrategy(name="b")
        reg.register(s1)
        reg.register(s2)
        assert set(s.name for s in reg.all()) == {"a", "b"}


# ── Engine Tests ──────────────────────────────────────────────────

class TestStrategyEngine:

    @pytest.fixture
    def bus(self):
        return EventBus()

    @pytest.fixture
    def store(self):
        return OHLCVStore(max_candles=200)

    async def test_dispatches_to_matching_strategy(self, bus, store):
        """CANDLE_CLOSED(1h) → strategy with tf=1h gets evaluate()."""
        stub = _StubStrategy(name="rsi_1h", timeframe="1h", pairs=["BTC/USDT:USDT"])
        reg = StrategyRegistry()
        reg.register(stub)

        engine = StrategyEngine(reg, store, bus)
        engine.start()

        # Populate store with candles
        candles = [_candle(T0 + timedelta(hours=i)) for i in range(20)]
        store.add_candles("BTC/USDT:USDT", "1h", candles)

        event = CandleClosedEvent(
            pair="BTC/USDT:USDT", timeframe="1h",
            timestamp=T0 + timedelta(hours=21),
            open=100, high=110, low=90, close=105, volume=1000,
        )
        await engine._on_candle_closed(event)

        assert len(stub.evaluate_calls) == 1
        assert stub.evaluate_calls[0][0] == "BTC/USDT:USDT"

    async def test_skips_non_matching_timeframe(self, bus, store):
        """Strategy with tf=1h should NOT be called for 5m event."""
        stub = _StubStrategy(name="rsi_1h", timeframe="1h")
        reg = StrategyRegistry()
        reg.register(stub)

        engine = StrategyEngine(reg, store, bus)
        engine.start()

        event = CandleClosedEvent(
            pair="BTC/USDT:USDT", timeframe="5m",
            timestamp=T0, open=100, high=110, low=90, close=105, volume=1000,
        )
        await engine._on_candle_closed(event)
        assert len(stub.evaluate_calls) == 0

    async def test_skips_non_matching_pair(self, bus, store):
        """Strategy only monitors BTC → should skip ETH candle."""
        stub = _StubStrategy(
            name="rsi_1h", timeframe="1h", pairs=["BTC/USDT:USDT"],
        )
        reg = StrategyRegistry()
        reg.register(stub)

        engine = StrategyEngine(reg, store, bus)
        engine.start()

        # Add candles for ETH, not BTC
        candles = [_candle(T0 + timedelta(hours=i)) for i in range(20)]
        store.add_candles("ETH/USDT:USDT", "1h", candles)

        event = CandleClosedEvent(
            pair="ETH/USDT:USDT", timeframe="1h",
            timestamp=T0, open=100, high=110, low=90, close=105, volume=1000,
        )
        await engine._on_candle_closed(event)
        assert len(stub.evaluate_calls) == 0

    async def test_publishes_signal(self, bus, store):
        """When strategy returns a Signal, engine publishes SIGNAL_GENERATED."""
        signal = Signal(
            strategy_name="rsi_1h",
            pair="BTC/USDT:USDT",
            direction=Direction.SHORT,
            timeframe="1h",
            signal_price=105.0,
            invalidation_price=115.0,
            rsi_value=72.0,
        )
        stub = _StubStrategy(
            name="rsi_1h", timeframe="1h",
            pairs=["BTC/USDT:USDT"], signal=signal,
        )
        reg = StrategyRegistry()
        reg.register(stub)

        engine = StrategyEngine(reg, store, bus)
        engine.start()

        # Populate store
        candles = [_candle(T0 + timedelta(hours=i)) for i in range(20)]
        store.add_candles("BTC/USDT:USDT", "1h", candles)

        received: list[Signal] = []
        bus.subscribe(EventType.SIGNAL_GENERATED, lambda s: received.append(s))

        event = CandleClosedEvent(
            pair="BTC/USDT:USDT", timeframe="1h",
            timestamp=T0 + timedelta(hours=21),
            open=100, high=110, low=90, close=105, volume=1000,
        )
        await engine._on_candle_closed(event)

        # The bus is sync-enqueue → need to process
        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert len(received) == 1
        assert received[0].direction == Direction.SHORT

    async def test_no_signal_published_for_none(self, bus, store):
        """Strategy returns None → no SIGNAL_GENERATED event."""
        stub = _StubStrategy(
            name="rsi_1h", timeframe="1h",
            pairs=["BTC/USDT:USDT"], signal=None,
        )
        reg = StrategyRegistry()
        reg.register(stub)

        engine = StrategyEngine(reg, store, bus)
        engine.start()

        candles = [_candle(T0 + timedelta(hours=i)) for i in range(20)]
        store.add_candles("BTC/USDT:USDT", "1h", candles)

        received = []
        bus.subscribe(EventType.SIGNAL_GENERATED, lambda s: received.append(s))

        event = CandleClosedEvent(
            pair="BTC/USDT:USDT", timeframe="1h",
            timestamp=T0 + timedelta(hours=21),
            open=100, high=110, low=90, close=105, volume=1000,
        )
        await engine._on_candle_closed(event)

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert len(received) == 0

    async def test_error_in_strategy_does_not_crash(self, bus, store):
        """If a strategy raises, the engine logs and continues."""
        class _FailStrategy(BaseStrategy):
            name = "fail"
            timeframe = "1h"
            pairs = ["BTC/USDT:USDT"]

            async def evaluate(self, pair, candles):
                raise RuntimeError("kaboom")

        reg = StrategyRegistry()
        reg.register(_FailStrategy())
        good = _StubStrategy(name="good", timeframe="1h", pairs=["BTC/USDT:USDT"])
        reg.register(good)

        engine = StrategyEngine(reg, store, bus)
        engine.start()

        candles = [_candle(T0 + timedelta(hours=i)) for i in range(20)]
        store.add_candles("BTC/USDT:USDT", "1h", candles)

        event = CandleClosedEvent(
            pair="BTC/USDT:USDT", timeframe="1h",
            timestamp=T0 + timedelta(hours=21),
            open=100, high=110, low=90, close=105, volume=1000,
        )

        # Should not raise
        await engine._on_candle_closed(event)

        # Good strategy should still have been called
        assert len(good.evaluate_calls) == 1
