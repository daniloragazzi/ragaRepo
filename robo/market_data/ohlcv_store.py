"""
RoboRagazzi — In-Memory OHLCV Candle Store

Ring-buffer cache of closed candles per (pair, timeframe).
Detects candle closes from live WebSocket updates.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass(frozen=True)
class CandleData:
    """Immutable candle representation for in-memory cache."""
    timestamp: datetime
    open:      float
    high:      float
    low:       float
    close:     float
    volume:    float


class OHLCVStore:
    """
    In-memory ring buffer of OHLCV candles.

    Maintains two separate structures:
      - ``_closed``: confirmed closed candles (ring buffer, oldest evicted)
      - ``_forming``: current incomplete candle per (pair, tf)

    Candle close detection:
      When a live update arrives with a NEW timestamp, the previous
      forming candle is considered closed and moved to ``_closed``.

    Usage:
        store = OHLCVStore(max_candles=500)

        # Historical load (all closed)
        store.add_candles("BTC/USDT", "1h", candles)

        # Live WS updates
        closed = store.update("BTC/USDT", "5m", candle)
        if closed:
            # A new candle just closed — emit event
            ...

        # Read for indicators
        closes = store.get_closes("BTC/USDT", "1h", limit=14)
    """

    def __init__(self, max_candles: int = 500) -> None:
        self._max = max_candles
        self._closed: dict[tuple[str, str], deque[CandleData]] = {}
        self._forming: dict[tuple[str, str], CandleData] = {}

    # ── Bulk load (historical) ────────────────────────────────────

    def add_candles(self, pair: str, timeframe: str, candles: list[CandleData]) -> None:
        """
        Bulk add **closed** candles (e.g. from historical REST load).

        Candles must be in chronological order (oldest first).
        """
        key = (pair, timeframe)
        if key not in self._closed:
            self._closed[key] = deque(maxlen=self._max)
        self._closed[key].extend(candles)

    # ── Live update (WebSocket) ───────────────────────────────────

    def update(
        self, pair: str, timeframe: str, candle: CandleData,
    ) -> Optional[CandleData]:
        """
        Process a live candle update from WebSocket.

        Returns the **closed** candle if a new timestamp was detected
        (meaning the previous forming candle is now confirmed closed).
        Returns ``None`` if the candle is still forming.
        """
        key = (pair, timeframe)

        # De-duplicate: skip candles already closed in our buffer
        closed_buf = self._closed.get(key)
        if closed_buf and candle.timestamp <= closed_buf[-1].timestamp:
            return None

        forming = self._forming.get(key)

        if forming is None:
            # First live update for this pair/tf — just track it
            self._forming[key] = candle
            return None

        if candle.timestamp != forming.timestamp:
            # Timestamp changed → the forming candle just closed
            if key not in self._closed:
                self._closed[key] = deque(maxlen=self._max)
            self._closed[key].append(forming)
            self._forming[key] = candle
            return forming

        # Same timestamp — update the forming candle with latest values
        self._forming[key] = candle
        return None

    # ── Read access ───────────────────────────────────────────────

    def get_closed(
        self,
        pair: str,
        timeframe: str,
        limit: Optional[int] = None,
    ) -> list[CandleData]:
        """Return closed candles, oldest first. Excludes current forming candle."""
        key = (pair, timeframe)
        buf = self._closed.get(key)
        if not buf:
            return []
        candles = list(buf)
        if limit:
            candles = candles[-limit:]
        return candles

    def get_closes(
        self,
        pair: str,
        timeframe: str,
        limit: Optional[int] = None,
    ) -> list[float]:
        """Shortcut: close prices of closed candles (for indicator calc)."""
        return [c.close for c in self.get_closed(pair, timeframe, limit)]

    def get_highs(
        self,
        pair: str,
        timeframe: str,
        limit: Optional[int] = None,
    ) -> list[float]:
        """Shortcut: high prices of closed candles."""
        return [c.high for c in self.get_closed(pair, timeframe, limit)]

    def get_lows(
        self,
        pair: str,
        timeframe: str,
        limit: Optional[int] = None,
    ) -> list[float]:
        """Shortcut: low prices of closed candles."""
        return [c.low for c in self.get_closed(pair, timeframe, limit)]

    def get_forming(self, pair: str, timeframe: str) -> Optional[CandleData]:
        """Return the current forming (incomplete) candle, or None."""
        return self._forming.get((pair, timeframe))

    def latest_closed(self, pair: str, timeframe: str) -> Optional[CandleData]:
        """Return the most recent confirmed closed candle."""
        key = (pair, timeframe)
        buf = self._closed.get(key)
        return buf[-1] if buf else None

    def count(self, pair: str, timeframe: str) -> int:
        """Number of closed candles stored."""
        key = (pair, timeframe)
        buf = self._closed.get(key)
        return len(buf) if buf else 0

    def pairs_timeframes(self) -> list[tuple[str, str]]:
        """Return all tracked (pair, timeframe) combinations."""
        keys = set(self._closed.keys()) | set(self._forming.keys())
        return sorted(keys)
