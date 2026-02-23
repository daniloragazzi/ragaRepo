"""
RoboRagazzi — Market Data Feed Manager

Orchestrates the full data pipeline:
  Exchange adapter  →  OHLCVStore  →  EventBus  →  (DB persistence)

Responsibilities:
  1. Load historical candles on startup (REST)
  2. Watch live candle updates via WebSocket
  3. Detect candle closes and emit CANDLE_CLOSED events
  4. Optionally persist candles to the database
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Callable, Coroutine, Optional

from robo.core.event_bus import EventBus
from robo.core.events import CandleClosedEvent, EventType
from robo.core.logger import get_logger
from robo.exchanges.base_adapter import ExchangeAdapter
from robo.market_data.ohlcv_store import CandleData, OHLCVStore

logger = get_logger(__name__)

# Type alias for the persistence callback
PersistFn = Callable[[str, str, list[CandleData]], Coroutine[Any, Any, None]]


class FeedManager:
    """
    Market data orchestrator.

    Usage:
        feed = FeedManager(adapter, store, bus, persist_fn=save_candles)
        await feed.start(["BTC/USDT:USDT"], ["5m", "1h"])
        ...
        await feed.stop()
    """

    def __init__(
        self,
        adapter: ExchangeAdapter,
        store: OHLCVStore,
        bus: EventBus,
        persist_fn: Optional[PersistFn] = None,
    ) -> None:
        self._adapter = adapter
        self._store = store
        self._bus = bus
        self._persist_fn = persist_fn

        self._tasks: list[asyncio.Task] = []
        self._running = False

    # ── Lifecycle ─────────────────────────────────────────────────

    async def start(
        self,
        pairs: list[str],
        timeframes: list[str],
        history_limit: int = 500,
    ) -> None:
        """
        Start the market data feed.

        1. Connects to the exchange
        2. Loads historical candles for each pair/tf
        3. Launches a WebSocket watcher task per pair/tf
        """
        self._running = True

        # Connect if not already connected
        if not self._adapter.is_connected:
            await self._adapter.connect()

        # Load historical data
        await self._load_history(pairs, timeframes, history_limit)

        # Start live watchers
        for pair in pairs:
            for tf in timeframes:
                task = asyncio.create_task(
                    self._watch(pair, tf),
                    name=f"feed_{pair}_{tf}",
                )
                self._tasks.append(task)

        total = len(pairs) * len(timeframes)
        logger.info(
            f"FeedManager started — {total} feeds "
            f"({len(pairs)} pairs × {len(timeframes)} timeframes)"
        )

    async def stop(self) -> None:
        """Cancel all watcher tasks and disconnect."""
        self._running = False
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        logger.info("FeedManager stopped.")

    # ── History ───────────────────────────────────────────────────

    async def _load_history(
        self,
        pairs: list[str],
        timeframes: list[str],
        limit: int,
    ) -> None:
        """Fetch and store historical candles from the exchange REST API."""
        for pair in pairs:
            for tf in timeframes:
                try:
                    raw = await self._adapter.fetch_ohlcv(pair, tf, limit=limit)

                    candles = [
                        CandleData(
                            timestamp=datetime.utcfromtimestamp(c[0] / 1000),
                            open=float(c[1]),
                            high=float(c[2]),
                            low=float(c[3]),
                            close=float(c[4]),
                            volume=float(c[5]),
                        )
                        for c in raw
                    ]

                    # Exclude last candle — it may still be forming
                    closed = candles[:-1] if candles else []
                    self._store.add_candles(pair, tf, closed)

                    # Persist to DB
                    await self._persist(pair, tf, closed)

                    logger.info(
                        f"Loaded {len(closed)} historical candles "
                        f"for {pair}/{tf}"
                    )
                except Exception as e:
                    logger.error(
                        f"Failed to load history for {pair}/{tf}: {e}",
                        exc_info=True,
                    )

    # ── Live watchers ─────────────────────────────────────────────

    async def _watch(self, pair: str, tf: str) -> None:
        """
        Watch live candle updates for a single pair/timeframe.

        Detects candle closes via OHLCVStore.update() and emits events.
        """
        logger.debug(f"Starting live watcher for {pair}/{tf}")

        try:
            async for raw_batch in self._adapter.watch_ohlcv(pair, tf):
                if not self._running:
                    break

                for raw in raw_batch:
                    candle = CandleData(
                        timestamp=datetime.utcfromtimestamp(raw[0] / 1000),
                        open=float(raw[1]),
                        high=float(raw[2]),
                        low=float(raw[3]),
                        close=float(raw[4]),
                        volume=float(raw[5]),
                    )
                    closed = self._store.update(pair, tf, candle)

                    if closed is not None:
                        await self._on_candle_closed(pair, tf, closed)

        except asyncio.CancelledError:
            logger.debug(f"Watcher cancelled for {pair}/{tf}")
        except Exception as e:
            logger.error(
                f"Watcher error for {pair}/{tf}: {e}",
                exc_info=True,
            )

    async def _on_candle_closed(
        self, pair: str, tf: str, candle: CandleData,
    ) -> None:
        """Emit CANDLE_CLOSED event and persist the closed candle."""
        event = CandleClosedEvent(
            pair=pair,
            timeframe=tf,
            timestamp=candle.timestamp,
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            volume=candle.volume,
        )
        await self._bus.publish(EventType.CANDLE_CLOSED, event)
        await self._persist(pair, tf, [candle])

        logger.debug(
            f"Candle closed: {pair}/{tf} @ {candle.timestamp} "
            f"C={candle.close:.2f}"
        )

    # ── Persistence ───────────────────────────────────────────────

    async def _persist(
        self, pair: str, tf: str, candles: list[CandleData],
    ) -> None:
        """Delegate persistence to the injected callback (if any)."""
        if self._persist_fn is None or not candles:
            return
        try:
            await self._persist_fn(pair, tf, candles)
        except Exception as e:
            logger.error(f"Failed to persist candles for {pair}/{tf}: {e}")
