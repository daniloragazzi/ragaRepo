"""
RoboRagazzi — RSI 15m Strategy

Same logic as RSI 1H, but evaluated on 15-minute candles.
This produces significantly more signals due to the higher
frequency of RSI zone crossings on the shorter timeframe.

Emits a Signal when RSI(14) on the 15m chart crosses INTO an
extreme zone:
  - RSI crosses ABOVE overbought (70) → SHORT signal
  - RSI crosses BELOW oversold (30)   → LONG signal
"""
from __future__ import annotations

from typing import Optional

from robo.core.events import Direction, Signal
from robo.core.logger import get_logger
from robo.market_data.ohlcv_store import CandleData
from robo.signals.rsi_calculator import calculate_rsi
from robo.strategies.base_strategy import BaseStrategy

logger = get_logger(__name__)


class RSI15mStrategy(BaseStrategy):
    """
    RSI overbought / oversold strategy on 15m timeframe.

    Identical algorithm to RSI1HStrategy but operating on the
    15-minute chart — expects more frequent zone crossings.

    Configuration keys:
        rsi_period:             int   default 14
        overbought_level:       float default 70.0
        oversold_level:         float default 30.0
        invalidation_lookback:  int   default 3
        pairs:                  list[str]
    """

    name = "rsi_15m"
    timeframe = "15m"

    def __init__(self, config: dict) -> None:
        self.pairs: list[str] = config["pairs"]
        self.rsi_period: int = config.get("rsi_period", 14)
        self.overbought: float = float(config.get("overbought_level", 70.0))
        self.oversold: float = float(config.get("oversold_level", 30.0))
        self.invalidation_lookback: int = config.get("invalidation_lookback", 3)

        # Track last RSI per pair to detect crossover
        self._last_rsi: dict[str, float] = {}

    async def evaluate(
        self,
        pair: str,
        candles: list[CandleData],
    ) -> Optional[Signal]:
        """
        Evaluate closed 15m candles for RSI zone entry.

        Requires at least ``rsi_period + 2`` candles.
        """
        min_candles = self.rsi_period + 2
        if len(candles) < min_candles:
            logger.debug(
                f"[{self.name}] {pair}: need {min_candles} candles, "
                f"have {len(candles)} — skipping"
            )
            return None

        closes = [c.close for c in candles]
        rsi_series = calculate_rsi(closes, self.rsi_period)

        current_rsi = rsi_series[-1]
        previous_rsi = rsi_series[-2]

        # Update tracking
        self._last_rsi[pair] = current_rsi

        # ── SHORT: RSI crosses INTO overbought zone ───────────────
        if previous_rsi < self.overbought and current_rsi >= self.overbought:
            recent = candles[-self.invalidation_lookback:]
            invalidation = max(c.high for c in recent)

            logger.info(
                f"[{self.name}] SHORT signal | {pair} | "
                f"RSI {previous_rsi:.1f} → {current_rsi:.1f} | "
                f"inv={invalidation:.2f}"
            )
            return Signal(
                strategy_name=self.name,
                pair=pair,
                direction=Direction.SHORT,
                timeframe=self.timeframe,
                signal_price=candles[-1].close,
                invalidation_price=invalidation,
                rsi_value=current_rsi,
                metadata={"previous_rsi": previous_rsi},
            )

        # ── LONG: RSI crosses INTO oversold zone ──────────────────
        if previous_rsi > self.oversold and current_rsi <= self.oversold:
            recent = candles[-self.invalidation_lookback:]
            invalidation = min(c.low for c in recent)

            logger.info(
                f"[{self.name}] LONG signal | {pair} | "
                f"RSI {previous_rsi:.1f} → {current_rsi:.1f} | "
                f"inv={invalidation:.2f}"
            )
            return Signal(
                strategy_name=self.name,
                pair=pair,
                direction=Direction.LONG,
                timeframe=self.timeframe,
                signal_price=candles[-1].close,
                invalidation_price=invalidation,
                rsi_value=current_rsi,
                metadata={"previous_rsi": previous_rsi},
            )

        return None
