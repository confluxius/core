"""In-process event bus.

publish() never blocks and never raises because of a subscriber. Every subscriber
has its own bounded queue; when it is full the oldest event is dropped and counted,
so a slow subscriber sees the most recent events and nobody else is slowed down.
"""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Generic, TypeVar

from confluxius.core.events import Event

E = TypeVar("E", bound=Event)


class SubscriptionClosed(Exception):
    """Raised by Subscription.get() once the subscription is closed and drained."""


class Subscription(Generic[E]):
    def __init__(self, bus: EventBus, event_type: type[E], name: str, maxsize: int) -> None:
        self.event_type = event_type
        self.name = name
        self.dropped = 0
        self._bus = bus
        self._maxsize = maxsize
        self._items: deque[E] = deque()
        self._wakeup = asyncio.Event()
        self._closed = False
        self._poked = False

    @property
    def pending(self) -> int:
        return len(self._items)

    async def get(self) -> E:
        while not self._items:
            if self._closed:
                raise SubscriptionClosed(self.name)
            self._wakeup.clear()
            await self._wakeup.wait()
        return self._items.popleft()

    async def wait(self) -> None:
        """Return as soon as an event is queued or `poke()` was called since the last return,
        without taking anything from the queue. Raises SubscriptionClosed once closed."""
        while not (self._items or self._poked):
            if self._closed:
                raise SubscriptionClosed(self.name)
            self._wakeup.clear()
            await self._wakeup.wait()
        if self._closed:
            raise SubscriptionClosed(self.name)
        self._poked = False

    def poke(self) -> None:
        """Wake a `wait()` although no event was queued."""
        self._poked = True
        self._wakeup.set()

    def drain(self, limit: int | None = None) -> list[E]:
        """Remove and return the queued events (at most `limit`), oldest first, without waiting."""
        count = len(self._items) if limit is None else min(limit, len(self._items))
        return [self._items.popleft() for _ in range(count)]

    def close(self) -> None:
        self._closed = True
        self._bus._remove(self)
        self._wakeup.set()

    def _offer(self, event: E) -> None:
        if len(self._items) >= self._maxsize:
            self._items.popleft()
            self.dropped += 1
        self._items.append(event)
        self._wakeup.set()


class EventBus:
    def __init__(self) -> None:
        self._subscriptions: list[Subscription] = []

    def subscribe(self, event_type: type[E], *, name: str, maxsize: int = 100) -> Subscription[E]:
        if maxsize < 1:
            raise ValueError("maxsize must be at least 1")
        subscription = Subscription(self, event_type, name, maxsize)
        self._subscriptions.append(subscription)
        return subscription

    def publish(self, event: Event) -> None:
        for subscription in tuple(self._subscriptions):
            if isinstance(event, subscription.event_type):
                subscription._offer(event)

    def _remove(self, subscription: Subscription) -> None:
        if subscription in self._subscriptions:
            self._subscriptions.remove(subscription)
