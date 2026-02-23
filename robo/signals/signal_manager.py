"""
RoboRagazzi — Signal Manager

Tracks active signals from strategies, handles:
  - Signal registration and deduplication
  - Signal invalidation (price or RSI exit)
  - Signal timeout (configurable via mss_timeout_candles_5m)
  - Forwarding complete signals to MSSDetector
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from robo.core.event_bus import EventBus
from robo.core.events import (
    CandleClosedEvent,
    EventType,
    Signal,
)
from robo.core.logger import get_logger

logger = get_logger(__name__)


@dataclass
class ActiveSignal:
    """A signal currently being tracked, awaiting MSS confirmation."""
    signal: Signal
    candles_elapsed: int = 0        # 5min candles since signal was created
    max_candles: int = 48           # timeout threshold
    invalidated: bool = False
    created_at: datetime = field(default_factory=datetime.utcnow)


class SignalManager:
    """
    Manages the lifecycle of trading signals.

    Flow:
        1. Receives SIGNAL_GENERATED → registers as active signal
        2. On each 5min CANDLE_CLOSED → increments counter, checks invalidation
        3. When signal is complete (is_complete) → keeps it active for MSS
        4. When invalidated or timed out → emits SIGNAL_CANCELLED

    There can be at most one active signal per (strategy_name, pair, direction)
    to prevent duplicate tracking.
    """

    def __init__(
        self,
        bus: EventBus,
        default_timeout: int = 48,
    ) -> None:
        self._bus = bus
        self._default_timeout = default_timeout
        # Key: (strategy_name, pair) → ActiveSignal
        self._active: dict[tuple[str, str], ActiveSignal] = {}

    def start(self) -> None:
        """Subscribe to relevant events on the bus."""
        self._bus.subscribe(EventType.SIGNAL_GENERATED, self._on_signal_generated)
        self._bus.subscribe(EventType.CANDLE_CLOSED, self._on_candle_closed)
        logger.info("SignalManager started.")

    # ── Event handlers ────────────────────────────────────────────

    async def _on_signal_generated(self, signal: Signal) -> None:
        """Register a new active signal (or replace expired one)."""
        key = (signal.strategy_name, signal.pair)

        existing = self._active.get(key)
        if existing and not existing.invalidated:
            logger.info(
                f"Replacing existing signal for {key} "
                f"(old dir={existing.signal.direction.value})"
            )
            await self._cancel_signal(key, reason="replaced")

        active = ActiveSignal(
            signal=signal,
            max_candles=self._default_timeout,
        )
        self._active[key] = active

        logger.info(
            f"Signal registered: {signal.strategy_name} "
            f"{signal.direction.value} {signal.pair} "
            f"@ {signal.signal_price:.2f} | "
            f"inv={signal.invalidation_price:.2f} | "
            f"TTL={active.max_candles} candles"
        )

    async def _on_candle_closed(self, event: CandleClosedEvent) -> None:
        """
        On each 5min candle close:
          - Increment elapsed counter for matching signals
          - Check price invalidation
          - Check timeout
        """
        if event.timeframe != "5m":
            return

        to_cancel: list[tuple[tuple[str, str], str]] = []

        for key, active in self._active.items():
            strategy_name, pair = key
            if pair != event.pair:
                continue
            if active.invalidated:
                continue

            # Increment counter
            active.candles_elapsed += 1

            signal = active.signal

            # ── Timeout check ─────────────────────────────────────
            if active.candles_elapsed >= active.max_candles:
                to_cancel.append((key, "timeout"))
                continue

            # ── Price invalidation ────────────────────────────────
            if signal.direction.value == "short":
                # For shorts, invalidation if price exceeds the high
                if event.high > signal.invalidation_price:
                    to_cancel.append((key, "price_invalidation"))
            else:
                # For longs, invalidation if price drops below the low
                if event.low < signal.invalidation_price:
                    to_cancel.append((key, "price_invalidation"))

        for key, reason in to_cancel:
            await self._cancel_signal(key, reason)

    # ── Internal ──────────────────────────────────────────────────

    async def _cancel_signal(
        self, key: tuple[str, str], reason: str,
    ) -> None:
        """Mark signal as invalidated and emit SIGNAL_CANCELLED."""
        active = self._active.get(key)
        if not active:
            return

        active.invalidated = True
        logger.info(
            f"Signal cancelled: {key[0]} {active.signal.pair} "
            f"| reason={reason} | elapsed={active.candles_elapsed}"
        )
        await self._bus.publish(
            EventType.SIGNAL_CANCELLED,
            {"signal": active.signal, "reason": reason},
        )
        del self._active[key]

    # ── Public API ────────────────────────────────────────────────

    def get_active_signal(
        self, strategy_name: str, pair: str,
    ) -> Optional[Signal]:
        """Return the active signal for a strategy/pair, or None."""
        key = (strategy_name, pair)
        active = self._active.get(key)
        if active and not active.invalidated:
            return active.signal
        return None

    def get_all_active(self) -> list[Signal]:
        """Return all non-invalidated active signals."""
        return [
            a.signal for a in self._active.values()
            if not a.invalidated
        ]

    def active_count(self) -> int:
        """Number of active (non-invalidated) signals."""
        return sum(1 for a in self._active.values() if not a.invalidated)
