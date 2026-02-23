"""
RoboRagazzi — OHLCV Repository
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from robo.persistence.models import OHLCVCandle


class OHLCVRepository:
    """Persist and query OHLCV candles."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert_candles(self, candles: list[dict]) -> int:
        """
        Insert candles, ignoring duplicates (pair+timeframe+timestamp).
        Returns number of rows inserted.
        """
        if not candles:
            return 0
        stmt = (
            sqlite_insert(OHLCVCandle)
            .values(candles)
            .on_conflict_do_update(
                index_elements=["pair", "timeframe", "timestamp"],
                set_={
                    "open":   sqlite_insert(OHLCVCandle).excluded.open,
                    "high":   sqlite_insert(OHLCVCandle).excluded.high,
                    "low":    sqlite_insert(OHLCVCandle).excluded.low,
                    "close":  sqlite_insert(OHLCVCandle).excluded.close,
                    "volume": sqlite_insert(OHLCVCandle).excluded.volume,
                },
            )
        )
        result = await self._session.execute(stmt)
        await self._session.commit()
        return result.rowcount

    async def get_candles(
        self,
        pair: str,
        timeframe: str,
        limit: int = 500,
        since: datetime | None = None,
    ) -> list[OHLCVCandle]:
        """Fetch most recent `limit` candles, optionally starting from `since`."""
        q = (
            select(OHLCVCandle)
            .where(OHLCVCandle.pair == pair, OHLCVCandle.timeframe == timeframe)
        )
        if since:
            q = q.where(OHLCVCandle.timestamp >= since)
        q = q.order_by(OHLCVCandle.timestamp.desc()).limit(limit)
        result = await self._session.execute(q)
        rows = result.scalars().all()
        # Return chronological order (oldest first)
        return list(reversed(rows))

    async def latest_timestamp(self, pair: str, timeframe: str) -> datetime | None:
        """Return the timestamp of the most recent stored candle."""
        q = (
            select(OHLCVCandle.timestamp)
            .where(OHLCVCandle.pair == pair, OHLCVCandle.timeframe == timeframe)
            .order_by(OHLCVCandle.timestamp.desc())
            .limit(1)
        )
        result = await self._session.execute(q)
        return result.scalar_one_or_none()

    async def delete_before(self, pair: str, timeframe: str, before: datetime) -> int:
        """Prune old candles to keep the database lean."""
        stmt = delete(OHLCVCandle).where(
            OHLCVCandle.pair == pair,
            OHLCVCandle.timeframe == timeframe,
            OHLCVCandle.timestamp < before,
        )
        result = await self._session.execute(stmt)
        await self._session.commit()
        return result.rowcount
