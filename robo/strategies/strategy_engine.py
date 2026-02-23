"""
RoboRagazzi — Strategy Engine

Provides:
  - StrategyRegistry: register/lookup strategies by name or timeframe
  - StrategyEngine: listens to CANDLE_CLOSED events and dispatches
    evaluate() calls to the appropriate strategies
"""
from __future__ import annotations

from typing import Optional

from robo.core.event_bus import EventBus
from robo.core.events import CandleClosedEvent, EventType
from robo.core.logger import get_logger
from robo.market_data.ohlcv_store import OHLCVStore
from robo.strategies.base_strategy import BaseStrategy

logger = get_logger(__name__)


class StrategyRegistry:
    """
    Registry of all loaded trading strategies.

    Strategies are registered at startup and looked up by timeframe
    when CANDLE_CLOSED events fire.
    """

    def __init__(self) -> None:
        self._strategies: dict[str, BaseStrategy] = {}

    def register(self, strategy: BaseStrategy) -> None:
        """Register a strategy by its name."""
        if strategy.name in self._strategies:
            raise ValueError(f"Strategy '{strategy.name}' already registered.")
        self._strategies[strategy.name] = strategy
        logger.info(
            f"Strategy registered: {strategy.name} "
            f"(tf={strategy.timeframe}, pairs={strategy.pairs})"
        )

    def get(self, name: str) -> Optional[BaseStrategy]:
        """Lookup a strategy by name."""
        return self._strategies.get(name)

    def get_by_timeframe(self, timeframe: str) -> list[BaseStrategy]:
        """Return all strategies that listen to a given timeframe."""
        return [
            s for s in self._strategies.values()
            if s.timeframe == timeframe
        ]

    def all(self) -> list[BaseStrategy]:
        """Return all registered strategies."""
        return list(self._strategies.values())

    def count(self) -> int:
        return len(self._strategies)


class StrategyEngine:
    """
    Listens to CANDLE_CLOSED events and dispatches strategy evaluations.

    Flow:
        CANDLE_CLOSED → find strategies for that TF → evaluate()
        → if Signal → publish SIGNAL_GENERATED

    Usage:
        engine = StrategyEngine(registry, store, bus)
        engine.start()   # subscribes to bus
    """

    def __init__(
        self,
        registry: StrategyRegistry,
        store: OHLCVStore,
        bus: EventBus,
    ) -> None:
        self._registry = registry
        self._store = store
        self._bus = bus

    def start(self) -> None:
        """Subscribe to CANDLE_CLOSED events on the bus."""
        self._bus.subscribe(EventType.CANDLE_CLOSED, self._on_candle_closed)
        logger.info(
            f"StrategyEngine started — "
            f"{self._registry.count()} strategies loaded."
        )

    async def _on_candle_closed(self, event: CandleClosedEvent) -> None:
        """Evaluate all strategies matching the closed candle's timeframe."""
        strategies = self._registry.get_by_timeframe(event.timeframe)

        for strategy in strategies:
            if event.pair not in strategy.pairs:
                continue

            candles = self._store.get_closed(
                event.pair, event.timeframe, limit=200,
            )
            if not candles:
                continue

            try:
                signal = await strategy.evaluate(event.pair, candles)
                if signal is not None:
                    logger.info(
                        f"Signal from {strategy.name}: "
                        f"{signal.direction.value} {signal.pair} "
                        f"@ {signal.signal_price:.2f} "
                        f"(RSI={signal.rsi_value})"
                    )
                    await self._bus.publish(
                        EventType.SIGNAL_GENERATED, signal,
                    )
            except Exception as e:
                logger.error(
                    f"Error evaluating {strategy.name} for "
                    f"{event.pair}: {e}",
                    exc_info=True,
                )
