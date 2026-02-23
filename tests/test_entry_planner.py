"""
Tests for EntryPlanner — MSS → OrderPlan conversion.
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
from robo.execution.entry_planner import EntryPlanner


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

class TestEntryPlanner:

    @pytest.fixture
    def bus(self):
        return EventBus()

    @pytest.fixture
    def planner(self, bus):
        return EntryPlanner(
            bus=bus,
            budget=1000.0,
            risk_pct=1.0,
            entry_weight_50=0.20,
            entry_weight_618=0.40,
            entry_weight_705=0.40,
            partial_exit_pct=0.70,
            final_target_rr=3.0,
        )

    def test_build_plan_long(self, planner):
        """LONG: fib retraces DOWN, stop below swing_low."""
        event = _mss(Direction.LONG, swing_high=110, swing_low=90)
        plan = planner.build_plan(event)

        assert plan.pair == "BTC/USDT:USDT"
        assert plan.direction == Direction.LONG

        # Fib levels (range=20): LONG retraces DOWN from swing_high
        assert plan.price_50 == pytest.approx(100.0)    # 110 - 0.5*20
        assert plan.price_618 == pytest.approx(97.64)   # 110 - 0.618*20
        assert plan.price_705 == pytest.approx(95.9)    # 110 - 0.705*20

        # Stop = swing_low
        assert plan.stop_price == 90.0

        # Sizes: 20/40/40 split
        assert plan.size_50 == pytest.approx(plan.total_size * 0.20)
        assert plan.size_618 == pytest.approx(plan.total_size * 0.40)
        assert plan.size_705 == pytest.approx(plan.total_size * 0.40)

        # Total size check: risk_usdt / stop_distance
        # risk = 1000 * 0.01 = 10, stop_distance = |97.64 - 90| = 7.64
        assert plan.total_size == pytest.approx(10.0 / 7.64, rel=0.01)

        # Targets: LONG → price goes UP
        assert plan.partial_target > plan.price_618
        assert plan.final_target > plan.partial_target

    def test_build_plan_short(self, planner):
        """SHORT: fib retraces UP, stop above swing_high."""
        event = _mss(Direction.SHORT, swing_high=110, swing_low=90)
        plan = planner.build_plan(event)

        assert plan.direction == Direction.SHORT

        # Fib levels: SHORT retraces UP from swing_low
        assert plan.price_50 == pytest.approx(100.0)    # 90 + 0.5*20
        assert plan.price_618 == pytest.approx(102.36)   # 90 + 0.618*20
        assert plan.price_705 == pytest.approx(104.1)    # 90 + 0.705*20

        # Stop = swing_high
        assert plan.stop_price == 110.0

        # Targets: SHORT → price goes DOWN
        assert plan.partial_target < plan.price_618
        assert plan.final_target < plan.partial_target

    def test_size_weights_sum_to_total(self, planner):
        event = _mss(Direction.LONG)
        plan = planner.build_plan(event)
        assert plan.size_50 + plan.size_618 + plan.size_705 == pytest.approx(
            plan.total_size,
        )

    def test_risk_usdt_matches_budget(self, planner):
        """max_loss_usdt should equal budget * risk_pct / 100."""
        event = _mss(Direction.LONG)
        plan = planner.build_plan(event)
        assert plan.max_loss_usdt == pytest.approx(10.0)  # 1000 * 1%

    def test_final_target_is_3r(self, planner):
        """Final target should be 3R from the 61.8% entry."""
        event = _mss(Direction.LONG, swing_high=110, swing_low=90)
        plan = planner.build_plan(event)

        stop_dist = abs(plan.price_618 - plan.stop_price)
        expected_final = plan.price_618 + 3.0 * stop_dist
        assert plan.final_target == pytest.approx(expected_final)

    def test_partial_target_is_swing_extreme(self, planner):
        """Partial target should be at swing extreme (~1.618R)."""
        # LONG: partial at swing_high
        event = _mss(Direction.LONG, swing_high=110, swing_low=90)
        plan = planner.build_plan(event)
        assert plan.partial_target == pytest.approx(110.0)  # swing_high

        # SHORT: partial at swing_low
        event = _mss(Direction.SHORT, swing_high=110, swing_low=90)
        plan = planner.build_plan(event)
        assert plan.partial_target == pytest.approx(90.0)  # swing_low

    async def test_on_mss_confirmed_publishes(self, bus, planner):
        """Integration: MSS_CONFIRMED → ORDERS_PLANNED event."""
        planner.start()
        plans: list[OrderPlan] = []
        bus.subscribe(EventType.ORDERS_PLANNED, lambda p: plans.append(p))

        event = _mss(Direction.LONG)
        await planner._on_mss_confirmed(event)

        import asyncio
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
