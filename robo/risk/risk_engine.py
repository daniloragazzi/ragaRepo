"""
RoboRagazzi — Risk Engine

Gatekeeper that validates every OrderPlan before orders are created.

Checks:
  1. Budget availability (via BudgetManager)
  2. Max open positions limit
  3. Per-trade risk within configured maximum
  4. Price sanity (entry above stop for LONG, below for SHORT)

Flow:
    ORDERS_PLANNED → RiskEngine.validate() → ORDERS_APPROVED (or reject)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from robo.core.event_bus import EventBus
from robo.core.events import Direction, EventType, OrderPlan
from robo.core.logger import get_logger
from robo.risk.budget_manager import BudgetManager

logger = get_logger(__name__)


@dataclass
class RejectionReason:
    """Why a plan was rejected."""
    code: str
    message: str


class RiskEngine:
    """
    Validates OrderPlans against risk limits.

    Subscribes to ORDERS_PLANNED → validates → publishes ORDERS_APPROVED
    or logs rejection.
    """

    def __init__(
        self,
        bus: EventBus,
        budget_manager: BudgetManager,
        max_risk_pct: float = 1.0,
        max_open_positions: int = 3,
    ) -> None:
        self._bus = bus
        self._budget = budget_manager
        self._max_risk_pct = max_risk_pct
        self._max_open_positions = max_open_positions
        self._open_position_count = 0

    def start(self) -> None:
        """Subscribe to ORDERS_PLANNED events."""
        self._bus.subscribe(EventType.ORDERS_PLANNED, self._on_orders_planned)
        logger.info(
            f"RiskEngine started | max_risk={self._max_risk_pct}% "
            f"max_positions={self._max_open_positions}"
        )

    @property
    def open_position_count(self) -> int:
        return self._open_position_count

    def increment_positions(self) -> None:
        """Called when a new position is opened."""
        self._open_position_count += 1

    def decrement_positions(self) -> None:
        """Called when a position is fully closed."""
        self._open_position_count = max(0, self._open_position_count - 1)

    def set_position_count(self, count: int) -> None:
        """Set absolute position count (e.g. after recovery)."""
        self._open_position_count = count

    def validate(self, plan: OrderPlan) -> Optional[RejectionReason]:
        """
        Validate an OrderPlan against risk limits.

        Returns None if approved, RejectionReason if rejected.
        """
        # 1. Max open positions
        if self._open_position_count >= self._max_open_positions:
            return RejectionReason(
                code="MAX_POSITIONS",
                message=(
                    f"Max open positions reached: "
                    f"{self._open_position_count}/{self._max_open_positions}"
                ),
            )

        # 2. Risk percentage guard
        if plan.risk_pct > self._max_risk_pct:
            return RejectionReason(
                code="RISK_TOO_HIGH",
                message=(
                    f"Trade risk {plan.risk_pct:.2f}% exceeds max "
                    f"{self._max_risk_pct:.2f}%"
                ),
            )

        # 3. Budget availability
        # We need to reserve enough for the worst case: full position filled
        # at the worst entry price + stop loss gap
        notional = plan.max_loss_usdt
        if notional > self._budget.available:
            return RejectionReason(
                code="INSUFFICIENT_BUDGET",
                message=(
                    f"Need {notional:.2f} USDT risk budget, "
                    f"only {self._budget.available:.2f} available"
                ),
            )

        # 4. Size sanity
        if plan.total_size <= 0:
            return RejectionReason(
                code="ZERO_SIZE",
                message="Position size is zero or negative.",
            )

        # 5. Price direction sanity
        if plan.direction == Direction.LONG:
            if plan.stop_price >= plan.price_618:
                return RejectionReason(
                    code="PRICE_DIRECTION",
                    message="LONG: stop must be below entry",
                )
        else:
            if plan.stop_price <= plan.price_618:
                return RejectionReason(
                    code="PRICE_DIRECTION",
                    message="SHORT: stop must be above entry",
                )

        return None  # approved

    async def _on_orders_planned(self, plan: OrderPlan) -> None:
        """Handle ORDERS_PLANNED event — validate and approve or reject."""
        rejection = self.validate(plan)

        if rejection is not None:
            logger.warning(
                f"Plan REJECTED for {plan.pair} {plan.direction.value}: "
                f"[{rejection.code}] {rejection.message}"
            )
            return

        # Reserve budget
        trade_id = f"{plan.pair}_{plan.direction.value}_{id(plan)}"
        reserved = self._budget.reserve(trade_id, plan.max_loss_usdt)
        if not reserved:
            logger.warning(
                f"Budget reservation failed for {plan.pair} — skipping"
            )
            return

        # Attach trade_id to plan metadata for later release
        plan.mss_event.signal.metadata["trade_id"] = trade_id

        logger.info(
            f"Plan APPROVED: {plan.pair} {plan.direction.value} | "
            f"size={plan.total_size:.6f} risk={plan.max_loss_usdt:.2f} USDT "
            f"({plan.risk_pct:.2f}%)"
        )
        await self._bus.publish(EventType.ORDERS_APPROVED, plan)
