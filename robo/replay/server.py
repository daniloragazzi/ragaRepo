"""
RoboRagazzi — Backtest Replay Server

Interactive replay tool that simulates market price action candle-by-candle
using historical data, while running the full backtest engine behind the
scenes.  The frontend shows a TradingView Lightweight Charts instance with
a draggable control panel for play/pause, speed, asset, period and
strategy selection.

Architecture
────────────
1. On "start" the server:
   – loads (or fetches from Bybit) 5m + 1h (+ 15m) candles,
   – runs the full BacktestEngine to collect all trades,
   – streams candles + trade events to the browser via WebSocket.
2. Speed 1×–5× controls the delay between candle packets.
3. The frontend chart updates in real time with entry/exit markers.
"""
from __future__ import annotations

import asyncio
import io
import json
import math
import os
import pickle
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from robo.backtesting.data_feed import BacktestDataFeed
from robo.backtesting.engine import BacktestEngine
from robo.backtesting.result import BacktestResult, BacktestTrade
from robo.exchanges.cex.bybit_adapter import BybitAdapter
from robo.market_data.candle_aggregator import aggregate_candles
from robo.market_data.ohlcv_store import CandleData
from robo.signals.rsi_calculator import calculate_rsi
from robo.strategies.rsi_1h.strategy import RSI1HStrategy
from robo.strategies.rsi_15m.strategy import RSI15mStrategy

CACHE_DIR = Path("cache")

# ── Speed mapping: candle delay in seconds ───────────────────
SPEED_DELAYS = {
    1: 0.50,   # 1× — 500ms per candle
    2: 0.25,   # 2× — 250ms
    3: 0.10,   # 3× — 100ms
    4: 0.04,   # 4× — 40ms
    5: 0.01,   # 5× — 10ms (near instant)
}

STRATEGIES = {
    "rsi_1h_scaled":       {"label": "RSI 1H — Scaled (3 entries)", "tf": "1h", "mode": "scaled"},
    "rsi_1h_single_618":   {"label": "RSI 1H — Single 61.8%",      "tf": "1h", "mode": "single_618"},
    "rsi_15m_scaled":      {"label": "RSI 15m — Scaled (3 entries)","tf": "15m","mode": "scaled"},
    "rsi_15m_single_618":  {"label": "RSI 15m — Single 61.8%",     "tf": "15m","mode": "single_618"},
}


def _build_app() -> FastAPI:
    """Create the FastAPI application."""
    app = FastAPI(title="RoboRagazzi Replay")

    # ── Serve the HTML page ──────────────────────────────────
    @app.get("/", response_class=HTMLResponse)
    async def index():
        return _HTML_TEMPLATE

    @app.get("/api/strategies")
    async def get_strategies():
        return {k: v["label"] for k, v in STRATEGIES.items()}

    # ── WebSocket replay endpoint ────────────────────────────
    @app.websocket("/ws")
    async def ws_replay(ws: WebSocket):
        await ws.accept()
        session = ReplaySession(ws)
        try:
            while True:
                raw = await ws.receive_text()
                msg = json.loads(raw)
                action = msg.get("action")
                if action == "start":
                    await session.start(msg)
                elif action == "pause":
                    session.pause()
                elif action == "resume":
                    session.resume()
                elif action == "stop":
                    await session.stop()
                elif action == "speed":
                    session.set_speed(msg.get("value", 1))
                elif action == "load_realtime":
                    await session.load_realtime(msg)
        except WebSocketDisconnect:
            await session.stop()

    return app


class ReplaySession:
    """Manages a single client's replay state."""

    def __init__(self, ws: WebSocket) -> None:
        self._ws = ws
        self._task: Optional[asyncio.Task] = None
        self._speed = 1
        self._paused = False
        self._running = False

    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    def set_speed(self, speed: int) -> None:
        self._speed = max(1, min(5, speed))

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None

    async def load_realtime(self, msg: dict) -> None:
        """Load most recent candle data for initial chart display."""
        asset = msg.get("asset", "BTCUSDT")
        pair = _asset_to_pair(asset)

        await self._send({"type": "status", "state": "loading", "message": "Loading market data..."})

        candles_5m, candles_1h, _ = await _load_candles(
            pair=pair,
            start=datetime.utcnow() - timedelta(days=30),
            end=datetime.utcnow(),
            need_15m=False,
        )

        # Aggregate for multi-TF
        chart_data = _build_chart_data(candles_5m, candles_1h)
        rsi_data = _build_rsi_data(candles_5m, candles_1h)

        await self._send({
            "type": "initial_data",
            "candles": chart_data,
            "rsi": rsi_data,
            "pair": pair,
        })

        await self._send({"type": "status", "state": "ready", "message": "Ready"})

    async def start(self, msg: dict) -> None:
        """Start (or restart) the replay."""
        await self.stop()
        self._paused = False
        self._running = True
        self._speed = msg.get("speed", 1)
        self._task = asyncio.create_task(self._run_replay(msg))

    async def _run_replay(self, msg: dict) -> None:
        """Main replay loop."""
        try:
            asset = msg.get("asset", "BTCUSDT")
            pair = _asset_to_pair(asset)
            strategy_key = msg.get("strategy", "rsi_1h_scaled")
            start_str = msg.get("start", "")
            end_str = msg.get("end", "")

            strat_info = STRATEGIES.get(strategy_key, STRATEGIES["rsi_1h_scaled"])
            need_15m = strat_info["tf"] == "15m"

            # Parse dates
            try:
                start = datetime.strptime(start_str, "%Y-%m-%d")
            except (ValueError, TypeError):
                start = datetime.utcnow() - timedelta(days=90)
            try:
                end = datetime.strptime(end_str, "%Y-%m-%d")
            except (ValueError, TypeError):
                end = datetime.utcnow()

            await self._send({"type": "status", "state": "loading",
                              "message": f"Loading {pair} candles..."})

            # Load candles
            candles_5m, candles_1h, candles_15m = await _load_candles(
                pair=pair, start=start, end=end, need_15m=need_15m,
            )

            await self._send({"type": "status", "state": "loading",
                              "message": "Running backtest engine..."})

            # Run the full backtest to get trades
            result = await _run_backtest(
                pair=pair, start=start, end=end,
                candles_5m=candles_5m, candles_1h=candles_1h,
                candles_15m=candles_15m,
                strategy_key=strategy_key,
            )

            # Index trades by entry/exit timestamps for quick lookup
            trade_entries: Dict[int, List[dict]] = {}  # ts → trade data
            trade_exits: Dict[int, List[dict]] = {}
            trades_data = []
            for i, t in enumerate(result.trades):
                td = _trade_to_dict(t, i)
                trades_data.append(td)
                if t.entry_time:
                    ets = int(t.entry_time.timestamp())
                    trade_entries.setdefault(ets, []).append(td)
                if t.exit_time:
                    xts = int(t.exit_time.timestamp())
                    trade_exits.setdefault(xts, []).append(td)

            # Build metrics
            pf = result.profit_factor
            if pf == float("inf"):
                pf = 999.99
            metrics = {
                "total_trades": result.total_trades,
                "win_rate": round(result.win_rate, 1),
                "total_pnl": round(result.total_pnl, 2),
                "profit_factor": round(pf, 2),
                "sharpe_ratio": round(result.sharpe_ratio, 2),
                "max_drawdown_pct": round(result.max_drawdown_pct, 1),
            }

            # Compute RSI for 1h candles
            rsi_values_1h = _compute_rsi_series(candles_1h)

            await self._send({
                "type": "status", "state": "playing",
                "message": "Replaying...",
                "total_candles": len(candles_1h),
                "total_trades": result.total_trades,
                "metrics": metrics,
                "all_trades": trades_data,
            })

            # ── Stream candles one by one ────────────────────
            warmup = 200
            replay_candles_1h = candles_1h[warmup:] if len(candles_1h) > warmup else candles_1h

            # Send warmup candles as a batch (instant)
            warmup_batch = candles_1h[:warmup]
            warmup_data = [
                {"time": int(c.timestamp.timestamp()),
                 "open": round(c.open, 2), "high": round(c.high, 2),
                 "low": round(c.low, 2), "close": round(c.close, 2)}
                for c in warmup_batch
            ]
            warmup_rsi = []
            for i, c in enumerate(warmup_batch):
                ts = int(c.timestamp.timestamp())
                if ts in rsi_values_1h:
                    warmup_rsi.append({"time": ts, "value": rsi_values_1h[ts]})
            await self._send({
                "type": "warmup",
                "candles": warmup_data,
                "rsi": warmup_rsi,
            })

            # Track equity
            balance = result.initial_balance
            trade_cursor = 0

            for idx, candle in enumerate(replay_candles_1h):
                if not self._running:
                    break

                # Handle pause
                while self._paused and self._running:
                    await asyncio.sleep(0.1)
                if not self._running:
                    break

                ts = int(candle.timestamp.timestamp())

                # Candle data
                c_data = {
                    "time": ts,
                    "open": round(candle.open, 2),
                    "high": round(candle.high, 2),
                    "low": round(candle.low, 2),
                    "close": round(candle.close, 2),
                }

                # RSI
                rsi_val = rsi_values_1h.get(ts)

                # Check if any trades were entered or exited on/before this candle
                new_events = []
                while trade_cursor < len(result.trades):
                    t = result.trades[trade_cursor]
                    exit_ts = int(t.exit_time.timestamp()) if t.exit_time else 0
                    if exit_ts <= ts:
                        balance += t.pnl
                        td = trades_data[trade_cursor]
                        new_events.append(td)
                        trade_cursor += 1
                    else:
                        break

                payload: dict[str, Any] = {
                    "type": "candle",
                    "data": c_data,
                    "progress": round((idx + 1) / len(replay_candles_1h), 4),
                    "current_time": candle.timestamp.strftime("%Y-%m-%d %H:%M"),
                }
                if rsi_val is not None:
                    payload["rsi"] = {"time": ts, "value": rsi_val}
                if new_events:
                    payload["trades"] = new_events
                    payload["balance"] = round(balance, 2)

                await self._send(payload)
                await asyncio.sleep(SPEED_DELAYS.get(self._speed, 0.25))

            # Done
            await self._send({
                "type": "status", "state": "finished",
                "message": "Replay complete",
                "metrics": metrics,
                "final_balance": round(balance, 2),
            })

        except asyncio.CancelledError:
            pass
        except Exception as e:
            await self._send({"type": "error", "message": str(e)})
        finally:
            self._running = False

    async def _send(self, data: dict) -> None:
        try:
            await self._ws.send_json(data)
        except Exception:
            self._running = False


# ── Helper functions ──────────────────────────────────────────

def _asset_to_pair(asset: str) -> str:
    mapping = {"BTCUSDT": "BTC/USDT:USDT"}
    return mapping.get(asset, "BTC/USDT:USDT")


async def _load_candles(
    pair: str,
    start: datetime,
    end: datetime,
    need_15m: bool = False,
) -> tuple[list, list, Optional[list]]:
    """Load candles from cache or Bybit."""
    CACHE_DIR.mkdir(exist_ok=True)
    safe_pair = pair.replace("/", "_").replace(":", "_")
    warmup = 200

    tfs = ["5m", "1h"]
    if need_15m:
        tfs.append("15m")
    tf_suffix = "_".join(sorted(tfs))
    cache_key = f"{safe_pair}_{start.strftime('%Y%m%d')}_{end.strftime('%Y%m%d')}_{warmup}_{tf_suffix}"
    cache_file = CACHE_DIR / f"candles_{cache_key}.pkl"

    if cache_file.exists():
        with open(cache_file, "rb") as f:
            cached = pickle.load(f)
        return cached["5m"], cached["1h"], cached.get("15m")

    adapter = BybitAdapter()
    try:
        await adapter.connect()
        feed = BacktestDataFeed(adapter)
        data = await feed.load_multi_tf(
            pair=pair,
            timeframes=tfs,
            start=start,
            end=end,
            warmup_candles=warmup,
        )
    finally:
        await adapter.disconnect()

    cache_data = {"5m": data["5m"], "1h": data["1h"]}
    if need_15m and "15m" in data:
        cache_data["15m"] = data["15m"]
    with open(cache_file, "wb") as f:
        pickle.dump(cache_data, f)

    return data["5m"], data["1h"], data.get("15m")


async def _run_backtest(
    pair: str,
    start: datetime,
    end: datetime,
    candles_5m: list,
    candles_1h: list,
    candles_15m: Optional[list],
    strategy_key: str,
) -> BacktestResult:
    """Run the full backtest engine."""
    info = STRATEGIES.get(strategy_key, STRATEGIES["rsi_1h_scaled"])
    is_15m = info["tf"] == "15m"
    entry_mode = info["mode"]

    if is_15m:
        strategy = RSI15mStrategy({"pairs": [pair], "rsi_period": 14})
    else:
        strategy = RSI1HStrategy({"pairs": [pair], "rsi_period": 14})

    engine = BacktestEngine(
        strategy=strategy,
        initial_balance=10_000.0,
        risk_pct=1.0,
        warmup_candles=200,
        entry_mode=entry_mode,
    )

    extra = {"15m": candles_15m} if candles_15m else None
    return await engine.run(
        pair=pair, start=start, end=end,
        candles_5m=candles_5m, candles_1h=candles_1h,
        extra_candles=extra,
    )


def _trade_to_dict(t: BacktestTrade, idx: int) -> dict:
    return {
        "idx": idx + 1,
        "direction": t.direction,
        "entry_price": t.entry_price,
        "exit_price": t.exit_price,
        "pnl": round(t.pnl, 2),
        "pnl_pct": round(t.pnl_pct, 2),
        "close_reason": t.close_reason,
        "size": t.size,
        "stop_price": t.stop_price,
        "partial_target": t.partial_target,
        "final_target": t.final_target,
        "swing_high": t.swing_high,
        "swing_low": t.swing_low,
        "fib_618": t.fib_618,
        "entry_time": int(t.entry_time.timestamp()) if t.entry_time else 0,
        "exit_time": int(t.exit_time.timestamp()) if t.exit_time else 0,
    }


def _build_chart_data(candles_5m: list, candles_1h: list) -> dict:
    """Build multi-TF chart data for initial load."""
    candles_15m = aggregate_candles(candles_5m, "15m")
    candles_30m = aggregate_candles(candles_5m, "30m")
    candles_4h = aggregate_candles(candles_1h, "4h")
    candles_1d = aggregate_candles(candles_1h, "1d")

    result = {}
    for tf, candles in [("5m", candles_5m), ("15m", candles_15m),
                        ("30m", candles_30m), ("1h", candles_1h),
                        ("4h", candles_4h), ("1d", candles_1d)]:
        result[tf] = [
            {"time": int(c.timestamp.timestamp()),
             "open": round(c.open, 2), "high": round(c.high, 2),
             "low": round(c.low, 2), "close": round(c.close, 2)}
            for c in candles
        ]
    return result


def _build_rsi_data(candles_5m: list, candles_1h: list) -> dict:
    """Build RSI data for initial load."""
    result = {}
    for tf, candles in [("1h", candles_1h)]:
        if len(candles) < 16:
            result[tf] = []
            continue
        closes = [c.close for c in candles]
        rsi = calculate_rsi(closes, 14)
        result[tf] = [
            {"time": int(candles[i].timestamp.timestamp()), "value": round(v, 2)}
            for i, v in enumerate(rsi) if not math.isnan(v)
        ]
    return result


def _compute_rsi_series(candles_1h: list) -> dict[int, float]:
    """Compute RSI and return dict of timestamp → value."""
    if len(candles_1h) < 16:
        return {}
    closes = [c.close for c in candles_1h]
    rsi = calculate_rsi(closes, 14)
    return {
        int(candles_1h[i].timestamp.timestamp()): round(v, 2)
        for i, v in enumerate(rsi) if not math.isnan(v)
    }


def create_app() -> FastAPI:
    """Entry point for uvicorn."""
    return _build_app()


# ══════════════════════════════════════════════════════════════
#  HTML Template
# ══════════════════════════════════════════════════════════════

_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>RoboRagazzi — Replay</title>
<script src="https://unpkg.com/lightweight-charts@4.1.0/dist/lightweight-charts.standalone.production.js"></script>
<style>
:root {
  --bg: #0f1117; --card: #181a20; --border: #2a2d38;
  --text: #d1d4dc; --text-dim: #787b86;
  --green: #26a69a; --red: #ef5350; --accent: #7b61ff;
}
* { margin: 0; padding: 0; box-sizing: border-box; }
body {
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, monospace;
  background: var(--bg); color: var(--text); overflow: hidden;
}

/* ── Charts ── */
#main-chart { width: 100%; height: calc(100vh - 180px); }
#rsi-chart { width: 100%; height: 140px; border-top: 1px solid var(--border); }

/* ── Control Panel (draggable) ── */
.ctrl-panel {
  position: fixed; z-index: 200;
  top: 20px; right: 20px;
  background: var(--card); border: 1px solid var(--border);
  border-radius: 10px; padding: 0; min-width: 300px; max-width: 340px;
  box-shadow: 0 12px 40px rgba(0,0,0,0.6);
  font-size: 12px; user-select: none;
}
.ctrl-header {
  display: flex; align-items: center; justify-content: space-between;
  padding: 10px 14px; cursor: grab;
  background: rgba(123,97,255,0.12); border-radius: 10px 10px 0 0;
  border-bottom: 1px solid var(--border);
}
.ctrl-header.dragging { cursor: grabbing; }
.ctrl-header h3 { font-size: 13px; font-weight: 700; }
.ctrl-header .minimize-btn {
  background: none; border: none; color: var(--text-dim);
  font-size: 16px; cursor: pointer; padding: 0 4px;
}
.ctrl-header .minimize-btn:hover { color: var(--text); }
.ctrl-body { padding: 12px 14px; }
.ctrl-body.collapsed { display: none; }

.ctrl-row {
  display: flex; align-items: center; gap: 8px;
  margin-bottom: 8px;
}
.ctrl-row label {
  min-width: 60px; color: var(--text-dim); font-size: 11px;
  text-transform: uppercase; letter-spacing: 0.3px;
}
.ctrl-row select, .ctrl-row input[type="date"] {
  flex: 1; background: var(--bg); color: var(--text);
  border: 1px solid var(--border); border-radius: 4px;
  padding: 5px 8px; font-size: 12px; font-family: inherit;
}
.ctrl-row select:focus, .ctrl-row input:focus {
  outline: none; border-color: var(--accent);
}

/* Buttons row */
.ctrl-buttons {
  display: flex; gap: 6px; margin-top: 10px;
}
.ctrl-btn {
  flex: 1; padding: 7px 0; border: 1px solid var(--border);
  border-radius: 5px; font-size: 12px; font-weight: 600;
  cursor: pointer; transition: all 0.15s; font-family: inherit;
  background: var(--bg); color: var(--text);
}
.ctrl-btn:hover { border-color: var(--text-dim); }
.ctrl-btn.primary { background: var(--accent); color: #fff; border-color: var(--accent); }
.ctrl-btn.primary:hover { background: #6a53e0; }
.ctrl-btn.danger { color: var(--red); border-color: var(--red); }
.ctrl-btn.danger:hover { background: rgba(239,83,80,0.1); }
.ctrl-btn:disabled { opacity: 0.4; cursor: not-allowed; }

/* Speed bar */
.speed-bar {
  display: flex; gap: 3px; margin-top: 4px;
}
.speed-btn {
  flex: 1; padding: 4px 0; background: var(--bg); color: var(--text-dim);
  border: 1px solid var(--border); border-radius: 3px;
  font-size: 11px; cursor: pointer; transition: all 0.12s;
  font-family: inherit;
}
.speed-btn:hover { color: var(--text); border-color: var(--text-dim); }
.speed-btn.active { background: var(--accent); color: #fff; border-color: var(--accent); }

/* Status / progress */
.ctrl-status {
  margin-top: 10px; padding: 8px 0 0;
  border-top: 1px solid var(--border);
  font-size: 11px; color: var(--text-dim);
}
.ctrl-status .status-line {
  display: flex; justify-content: space-between; margin-bottom: 4px;
}
.progress-bar {
  width: 100%; height: 3px; background: var(--border); border-radius: 2px;
  margin-top: 4px; overflow: hidden;
}
.progress-fill {
  height: 100%; background: var(--accent); border-radius: 2px;
  transition: width 0.15s;
}

/* Trade log (bottom overlay) */
.replay-trades {
  position: fixed; bottom: 0; left: 0; right: 0;
  max-height: 0; overflow: hidden;
  background: var(--card); border-top: 1px solid var(--border);
  transition: max-height 0.3s; z-index: 150;
}
.replay-trades.open { max-height: 220px; overflow-y: auto; }
.replay-trades table {
  width: 100%; border-collapse: collapse; font-size: 11px;
}
.replay-trades th {
  text-align: left; padding: 5px 8px; color: var(--text-dim);
  font-size: 10px; text-transform: uppercase; letter-spacing: 0.5px;
  border-bottom: 1px solid var(--border); position: sticky; top: 0;
  background: var(--card);
}
.replay-trades td { padding: 4px 8px; border-bottom: 1px solid rgba(42,45,56,0.4); }
.replay-trades .toggle-btn {
  position: absolute; top: -24px; right: 20px;
  background: var(--card); border: 1px solid var(--border);
  border-bottom: none; border-radius: 4px 4px 0 0;
  padding: 3px 12px; font-size: 11px; color: var(--text-dim);
  cursor: pointer; font-family: inherit;
}
.replay-trades .toggle-btn:hover { color: var(--text); }
.pnl-pos { color: var(--green); font-weight: 600; }
.pnl-neg { color: var(--red); font-weight: 600; }

/* Live marker */
.live-pill {
  display: inline-block; padding: 1px 6px; border-radius: 3px;
  font-size: 10px; font-weight: 700; letter-spacing: 0.5px;
}
.live-pill.playing { background: rgba(38,166,154,0.2); color: var(--green); }
.live-pill.paused { background: rgba(255,152,0,0.2); color: #ff9800; }
.live-pill.finished { background: rgba(123,97,255,0.2); color: var(--accent); }
.live-pill.loading { background: rgba(255,255,255,0.1); color: var(--text-dim); }
</style>
</head>
<body>

<div id="main-chart"></div>
<div id="rsi-chart"></div>

<!-- Control Panel -->
<div class="ctrl-panel" id="ctrl-panel">
  <div class="ctrl-header" id="ctrl-header">
    <h3>&#x1F3AE; Replay</h3>
    <span class="live-pill loading" id="status-pill">READY</span>
    <button class="minimize-btn" id="minimize-btn">&#x2796;</button>
  </div>
  <div class="ctrl-body" id="ctrl-body">
    <div class="ctrl-row">
      <label>Asset</label>
      <select id="sel-asset"><option value="BTCUSDT">BTC / USDT</option></select>
    </div>
    <div class="ctrl-row">
      <label>Strategy</label>
      <select id="sel-strategy">
        <option value="rsi_1h_scaled">RSI 1H — Scaled</option>
        <option value="rsi_1h_single_618">RSI 1H — Single 61.8%</option>
        <option value="rsi_15m_scaled">RSI 15m — Scaled</option>
        <option value="rsi_15m_single_618">RSI 15m — Single 61.8%</option>
      </select>
    </div>
    <div class="ctrl-row">
      <label>Start</label>
      <input type="date" id="inp-start">
    </div>
    <div class="ctrl-row">
      <label>End</label>
      <input type="date" id="inp-end">
    </div>
    <div class="ctrl-row">
      <label>Speed</label>
      <div class="speed-bar" id="speed-bar">
        <button class="speed-btn active" data-speed="1">1×</button>
        <button class="speed-btn" data-speed="2">2×</button>
        <button class="speed-btn" data-speed="3">3×</button>
        <button class="speed-btn" data-speed="4">4×</button>
        <button class="speed-btn" data-speed="5">5×</button>
      </div>
    </div>
    <div class="ctrl-buttons">
      <button class="ctrl-btn primary" id="btn-play">&#x25B6; Play</button>
      <button class="ctrl-btn" id="btn-pause" disabled>&#x23F8; Pause</button>
      <button class="ctrl-btn danger" id="btn-stop" disabled>&#x23F9; Stop</button>
    </div>
    <div class="ctrl-status" id="ctrl-status">
      <div class="status-line">
        <span id="status-msg">Connect to start replay</span>
        <span id="status-time"></span>
      </div>
      <div class="status-line">
        <span id="status-trades">Trades: 0</span>
        <span id="status-pnl">PnL: $0.00</span>
      </div>
      <div class="progress-bar"><div class="progress-fill" id="progress-fill"></div></div>
    </div>
  </div>
</div>

<!-- Trade log (toggleable) -->
<div class="replay-trades" id="trade-log">
  <button class="toggle-btn" id="toggle-trades">&#x25B2; Trades (0)</button>
  <table>
    <thead><tr>
      <th>#</th><th>Dir</th><th>Entry</th><th>Exit</th>
      <th>PnL</th><th>Reason</th><th>Time</th>
    </tr></thead>
    <tbody id="trade-tbody"></tbody>
  </table>
</div>

<script>
// ── State ──────────────────────────────────────────────────
let ws = null;
let mainChart, mainSeries, rsiChart, rsiSeries, rsiLine70, rsiLine30;
let replayState = 'ready'; // ready | loading | playing | paused | finished
let currentSpeed = 1;
let tradeCount = 0;
let currentBalance = 10000;
let tradeMarkers = [];

// ── DOM refs ───────────────────────────────────────────────
const panel = document.getElementById('ctrl-panel');
const header = document.getElementById('ctrl-header');
const body_ = document.getElementById('ctrl-body');
const pill = document.getElementById('status-pill');
const btnPlay = document.getElementById('btn-play');
const btnPause = document.getElementById('btn-pause');
const btnStop = document.getElementById('btn-stop');
const progFill = document.getElementById('progress-fill');
const statusMsg = document.getElementById('status-msg');
const statusTime = document.getElementById('status-time');
const statusTrades = document.getElementById('status-trades');
const statusPnl = document.getElementById('status-pnl');
const tradeLog = document.getElementById('trade-log');
const tradeTbody = document.getElementById('trade-tbody');
const toggleBtn = document.getElementById('toggle-trades');

// ── Chart Init ─────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  initCharts();
  initControls();
  connectWS();

  // Default dates: last 90 days
  const now = new Date();
  const start = new Date(now - 90 * 86400000);
  document.getElementById('inp-end').value = now.toISOString().slice(0, 10);
  document.getElementById('inp-start').value = start.toISOString().slice(0, 10);
});

function initCharts() {
  const opts = {
    layout: { background: { color: '#0f1117' }, textColor: '#d1d4dc' },
    grid: { vertLines: { color: '#1e222d' }, horzLines: { color: '#1e222d' } },
    crosshair: { mode: 0 },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: '#2a2d38' },
    rightPriceScale: { borderColor: '#2a2d38' },
  };

  const mainEl = document.getElementById('main-chart');
  mainChart = LightweightCharts.createChart(mainEl, {
    ...opts, width: mainEl.clientWidth, height: mainEl.clientHeight,
  });
  mainSeries = mainChart.addCandlestickSeries({
    upColor: '#26a69a', downColor: '#ef5350',
    borderUpColor: '#26a69a', borderDownColor: '#ef5350',
    wickUpColor: '#26a69a', wickDownColor: '#ef5350',
  });

  const rsiEl = document.getElementById('rsi-chart');
  rsiChart = LightweightCharts.createChart(rsiEl, {
    ...opts, width: rsiEl.clientWidth, height: 140,
    rightPriceScale: { scaleMargins: { top: 0.1, bottom: 0.1 }, borderColor: '#2a2d38' },
  });
  rsiSeries = rsiChart.addLineSeries({
    color: '#7b61ff', lineWidth: 1.5,
    priceFormat: { type: 'custom', formatter: v => v.toFixed(1) },
  });
  rsiLine70 = rsiChart.addLineSeries({ color: 'rgba(239,83,80,0.3)', lineWidth: 1, lineStyle: 2 });
  rsiLine30 = rsiChart.addLineSeries({ color: 'rgba(38,166,154,0.3)', lineWidth: 1, lineStyle: 2 });

  // Sync
  mainChart.timeScale().subscribeVisibleLogicalRangeChange(r => {
    if (r) rsiChart.timeScale().setVisibleLogicalRange(r);
  });
  rsiChart.timeScale().subscribeVisibleLogicalRangeChange(r => {
    if (r) mainChart.timeScale().setVisibleLogicalRange(r);
  });

  window.addEventListener('resize', () => {
    mainChart.applyOptions({ width: mainEl.clientWidth, height: mainEl.clientHeight });
    rsiChart.applyOptions({ width: rsiEl.clientWidth });
  });
}

// ── WebSocket ──────────────────────────────────────────────
function connectWS() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws`);

  ws.onopen = () => {
    setState('ready');
    statusMsg.textContent = 'Connected — configure and press Play';
    // Load initial real-time data
    ws.send(JSON.stringify({
      action: 'load_realtime',
      asset: document.getElementById('sel-asset').value,
    }));
  };

  ws.onmessage = (e) => {
    const msg = JSON.parse(e.data);
    handleMessage(msg);
  };

  ws.onclose = () => {
    statusMsg.textContent = 'Disconnected — refreshing...';
    setTimeout(() => connectWS(), 2000);
  };
}

function handleMessage(msg) {
  switch (msg.type) {
    case 'initial_data':
      // Load full chart data for initial view
      if (msg.candles && msg.candles['1h']) {
        mainSeries.setData(msg.candles['1h']);
        mainChart.timeScale().fitContent();
      }
      if (msg.rsi && msg.rsi['1h']) {
        rsiSeries.setData(msg.rsi['1h']);
        const rsi = msg.rsi['1h'];
        if (rsi.length > 1) {
          rsiLine70.setData([{time:rsi[0].time,value:70},{time:rsi[rsi.length-1].time,value:70}]);
          rsiLine30.setData([{time:rsi[0].time,value:30},{time:rsi[rsi.length-1].time,value:30}]);
        }
        rsiChart.timeScale().fitContent();
      }
      break;

    case 'status':
      setState(msg.state);
      if (msg.message) statusMsg.textContent = msg.message;
      if (msg.metrics) {
        statusTrades.textContent = `Trades: ${msg.metrics.total_trades} | WR: ${msg.metrics.win_rate}%`;
        statusPnl.textContent = `PnL: $${msg.metrics.total_pnl >= 0 ? '+' : ''}${msg.metrics.total_pnl.toFixed(2)}`;
      }
      if (msg.final_balance) {
        currentBalance = msg.final_balance;
        statusPnl.textContent = `Balance: $${currentBalance.toFixed(2)}`;
      }
      if (msg.all_trades) {
        // Pre-load all trades for markers
        window._allTrades = msg.all_trades;
      }
      break;

    case 'warmup':
      // Clear chart and load warmup batch
      mainSeries.setData(msg.candles || []);
      tradeMarkers = [];
      mainSeries.setMarkers([]);
      if (msg.rsi && msg.rsi.length) {
        rsiSeries.setData(msg.rsi);
        const r = msg.rsi;
        rsiLine70.setData([{time:r[0].time,value:70},{time:r[r.length-1].time,value:70}]);
        rsiLine30.setData([{time:r[0].time,value:30},{time:r[r.length-1].time,value:30}]);
      }
      tradeTbody.innerHTML = '';
      tradeCount = 0;
      currentBalance = 10000;
      mainChart.timeScale().fitContent();
      rsiChart.timeScale().fitContent();
      break;

    case 'candle':
      // Update candle
      mainSeries.update(msg.data);

      // Update RSI
      if (msg.rsi) {
        rsiSeries.update(msg.rsi);
        // Extend OB/OS lines
        rsiLine70.update({time: msg.rsi.time, value: 70});
        rsiLine30.update({time: msg.rsi.time, value: 30});
      }

      // Progress
      if (msg.progress != null) {
        progFill.style.width = (msg.progress * 100).toFixed(1) + '%';
      }
      if (msg.current_time) {
        statusTime.textContent = msg.current_time;
      }

      // New trades
      if (msg.trades) {
        msg.trades.forEach(addTradeToLog);
      }
      if (msg.balance != null) {
        currentBalance = msg.balance;
        const pnl = currentBalance - 10000;
        statusPnl.textContent = `PnL: ${pnl >= 0 ? '+' : ''}$${pnl.toFixed(2)}`;
      }
      break;

    case 'error':
      statusMsg.textContent = 'Error: ' + msg.message;
      setState('ready');
      break;
  }
}

function addTradeToLog(t) {
  tradeCount++;
  statusTrades.textContent = `Trades: ${tradeCount}`;
  toggleBtn.textContent = `\u25B2 Trades (${tradeCount})`;

  // Add marker
  tradeMarkers.push({
    time: t.entry_time,
    position: t.direction === 'long' ? 'belowBar' : 'aboveBar',
    color: t.pnl >= 0 ? '#26a69a' : '#ef5350',
    shape: t.direction === 'long' ? 'arrowUp' : 'arrowDown',
    text: '#' + t.idx,
  });
  // Sort and apply
  tradeMarkers.sort((a, b) => a.time - b.time);
  mainSeries.setMarkers([...tradeMarkers]);

  // Add to trade log table
  const tr = document.createElement('tr');
  const pnlCls = t.pnl >= 0 ? 'pnl-pos' : 'pnl-neg';
  const dirColor = t.direction === 'long' ? 'color:var(--green)' : 'color:var(--red)';
  tr.innerHTML = `
    <td>${t.idx}</td>
    <td style="${dirColor};font-weight:600">${t.direction.toUpperCase()}</td>
    <td>${t.entry_price.toLocaleString(undefined,{minimumFractionDigits:2})}</td>
    <td>${t.exit_price.toLocaleString(undefined,{minimumFractionDigits:2})}</td>
    <td class="${pnlCls}">${(t.pnl>=0?'+':'') + '$' + t.pnl.toFixed(2)}</td>
    <td>${t.close_reason}</td>
    <td>${fmtTime(t.entry_time)}</td>
  `;
  tradeTbody.prepend(tr);  // newest first
}

// ── Controls ───────────────────────────────────────────────
function initControls() {
  // Play
  btnPlay.addEventListener('click', () => {
    if (replayState === 'paused') {
      ws.send(JSON.stringify({ action: 'resume' }));
      setState('playing');
    } else {
      ws.send(JSON.stringify({
        action: 'start',
        asset: document.getElementById('sel-asset').value,
        strategy: document.getElementById('sel-strategy').value,
        start: document.getElementById('inp-start').value,
        end: document.getElementById('inp-end').value,
        speed: currentSpeed,
      }));
    }
  });

  // Pause
  btnPause.addEventListener('click', () => {
    ws.send(JSON.stringify({ action: 'pause' }));
    setState('paused');
  });

  // Stop
  btnStop.addEventListener('click', () => {
    ws.send(JSON.stringify({ action: 'stop' }));
    setState('ready');
    progFill.style.width = '0%';
    statusMsg.textContent = 'Stopped — configure and press Play';
  });

  // Speed buttons
  document.querySelectorAll('.speed-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      currentSpeed = parseInt(btn.dataset.speed);
      document.querySelectorAll('.speed-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      if (replayState === 'playing' || replayState === 'paused') {
        ws.send(JSON.stringify({ action: 'speed', value: currentSpeed }));
      }
    });
  });

  // Minimize
  const minBtn = document.getElementById('minimize-btn');
  minBtn.addEventListener('click', () => {
    body_.classList.toggle('collapsed');
    minBtn.textContent = body_.classList.contains('collapsed') ? '\u2795' : '\u2796';
  });

  // Toggle trade log
  toggleBtn.addEventListener('click', () => {
    tradeLog.classList.toggle('open');
    const arrow = tradeLog.classList.contains('open') ? '\u25BC' : '\u25B2';
    toggleBtn.textContent = `${arrow} Trades (${tradeCount})`;
  });

  // Draggable panel
  initDraggable(panel, header);
}

function setState(state) {
  replayState = state;
  pill.className = 'live-pill ' + state;
  pill.textContent = state.toUpperCase();

  btnPlay.disabled = (state === 'loading' || state === 'playing');
  btnPause.disabled = (state !== 'playing');
  btnStop.disabled = (state === 'ready' || state === 'loading');

  if (state === 'playing') {
    btnPlay.textContent = '\u25B6 Play';
  } else if (state === 'paused') {
    btnPlay.textContent = '\u25B6 Resume';
    btnPlay.disabled = false;
  } else {
    btnPlay.textContent = '\u25B6 Play';
  }
}

// ── Draggable ──────────────────────────────────────────────
function initDraggable(el, handle) {
  let isDrag = false, ox = 0, oy = 0;
  handle.addEventListener('mousedown', (e) => {
    if (e.target.tagName === 'BUTTON') return;
    isDrag = true;
    ox = e.clientX - el.getBoundingClientRect().left;
    oy = e.clientY - el.getBoundingClientRect().top;
    handle.classList.add('dragging');
    e.preventDefault();
  });
  document.addEventListener('mousemove', (e) => {
    if (!isDrag) return;
    let x = e.clientX - ox;
    let y = e.clientY - oy;
    x = Math.max(0, Math.min(x, window.innerWidth - el.offsetWidth));
    y = Math.max(0, Math.min(y, window.innerHeight - el.offsetHeight));
    el.style.left = x + 'px';
    el.style.top = y + 'px';
    el.style.right = 'auto';
  });
  document.addEventListener('mouseup', () => {
    if (isDrag) { isDrag = false; handle.classList.remove('dragging'); }
  });
}

// ── Helpers ────────────────────────────────────────────────
function fmtTime(ts) {
  if (!ts) return '\u2014';
  const d = new Date(ts * 1000);
  return d.toISOString().replace('T', ' ').slice(0, 16);
}
</script>
</body>
</html>"""
