"""
RoboRagazzi — Execution Coordinator

Ties together OrderManager, PositionTracker, and ExitManager
to handle the ORDERS_APPROVED → ORDER_CREATED → position creation
flow in a single place.

Subscribes to ORDERS_APPROVED: creates a Position from the plan
and links entry order IDs as they are created.
"""
from __future__ import annotations

from robo.core.event_bus import EventBus
from robo.core.events import EventType, OrderEvent, OrderPlan
from robo.core.logger import get_logger
from robo.execution.order_manager import OrderManager
from robo.execution.position_tracker import PositionTracker

logger = get_logger(__name__)


class ExecutionCoordinator:
    """
    Bridges approved plans to position tracking.

    Flow:
        1. ORDERS_APPROVED → create Position in tracker
        2. ORDER_CREATED → link order to position
    """

    def __init__(
        self,
        bus: EventBus,
        order_manager: OrderManager,
        position_tracker: PositionTracker,
    ) -> None:
        self._bus = bus
        self._orders = order_manager
        self._tracker = position_tracker

    def start(self) -> None:
        """Subscribe to events."""
        self._bus.subscribe(
            EventType.ORDERS_APPROVED, self._on_orders_approved,
        )
        self._bus.subscribe(
            EventType.ORDER_CREATED, self._on_order_created,
        )
        logger.info("ExecutionCoordinator started.")

    async def _on_orders_approved(self, plan: OrderPlan) -> None:
        """Create a pending position from the approved plan."""
        self._tracker.create_from_plan(plan)

    async def _on_order_created(self, event: OrderEvent) -> None:
        """Link newly created entry orders to their position."""
        pos = self._tracker.get_position_for_pair(event.pair)
        if pos and event.metadata.get("role", "").startswith("entry_"):
            self._tracker.link_entry_order(
                pos.position_id, event.exchange_order_id,
            )
