"""
RoboRagazzi — Paper Fill Simulator

Subscribes to CANDLE_CLOSED events and checks whether any pending
paper orders should be filled based on the candle's price action.

Logic:
  - Limit BUY  → filled if candle LOW ≤ order price
  - Limit SELL → filled if candle HIGH ≥ order price
  - Stop BUY   → filled if candle HIGH ≥ stop price (trigger)
  - Stop SELL  → filled if candle LOW ≤ stop price (trigger)

After filling, calls OrderManager.mark_filled() to emit ORDER_FILLED
events and trigger the rest of the execution pipeline.
"""
from __future__ import annotations

from typing import Optional

from robo.core.event_bus import EventBus
from robo.core.events import CandleClosedEvent, EventType
from robo.core.logger import get_logger
from robo.execution.order_manager import OrderManager
from robo.paper_trading.paper_exchange import PaperExchange

logger = get_logger(__name__)


class PaperFillSimulator:
    """
    Simulates order fills based on candle price action.

    Runs on the lowest timeframe candle (5m by default) to
    get the most granular fill simulation.
    """

    def __init__(
        self,
        bus: EventBus,
        paper_exchange: PaperExchange,
        order_manager: OrderManager,
        fill_timeframe: str = "5m",
    ) -> None:
        self._bus = bus
        self._exchange = paper_exchange
        self._order_manager = order_manager
        self._fill_timeframe = fill_timeframe
        self._fills_count = 0

    def start(self) -> None:
        """Subscribe to CANDLE_CLOSED events."""
        self._bus.subscribe(EventType.CANDLE_CLOSED, self._on_candle_closed)
        logger.info(
            f"PaperFillSimulator started | "
            f"checking fills on {self._fill_timeframe} candles"
        )

    @property
    def fills_count(self) -> int:
        """Total number of fills simulated."""
        return self._fills_count

    async def _on_candle_closed(self, event: CandleClosedEvent) -> None:
        """Check pending orders against the closed candle."""
        # Only check on the configured timeframe
        if event.timeframe != self._fill_timeframe:
            return

        open_orders = self._exchange.get_open_orders()
        if not open_orders:
            return

        # Filter orders for this pair
        pair_orders = [o for o in open_orders if o["pair"] == event.pair]

        for order in pair_orders:
            fill_price = self._should_fill(order, event)
            if fill_price is not None:
                await self._execute_fill(order, fill_price)

    def _should_fill(
        self,
        order: dict,
        candle: CandleClosedEvent,
    ) -> float | None:
        """
        Determine if an order should be filled based on candle price range.

        Returns the fill price if triggered, or None.
        """
        order_type = order.get("type", "")
        side = order.get("side", "")
        price = order.get("price", 0.0)

        if order_type == "limit":
            if side == "buy" and candle.low <= price:
                # Limit buy filled — price touched or went below
                return price
            elif side == "sell" and candle.high >= price:
                # Limit sell filled — price touched or went above
                return price

        elif order_type == "stop":
            stop_price = order.get("stopPrice", price)
            if side == "sell" and candle.low <= stop_price:
                # Stop sell (stop-loss for long) — triggered
                # Fill at stop price (idealized, no slippage for now)
                return stop_price
            elif side == "buy" and candle.high >= stop_price:
                # Stop buy (stop-loss for short) — triggered
                return stop_price

        return None

    async def _execute_fill(self, order: dict, fill_price: float) -> None:
        """Execute a simulated fill."""
        order_id = order["id"]

        # Fill on the paper exchange (updates balance)
        filled = self._exchange.fill_order(order_id, fill_price)
        if filled is None:
            return

        # Notify OrderManager to emit ORDER_FILLED event
        await self._order_manager.mark_filled(order_id, filled["amount"])
        self._fills_count += 1

        logger.info(
            f"[PAPER FILL] {order['side'].upper()} "
            f"{order['amount']:.6f} {order['pair']} "
            f"@ {fill_price:.4f} ({order['type']}) → {order_id}"
        )

    async def check_orders_against_price(
        self,
        pair: str,
        high: float,
        low: float,
    ) -> int:
        """
        Manual check: test all open orders for a pair against a price range.
        Returns count of fills executed.

        Useful for testing or replaying historical data.
        """
        fills = 0
        open_orders = self._exchange.get_open_orders()
        pair_orders = [o for o in open_orders if o["pair"] == pair]

        for order in pair_orders:
            order_type = order.get("type", "")
            side = order.get("side", "")
            price = order.get("price", 0.0)
            fill_price = None

            if order_type == "limit":
                if side == "buy" and low <= price:
                    fill_price = price
                elif side == "sell" and high >= price:
                    fill_price = price
            elif order_type == "stop":
                stop_price = order.get("stopPrice", price)
                if side == "sell" and low <= stop_price:
                    fill_price = stop_price
                elif side == "buy" and high >= stop_price:
                    fill_price = stop_price

            if fill_price is not None:
                await self._execute_fill(order, fill_price)
                fills += 1

        return fills
