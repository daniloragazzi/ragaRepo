"""
Tests for FeedManager — market data orchestration.

Uses mock exchange adapter to test:
  - Historical candle loading
  - Live candle close detection
  - CANDLE_CLOSED event emission
  - Persistence callback invocation
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any, AsyncGenerator, Optional

import pytest

from robo.core.event_bus import EventBus
from robo.core.events import CandleClosedEvent, EventType
from robo.exchanges.base_adapter import ExchangeAdapter
from robo.market_data.feed_manager import FeedManager
from robo.market_data.ohlcv_store import CandleData, OHLCVStore


# ── Mock Exchange Adapter ─────────────────────────────────────────

class MockAdapter(ExchangeAdapter):
    """
    Mock exchange adapter for testing.
    Returns pre-configured candles and emits a fixed number of WS updates.
    """

    def __init__(
        self,
        history: Optional[list[list]] = None,
        ws_updates: Optional[list[list[list]]] = None,
    ) -> None:
        self._history = history or []
        self._ws_updates = ws_updates or []
        self._connected = False

    @property
    def name(self) -> str:
        return "mock"

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def connect(self) -> None:
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    async def fetch_ohlcv(
        self, pair: str, timeframe: str,
        since: Optional[datetime] = None, limit: int = 500,
    ) -> list[list]:
        return self._history[:limit]

    async def watch_ohlcv(
        self, pair: str, timeframe: str,
    ) -> AsyncGenerator[list[list], None]:
        for batch in self._ws_updates:
            yield batch
            await asyncio.sleep(0)  # yield control

    # Order stubs (not used in feed manager tests)
    async def create_limit_order(self, pair, side, amount, price, params=None) -> dict[str, Any]:
        return {"id": "mock"}

    async def create_stop_order(self, pair, side, amount, stop_price, params=None) -> dict[str, Any]:
        return {"id": "mock"}

    async def cancel_order(self, order_id, pair) -> dict[str, Any]:
        return {}

    async def fetch_order(self, order_id, pair) -> dict[str, Any]:
        return {}

    async def fetch_open_orders(self, pair=None) -> list[dict[str, Any]]:
        return []

    async def fetch_balance(self) -> dict[str, Any]:
        return {"USDT": {"free": 0.0, "total": 0.0}}


# ── Helpers ───────────────────────────────────────────────────────

T0 = datetime(2026, 1, 1, 0, 0)

def _raw_candle(ts: datetime, close: float = 100.0) -> list:
    """Create a raw CCXT-style candle [ts_ms, o, h, l, c, v]."""
    return [int(ts.timestamp() * 1000), 100.0, 105.0, 95.0, close, 1000.0]


# ── Tests ─────────────────────────────────────────────────────────

class TestFeedManager:

    @pytest.fixture
    def bus(self):
        return EventBus()

    @pytest.fixture
    def store(self):
        return OHLCVStore(max_candles=100)

    async def test_loads_history_on_start(self, bus, store):
        """Historical candles (minus last forming) are loaded into store."""
        history = [_raw_candle(T0 + timedelta(hours=i)) for i in range(5)]
        adapter = MockAdapter(history=history)

        feed = FeedManager(adapter, store, bus)
        await feed.start(["BTC/USDT"], ["1h"], history_limit=500)

        # 5 candles fetched, last excluded (forming) → 4 stored
        assert store.count("BTC/USDT", "1h") == 4
        await feed.stop()

    async def test_connects_adapter_if_disconnected(self, bus, store):
        adapter = MockAdapter()
        assert not adapter.is_connected

        feed = FeedManager(adapter, store, bus)
        await feed.start(["BTC/USDT"], ["1h"])

        assert adapter.is_connected
        await feed.stop()

    async def test_emits_candle_closed_events(self, bus, store):
        """Live WS candle close detection emits CANDLE_CLOSED event."""
        t1 = T0
        t2 = T0 + timedelta(minutes=5)
        t3 = T0 + timedelta(minutes=10)

        ws_updates = [
            [_raw_candle(t1, 100)],
            [_raw_candle(t1, 102)],  # update forming
            [_raw_candle(t2, 105)],  # t1 closes
            [_raw_candle(t2, 106)],  # update
            [_raw_candle(t3, 110)],  # t2 closes
        ]
        adapter = MockAdapter(ws_updates=ws_updates)
        await adapter.connect()

        received: list[CandleClosedEvent] = []

        async def handler(event: CandleClosedEvent) -> None:
            received.append(event)

        bus.subscribe(EventType.CANDLE_CLOSED, handler)

        feed = FeedManager(adapter, store, bus)

        # Start with no history, just live
        await feed.start(["BTC/USDT"], ["5m"], history_limit=0)

        # Wait for watcher tasks to process all WS updates
        await asyncio.sleep(0.2)

        # Process bus queue
        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.1)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        await feed.stop()

        # We should have 2 closed candle events (t1 and t2 closed)
        assert len(received) == 2
        assert received[0].close == 102  # last update of t1
        assert received[1].close == 106  # last update of t2

    async def test_persistence_callback_called(self, bus, store):
        """Persistence callback is invoked for historical + closed candles."""
        persisted: list[tuple[str, str, int]] = []

        async def persist_fn(pair: str, tf: str, candles: list[CandleData]) -> None:
            persisted.append((pair, tf, len(candles)))

        history = [_raw_candle(T0 + timedelta(hours=i)) for i in range(3)]
        adapter = MockAdapter(history=history)

        feed = FeedManager(adapter, store, bus, persist_fn=persist_fn)
        await feed.start(["BTC/USDT"], ["1h"], history_limit=500)

        # History load: 3 candles fetched, 2 stored (last excluded)
        assert len(persisted) >= 1
        assert persisted[0] == ("BTC/USDT", "1h", 2)

        await feed.stop()

    async def test_stop_cancels_tasks(self, bus, store):
        """Stopping the feed manager cancels all watcher tasks."""
        adapter = MockAdapter()
        await adapter.connect()

        feed = FeedManager(adapter, store, bus)
        await feed.start(["BTC/USDT"], ["5m", "1h"])

        assert len(feed._tasks) == 2
        await feed.stop()
        assert len(feed._tasks) == 0

    async def test_empty_history_handled(self, bus, store):
        """No crash when exchange returns empty history."""
        adapter = MockAdapter(history=[])
        feed = FeedManager(adapter, store, bus)
        await feed.start(["BTC/USDT"], ["1h"], history_limit=500)
        assert store.count("BTC/USDT", "1h") == 0
        await feed.stop()
