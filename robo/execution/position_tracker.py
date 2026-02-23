"""
RoboRagazzi — Position Tracker

Tracks in-memory state of active trading positions.

Subscribes to ORDER_FILLED events and maintains:
  - Position state (pending → active → partial_closed → closed)
  - Average entry price
  - Filled size tracking
  - Stop / target price levels

Emits POSITION_OPENED when a position's first entry fill arrives.
Emits POSITION_CLOSED when the position is fully closed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from robo.core.event_bus import EventBus
from robo.core.events import Direction, EventType, OrderEvent, OrderPlan
from robo.core.logger import get_logger

logger = get_logger(__name__)


@dataclass
class Position:
    """In-memory representation of an active position."""
    position_id:      str
    pair:             str
    direction:        Direction
    strategy_name:    str

    # Size
    planned_size:     float = 0.0
    filled_size:      float = 0.0
    closed_size:      float = 0.0

    # Prices
    avg_entry_price:  float = 0.0
    stop_price:       float = 0.0
    partial_target:   float = 0.0
    final_target:     float = 0.0

    # Risk
    planned_risk_usdt: float = 0.0

    # Flags
    partial_hit:       bool = False
    stop_at_breakeven: bool = False

    # State
    status:           str = "pending"  # pending | active | partial_closed | closed
    opened_at:        Optional[datetime] = None
    closed_at:        Optional[datetime] = None
    close_reason:     Optional[str] = None

    # Linked order IDs
    entry_order_ids:  list[str] = field(default_factory=list)
    stop_order_id:    Optional[str] = None
    tp_order_ids:     list[str] = field(default_factory=list)

    # Reference
    plan:             Optional[OrderPlan] = None

    # PnL tracking
    realized_pnl:     float = 0.0

    @property
    def remaining_size(self) -> float:
        """Size still open (filled - closed)."""
        return max(0.0, self.filled_size - self.closed_size)

    @property
    def is_open(self) -> bool:
        return self.status in ("active", "partial_closed")


class PositionTracker:
    """
    Central position state manager.

    Usage:
        tracker = PositionTracker(bus, risk_engine)
        tracker.start()
    """

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._positions: dict[str, Position] = {}  # position_id → Position
        self._pair_to_position: dict[str, str] = {}  # pair → active position_id

    def start(self) -> None:
        """Subscribe to fill events."""
        self._bus.subscribe(EventType.ORDER_FILLED, self._on_order_filled)
        logger.info("PositionTracker started.")

    # ── Accessors ─────────────────────────────────────────────────

    def get_position(self, position_id: str) -> Optional[Position]:
        return self._positions.get(position_id)

    def get_position_for_pair(self, pair: str) -> Optional[Position]:
        pid = self._pair_to_position.get(pair)
        if pid:
            return self._positions.get(pid)
        return None

    def get_open_positions(self) -> list[Position]:
        return [p for p in self._positions.values() if p.is_open]

    def get_all_positions(self) -> list[Position]:
        return list(self._positions.values())

    # ── Position Creation ─────────────────────────────────────────

    def create_from_plan(self, plan: OrderPlan) -> Position:
        """
        Create a pending position from an approved OrderPlan.
        Called when entry orders are created (before fills).
        """
        position_id = f"{plan.pair}_{plan.direction.value}_{id(plan)}"

        pos = Position(
            position_id=position_id,
            pair=plan.pair,
            direction=plan.direction,
            strategy_name=plan.mss_event.signal.strategy_name,
            planned_size=plan.total_size,
            stop_price=plan.stop_price,
            partial_target=plan.partial_target,
            final_target=plan.final_target,
            planned_risk_usdt=plan.max_loss_usdt,
            plan=plan,
        )
        self._positions[position_id] = pos
        self._pair_to_position[plan.pair] = position_id
        logger.info(
            f"Position created: {position_id} | "
            f"{plan.direction.value} {plan.pair} | "
            f"size={plan.total_size:.6f}"
        )
        return pos

    def link_entry_order(self, position_id: str, order_id: str) -> None:
        """Associate an entry order ID with a position."""
        pos = self._positions.get(position_id)
        if pos:
            pos.entry_order_ids.append(order_id)

    def link_stop_order(self, position_id: str, order_id: str) -> None:
        pos = self._positions.get(position_id)
        if pos:
            pos.stop_order_id = order_id

    def link_tp_order(self, position_id: str, order_id: str) -> None:
        pos = self._positions.get(position_id)
        if pos:
            pos.tp_order_ids.append(order_id)

    # ── Fill Processing ───────────────────────────────────────────

    async def _on_order_filled(self, event: OrderEvent) -> None:
        """Process an ORDER_FILLED event and update position state."""
        role = event.metadata.get("role", "")

        # Is this an entry fill?
        if role.startswith("entry_"):
            await self._process_entry_fill(event)
        elif role in ("stop", "partial_tp", "final_tp"):
            await self._process_exit_fill(event, role)
        else:
            logger.debug(f"Ignoring fill for unknown role: {role}")

    async def _process_entry_fill(self, event: OrderEvent) -> None:
        """Handle an entry order fill — activate position if first fill."""
        pos = self.get_position_for_pair(event.pair)
        if pos is None:
            logger.warning(
                f"Entry fill for {event.pair} but no position tracked"
            )
            return

        # Validate this order belongs to the current position
        if event.exchange_order_id not in pos.entry_order_ids:
            logger.warning(
                f"Stale entry fill {event.exchange_order_id} for "
                f"{event.pair} — does not belong to "
                f"{pos.position_id}, ignoring."
            )
            return

        # Update average entry price (weighted average)
        old_value = pos.avg_entry_price * pos.filled_size
        new_value = event.price * event.filled_size
        pos.filled_size += event.filled_size
        pos.avg_entry_price = (
            (old_value + new_value) / pos.filled_size
            if pos.filled_size > 0 else 0.0
        )

        logger.info(
            f"Entry fill: {event.pair} +{event.filled_size} "
            f"@ {event.price} | total_filled={pos.filled_size:.6f} "
            f"avg_entry={pos.avg_entry_price:.4f}"
        )

        # First fill → open the position
        if pos.status == "pending":
            pos.status = "active"
            pos.opened_at = datetime.utcnow()
            logger.info(
                f"POSITION OPENED: {pos.position_id} | "
                f"{pos.direction.value} {pos.pair}"
            )
            await self._bus.publish(EventType.POSITION_OPENED, pos)

    async def _process_exit_fill(self, event: OrderEvent, role: str) -> None:
        """Handle exit fills (stop, partial TP, final TP)."""
        pos = self.get_position_for_pair(event.pair)
        if pos is None:
            logger.warning(
                f"Exit fill for {event.pair} but no position tracked"
            )
            return

        # Validate this order belongs to the current position
        valid_ids: set[str] = set(pos.tp_order_ids)
        if pos.stop_order_id:
            valid_ids.add(pos.stop_order_id)
        if event.exchange_order_id not in valid_ids:
            logger.warning(
                f"Stale exit fill {event.exchange_order_id} ({role}) for "
                f"{event.pair} — does not belong to "
                f"{pos.position_id}, ignoring."
            )
            return

        pos.closed_size += event.filled_size

        # Calculate PnL for this fill
        if pos.direction == Direction.LONG:
            pnl = (event.price - pos.avg_entry_price) * event.filled_size
        else:
            pnl = (pos.avg_entry_price - event.price) * event.filled_size
        pos.realized_pnl += pnl

        logger.info(
            f"Exit fill ({role}): {event.pair} -{event.filled_size} "
            f"@ {event.price} | pnl={pnl:+.2f} USDT | "
            f"remaining={pos.remaining_size:.6f}"
        )

        if role == "partial_tp":
            pos.partial_hit = True
            await self._bus.publish(EventType.PARTIAL_TARGET_HIT, pos)

        if role == "stop":
            await self._close_position(pos, "stop")
        elif pos.remaining_size <= 0:
            await self._close_position(pos, role)

    async def _close_position(self, pos: Position, reason: str) -> None:
        """Mark position as fully closed."""
        pos.status = "closed"
        pos.closed_at = datetime.utcnow()
        pos.close_reason = reason
        self._pair_to_position.pop(pos.pair, None)

        logger.info(
            f"POSITION CLOSED: {pos.position_id} | reason={reason} | "
            f"pnl={pos.realized_pnl:+.2f} USDT"
        )
        await self._bus.publish(EventType.POSITION_CLOSED, pos)

    # ── Recovery ──────────────────────────────────────────────────

    def restore_position(self, pos: Position) -> None:
        """
        Restore a position from persistence (restart recovery).

        Used by startup routine to rebuild in-memory state from DB.
        """
        self._positions[pos.position_id] = pos
        if pos.is_open:
            self._pair_to_position[pos.pair] = pos.position_id
        logger.info(
            f"Position restored: {pos.position_id} | "
            f"status={pos.status} | filled={pos.filled_size:.6f}"
        )
