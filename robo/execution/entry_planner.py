"""
RoboRagazzi — Entry Planner

Subscribes to MSS_CONFIRMED events and produces a fully-specified
OrderPlan with:
  - 3 scaled limit entries at Fibonacci retracement levels
      50.0%  → 20% of total size
      61.8%  → 40% of total size
      70.5%  → 40% of total size
  - Stop-loss price
  - Partial target (70% exit at swing extreme ~1.618R)
  - Final target (3R from the 61.8% entry)
  - Position sizing via PositionSizer (1% budget risk)

Flow:
    MSS_CONFIRMED → EntryPlanner → ORDERS_PLANNED → RiskEngine
"""
from __future__ import annotations

from robo.core.event_bus import EventBus
from robo.core.events import Direction, EventType, MSSConfirmedEvent, OrderPlan
from robo.core.logger import get_logger
from robo.signals.fibonacci import calculate_fib_levels
from robo.risk.sizing import calculate_position_size

logger = get_logger(__name__)


class EntryPlanner:
    """
    Converts MSS confirmations into complete order plans.

    Configuration (from settings.yaml → execution):
        entry_dist_pct:
            entry_50:  0.20
            entry_618: 0.40
            entry_705: 0.40
        partial_exit_pct: 0.70
        final_target_rr:  3.0
    """

    def __init__(
        self,
        bus: EventBus,
        budget: float,
        risk_pct: float = 1.0,
        entry_weight_50: float = 0.20,
        entry_weight_618: float = 0.40,
        entry_weight_705: float = 0.40,
        partial_exit_pct: float = 0.70,
        final_target_rr: float = 3.0,
    ) -> None:
        self._bus = bus
        self._budget = budget
        self._risk_pct = risk_pct
        self._w50 = entry_weight_50
        self._w618 = entry_weight_618
        self._w705 = entry_weight_705
        self._partial_exit_pct = partial_exit_pct
        self._final_target_rr = final_target_rr

    def start(self) -> None:
        """Subscribe to MSS_CONFIRMED events on the bus."""
        self._bus.subscribe(EventType.MSS_CONFIRMED, self._on_mss_confirmed)
        logger.info("EntryPlanner started.")

    async def _on_mss_confirmed(self, event: MSSConfirmedEvent) -> None:
        """Build an OrderPlan from an MSS confirmation and publish it."""
        try:
            plan = self.build_plan(event)
            logger.info(
                f"OrderPlan built: {plan.pair} {plan.direction.value} | "
                f"size={plan.total_size:.6f} @ fib 50={plan.price_50:.2f} "
                f"618={plan.price_618:.2f} 705={plan.price_705:.2f} | "
                f"stop={plan.stop_price:.2f} | "
                f"partial_tp={plan.partial_target:.2f} "
                f"final_tp={plan.final_target:.2f}"
            )
            await self._bus.publish(EventType.ORDERS_PLANNED, plan)
        except Exception as e:
            logger.error(
                f"EntryPlanner failed for {event.pair}: {e}", exc_info=True,
            )

    def build_plan(self, event: MSSConfirmedEvent) -> OrderPlan:
        """
        Synchronous plan builder (testable without bus).

        Args:
            event: MSS confirmation with swing high/low.

        Returns:
            Complete OrderPlan ready for risk validation.
        """
        direction = event.direction

        # ── 1. Fibonacci levels ───────────────────────────────────
        fib = calculate_fib_levels(direction, event.swing_high, event.swing_low)

        # ── 2. Position sizing ────────────────────────────────────
        # Reference entry = 61.8% fib (weighted centre of the 3 entries)
        sizing = calculate_position_size(
            budget=self._budget,
            risk_pct=self._risk_pct,
            entry_price=fib.price_618,
            stop_price=fib.stop_price,
            direction=direction,
        )

        total = sizing.total_size

        # ── 3. Scaled sizes ───────────────────────────────────────
        size_50 = total * self._w50
        size_618 = total * self._w618
        size_705 = total * self._w705

        # ── 4. Target prices ─────────────────────────────────────
        stop_distance = sizing.stop_distance
        r_unit = stop_distance  # 1R = distance from 61.8% to stop

        if direction == Direction.LONG:
            partial_target = fib.swing_high  # swing extreme (~1.618R)
            final_target = fib.price_618 + self._final_target_rr * r_unit
        else:  # SHORT
            partial_target = fib.swing_low  # swing extreme (~1.618R)
            final_target = fib.price_618 - self._final_target_rr * r_unit

        return OrderPlan(
            mss_event=event,
            pair=event.pair,
            direction=direction,
            price_50=fib.price_50,
            price_618=fib.price_618,
            price_705=fib.price_705,
            size_50=size_50,
            size_618=size_618,
            size_705=size_705,
            total_size=total,
            stop_price=fib.stop_price,
            partial_target=partial_target,
            final_target=final_target,
            max_loss_usdt=sizing.risk_usdt,
            risk_pct=sizing.risk_pct,
        )
