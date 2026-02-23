"""
RoboRagazzi — Abstract Exchange Adapter

Defines the interface that all exchange adapters must implement.
Supports REST (historical data), WebSocket (live streaming),
and order management (create, cancel, fetch).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, AsyncGenerator, Optional


class ExchangeAdapter(ABC):
    """
    Abstract interface for exchange connectivity.

    Implementations provide:
      - REST: fetch historical OHLCV candles
      - WebSocket: stream live candle updates with auto-reconnection
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Exchange identifier (e.g. 'bybit')."""

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Whether the adapter has an active connection."""

    @abstractmethod
    async def connect(self) -> None:
        """Initialize the exchange connection and load markets."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Gracefully close all connections."""

    @abstractmethod
    async def fetch_ohlcv(
        self,
        pair: str,
        timeframe: str,
        since: Optional[datetime] = None,
        limit: int = 500,
    ) -> list[list]:
        """
        Fetch historical OHLCV candles via REST.

        Returns list of [timestamp_ms, open, high, low, close, volume].
        """

    @abstractmethod
    async def watch_ohlcv(
        self,
        pair: str,
        timeframe: str,
    ) -> AsyncGenerator[list[list], None]:
        """
        Stream live OHLCV updates via WebSocket.

        Yields batches of [timestamp_ms, open, high, low, close, volume].
        Implementations MUST handle reconnection internally.
        """
        yield []  # pragma: no cover — abstract

    # ── Order Management ──────────────────────────────────────────

    @abstractmethod
    async def create_limit_order(
        self,
        pair: str,
        side: str,
        amount: float,
        price: float,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """
        Place a limit order.

        Args:
            pair:   Trading pair (e.g. "BTC/USDT:USDT").
            side:   "buy" or "sell".
            amount: Order size in base asset.
            price:  Limit price.
            params: Exchange-specific extra parameters.

        Returns:
            Exchange order response dict with at least 'id' and 'status'.
        """

    @abstractmethod
    async def create_stop_order(
        self,
        pair: str,
        side: str,
        amount: float,
        stop_price: float,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """
        Place a stop-market order.

        Args:
            pair:       Trading pair.
            side:       "buy" or "sell".
            amount:     Order size in base asset.
            stop_price: Trigger price.
            params:     Exchange-specific extra parameters.

        Returns:
            Exchange order response dict.
        """

    @abstractmethod
    async def cancel_order(
        self,
        order_id: str,
        pair: str,
    ) -> dict[str, Any]:
        """Cancel an open order by its exchange ID."""

    @abstractmethod
    async def fetch_order(
        self,
        order_id: str,
        pair: str,
    ) -> dict[str, Any]:
        """Fetch current state of an order by its exchange ID."""

    @abstractmethod
    async def fetch_open_orders(
        self,
        pair: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Fetch all open orders, optionally filtered by pair."""

    @abstractmethod
    async def fetch_balance(self) -> dict[str, Any]:
        """
        Fetch account balance.

        Returns dict with at least {'USDT': {'free': float, 'total': float}}.
        """
