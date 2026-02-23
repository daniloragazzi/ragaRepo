"""
RoboRagazzi — Exit Manager

Manages exit orders for open positions:
  1. On POSITION_OPENED → place stop-loss + partial take-profit (70% @ 1R)
  2. On PARTIAL_TARGET_HIT → move stop to breakeven, place final TP (30% @ 3R)
  3. On STOP_HIT / FINAL_TARGET_HIT → clean up, release budget

Flow:
    POSITION_OPENED  → place SL + partial TP
    PARTIAL_TARGET_HIT → cancel old SL, place SL @ breakeven + final TP
    POSITION_CLOSED → release budget, update risk engine

The ExitManager does NOT decide *when* to exit — it only manages
the exit order lifecycle. Fill detection happens in
PositionTracker → ORDER_FILLED events.
"""
from __future__ import annotations

from robo.core.event_bus import EventBus
from robo.core.events import Direction, EventType
from robo.core.logger import get_logger
from robo.execution.order_manager import OrderManager
from robo.execution.position_tracker import Position, PositionTracker
from robo.risk.budget_manager import BudgetManager
from robo.risk.risk_engine import RiskEngine

logger = get_logger(__name__)


class ExitManager:
    """
    Orchestrates stop-loss, partial take-profit, and final take-profit
    orders for active positions.
    """

    def __init__(
        self,
        bus: EventBus,
        order_manager: OrderManager,
        position_tracker: PositionTracker,
        risk_engine: RiskEngine,
        budget_manager: BudgetManager,
        partial_exit_pct: float = 0.70,
    ) -> None:
        self._bus = bus
        self._orders = order_manager
        self._tracker = position_tracker
        self._risk = risk_engine
        self._budget = budget_manager
        self._partial_exit_pct = partial_exit_pct

    def start(self) -> None:
        """Subscribe to position lifecycle events."""
        self._bus.subscribe(EventType.POSITION_OPENED, self._on_position_opened)
        self._bus.subscribe(
            EventType.PARTIAL_TARGET_HIT, self._on_partial_target_hit,
        )
        self._bus.subscribe(EventType.POSITION_CLOSED, self._on_position_closed)
        logger.info("ExitManager started.")

    # ── Event Handlers ────────────────────────────────────────────

    async def _on_position_opened(self, pos: Position) -> None:
        """
        Place initial exit orders:
          - Stop-loss on the full filled size
          - Partial take-profit limit order (70% of filled_size @ 1R)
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

        # Partial take-profit (70% of filled size at partial target)
        partial_size = pos.filled_size * self._partial_exit_pct

        partial_tp_id = await self._orders.create_take_profit_order(
            pair=pos.pair,
            direction=pos.direction,
            amount=partial_size,
            price=pos.partial_target,
            role="partial_tp",
            plan=pos.plan,
        )
        if partial_tp_id:
            self._tracker.link_tp_order(pos.position_id, partial_tp_id)

        logger.info(
            f"Exit orders placed for {pos.position_id}: "
            f"SL={pos.stop_price:.2f} | "
            f"partial_TP={pos.partial_target:.2f} ({partial_size:.6f})"
        )

    async def _on_partial_target_hit(self, pos: Position) -> None:
        """
        After partial TP fills:
          1. Cancel old stop order
          2. Place new stop at breakeven (avg entry)
          3. Place final take-profit for remaining size
        """
        # Cancel old stop
        if pos.stop_order_id:
            await self._orders.cancel_order_by_id(pos.stop_order_id, pos.pair)

        # Move stop to breakeven
        pos.stop_at_breakeven = True
        pos.stop_price = pos.avg_entry_price  # breakeven

        new_stop_id = await self._orders.create_stop_order(
            pair=pos.pair,
            direction=pos.direction,
            amount=pos.remaining_size,
            stop_price=pos.avg_entry_price,
            role="stop",
            plan=pos.plan,
        )
        if new_stop_id:
            self._tracker.link_stop_order(pos.position_id, new_stop_id)

        # Final take-profit for remaining size
        final_tp_id = await self._orders.create_take_profit_order(
            pair=pos.pair,
            direction=pos.direction,
            amount=pos.remaining_size,
            price=pos.final_target,
            role="final_tp",
            plan=pos.plan,
        )
        if final_tp_id:
            self._tracker.link_tp_order(pos.position_id, final_tp_id)

        await self._bus.publish(EventType.STOP_MOVED_BREAKEVEN, pos)

        logger.info(
            f"Breakeven stop set for {pos.position_id}: "
            f"SL={pos.avg_entry_price:.2f} | "
            f"final_TP={pos.final_target:.2f} ({pos.remaining_size:.6f})"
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
