"""
Tests for RoboRagazzi — Backtesting Engine

Tests cover:
  - BacktestResult.compute() with various trade scenarios
  - BacktestDataFeed.interleave_candles() ordering
  - BacktestEngine with synthetic candle data
  - BacktestReporter output formatting
  - Edge cases (no trades, single trade, all wins, all losses)
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

import pytest

from robo.backtesting.data_feed import BacktestDataFeed
from robo.backtesting.engine import BacktestEngine
from robo.backtesting.reporter import BacktestReporter
from robo.backtesting.result import BacktestResult, BacktestTrade
from robo.market_data.ohlcv_store import CandleData


# ── Helpers ───────────────────────────────────────────────────────

def make_trade(
    pnl: float,
    direction: str = "long",
    entry: float = 50000.0,
    reason: str = "final_tp",
    partial: bool = False,
    minutes: int = 120,
) -> BacktestTrade:
    """Create a BacktestTrade for testing."""
    t0 = datetime(2025, 6, 1, 12, 0)
    t1 = t0 + timedelta(minutes=minutes)

    if direction == "long":
        exit_price = entry + (pnl / 0.01)
    else:
        exit_price = entry - (pnl / 0.01)

    return BacktestTrade(
        pair="BTC/USDT:USDT",
        direction=direction,
        strategy="rsi_1h",
        entry_price=entry,
        exit_price=exit_price,
        size=0.01,
        pnl=pnl,
        pnl_pct=pnl / (entry * 0.01) * 100,
        entry_time=t0,
        exit_time=t1,
        duration=t1 - t0,
        close_reason=reason,
        partial_hit=partial,
    )


def make_candle(
    ts: datetime,
    o: float = 50000,
    h: float = 50100,
    l: float = 49900,
    c: float = 50050,
    v: float = 100.0,
) -> CandleData:
    """Create a CandleData for testing."""
    return CandleData(
        timestamp=ts,
        open=o,
        high=h,
        low=l,
        close=c,
        volume=v,
    )


# ══════════════════════════════════════════════════════════════════
#  BacktestResult — Metrics Computation
# ══════════════════════════════════════════════════════════════════


class TestBacktestResultEmpty:
    """BacktestResult with no trades."""

    def test_no_trades_returns_initial_balance(self):
        result = BacktestResult.compute(
            trades=[],
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 12, 31),
        )
        assert result.total_trades == 0
        assert result.final_balance == 1000.0
        assert result.win_rate == 0.0
        assert result.total_pnl == 0.0

    def test_no_trades_equity_curve_empty(self):
        result = BacktestResult.compute(
            trades=[],
            initial_balance=500.0,
            pair="ETH/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 6, 30),
        )
        assert result.equity_curve == []


class TestBacktestResultMetrics:
    """BacktestResult with various trade scenarios."""

    def test_single_winning_trade(self):
        trades = [make_trade(pnl=50.0)]
        result = BacktestResult.compute(
            trades=trades,
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 12, 31),
        )
        assert result.total_trades == 1
        assert result.wins == 1
        assert result.losses == 0
        assert result.win_rate == 100.0
        assert result.total_pnl == 50.0
        assert result.final_balance == 1050.0
        assert result.profit_factor == float("inf")
        assert result.max_drawdown == 0.0

    def test_single_losing_trade(self):
        trades = [make_trade(pnl=-30.0, reason="stop")]
        result = BacktestResult.compute(
            trades=trades,
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 12, 31),
        )
        assert result.total_trades == 1
        assert result.wins == 0
        assert result.losses == 1
        assert result.win_rate == 0.0
        assert result.total_pnl == -30.0
        assert result.final_balance == 970.0
        assert result.max_drawdown == 30.0

    def test_mixed_trades_metrics(self):
        trades = [
            make_trade(pnl=100.0),
            make_trade(pnl=-40.0, reason="stop"),
            make_trade(pnl=60.0),
            make_trade(pnl=-20.0, reason="stop"),
        ]
        result = BacktestResult.compute(
            trades=trades,
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 12, 31),
        )
        assert result.total_trades == 4
        assert result.wins == 2
        assert result.losses == 2
        assert result.win_rate == 50.0
        assert result.total_pnl == 100.0  # 100 - 40 + 60 - 20
        assert result.final_balance == 1100.0

        # Profit factor = 160 / 60 ≈ 2.67
        assert result.profit_factor == pytest.approx(2.67, abs=0.01)

    def test_equity_curve_correct_length(self):
        trades = [
            make_trade(pnl=10.0),
            make_trade(pnl=-5.0, reason="stop"),
            make_trade(pnl=20.0),
        ]
        result = BacktestResult.compute(
            trades=trades,
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 6, 30),
        )
        # Curve: initial + one point per trade
        assert len(result.equity_curve) == 4
        assert result.equity_curve[0] == 1000.0
        assert result.equity_curve[-1] == 1025.0

    def test_max_drawdown_calculation(self):
        trades = [
            make_trade(pnl=100.0),
            make_trade(pnl=-50.0, reason="stop"),
            make_trade(pnl=-30.0, reason="stop"),
            make_trade(pnl=200.0),
        ]
        result = BacktestResult.compute(
            trades=trades,
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 12, 31),
        )
        # Equity: 1000 → 1100 (peak) → 1050 → 1020 → 1220
        # Max drawdown = 1100 - 1020 = 80
        assert result.max_drawdown == 80.0

    def test_sharpe_ratio_with_variance(self):
        trades = [
            make_trade(pnl=10.0),
            make_trade(pnl=-5.0, reason="stop"),
            make_trade(pnl=15.0),
        ]
        result = BacktestResult.compute(
            trades=trades,
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 6, 30),
        )
        # Should be non-zero and positive with positive avg pnl
        assert result.sharpe_ratio > 0

    def test_avg_duration(self):
        trades = [
            make_trade(pnl=10.0, minutes=60),
            make_trade(pnl=20.0, minutes=180),
        ]
        result = BacktestResult.compute(
            trades=trades,
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 6, 30),
        )
        assert result.avg_duration is not None
        # Average of 60min and 180min = 120min = 2h
        assert result.avg_duration.total_seconds() == 7200

    def test_return_pct(self):
        trades = [make_trade(pnl=50.0)]
        result = BacktestResult.compute(
            trades=trades,
            initial_balance=500.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 12, 31),
        )
        assert result.total_return_pct == 10.0  # 50/500 * 100

    def test_open_positions_tracked(self):
        result = BacktestResult.compute(
            trades=[],
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 12, 31),
            open_positions=2,
        )
        assert result.open_positions == 2


# ══════════════════════════════════════════════════════════════════
#  BacktestDataFeed — Candle Interleaving
# ══════════════════════════════════════════════════════════════════


class TestInterleaveCandles:
    """Test multi-TF candle interleaving."""

    def test_chronological_order(self):
        t0 = datetime(2025, 1, 1, 0, 0)
        t1 = datetime(2025, 1, 1, 0, 5)
        t2 = datetime(2025, 1, 1, 0, 10)

        candles = {
            "5m": [
                make_candle(t0),
                make_candle(t1),
                make_candle(t2),
            ],
        }

        stream = BacktestDataFeed.interleave_candles(candles)
        assert len(stream) == 3
        assert stream[0][1].timestamp == t0
        assert stream[1][1].timestamp == t1
        assert stream[2][1].timestamp == t2

    def test_lower_tf_before_higher_at_same_timestamp(self):
        """When 5m and 1h candles share a timestamp, 5m comes first."""
        t0 = datetime(2025, 1, 1, 1, 0)

        candles = {
            "5m": [make_candle(t0, c=50000)],
            "1h": [make_candle(t0, c=50100)],
        }

        stream = BacktestDataFeed.interleave_candles(candles)
        assert len(stream) == 2
        assert stream[0][0] == "5m"
        assert stream[1][0] == "1h"

    def test_interleave_mixed_timeframes(self):
        """5m and 1h candles interleave correctly."""
        t0 = datetime(2025, 1, 1, 0, 0)
        t1 = datetime(2025, 1, 1, 0, 5)
        t2 = datetime(2025, 1, 1, 0, 10)
        t3 = datetime(2025, 1, 1, 1, 0)

        candles = {
            "5m": [
                make_candle(t0),
                make_candle(t1),
                make_candle(t2),
                make_candle(t3),
            ],
            "1h": [
                make_candle(t0),
                make_candle(t3),
            ],
        }

        stream = BacktestDataFeed.interleave_candles(candles)
        assert len(stream) == 6

        # At t0: 5m (5min) then 1h (60min)
        assert stream[0] == ("5m", candles["5m"][0])
        assert stream[1] == ("1h", candles["1h"][0])

    def test_empty_input(self):
        stream = BacktestDataFeed.interleave_candles({})
        assert stream == []

    def test_single_candle(self):
        t0 = datetime(2025, 1, 1, 0, 0)
        candles = {"5m": [make_candle(t0)]}

        stream = BacktestDataFeed.interleave_candles(candles)
        assert len(stream) == 1
        assert stream[0][0] == "5m"


# ══════════════════════════════════════════════════════════════════
#  BacktestReporter — Output Formatting
# ══════════════════════════════════════════════════════════════════


class TestBacktestReporter:
    """Test report output generation."""

    def test_report_contains_strategy_info(self):
        result = BacktestResult.compute(
            trades=[make_trade(pnl=50.0)],
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 12, 31),
        )
        report = BacktestReporter.print_summary(result)
        assert "rsi_1h" in report
        assert "BTC/USDT:USDT" in report
        assert "BACKTEST RESULTS" in report

    def test_report_contains_metrics(self):
        trades = [
            make_trade(pnl=100.0),
            make_trade(pnl=-30.0, reason="stop"),
        ]
        result = BacktestResult.compute(
            trades=trades,
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 12, 31),
        )
        report = BacktestReporter.print_summary(result)
        assert "Win Rate" in report
        assert "Profit Factor" in report
        assert "Max Drawdown" in report
        assert "TRADE LOG" in report

    def test_report_no_trades(self):
        result = BacktestResult.compute(
            trades=[],
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 12, 31),
        )
        report = BacktestReporter.print_summary(result)
        assert "Total Trades:    0" in report
        # No trade log section
        assert "TRADE LOG" not in report

    def test_report_open_positions_warning(self):
        result = BacktestResult.compute(
            trades=[],
            initial_balance=1000.0,
            pair="BTC/USDT:USDT",
            strategy="rsi_1h",
            start_date=datetime(2025, 1, 1),
            end_date=datetime(2025, 12, 31),
            open_positions=2,
        )
        report = BacktestReporter.print_summary(result)
        assert "Open Positions: 2" in report


# ══════════════════════════════════════════════════════════════════
#  BacktestEngine — Pipeline Integration
# ══════════════════════════════════════════════════════════════════


class TestBacktestEngine:
    """Test the backtest engine with synthetic data."""

    def test_engine_requires_candles(self):
        """Engine raises ValueError if candles not provided."""
        from robo.strategies.rsi_1h.strategy import RSI1HStrategy

        strategy = RSI1HStrategy({
            "pairs": ["BTC/USDT:USDT"],
            "rsi_period": 14,
            "overbought_level": 70.0,
            "oversold_level": 30.0,
            "invalidation_lookback": 3,
        })
        engine = BacktestEngine(strategy=strategy)

        with pytest.raises(ValueError, match="Candles must be provided"):
            import asyncio
            asyncio.get_event_loop().run_until_complete(
                engine.run(
                    pair="BTC/USDT:USDT",
                    start=datetime(2025, 1, 1),
                    end=datetime(2025, 12, 31),
                )
            )

    @pytest.mark.asyncio
    async def test_engine_no_signals_no_trades(self):
        """Engine with flat price data produces no trades."""
        from robo.strategies.rsi_1h.strategy import RSI1HStrategy

        strategy = RSI1HStrategy({
            "pairs": ["BTC/USDT:USDT"],
            "rsi_period": 14,
            "overbought_level": 70.0,
            "oversold_level": 30.0,
            "invalidation_lookback": 3,
        })

        # Generate flat candles — RSI stays ~50, no signals fire.
        # Use minimal data: 20 warmup 1h + 5 replay 1h = 25 total.
        base = datetime(2025, 1, 1)
        warmup_start = base - timedelta(hours=20)

        candles_1h: list[CandleData] = []
        candles_5m: list[CandleData] = []

        # 25 1h candles with flat price ± tiny variance
        for i in range(25):
            ts = warmup_start + timedelta(hours=i)
            price = 50000.0 + (i % 3) * 10
            candles_1h.append(CandleData(
                timestamp=ts,
                open=price,
                high=price + 20,
                low=price - 20,
                close=price + 5,
                volume=100.0,
            ))

        # Corresponding 5m candles (12 per 1h = 300 total)
        for i in range(25 * 12):
            ts = warmup_start + timedelta(minutes=i * 5)
            price = 50000.0 + (i % 36)
            candles_5m.append(CandleData(
                timestamp=ts,
                open=price,
                high=price + 5,
                low=price - 5,
                close=price + 2,
                volume=10.0,
            ))

        engine = BacktestEngine(strategy=strategy, initial_balance=1000.0)
        result = await engine.run(
            pair="BTC/USDT:USDT",
            start=base,
            end=base + timedelta(hours=5),
            candles_5m=candles_5m,
            candles_1h=candles_1h,
        )

        assert result.total_trades == 0
        assert result.final_balance == 1000.0
        assert result.total_candles > 0

    @pytest.mark.asyncio
    async def test_engine_drain_queue_empty(self):
        """Drain queue on empty bus does nothing."""
        from robo.core.event_bus import EventBus

        bus = EventBus()
        await BacktestEngine._drain_queue(bus)
        # No error, queue was already empty

    @pytest.mark.asyncio
    async def test_drain_queue_processes_events(self):
        """Drain queue processes all enqueued events."""
        from robo.core.event_bus import EventBus
        from robo.core.events import EventType

        bus = EventBus()
        received = []

        async def handler(payload):
            received.append(payload)

        bus.subscribe(EventType.HEARTBEAT, handler)

        # Enqueue events
        await bus.publish(EventType.HEARTBEAT, "test1")
        await bus.publish(EventType.HEARTBEAT, "test2")

        assert bus.queue_size == 2
        await BacktestEngine._drain_queue(bus)
        assert bus.queue_size == 0
        assert received == ["test1", "test2"]


class TestPositionsToTrades:
    """Test position → trade conversion."""

    def test_converts_long_position(self):
        from robo.core.events import Direction
        from robo.execution.position_tracker import Position

        pos = Position(
            position_id="test_1",
            pair="BTC/USDT:USDT",
            direction=Direction.LONG,
            strategy_name="rsi_1h",
            filled_size=0.01,
            avg_entry_price=50000.0,
            realized_pnl=50.0,
            status="closed",
            opened_at=datetime(2025, 6, 1, 12, 0),
            closed_at=datetime(2025, 6, 1, 14, 0),
            close_reason="final_tp",
            partial_hit=True,
        )

        trades = BacktestEngine._positions_to_trades([pos])
        assert len(trades) == 1

        t = trades[0]
        assert t.pair == "BTC/USDT:USDT"
        assert t.direction == "long"
        assert t.entry_price == 50000.0
        # exit = 50000 + 50/0.01 = 55000
        assert t.exit_price == 55000.0
        assert t.pnl == 50.0
        assert t.close_reason == "final_tp"
        assert t.partial_hit is True
        assert t.duration == timedelta(hours=2)

    def test_converts_short_position(self):
        from robo.core.events import Direction
        from robo.execution.position_tracker import Position

        pos = Position(
            position_id="test_2",
            pair="ETH/USDT:USDT",
            direction=Direction.SHORT,
            strategy_name="rsi_1h",
            filled_size=1.0,
            avg_entry_price=3000.0,
            realized_pnl=100.0,
            status="closed",
            opened_at=datetime(2025, 6, 1, 12, 0),
            closed_at=datetime(2025, 6, 2, 12, 0),
            close_reason="stop",
        )

        trades = BacktestEngine._positions_to_trades([pos])
        assert len(trades) == 1

        t = trades[0]
        assert t.direction == "short"
        # SHORT: exit = 3000 - 100/1.0 = 2900
        assert t.exit_price == 2900.0
        assert t.pnl == 100.0
