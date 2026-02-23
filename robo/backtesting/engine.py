"""
RoboRagazzi — Backtest Engine

Replays historical candles through the full event-driven trading
pipeline — the same components used in live/paper mode.

Architecture:
    EventBus
    ├── StrategyEngine   (CANDLE_CLOSED → SIGNAL_GENERATED)
    ├── SignalManager     (SIGNAL_GENERATED → tracking / invalidation)
    ├── MSSDetector       (CANDLE_CLOSED → MSS_CONFIRMED)
    ├── EntryPlanner      (MSS_CONFIRMED → ORDERS_PLANNED)
    ├── RiskEngine        (ORDERS_PLANNED → ORDERS_APPROVED)
    ├── ExecCoordinator   (ORDERS_APPROVED → Position creation)
    ├── OrderManager      (ORDERS_APPROVED → ORDER_CREATED)
    ├── PositionTracker   (ORDER_FILLED → POSITION_OPENED / CLOSED)
    ├── ExitManager       (POSITION_OPENED → SL / TP orders)
    └── PaperFillSimulator(CANDLE_CLOSED → ORDER_FILLED)

Each candle is emitted via ``publish_now()`` (immediate dispatch),
then the event queue is drained to process all cascading events
before moving to the next candle. This gives deterministic,
synchronous-like execution within the async event loop.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import List, Optional

from robo.backtesting.data_feed import BacktestDataFeed
from robo.backtesting.result import BacktestEvent, BacktestResult, BacktestTrade
from robo.core.event_bus import EventBus
from robo.core.events import CandleClosedEvent, EventType, MSSConfirmedEvent, Signal
from robo.core.logger import get_logger
from robo.execution.entry_planner import EntryPlanner
from robo.execution.entry_planner_single import EntryPlannerSingle
from robo.execution.execution_coordinator import ExecutionCoordinator
from robo.execution.exit_manager import ExitManager
from robo.execution.exit_manager_single import ExitManagerSingle
from robo.execution.order_manager import OrderManager
from robo.execution.position_tracker import Position, PositionTracker
from robo.market_data.ohlcv_store import CandleData, OHLCVStore
from robo.paper_trading.paper_exchange import PaperExchange
from robo.paper_trading.paper_fill_simulator import PaperFillSimulator
from robo.risk.budget_manager import BudgetManager
from robo.risk.risk_engine import RiskEngine
from robo.signals.mss_detector import MSSDetector
from robo.signals.signal_manager import SignalManager
from robo.strategies.base_strategy import BaseStrategy
from robo.strategies.strategy_engine import StrategyEngine, StrategyRegistry

logger = get_logger(__name__)


class BacktestEngine:
    """
    Replays historical candles through the full event-driven pipeline.

    Usage::

        engine = BacktestEngine(
            strategy=RSI1HStrategy(config),
            initial_balance=1000.0,
        )
        result = await engine.run(
            pair="BTC/USDT:USDT",
            start=datetime(2025, 1, 1),
            end=datetime(2025, 12, 31),
            candles_5m=five_min_candles,
            candles_1h=one_hour_candles,
        )
        print(result.total_pnl)
    """

    def __init__(
        self,
        strategy: BaseStrategy,
        initial_balance: float = 1000.0,
        risk_pct: float = 1.0,
        max_positions: int = 3,
        warmup_candles: int = 200,
        fill_timeframe: str = "5m",
        # Entry planner
        entry_weight_50: float = 0.20,
        entry_weight_618: float = 0.40,
        entry_weight_705: float = 0.40,
        partial_exit_pct: float = 0.70,
        final_target_rr: float = 3.0,
        # MSS
        mss_timeout: int = 48,
        swing_lookback: int = 5,
        # Entry mode: "scaled" (3 entries) or "single_618" (100% @ 61.8%)
        entry_mode: str = "scaled",
    ) -> None:
        self._strategy = strategy
        self._initial_balance = initial_balance
        self._risk_pct = risk_pct
        self._max_positions = max_positions
        self._warmup_candles = warmup_candles
        self._fill_timeframe = fill_timeframe
        self._entry_weight_50 = entry_weight_50
        self._entry_weight_618 = entry_weight_618
        self._entry_weight_705 = entry_weight_705
        self._partial_exit_pct = partial_exit_pct
        self._final_target_rr = final_target_rr
        self._mss_timeout = mss_timeout
        self._swing_lookback = swing_lookback
        self._entry_mode = entry_mode

    def _build_pipeline(self) -> dict:
        """Instantiate and wire all trading pipeline components."""
        bus = EventBus()
        store = OHLCVStore(max_candles=2000)
        exchange = PaperExchange(initial_balance_usdt=self._initial_balance)

        # ── Strategy engine ───────────────────────────────────────
        registry = StrategyRegistry()
        registry.register(self._strategy)
        strategy_engine = StrategyEngine(registry, store, bus)
        strategy_engine.start()

        # ── Signal + MSS ──────────────────────────────────────────
        signal_manager = SignalManager(
            bus=bus, default_timeout=self._mss_timeout,
        )
        signal_manager.start()

        mss_detector = MSSDetector(
            bus=bus,
            store=store,
            signal_manager=signal_manager,
            swing_lookback=self._swing_lookback,
        )
        mss_detector.start()

        # ── Risk ──────────────────────────────────────────────────
        budget_manager = BudgetManager(budget=self._initial_balance)
        risk_engine = RiskEngine(
            bus=bus,
            budget_manager=budget_manager,
            max_risk_pct=self._risk_pct,
            max_open_positions=self._max_positions,
        )
        risk_engine.start()

        # ── Execution ─────────────────────────────────────────────
        if self._entry_mode == "single_618":
            entry_planner = EntryPlannerSingle(
                bus=bus,
                budget=self._initial_balance,
                risk_pct=self._risk_pct,
            )
        else:
            entry_planner = EntryPlanner(
                bus=bus,
                budget=self._initial_balance,
                risk_pct=self._risk_pct,
                entry_weight_50=self._entry_weight_50,
                entry_weight_618=self._entry_weight_618,
                entry_weight_705=self._entry_weight_705,
                partial_exit_pct=self._partial_exit_pct,
                final_target_rr=self._final_target_rr,
            )
        entry_planner.start()

        order_manager = OrderManager(
            bus=bus, adapter=exchange, is_paper=True,
        )
        order_manager.start()

        position_tracker = PositionTracker(bus=bus)
        position_tracker.start()

        exec_coordinator = ExecutionCoordinator(
            bus=bus,
            order_manager=order_manager,
            position_tracker=position_tracker,
        )
        exec_coordinator.start()

        if self._entry_mode == "single_618":
            exit_manager = ExitManagerSingle(
                bus=bus,
                order_manager=order_manager,
                position_tracker=position_tracker,
                risk_engine=risk_engine,
                budget_manager=budget_manager,
            )
        else:
            exit_manager = ExitManager(
                bus=bus,
                order_manager=order_manager,
                position_tracker=position_tracker,
                risk_engine=risk_engine,
                budget_manager=budget_manager,
                partial_exit_pct=self._partial_exit_pct,
            )
        exit_manager.start()

        # ── Paper fill simulation ─────────────────────────────────
        fill_sim = PaperFillSimulator(
            bus=bus,
            paper_exchange=exchange,
            order_manager=order_manager,
            fill_timeframe=self._fill_timeframe,
        )
        fill_sim.start()

        return {
            "bus": bus,
            "store": store,
            "exchange": exchange,
            "position_tracker": position_tracker,
            "fill_sim": fill_sim,
            "order_manager": order_manager,
        }

    async def run(
        self,
        pair: str,
        start: datetime,
        end: datetime,
        candles_5m: Optional[List[CandleData]] = None,
        candles_1h: Optional[List[CandleData]] = None,
        extra_candles: Optional[dict[str, List[CandleData]]] = None,
    ) -> BacktestResult:
        """
        Run a backtest for a single pair over a date range.

        Args:
            pair: Trading pair (e.g. "BTC/USDT:USDT").
            start: Backtest replay start date (warmup candles are before this).
            end: Backtest end date.
            candles_5m: All 5m candles (warmup + replay period).
            candles_1h: All 1h candles (warmup + replay period).
            extra_candles: Optional dict of additional timeframe candles,
                e.g. {"15m": candles_15m}. These are added to the
                interleaved replay stream alongside 5m and 1h.

        Returns:
            BacktestResult with full metrics and trade list.

        Raises:
            ValueError: If candles are not provided.
        """
        if candles_5m is None or candles_1h is None:
            raise ValueError(
                "Candles must be provided. Use BacktestDataFeed.load_multi_tf() "
                "to load candles, then pass them to engine.run()."
            )

        pipeline = self._build_pipeline()
        bus: EventBus = pipeline["bus"]
        store: OHLCVStore = pipeline["store"]
        exchange: PaperExchange = pipeline["exchange"]
        tracker: PositionTracker = pipeline["position_tracker"]

        # ── Separate warmup vs replay candles ─────────────────────
        warmup_5m = [c for c in candles_5m if c.timestamp < start]
        warmup_1h = [c for c in candles_1h if c.timestamp < start]
        replay_5m = [c for c in candles_5m if c.timestamp >= start]
        replay_1h = [c for c in candles_1h if c.timestamp >= start]

        # ── Load warmup into store (no events emitted) ────────────
        store.add_candles(pair, "5m", warmup_5m)
        store.add_candles(pair, "1h", warmup_1h)

        # ── Extra timeframes (e.g. 15m) ──────────────────────────
        extra_warmup_counts: list[str] = []
        extra_replay: dict[str, list] = {}
        if extra_candles:
            for tf, candles in extra_candles.items():
                warmup = [c for c in candles if c.timestamp < start]
                replay = [c for c in candles if c.timestamp >= start]
                store.add_candles(pair, tf, warmup)
                extra_replay[tf] = replay
                extra_warmup_counts.append(f"{len(warmup)} {tf}")

        logger.info(
            f"Warmup loaded: {len(warmup_5m)} 5m + "
            f"{len(warmup_1h)} 1h"
            + (f" + {' + '.join(extra_warmup_counts)}" if extra_warmup_counts else "")
            + " candles"
        )

        # ── Build interleaved replay stream ───────────────────────
        interleave_dict = {
            "5m": replay_5m,
            "1h": replay_1h,
        }
        interleave_dict.update(extra_replay)

        stream = BacktestDataFeed.interleave_candles(interleave_dict)

        # ── Track closed positions ────────────────────────────────
        closed_positions: List[Position] = []

        async def _on_closed(pos: Position) -> None:
            closed_positions.append(pos)

        bus.subscribe(EventType.POSITION_CLOSED, _on_closed)

        # ── Simulation clock + event tracking ─────────────────────
        sim_time: List[datetime] = [start]
        collected_events: List[BacktestEvent] = []

        async def _on_signal(signal: Signal) -> None:
            collected_events.append(BacktestEvent(
                event_type="signal",
                timestamp=sim_time[0],
                data={
                    "direction": signal.direction.value,
                    "rsi": signal.rsi_value,
                    "price": signal.signal_price,
                    "strategy": signal.strategy_name,
                },
            ))

        async def _on_mss(mss: MSSConfirmedEvent) -> None:
            collected_events.append(BacktestEvent(
                event_type="mss",
                timestamp=sim_time[0],
                data={
                    "direction": mss.direction.value,
                    "swing_high": mss.swing_high,
                    "swing_low": mss.swing_low,
                },
            ))

        async def _fix_open_ts(pos: Position) -> None:
            pos.opened_at = sim_time[0]

        async def _fix_close_ts(pos: Position) -> None:
            pos.closed_at = sim_time[0]

        bus.subscribe(EventType.SIGNAL_GENERATED, _on_signal)
        bus.subscribe(EventType.MSS_CONFIRMED, _on_mss)
        bus.subscribe(EventType.POSITION_OPENED, _fix_open_ts)
        bus.subscribe(EventType.POSITION_CLOSED, _fix_close_ts)

        # ── Connect paper exchange ────────────────────────────────
        await exchange.connect()

        # ── Replay candles ────────────────────────────────────────
        total_candles = len(stream)
        logger.info(
            f"Replaying {total_candles} candles "
            f"({len(replay_5m)} 5m + {len(replay_1h)} 1h) "
            f"from {start.date()} to {end.date()}"
        )

        for i, (tf, candle) in enumerate(stream):
            # Set simulation clock for timestamp tracking
            sim_time[0] = candle.timestamp

            # Add candle to store as closed
            store.add_candles(pair, tf, [candle])

            # Emit CANDLE_CLOSED (immediate dispatch to all handlers)
            event = CandleClosedEvent(
                pair=pair,
                timeframe=tf,
                timestamp=candle.timestamp,
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                volume=candle.volume,
            )
            await bus.publish_now(EventType.CANDLE_CLOSED, event)

            # Drain all queued events (cascading pipeline)
            await self._drain_queue(bus)

            # Progress logging every 2000 candles
            if (i + 1) % 2000 == 0:
                logger.info(
                    f"  Progress: {i + 1}/{total_candles} candles "
                    f"({(i + 1) / total_candles * 100:.1f}%) | "
                    f"trades={len(closed_positions)}"
                )

        open_count = len(tracker.get_open_positions())
        logger.info(
            f"Replay complete. {len(closed_positions)} trades closed, "
            f"{open_count} still open."
        )

        # ── Build result ──────────────────────────────────────────
        trades = self._positions_to_trades(closed_positions)

        result = BacktestResult.compute(
            trades=trades,
            initial_balance=self._initial_balance,
            pair=pair,
            strategy=self._strategy.name,
            start_date=start,
            end_date=end,
            total_candles=total_candles,
            open_positions=open_count,
        )
        result.events = collected_events
        return result

    # ── Helpers ───────────────────────────────────────────────────

    @staticmethod
    async def _drain_queue(bus: EventBus) -> None:
        """
        Process all queued events until the queue is empty.

        After ``publish_now(CANDLE_CLOSED)``, handlers may have enqueued
        cascading events (SIGNAL_GENERATED, MSS_CONFIRMED, etc.).
        This drains them deterministically before the next candle.
        """
        while not bus._queue.empty():
            try:
                event_type, payload = bus._queue.get_nowait()
                await bus._dispatch(event_type, payload)
                bus._queue.task_done()
            except asyncio.QueueEmpty:
                break

    @staticmethod
    def _positions_to_trades(
        positions: List[Position],
    ) -> List[BacktestTrade]:
        """Convert closed Position objects to BacktestTrade records."""
        trades: List[BacktestTrade] = []

        for pos in positions:
            duration = None
            if pos.opened_at and pos.closed_at:
                duration = pos.closed_at - pos.opened_at

            # Calculate PnL percentage
            entry_value = pos.avg_entry_price * pos.filled_size
            pnl_pct = (
                pos.realized_pnl / entry_value * 100
                if entry_value > 0
                else 0.0
            )

            # Derive effective exit price from PnL
            if pos.filled_size > 0:
                if pos.direction.value == "long":
                    exit_price = pos.avg_entry_price + (
                        pos.realized_pnl / pos.filled_size
                    )
                else:
                    exit_price = pos.avg_entry_price - (
                        pos.realized_pnl / pos.filled_size
                    )
            else:
                exit_price = pos.avg_entry_price

            # Extract Fibonacci data from order plan
            swing_high = 0.0
            swing_low = 0.0
            fib_50 = 0.0
            fib_618 = 0.0
            fib_705 = 0.0
            if pos.plan is not None:
                swing_high = pos.plan.mss_event.swing_high
                swing_low = pos.plan.mss_event.swing_low
                fib_50 = pos.plan.price_50
                fib_618 = pos.plan.price_618
                fib_705 = pos.plan.price_705

            trades.append(
                BacktestTrade(
                    pair=pos.pair,
                    direction=pos.direction.value,
                    strategy=pos.strategy_name,
                    entry_price=round(pos.avg_entry_price, 4),
                    exit_price=round(exit_price, 4),
                    size=pos.filled_size,
                    pnl=round(pos.realized_pnl, 2),
                    pnl_pct=round(pnl_pct, 2),
                    entry_time=pos.opened_at,
                    exit_time=pos.closed_at,
                    duration=duration,
                    close_reason=pos.close_reason or "unknown",
                    partial_hit=pos.partial_hit,
                    stop_price=pos.stop_price,
                    partial_target=pos.partial_target,
                    final_target=pos.final_target,
                    swing_high=swing_high,
                    swing_low=swing_low,
                    fib_50=fib_50,
                    fib_618=fib_618,
                    fib_705=fib_705,
                )
            )

        return trades
