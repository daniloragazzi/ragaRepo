"""
Tests for TelegramNotifier — event formatting and send logic.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from robo.core.event_bus import EventBus
from robo.core.events import Direction, EventType, Signal
from robo.execution.position_tracker import Position
from robo.notifications.telegram_notifier import TelegramNotifier


@pytest.fixture
def bus():
    return EventBus()


# ── Configuration Tests ───────────────────────────────────────────

def test_disabled_without_token(bus):
    """TelegramNotifier is disabled when token is not set."""
    notifier = TelegramNotifier(bus=bus, token="", chat_id="")
    notifier.start()
    assert not notifier._enabled


def test_disabled_without_chat_id(bus):
    """TelegramNotifier is disabled when chat_id is not set."""
    notifier = TelegramNotifier(bus=bus, token="fake-token", chat_id="")
    notifier.start()
    assert not notifier._enabled


def test_disabled_when_explicitly_off(bus):
    """TelegramNotifier respects enabled=False."""
    notifier = TelegramNotifier(
        bus=bus, token="fake-token", chat_id="123", enabled=False,
    )
    notifier.start()
    assert not notifier._enabled


# ── Duration Formatting ──────────────────────────────────────────

def test_duration_hours_minutes():
    pos = Position(
        position_id="test",
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        strategy_name="test",
        opened_at=datetime(2026, 1, 1, 10, 0),
        closed_at=datetime(2026, 1, 1, 12, 30),
    )
    assert TelegramNotifier._duration(pos) == "2h 30m"


def test_duration_minutes_only():
    pos = Position(
        position_id="test",
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        strategy_name="test",
        opened_at=datetime(2026, 1, 1, 10, 0),
        closed_at=datetime(2026, 1, 1, 10, 45),
    )
    assert TelegramNotifier._duration(pos) == "45m"


def test_duration_no_times():
    pos = Position(
        position_id="test",
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        strategy_name="test",
    )
    assert TelegramNotifier._duration(pos) == "N/A"


# ── Message Formatting (via handlers) ─────────────────────────────

@pytest.mark.asyncio
async def test_signal_message_format(bus):
    """Signal handler formats message correctly."""
    notifier = TelegramNotifier(
        bus=bus, token="fake", chat_id="123", enabled=True,
    )
    # Mock the bot and _send
    notifier._enabled = True
    notifier._bot = MagicMock()
    notifier._send = AsyncMock()

    signal = Signal(
        strategy_name="rsi_1h",
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        timeframe="1h",
        signal_price=50000.0,
        invalidation_price=49000.0,
        rsi_value=28.5,
    )
    await notifier._on_signal(signal)

    notifier._send.assert_called_once()
    msg = notifier._send.call_args[0][0]
    assert "Signal Generated" in msg
    assert "rsi_1h" in msg
    assert "LONG" in msg
    assert "28.5" in msg


@pytest.mark.asyncio
async def test_position_opened_message(bus):
    """Position opened formats all key fields."""
    notifier = TelegramNotifier(
        bus=bus, token="fake", chat_id="123", enabled=True,
    )
    notifier._enabled = True
    notifier._bot = MagicMock()
    notifier._send = AsyncMock()

    pos = Position(
        position_id="test",
        pair="BTC/USDT:USDT",
        direction=Direction.LONG,
        strategy_name="rsi_1h",
        avg_entry_price=50000.0,
        filled_size=0.01,
        stop_price=49000.0,
        partial_target=51000.0,
        final_target=53000.0,
        planned_risk_usdt=10.0,
    )
    await notifier._on_position_opened(pos)

    msg = notifier._send.call_args[0][0]
    assert "Position Opened" in msg
    assert "50000" in msg
    assert "49000" in msg


@pytest.mark.asyncio
async def test_position_closed_message(bus):
    """Position closed includes PnL and reason."""
    notifier = TelegramNotifier(
        bus=bus, token="fake", chat_id="123", enabled=True,
    )
    notifier._enabled = True
    notifier._bot = MagicMock()
    notifier._send = AsyncMock()

    pos = Position(
        position_id="test",
        pair="BTC/USDT:USDT",
        direction=Direction.SHORT,
        strategy_name="rsi_1h",
        avg_entry_price=50000.0,
        realized_pnl=-5.50,
        close_reason="stop",
        opened_at=datetime(2026, 1, 1, 10, 0),
        closed_at=datetime(2026, 1, 1, 11, 15),
    )
    await notifier._on_position_closed(pos)

    msg = notifier._send.call_args[0][0]
    assert "Position Closed" in msg
    assert "-5.50" in msg
    assert "stop" in msg
    assert "1h 15m" in msg


@pytest.mark.asyncio
async def test_send_noop_when_disabled(bus):
    """_send does nothing when disabled."""
    notifier = TelegramNotifier(bus=bus, token="", chat_id="")
    notifier._enabled = False
    # Should not raise
    await notifier._send("test message")
