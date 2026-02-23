"""
RoboRagazzi — Backtest CLI

Usage::

    python -m robo.backtesting.run \\
        --pair BTC/USDT:USDT \\
        --start 2025-01-01 \\
        --end 2025-12-31 \\
        --strategy rsi_1h \\
        --balance 1000

Loads historical candles from Bybit and replays them through the
full trading pipeline, producing a performance report.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import datetime

from robo.backtesting.data_feed import BacktestDataFeed
from robo.backtesting.engine import BacktestEngine
from robo.backtesting.reporter import BacktestReporter
from robo.core.config import get_config
from robo.core.logger import get_logger, setup_logging
from robo.exchanges.cex.bybit_adapter import BybitAdapter
from robo.strategies.rsi_1h.strategy import RSI1HStrategy

logger = get_logger(__name__)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="RoboRagazzi — Backtesting Engine",
    )
    parser.add_argument(
        "--pair",
        type=str,
        default="BTC/USDT:USDT",
        help="Trading pair (default: BTC/USDT:USDT)",
    )
    parser.add_argument(
        "--start",
        type=str,
        required=True,
        help="Start date (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--end",
        type=str,
        required=True,
        help="End date (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--strategy",
        type=str,
        default="rsi_1h",
        help="Strategy name (default: rsi_1h)",
    )
    parser.add_argument(
        "--balance",
        type=float,
        default=1000.0,
        help="Initial balance in USDT (default: 1000)",
    )
    parser.add_argument(
        "--risk-pct",
        type=float,
        default=1.0,
        help="Risk per trade %% (default: 1.0)",
    )
    parser.add_argument(
        "--warmup",
        type=int,
        default=200,
        help="Warmup candles per TF before start (default: 200)",
    )
    return parser.parse_args()


def build_strategy(name: str, pair: str) -> RSI1HStrategy:
    """Build a strategy instance from config or defaults."""
    cfg = get_config()

    if name == "rsi_1h":
        rsi_cfg = cfg.strategies.rsi_1h
        if rsi_cfg:
            config = rsi_cfg.as_dict()
        else:
            config = {
                "pairs": [pair],
                "rsi_period": 14,
                "overbought_level": 70.0,
                "oversold_level": 30.0,
                "invalidation_lookback": 3,
            }

        strategy = RSI1HStrategy(config)
        # Ensure the backtest pair is included
        if pair not in strategy.pairs:
            strategy.pairs.append(pair)
        return strategy

    raise ValueError(f"Unknown strategy: {name}")


async def run_backtest(args: argparse.Namespace) -> None:
    """Execute the backtest."""
    setup_logging(level="INFO")

    start = datetime.strptime(args.start, "%Y-%m-%d")
    end = datetime.strptime(args.end, "%Y-%m-%d")

    logger.info(f"Starting backtest: {args.strategy} on {args.pair}")
    logger.info(f"Period: {start.date()} → {end.date()}")
    logger.info(f"Balance: ${args.balance:,.2f} | Risk: {args.risk_pct}%")

    # Build strategy
    strategy = build_strategy(args.strategy, args.pair)

    # Connect to exchange for historical data (read-only, public API)
    adapter = BybitAdapter(
        api_key=os.getenv("BYBIT_API_KEY", ""),
        api_secret=os.getenv("BYBIT_API_SECRET", ""),
        market_type="linear",
        sandbox=False,
    )
    await adapter.connect()

    try:
        # Load historical candles
        data_feed = BacktestDataFeed(adapter)
        timeframes = ["5m", "1h"]

        candles_by_tf = await data_feed.load_multi_tf(
            pair=args.pair,
            timeframes=timeframes,
            start=start,
            end=end,
            warmup_candles=args.warmup,
        )

        # Build backtest engine with config
        cfg = get_config()
        exec_cfg = cfg.execution
        mss_cfg = cfg.mss
        rsi_cfg = cfg.strategies.rsi_1h

        engine = BacktestEngine(
            strategy=strategy,
            initial_balance=args.balance,
            risk_pct=args.risk_pct,
            warmup_candles=args.warmup,
            mss_timeout=(
                rsi_cfg.get("mss_timeout_candles_5m", 48)
                if rsi_cfg
                else 48
            ),
            swing_lookback=(
                mss_cfg.get("swing_lookback", 5) if mss_cfg else 5
            ),
            partial_exit_pct=(
                exec_cfg.get("partial_exit_pct", 0.70)
                if exec_cfg
                else 0.70
            ),
            final_target_rr=(
                exec_cfg.get("final_target_rr", 3.0) if exec_cfg else 3.0
            ),
        )

        # Run backtest
        result = await engine.run(
            pair=args.pair,
            start=start,
            end=end,
            candles_5m=candles_by_tf.get("5m", []),
            candles_1h=candles_by_tf.get("1h", []),
        )

        # Print results
        BacktestReporter.print_summary(result)

    finally:
        await adapter.disconnect()


def main() -> None:
    args = parse_args()
    asyncio.run(run_backtest(args))


if __name__ == "__main__":
    main()
