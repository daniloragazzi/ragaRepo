"""
Tests for PositionTracker — position state management.
"""
from __future__ import annotations

import asyncio
from datetime import datetime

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
from robo.execution.position_tracker import Position, PositionTracker


# ── Helpers ───────────────────────────────────────────────────────

def _signal() -> Signal:
    return Signal(
        strategy_name="rsi_1h",
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        timeframe="1h",
        signal_price=100.0,
        invalidation_price=90.0,
        rsi_value=28.0,
    )


def _mss() -> MSSConfirmedEvent:
    return MSSConfirmedEvent(
        signal=_signal(),
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        swing_high=110.0,
        swing_low=90.0,
    )


def _plan() -> OrderPlan:
    return OrderPlan(
        mss_event=_mss(),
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


def _fill_event(
    order_id: str = "ord_1",
    role: str = "entry_618",
    price: float = 97.64,
    size: float = 0.4,
) -> OrderEvent:
    return OrderEvent(
        exchange_order_id=order_id,
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        price=price,
        size=size,
        filled_size=size,
        status="filled",
        event_type=EventType.ORDER_FILLED,
        metadata={"role": role},
    )


# ── Tests ─────────────────────────────────────────────────────────

class TestPositionTracker:

    @pytest.fixture
    def bus(self):
        return EventBus()

    @pytest.fixture
    def tracker(self, bus):
        t = PositionTracker(bus)
        t.start()
        return t

    def test_create_from_plan(self, tracker):
        plan = _plan()
        pos = tracker.create_from_plan(plan)
        assert pos.status == "pending"
        assert pos.pair == "BTC/USDT:USDT"
        assert pos.planned_size == 1.0
        assert pos.stop_price == 90.0

    def test_get_position_for_pair(self, tracker):
        plan = _plan()
        pos = tracker.create_from_plan(plan)
        found = tracker.get_position_for_pair("BTC/USDT:USDT")
        assert found is pos

    def test_get_open_positions(self, tracker):
        assert len(tracker.get_open_positions()) == 0
        plan = _plan()
        tracker.create_from_plan(plan)
        # Pending is not "open"
        assert len(tracker.get_open_positions()) == 0

    async def test_first_fill_opens_position(self, bus, tracker):
        """First entry fill transitions pending → active."""
        plan = _plan()
        pos = tracker.create_from_plan(plan)
        tracker.link_entry_order(pos.position_id, "ord_1")

        opened = []
        bus.subscribe(EventType.POSITION_OPENED, lambda p: opened.append(p))

        fill = _fill_event()
        await tracker._on_order_filled(fill)

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        pos = tracker.get_position_for_pair("BTC/USDT:USDT")
        assert pos.status == "active"
        assert pos.filled_size == pytest.approx(0.4)
        assert len(opened) == 1

    async def test_avg_entry_price_updated(self, tracker):
        """Multiple entry fills update weighted avg entry price."""
        plan = _plan()
        pos = tracker.create_from_plan(plan)
        tracker.link_entry_order(pos.position_id, "o1")
        tracker.link_entry_order(pos.position_id, "o2")

        # Fill 1: 0.2 @ 100
        await tracker._on_order_filled(_fill_event("o1", "entry_50", 100.0, 0.2))
        # Fill 2: 0.4 @ 97.64
        await tracker._on_order_filled(_fill_event("o2", "entry_618", 97.64, 0.4))

        pos = tracker.get_position_for_pair("BTC/USDT:USDT")
        expected_avg = (100.0 * 0.2 + 97.64 * 0.4) / 0.6
        assert pos.avg_entry_price == pytest.approx(expected_avg)
        assert pos.filled_size == pytest.approx(0.6)

    async def test_exit_fill_updates_pnl(self, bus, tracker):
        """Exit fill calculates PnL correctly."""
        plan = _plan()
        pos = tracker.create_from_plan(plan)
        tracker.link_entry_order(pos.position_id, "o1")
        tracker.link_tp_order(pos.position_id, "o2")

        # Open position
        await tracker._on_order_filled(_fill_event("o1", "entry_618", 100.0, 1.0))

        # Partial TP at 110 for 0.7
        partial_fill = _fill_event("o2", "partial_tp", 110.0, 0.7)
        await tracker._on_order_filled(partial_fill)

        pos = tracker.get_position_for_pair("BTC/USDT:USDT")
        assert pos.partial_hit is True
        # PnL: (110 - 100) * 0.7 = 7.0
        assert pos.realized_pnl == pytest.approx(7.0)
        assert pos.remaining_size == pytest.approx(0.3)

    async def test_stop_closes_position(self, bus, tracker):
        """Stop fill fully closes the position."""
        plan = _plan()
        pos = tracker.create_from_plan(plan)
        tracker.link_entry_order(pos.position_id, "o1")
        tracker.link_stop_order(pos.position_id, "o2")

        # Open
        await tracker._on_order_filled(_fill_event("o1", "entry_618", 100.0, 1.0))

        closed = []
        bus.subscribe(EventType.POSITION_CLOSED, lambda p: closed.append(p))

        # Stop hit
        stop_fill = _fill_event("o2", "stop", 90.0, 1.0)
        await tracker._on_order_filled(stop_fill)

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        pos = tracker.get_all_positions()[0]
        assert pos.status == "closed"
        assert pos.close_reason == "stop"
        assert pos.realized_pnl == pytest.approx(-10.0)  # (90 - 100) * 1.0
        assert len(closed) == 1

    def test_restore_position(self, tracker):
        """Restoring a position makes it accessible."""
        pos = Position(
            position_id="restored_1",
            pair="ETH/USDT:USDT",
            direction=Direction.SHORT,
            strategy_name="rsi_1h",
            status="active",
            filled_size=2.0,
        )
        tracker.restore_position(pos)
        assert tracker.get_position_for_pair("ETH/USDT:USDT") is pos
        assert len(tracker.get_open_positions()) == 1

    def test_link_orders(self, tracker):
        plan = _plan()
        pos = tracker.create_from_plan(plan)
        tracker.link_entry_order(pos.position_id, "entry_1")
        tracker.link_entry_order(pos.position_id, "entry_2")
        tracker.link_stop_order(pos.position_id, "stop_1")
        tracker.link_tp_order(pos.position_id, "tp_1")
        assert len(pos.entry_order_ids) == 2
        assert pos.stop_order_id == "stop_1"
        assert len(pos.tp_order_ids) == 1
