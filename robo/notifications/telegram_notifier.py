"""
RoboRagazzi — Telegram Notifier

Subscribes to key EventBus events and sends formatted messages
to a Telegram chat/channel via the Bot API.

Configuration:
  - TELEGRAM_BOT_TOKEN: Bot API token (from @BotFather)
  - TELEGRAM_CHAT_ID: Target chat/channel ID

Sends notifications for:
  - SIGNAL_GENERATED: New strategy signal
  - MSS_CONFIRMED: Market structure shift detected
  - POSITION_OPENED: Position opened with entry details
  - PARTIAL_TARGET_HIT: Partial TP filled, stop moved to breakeven
  - POSITION_CLOSED: Position closed with PnL
  - SYSTEM_ERROR: Critical errors
"""
from __future__ import annotations

import os
from typing import Any, Optional

from robo.core.event_bus import EventBus
from robo.core.events import EventType
from robo.core.logger import get_logger
from robo.execution.position_tracker import Position

logger = get_logger(__name__)


class TelegramNotifier:
    """
    Sends trading notifications to Telegram.

    Uses python-telegram-bot for async HTTP calls.
    Falls back to silent mode if token/chat_id not configured.
    """

    def __init__(
        self,
        bus: EventBus,
        token: Optional[str] = None,
        chat_id: Optional[str] = None,
        enabled: bool = True,
    ) -> None:
        self._bus = bus
        self._token = token or os.getenv("TELEGRAM_BOT_TOKEN", "")
        self._chat_id = chat_id or os.getenv("TELEGRAM_CHAT_ID", "")
        self._enabled = enabled and bool(self._token) and bool(self._chat_id)
        self._bot = None

    def start(self) -> None:
        """Subscribe to events."""
        if not self._enabled:
            logger.warning(
                "TelegramNotifier disabled — "
                "set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to enable"
            )
            return

        try:
            from telegram import Bot
            self._bot = Bot(token=self._token)
        except ImportError:
            logger.warning(
                "python-telegram-bot not installed. "
                "Telegram notifications disabled."
            )
            self._enabled = False
            return

        self._bus.subscribe(EventType.SIGNAL_GENERATED, self._on_signal)
        self._bus.subscribe(EventType.MSS_CONFIRMED, self._on_mss)
        self._bus.subscribe(EventType.POSITION_OPENED, self._on_position_opened)
        self._bus.subscribe(
            EventType.PARTIAL_TARGET_HIT, self._on_partial_target,
        )
        self._bus.subscribe(EventType.POSITION_CLOSED, self._on_position_closed)
        self._bus.subscribe(EventType.SYSTEM_ERROR, self._on_error)
        logger.info("TelegramNotifier started.")

    # ── Event Handlers ────────────────────────────────────────────

    async def _on_signal(self, signal: Any) -> None:
        arrow = "🟢" if signal.direction.value == "long" else "🔴"
        msg = (
            f"{arrow} *Signal Generated*\n"
            f"Strategy: `{signal.strategy_name}`\n"
            f"Pair: `{signal.pair}`\n"
            f"Direction: *{signal.direction.value.upper()}*\n"
            f"Price: `{signal.signal_price:.2f}`\n"
        )
        if signal.rsi_value:
            msg += f"RSI: `{signal.rsi_value:.1f}`\n"
        msg += f"Invalidation: `{signal.invalidation_price:.2f}`"
        await self._send(msg)

    async def _on_mss(self, event: Any) -> None:
        arrow = "🟢" if event.direction.value == "long" else "🔴"
        msg = (
            f"{arrow} *MSS Confirmed*\n"
            f"Pair: `{event.pair}`\n"
            f"Direction: *{event.direction.value.upper()}*\n"
            f"Swing H: `{event.swing_high:.2f}`\n"
            f"Swing L: `{event.swing_low:.2f}`\n"
            f"Range: `{event.range:.2f}`"
        )
        await self._send(msg)

    async def _on_position_opened(self, pos: Position) -> None:
        arrow = "🟢" if pos.direction.value == "long" else "🔴"
        msg = (
            f"{arrow} *Position Opened*\n"
            f"Pair: `{pos.pair}`\n"
            f"Direction: *{pos.direction.value.upper()}*\n"
            f"Strategy: `{pos.strategy_name}`\n"
            f"Entry: `{pos.avg_entry_price:.4f}`\n"
            f"Size: `{pos.filled_size:.6f}`\n"
            f"Stop: `{pos.stop_price:.4f}`\n"
            f"Target 1 (70%): `{pos.partial_target:.4f}`\n"
            f"Target 2 (30%): `{pos.final_target:.4f}`\n"
            f"Risk: `{pos.planned_risk_usdt:.2f} USDT`"
        )
        await self._send(msg)

    async def _on_partial_target(self, pos: Position) -> None:
        msg = (
            f"🎯 *Partial Target Hit*\n"
            f"Pair: `{pos.pair}`\n"
            f"Direction: *{pos.direction.value.upper()}*\n"
            f"Entry: `{pos.avg_entry_price:.4f}`\n"
            f"Partial TP filled\n"
            f"Stop → Breakeven: `{pos.avg_entry_price:.4f}`\n"
            f"Remaining: `{pos.remaining_size:.6f}`\n"
            f"Realized PnL: `{pos.realized_pnl:+.2f} USDT`"
        )
        await self._send(msg)

    async def _on_position_closed(self, pos: Position) -> None:
        emoji = "✅" if pos.realized_pnl >= 0 else "❌"
        msg = (
            f"{emoji} *Position Closed*\n"
            f"Pair: `{pos.pair}`\n"
            f"Direction: *{pos.direction.value.upper()}*\n"
            f"Reason: `{pos.close_reason}`\n"
            f"Entry: `{pos.avg_entry_price:.4f}`\n"
            f"PnL: *{pos.realized_pnl:+.2f} USDT*\n"
            f"Duration: {self._duration(pos)}"
        )
        await self._send(msg)

    async def _on_error(self, error: Any) -> None:
        msg = f"🚨 *System Error*\n```\n{str(error)[:500]}\n```"
        await self._send(msg)

    # ── Helpers ───────────────────────────────────────────────────

    async def _send(self, text: str) -> None:
        """Send a Markdown-formatted message to Telegram."""
        if not self._enabled or not self._bot:
            return
        try:
            await self._bot.send_message(
                chat_id=self._chat_id,
                text=text,
                parse_mode="Markdown",
            )
        except Exception as e:
            logger.error(f"Telegram send failed: {e}")

    @staticmethod
    def _duration(pos: Position) -> str:
        """Human-readable position duration."""
        if not pos.opened_at or not pos.closed_at:
            return "N/A"
        delta = pos.closed_at - pos.opened_at
        hours = int(delta.total_seconds() // 3600)
        minutes = int((delta.total_seconds() % 3600) // 60)
        if hours > 0:
            return f"{hours}h {minutes}m"
        return f"{minutes}m"
