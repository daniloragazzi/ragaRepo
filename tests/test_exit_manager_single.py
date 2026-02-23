"""
Tests for ExitManagerSingle — Single-exit strategy (SL + 1 TP).
"""
from __future__ import annotations

import pytest

from robo.core.event_bus import EventBus
from robo.core.events import (
    Direction,
    EventType,
    MSSConfirmedEvent,
    OrderPlan,
    Signal,
)
from robo.execution.exit_manager_single import ExitManagerSingle
from robo.execution.order_manager import OrderManager
from robo.execution.position_tracker import Position, PositionTracker
from robo.risk.budget_manager import BudgetManager
from robo.risk.risk_engine import RiskEngine

# Reuse MockExchange from test_order_exit
from tests.test_order_exit import MockExchange


# ── Helpers ───────────────────────────────────────────────────────

def _single_plan() -> OrderPlan:
    """OrderPlan for single-entry strategy (100% @ 61.8%)."""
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
        price_50=0.0,         # no entry at 50%
        price_618=97.64,
        price_705=0.0,        # no entry at 70.5%
        size_50=0.0,
        size_618=1.3089,      # 100% here
        size_705=0.0,
        total_size=1.3089,
        stop_price=90.0,
        partial_target=110.0,   # swing_high TP (R:R ≈ 1.618)
        final_target=110.0,    # same as partial (single exit)
        max_loss_usdt=10.0,
        risk_pct=1.0,
    )


# ── Tests ─────────────────────────────────────────────────────────

class TestExitManagerSingle:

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
        em = ExitManagerSingle(bus, om, pt, re, bm)
        return om, pt, bm, re, em, exchange

    @pytest.mark.asyncio
    async def test_places_stop_and_single_tp(self, bus, components):
        """POSITION_OPENED → 1 stop + 1 TP (100% of filled size)."""
        om, pt, bm, re, em, exchange = components
        em.start()

        plan = _single_plan()
        plan.mss_event.signal.metadata["trade_id"] = "test_single"

        pos = Position(
            position_id="pos_1",
            pair="BTC/USDT:USDT",
            direction=Direction.LONG,
            strategy_name="rsi_1h",
            filled_size=1.3089,
            avg_entry_price=97.64,
            stop_price=90.0,
            partial_target=110.0,
            final_target=110.0,
            plan=plan,
        )

        await em._on_position_opened(pos)

        # Should have created exactly 2 orders: 1 stop + 1 TP
        assert len(exchange.created_orders) == 2
        types = [o["type"] for o in exchange.created_orders]
        assert "stop" in types
        assert "limit" in types

        # Stop order: full size, sell side for LONG
        stop_order = [o for o in exchange.created_orders if o["type"] == "stop"][0]
        assert stop_order["side"] == "sell"
        assert stop_order["amount"] == pytest.approx(1.3089)
        assert stop_order["stop_price"] == 90.0

        # TP order: full size (100%), at swing_high (110)
        tp_order = [o for o in exchange.created_orders if o["type"] == "limit"][0]
        assert tp_order["side"] == "sell"
        assert tp_order["amount"] == pytest.approx(1.3089)
        assert tp_order["price"] == pytest.approx(110.0)

        # Risk engine incremented
        assert re.open_position_count == 1

    @pytest.mark.asyncio
    async def test_tp_uses_partial_target_as_price(self, bus, components):
        """TP placed at partial_target (which is the single 1R TP)."""
        om, pt, bm, re, em, exchange = components
        em.start()

        plan = _single_plan()
        pos = Position(
            position_id="pos_2",
            pair="BTC/USDT:USDT",
            direction=Direction.LONG,
            strategy_name="rsi_1h",
            filled_size=0.5,
            avg_entry_price=97.64,
            stop_price=90.0,
            partial_target=107.0,
            final_target=107.0,
            plan=plan,
        )

        await em._on_position_opened(pos)

        tp_orders = [o for o in exchange.created_orders if o["type"] == "limit"]
        assert len(tp_orders) == 1
        assert tp_orders[0]["price"] == 107.0

    @pytest.mark.asyncio
    async def test_cleanup_on_close(self, bus, components):
        """POSITION_CLOSED → decrement positions, release budget."""
        om, pt, bm, re, em, exchange = components
        em.start()

        plan = _single_plan()
        trade_id = "test_single_close"
        plan.mss_event.signal.metadata["trade_id"] = trade_id
        bm.reserve(trade_id, 10.0)
        re.increment_positions()

        pos = Position(
            position_id="pos_1",
            pair="BTC/USDT:USDT",
            direction=Direction.LONG,
            strategy_name="rsi_1h",
            status="closed",
            close_reason="stop",
            plan=plan,
        )

        await em._on_position_closed(pos)

        assert re.open_position_count == 0
        assert bm.has_reservation(trade_id) is False
        assert bm.available == 1000.0

    @pytest.mark.asyncio
    async def test_short_direction_stop_is_buy(self, bus, exchange):
        """SHORT position → stop order side is 'buy'."""
        bus2 = EventBus()
        om = OrderManager(bus2, exchange, is_paper=True)
        pt = PositionTracker(bus2)
        bm = BudgetManager(budget=1000.0)
        re = RiskEngine(bus2, bm)
        em = ExitManagerSingle(bus2, om, pt, re, bm)
        em.start()

        sig = Signal(
            strategy_name="rsi_1h",
            pair="BTC/USDT:USDT",
            direction=Direction.SHORT,
            timeframe="1h",
            signal_price=100.0,
            invalidation_price=110.0,
            rsi_value=72.0,
        )
        mss = MSSConfirmedEvent(
            signal=sig,
            pair="BTC/USDT:USDT",
            direction=Direction.SHORT,
            swing_high=110.0,
            swing_low=90.0,
        )
        plan = OrderPlan(
            mss_event=mss,
            pair="BTC/USDT:USDT",
            direction=Direction.SHORT,
            price_50=0.0,
            price_618=102.36,
            price_705=0.0,
            size_50=0.0,
            size_618=1.0,
            size_705=0.0,
            total_size=1.0,
            stop_price=110.0,
            partial_target=94.72,
            final_target=94.72,
            max_loss_usdt=10.0,
            risk_pct=1.0,
        )

        pos = Position(
            position_id="pos_short",
            pair="BTC/USDT:USDT",
            direction=Direction.SHORT,
            strategy_name="rsi_1h",
            filled_size=1.0,
            avg_entry_price=102.36,
            stop_price=110.0,
            partial_target=94.72,
            final_target=94.72,
            plan=plan,
        )

        await em._on_position_opened(pos)

        # SHORT → exit is buy
        stop_order = [o for o in exchange.created_orders if o["type"] == "stop"][0]
        assert stop_order["side"] == "buy"
        tp_order = [o for o in exchange.created_orders if o["type"] == "limit"][0]
        assert tp_order["side"] == "buy"

    @pytest.mark.asyncio
    async def test_does_not_subscribe_to_partial_target_hit(self, bus, components):
        """ExitManagerSingle should NOT react to PARTIAL_TARGET_HIT."""
        om, pt, bm, re, em, exchange = components
        em.start()

        # Verify no subscription to PARTIAL_TARGET_HIT
        handlers = bus._handlers.get(EventType.PARTIAL_TARGET_HIT, [])
        assert len(handlers) == 0
