"""
RoboRagazzi — Backtest Reporter

Formats backtest results for console output with a clean,
professional layout showing all key metrics and trade log.
"""
from __future__ import annotations

from robo.backtesting.result import BacktestResult


class BacktestReporter:
    """Formats and prints backtest results to the console."""

    @staticmethod
    def print_summary(result: BacktestResult) -> str:
        """
        Generate and print a formatted summary.

        Returns the report string for testing or logging.
        """
        lines: list[str] = []

        lines.append("")
        lines.append("=" * 62)
        lines.append("  BACKTEST RESULTS — RoboRagazzi")
        lines.append("=" * 62)
        lines.append("")
        lines.append(f"  Strategy:        {result.strategy}")
        lines.append(f"  Pair:            {result.pair}")
        lines.append(
            f"  Period:          {result.start_date.date()} → "
            f"{result.end_date.date()}"
        )
        lines.append(f"  Candles:         {result.total_candles:,}")
        lines.append("")

        # ── Performance ───────────────────────────────────────────
        lines.append("─" * 62)
        lines.append("  PERFORMANCE")
        lines.append("─" * 62)
        lines.append(
            f"  Initial Balance: ${result.initial_balance:,.2f}"
        )
        lines.append(
            f"  Final Balance:   ${result.final_balance:,.2f}"
        )
        lines.append(
            f"  Total PnL:       ${result.total_pnl:+,.2f} "
            f"({result.total_return_pct:+.2f}%)"
        )
        lines.append("")

        lines.append(f"  Total Trades:    {result.total_trades}")
        lines.append(f"  Wins:            {result.wins}")
        lines.append(f"  Losses:          {result.losses}")
        lines.append(f"  Win Rate:        {result.win_rate:.1f}%")
        lines.append("")

        # ── Risk metrics ──────────────────────────────────────────
        pf_str = (
            f"{result.profit_factor:.2f}"
            if result.profit_factor != float("inf")
            else "∞"
        )
        lines.append(f"  Profit Factor:   {pf_str}")
        lines.append(f"  Sharpe Ratio:    {result.sharpe_ratio:.2f}")
        lines.append(
            f"  Max Drawdown:    ${result.max_drawdown:,.2f} "
            f"({result.max_drawdown_pct:.2f}%)"
        )
        lines.append("")

        # ── Trade averages ────────────────────────────────────────
        lines.append(f"  Avg Trade PnL:   ${result.avg_trade_pnl:+,.2f}")
        lines.append(f"  Avg Win:         ${result.avg_win:+,.2f}")
        lines.append(f"  Avg Loss:        ${result.avg_loss:+,.2f}")
        lines.append(f"  Best Trade:      ${result.best_trade:+,.2f}")
        lines.append(f"  Worst Trade:     ${result.worst_trade:+,.2f}")

        # Duration
        if result.avg_duration:
            total_secs = result.avg_duration.total_seconds()
            if total_secs >= 86400:
                days = total_secs / 86400
                lines.append(f"  Avg Duration:    {days:.1f}d")
            else:
                hours = total_secs / 3600
                lines.append(f"  Avg Duration:    {hours:.1f}h")

        # Open positions
        if result.open_positions > 0:
            lines.append("")
            lines.append(
                f"  ⚠ Open Positions: {result.open_positions} "
                f"(not included in metrics)"
            )

        # ── Trade log ─────────────────────────────────────────────
        if result.trades:
            lines.append("")
            lines.append("─" * 62)
            lines.append("  TRADE LOG")
            lines.append("─" * 62)
            lines.append(
                f"  {'#':>3} │ {'Dir':<5} │ {'Entry':>10} │ "
                f"{'Exit':>10} │ {'PnL':>10} │ {'Reason':<12}"
            )
            lines.append(
                f"  {'─' * 3}─┼─{'─' * 5}─┼─{'─' * 10}─┼─"
                f"{'─' * 10}─┼─{'─' * 10}─┼─{'─' * 12}"
            )

            for i, t in enumerate(result.trades, 1):
                pnl_str = f"${t.pnl:>+9.2f}"
                lines.append(
                    f"  {i:>3} │ {t.direction:<5} │ "
                    f"{t.entry_price:>10.2f} │ {t.exit_price:>10.2f} │ "
                    f"{pnl_str:>10} │ {t.close_reason:<12}"
                )

        lines.append("")
        lines.append("=" * 62)
        lines.append("")

        report = "\n".join(lines)
        print(report)
        return report
