"""
RoboRagazzi — Trade Persistence Service

Persists paper trading results to the database and computes
trading metrics (win rate, profit factor, drawdown, equity curve).

Subscribes to POSITION_CLOSED events and saves trade records.
Provides query methods used by the dashboard API.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, List, Optional

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from robo.core.event_bus import EventBus
from robo.core.events import EventType
from robo.core.logger import get_logger
from robo.execution.position_tracker import Position
from robo.persistence.database import get_session
from robo.persistence.models import PositionRecord

logger = get_logger(__name__)


class TradePersistence:
    """
    Saves completed trades to the database and provides metrics.
    """

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus

    def start(self) -> None:
        """Subscribe to position lifecycle events."""
        self._bus.subscribe(EventType.POSITION_CLOSED, self._on_position_closed)
        self._bus.subscribe(EventType.POSITION_OPENED, self._on_position_opened)
        logger.info("TradePersistence started.")

    async def _on_position_opened(self, pos: Position) -> None:
        """Save a new position record when opened."""
        session = get_session()
        try:
            record = PositionRecord(
                pair=pos.pair,
                direction=pos.direction.value,
                strategy_name=pos.strategy_name,
                total_size=pos.planned_size,
                filled_size=pos.filled_size,
                avg_entry_price=pos.avg_entry_price,
                stop_price=pos.stop_price,
                partial_target=pos.partial_target,
                final_target=pos.final_target,
                planned_risk_usdt=pos.planned_risk_usdt,
                status="active",
                is_paper=True,
                opened_at=pos.opened_at or datetime.utcnow(),
            )
            session.add(record)
            await session.commit()
            # Store DB id for later update
            pos.metadata_db_id = record.id  # type: ignore[attr-defined]
            logger.debug(f"Position saved to DB: {pos.position_id} → id={record.id}")
        except Exception as e:
            await session.rollback()
            logger.error(f"Failed to persist position open: {e}", exc_info=True)
        finally:
            await session.close()

    async def _on_position_closed(self, pos: Position) -> None:
        """Update position record with close data."""
        session = get_session()
        try:
            # Try to find existing record by pair + opened_at
            stmt = select(PositionRecord).where(
                PositionRecord.pair == pos.pair,
                PositionRecord.status != "closed",
            ).order_by(PositionRecord.created_at.desc()).limit(1)

            result = await session.execute(stmt)
            record = result.scalar_one_or_none()

            if record:
                record.filled_size = pos.filled_size
                record.avg_entry_price = pos.avg_entry_price
                record.realized_pnl = pos.realized_pnl
                record.partial_hit = pos.partial_hit
                record.stop_at_breakeven = pos.stop_at_breakeven
                record.status = "closed"
                record.closed_at = pos.closed_at or datetime.utcnow()
                record.close_reason = pos.close_reason
                await session.commit()
                logger.info(
                    f"Trade persisted: {pos.position_id} | "
                    f"pnl={pos.realized_pnl:+.2f} USDT | reason={pos.close_reason}"
                )
            else:
                # Create a new complete record if we missed the open event
                record = PositionRecord(
                    pair=pos.pair,
                    direction=pos.direction.value,
                    strategy_name=pos.strategy_name,
                    total_size=pos.planned_size,
                    filled_size=pos.filled_size,
                    avg_entry_price=pos.avg_entry_price,
                    stop_price=pos.stop_price,
                    partial_target=pos.partial_target,
                    final_target=pos.final_target,
                    planned_risk_usdt=pos.planned_risk_usdt,
                    realized_pnl=pos.realized_pnl,
                    partial_hit=pos.partial_hit,
                    stop_at_breakeven=pos.stop_at_breakeven,
                    status="closed",
                    is_paper=True,
                    opened_at=pos.opened_at,
                    closed_at=pos.closed_at or datetime.utcnow(),
                    close_reason=pos.close_reason,
                )
                session.add(record)
                await session.commit()
        except Exception as e:
            await session.rollback()
            logger.error(f"Failed to persist trade close: {e}", exc_info=True)
        finally:
            await session.close()

    # ── Query Methods (used by Dashboard API) ─────────────────────

    @staticmethod
    async def get_closed_trades(
        limit: int = 50,
        pair: Optional[str] = None,
    ) -> List[dict[str, Any]]:
        """Fetch closed trades from DB as dicts."""
        session = get_session()
        try:
            stmt = select(PositionRecord).where(
                PositionRecord.status == "closed"
            )
            if pair:
                stmt = stmt.where(PositionRecord.pair == pair)
            stmt = stmt.order_by(PositionRecord.closed_at.desc()).limit(limit)

            result = await session.execute(stmt)
            records = result.scalars().all()

            return [
                {
                    "id": r.id,
                    "pair": r.pair,
                    "direction": r.direction,
                    "strategy": r.strategy_name,
                    "entry_price": r.avg_entry_price,
                    "stop_price": r.stop_price,
                    "partial_target": r.partial_target,
                    "final_target": r.final_target,
                    "size": r.filled_size,
                    "pnl": r.realized_pnl or 0.0,
                    "partial_hit": r.partial_hit,
                    "close_reason": r.close_reason,
                    "opened_at": r.opened_at.isoformat() if r.opened_at else None,
                    "closed_at": r.closed_at.isoformat() if r.closed_at else None,
                    "is_paper": r.is_paper,
                }
                for r in records
            ]
        finally:
            await session.close()

    @staticmethod
    async def get_metrics(pair: Optional[str] = None) -> dict[str, Any]:
        """
        Calculate trading metrics from closed trades.

        Returns:
            {
                "total_trades": int,
                "wins": int,
                "losses": int,
                "win_rate": float,
                "total_pnl": float,
                "avg_pnl": float,
                "profit_factor": float,
                "max_drawdown": float,
                "best_trade": float,
                "worst_trade": float,
            }
        """
        session = get_session()
        try:
            stmt = select(PositionRecord).where(
                PositionRecord.status == "closed"
            )
            if pair:
                stmt = stmt.where(PositionRecord.pair == pair)
            stmt = stmt.order_by(PositionRecord.closed_at.asc())

            result = await session.execute(stmt)
            records = result.scalars().all()

            if not records:
                return {
                    "total_trades": 0,
                    "wins": 0,
                    "losses": 0,
                    "win_rate": 0.0,
                    "total_pnl": 0.0,
                    "avg_pnl": 0.0,
                    "profit_factor": 0.0,
                    "max_drawdown": 0.0,
                    "best_trade": 0.0,
                    "worst_trade": 0.0,
                }

            pnls = [r.realized_pnl or 0.0 for r in records]
            wins = [p for p in pnls if p > 0]
            losses = [p for p in pnls if p <= 0]

            total_pnl = sum(pnls)
            gross_profit = sum(wins) if wins else 0.0
            gross_loss = abs(sum(losses)) if losses else 0.0
            profit_factor = (
                gross_profit / gross_loss if gross_loss > 0 else float("inf")
            )

            # Max drawdown from equity curve
            equity = 0.0
            peak = 0.0
            max_dd = 0.0
            for p in pnls:
                equity += p
                if equity > peak:
                    peak = equity
                dd = peak - equity
                if dd > max_dd:
                    max_dd = dd

            return {
                "total_trades": len(pnls),
                "wins": len(wins),
                "losses": len(losses),
                "win_rate": len(wins) / len(pnls) * 100 if pnls else 0.0,
                "total_pnl": round(total_pnl, 2),
                "avg_pnl": round(total_pnl / len(pnls), 2) if pnls else 0.0,
                "profit_factor": round(profit_factor, 2),
                "max_drawdown": round(max_dd, 2),
                "best_trade": round(max(pnls), 2) if pnls else 0.0,
                "worst_trade": round(min(pnls), 2) if pnls else 0.0,
            }
        finally:
            await session.close()

    @staticmethod
    async def get_equity_curve(pair: Optional[str] = None) -> List[dict[str, Any]]:
        """
        Build equity curve from closed trades.

        Returns list of {trade_number, pnl, cumulative_pnl, timestamp}.
        """
        session = get_session()
        try:
            stmt = select(PositionRecord).where(
                PositionRecord.status == "closed"
            )
            if pair:
                stmt = stmt.where(PositionRecord.pair == pair)
            stmt = stmt.order_by(PositionRecord.closed_at.asc())

            result = await session.execute(stmt)
            records = result.scalars().all()

            curve = []
            cumulative = 0.0
            for i, r in enumerate(records, 1):
                pnl = r.realized_pnl or 0.0
                cumulative += pnl
                curve.append({
                    "trade_number": i,
                    "pnl": round(pnl, 2),
                    "cumulative_pnl": round(cumulative, 2),
                    "timestamp": r.closed_at.isoformat() if r.closed_at else None,
                    "pair": r.pair,
                })
            return curve
        finally:
            await session.close()
