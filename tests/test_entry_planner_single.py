"""
Tests for EntryPlannerSingle — Single-entry strategy (100% @ 61.8%, TP @ swing).
"""
from __future__ import annotations

import asyncio

import pytest

from robo.core.event_bus import EventBus
from robo.core.events import (
    Direction,
    EventType,
    MSSConfirmedEvent,
    OrderPlan,
    Signal,
)
from robo.execution.entry_planner_single import EntryPlannerSingle


# ── Helpers ───────────────────────────────────────────────────────

def _signal(direction: Direction = Direction.LONG) -> Signal:
    return Signal(
        strategy_name="rsi_1h",
        pair="BTC/USDT:USDT",
        direction=direction,
        timeframe="1h",
        signal_price=100.0,
        invalidation_price=90.0,
        rsi_value=28.0,
    )


def _mss(
    direction: Direction = Direction.LONG,
    swing_high: float = 110.0,
    swing_low: float = 90.0,
) -> MSSConfirmedEvent:
    return MSSConfirmedEvent(
        signal=_signal(direction),
        pair="BTC/USDT:USDT",
        direction=direction,
        swing_high=swing_high,
        swing_low=swing_low,
    )


# ── Tests ─────────────────────────────────────────────────────────

class TestEntryPlannerSingle:

    @pytest.fixture
    def bus(self):
        return EventBus()

    @pytest.fixture
    def planner(self, bus):
        return EntryPlannerSingle(
            bus=bus,
            budget=1000.0,
            risk_pct=1.0,
        )

    def test_build_plan_long_100pct_at_618(self, planner):
        """LONG: 100% of size enters at 61.8% fib only."""
        event = _mss(Direction.LONG, swing_high=110, swing_low=90)
        plan = planner.build_plan(event)

        assert plan.pair == "BTC/USDT:USDT"
        assert plan.direction == Direction.LONG

        # 61.8% entry (range=20): LONG retraces DOWN from swing_high
        assert plan.price_618 == pytest.approx(97.64)   # 110 - 0.618*20

        # Other entries should be zeroed out
        assert plan.price_50 == 0.0
        assert plan.price_705 == 0.0
        assert plan.size_50 == 0.0
        assert plan.size_705 == 0.0

        # 100% of position at 618
        assert plan.size_618 == pytest.approx(plan.total_size)
        assert plan.total_size > 0

    def test_build_plan_short_100pct_at_618(self, planner):
        """SHORT: 100% of size enters at 61.8% fib only."""
        event = _mss(Direction.SHORT, swing_high=110, swing_low=90)
        plan = planner.build_plan(event)

        assert plan.direction == Direction.SHORT

        # 61.8% entry: SHORT retraces UP from swing_low
        assert plan.price_618 == pytest.approx(102.36)   # 90 + 0.618*20

        # Other entries zeroed
        assert plan.price_50 == 0.0
        assert plan.price_705 == 0.0
        assert plan.size_50 == 0.0
        assert plan.size_705 == 0.0

        # 100% at 618
        assert plan.size_618 == pytest.approx(plan.total_size)

    def test_stop_price_long(self, planner):
        """LONG stop = swing_low."""
        event = _mss(Direction.LONG, swing_high=110, swing_low=90)
        plan = planner.build_plan(event)
        assert plan.stop_price == 90.0

    def test_stop_price_short(self, planner):
        """SHORT stop = swing_high."""
        event = _mss(Direction.SHORT, swing_high=110, swing_low=90)
        plan = planner.build_plan(event)
        assert plan.stop_price == 110.0

    def test_tp_at_swing_high_long(self, planner):
        """LONG TP = swing_high → R:R ≈ 1.618."""
        event = _mss(Direction.LONG, swing_high=110, swing_low=90)
        plan = planner.build_plan(event)

        # TP should be the swing high
        assert plan.partial_target == pytest.approx(110.0)
        assert plan.final_target == pytest.approx(110.0)

        # Verify R:R ≈ 1.618
        risk = plan.price_618 - plan.stop_price      # 97.64 - 90 = 7.64
        reward = plan.partial_target - plan.price_618  # 110 - 97.64 = 12.36
        rr = reward / risk
        assert rr == pytest.approx(1.618, rel=0.01)

    def test_tp_at_swing_low_short(self, planner):
        """SHORT TP = swing_low → R:R ≈ 1.618."""
        event = _mss(Direction.SHORT, swing_high=110, swing_low=90)
        plan = planner.build_plan(event)

        # TP should be the swing low
        assert plan.partial_target == pytest.approx(90.0)
        assert plan.final_target == pytest.approx(90.0)

        # Verify R:R ≈ 1.618
        risk = plan.stop_price - plan.price_618        # 110 - 102.36 = 7.64
        reward = plan.price_618 - plan.partial_target  # 102.36 - 90 = 12.36
        rr = reward / risk
        assert rr == pytest.approx(1.618, rel=0.01)

    def test_partial_equals_final_target(self, planner):
        """Single-exit: partial_target == final_target always."""
        for direction in [Direction.LONG, Direction.SHORT]:
            event = _mss(direction, swing_high=110, swing_low=90)
            plan = planner.build_plan(event)
            assert plan.partial_target == plan.final_target

    def test_risk_usdt_matches_budget(self, planner):
        """max_loss_usdt = budget * risk_pct / 100 = $10."""
        event = _mss(Direction.LONG)
        plan = planner.build_plan(event)
        assert plan.max_loss_usdt == pytest.approx(10.0)

    def test_total_size_calculation(self, planner):
        """total_size = risk_usdt / stop_distance."""
        event = _mss(Direction.LONG, swing_high=110, swing_low=90)
        plan = planner.build_plan(event)

        # price_618 = 97.64, stop = 90 → stop_dist = 7.64
        # risk = 10 USDT → total = 10 / 7.64 ≈ 1.3089
        assert plan.total_size == pytest.approx(10.0 / 7.64, rel=0.01)

    def test_rr_ratio_is_golden(self, planner):
        """R:R = 0.618/0.382 ≈ 1.618 (golden ratio) for any range."""
        for sh, sl in [(200, 100), (50000, 40000), (1.5, 1.0)]:
            event = _mss(Direction.LONG, swing_high=sh, swing_low=sl)
            plan = planner.build_plan(event)
            risk = plan.price_618 - plan.stop_price
            reward = plan.partial_target - plan.price_618
            assert reward / risk == pytest.approx(1.618, rel=0.01)

    @pytest.mark.asyncio
    async def test_on_mss_confirmed_publishes_orders_planned(self, bus, planner):
        """Integration: MSS_CONFIRMED → ORDERS_PLANNED published."""
        planner.start()
        plans: list[OrderPlan] = []
        bus.subscribe(EventType.ORDERS_PLANNED, lambda p: plans.append(p))

        event = _mss(Direction.LONG)
        await planner._on_mss_confirmed(event)

        bus_task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)
        await bus.stop()
        bus_task.cancel()
        try:
            await bus_task
        except asyncio.CancelledError:
            pass

        assert len(plans) == 1
        assert plans[0].direction == Direction.LONG
        assert plans[0].size_50 == 0.0
        assert plans[0].size_705 == 0.0
