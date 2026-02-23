"""
RoboRagazzi — Backtest Result

Dataclasses for individual trades and aggregate backtest metrics.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, List, Optional


@dataclass
class BacktestEvent:
    """An event captured during backtest replay for chart display."""

    event_type: str
    timestamp: datetime
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class BacktestTrade:
    """A single completed trade in the backtest."""

    pair: str
    direction: str
    strategy: str
    entry_price: float
    exit_price: float
    size: float
    pnl: float
    pnl_pct: float
    entry_time: Optional[datetime]
    exit_time: Optional[datetime]
    duration: Optional[timedelta]
    close_reason: str
    partial_hit: bool
    stop_price: float = 0.0
    partial_target: float = 0.0
    final_target: float = 0.0
    # Fibonacci data for chart visualization
    swing_high: float = 0.0
    swing_low: float = 0.0
    fib_50: float = 0.0
    fib_618: float = 0.0
    fib_705: float = 0.0


@dataclass
class BacktestResult:
    """Complete backtest results with metrics and trade list."""

    # ── Configuration ─────────────────────────────────────────────
    pair: str
    strategy: str
    start_date: datetime
    end_date: datetime
    initial_balance: float

    # ── Summary metrics ───────────────────────────────────────────
    final_balance: float = 0.0
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    total_pnl: float = 0.0
    total_return_pct: float = 0.0
    profit_factor: float = 0.0
    max_drawdown: float = 0.0
    max_drawdown_pct: float = 0.0
    sharpe_ratio: float = 0.0
    avg_trade_pnl: float = 0.0
    avg_win: float = 0.0
    avg_loss: float = 0.0
    best_trade: float = 0.0
    worst_trade: float = 0.0
    avg_duration: Optional[timedelta] = None

    # ── Detailed data ─────────────────────────────────────────────
    trades: List[BacktestTrade] = field(default_factory=list)
    equity_curve: List[float] = field(default_factory=list)

    # ── Candle stats ──────────────────────────────────────────────
    total_candles: int = 0

    # ── Open positions at end ─────────────────────────────────────
    open_positions: int = 0

    # ── Events captured during backtest (signals, MSS, etc) ───────
    events: List[BacktestEvent] = field(default_factory=list)

    @classmethod
    def compute(
        cls,
        trades: List[BacktestTrade],
        initial_balance: float,
        pair: str,
        strategy: str,
        start_date: datetime,
        end_date: datetime,
        total_candles: int = 0,
        open_positions: int = 0,
    ) -> "BacktestResult":
        """Compute all metrics from a list of completed trades."""
        result = cls(
            pair=pair,
            strategy=strategy,
            start_date=start_date,
            end_date=end_date,
            initial_balance=initial_balance,
            total_candles=total_candles,
            open_positions=open_positions,
        )

        if not trades:
            result.final_balance = initial_balance
            return result

        result.trades = trades
        pnls = [t.pnl for t in trades]

        # ── Basic counts ──────────────────────────────────────────
        result.total_trades = len(trades)
        result.wins = sum(1 for p in pnls if p > 0)
        result.losses = sum(1 for p in pnls if p <= 0)
        result.win_rate = (
            result.wins / result.total_trades * 100
            if result.total_trades
            else 0.0
        )

        # ── PnL ───────────────────────────────────────────────────
        result.total_pnl = round(sum(pnls), 2)
        result.final_balance = round(initial_balance + result.total_pnl, 2)
        result.total_return_pct = round(
            result.total_pnl / initial_balance * 100
            if initial_balance
            else 0.0,
            2,
        )
        result.avg_trade_pnl = round(
            result.total_pnl / result.total_trades
            if result.total_trades
            else 0.0,
            2,
        )

        # ── Win/Loss averages ─────────────────────────────────────
        wins_pnl = [p for p in pnls if p > 0]
        losses_pnl = [p for p in pnls if p <= 0]
        result.avg_win = round(
            sum(wins_pnl) / len(wins_pnl) if wins_pnl else 0.0, 2,
        )
        result.avg_loss = round(
            sum(losses_pnl) / len(losses_pnl) if losses_pnl else 0.0, 2,
        )
        result.best_trade = round(max(pnls), 2)
        result.worst_trade = round(min(pnls), 2)

        # ── Profit factor ─────────────────────────────────────────
        gross_profit = sum(wins_pnl) if wins_pnl else 0.0
        gross_loss = abs(sum(losses_pnl)) if losses_pnl else 0.0
        result.profit_factor = round(
            gross_profit / gross_loss if gross_loss > 0 else float("inf"),
            2,
        )

        # ── Equity curve & drawdown ───────────────────────────────
        equity = initial_balance
        peak = initial_balance
        max_dd = 0.0
        max_dd_pct = 0.0
        curve = [initial_balance]

        for p in pnls:
            equity += p
            curve.append(round(equity, 2))
            if equity > peak:
                peak = equity
            dd = peak - equity
            dd_pct = (dd / peak * 100) if peak > 0 else 0.0
            if dd > max_dd:
                max_dd = dd
            if dd_pct > max_dd_pct:
                max_dd_pct = dd_pct

        result.equity_curve = curve
        result.max_drawdown = round(max_dd, 2)
        result.max_drawdown_pct = round(max_dd_pct, 2)

        # ── Sharpe ratio (annualized, simplified) ─────────────────
        if len(pnls) >= 2:
            mean_pnl = result.avg_trade_pnl
            variance = sum((p - mean_pnl) ** 2 for p in pnls) / (
                len(pnls) - 1
            )
            std = math.sqrt(variance) if variance > 0 else 0.0
            result.sharpe_ratio = round(
                (mean_pnl / std * math.sqrt(252)) if std > 0 else 0.0,
                2,
            )

        # ── Average duration ──────────────────────────────────────
        durations = [t.duration for t in trades if t.duration is not None]
        if durations:
            total_secs = sum(d.total_seconds() for d in durations)
            result.avg_duration = timedelta(
                seconds=int(total_secs / len(durations)),
            )

        return result
