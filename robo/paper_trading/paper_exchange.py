"""
RoboRagazzi — Paper Exchange Adapter

Implements the ExchangeAdapter interface entirely in-memory.
Simulates balance, order placement, cancellation, and fetching
without touching any real exchange API.

Used when bot.mode == "paper" — the rest of the system is unaware
that orders are simulated because the interface is identical.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, AsyncGenerator, Optional

from robo.core.logger import get_logger
from robo.exchanges.base_adapter import ExchangeAdapter

logger = get_logger(__name__)


class PaperExchange(ExchangeAdapter):
    """
    In-memory exchange simulator.

    Maintains virtual balances and an order book.
    Orders are NOT auto-filled here — that is the job of
    ``PaperFillSimulator``, which checks candle prices against
    pending orders each tick.
    """

    def __init__(
        self,
        initial_balance_usdt: float = 1000.0,
        maker_fee: float = 0.0002,
        taker_fee: float = 0.0006,
    ) -> None:
        self._balance: dict[str, dict[str, float]] = {
            "USDT": {"free": initial_balance_usdt, "total": initial_balance_usdt},
        }
        self._orders: dict[str, dict[str, Any]] = {}  # order_id → order dict
        self._connected = False
        self._maker_fee = maker_fee
        self._taker_fee = taker_fee
        self._initial_balance = initial_balance_usdt

    # ── ExchangeAdapter interface ─────────────────────────────────

    @property
    def name(self) -> str:
        return "paper"

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def connect(self) -> None:
        self._connected = True
        logger.info(
            f"PaperExchange connected | "
            f"balance={self._initial_balance:.2f} USDT"
        )

    async def disconnect(self) -> None:
        self._connected = False
        logger.info("PaperExchange disconnected.")

    async def fetch_ohlcv(
        self,
        pair: str,
        timeframe: str,
        since: Optional[datetime] = None,
        limit: int = 500,
    ) -> list[list]:
        """Paper exchange does not fetch real candles — returns empty."""
        return []

    async def watch_ohlcv(
        self,
        pair: str,
        timeframe: str,
    ) -> AsyncGenerator[list[list], None]:
        """Paper exchange does not stream — yields nothing."""
        return
        yield  # pragma: no cover — make it a generator

    # ── Order Management ──────────────────────────────────────────

    async def create_limit_order(
        self,
        pair: str,
        side: str,
        amount: float,
        price: float,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        order_id = self._gen_id()
        order = {
            "id": order_id,
            "pair": pair,
            "type": "limit",
            "side": side,
            "amount": amount,
            "price": price,
            "filled": 0.0,
            "remaining": amount,
            "status": "open",
            "fee": self._maker_fee,
            "timestamp": datetime.utcnow().isoformat(),
            "params": params or {},
        }
        self._orders[order_id] = order
        logger.info(
            f"[PAPER] Limit {side} {amount:.6f} {pair} @ {price:.4f} → {order_id}"
        )
        return order

    async def create_stop_order(
        self,
        pair: str,
        side: str,
        amount: float,
        stop_price: float,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        order_id = self._gen_id()
        order = {
            "id": order_id,
            "pair": pair,
            "type": "stop",
            "side": side,
            "amount": amount,
            "price": stop_price,
            "stopPrice": stop_price,
            "filled": 0.0,
            "remaining": amount,
            "status": "open",
            "fee": self._taker_fee,
            "timestamp": datetime.utcnow().isoformat(),
            "params": params or {},
        }
        self._orders[order_id] = order
        logger.info(
            f"[PAPER] Stop {side} {amount:.6f} {pair} @ {stop_price:.4f} → {order_id}"
        )
        return order

    async def cancel_order(
        self,
        order_id: str,
        pair: str,
    ) -> dict[str, Any]:
        order = self._orders.get(order_id)
        if order is None:
            raise ValueError(f"Unknown order: {order_id}")
        if order["status"] != "open":
            raise ValueError(f"Order {order_id} is {order['status']}, cannot cancel")
        order["status"] = "cancelled"
        logger.info(f"[PAPER] Cancelled order {order_id}")
        return order

    async def fetch_order(
        self,
        order_id: str,
        pair: str,
    ) -> dict[str, Any]:
        order = self._orders.get(order_id)
        if order is None:
            raise ValueError(f"Unknown order: {order_id}")
        return dict(order)

    async def fetch_open_orders(
        self,
        pair: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        result = []
        for o in self._orders.values():
            if o["status"] != "open":
                continue
            if pair and o["pair"] != pair:
                continue
            result.append(dict(o))
        return result

    async def fetch_balance(self) -> dict[str, Any]:
        return dict(self._balance)

    # ── Paper-specific API (used by PaperFillSimulator) ───────────

    def get_open_orders(self) -> list[dict[str, Any]]:
        """Sync access to open orders (for fill simulator)."""
        return [
            o for o in self._orders.values()
            if o["status"] == "open"
        ]

    def fill_order(self, order_id: str, fill_price: float) -> Optional[dict[str, Any]]:
        """
        Mark an order as filled at the given price.

        Returns the filled order dict, or None if not found/already filled.
        Updates balance accordingly.
        """
        order = self._orders.get(order_id)
        if order is None or order["status"] != "open":
            return None

        order["filled"] = order["amount"]
        order["remaining"] = 0.0
        order["status"] = "filled"
        order["price"] = fill_price  # actual fill price

        # Update USDT balance based on side
        fee_rate = order.get("fee", self._taker_fee)
        cost = fill_price * order["amount"]
        fee = cost * fee_rate

        if order["side"] == "buy":
            self._balance["USDT"]["free"] -= (cost + fee)
            self._balance["USDT"]["total"] -= (cost + fee)
        else:
            self._balance["USDT"]["free"] += (cost - fee)
            self._balance["USDT"]["total"] += (cost - fee)

        logger.debug(
            f"[PAPER] Filled {order_id}: {order['side']} "
            f"{order['amount']:.6f} @ {fill_price:.4f} | fee={fee:.4f}"
        )
        return order

    def reset_balance(self, amount: float) -> None:
        """Reset balance to a specific amount."""
        self._balance["USDT"] = {"free": amount, "total": amount}

    # ── Helpers ───────────────────────────────────────────────────

    @staticmethod
    def _gen_id() -> str:
        return f"paper_{uuid.uuid4().hex[:12]}"
