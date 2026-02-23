"""
RoboRagazzi — BTC/USDT 1-Year Backtest Runner

Fetches historical data from Bybit, runs the full backtest through
the event-driven pipeline, and generates an interactive HTML report
with candlestick charts, RSI sub-chart, trade markers, equity curve,
and a comprehensive metrics summary.

Supports four entry modes:
  - scaled        : RSI 1H, 3 entries (20%@50%, 40%@61.8%, 40%@70.5%)
  - single_618    : RSI 1H, 100% @ 61.8%, single TP @ swing
  - scaled_15m    : RSI 15m, same scaled entries
  - single_618_15m: RSI 15m, same single entry

Usage:
    python backtest_btc.py                          # runs all 4 modes
    python backtest_btc.py scaled                   # original only
    python backtest_btc.py scaled_15m single_618_15m  # 15m modes only
"""
from __future__ import annotations

import asyncio
import io
import os
import pickle
import sys

# Force UTF-8 stdout on Windows to support box-drawing / unicode chars
if sys.stdout.encoding != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
import time
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path
from typing import List

from robo.backtesting.data_feed import BacktestDataFeed
from robo.backtesting.engine import BacktestEngine
from robo.backtesting.html_report import generate_html_report
from robo.backtesting.reporter import BacktestReporter
from robo.backtesting.result import BacktestResult
from robo.exchanges.cex.bybit_adapter import BybitAdapter
from robo.strategies.rsi_1h.strategy import RSI1HStrategy
from robo.strategies.rsi_15m.strategy import RSI15mStrategy

CACHE_DIR = Path("cache")


MODE_LABELS = {
    "scaled": "Scaled 1H (3 entries: 20%@50%, 40%@61.8%, 40%@70.5%)",
    "single_618": "Single 1H (100% @ 61.8%, TP @ swing ~1.618R)",
    "scaled_15m": "Scaled 15m (3 entries: 20%@50%, 40%@61.8%, 40%@70.5%)",
    "single_618_15m": "Single 15m (100% @ 61.8%, TP @ swing ~1.618R)",
}


async def run_mode(
    mode: str,
    pair: str,
    initial_balance: float,
    risk_pct: float,
    rsi_period: int,
    warmup_candles: int,
    start: datetime,
    end: datetime,
    candles_5m: list,
    candles_1h: list,
    candles_15m: list | None = None,
) -> BacktestResult:
    """Run a single backtest with the given entry mode."""
    # Determine strategy and entry_mode based on mode string
    is_15m = mode.endswith("_15m")
    entry_mode = mode.replace("_15m", "") if is_15m else mode

    if is_15m:
        strategy = RSI15mStrategy({
            "pairs": [pair],
            "rsi_period": rsi_period,
        })
    else:
        strategy = RSI1HStrategy({
            "pairs": [pair],
            "rsi_period": rsi_period,
        })

    engine = BacktestEngine(
        strategy=strategy,
        initial_balance=initial_balance,
        risk_pct=risk_pct,
        warmup_candles=warmup_candles,
        entry_mode=entry_mode,
    )

    extra = {"15m": candles_15m} if candles_15m else None

    return await engine.run(
        pair=pair,
        start=start,
        end=end,
        candles_5m=candles_5m,
        candles_1h=candles_1h,
        extra_candles=extra,
    )


def print_comparison(results: dict[str, BacktestResult]) -> None:
    """Print a side-by-side comparison table of backtest results."""
    if len(results) < 2:
        return

    modes = list(results.keys())
    print()
    print("=" * 72)
    print("  STRATEGY COMPARISON")
    print("=" * 72)

    # Header
    col_w = 18
    header = f"  {'Metric':<25}"
    for mode in modes:
        label = mode.upper()
        header += f" {label:>{col_w}}"
    print(header)
    print("  " + "-" * (25 + (col_w + 1) * len(modes)))

    # Rows
    rows = [
        ("Total Trades", lambda r: f"{r.total_trades}"),
        ("Win Rate", lambda r: f"{r.win_rate:.1f}%"),
        ("Profit Factor", lambda r: f"{r.profit_factor:.2f}"),
        ("Net PnL", lambda r: f"${r.total_pnl:+,.2f}"),
        ("Return %", lambda r: f"{r.total_return_pct:+.2f}%"),
        ("Sharpe Ratio", lambda r: f"{r.sharpe_ratio:.2f}"),
        ("Max Drawdown", lambda r: f"{r.max_drawdown_pct:.2f}%"),
        ("Avg Win", lambda r: f"${r.avg_win:+,.2f}"),
        ("Avg Loss", lambda r: f"${r.avg_loss:+,.2f}"),
        ("Best Trade", lambda r: f"${r.best_trade:+,.2f}"),
        ("Worst Trade", lambda r: f"${r.worst_trade:+,.2f}"),
        ("Open Positions", lambda r: f"{r.open_positions}"),
    ]

    for label, fn in rows:
        row = f"  {label:<25}"
        for mode in modes:
            row += f" {fn(results[mode]):>{col_w}}"
        print(row)

    print("=" * 72)
    print()


async def main() -> None:
    # ── Parse CLI args ────────────────────────────────────────────
    args = sys.argv[1:]
    valid_modes = ["scaled", "single_618", "scaled_15m", "single_618_15m"]

    if args:
        modes_to_run = [m for m in args if m in valid_modes]
        if not modes_to_run:
            print(f"Unknown mode(s): {args}")
            print(f"Valid modes: {valid_modes}")
            return
    else:
        modes_to_run = valid_modes  # run both by default

    # ── Configuration ─────────────────────────────────────────────
    pair = "BTC/USDT:USDT"
    initial_balance = 10_000.0
    risk_pct = 1.0
    rsi_period = 14
    warmup_candles = 200

    # 1 year ending now (rounded to hour)
    end = datetime.utcnow().replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=365)

    has_15m = any(m.endswith("_15m") for m in modes_to_run)
    strategy_label = "RSI 1H" + (" + 15m" if has_15m else "")

    print()
    print("=" * 62)
    print("  RoboRagazzi — Backtest Runner")
    print("=" * 62)
    print(f"  Pair:            {pair}")
    print(f"  Period:          {start.date()} → {end.date()} (1 year)")
    print(f"  Initial Budget:  ${initial_balance:,.2f}")
    print(f"  Risk per trade:  {risk_pct}%")
    print(f"  Strategy:        {strategy_label} (period={rsi_period})")
    print(f"  Mode(s):         {', '.join(modes_to_run)}")
    print("=" * 62)
    print()

    t0 = time.time()

    # ── 1. Load historical candles (cached or from Bybit) ─────────
    CACHE_DIR.mkdir(exist_ok=True)
    safe_pair = pair.replace('/', '_').replace(':', '_')

    # Determine which timeframes to load
    timeframes_needed = ["5m", "1h"]
    if has_15m:
        timeframes_needed.append("15m")
    tf_suffix = "_".join(sorted(timeframes_needed))

    cache_key = f"{safe_pair}_{start.strftime('%Y%m%d')}_{end.strftime('%Y%m%d')}_{warmup_candles}_{tf_suffix}"
    cache_file = CACHE_DIR / f"candles_{cache_key}.pkl"

    candles_15m = None

    if cache_file.exists():
        print(f"[1/4] Loading cached candles from {cache_file.name}...")
        with open(cache_file, "rb") as f:
            cached = pickle.load(f)
        candles_5m = cached["5m"]
        candles_1h = cached["1h"]
        candles_15m = cached.get("15m")
        load_time = time.time() - t0
        print(f"       Loaded in {load_time:.1f}s (from cache)")
        print(f"       5m: {len(candles_5m):,} candles")
        if candles_15m:
            print(f"       15m: {len(candles_15m):,} candles")
        print(f"       1h: {len(candles_1h):,} candles")
        print()
    else:
        print("[1/4] Fetching candles from Bybit (first run — will cache)...")
        print(f"       5m: ~{365*24*12:,} candles + {warmup_candles} warmup")
        if has_15m:
            print(f"       15m: ~{365*24*4:,} candles + {warmup_candles} warmup")
        print(f"       1h: ~{365*24:,} candles + {warmup_candles} warmup")
        print()

        adapter = BybitAdapter()
        try:
            await adapter.connect()
        except Exception as e:
            print(f"\n  ERROR: Could not connect to Bybit: {e}")
            print("  Check your internet connection and try again.")
            return

        feed = BacktestDataFeed(adapter)
        try:
            candle_data = await feed.load_multi_tf(
                pair=pair,
                timeframes=timeframes_needed,
                start=start,
                end=end,
                warmup_candles=warmup_candles,
            )
        except Exception as e:
            print(f"\n  ERROR loading candles: {e}")
            await adapter.disconnect()
            return

        candles_5m = candle_data["5m"]
        candles_1h = candle_data["1h"]
        if has_15m:
            candles_15m = candle_data["15m"]

        await adapter.disconnect()

        # Save to cache
        cache_data = {"5m": candles_5m, "1h": candles_1h}
        if candles_15m:
            cache_data["15m"] = candles_15m
        with open(cache_file, "wb") as f:
            pickle.dump(cache_data, f)
        print(f"       Cached to {cache_file.name}")

        load_time = time.time() - t0
        print(f"       Loaded in {load_time:.1f}s")
        print(f"       5m: {len(candles_5m):,} candles")
        if candles_15m:
            print(f"       15m: {len(candles_15m):,} candles")
        print(f"       1h: {len(candles_1h):,} candles")
        print()

    # ── 2. Run backtest(s) ────────────────────────────────────────
    results: dict[str, BacktestResult] = {}

    for i, mode in enumerate(modes_to_run, 1):
        label = MODE_LABELS.get(mode, mode)
        step = f"[2.{i}/{len(modes_to_run)}]"
        print(f"{step} Running backtest: {label}...")
        t1 = time.time()

        result = await run_mode(
            mode=mode,
            pair=pair,
            initial_balance=initial_balance,
            risk_pct=risk_pct,
            rsi_period=rsi_period,
            warmup_candles=warmup_candles,
            start=start,
            end=end,
            candles_5m=candles_5m,
            candles_1h=candles_1h,
            candles_15m=candles_15m,
        )

        replay_time = time.time() - t1
        print(f"       Replay complete in {replay_time:.1f}s")
        print(f"       {result.total_trades} trades, "
              f"{result.open_positions} still open")
        print()

        results[mode] = result

    # ── 3. Generate reports ───────────────────────────────────────
    print("[3/3] Generating reports...")

    html_paths = []
    for mode, result in results.items():
        label = MODE_LABELS.get(mode, mode)
        print(f"\n  ── {label} ──")
        BacktestReporter.print_summary(result)

        suffix = f"_{mode}" if len(results) > 1 else ""
        html_path = generate_html_report(
            result=result,
            candles_5m=candles_5m,
            candles_1h=candles_1h,
            rsi_period=rsi_period,
            output_path=f"backtest_report{suffix}.html",
        )
        html_paths.append(html_path)

    # Side-by-side comparison (if both modes ran)
    if len(results) > 1:
        print_comparison(results)

    total_time = time.time() - t0
    print(f"\n  Total time: {total_time:.1f}s")
    for path in html_paths:
        print(f"  HTML report: {path}")
    print("  Opening in browser...")
    print()

    for path in html_paths:
        webbrowser.open(path)


if __name__ == "__main__":
    # Windows asyncio compatibility
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    asyncio.run(main())
