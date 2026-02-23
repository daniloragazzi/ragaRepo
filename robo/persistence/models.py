"""
RoboRagazzi — SQLAlchemy Models (SQLite via aiosqlite)
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


# ── OHLCV ─────────────────────────────────────────────────────────

class OHLCVCandle(Base):
    __tablename__ = "ohlcv_candles"
    __table_args__ = (
        UniqueConstraint("pair", "timeframe", "timestamp", name="uq_candle"),
    )

    id:        Mapped[int]      = mapped_column(Integer, primary_key=True, autoincrement=True)
    pair:      Mapped[str]      = mapped_column(String(20), nullable=False, index=True)
    timeframe: Mapped[str]      = mapped_column(String(5),  nullable=False, index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime,   nullable=False, index=True)
    open:      Mapped[float]    = mapped_column(Float,  nullable=False)
    high:      Mapped[float]    = mapped_column(Float,  nullable=False)
    low:       Mapped[float]    = mapped_column(Float,  nullable=False)
    close:     Mapped[float]    = mapped_column(Float,  nullable=False)
    volume:    Mapped[float]    = mapped_column(Float,  nullable=False)


# ── Signals ───────────────────────────────────────────────────────

class SignalRecord(Base):
    __tablename__ = "signals"

    id:                 Mapped[int]         = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_name:      Mapped[str]         = mapped_column(String(50), nullable=False)
    pair:               Mapped[str]         = mapped_column(String(20), nullable=False, index=True)
    direction:          Mapped[str]         = mapped_column(String(5),  nullable=False)   # long | short
    timeframe:          Mapped[str]         = mapped_column(String(5),  nullable=False)
    signal_price:       Mapped[float]       = mapped_column(Float, nullable=False)
    invalidation_price: Mapped[float]       = mapped_column(Float, nullable=False)
    stage:              Mapped[int]         = mapped_column(Integer, default=1)
    total_stages:       Mapped[int]         = mapped_column(Integer, default=1)
    rsi_value:          Mapped[Optional[float]]  = mapped_column(Float, nullable=True)
    status:             Mapped[str]         = mapped_column(String(20), default="active")  # active | mss_confirmed | cancelled | expired
    created_at:         Mapped[datetime]    = mapped_column(DateTime, default=datetime.utcnow)
    updated_at:         Mapped[datetime]    = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    metadata_json:      Mapped[Optional[str]]    = mapped_column(Text, nullable=True)


# ── Orders ────────────────────────────────────────────────────────

class OrderRecord(Base):
    __tablename__ = "orders"

    id:                 Mapped[int]         = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange_order_id:  Mapped[Optional[str]]    = mapped_column(String(100), nullable=True, index=True)
    signal_id:          Mapped[Optional[int]]    = mapped_column(Integer, nullable=True, index=True)
    pair:               Mapped[str]         = mapped_column(String(20), nullable=False, index=True)
    direction:          Mapped[str]         = mapped_column(String(5),  nullable=False)
    order_type:         Mapped[str]         = mapped_column(String(20), nullable=False)  # limit | stop_limit | stop_market
    role:               Mapped[str]         = mapped_column(String(20), nullable=False)  # entry_50 | entry_618 | entry_705 | stop | partial_tp | final_tp
    price:              Mapped[float]       = mapped_column(Float, nullable=False)
    size:               Mapped[float]       = mapped_column(Float, nullable=False)
    filled_size:        Mapped[float]       = mapped_column(Float, default=0.0)
    status:             Mapped[str]         = mapped_column(String(20), default="pending")  # pending | open | filled | partial | cancelled
    is_paper:           Mapped[bool]        = mapped_column(Boolean, default=True)
    created_at:         Mapped[datetime]    = mapped_column(DateTime, default=datetime.utcnow)
    updated_at:         Mapped[datetime]    = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


# ── Positions ─────────────────────────────────────────────────────

class PositionRecord(Base):
    __tablename__ = "positions"

    id:                 Mapped[int]         = mapped_column(Integer, primary_key=True, autoincrement=True)
    signal_id:          Mapped[Optional[int]]    = mapped_column(Integer, nullable=True, index=True)
    pair:               Mapped[str]         = mapped_column(String(20), nullable=False, index=True)
    direction:          Mapped[str]         = mapped_column(String(5),  nullable=False)
    strategy_name:      Mapped[str]         = mapped_column(String(50), nullable=False)

    # Size tracking
    total_size:         Mapped[float]       = mapped_column(Float, default=0.0)
    filled_size:        Mapped[float]       = mapped_column(Float, default=0.0)

    # Price levels
    avg_entry_price:    Mapped[Optional[float]]  = mapped_column(Float, nullable=True)
    stop_price:         Mapped[Optional[float]]  = mapped_column(Float, nullable=True)
    partial_target:     Mapped[Optional[float]]  = mapped_column(Float, nullable=True)
    final_target:       Mapped[Optional[float]]  = mapped_column(Float, nullable=True)

    # Risk
    planned_risk_usdt:  Mapped[Optional[float]]  = mapped_column(Float, nullable=True)
    realized_pnl:       Mapped[Optional[float]]  = mapped_column(Float, nullable=True)

    # Flags
    partial_hit:        Mapped[bool]        = mapped_column(Boolean, default=False)
    stop_at_breakeven:  Mapped[bool]        = mapped_column(Boolean, default=False)
    is_paper:           Mapped[bool]        = mapped_column(Boolean, default=True)

    status:             Mapped[str]         = mapped_column(String(20), default="pending")  # pending | active | partial_closed | closed
    opened_at:          Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    closed_at:          Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    close_reason:       Mapped[Optional[str]]    = mapped_column(String(30), nullable=True)  # stop | partial_tp | final_tp | manual
    created_at:         Mapped[datetime]    = mapped_column(DateTime, default=datetime.utcnow)
    updated_at:         Mapped[datetime]    = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
