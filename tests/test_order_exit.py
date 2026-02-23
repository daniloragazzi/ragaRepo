"""
Tests for OrderManager and ExitManager.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, AsyncGenerator, Optional

import pytest

from robo.core.event_bus import EventBus
from robo.core.events import (
    Direction,
    EventType,
    MSSConfirmedEvent,
    OrderEvent,
    OrderPlan,
    Signal,
)
from robo.exchanges.base_adapter import ExchangeAdapter
from robo.execution.exit_manager import ExitManager
from robo.execution.order_manager import OrderManager
from robo.execution.position_tracker import Position, PositionTracker
from robo.risk.budget_manager import BudgetManager
from robo.risk.risk_engine import RiskEngine


# ── Mock Exchange ─────────────────────────────────────────────────

class MockExchange(ExchangeAdapter):
    """In-memory exchange stub for testing."""

    def __init__(self) -> None:
        self._order_counter = 0
        self.created_orders: list[dict[str, Any]] = []
        self.cancelled_ids: list[str] = []

    @property
    def name(self) -> str:
        return "mock"

    @property
    def is_connected(self) -> bool:
        return True

    async def connect(self) -> None:
        pass

    async def disconnect(self) -> None:
        pass

    async def fetch_ohlcv(self, pair, timeframe, since=None, limit=500):
        return []

    async def watch_ohlcv(self, pair, timeframe) -> AsyncGenerator[list[list], None]:
        yield []

    async def create_limit_order(self, pair, side, amount, price, params=None):
        self._order_counter += 1
        oid = f"limit_{self._order_counter}"
        self.created_orders.append({
            "type": "limit", "id": oid, "pair": pair,
            "side": side, "amount": amount, "price": price,
        })
        return {"id": oid, "status": "open"}

    async def create_stop_order(self, pair, side, amount, stop_price, params=None):
        self._order_counter += 1
        oid = f"stop_{self._order_counter}"
        self.created_orders.append({
            "type": "stop", "id": oid, "pair": pair,
            "side": side, "amount": amount, "stop_price": stop_price,
        })
        return {"id": oid, "status": "open"}

    async def cancel_order(self, order_id, pair):
        self.cancelled_ids.append(order_id)
        return {"id": order_id, "status": "cancelled"}

    async def fetch_order(self, order_id, pair):
        return {"id": order_id, "status": "open"}

    async def fetch_open_orders(self, pair=None):
        return []

    async def fetch_balance(self):
        return {"USDT": {"free": 10000.0, "total": 10000.0}}


# ── Helpers ───────────────────────────────────────────────────────

def _plan() -> OrderPlan:
    sig = Signal(
        strategy_name="rsi_1h",
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        timeframe="1h",
        signal_price=100.0,
        invalidation_price=90.0,
        rsi_value=28.0,
    )
    mss = MSSConfirmedEvent(
        signal=sig,
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        swing_high=110.0,
        swing_low=90.0,
    )
    return OrderPlan(
        mss_event=mss,
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        price_50=100.0,
        price_618=97.64,
        price_705=95.9,
        size_50=0.2,
        size_618=0.4,
        size_705=0.4,
        total_size=1.0,
        stop_price=90.0,
        partial_target=105.28,
        final_target=120.56,
        max_loss_usdt=10.0,
        risk_pct=1.0,
    )


# ── OrderManager Tests ────────────────────────────────────────────

class TestOrderManager:

    @pytest.fixture
    def bus(self):
        return EventBus()

    @pytest.fixture
    def exchange(self):
        return MockExchange()

    @pytest.fixture
    def mgr(self, bus, exchange):
        return OrderManager(bus, exchange, is_paper=True)

    async def test_creates_3_entry_orders(self, bus, exchange, mgr):
        """ORDERS_APPROVED → 3 limit entry orders created."""
        mgr.start()
        plan = _plan()
        await mgr._on_orders_approved(plan)

        assert len(exchange.created_orders) == 3
        roles = {o["id"] for o in exchange.created_orders}
        assert len(roles) == 3  # 3 unique IDs

        # All are limit orders
        assert all(o["type"] == "limit" for o in exchange.created_orders)

        # Sizes match plan
        amounts = sorted(o["amount"] for o in exchange.created_orders)
        assert amounts == pytest.approx(sorted([0.2, 0.4, 0.4]))

    async def test_creates_stop_order(self, bus, exchange, mgr):
        oid = await mgr.create_stop_order(
            pair="BTC/USDT:USDT",
            direction=Direction.LONG,
            amount=1.0,
            stop_price=90.0,
        )
        assert oid is not None
        assert oid.startswith("stop_")
        assert len(exchange.created_orders) == 1
        assert exchange.created_orders[0]["side"] == "sell"  # LONG stop = sell

    async def test_creates_tp_order(self, bus, exchange, mgr):
        oid = await mgr.create_take_profit_order(
            pair="BTC/USDT:USDT",
            direction=Direction.LONG,
            amount=0.7,
            price=110.0,
        )
        assert oid is not None
        assert oid.startswith("limit_")
        assert exchange.created_orders[0]["side"] == "sell"

    async def test_cancel_order(self, bus, exchange, mgr):
        oid = await mgr.create_stop_order(
            "BTC/USDT:USDT", Direction.LONG, 1.0, 90.0,
        )
        ok = await mgr.cancel_order_by_id(oid, "BTC/USDT:USDT")
        assert ok is True
        assert oid in exchange.cancelled_ids
        assert mgr.get_order(oid)["status"] == "cancelled"

    async def test_mark_filled(self, bus, exchange, mgr):
        """mark_filled publishes ORDER_FILLED event."""
        plan = _plan()
        await mgr._on_orders_approved(plan)

        filled = []
        bus.subscribe(EventType.ORDER_FILLED, lambda e: filled.append(e))

        order_id = exchange.created_orders[0]["id"]
        await mgr.mark_filled(order_id)

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert len(filled) == 1
        assert filled[0].status == "filled"


# ── ExitManager Tests ─────────────────────────────────────────────

class TestExitManager:

    @pytest.fixture
    def bus(self):
        return EventBus()

    @pytest.fixture
    def exchange(self):
        return MockExchange()

    @pytest.fixture
    def components(self, bus, exchange):
        om = OrderManager(bus, exchange, is_paper=True)
        pt = PositionTracker(bus)
        bm = BudgetManager(budget=1000.0)
        re = RiskEngine(bus, bm)
        em = ExitManager(bus, om, pt, re, bm)
        return om, pt, bm, re, em, exchange

    async def test_places_stop_and_partial_tp(self, bus, components):
        """POSITION_OPENED → stop + partial TP orders placed."""
        om, pt, bm, re, em, exchange = components
        em.start()

        plan = _plan()
        plan.mss_event.signal.metadata["trade_id"] = "test_trade"

        pos = Position(
            position_id="pos_1",
            pair="BTC/USDT:USDT",
            direction=Direction.LONG,
            strategy_name="rsi_1h",
            filled_size=1.0,
            avg_entry_price=98.0,
            stop_price=90.0,
            partial_target=105.28,
            final_target=120.56,
            plan=plan,
        )

        await em._on_position_opened(pos)

        # Should have created 1 stop + 1 partial TP = 2 orders
        assert len(exchange.created_orders) == 2
        types = [o["type"] for o in exchange.created_orders]
        assert "stop" in types
        assert "limit" in types

        # Stop should be sell for LONG
        stop_order = [o for o in exchange.created_orders if o["type"] == "stop"][0]
        assert stop_order["side"] == "sell"
        assert stop_order["amount"] == 1.0

        # Partial TP should be 70% of filled size
        tp_order = [o for o in exchange.created_orders if o["type"] == "limit"][0]
        assert tp_order["amount"] == pytest.approx(0.7)

        # Risk engine position count incremented
        assert re.open_position_count == 1

    async def test_breakeven_on_partial_hit(self, bus, components):
        """PARTIAL_TARGET_HIT → cancel old stop, new stop @ breakeven, final TP."""
        om, pt, bm, re, em, exchange = components
        em.start()

        plan = _plan()
        pos = Position(
            position_id="pos_1",
            pair="BTC/USDT:USDT",
            direction=Direction.LONG,
            strategy_name="rsi_1h",
            filled_size=1.0,
            closed_size=0.7,
            avg_entry_price=98.0,
            stop_price=90.0,
            partial_target=105.28,
            final_target=120.56,
            partial_hit=True,
            plan=plan,
        )
        # Simulate existing stop order
        stop_id = await om.create_stop_order(
            "BTC/USDT:USDT", Direction.LONG, 1.0, 90.0,
        )
        pos.stop_order_id = stop_id
        exchange.created_orders.clear()  # reset for counting

        await em._on_partial_target_hit(pos)

        # Old stop cancelled
        assert stop_id in exchange.cancelled_ids

        # New stop at breakeven + final TP created
        assert len(exchange.created_orders) == 2
        stop_orders = [o for o in exchange.created_orders if o["type"] == "stop"]
        assert len(stop_orders) == 1
        assert stop_orders[0]["stop_price"] == 98.0  # breakeven

        # Final TP for remaining 0.3
        tp_orders = [o for o in exchange.created_orders if o["type"] == "limit"]
        assert len(tp_orders) == 1
        assert tp_orders[0]["amount"] == pytest.approx(0.3)

        assert pos.stop_at_breakeven is True

    async def test_cleanup_on_close(self, bus, components):
        """POSITION_CLOSED → decrement positions, release budget."""
        om, pt, bm, re, em, exchange = components
        em.start()

        plan = _plan()
        trade_id = "test_trade_close"
        plan.mss_event.signal.metadata["trade_id"] = trade_id
        bm.reserve(trade_id, 10.0)
        re.increment_positions()

        pos = Position(
            position_id="pos_1",
            pair="BTC/USDT:USDT",
            direction=Direction.LONG,
            strategy_name="rsi_1h",
            status="closed",
            close_reason="final_tp",
            plan=plan,
        )

        await em._on_position_closed(pos)

        assert re.open_position_count == 0
        assert bm.has_reservation(trade_id) is False
        assert bm.available == 1000.0
