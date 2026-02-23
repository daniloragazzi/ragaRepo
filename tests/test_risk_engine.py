"""
Tests for RiskEngine — plan validation and gating.
"""
from __future__ import annotations

from dataclasses import field
from datetime import datetime

import pytest

from robo.core.event_bus import EventBus
from robo.core.events import (
    Direction,
    EventType,
    MSSConfirmedEvent,
    OrderPlan,
    Signal,
)
from robo.risk.budget_manager import BudgetManager
from robo.risk.risk_engine import RiskEngine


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
        swing_high=105.0,
        swing_low=95.0,
    )


def _plan(
    direction: Direction = Direction.LONG,
    total_size: float = 1.0,
    max_loss: float = 10.0,
    risk_pct: float = 1.0,
    price_618: float = 101.0,
    stop_price: float = 95.0,
) -> OrderPlan:
    return OrderPlan(
        mss_event=_mss(),
        pair="BTC/USDT:USDT",
        direction=direction,
        price_50=102.5,
        price_618=price_618,
        price_705=100.0,
        size_50=total_size * 0.2,
        size_618=total_size * 0.4,
        size_705=total_size * 0.4,
        total_size=total_size,
        stop_price=stop_price,
        partial_target=107.0,
        final_target=119.0,
        max_loss_usdt=max_loss,
        risk_pct=risk_pct,
    )


# ── Tests ─────────────────────────────────────────────────────────

class TestRiskEngine:

    @pytest.fixture
    def bus(self):
        return EventBus()

    @pytest.fixture
    def budget(self):
        return BudgetManager(budget=1000.0)

    @pytest.fixture
    def engine(self, bus, budget):
        return RiskEngine(bus, budget, max_risk_pct=1.0, max_open_positions=3)

    def test_approve_valid_plan(self, engine):
        plan = _plan()
        rejection = engine.validate(plan)
        assert rejection is None

    def test_reject_max_positions(self, engine):
        engine.set_position_count(3)
        plan = _plan()
        rejection = engine.validate(plan)
        assert rejection is not None
        assert rejection.code == "MAX_POSITIONS"

    def test_reject_risk_too_high(self, engine):
        plan = _plan(risk_pct=2.0)
        rejection = engine.validate(plan)
        assert rejection is not None
        assert rejection.code == "RISK_TOO_HIGH"

    def test_reject_insufficient_budget(self, bus):
        bm = BudgetManager(budget=5.0)
        engine = RiskEngine(bus, bm, max_risk_pct=1.0, max_open_positions=3)
        plan = _plan(max_loss=10.0)
        rejection = engine.validate(plan)
        assert rejection is not None
        assert rejection.code == "INSUFFICIENT_BUDGET"

    def test_reject_zero_size(self, engine):
        plan = _plan(total_size=0)
        rejection = engine.validate(plan)
        assert rejection is not None
        assert rejection.code == "ZERO_SIZE"

    def test_reject_long_stop_above_entry(self, engine):
        plan = _plan(direction=Direction.LONG, price_618=100, stop_price=105)
        rejection = engine.validate(plan)
        assert rejection is not None
        assert rejection.code == "PRICE_DIRECTION"

    def test_reject_short_stop_below_entry(self, engine):
        plan = _plan(direction=Direction.SHORT, price_618=100, stop_price=95)
        rejection = engine.validate(plan)
        assert rejection is not None
        assert rejection.code == "PRICE_DIRECTION"

    def test_increment_decrement_positions(self, engine):
        assert engine.open_position_count == 0
        engine.increment_positions()
        assert engine.open_position_count == 1
        engine.decrement_positions()
        assert engine.open_position_count == 0
        engine.decrement_positions()  # should clamp at 0
        assert engine.open_position_count == 0

    async def test_on_orders_planned_approves(self, bus, budget, engine):
        """Integration: approved plan is published as ORDERS_APPROVED."""
        engine.start()
        approved: list[OrderPlan] = []
        bus.subscribe(EventType.ORDERS_APPROVED, lambda p: approved.append(p))

        plan = _plan()
        await engine._on_orders_planned(plan)

        # Process bus
        import asyncio
        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert len(approved) == 1
        assert budget.allocated == 10.0

    async def test_on_orders_planned_rejects(self, bus, budget, engine):
        """Integration: rejected plan does NOT publish ORDERS_APPROVED."""
        engine.start()
        engine.set_position_count(3)  # max reached

        approved = []
        bus.subscribe(EventType.ORDERS_APPROVED, lambda p: approved.append(p))

        plan = _plan()
        await engine._on_orders_planned(plan)

        import asyncio
        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert len(approved) == 0
        assert budget.allocated == 0.0
