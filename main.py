"""
RoboRagazzi — Application Entry Point
"""
from __future__ import annotations

import asyncio
import os
import signal
import sys

from robo.core.config import get_config
from robo.core.event_bus import EventBus
from robo.core.logger import get_logger, setup_logging
from robo.dashboard.server import DashboardServer
from robo.exchanges.cex.bybit_adapter import BybitAdapter
from robo.execution.entry_planner import EntryPlanner
from robo.execution.execution_coordinator import ExecutionCoordinator
from robo.execution.exit_manager import ExitManager
from robo.execution.order_manager import OrderManager
from robo.execution.position_tracker import PositionTracker
from robo.market_data.feed_manager import FeedManager
from robo.market_data.ohlcv_store import CandleData, OHLCVStore
from robo.notifications.telegram_notifier import TelegramNotifier
from robo.paper_trading.paper_exchange import PaperExchange
from robo.paper_trading.paper_fill_simulator import PaperFillSimulator
from robo.persistence.database import close_db, get_session, init_db
from robo.persistence.ohlcv_repository import OHLCVRepository
from robo.persistence.trade_persistence import TradePersistence
from robo.risk.budget_manager import BudgetManager
from robo.risk.risk_engine import RiskEngine
from robo.signals.mss_detector import MSSDetector
from robo.signals.signal_manager import SignalManager
from robo.strategies.rsi_1h.strategy import RSI1HStrategy
from robo.strategies.strategy_engine import StrategyEngine, StrategyRegistry

logger = get_logger(__name__)


async def main() -> None:
    cfg = get_config()

    # Configure logging
    log_cfg = cfg.logging
    setup_logging(
        level=log_cfg.get("level", "INFO"),
        json_format=log_cfg.get("json_format", False),
        file=log_cfg.get("file"),
    )

    logger.info(
        f"Starting {cfg.bot.name} v{cfg.bot.version} "
        f"| mode={cfg.bot.mode}"
    )

    # Init database
    await init_db()
    logger.info("Database initialized.")

    # Init event bus
    bus = EventBus()

    # ── Sprint 2: Market Data Feed ────────────────────────────────
    store = OHLCVStore(max_candles=cfg.market_data.get("candle_history_limit", 500))

    # Build exchange adapters — paper or live
    is_paper = (cfg.bot.mode == "paper")
    bybit_cfg = cfg.exchanges.bybit

    # Data adapter (always Bybit — needed for real market candles)
    data_adapter = BybitAdapter(
        api_key=os.getenv("BYBIT_API_KEY", ""),
        api_secret=os.getenv("BYBIT_API_SECRET", ""),
        market_type=bybit_cfg.get("market_type", "linear"),
        sandbox=is_paper,
    )

    # Trading adapter (PaperExchange in paper mode, Bybit in live)
    if is_paper:
        budget_val = cfg.risk.get("budget", 1000.0) if cfg.risk else 1000.0
        trading_adapter = PaperExchange(initial_balance_usdt=budget_val)
        logger.info(f"Using PAPER trading (balance={budget_val:.2f} USDT)")
    else:
        trading_adapter = data_adapter

    # Persistence callback for candle data
    async def _persist_candles(pair: str, tf: str, candles: list[CandleData]) -> None:
        session = get_session()
        try:
            repo = OHLCVRepository(session)
            await repo.upsert_candles([
                {
                    "pair": pair, "timeframe": tf,
                    "timestamp": c.timestamp,
                    "open": c.open, "high": c.high, "low": c.low,
                    "close": c.close, "volume": c.volume,
                }
                for c in candles
            ])
        finally:
            await session.close()

    # Build feed manager
    pairs = []
    for strategy_cfg in cfg.strategies.as_dict().values():
        if isinstance(strategy_cfg, dict) and strategy_cfg.get("enabled"):
            pairs.extend(strategy_cfg.get("pairs", []))
    pairs = list(set(pairs))  # deduplicate

    timeframes = cfg.market_data.get("timeframes", ["5m", "1h"])

    feed = FeedManager(data_adapter, store, bus, persist_fn=_persist_candles)

    # ── Sprint 3: Strategy Engine + MSS ────────────────────────────
    registry = StrategyRegistry()

    # Register RSI 1H strategy (if enabled)
    rsi_cfg = cfg.strategies.rsi_1h
    if rsi_cfg and rsi_cfg.get("enabled", False):
        rsi_strategy = RSI1HStrategy(rsi_cfg.as_dict())
        registry.register(rsi_strategy)

    strategy_engine = StrategyEngine(registry, store, bus)
    strategy_engine.start()

    # Signal manager (tracks signal lifecycle: timeout, invalidation)
    mss_cfg = cfg.mss
    signal_manager = SignalManager(
        bus=bus,
        default_timeout=rsi_cfg.get("mss_timeout_candles_5m", 48) if rsi_cfg else 48,
    )
    signal_manager.start()

    # MSS detector (monitors 5min for structure shifts)
    mss_detector = MSSDetector(
        bus=bus,
        store=store,
        signal_manager=signal_manager,
        swing_lookback=mss_cfg.get("swing_lookback", 5) if mss_cfg else 5,
    )
    mss_detector.start()

    # ── Sprint 4: Execution + Risk ─────────────────────────────────
    risk_cfg = cfg.risk
    exec_cfg = cfg.execution

    # Budget Manager
    budget_manager = BudgetManager(
        budget=risk_cfg.get("budget", 1000.0) if risk_cfg else 1000.0,
    )

    # Risk Engine
    risk_engine = RiskEngine(
        bus=bus,
        budget_manager=budget_manager,
        max_risk_pct=risk_cfg.get("max_risk_per_trade_pct", 1.0) if risk_cfg else 1.0,
        max_open_positions=risk_cfg.get("max_open_positions", 3) if risk_cfg else 3,
    )
    risk_engine.start()

    # Entry Planner
    entry_dist = exec_cfg.entry_dist_pct if exec_cfg else None
    entry_planner = EntryPlanner(
        bus=bus,
        budget=risk_cfg.get("budget", 1000.0) if risk_cfg else 1000.0,
        risk_pct=risk_cfg.get("max_risk_per_trade_pct", 1.0) if risk_cfg else 1.0,
        entry_weight_50=entry_dist.get("entry_50", 0.20) if entry_dist else 0.20,
        entry_weight_618=entry_dist.get("entry_618", 0.40) if entry_dist else 0.40,
        entry_weight_705=entry_dist.get("entry_705", 0.40) if entry_dist else 0.40,
        partial_exit_pct=exec_cfg.get("partial_exit_pct", 0.70) if exec_cfg else 0.70,
        final_target_rr=exec_cfg.get("final_target_rr", 3.0) if exec_cfg else 3.0,
    )
    entry_planner.start()

    # Order Manager
    order_manager = OrderManager(
        bus=bus,
        adapter=trading_adapter,
        is_paper=is_paper,
    )
    order_manager.start()

    # Position Tracker
    position_tracker = PositionTracker(bus=bus)
    position_tracker.start()

    # Execution Coordinator (bridges plans → positions)
    exec_coordinator = ExecutionCoordinator(
        bus=bus,
        order_manager=order_manager,
        position_tracker=position_tracker,
    )
    exec_coordinator.start()

    # Exit Manager (SL, TP, breakeven)
    exit_manager = ExitManager(
        bus=bus,
        order_manager=order_manager,
        position_tracker=position_tracker,
        risk_engine=risk_engine,
        budget_manager=budget_manager,
        partial_exit_pct=exec_cfg.get("partial_exit_pct", 0.70) if exec_cfg else 0.70,
    )
    exit_manager.start()

    # ── Sprint 5: Paper Trading + Dashboard + Telegram ─────────────

    # Paper fill simulator (only in paper mode)
    paper_fill_sim = None
    if is_paper and isinstance(trading_adapter, PaperExchange):
        paper_fill_sim = PaperFillSimulator(
            bus=bus,
            paper_exchange=trading_adapter,
            order_manager=order_manager,
            fill_timeframe="5m",
        )
        paper_fill_sim.start()
        logger.info("PaperFillSimulator active on 5m candles.")

    # Trade persistence (saves closed trades to DB)
    trade_persistence = TradePersistence(bus=bus)
    trade_persistence.start()

    # Dashboard (web UI)
    dashboard = DashboardServer(
        bus=bus,
        store=store,
        position_tracker=position_tracker,
        host="0.0.0.0",
        port=8080,
    )
    await dashboard.start()

    # Telegram notifier
    telegram = TelegramNotifier(bus=bus)
    telegram.start()

    # Graceful shutdown on SIGINT / SIGTERM
    loop = asyncio.get_event_loop()

    def _shutdown(signum, frame):
        logger.info(f"Received signal {signum}. Shutting down...")
        loop.create_task(_stop(bus, feed, dashboard))

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    # Start market data feed
    await feed.start(pairs, timeframes)
    logger.info(f"Watching pairs: {pairs} on timeframes: {timeframes}")

    await bus.start()


async def _stop(bus: EventBus, feed: FeedManager = None, dashboard: DashboardServer = None) -> None:
    if dashboard:
        await dashboard.stop()
    if feed:
        await feed.stop()
    await bus.stop()
    await close_db()
    logger.info("Shutdown complete.")


if __name__ == "__main__":
    asyncio.run(main())
