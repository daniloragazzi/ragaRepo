"""
RoboRagazzi — Dashboard Server

FastAPI application serving:
  - REST API: positions, trades, metrics, candles
  - WebSocket: real-time event push to browser
  - Static HTML/JS: dashboard frontend

The server runs in a background asyncio task alongside the
main trading event loop.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any, List, Optional, Set

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from robo.core.event_bus import EventBus
from robo.core.events import EventType
from robo.core.logger import get_logger
from robo.execution.position_tracker import Position, PositionTracker
from robo.market_data.ohlcv_store import OHLCVStore
from robo.persistence.trade_persistence import TradePersistence

logger = get_logger(__name__)


class DashboardServer:
    """
    Web dashboard for monitoring trades in real-time.
    """

    def __init__(
        self,
        bus: EventBus,
        store: OHLCVStore,
        position_tracker: PositionTracker,
        host: str = "0.0.0.0",
        port: int = 8080,
    ) -> None:
        self._bus = bus
        self._store = store
        self._tracker = position_tracker
        self._host = host
        self._port = port

        self._app = FastAPI(title="RoboRagazzi Dashboard", version="0.1.0")
        self._ws_clients: Set[WebSocket] = set()
        self._event_log: list[dict[str, Any]] = []  # recent events for new connections
        self._max_event_log = 100
        self._server_task: Optional[asyncio.Task] = None

        self._setup_routes()
        self._setup_event_subscriptions()

    def _setup_routes(self) -> None:
        """Register REST and WebSocket endpoints."""
        app = self._app

        # ── REST API ─────────────────────────────────────────────

        @app.get("/api/positions")
        async def get_positions():
            """Get all open positions."""
            positions = self._tracker.get_open_positions()
            return [self._position_to_dict(p) for p in positions]

        @app.get("/api/positions/all")
        async def get_all_positions():
            """Get all positions (including closed)."""
            positions = self._tracker.get_all_positions()
            return [self._position_to_dict(p) for p in positions]

        @app.get("/api/trades")
        async def get_trades(limit: int = 50, pair: Optional[str] = None):
            """Get closed trades from DB."""
            return await TradePersistence.get_closed_trades(limit=limit, pair=pair)

        @app.get("/api/metrics")
        async def get_metrics(pair: Optional[str] = None):
            """Get trading metrics."""
            return await TradePersistence.get_metrics(pair=pair)

        @app.get("/api/equity")
        async def get_equity(pair: Optional[str] = None):
            """Get equity curve data."""
            return await TradePersistence.get_equity_curve(pair=pair)

        @app.get("/api/candles/{pair}/{timeframe}")
        async def get_candles(pair: str, timeframe: str, limit: int = 200):
            """Get closed candles for charting."""
            # pair comes URL-encoded: BTC-USDT-USDT → BTC/USDT:USDT
            decoded_pair = pair.replace("-", "/", 1).replace("-", ":", 1)
            candles = self._store.get_closed(decoded_pair, timeframe, limit=limit)
            return [
                {
                    "time": int(c.timestamp.timestamp()),
                    "open": c.open,
                    "high": c.high,
                    "low": c.low,
                    "close": c.close,
                    "volume": c.volume,
                }
                for c in candles
            ]

        @app.get("/api/events")
        async def get_events(limit: int = 50):
            """Get recent event log."""
            return self._event_log[-limit:]

        # ── WebSocket ────────────────────────────────────────────

        @app.websocket("/ws")
        async def websocket_endpoint(ws: WebSocket):
            await ws.accept()
            self._ws_clients.add(ws)
            logger.info(f"Dashboard WS client connected ({len(self._ws_clients)} total)")
            try:
                # Send recent events to new client
                for event in self._event_log[-20:]:
                    await ws.send_json(event)
                # Keep connection alive
                while True:
                    # Client can send ping/pong or commands
                    data = await ws.receive_text()
                    # Echo back for health check
                    if data == "ping":
                        await ws.send_text("pong")
            except WebSocketDisconnect:
                pass
            finally:
                self._ws_clients.discard(ws)
                logger.info(
                    f"Dashboard WS client disconnected "
                    f"({len(self._ws_clients)} remaining)"
                )

        # ── Static files (frontend) ─────────────────────────────

        import os
        static_dir = os.path.join(os.path.dirname(__file__), "static")
        if os.path.isdir(static_dir):
            app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

    def _setup_event_subscriptions(self) -> None:
        """Subscribe to key events for WebSocket push."""
        events_to_track = [
            EventType.CANDLE_CLOSED,
            EventType.SIGNAL_GENERATED,
            EventType.MSS_CONFIRMED,
            EventType.ORDERS_PLANNED,
            EventType.ORDERS_APPROVED,
            EventType.ORDER_CREATED,
            EventType.ORDER_FILLED,
            EventType.ORDER_CANCELLED,
            EventType.POSITION_OPENED,
            EventType.PARTIAL_TARGET_HIT,
            EventType.STOP_MOVED_BREAKEVEN,
            EventType.POSITION_CLOSED,
        ]
        for event_type in events_to_track:
            self._bus.subscribe(event_type, self._make_ws_handler(event_type))

    def _make_ws_handler(self, event_type: EventType):
        """Create an async handler that broadcasts events to WS clients."""
        async def handler(payload: Any) -> None:
            msg = self._serialize_event(event_type, payload)
            self._event_log.append(msg)
            if len(self._event_log) > self._max_event_log:
                self._event_log = self._event_log[-self._max_event_log:]

            # Broadcast to all connected clients
            disconnected = set()
            for ws in self._ws_clients:
                try:
                    await ws.send_json(msg)
                except Exception:
                    disconnected.add(ws)
            self._ws_clients -= disconnected

        handler.__qualname__ = f"DashboardServer._ws_{event_type.name}"
        return handler

    # ── Serialization ─────────────────────────────────────────────

    @staticmethod
    def _serialize_event(event_type: EventType, payload: Any) -> dict[str, Any]:
        """Convert an event payload to a JSON-safe dict."""
        msg: dict[str, Any] = {
            "type": event_type.name,
            "timestamp": datetime.utcnow().isoformat(),
        }

        if hasattr(payload, "pair"):
            msg["pair"] = payload.pair

        if event_type == EventType.CANDLE_CLOSED:
            msg["data"] = {
                "timeframe": payload.timeframe,
                "close": payload.close,
                "high": payload.high,
                "low": payload.low,
                "volume": payload.volume,
            }
        elif event_type in (
            EventType.POSITION_OPENED,
            EventType.PARTIAL_TARGET_HIT,
            EventType.POSITION_CLOSED,
            EventType.STOP_MOVED_BREAKEVEN,
        ):
            msg["data"] = DashboardServer._position_to_dict(payload)
        elif event_type in (EventType.ORDER_CREATED, EventType.ORDER_FILLED, EventType.ORDER_CANCELLED):
            msg["data"] = {
                "order_id": payload.exchange_order_id,
                "direction": payload.direction.value if hasattr(payload.direction, "value") else str(payload.direction),
                "price": payload.price,
                "size": payload.size,
                "status": payload.status,
                "role": payload.metadata.get("role", "") if hasattr(payload, "metadata") else "",
            }
        elif event_type == EventType.SIGNAL_GENERATED:
            msg["data"] = {
                "strategy": payload.strategy_name,
                "direction": payload.direction.value,
                "signal_price": payload.signal_price,
                "rsi": payload.rsi_value,
            }
        elif event_type == EventType.MSS_CONFIRMED:
            msg["data"] = {
                "direction": payload.direction.value,
                "swing_high": payload.swing_high,
                "swing_low": payload.swing_low,
            }
        else:
            msg["data"] = str(payload)

        return msg

    @staticmethod
    def _position_to_dict(pos: Position) -> dict[str, Any]:
        """Convert a Position to a JSON-safe dict."""
        return {
            "position_id": pos.position_id,
            "pair": pos.pair,
            "direction": pos.direction.value,
            "strategy": pos.strategy_name,
            "status": pos.status,
            "planned_size": pos.planned_size,
            "filled_size": pos.filled_size,
            "closed_size": pos.closed_size,
            "remaining_size": pos.remaining_size,
            "avg_entry_price": round(pos.avg_entry_price, 4) if pos.avg_entry_price else 0,
            "stop_price": round(pos.stop_price, 4) if pos.stop_price else 0,
            "partial_target": round(pos.partial_target, 4) if pos.partial_target else 0,
            "final_target": round(pos.final_target, 4) if pos.final_target else 0,
            "realized_pnl": round(pos.realized_pnl, 2),
            "partial_hit": pos.partial_hit,
            "stop_at_breakeven": pos.stop_at_breakeven,
            "opened_at": pos.opened_at.isoformat() if pos.opened_at else None,
            "closed_at": pos.closed_at.isoformat() if pos.closed_at else None,
            "close_reason": pos.close_reason,
        }

    # ── Server Lifecycle ──────────────────────────────────────────

    async def start(self) -> None:
        """Start the dashboard server as a background task."""
        import uvicorn

        config = uvicorn.Config(
            self._app,
            host=self._host,
            port=self._port,
            log_level="warning",
            access_log=False,
        )
        server = uvicorn.Server(config)
        self._server_task = asyncio.create_task(server.serve())
        logger.info(f"Dashboard started at http://{self._host}:{self._port}")

    async def stop(self) -> None:
        """Stop the dashboard server."""
        if self._server_task:
            self._server_task.cancel()
            try:
                await self._server_task
            except asyncio.CancelledError:
                pass
        # Close all WS connections
        for ws in list(self._ws_clients):
            try:
                await ws.close()
            except Exception:
                pass
        self._ws_clients.clear()
        logger.info("Dashboard stopped.")

    @property
    def app(self) -> FastAPI:
        """Access the FastAPI app (for testing)."""
        return self._app
