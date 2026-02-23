"""
RoboRagazzi — Single-Entry Planner (100% @ 61.8%)

Simplified entry strategy:
  - 100% of position size enters at the 61.8% Fibonacci retracement
  - Single take-profit at the swing extreme (swing_high for LONG,
    swing_low for SHORT) → natural R:R = 0.618/0.382 ≈ 1.618
  - Stop-loss at opposite swing extreme (same as original)

Compared to the original EntryPlanner which scales in 3 entries
(20%@50%, 40%@61.8%, 40%@70.5%) with partial TP + final TP,
this variant concentrates all risk on a single fill and exits once.

Flow:
    MSS_CONFIRMED → EntryPlannerSingle → ORDERS_PLANNED → RiskEngine
"""
from __future__ import annotations

from robo.core.event_bus import EventBus
from robo.core.events import Direction, EventType, MSSConfirmedEvent, OrderPlan
from robo.core.logger import get_logger
from robo.risk.sizing import calculate_position_size
from robo.signals.fibonacci import calculate_fib_levels

logger = get_logger(__name__)


class EntryPlannerSingle:
    """
    Converts MSS confirmations into a single-entry order plan.

    100% of the position at 61.8% fib. TP at swing extreme (R:R ≈ 1.618).
    """

    def __init__(
        self,
        bus: EventBus,
        budget: float,
        risk_pct: float = 1.0,
    ) -> None:
        self._bus = bus
        self._budget = budget
        self._risk_pct = risk_pct

    def start(self) -> None:
        """Subscribe to MSS_CONFIRMED events on the bus."""
        self._bus.subscribe(EventType.MSS_CONFIRMED, self._on_mss_confirmed)
        logger.info("EntryPlannerSingle started (100% @ 61.8%, TP @ swing, R:R ≈ 1.618).")

    async def _on_mss_confirmed(self, event: MSSConfirmedEvent) -> None:
        """Build a single-entry OrderPlan and publish it."""
        try:
            plan = self.build_plan(event)
            logger.info(
                f"OrderPlan (single) built: {plan.pair} "
                f"{plan.direction.value} | size={plan.total_size:.6f} "
                f"@ 618={plan.price_618:.2f} | "
                f"stop={plan.stop_price:.2f} | "
                f"tp={plan.partial_target:.2f} (swing, ~1.618R)"
            )
            await self._bus.publish(EventType.ORDERS_PLANNED, plan)
        except Exception as e:
            logger.error(
                f"EntryPlannerSingle failed for {event.pair}: {e}",
                exc_info=True,
            )

    def build_plan(self, event: MSSConfirmedEvent) -> OrderPlan:
        """
        Build a single-entry plan: 100% @ 61.8% fib, TP @ swing.

        The target is the opposite swing extreme:
          LONG  → TP at swing_high  (reward = 0.618 × range)
          SHORT → TP at swing_low   (reward = 0.618 × range)
          Risk  = 0.382 × range  →  R:R = 0.618/0.382 ≈ 1.618

        Reuses the standard OrderPlan dataclass:
          - price_50, price_705 are set to 0 (no entries there)
          - size_50, size_705 are 0
          - size_618 = total_size (100%)
          - partial_target = swing TP (used as the single exit)
          - final_target = same as partial_target (unused)
        """
        direction = event.direction

        # ── 1. Fibonacci levels ───────────────────────────────────
        fib = calculate_fib_levels(direction, event.swing_high, event.swing_low)

        # ── 2. Position sizing ────────────────────────────────────
        sizing = calculate_position_size(
            budget=self._budget,
            risk_pct=self._risk_pct,
            entry_price=fib.price_618,
            stop_price=fib.stop_price,
            direction=direction,
        )
        total = sizing.total_size

        # ── 3. Target = swing extreme (natural R:R ≈ 1.618) ──────
        if direction == Direction.LONG:
            target = fib.swing_high     # exit at the top of the range
        else:
            target = fib.swing_low      # exit at the bottom of the range

        return OrderPlan(
            mss_event=event,
            pair=event.pair,
            direction=direction,
            price_50=0.0,        # no entry at 50%
            price_618=fib.price_618,
            price_705=0.0,       # no entry at 70.5%
            size_50=0.0,
            size_618=total,      # 100% here
            size_705=0.0,
            total_size=total,
            stop_price=fib.stop_price,
            partial_target=target,   # Single TP (swing)
            final_target=target,     # Same (no secondary exit)
            max_loss_usdt=sizing.risk_usdt,
            risk_pct=sizing.risk_pct,
        )
