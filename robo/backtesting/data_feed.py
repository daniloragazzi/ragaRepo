"""
RoboRagazzi — Backtest Data Feed

Loads historical OHLCV candles from the exchange REST API for
backtesting. Handles pagination for large date ranges and
multi-timeframe loading with warmup periods.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Tuple

from robo.core.logger import get_logger
from robo.exchanges.base_adapter import ExchangeAdapter
from robo.market_data.candle_aggregator import tf_to_minutes
from robo.market_data.ohlcv_store import CandleData

logger = get_logger(__name__)


class BacktestDataFeed:
    """
    Fetches historical candles from the exchange REST API.

    Paginates automatically for large date ranges.
    Supports multi-timeframe loading with configurable warmup.
    """

    def __init__(self, adapter: ExchangeAdapter) -> None:
        self._adapter = adapter

    async def load_candles(
        self,
        pair: str,
        timeframe: str,
        start: datetime,
        end: datetime,
        batch_size: int = 1000,
    ) -> List[CandleData]:
        """
        Load all closed candles for a pair/timeframe in a date range.

        Paginates automatically if the range exceeds batch_size.
        Returns candles in chronological order.
        """
        all_candles: List[CandleData] = []
        current = start
        tf_delta = timedelta(minutes=tf_to_minutes(timeframe))

        while current < end:
            raw = await self._adapter.fetch_ohlcv(
                pair=pair,
                timeframe=timeframe,
                since=current,
                limit=batch_size,
            )

            if not raw:
                break

            batch = [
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

            # Filter to date range
            batch = [c for c in batch if start <= c.timestamp < end]

            if not batch:
                break

            all_candles.extend(batch)

            # Move to next page
            last_ts = batch[-1].timestamp
            current = last_ts + tf_delta

            # If we got fewer than requested, we're done
            if len(raw) < batch_size:
                break

        # Deduplicate by timestamp
        seen: set[datetime] = set()
        unique: List[CandleData] = []
        for c in all_candles:
            if c.timestamp not in seen:
                seen.add(c.timestamp)
                unique.append(c)

        logger.info(
            f"Loaded {len(unique)} {timeframe} candles for {pair} "
            f"({start.date()} → {end.date()})"
        )
        return unique

    async def load_multi_tf(
        self,
        pair: str,
        timeframes: List[str],
        start: datetime,
        end: datetime,
        warmup_candles: int = 200,
    ) -> dict[str, List[CandleData]]:
        """
        Load candles for multiple timeframes with a warmup period.

        The warmup period adds extra candles BEFORE the start date
        so indicators (RSI, swing detection) have enough history.

        Returns:
            {timeframe: [CandleData, ...]} including warmup + replay candles.
        """
        result: dict[str, List[CandleData]] = {}

        for tf in timeframes:
            tf_delta = timedelta(minutes=tf_to_minutes(tf))
            warmup_start = start - (tf_delta * warmup_candles)

            candles = await self.load_candles(pair, tf, warmup_start, end)
            result[tf] = candles

            warmup_count = sum(1 for c in candles if c.timestamp < start)
            replay_count = len(candles) - warmup_count
            logger.info(
                f"  {tf}: {len(candles)} total "
                f"({warmup_count} warmup + {replay_count} replay)"
            )

        return result

    @staticmethod
    def interleave_candles(
        candles_by_tf: dict[str, List[CandleData]],
    ) -> List[Tuple[str, CandleData]]:
        """
        Merge multi-TF candles into a single chronological stream.

        Returns list of (timeframe, candle) sorted by timestamp.
        Lower timeframes come first when timestamps match
        (so 5m processes before 1h at the same period boundary).
        """
        stream: List[Tuple[str, CandleData]] = []

        tf_order = {tf: tf_to_minutes(tf) for tf in candles_by_tf}

        for tf, candles in candles_by_tf.items():
            for c in candles:
                stream.append((tf, c))

        # Sort by timestamp, then by TF minutes (lower TF first)
        stream.sort(key=lambda x: (x[1].timestamp, tf_order.get(x[0], 0)))

        return stream
