"""
RoboRagazzi — Backtest HTML Report Generator

Generates a self-contained interactive HTML report with:
  - TradingView Lightweight Charts (candlestick + markers)
  - Multi-timeframe selector (5m, 15m, 30m, 1h, 4h, 1d)
  - RSI sub-chart (synchronized)
  - Metrics summary panel
  - Equity curve
  - Trade log table
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Any, List

from robo.backtesting.result import BacktestResult
from robo.core.logger import get_logger
from robo.market_data.candle_aggregator import align_timestamp, aggregate_candles
from robo.market_data.ohlcv_store import CandleData
from robo.signals.mss_detector import find_all_swing_highs, find_all_swing_lows
from robo.signals.rsi_calculator import calculate_rsi

logger = get_logger(__name__)


def generate_html_report(
    result: BacktestResult,
    candles_5m: List[CandleData],
    candles_1h: List[CandleData],
    rsi_period: int = 14,
    output_path: str = "backtest_report.html",
) -> str:
    """
    Generate a self-contained HTML backtest report.

    Args:
        result: BacktestResult from the engine.
        candles_5m: All 5m candles (warmup + replay).
        candles_1h: All 1h candles (warmup + replay).
        rsi_period: RSI lookback period.
        output_path: Path to save the HTML file.

    Returns:
        The output file path.
    """
    # ── 1. Aggregate candles for multiple timeframes ──────────────
    candles_15m = aggregate_candles(candles_5m, "15m")
    candles_30m = aggregate_candles(candles_5m, "30m")
    candles_4h = aggregate_candles(candles_1h, "4h")
    candles_1d = aggregate_candles(candles_1h, "1d")

    all_tf: dict[str, List[CandleData]] = {
        "5m": candles_5m,
        "15m": candles_15m,
        "30m": candles_30m,
        "1h": candles_1h,
        "4h": candles_4h,
        "1d": candles_1d,
    }

    # ── 2. Convert candles to chart JSON ──────────────────────────
    chart_data: dict[str, list] = {}
    for tf, candles in all_tf.items():
        chart_data[tf] = [
            {
                "time": int(c.timestamp.timestamp()),
                "open": round(c.open, 2),
                "high": round(c.high, 2),
                "low": round(c.low, 2),
                "close": round(c.close, 2),
            }
            for c in candles
        ]

    # ── 3. Compute RSI for each timeframe ─────────────────────────
    rsi_data: dict[str, list] = {}
    for tf, candles in all_tf.items():
        if len(candles) < rsi_period + 2:
            rsi_data[tf] = []
            continue

        closes = [c.close for c in candles]
        rsi_values = calculate_rsi(closes, rsi_period)
        rsi_data[tf] = [
            {
                "time": int(candles[i].timestamp.timestamp()),
                "value": round(v, 2),
            }
            for i, v in enumerate(rsi_values)
            if not math.isnan(v)
        ]

    # ── 4. Convert trades to marker data ──────────────────────────
    trades_data = [
        {
            "entry_time": int(t.entry_time.timestamp()) if t.entry_time else 0,
            "exit_time": int(t.exit_time.timestamp()) if t.exit_time else 0,
            "direction": t.direction,
            "entry_price": t.entry_price,
            "exit_price": t.exit_price,
            "pnl": t.pnl,
            "pnl_pct": t.pnl_pct,
            "close_reason": t.close_reason,
            "partial_hit": t.partial_hit,
            "size": t.size,
            "stop_price": t.stop_price,
            "partial_target": t.partial_target,
            "final_target": t.final_target,
            "swing_high": t.swing_high,
            "swing_low": t.swing_low,
            "fib_50": t.fib_50,
            "fib_618": t.fib_618,
            "fib_705": t.fib_705,
        }
        for t in result.trades
    ]

    # ── 5. Convert events to marker data ──────────────────────────
    events_data = [
        {
            "type": e.event_type,
            "time": int(e.timestamp.timestamp()),
            "data": e.data,
        }
        for e in result.events
    ]

    # ── 6. Build metrics ──────────────────────────────────────────
    pf = result.profit_factor
    if pf == float("inf"):
        pf = 999.99

    avg_dur_str = ""
    if result.avg_duration:
        secs = result.avg_duration.total_seconds()
        if secs >= 86400:
            avg_dur_str = f"{secs / 86400:.1f}d"
        else:
            avg_dur_str = f"{secs / 3600:.1f}h"

    metrics = {
        "initial_balance": result.initial_balance,
        "final_balance": result.final_balance,
        "total_pnl": result.total_pnl,
        "total_return_pct": result.total_return_pct,
        "total_trades": result.total_trades,
        "wins": result.wins,
        "losses": result.losses,
        "win_rate": result.win_rate,
        "profit_factor": pf,
        "sharpe_ratio": result.sharpe_ratio,
        "max_drawdown": result.max_drawdown,
        "max_drawdown_pct": result.max_drawdown_pct,
        "avg_trade_pnl": result.avg_trade_pnl,
        "avg_win": result.avg_win,
        "avg_loss": result.avg_loss,
        "best_trade": result.best_trade,
        "worst_trade": result.worst_trade,
        "open_positions": result.open_positions,
        "avg_duration": avg_dur_str,
    }

    # ── 7. Build equity curve with timestamps ─────────────────────
    equity_curve = []
    if result.trades:
        balance = result.initial_balance
        equity_curve.append({
            "time": int(result.start_date.timestamp()),
            "value": round(balance, 2),
        })
        for t in result.trades:
            balance += t.pnl
            ts = int(t.exit_time.timestamp()) if t.exit_time else 0
            if ts:
                equity_curve.append({
                    "time": ts,
                    "value": round(balance, 2),
                })

    # ── 7b. Detect all swing highs / lows on 5m candles ────────
    swing_lookback = 5
    all_sh = find_all_swing_highs(candles_5m, swing_lookback)
    all_sl = find_all_swing_lows(candles_5m, swing_lookback)

    swing_highs_data = [
        {"time": int(candles_5m[idx].timestamp.timestamp()), "value": round(price, 2)}
        for idx, price in all_sh
    ]
    swing_lows_data = [
        {"time": int(candles_5m[idx].timestamp.timestamp()), "value": round(price, 2)}
        for idx, price in all_sl
    ]

    # ── 8. Assemble full data payload ─────────────────────────────
    report_data = {
        "candles": chart_data,
        "rsi": rsi_data,
        "trades": trades_data,
        "events": events_data,
        "metrics": metrics,
        "equity_curve": equity_curve,
        "pair": result.pair,
        "strategy": result.strategy,
        "start_date": result.start_date.strftime("%Y-%m-%d"),
        "end_date": result.end_date.strftime("%Y-%m-%d"),
        "swing_highs": swing_highs_data,
        "swing_lows": swing_lows_data,
    }

    data_json = json.dumps(report_data, separators=(",", ":"))

    # ── 9. Write HTML ─────────────────────────────────────────────
    html = _HTML_TEMPLATE.replace("__REPORT_DATA__", data_json)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    logger.info(f"HTML report saved to {output_path}")
    return output_path


# ══════════════════════════════════════════════════════════════════
#  HTML Template
# ══════════════════════════════════════════════════════════════════

_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>RoboRagazzi — Backtest Report</title>
<script src="https://unpkg.com/lightweight-charts@4.1.0/dist/lightweight-charts.standalone.production.js"></script>
<style>
:root {
  --bg: #0f1117;
  --card: #181a20;
  --border: #2a2d38;
  --text: #d1d4dc;
  --text-dim: #787b86;
  --green: #26a69a;
  --red: #ef5350;
  --blue: #2196f3;
  --orange: #ff9800;
  --accent: #7b61ff;
}
* { margin: 0; padding: 0; box-sizing: border-box; }
body {
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, monospace;
  background: var(--bg); color: var(--text);
  overflow-x: hidden;
}
.header {
  display: flex; align-items: center; justify-content: space-between;
  padding: 12px 20px; background: var(--card); border-bottom: 1px solid var(--border);
}
.header h1 { font-size: 16px; font-weight: 600; }
.header .info { font-size: 12px; color: var(--text-dim); }

/* Metrics */
.metrics-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
  gap: 8px; padding: 12px 20px; background: var(--card);
  border-bottom: 1px solid var(--border);
}
.metric-card {
  background: var(--bg); border-radius: 6px; padding: 10px 12px;
  border: 1px solid var(--border);
}
.metric-card .label { font-size: 10px; color: var(--text-dim); text-transform: uppercase; letter-spacing: 0.5px; }
.metric-card .value { font-size: 18px; font-weight: 700; margin-top: 2px; }
.metric-card .value.positive { color: var(--green); }
.metric-card .value.negative { color: var(--red); }

/* TF selector */
.tf-bar {
  display: flex; gap: 4px; padding: 8px 20px;
  background: var(--card); border-bottom: 1px solid var(--border);
}
.tf-btn {
  background: var(--bg); color: var(--text-dim); border: 1px solid var(--border);
  border-radius: 4px; padding: 4px 12px; font-size: 12px;
  cursor: pointer; transition: all 0.15s;
}
.tf-btn:hover { color: var(--text); border-color: var(--text-dim); }
.tf-btn.active { background: var(--accent); color: #fff; border-color: var(--accent); }

/* Charts */
.chart-section { position: relative; }
#main-chart { width: 100%; height: 480px; }
#rsi-chart { width: 100%; height: 160px; border-top: 1px solid var(--border); }

/* Equity */
.equity-section {
  border-top: 4px solid var(--border); padding: 12px 20px;
  background: var(--card);
}
.equity-section h2 { font-size: 13px; color: var(--text-dim); margin-bottom: 8px; }
#equity-chart { width: 100%; height: 180px; }

/* Trade log */
.trade-section {
  border-top: 4px solid var(--border); padding: 16px 20px;
  background: var(--card);
}
.trade-section h2 { font-size: 13px; color: var(--text-dim); margin-bottom: 10px; }
.trade-table {
  width: 100%; border-collapse: collapse; font-size: 12px;
}
.trade-table th {
  text-align: left; padding: 6px 8px; color: var(--text-dim);
  border-bottom: 1px solid var(--border); font-weight: 600;
  text-transform: uppercase; font-size: 10px; letter-spacing: 0.5px;
}
.trade-table td {
  padding: 6px 8px; border-bottom: 1px solid var(--border);
}
.trade-table tr:hover { background: rgba(255,255,255,0.03); }
.pnl-pos { color: var(--green); font-weight: 600; }
.pnl-neg { color: var(--red); font-weight: 600; }
.dir-long { color: var(--green); }
.dir-short { color: var(--red); }
.legend {
  display: flex; gap: 16px; padding: 4px 20px 8px; background: var(--card);
  font-size: 11px; color: var(--text-dim);
}
.legend span { display: flex; align-items: center; gap: 4px; }
.legend .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }

/* Trade popup overlay */
.trade-popup {
  display: none; position: absolute; z-index: 100;
  background: var(--card); border: 1px solid var(--border);
  border-radius: 8px; padding: 14px 18px; min-width: 280px;
  box-shadow: 0 8px 24px rgba(0,0,0,0.5); pointer-events: auto;
  font-size: 12px; line-height: 1.6; cursor: grab; user-select: none;
}
.trade-popup.dragging { cursor: grabbing; }
.trade-popup.visible { display: block; }
.trade-popup .popup-title {
  font-size: 13px; font-weight: 700; margin-bottom: 6px;
  display: flex; justify-content: space-between; align-items: center;
}
.trade-popup .popup-close {
  cursor: pointer; color: var(--text-dim); font-size: 16px;
  background: none; border: none; padding: 0 4px;
}
.trade-popup .popup-close:hover { color: var(--text); }
.trade-popup .popup-row { display: flex; justify-content: space-between; gap: 12px; }
.trade-popup .popup-label { color: var(--text-dim); }
.trade-popup .popup-val { font-weight: 600; }
.trade-popup .popup-divider { border-top: 1px solid var(--border); margin: 6px 0; }

/* Trade table navigation */
.trade-table tr { cursor: pointer; transition: background 0.12s; }
.trade-table tr:hover { background: rgba(123,97,255,0.08) !important; }
.trade-table tr.active-trade { background: rgba(123,97,255,0.15) !important; }
.trade-table .nav-link { color: var(--accent); text-decoration: none; font-weight: 600; }
.trade-table .nav-link:hover { text-decoration: underline; }
</style>
</head>
<body>

<div class="header">
  <h1>RoboRagazzi — Backtest Report</h1>
  <div class="info" id="header-info"></div>
</div>

<div class="metrics-grid" id="metrics-grid"></div>

<div class="tf-bar" id="tf-bar"></div>

<div class="legend">
  <span><span class="dot" style="background:#FFD700"></span> Entry</span>
  <span><span class="dot" style="background:#ef5350"></span> Stop Loss</span>
  <span><span class="dot" style="background:#26a69a"></span> Take Profit (partial)</span>
  <span><span class="dot" style="background:#00e676"></span> Take Profit (final)</span>
  <span><span class="dot" style="background:rgba(123,97,255,0.5)"></span> Fibonacci</span>
</div>

<div class="chart-section">
  <div id="main-chart"></div>
  <div class="trade-popup" id="trade-popup"></div>
  <div id="rsi-chart"></div>
</div>

<div class="equity-section">
  <h2>EQUITY CURVE</h2>
  <div id="equity-chart"></div>
</div>

<div class="trade-section">
  <h2>TRADE LOG</h2>
  <table class="trade-table" id="trade-table">
    <thead><tr>
      <th>#</th><th>Direction</th><th>Entry Price</th><th>Exit Price</th>
      <th>Size</th><th>PnL</th><th>PnL %</th><th>Reason</th>
      <th>Entry Time</th><th>Exit Time</th><th></th>
    </tr></thead>
    <tbody id="trade-body"></tbody>
  </table>
</div>

<script>
const D = __REPORT_DATA__;
const TFS = ["5m","15m","30m","1h","4h","1d"];
let currentTF = "1h";
let mainChart, mainSeries, rsiChart, rsiSeries, rsiLine70, rsiLine30;
let tradeLineSeries = [];  // track trade line series for cleanup
let swingLineSeries = [];  // track swing high/low lines for cleanup

// ── Init ─────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
  renderHeader();
  renderMetrics();
  renderTFBar();
  initCharts();
  renderEquity();
  renderTradeLog();
  switchTF("1h");
});

function renderHeader() {
  document.getElementById("header-info").textContent =
    `Strategy: ${D.strategy} | Pair: ${D.pair} | Period: ${D.start_date} → ${D.end_date}`;
}

function renderMetrics() {
  const m = D.metrics;
  const items = [
    { label: "Initial Balance", value: "$" + fmt(m.initial_balance), cls: "" },
    { label: "Final Balance", value: "$" + fmt(m.final_balance), cls: m.total_pnl >= 0 ? "positive" : "negative" },
    { label: "Total PnL", value: (m.total_pnl>=0?"+":"") + "$" + fmt(m.total_pnl), cls: m.total_pnl >= 0 ? "positive" : "negative" },
    { label: "Return", value: (m.total_return_pct>=0?"+":"") + m.total_return_pct.toFixed(2) + "%", cls: m.total_return_pct >= 0 ? "positive" : "negative" },
    { label: "Total Trades", value: m.total_trades, cls: "" },
    { label: "Win Rate", value: m.win_rate.toFixed(1) + "%", cls: m.win_rate >= 50 ? "positive" : "negative" },
    { label: "Profit Factor", value: m.profit_factor >= 999 ? "∞" : m.profit_factor.toFixed(2), cls: m.profit_factor >= 1 ? "positive" : "negative" },
    { label: "Sharpe Ratio", value: m.sharpe_ratio.toFixed(2), cls: m.sharpe_ratio >= 0 ? "positive" : "negative" },
    { label: "Max Drawdown", value: "$" + fmt(m.max_drawdown) + " (" + m.max_drawdown_pct.toFixed(1) + "%)", cls: "negative" },
    { label: "Avg Win", value: "$" + fmt(m.avg_win), cls: "positive" },
    { label: "Avg Loss", value: "$" + fmt(m.avg_loss), cls: "negative" },
    { label: "Best / Worst", value: "+$" + fmt(m.best_trade) + " / $" + fmt(m.worst_trade), cls: "" },
  ];
  const grid = document.getElementById("metrics-grid");
  items.forEach(it => {
    const card = document.createElement("div");
    card.className = "metric-card";
    card.innerHTML = `<div class="label">${it.label}</div><div class="value ${it.cls}">${it.value}</div>`;
    grid.appendChild(card);
  });
}

function renderTFBar() {
  const bar = document.getElementById("tf-bar");
  TFS.forEach(tf => {
    const btn = document.createElement("button");
    btn.className = "tf-btn" + (tf === currentTF ? " active" : "");
    btn.textContent = tf;
    btn.onclick = () => switchTF(tf);
    bar.appendChild(btn);
  });
}

// ── Charts ───────────────────────────────────────────────────
function initCharts() {
  const chartOpts = {
    layout: { background: { color: "#0f1117" }, textColor: "#d1d4dc" },
    grid: { vertLines: { color: "#1e222d" }, horzLines: { color: "#1e222d" } },
    crosshair: { mode: 0 },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#2a2d38" },
    rightPriceScale: { borderColor: "#2a2d38" },
  };

  // Main chart
  const mainEl = document.getElementById("main-chart");
  mainChart = LightweightCharts.createChart(mainEl, { ...chartOpts, width: mainEl.clientWidth, height: 480 });
  mainSeries = mainChart.addCandlestickSeries({
    upColor: "#26a69a", downColor: "#ef5350",
    borderUpColor: "#26a69a", borderDownColor: "#ef5350",
    wickUpColor: "#26a69a", wickDownColor: "#ef5350",
  });

  // RSI chart
  const rsiEl = document.getElementById("rsi-chart");
  rsiChart = LightweightCharts.createChart(rsiEl, {
    ...chartOpts, width: rsiEl.clientWidth, height: 160,
    rightPriceScale: { scaleMargins: { top: 0.1, bottom: 0.1 }, borderColor: "#2a2d38" },
  });
  rsiSeries = rsiChart.addLineSeries({ color: "#7b61ff", lineWidth: 1.5, priceFormat: { type: "custom", formatter: v => v.toFixed(1) } });
  // Overbought/oversold lines
  rsiLine70 = rsiChart.addLineSeries({ color: "rgba(239,83,80,0.3)", lineWidth: 1, lineStyle: 2, priceFormat: { type: "custom", formatter: () => "70" } });
  rsiLine30 = rsiChart.addLineSeries({ color: "rgba(38,166,154,0.3)", lineWidth: 1, lineStyle: 2, priceFormat: { type: "custom", formatter: () => "30" } });

  // Sync time scales
  mainChart.timeScale().subscribeVisibleLogicalRangeChange(range => {
    if (range) rsiChart.timeScale().setVisibleLogicalRange(range);
  });
  rsiChart.timeScale().subscribeVisibleLogicalRangeChange(range => {
    if (range) mainChart.timeScale().setVisibleLogicalRange(range);
  });

  // Resize handler
  window.addEventListener("resize", () => {
    mainChart.applyOptions({ width: mainEl.clientWidth });
    rsiChart.applyOptions({ width: rsiEl.clientWidth });
  });
}

function switchTF(tf) {
  currentTF = tf;
  // Update buttons
  document.querySelectorAll(".tf-btn").forEach(b => b.classList.toggle("active", b.textContent === tf));

  // Candle data
  const candles = D.candles[tf] || [];
  mainSeries.setData(candles);

  // Remove old trade lines & swing lines
  tradeLineSeries.forEach(s => mainChart.removeSeries(s));
  tradeLineSeries = [];
  swingLineSeries.forEach(s => mainChart.removeSeries(s));
  swingLineSeries = [];

  // No text markers — we use line series instead
  mainSeries.setMarkers([]);

  // Draw trade lines (entry/stop/TP as horizontal lines)
  const times = candles.map(c => c.time);
  if (times.length > 0) {
    drawTradeLines(times);
  }

  // Draw swing high/low connecting lines (only on 5m)
  if (tf === '5m') {
    drawSwingLines();
  }

  // RSI data
  const rsi = D.rsi[tf] || [];
  rsiSeries.setData(rsi);

  // OB/OS lines spanning the full time range
  if (rsi.length > 1) {
    const t0 = rsi[0].time, t1 = rsi[rsi.length-1].time;
    rsiLine70.setData([{time:t0,value:70},{time:t1,value:70}]);
    rsiLine30.setData([{time:t0,value:30},{time:t1,value:30}]);
  }

  mainChart.timeScale().fitContent();
  rsiChart.timeScale().fitContent();
}

function drawTradeLines(candleTimes) {
  const markers = [];

  D.trades.forEach((t, idx) => {
    if (!t.entry_time || !t.exit_time) return;

    const t0 = alignToCandle(t.entry_time, candleTimes);
    const t1 = alignToCandle(t.exit_time, candleTimes);
    if (!t0 || !t1 || t0 === t1) return;

    // ── Fibonacci zone (shaded band from swing_low to swing_high) ──
    if (t.swing_high > 0 && t.swing_low > 0) {
      const fibLevels = [
        { price: t.swing_high, label: 'Swing High', color: 'rgba(123,97,255,0.4)' },
        { price: t.fib_705,    label: '70.5%',      color: 'rgba(123,97,255,0.25)' },
        { price: t.fib_618,    label: '61.8%',      color: 'rgba(123,97,255,0.35)' },
        { price: t.fib_50,     label: '50.0%',      color: 'rgba(123,97,255,0.25)' },
        { price: t.swing_low,  label: 'Swing Low',  color: 'rgba(123,97,255,0.4)' },
      ];
      fibLevels.forEach(fl => {
        const fibLine = mainChart.addLineSeries({
          color: fl.color, lineWidth: 1, lineStyle: 2,
          priceLineVisible: false, lastValueVisible: false,
          crosshairMarkerVisible: false,
        });
        fibLine.setData([{time: t0, value: fl.price}, {time: t1, value: fl.price}]);
        tradeLineSeries.push(fibLine);
      });
    }

    // ── Entry line (gold, solid) ──
    const entryLine = mainChart.addLineSeries({
      color: '#FFD700', lineWidth: 2, lineStyle: 0,
      priceLineVisible: false, lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    entryLine.setData([{time: t0, value: t.entry_price}, {time: t1, value: t.entry_price}]);
    tradeLineSeries.push(entryLine);

    // ── Stop line (red, dashed) ──
    if (t.stop_price > 0) {
      const stopLine = mainChart.addLineSeries({
        color: '#ef5350', lineWidth: 1, lineStyle: 2,
        priceLineVisible: false, lastValueVisible: false,
        crosshairMarkerVisible: false,
      });
      stopLine.setData([{time: t0, value: t.stop_price}, {time: t1, value: t.stop_price}]);
      tradeLineSeries.push(stopLine);
    }

    // ── Partial TP line (green, dashed) ──
    if (t.partial_target > 0) {
      const ptLine = mainChart.addLineSeries({
        color: '#26a69a', lineWidth: 1, lineStyle: 2,
        priceLineVisible: false, lastValueVisible: false,
        crosshairMarkerVisible: false,
      });
      ptLine.setData([{time: t0, value: t.partial_target}, {time: t1, value: t.partial_target}]);
      tradeLineSeries.push(ptLine);
    }

    // ── Final TP line (bright green, dashed, only if different) ──
    if (t.final_target > 0 && Math.abs(t.final_target - t.partial_target) > 0.01) {
      const ftLine = mainChart.addLineSeries({
        color: '#00e676', lineWidth: 1, lineStyle: 2,
        priceLineVisible: false, lastValueVisible: false,
        crosshairMarkerVisible: false,
      });
      ftLine.setData([{time: t0, value: t.final_target}, {time: t1, value: t.final_target}]);
      tradeLineSeries.push(ftLine);
    }

    // ── Entry marker for popup ──
    markers.push({
      time: t0,
      position: t.direction === 'long' ? 'belowBar' : 'aboveBar',
      color: '#FFD700',
      shape: t.direction === 'long' ? 'arrowUp' : 'arrowDown',
      text: '#' + (idx + 1),
      id: 'trade_' + idx,
    });
  });

  // Sort markers by time (required by lightweight-charts)
  markers.sort((a, b) => a.time - b.time);
  mainSeries.setMarkers(markers);
}

// ── Swing highs / lows connecting lines (white) ─────────────
function drawSwingLines() {
  const sh = D.swing_highs || [];
  const sl = D.swing_lows || [];

  if (sh.length > 1) {
    const shLine = mainChart.addLineSeries({
      color: 'rgba(255,255,255,0.7)', lineWidth: 1, lineStyle: 0,
      priceLineVisible: false, lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    shLine.setData(sh);
    swingLineSeries.push(shLine);
  }

  if (sl.length > 1) {
    const slLine = mainChart.addLineSeries({
      color: 'rgba(255,255,255,0.7)', lineWidth: 1, lineStyle: 0,
      priceLineVisible: false, lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    slLine.setData(sl);
    swingLineSeries.push(slLine);
  }
}

// ── Trade popup ─────────────────────────────────────────────
const popupEl = document.getElementById('trade-popup');

function showTradePopup(tradeIdx, x, y) {
  const t = D.trades[tradeIdx];
  if (!t) return;

  const dirLabel = t.direction.toUpperCase();
  const dirColor = t.direction === 'long' ? 'var(--green)' : 'var(--red)';
  const pnlColor = t.pnl >= 0 ? 'var(--green)' : 'var(--red)';
  const pnlSign = t.pnl >= 0 ? '+' : '';

  // Calculate R:R
  const risk = Math.abs(t.entry_price - t.stop_price);
  const reward = Math.abs(t.partial_target - t.entry_price);
  const rr = risk > 0 ? (reward / risk).toFixed(2) : '—';

  let tpRows = '';
  if (t.partial_target > 0) {
    tpRows += `<div class="popup-row"><span class="popup-label">TP Partial</span><span class="popup-val" style="color:var(--green)">${t.partial_target.toLocaleString(undefined,{minimumFractionDigits:2})}</span></div>`;
  }
  if (t.final_target > 0 && Math.abs(t.final_target - t.partial_target) > 0.01) {
    tpRows += `<div class="popup-row"><span class="popup-label">TP Final</span><span class="popup-val" style="color:#00e676">${t.final_target.toLocaleString(undefined,{minimumFractionDigits:2})}</span></div>`;
  }

  popupEl.innerHTML = `
    <div class="popup-title">
      <span style="color:${dirColor}">Trade #${tradeIdx+1} — ${dirLabel}</span>
      <button class="popup-close" onclick="hideTradePopup()">&times;</button>
    </div>
    <div class="popup-row"><span class="popup-label">Signal</span><span class="popup-val">RSI → MSS confirmed</span></div>
    <div class="popup-row"><span class="popup-label">Result</span><span class="popup-val" style="color:${pnlColor}">${pnlSign}$${Math.abs(t.pnl).toFixed(2)} (${t.close_reason})</span></div>
    <div class="popup-divider"></div>
    <div class="popup-row"><span class="popup-label">Size</span><span class="popup-val">${t.size.toFixed(6)}</span></div>
    <div class="popup-row"><span class="popup-label">Entry</span><span class="popup-val" style="color:#FFD700">${t.entry_price.toLocaleString(undefined,{minimumFractionDigits:2})}</span></div>
    <div class="popup-row"><span class="popup-label">Stop Loss</span><span class="popup-val" style="color:var(--red)">${t.stop_price.toLocaleString(undefined,{minimumFractionDigits:2})}</span></div>
    ${tpRows}
    <div class="popup-divider"></div>
    <div class="popup-row"><span class="popup-label">R:R</span><span class="popup-val">${rr}</span></div>
    <div class="popup-row"><span class="popup-label">Swing High</span><span class="popup-val">${t.swing_high.toLocaleString(undefined,{minimumFractionDigits:2})}</span></div>
    <div class="popup-row"><span class="popup-label">Swing Low</span><span class="popup-val">${t.swing_low.toLocaleString(undefined,{minimumFractionDigits:2})}</span></div>
    <div class="popup-row"><span class="popup-label">Fib 61.8%</span><span class="popup-val">${t.fib_618.toLocaleString(undefined,{minimumFractionDigits:2})}</span></div>
    <div class="popup-row"><span class="popup-label">Entry Time</span><span class="popup-val">${fmtTime(t.entry_time)}</span></div>
    <div class="popup-row"><span class="popup-label">Exit Time</span><span class="popup-val">${fmtTime(t.exit_time)}</span></div>
  `;

  // Position popup near the click, but clamped to viewport
  const chartRect = document.getElementById('main-chart').getBoundingClientRect();
  let left = x - chartRect.left + 10;
  let top = y - chartRect.top - 40;

  // Clamp to chart bounds
  if (left + 300 > chartRect.width) left = chartRect.width - 310;
  if (left < 0) left = 10;
  if (top < 0) top = 10;

  popupEl.style.left = left + 'px';
  popupEl.style.top = top + 'px';
  popupEl.classList.add('visible');
}

function hideTradePopup() {
  popupEl.classList.remove('visible');
}

// Listen for clicks on the main chart to detect marker clicks
document.getElementById('main-chart').addEventListener('click', (e) => {
  // Use Lightweight Charts coordinate conversion
  const chartRect = document.getElementById('main-chart').getBoundingClientRect();
  const x = e.clientX - chartRect.left;
  const y = e.clientY - chartRect.top;

  // Convert pixel to time/price
  const timeCoord = mainChart.timeScale().coordinateToTime(x);
  const priceCoord = mainSeries.coordinateToPrice(y);
  if (timeCoord == null || priceCoord == null) { hideTradePopup(); return; }

  // Find the closest trade entry marker to this click
  const clickTime = timeCoord;
  const clickPrice = priceCoord;
  const candleTimes = (D.candles[currentTF] || []).map(c => c.time);

  let bestIdx = -1;
  let bestDist = Infinity;

  D.trades.forEach((t, idx) => {
    if (!t.entry_time) return;
    const markerTime = alignToCandle(t.entry_time, candleTimes);
    if (!markerTime) return;

    // Time proximity (in candle units)
    const timeDiff = Math.abs(clickTime - markerTime);
    // Price proximity (relative to price range visible)
    const priceDiff = Math.abs(clickPrice - t.entry_price);
    const priceRange = Math.abs(t.stop_price - t.entry_price) || 1;
    const normalizedPriceDist = priceDiff / priceRange;

    // Combined distance: weight time more
    const dist = timeDiff + normalizedPriceDist * 300;
    if (dist < bestDist) {
      bestDist = dist;
      bestIdx = idx;
    }
  });

  // Only show popup if click is reasonably close to a marker
  if (bestIdx >= 0 && bestDist < 1200) {
    showTradePopup(bestIdx, e.clientX, e.clientY);
  } else {
    hideTradePopup();
  }
});

function alignToCandle(ts, candleTimes) {
  if (!ts || !candleTimes.length) return null;
  // Binary search: find largest candle time <= ts
  let lo = 0, hi = candleTimes.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (candleTimes[mid] <= ts) lo = mid + 1;
    else hi = mid - 1;
  }
  return hi >= 0 ? candleTimes[hi] : candleTimes[0];
}

// ── Equity Curve ─────────────────────────────────────────────
function renderEquity() {
  if (!D.equity_curve.length) return;
  const el = document.getElementById("equity-chart");
  const chart = LightweightCharts.createChart(el, {
    layout: { background: { color: "#181a20" }, textColor: "#d1d4dc" },
    grid: { vertLines: { color: "#1e222d" }, horzLines: { color: "#1e222d" } },
    timeScale: { timeVisible: true, borderColor: "#2a2d38" },
    rightPriceScale: { borderColor: "#2a2d38" },
    width: el.clientWidth, height: 180,
    crosshair: { mode: 0 },
  });
  const series = chart.addAreaSeries({
    lineColor: "#7b61ff", topColor: "rgba(123,97,255,0.3)",
    bottomColor: "rgba(123,97,255,0.02)", lineWidth: 2,
    priceFormat: { type: "custom", formatter: v => "$" + v.toFixed(2) },
  });
  series.setData(D.equity_curve);
  // Baseline
  const baseLine = chart.addLineSeries({ color: "rgba(255,255,255,0.15)", lineWidth: 1, lineStyle: 2 });
  if (D.equity_curve.length > 1) {
    baseLine.setData([
      { time: D.equity_curve[0].time, value: D.metrics.initial_balance },
      { time: D.equity_curve[D.equity_curve.length-1].time, value: D.metrics.initial_balance },
    ]);
  }
  chart.timeScale().fitContent();
  window.addEventListener("resize", () => chart.applyOptions({ width: el.clientWidth }));
}

// ── Trade Log ────────────────────────────────────────────────
function renderTradeLog() {
  const tbody = document.getElementById("trade-body");
  D.trades.forEach((t, i) => {
    const tr = document.createElement("tr");
    const pnlCls = t.pnl >= 0 ? "pnl-pos" : "pnl-neg";
    const dirCls = t.direction === "long" ? "dir-long" : "dir-short";
    tr.innerHTML = `
      <td>${i+1}</td>
      <td class="${dirCls}">${t.direction.toUpperCase()}</td>
      <td>${t.entry_price.toLocaleString(undefined,{minimumFractionDigits:2})}</td>
      <td>${t.exit_price.toLocaleString(undefined,{minimumFractionDigits:2})}</td>
      <td>${t.size.toFixed(6)}</td>
      <td class="${pnlCls}">${(t.pnl>=0?"+":"") + "$" + t.pnl.toFixed(2)}</td>
      <td class="${pnlCls}">${(t.pnl_pct>=0?"+":"") + t.pnl_pct.toFixed(2)}%</td>
      <td>${t.close_reason}</td>
      <td>${fmtTime(t.entry_time)}</td>
      <td>${fmtTime(t.exit_time)}</td>
      <td><a class="nav-link" href="#" onclick="navigateToTrade(${i});return false">&#x1F4CD;</a></td>
    `;
    // Double-click on row also navigates
    tr.addEventListener('dblclick', () => navigateToTrade(i));
    tbody.appendChild(tr);
  });
}

// ── Navigate to trade on chart ───────────────────────────────
function navigateToTrade(idx) {
  const t = D.trades[idx];
  if (!t || !t.entry_time) return;

  // Switch to 5m for best visibility of trade lines
  switchTF('5m');

  // Calculate visible range: center on entry, show ~4h before and after
  const entryTs = t.entry_time;
  const exitTs = t.exit_time || entryTs;
  const duration = Math.max(exitTs - entryTs, 3600);
  const padding = Math.max(duration * 0.5, 7200);
  const from = entryTs - padding;
  const to = exitTs + padding;

  mainChart.timeScale().setVisibleRange({ from, to });

  // Highlight the trade row
  document.querySelectorAll('#trade-body tr').forEach(r => r.classList.remove('active-trade'));
  const rows = document.querySelectorAll('#trade-body tr');
  if (rows[idx]) {
    rows[idx].classList.add('active-trade');
    rows[idx].scrollIntoView({ block: 'center', behavior: 'smooth' });
  }

  // Scroll to chart
  document.getElementById('main-chart').scrollIntoView({ block: 'start', behavior: 'smooth' });
}

// ── Draggable popup ─────────────────────────────────────────
(function initDraggablePopup() {
  let isDragging = false;
  let dragOffsetX = 0, dragOffsetY = 0;

  popupEl.addEventListener('mousedown', (e) => {
    // Don't drag when clicking the close button
    if (e.target.classList.contains('popup-close')) return;
    isDragging = true;
    dragOffsetX = e.clientX - popupEl.getBoundingClientRect().left;
    dragOffsetY = e.clientY - popupEl.getBoundingClientRect().top;
    popupEl.classList.add('dragging');
    e.preventDefault();
  });

  document.addEventListener('mousemove', (e) => {
    if (!isDragging) return;
    const parent = popupEl.parentElement.getBoundingClientRect();
    let left = e.clientX - parent.left - dragOffsetX;
    let top = e.clientY - parent.top - dragOffsetY;
    // Clamp to parent
    left = Math.max(0, Math.min(left, parent.width - popupEl.offsetWidth));
    top = Math.max(0, Math.min(top, parent.height - popupEl.offsetHeight));
    popupEl.style.left = left + 'px';
    popupEl.style.top = top + 'px';
  });

  document.addEventListener('mouseup', () => {
    if (isDragging) {
      isDragging = false;
      popupEl.classList.remove('dragging');
    }
  });
})();

// ── Helpers ──────────────────────────────────────────────────
function fmt(n) { return Math.abs(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
function fmtTime(ts) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  return d.toISOString().replace("T"," ").slice(0,16);
}
</script>
</body>
</html>
"""
