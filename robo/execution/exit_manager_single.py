"""
RoboRagazzi — Single-Exit Manager

Simplified exit manager for the single-entry strategy:
  - On POSITION_OPENED → place stop-loss + single take-profit (100%)
  - On POSITION_CLOSED → clean up, release budget
  - NO partial TP / breakeven stop flow

Paired with EntryPlannerSingle (100% @ 61.8%, TP @ 1R).
"""
from __future__ import annotations

from robo.core.event_bus import EventBus
from robo.core.events import EventType
from robo.core.logger import get_logger
from robo.execution.order_manager import OrderManager
from robo.execution.position_tracker import Position, PositionTracker
from robo.risk.budget_manager import BudgetManager
from robo.risk.risk_engine import RiskEngine

logger = get_logger(__name__)


class ExitManagerSingle:
    """
    Manages stop-loss and a single take-profit for positions.

    No partial exit flow — the full position exits at one TP or at stop.
    """

    def __init__(
        self,
        bus: EventBus,
        order_manager: OrderManager,
        position_tracker: PositionTracker,
        risk_engine: RiskEngine,
        budget_manager: BudgetManager,
    ) -> None:
        self._bus = bus
        self._orders = order_manager
        self._tracker = position_tracker
        self._risk = risk_engine
        self._budget = budget_manager

    def start(self) -> None:
        """Subscribe to position lifecycle events."""
        self._bus.subscribe(EventType.POSITION_OPENED, self._on_position_opened)
        self._bus.subscribe(EventType.POSITION_CLOSED, self._on_position_closed)
        logger.info("ExitManagerSingle started (SL + single TP).")

    # ── Event Handlers ────────────────────────────────────────────

    async def _on_position_opened(self, pos: Position) -> None:
        """
        Place exit orders:
          - Stop-loss on the full filled size
          - Single take-profit on the full size @ partial_target (1R)
        """
        self._risk.increment_positions()

        # Stop-loss
        stop_id = await self._orders.create_stop_order(
            pair=pos.pair,
            direction=pos.direction,
            amount=pos.filled_size,
            stop_price=pos.stop_price,
            role="stop",
            plan=pos.plan,
        )
        if stop_id:
            self._tracker.link_stop_order(pos.position_id, stop_id)

        # Single take-profit (100% of filled size at partial_target)
        tp_id = await self._orders.create_take_profit_order(
            pair=pos.pair,
            direction=pos.direction,
            amount=pos.filled_size,
            price=pos.partial_target,
            role="final_tp",
            plan=pos.plan,
        )
        if tp_id:
            self._tracker.link_tp_order(pos.position_id, tp_id)

        logger.info(
            f"Exit orders (single) placed for {pos.position_id}: "
            f"SL={pos.stop_price:.2f} | "
            f"TP={pos.partial_target:.2f} ({pos.filled_size:.6f})"
        )

    async def _on_position_closed(self, pos: Position) -> None:
        """
        Clean up after a position is fully closed:
          - Cancel any remaining open orders
          - Decrement open position count
          - Release budget reservation
        """
        self._risk.decrement_positions()

        # Release budget reservation if exists
        trade_id = None
        if pos.plan and pos.plan.mss_event.signal.metadata.get("trade_id"):
            trade_id = pos.plan.mss_event.signal.metadata["trade_id"]

        if trade_id and self._budget.has_reservation(trade_id):
            self._budget.release(trade_id)

        # Cancel remaining entry/exit orders for this pair
        for order_id, order in list(self._orders.tracked_orders.items()):
            if (
                order["pair"] == pos.pair
                and order["status"] == "open"
            ):
                await self._orders.cancel_order_by_id(order_id, pos.pair)

        logger.info(
            f"Position cleanup done: {pos.position_id} | "
            f"reason={pos.close_reason} | pnl={pos.realized_pnl:+.2f} USDT"
        )
