"""
RoboRagazzi — Position Repository
"""
from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from robo.persistence.models import PositionRecord


class PositionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, position: PositionRecord) -> PositionRecord:
        self._session.add(position)
        await self._session.commit()
        await self._session.refresh(position)
        return position

    async def get_by_id(self, position_id: int) -> PositionRecord | None:
        result = await self._session.execute(
            select(PositionRecord).where(PositionRecord.id == position_id)
        )
        return result.scalar_one_or_none()

    async def get_active(self, pair: str | None = None) -> list[PositionRecord]:
        """Return all open/active positions, optionally filtered by pair."""
        q = select(PositionRecord).where(
            PositionRecord.status.in_(["pending", "active", "partial_closed"])
        )
        if pair:
            q = q.where(PositionRecord.pair == pair)
        result = await self._session.execute(q)
        return list(result.scalars().all())

    async def count_active(self) -> int:
        return len(await self.get_active())

    async def update(self, position_id: int, **kwargs) -> None:
        await self._session.execute(
            update(PositionRecord)
            .where(PositionRecord.id == position_id)
            .values(**kwargs)
        )
        await self._session.commit()

    async def get_closed(self, limit: int = 100) -> list[PositionRecord]:
        result = await self._session.execute(
            select(PositionRecord)
            .where(PositionRecord.status == "closed")
            .order_by(PositionRecord.closed_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())
