"""
RoboRagazzi — Bybit Exchange Adapter (CCXT Pro)

Connects to Bybit via CCXT Pro for:
  - REST: historical OHLCV fetch
  - WebSocket: real-time candle streaming with auto-reconnection
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, AsyncGenerator, Optional

import ccxt.pro as ccxtpro

from robo.core.logger import get_logger
from robo.exchanges.base_adapter import ExchangeAdapter

logger = get_logger(__name__)


class BybitAdapter(ExchangeAdapter):
    """
    Bybit exchange adapter using CCXT Pro.

    Usage:
        adapter = BybitAdapter(market_type="linear")
        await adapter.connect()

        # Historical data
        candles = await adapter.fetch_ohlcv("BTC/USDT:USDT", "1h", limit=500)

        # Live streaming
        async for batch in adapter.watch_ohlcv("BTC/USDT:USDT", "5m"):
            process(batch)

        await adapter.disconnect()
    """

    def __init__(
        self,
        api_key: str = "",
        api_secret: str = "",
        market_type: str = "linear",
        sandbox: bool = False,
    ) -> None:
        opts: dict[str, Any] = {
            "enableRateLimit": True,
            "options": {
                "defaultType": market_type,
            },
        }
        if api_key:
            opts["apiKey"] = api_key
            opts["secret"] = api_secret
        if sandbox:
            opts["sandbox"] = True

        self._exchange: ccxtpro.bybit = ccxtpro.bybit(opts)
        self._connected = False

        # Reconnection parameters
        self._reconnect_delay = 1.0       # seconds (initial)
        self._max_reconnect_delay = 60.0   # seconds (ceiling)

    # ── Properties ────────────────────────────────────────────────

    @property
    def name(self) -> str:
        return "bybit"

    @property
    def is_connected(self) -> bool:
        return self._connected

    # ── Connection ────────────────────────────────────────────────

    async def connect(self) -> None:
        """Load markets from Bybit REST API."""
        logger.info("Connecting to Bybit...")
        await self._exchange.load_markets()
        self._connected = True
        logger.info(
            f"Bybit connected — {len(self._exchange.markets)} markets loaded."
        )

    async def disconnect(self) -> None:
        """Close all CCXT Pro WebSocket connections."""
        logger.info("Disconnecting from Bybit...")
        try:
            await self._exchange.close()
        except Exception as e:
            logger.warning(f"Error closing Bybit connection: {e}")
        finally:
            self._connected = False
            logger.info("Bybit disconnected.")

    # ── REST ──────────────────────────────────────────────────────

    async def fetch_ohlcv(
        self,
        pair: str,
        timeframe: str,
        since: Optional[datetime] = None,
        limit: int = 500,
    ) -> list[list]:
        """
        Fetch historical candles from Bybit REST API.

        Returns list of [timestamp_ms, open, high, low, close, volume].
        """
        since_ms = int(since.timestamp() * 1000) if since else None
        candles = await self._exchange.fetch_ohlcv(
            pair, timeframe, since=since_ms, limit=limit,
        )
        logger.debug(f"Fetched {len(candles)} candles for {pair}/{timeframe}")
        return candles

    # ── WebSocket ─────────────────────────────────────────────────

    async def watch_ohlcv(
        self,
        pair: str,
        timeframe: str,
    ) -> AsyncGenerator[list[list], None]:
        """
        Stream live OHLCV candle updates from Bybit WebSocket.

        Each yield contains the candle batch returned by the exchange.
        Reconnects automatically with exponential backoff on failure.
        """
        delay = self._reconnect_delay

        while True:
            try:
                candles = await self._exchange.watch_ohlcv(pair, timeframe)
                delay = self._reconnect_delay  # reset on success
                yield candles

            except (ccxtpro.NetworkError, ccxtpro.ExchangeNotAvailable) as e:
                logger.warning(
                    f"WS connection lost for {pair}/{timeframe}: {e}. "
                    f"Reconnecting in {delay:.1f}s..."
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, self._max_reconnect_delay)

            except ccxtpro.ExchangeError as e:
                logger.error(
                    f"Exchange error for {pair}/{timeframe}: {e}. "
                    f"Reconnecting in {delay:.1f}s..."
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, self._max_reconnect_delay)

            except asyncio.CancelledError:
                logger.debug(f"WS watcher cancelled for {pair}/{timeframe}")
                return

            except Exception as e:
                logger.error(
                    f"Unexpected error watching {pair}/{timeframe}: {e}",
                    exc_info=True,
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, self._max_reconnect_delay)

    # ── Order Management ──────────────────────────────────────────

    async def create_limit_order(
        self,
        pair: str,
        side: str,
        amount: float,
        price: float,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Place a limit order via Bybit REST API."""
        result = await self._exchange.create_limit_order(
            pair, side, amount, price, params=params or {},
        )
        logger.info(
            f"Limit order created: {side} {amount} {pair} @ {price} "
            f"→ id={result.get('id')}"
        )
        return result

    async def create_stop_order(
        self,
        pair: str,
        side: str,
        amount: float,
        stop_price: float,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Place a stop-market order via Bybit REST API."""
        p = {"stopPrice": stop_price, **(params or {})}
        result = await self._exchange.create_order(
            pair, "market", side, amount, params=p,
        )
        logger.info(
            f"Stop order created: {side} {amount} {pair} "
            f"trigger={stop_price} → id={result.get('id')}"
        )
        return result

    async def cancel_order(
        self,
        order_id: str,
        pair: str,
    ) -> dict[str, Any]:
        """Cancel an order by its exchange ID."""
        result = await self._exchange.cancel_order(order_id, pair)
        logger.info(f"Order cancelled: {order_id} on {pair}")
        return result

    async def fetch_order(
        self,
        order_id: str,
        pair: str,
    ) -> dict[str, Any]:
        """Fetch order state from Bybit."""
        return await self._exchange.fetch_order(order_id, pair)

    async def fetch_open_orders(
        self,
        pair: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Fetch all open orders."""
        return await self._exchange.fetch_open_orders(pair)

    async def fetch_balance(self) -> dict[str, Any]:
        """Fetch account balance."""
        return await self._exchange.fetch_balance()
