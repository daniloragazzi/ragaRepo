"""
RoboRagazzi — Base Strategy Interface

All trading strategies must inherit from BaseStrategy and implement
the `evaluate()` method. The StrategyEngine calls evaluate() whenever
a CANDLE_CLOSED event fires for the strategy's timeframe.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from robo.core.events import Signal
from robo.market_data.ohlcv_store import CandleData


class BaseStrategy(ABC):
    """
    Abstract base class for all trading strategies.

    Subclasses define:
      - ``name``: unique identifier (e.g. "rsi_1h")
      - ``timeframe``: candle timeframe this strategy evaluates on
      - ``pairs``: list of trading pairs to monitor
      - ``evaluate()``: core logic — return Signal or None
    """

    name: str
    timeframe: str
    pairs: list[str]

    @abstractmethod
    async def evaluate(
        self,
        pair: str,
        candles: list[CandleData],
    ) -> Optional[Signal]:
        """
        Evaluate the most recent candles for a trading signal.

        Args:
            pair: Trading pair (e.g. "BTC/USDT:USDT").
            candles: Chronological list of closed candles (oldest first).
                     Must contain enough candles for the strategy's lookback.

        Returns:
            A Signal if conditions are met, None otherwise.
        """
        ...
