"""
RoboRagazzi — Database Engine & Session Factory
"""
from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from robo.persistence.models import Base

_engine = None
_session_factory = None


def _get_db_url() -> str:
    url = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./data/robo.db")
    # Ensure data directory exists for SQLite
    if url.startswith("sqlite"):
        db_path = url.split("///")[-1]
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    return url


async def init_db() -> None:
    """Create tables if they don't exist. Call once at startup."""
    global _engine, _session_factory
    url = _get_db_url()
    _engine = create_async_engine(url, echo=False)
    _session_factory = async_sessionmaker(_engine, expire_on_commit=False)

    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def get_session() -> AsyncSession:
    """Return a new async session. Use as async context manager."""
    if _session_factory is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    return _session_factory()


async def close_db() -> None:
    """Dispose the engine gracefully on shutdown."""
    global _engine
    if _engine:
        await _engine.dispose()
        _engine = None
