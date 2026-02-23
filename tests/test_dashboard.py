"""
Tests for DashboardServer — REST API and WebSocket endpoints.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

import pytest
from httpx import ASGITransport, AsyncClient

from robo.core.event_bus import EventBus
from robo.core.events import Direction, EventType
from robo.dashboard.server import DashboardServer
from robo.execution.position_tracker import Position, PositionTracker
from robo.market_data.ohlcv_store import CandleData, OHLCVStore


@pytest.fixture
def bus():
    return EventBus()


@pytest.fixture
def store():
    s = OHLCVStore(max_candles=100)
    # Add some test candles
    candles = [
        CandleData(
            timestamp=datetime(2026, 1, 1, i),
            open=50000 + i * 100,
            high=50100 + i * 100,
            low=49900 + i * 100,
            close=50050 + i * 100,
            volume=100.0,
        )
        for i in range(20)
    ]
    s.add_candles("BTC/USDT:USDT", "1h", candles)
    return s


@pytest.fixture
def tracker(bus):
    t = PositionTracker(bus=bus)
    t.start()
    return t


@pytest.fixture
def dashboard(bus, store, tracker):
    return DashboardServer(
        bus=bus,
        store=store,
        position_tracker=tracker,
        host="127.0.0.1",
        port=8099,
    )


@pytest.fixture
def client(dashboard):
    transport = ASGITransport(app=dashboard.app)
    return AsyncClient(transport=transport, base_url="http://test")


# ── REST API Tests ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_positions_empty(client):
    resp = await client.get("/api/positions")
    assert resp.status_code == 200
    assert resp.json() == []


@pytest.mark.asyncio
async def test_get_all_positions_empty(client):
    resp = await client.get("/api/positions/all")
    assert resp.status_code == 200
    assert resp.json() == []


@pytest.mark.asyncio
async def test_get_candles(client):
    """Candles endpoint returns stored candles."""
    resp = await client.get("/api/candles/BTC-USDT-USDT/1h?limit=10")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 10
    assert "time" in data[0]
    assert "open" in data[0]
    assert "high" in data[0]
    assert "low" in data[0]
    assert "close" in data[0]


@pytest.mark.asyncio
async def test_get_candles_empty_pair(client):
    """Candles for unknown pair returns empty."""
    resp = await client.get("/api/candles/XYZ-USDT-USDT/1h")
    assert resp.status_code == 200
    assert resp.json() == []


@pytest.mark.asyncio
async def test_get_events_empty(client):
    resp = await client.get("/api/events")
    assert resp.status_code == 200
    assert resp.json() == []


# ── Positions with data ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_positions_with_open_position(client, tracker):
    """When a position exists, /api/positions returns it."""
    from robo.core.events import MSSConfirmedEvent, OrderPlan, Signal

    signal = Signal(
        strategy_name="test",
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        timeframe="1h",
        signal_price=50000.0,
        invalidation_price=49000.0,
    )
    mss = MSSConfirmedEvent(
        signal=signal,
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        swing_high=51000.0,
        swing_low=49000.0,
    )
    plan = OrderPlan(
        mss_event=mss,
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        price_50=50000.0,
        price_618=49382.0,
        price_705=49050.0,
        size_50=0.002,
        size_618=0.004,
        size_705=0.004,
        total_size=0.01,
        stop_price=48500.0,
        partial_target=51000.0,
        final_target=53500.0,
        max_loss_usdt=10.0,
        risk_pct=1.0,
    )
    pos = tracker.create_from_plan(plan)
    pos.status = "active"
    pos.filled_size = 0.01
    pos.avg_entry_price = 49800.0
    pos.opened_at = datetime.utcnow()

    resp = await client.get("/api/positions")
    data = resp.json()
    assert len(data) == 1
    assert data[0]["pair"] == "BTC/USDT:USDT"
    assert data[0]["direction"] == "long"
    assert data[0]["status"] == "active"


# ── Event Serialization ──────────────────────────────────────────

def test_serialize_candle_event(dashboard):
    from robo.core.events import CandleClosedEvent
    event = CandleClosedEvent(
        pair="BTC/USDT:USDT",
        timeframe="5m",
        timestamp=datetime.utcnow(),
        open=50000, high=50100, low=49900, close=50050,
        volume=100.0,
    )
    msg = DashboardServer._serialize_event(EventType.CANDLE_CLOSED, event)
    assert msg["type"] == "CANDLE_CLOSED"
    assert msg["pair"] == "BTC/USDT:USDT"
    assert msg["data"]["timeframe"] == "5m"
    assert msg["data"]["close"] == 50050


def test_serialize_position_event(dashboard):
    pos = Position(
        position_id="test_1",
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        strategy_name="rsi_1h",
        avg_entry_price=50000.0,
        filled_size=0.01,
        stop_price=49000.0,
        realized_pnl=15.0,
    )
    msg = DashboardServer._serialize_event(EventType.POSITION_OPENED, pos)
    assert msg["type"] == "POSITION_OPENED"
    assert msg["data"]["pair"] == "BTC/USDT:USDT"
    assert msg["data"]["avg_entry_price"] == 50000.0
    assert msg["data"]["realized_pnl"] == 15.0
