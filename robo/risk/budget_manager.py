"""
RoboRagazzi — Budget Manager

Tracks capital allocation across open positions and pending orders.
Ensures we never commit more capital than available.

State:
    total_budget      = configured starting capital (USDT)
    allocated         = capital reserved by open positions / pending orders
    available         = total_budget - allocated
"""
from __future__ import annotations

from robo.core.logger import get_logger

logger = get_logger(__name__)


class BudgetManager:
    """
    Thread-safe (single-event-loop) budget tracker.

    Usage:
        bm = BudgetManager(budget=1000.0)
        bm.reserve("trade_1", 10.0)   # locks 10 USDT for a trade
        bm.release("trade_1")         # frees the reservation
    """

    def __init__(self, budget: float) -> None:
        if budget <= 0:
            raise ValueError(f"Budget must be > 0, got {budget}")
        self._total_budget = budget
        self._reservations: dict[str, float] = {}

    # ── Properties ────────────────────────────────────────────────

    @property
    def total_budget(self) -> float:
        return self._total_budget

    @property
    def allocated(self) -> float:
        return sum(self._reservations.values())

    @property
    def available(self) -> float:
        return self._total_budget - self.allocated

    @property
    def reservation_count(self) -> int:
        return len(self._reservations)

    # ── Operations ────────────────────────────────────────────────

    def reserve(self, trade_id: str, amount: float) -> bool:
        """
        Reserve ``amount`` USDT for a trade.

        Returns True if reserved, False if insufficient funds.
        Raises ValueError if trade_id is already reserved.
        """
        if trade_id in self._reservations:
            raise ValueError(f"Trade '{trade_id}' already has a reservation.")
        if amount <= 0:
            raise ValueError(f"Reservation amount must be > 0, got {amount}")
        if amount > self.available:
            logger.warning(
                f"Insufficient budget for '{trade_id}': "
                f"need {amount:.2f}, available {self.available:.2f}"
            )
            return False

        self._reservations[trade_id] = amount
        logger.info(
            f"Budget reserved: {trade_id} = {amount:.2f} USDT | "
            f"available={self.available:.2f}"
        )
        return True

    def release(self, trade_id: str) -> float:
        """
        Release a reservation.

        Returns the amount freed.
        Raises KeyError if trade_id not found.
        """
        amount = self._reservations.pop(trade_id)
        logger.info(
            f"Budget released: {trade_id} = {amount:.2f} USDT | "
            f"available={self.available:.2f}"
        )
        return amount

    def adjust(self, trade_id: str, new_amount: float) -> None:
        """
        Adjust an existing reservation (e.g. after partial fill).

        Raises KeyError if trade_id not found.
        """
        if trade_id not in self._reservations:
            raise KeyError(f"No reservation for '{trade_id}'")
        if new_amount <= 0:
            self.release(trade_id)
            return
        old = self._reservations[trade_id]
        self._reservations[trade_id] = new_amount
        logger.debug(
            f"Budget adjusted: {trade_id}: {old:.2f} → {new_amount:.2f} USDT"
        )

    def has_reservation(self, trade_id: str) -> bool:
        return trade_id in self._reservations

    def get_reservation(self, trade_id: str) -> float:
        return self._reservations.get(trade_id, 0.0)
