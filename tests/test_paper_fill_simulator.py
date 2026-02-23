"""
Tests for PaperFillSimulator — simulates fills based on candle prices.
"""
from __future__ import annotations

import asyncio
from datetime import datetime

import pytest

from robo.core.event_bus import EventBus
from robo.core.events import CandleClosedEvent, Direction, EventType, OrderEvent
from robo.execution.order_manager import OrderManager
from robo.paper_trading.paper_exchange import PaperExchange
from robo.paper_trading.paper_fill_simulator import PaperFillSimulator


@pytest.fixture
def bus():
    return EventBus()


@pytest.fixture
def paper_exchange():
    return PaperExchange(initial_balance_usdt=10000.0)


@pytest.fixture
def order_manager(bus, paper_exchange):
    om = OrderManager(bus=bus, adapter=paper_exchange, is_paper=True)
    om.start()
    return om


@pytest.fixture
def simulator(bus, paper_exchange, order_manager):
    sim = PaperFillSimulator(
        bus=bus,
        paper_exchange=paper_exchange,
        order_manager=order_manager,
        fill_timeframe="5m",
    )
    sim.start()
    return sim


def make_candle(pair: str, high: float, low: float, close: float, tf: str = "5m"):
    return CandleClosedEvent(
        pair=pair,
        timeframe=tf,
        timestamp=datetime.utcnow(),
        open=close,
        high=high,
        low=low,
        close=close,
        volume=100.0,
    )


async def drain_bus(bus: EventBus):
    """Run the bus dispatch loop briefly to process queued events."""
    task = asyncio.create_task(bus.start())
    await asyncio.sleep(0.05)
    await bus.stop()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


# Helper: create orders via OrderManager so they're tracked in both places

async def create_limit_buy(om: OrderManager, pair: str, amount: float, price: float) -> str:
    oid = await om.create_take_profit_order(
        pair=pair, direction=Direction.SHORT,
        amount=amount, price=price, role="entry_50",
    )
    return oid


async def create_limit_sell(om: OrderManager, pair: str, amount: float, price: float) -> str:
    oid = await om.create_take_profit_order(
        pair=pair, direction=Direction.LONG,
        amount=amount, price=price, role="partial_tp",
    )
    return oid


async def create_stop_sell(om: OrderManager, pair: str, amount: float, stop_price: float) -> str:
    oid = await om.create_stop_order(
        pair=pair, direction=Direction.LONG,
        amount=amount, stop_price=stop_price, role="stop",
    )
    return oid


async def create_stop_buy(om: OrderManager, pair: str, amount: float, stop_price: float) -> str:
    oid = await om.create_stop_order(
        pair=pair, direction=Direction.SHORT,
        amount=amount, stop_price=stop_price, role="stop",
    )
    return oid


# ── Basic Fill Tests ──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_limit_buy_filled_when_price_touches(bus, paper_exchange, order_manager, simulator):
    """Limit buy at 50000 fills when candle low <= 50000."""
    await create_limit_buy(order_manager, "BTC/USDT:USDT", 0.1, 50000.0)

    fills = []
    bus.subscribe(EventType.ORDER_FILLED, lambda e: fills.append(e))

    candle = make_candle("BTC/USDT:USDT", high=51000, low=49900, close=50500)
    await bus.publish_now(EventType.CANDLE_CLOSED, candle)
    await drain_bus(bus)

    assert len(fills) == 1
    assert fills[0].status == "filled"
    assert simulator.fills_count == 1


@pytest.mark.asyncio
async def test_limit_buy_not_filled_when_price_above(bus, paper_exchange, order_manager, simulator):
    """Limit buy at 50000 does NOT fill when candle low > 50000."""
    await create_limit_buy(order_manager, "BTC/USDT:USDT", 0.1, 50000.0)

    fills = []
    bus.subscribe(EventType.ORDER_FILLED, lambda e: fills.append(e))

    candle = make_candle("BTC/USDT:USDT", high=52000, low=50100, close=51500)
    await bus.publish_now(EventType.CANDLE_CLOSED, candle)
    await drain_bus(bus)

    assert len(fills) == 0
    assert simulator.fills_count == 0


@pytest.mark.asyncio
async def test_limit_sell_filled_when_price_reaches(bus, paper_exchange, order_manager, simulator):
    """Limit sell at 55000 fills when candle high >= 55000."""
    await create_limit_sell(order_manager, "BTC/USDT:USDT", 0.1, 55000.0)

    fills = []
    bus.subscribe(EventType.ORDER_FILLED, lambda e: fills.append(e))

    candle = make_candle("BTC/USDT:USDT", high=55100, low=54000, close=55050)
    await bus.publish_now(EventType.CANDLE_CLOSED, candle)
    await drain_bus(bus)

    assert len(fills) == 1


@pytest.mark.asyncio
async def test_stop_sell_filled_when_price_drops(bus, paper_exchange, order_manager, simulator):
    """Stop sell at 49000 triggers when candle low <= 49000."""
    await create_stop_sell(order_manager, "BTC/USDT:USDT", 0.1, 49000.0)

    fills = []
    bus.subscribe(EventType.ORDER_FILLED, lambda e: fills.append(e))

    candle = make_candle("BTC/USDT:USDT", high=50000, low=48500, close=48700)
    await bus.publish_now(EventType.CANDLE_CLOSED, candle)
    await drain_bus(bus)

    assert len(fills) == 1


@pytest.mark.asyncio
async def test_stop_buy_filled_when_price_rises(bus, paper_exchange, order_manager, simulator):
    """Stop buy at 52000 triggers when candle high >= 52000."""
    await create_stop_buy(order_manager, "BTC/USDT:USDT", 0.1, 52000.0)

    fills = []
    bus.subscribe(EventType.ORDER_FILLED, lambda e: fills.append(e))

    candle = make_candle("BTC/USDT:USDT", high=52100, low=51000, close=52050)
    await bus.publish_now(EventType.CANDLE_CLOSED, candle)
    await drain_bus(bus)

    assert len(fills) == 1


# ── Timeframe Filtering ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_ignores_wrong_timeframe(bus, paper_exchange, order_manager, simulator):
    """Simulator only checks fills on fill_timeframe (5m)."""
    await create_limit_buy(order_manager, "BTC/USDT:USDT", 0.1, 50000.0)

    fills = []
    bus.subscribe(EventType.ORDER_FILLED, lambda e: fills.append(e))

    # 1h candle with price that would fill — but wrong TF
    candle = make_candle("BTC/USDT:USDT", high=51000, low=49000, close=50500, tf="1h")
    await bus.publish_now(EventType.CANDLE_CLOSED, candle)

    assert len(fills) == 0


# ── Pair Filtering ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_only_fills_matching_pair(bus, paper_exchange, order_manager, simulator):
    """Only fills orders for the candle's pair."""
    await create_limit_buy(order_manager, "ETH/USDT:USDT", 1.0, 3000.0)

    fills = []
    bus.subscribe(EventType.ORDER_FILLED, lambda e: fills.append(e))

    # BTC candle — should not fill ETH order
    candle = make_candle("BTC/USDT:USDT", high=51000, low=2900, close=50500)
    await bus.publish_now(EventType.CANDLE_CLOSED, candle)

    assert len(fills) == 0


# ── Multiple Orders ──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_fills_multiple_orders_in_one_candle(bus, paper_exchange, order_manager, simulator):
    """Multiple orders can fill in the same candle."""
    await create_limit_buy(order_manager, "BTC/USDT:USDT", 0.05, 50000.0)
    await create_limit_buy(order_manager, "BTC/USDT:USDT", 0.05, 49500.0)

    fills = []
    bus.subscribe(EventType.ORDER_FILLED, lambda e: fills.append(e))

    candle = make_candle("BTC/USDT:USDT", high=51000, low=49000, close=50500)
    await bus.publish_now(EventType.CANDLE_CLOSED, candle)
    await drain_bus(bus)

    assert len(fills) == 2
    assert simulator.fills_count == 2


# ── Balance Update ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_balance_updates_after_fill(bus, paper_exchange, order_manager, simulator):
    """Balance decreases after a buy fill."""
    initial = (await paper_exchange.fetch_balance())["USDT"]["free"]
    await create_limit_buy(order_manager, "BTC/USDT:USDT", 0.1, 50000.0)

    candle = make_candle("BTC/USDT:USDT", high=51000, low=49000, close=50500)
    await bus.publish_now(EventType.CANDLE_CLOSED, candle)

    final = (await paper_exchange.fetch_balance())["USDT"]["free"]
    assert final < initial  # cost + fee deducted


# ── Manual Check ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_check_orders_against_price(bus, paper_exchange, order_manager, simulator):
    """Manual price check fills orders correctly."""
    await create_limit_buy(order_manager, "BTC/USDT:USDT", 0.1, 50000.0)

    count = await simulator.check_orders_against_price(
        pair="BTC/USDT:USDT", high=51000, low=49000,
    )
    assert count == 1
