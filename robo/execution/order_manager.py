"""
RoboRagazzi — Order Manager

Subscribes to ORDERS_APPROVED and creates limit entry orders on
the exchange. Tracks order state and emits ORDER_CREATED /
ORDER_FILLED / ORDER_CANCELLED events.

Also provides methods to create stop and take-profit orders
used by ExitManager.

Orders are persisted via the OrderRepository.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from robo.core.event_bus import EventBus
from robo.core.events import Direction, EventType, OrderEvent, OrderPlan
from robo.core.logger import get_logger
from robo.exchanges.base_adapter import ExchangeAdapter

logger = get_logger(__name__)


class OrderManager:
    """
    Manages order lifecycle on the exchange.

    Responsibilities:
      - Create limit entry orders from an approved OrderPlan
      - Create stop-loss and take-profit orders
      - Cancel orders
      - Track order<->plan mapping
    """

    def __init__(
        self,
        bus: EventBus,
        adapter: ExchangeAdapter,
        is_paper: bool = True,
    ) -> None:
        self._bus = bus
        self._adapter = adapter
        self._is_paper = is_paper

        # order_id → metadata mapping
        self._orders: dict[str, dict[str, Any]] = {}

    def start(self) -> None:
        """Subscribe to ORDERS_APPROVED events."""
        self._bus.subscribe(EventType.ORDERS_APPROVED, self._on_orders_approved)
        logger.info(f"OrderManager started (paper={self._is_paper})")

    @property
    def tracked_orders(self) -> dict[str, dict[str, Any]]:
        """All currently tracked orders."""
        return dict(self._orders)

    def get_order(self, order_id: str) -> Optional[dict[str, Any]]:
        return self._orders.get(order_id)

    # ── Event Handlers ────────────────────────────────────────────

    async def _on_orders_approved(self, plan: OrderPlan) -> None:
        """Create the 3 scaled limit entry orders."""
        side = "buy" if plan.direction == Direction.LONG else "sell"

        entries = [
            ("entry_50",  plan.price_50,  plan.size_50),
            ("entry_618", plan.price_618, plan.size_618),
            ("entry_705", plan.price_705, plan.size_705),
        ]

        for role, price, size in entries:
            # Skip zero-size entries (single-entry mode)
            if size <= 0 or price <= 0:
                continue
            try:
                result = await self._adapter.create_limit_order(
                    pair=plan.pair,
                    side=side,
                    amount=size,
                    price=price,
                )
                order_id = str(result.get("id", ""))

                self._orders[order_id] = {
                    "exchange_order_id": order_id,
                    "pair": plan.pair,
                    "direction": plan.direction,
                    "role": role,
                    "price": price,
                    "size": size,
                    "filled_size": 0.0,
                    "status": "open",
                    "plan": plan,
                    "is_paper": self._is_paper,
                    "created_at": datetime.utcnow(),
                }

                event = OrderEvent(
                    exchange_order_id=order_id,
                    pair=plan.pair,
                    direction=plan.direction,
                    price=price,
                    size=size,
                    filled_size=0.0,
                    status="open",
                    event_type=EventType.ORDER_CREATED,
                    metadata={"role": role},
                )
                await self._bus.publish(EventType.ORDER_CREATED, event)

            except Exception as e:
                logger.error(
                    f"Failed to create {role} order for {plan.pair}: {e}",
                    exc_info=True,
                )

    # ── Public Methods ────────────────────────────────────────────

    async def create_stop_order(
        self,
        pair: str,
        direction: Direction,
        amount: float,
        stop_price: float,
        role: str = "stop",
        plan: Optional[OrderPlan] = None,
    ) -> Optional[str]:
        """Create a stop-market order. Returns order_id or None."""
        # For a LONG position, stop is a sell below market
        # For a SHORT position, stop is a buy above market
        side = "sell" if direction == Direction.LONG else "buy"

        try:
            result = await self._adapter.create_stop_order(
                pair=pair, side=side, amount=amount, stop_price=stop_price,
            )
            order_id = str(result.get("id", ""))
            self._orders[order_id] = {
                "exchange_order_id": order_id,
                "pair": pair,
                "direction": direction,
                "role": role,
                "price": stop_price,
                "size": amount,
                "filled_size": 0.0,
                "status": "open",
                "plan": plan,
                "is_paper": self._is_paper,
                "created_at": datetime.utcnow(),
            }
            logger.info(
                f"Stop order created: {side} {amount} {pair} "
                f"@ {stop_price} ({role}) → {order_id}"
            )
            return order_id
        except Exception as e:
            logger.error(f"Failed to create stop order: {e}", exc_info=True)
            return None

    async def create_take_profit_order(
        self,
        pair: str,
        direction: Direction,
        amount: float,
        price: float,
        role: str = "final_tp",
        plan: Optional[OrderPlan] = None,
    ) -> Optional[str]:
        """Create a limit take-profit order. Returns order_id or None."""
        side = "sell" if direction == Direction.LONG else "buy"

        try:
            result = await self._adapter.create_limit_order(
                pair=pair, side=side, amount=amount, price=price,
            )
            order_id = str(result.get("id", ""))
            self._orders[order_id] = {
                "exchange_order_id": order_id,
                "pair": pair,
                "direction": direction,
                "role": role,
                "price": price,
                "size": amount,
                "filled_size": 0.0,
                "status": "open",
                "plan": plan,
                "is_paper": self._is_paper,
                "created_at": datetime.utcnow(),
            }
            logger.info(
                f"TP order created: {side} {amount} {pair} "
                f"@ {price} ({role}) → {order_id}"
            )
            return order_id
        except Exception as e:
            logger.error(f"Failed to create TP order: {e}", exc_info=True)
            return None

    async def cancel_order_by_id(self, order_id: str, pair: str) -> bool:
        """Cancel an order. Returns True if successful."""
        try:
            await self._adapter.cancel_order(order_id, pair)
            if order_id in self._orders:
                self._orders[order_id]["status"] = "cancelled"

            event = OrderEvent(
                exchange_order_id=order_id,
                pair=pair,
                direction=self._orders.get(order_id, {}).get(
                    "direction", Direction.LONG,
                ),
                price=self._orders.get(order_id, {}).get("price", 0.0),
                size=self._orders.get(order_id, {}).get("size", 0.0),
                filled_size=self._orders.get(order_id, {}).get("filled_size", 0.0),
                status="cancelled",
                event_type=EventType.ORDER_CANCELLED,
            )
            await self._bus.publish(EventType.ORDER_CANCELLED, event)
            return True
        except Exception as e:
            logger.error(f"Failed to cancel order {order_id}: {e}")
            return False

    async def mark_filled(
        self,
        order_id: str,
        filled_size: Optional[float] = None,
    ) -> None:
        """
        Mark an order as filled (called by fill simulator or exchange events).

        Publishes ORDER_FILLED event.
        """
        order = self._orders.get(order_id)
        if order is None:
            logger.warning(f"mark_filled: unknown order {order_id}")
            return

        order["filled_size"] = filled_size or order["size"]
        order["status"] = "filled"

        event = OrderEvent(
            exchange_order_id=order_id,
            pair=order["pair"],
            direction=order["direction"],
            price=order["price"],
            size=order["size"],
            filled_size=order["filled_size"],
            status="filled",
            event_type=EventType.ORDER_FILLED,
            metadata={"role": order["role"]},
        )
        await self._bus.publish(EventType.ORDER_FILLED, event)

    def get_orders_by_pair(self, pair: str) -> list[dict[str, Any]]:
        """Get all tracked orders for a pair."""
        return [o for o in self._orders.values() if o["pair"] == pair]

    def get_orders_by_role(self, pair: str, role: str) -> list[dict[str, Any]]:
        """Get tracked orders by pair and role."""
        return [
            o for o in self._orders.values()
            if o["pair"] == pair and o["role"] == role
        ]
