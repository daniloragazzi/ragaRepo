"""
RoboRagazzi — MSS (Market Structure Shift) Detector

Monitors 5-minute candles for active signals and detects:
  1. Swing high / swing low formation
  2. Break of structure (MSS) — price breaking the opposite swing

For a SHORT signal: MSS = price breaks below the most recent swing LOW
For a LONG signal:  MSS = price breaks above the most recent swing HIGH

When MSS is confirmed, emits MSS_CONFIRMED with the swing range
(swing_high, swing_low) used by FibonacciCalculator for entry levels.
"""
from __future__ import annotations

from typing import Optional

from robo.core.event_bus import EventBus
from robo.core.events import (
    CandleClosedEvent,
    Direction,
    EventType,
    MSSConfirmedEvent,
    Signal,
)
from robo.core.logger import get_logger
from robo.market_data.ohlcv_store import CandleData, OHLCVStore
from robo.signals.signal_manager import SignalManager

logger = get_logger(__name__)


def find_all_swing_highs(
    candles: list[CandleData],
    lookback: int = 5,
) -> list[tuple[int, float]]:
    """
    Find ALL swing highs in the candle series.

    Returns a list of (index, price) for each swing high found,
    ordered from oldest to newest.
    """
    results: list[tuple[int, float]] = []
    if len(candles) < lookback * 2 + 1:
        return results

    for i in range(lookback, len(candles) - lookback):
        pivot = candles[i].high
        left = all(candles[i - j].high <= pivot for j in range(1, lookback + 1))
        right = all(candles[i + j].high <= pivot for j in range(1, lookback + 1))
        if left and right:
            results.append((i, pivot))
    return results


def find_all_swing_lows(
    candles: list[CandleData],
    lookback: int = 5,
) -> list[tuple[int, float]]:
    """
    Find ALL swing lows in the candle series.

    Returns a list of (index, price) for each swing low found,
    ordered from oldest to newest.
    """
    results: list[tuple[int, float]] = []
    if len(candles) < lookback * 2 + 1:
        return results

    for i in range(lookback, len(candles) - lookback):
        pivot = candles[i].low
        left = all(candles[i - j].low >= pivot for j in range(1, lookback + 1))
        right = all(candles[i + j].low >= pivot for j in range(1, lookback + 1))
        if left and right:
            results.append((i, pivot))
    return results


def find_swing_high(
    candles: list[CandleData],
    lookback: int = 5,
) -> Optional[float]:
    """
    Find the most recent swing high in the candle series.

    A swing high is a candle whose high is greater than or equal to
    the highs of the `lookback` candles on each side.

    Searches from the most recent candle backwards.
    Returns the swing high price or None if not found.
    """
    if len(candles) < lookback * 2 + 1:
        return None

    # Search backwards, but skip last `lookback` candles
    # (they don't have enough right-side candles to confirm)
    for i in range(len(candles) - lookback - 1, lookback - 1, -1):
        pivot = candles[i].high
        left = all(candles[i - j].high <= pivot for j in range(1, lookback + 1))
        right = all(candles[i + j].high <= pivot for j in range(1, lookback + 1))
        if left and right:
            return pivot
    return None


def find_swing_low(
    candles: list[CandleData],
    lookback: int = 5,
) -> Optional[float]:
    """
    Find the most recent swing low in the candle series.

    A swing low is a candle whose low is less than or equal to
    the lows of the `lookback` candles on each side.

    Searches from the most recent candle backwards.
    Returns the swing low price or None if not found.
    """
    if len(candles) < lookback * 2 + 1:
        return None

    for i in range(len(candles) - lookback - 1, lookback - 1, -1):
        pivot = candles[i].low
        left = all(candles[i - j].low >= pivot for j in range(1, lookback + 1))
        right = all(candles[i + j].low >= pivot for j in range(1, lookback + 1))
        if left and right:
            return pivot
    return None


class MSSDetector:
    """
    Monitors 5-min candles and detects Market Structure Shifts
    for active signals.

    Flow:
        1. SignalManager has an active signal for (strategy, pair)
        2. On each 5min CANDLE_CLOSED for that pair:
           a. Find swing high/low in the 5min candles
           b. Check if the current candle **breaks** the structure:
              - SHORT signal → price breaks below swing low (bearish MSS)
              - LONG signal  → price breaks above swing high (bullish MSS)
        3. If confirmed → emit MSS_CONFIRMED with swing_high/swing_low

    Configuration:
        swing_lookback: candles each side for swing confirmation (default 5)
        min_impulse_ratio: minimum impulse leg range as fraction of price
                           (e.g. 0.01 = 1%). Pairs below this are skipped
                           in favour of larger structural swings.
    """

    def __init__(
        self,
        bus: EventBus,
        store: OHLCVStore,
        signal_manager: SignalManager,
        swing_lookback: int = 5,
        min_impulse_ratio: float = 0.01,
    ) -> None:
        self._bus = bus
        self._store = store
        self._signal_manager = signal_manager
        self._swing_lookback = swing_lookback
        self._min_impulse_ratio = min_impulse_ratio
        # Track which signals already triggered MSS to prevent duplicates
        self._confirmed: set[tuple[str, str]] = set()

    def start(self) -> None:
        """Subscribe to 5min candle close events."""
        self._bus.subscribe(EventType.CANDLE_CLOSED, self._on_candle_closed)
        self._bus.subscribe(EventType.SIGNAL_CANCELLED, self._on_signal_cancelled)
        logger.info(f"MSSDetector started (swing_lookback={self._swing_lookback}).")

    async def _on_candle_closed(self, event: CandleClosedEvent) -> None:
        """Check for MSS on each 5min candle close."""
        if event.timeframe != "5m":
            return

        # Check all active signals for this pair
        active_signals = self._signal_manager.get_all_active()
        for signal in active_signals:
            if signal.pair != event.pair:
                continue

            key = (signal.strategy_name, signal.pair)
            if key in self._confirmed:
                continue  # already confirmed MSS for this signal

            await self._check_mss(signal, event)

    async def _on_signal_cancelled(self, payload: dict) -> None:
        """Clean up tracking when a signal is cancelled."""
        signal = payload.get("signal")
        if signal:
            key = (signal.strategy_name, signal.pair)
            self._confirmed.discard(key)

    async def _check_mss(
        self,
        signal: Signal,
        event: CandleClosedEvent,
    ) -> None:
        """
        Detect MSS for a given signal on the current 5min candle.

        For SHORT: MSS confirmed when candle breaks BELOW the swing low.
                   Fibonacci range = swing high BEFORE swing low → swing low.
        For LONG:  MSS confirmed when candle breaks ABOVE the swing high.
                   Fibonacci range = swing low BEFORE swing high → swing high.

        This ensures the Fibonacci is drawn on the impulse leg that
        produced the structure break, not on two unrelated pivots.

        Additionally, pairs whose range / mid-price < min_impulse_ratio
        are skipped in favour of larger structural swings further back.
        """
        candles = self._store.get_closed(signal.pair, "5m")
        lb = self._swing_lookback

        # Need all swing points with their indices
        all_sh = find_all_swing_highs(candles, lb)
        all_sl = find_all_swing_lows(candles, lb)

        confirmed = False
        swing_high = 0.0
        swing_low = 0.0

        if signal.direction == Direction.SHORT:
            # Walk swing lows newest → oldest, looking for a broken SL
            # whose impulse leg is large enough.
            for si in range(len(all_sl) - 1, -1, -1):
                sl_idx, sl_price = all_sl[si]

                # Bearish MSS: current candle closes below this swing low
                if event.close >= sl_price:
                    continue

                # Find the most recent swing high BEFORE this swing low
                sh_before = [(i, p) for i, p in all_sh if i < sl_idx]
                if not sh_before:
                    continue
                _sh_idx, sh_price = sh_before[-1]

                # Check minimum impulse range
                impulse_range = sh_price - sl_price
                if impulse_range <= 0:
                    continue
                mid_price = (sh_price + sl_price) / 2
                if mid_price > 0 and impulse_range / mid_price < self._min_impulse_ratio:
                    continue  # too small, try the next older swing low

                swing_high = sh_price
                swing_low = sl_price
                confirmed = True
                logger.info(
                    f"MSS CONFIRMED (bearish): {signal.pair} "
                    f"close={event.close:.2f} < swing_low={swing_low:.2f} | "
                    f"impulse leg=[{swing_high:.2f} → {swing_low:.2f}] "
                    f"range={impulse_range:.2f} ({impulse_range/mid_price*100:.1f}%)"
                )
                break

        elif signal.direction == Direction.LONG:
            # Walk swing highs newest → oldest, looking for a broken SH
            # whose impulse leg is large enough.
            for si in range(len(all_sh) - 1, -1, -1):
                sh_idx, sh_price = all_sh[si]

                # Bullish MSS: current candle closes above this swing high
                if event.close <= sh_price:
                    continue

                # Find the most recent swing low BEFORE this swing high
                sl_before = [(i, p) for i, p in all_sl if i < sh_idx]
                if not sl_before:
                    continue
                _sl_idx, sl_price = sl_before[-1]

                # Check minimum impulse range
                impulse_range = sh_price - sl_price
                if impulse_range <= 0:
                    continue
                mid_price = (sh_price + sl_price) / 2
                if mid_price > 0 and impulse_range / mid_price < self._min_impulse_ratio:
                    continue  # too small, try the next older swing high

                swing_high = sh_price
                swing_low = sl_price
                confirmed = True
                logger.info(
                    f"MSS CONFIRMED (bullish): {signal.pair} "
                    f"close={event.close:.2f} > swing_high={swing_high:.2f} | "
                    f"impulse leg=[{swing_low:.2f} → {swing_high:.2f}] "
                    f"range={impulse_range:.2f} ({impulse_range/mid_price*100:.1f}%)"
                )
                break

        if confirmed:
            key = (signal.strategy_name, signal.pair)
            self._confirmed.add(key)

            mss_event = MSSConfirmedEvent(
                signal=signal,
                pair=signal.pair,
                direction=signal.direction,
                swing_high=swing_high,
                swing_low=swing_low,
            )
            await self._bus.publish(EventType.MSS_CONFIRMED, mss_event)
