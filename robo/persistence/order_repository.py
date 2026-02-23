"""
RoboRagazzi — Order Repository
"""
from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from robo.persistence.models import OrderRecord


class OrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, order: OrderRecord) -> OrderRecord:
        self._session.add(order)
        await self._session.commit()
        await self._session.refresh(order)
        return order

    async def get_by_id(self, order_id: int) -> OrderRecord | None:
        result = await self._session.execute(
            select(OrderRecord).where(OrderRecord.id == order_id)
        )
        return result.scalar_one_or_none()

    async def get_by_exchange_id(self, exchange_order_id: str) -> OrderRecord | None:
        result = await self._session.execute(
            select(OrderRecord).where(OrderRecord.exchange_order_id == exchange_order_id)
        )
        return result.scalar_one_or_none()

    async def get_open_by_signal(self, signal_id: int) -> list[OrderRecord]:
        result = await self._session.execute(
            select(OrderRecord).where(
                OrderRecord.signal_id == signal_id,
                OrderRecord.status.in_(["pending", "open", "partial"]),
            )
        )
        return list(result.scalars().all())

    async def update_status(
        self,
        order_id: int,
        status: str,
        filled_size: float | None = None,
        exchange_order_id: str | None = None,
    ) -> None:
        values: dict = {"status": status}
        if filled_size is not None:
            values["filled_size"] = filled_size
        if exchange_order_id is not None:
            values["exchange_order_id"] = exchange_order_id
        await self._session.execute(
            update(OrderRecord).where(OrderRecord.id == order_id).values(**values)
        )
        await self._session.commit()
