"""
RoboRagazzi — Async Event Bus
Lightweight publish/subscribe bus using asyncio queues.
Supports multiple subscribers per event type and error isolation.
"""
from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any, Callable, Coroutine

from robo.core.events import EventType
from robo.core.logger import get_logger

logger = get_logger(__name__)

# Type alias for async handler functions
Handler = Callable[[Any], Coroutine[Any, Any, None]]


class EventBus:
    """
    Central async event bus.

    Usage:
        bus = EventBus()

        # Subscribe
        @bus.on(EventType.CANDLE_CLOSED)
        async def handle_candle(event):
            ...

        # Publish
        await bus.publish(EventType.CANDLE_CLOSED, payload=candle)

        # Run the dispatch loop
        await bus.start()
    """

    def __init__(self, queue_size: int = 1000) -> None:
        self._handlers: dict[EventType, list[Handler]] = defaultdict(list)
        self._queue: asyncio.Queue[tuple[EventType, Any]] = asyncio.Queue(maxsize=queue_size)
        self._running = False

    # ── Registration ──────────────────────────────────────────────

    def on(self, event_type: EventType) -> Callable[[Handler], Handler]:
        """Decorator to register an async handler for an event type."""
        def decorator(fn: Handler) -> Handler:
            self.subscribe(event_type, fn)
            return fn
        return decorator

    def subscribe(self, event_type: EventType, handler: Handler) -> None:
        """Register a handler for an event type."""
        self._handlers[event_type].append(handler)
        logger.debug(f"Subscribed {handler.__qualname__} → {event_type.name}")

    def unsubscribe(self, event_type: EventType, handler: Handler) -> None:
        """Remove a previously registered handler."""
        try:
            self._handlers[event_type].remove(handler)
        except ValueError:
            pass

    # ── Publishing ────────────────────────────────────────────────

    async def publish(self, event_type: EventType, payload: Any = None) -> None:
        """
        Enqueue an event for async dispatch.
        Non-blocking — returns immediately after enqueue.
        """
        try:
            self._queue.put_nowait((event_type, payload))
        except asyncio.QueueFull:
            logger.error(
                f"EventBus queue full ({self._queue.maxsize}). "
                f"Dropping event {event_type.name}."
            )

    async def publish_now(self, event_type: EventType, payload: Any = None) -> None:
        """
        Dispatch event immediately (bypass queue) — use sparingly.
        Useful when caller needs handlers to complete before continuing.
        """
        await self._dispatch(event_type, payload)

    # ── Dispatch Loop ─────────────────────────────────────────────

    async def start(self) -> None:
        """Run the event dispatch loop until stop() is called."""
        self._running = True
        logger.info("EventBus started.")
        while self._running:
            try:
                event_type, payload = await asyncio.wait_for(
                    self._queue.get(), timeout=1.0
                )
                await self._dispatch(event_type, payload)
                self._queue.task_done()
            except asyncio.TimeoutError:
                continue
            except Exception as exc:
                logger.exception(f"EventBus dispatch loop error: {exc}")

    async def stop(self) -> None:
        """Signal the dispatch loop to exit after draining the queue."""
        self._running = False
        # Flush remaining events
        while not self._queue.empty():
            try:
                event_type, payload = self._queue.get_nowait()
                await self._dispatch(event_type, payload)
                self._queue.task_done()
            except asyncio.QueueEmpty:
                break
        logger.info("EventBus stopped.")

    async def _dispatch(self, event_type: EventType, payload: Any) -> None:
        """Call all registered handlers for event_type, isolating errors."""
        handlers = self._handlers.get(event_type, [])
        if not handlers:
            return

        for handler in handlers:
            try:
                await handler(payload)
            except Exception as exc:
                logger.exception(
                    f"Handler {handler.__qualname__} raised on {event_type.name}: {exc}"
                )

    # ── Introspection ─────────────────────────────────────────────

    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    def handler_count(self, event_type: EventType) -> int:
        return len(self._handlers.get(event_type, []))
