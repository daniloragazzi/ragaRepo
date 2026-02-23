"""
RoboRagazzi — Candle Aggregator & Timeframe Utilities

Provides:
  - Timeframe conversion (string ↔ minutes ↔ timedelta)
  - Timestamp alignment to timeframe boundaries
  - Lower-TF → higher-TF candle aggregation (for backtesting / gap-fill)
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from robo.market_data.ohlcv_store import CandleData


# ── Timeframe mappings ────────────────────────────────────────────

TF_MINUTES: dict[str, int] = {
    "1m": 1,    "3m": 3,     "5m": 5,     "15m": 15,   "30m": 30,
    "1h": 60,   "2h": 120,   "4h": 240,   "6h": 360,   "8h": 480,
    "12h": 720, "1d": 1440,  "1w": 10080,
}


def tf_to_minutes(timeframe: str) -> int:
    """Convert timeframe string to minutes.  Raises ValueError for unknowns."""
    if timeframe not in TF_MINUTES:
        raise ValueError(f"Unknown timeframe: {timeframe}")
    return TF_MINUTES[timeframe]


def tf_to_timedelta(timeframe: str) -> timedelta:
    """Convert timeframe string to timedelta."""
    return timedelta(minutes=tf_to_minutes(timeframe))


def align_timestamp(dt: datetime, timeframe: str) -> datetime:
    """
    Align a datetime to the **start** of its timeframe bucket.

    Examples:
        align_timestamp(14:23, "1h")  → 14:00
        align_timestamp(14:23, "4h")  → 12:00
        align_timestamp(14:23, "15m") → 14:15
    """
    minutes = tf_to_minutes(timeframe)

    if minutes < 1440:  # sub-daily
        total = dt.hour * 60 + dt.minute
        aligned = total - (total % minutes)
        return dt.replace(
            hour=aligned // 60,
            minute=aligned % 60,
            second=0,
            microsecond=0,
        )

    if minutes == 1440:  # 1d
        return dt.replace(hour=0, minute=0, second=0, microsecond=0)

    # 1w — align to Monday 00:00 UTC
    days_back = dt.weekday()  # Monday=0
    monday = dt - timedelta(days=days_back)
    return monday.replace(hour=0, minute=0, second=0, microsecond=0)


# ── Aggregation ───────────────────────────────────────────────────

def aggregate_candles(
    candles: list[CandleData],
    target_tf: str,
) -> list[CandleData]:
    """
    Aggregate lower-TF candles into higher-TF candles.

    Args:
        candles: Chronological list of lower-TF **closed** candles (same pair).
        target_tf: Target timeframe (e.g. "1h", "4h").

    Returns:
        List of aggregated candles, chronological order.
        Incomplete final bucket is **included** (may still be forming).
    """
    if not candles:
        return []

    # Group candles by target-TF bucket
    buckets: dict[datetime, list[CandleData]] = {}
    for c in candles:
        bucket_ts = align_timestamp(c.timestamp, target_tf)
        buckets.setdefault(bucket_ts, []).append(c)

    result: list[CandleData] = []
    for ts in sorted(buckets):
        group = buckets[ts]
        result.append(
            CandleData(
                timestamp=ts,
                open=group[0].open,
                high=max(c.high for c in group),
                low=min(c.low for c in group),
                close=group[-1].close,
                volume=sum(c.volume for c in group),
            )
        )

    return result
