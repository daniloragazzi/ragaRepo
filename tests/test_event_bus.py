"""
Tests for core/event_bus.py
"""
import asyncio

import pytest

from robo.core.event_bus import EventBus
from robo.core.events import EventType


class TestEventBus:
    @pytest.fixture
    def bus(self):
        return EventBus(queue_size=100)

    # ── Subscribe / Publish ───────────────────────────────────────

    @pytest.mark.asyncio
    async def test_handler_receives_payload(self, bus):
        received = []

        @bus.on(EventType.CANDLE_CLOSED)
        async def handler(payload):
            received.append(payload)

        await bus.publish_now(EventType.CANDLE_CLOSED, payload={"close": 100.0})
        assert received == [{"close": 100.0}]

    @pytest.mark.asyncio
    async def test_multiple_handlers_all_called(self, bus):
        calls = []

        @bus.on(EventType.SIGNAL_GENERATED)
        async def h1(p): calls.append("h1")

        @bus.on(EventType.SIGNAL_GENERATED)
        async def h2(p): calls.append("h2")

        await bus.publish_now(EventType.SIGNAL_GENERATED, payload=None)
        assert calls == ["h1", "h2"]

    @pytest.mark.asyncio
    async def test_no_handler_for_event_type_is_silent(self, bus):
        # Should not raise
        await bus.publish_now(EventType.HEARTBEAT, payload=None)

    @pytest.mark.asyncio
    async def test_handler_error_does_not_crash_bus(self, bus):
        results = []

        @bus.on(EventType.CANDLE_CLOSED)
        async def bad_handler(p):
            raise RuntimeError("intentional error")

        @bus.on(EventType.CANDLE_CLOSED)
        async def good_handler(p):
            results.append("ok")

        await bus.publish_now(EventType.CANDLE_CLOSED, payload=None)
        assert results == ["ok"]

    # ── Queue ─────────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_publish_enqueues_event(self, bus):
        await bus.publish(EventType.HEARTBEAT, payload="ping")
        assert bus.queue_size == 1

    @pytest.mark.asyncio
    async def test_queue_full_does_not_raise(self):
        tiny_bus = EventBus(queue_size=2)
        await tiny_bus.publish(EventType.HEARTBEAT)
        await tiny_bus.publish(EventType.HEARTBEAT)
        # Third publish hits full queue — should log error but not raise
        await tiny_bus.publish(EventType.HEARTBEAT)

    # ── Unsubscribe ───────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_unsubscribe_removes_handler(self, bus):
        calls = []

        async def handler(p): calls.append(p)

        bus.subscribe(EventType.CANDLE_CLOSED, handler)
        bus.unsubscribe(EventType.CANDLE_CLOSED, handler)
        await bus.publish_now(EventType.CANDLE_CLOSED, payload="x")
        assert calls == []

    # ── Handler count ─────────────────────────────────────────────

    def test_handler_count(self, bus):
        async def h1(p): pass
        async def h2(p): pass

        bus.subscribe(EventType.MSS_CONFIRMED, h1)
        bus.subscribe(EventType.MSS_CONFIRMED, h2)
        assert bus.handler_count(EventType.MSS_CONFIRMED) == 2
        assert bus.handler_count(EventType.CANDLE_CLOSED) == 0

    # ── Start / Stop (dispatch loop) ──────────────────────────────

    @pytest.mark.asyncio
    async def test_start_stop_processes_queued_events(self, bus):
        received = []

        @bus.on(EventType.CANDLE_CLOSED)
        async def handler(p):
            received.append(p)

        # Pre-enqueue events, then start+stop quickly
        await bus.publish(EventType.CANDLE_CLOSED, payload=1)
        await bus.publish(EventType.CANDLE_CLOSED, payload=2)

        task = asyncio.create_task(bus.start())
        await asyncio.sleep(0.05)   # let the loop drain the queue
        await bus.stop()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        assert received == [1, 2]
