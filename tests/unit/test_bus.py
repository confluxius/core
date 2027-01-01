import asyncio
from dataclasses import dataclass

import pytest

from confluxius.core.bus import EventBus, SubscriptionClosed
from confluxius.core.events import Event


@dataclass(frozen=True, slots=True)
class Ping(Event):
    n: int


@dataclass(frozen=True, slots=True)
class Other(Event):
    pass


def test_subscriber_receives_only_its_event_type():
    async def scenario():
        bus = EventBus()
        pings = bus.subscribe(Ping, name="pings")
        bus.publish(Other())
        bus.publish(Ping(1))
        assert await pings.get() == Ping(1)
        assert pings.pending == 0

    asyncio.run(scenario())


def test_subscribing_to_the_base_type_receives_everything():
    async def scenario():
        bus = EventBus()
        everything = bus.subscribe(Event, name="all")
        bus.publish(Other())
        bus.publish(Ping(1))
        assert [await everything.get(), await everything.get()] == [Other(), Ping(1)]

    asyncio.run(scenario())


def test_full_queue_drops_oldest_and_counts_without_affecting_others():
    async def scenario():
        bus = EventBus()
        slow = bus.subscribe(Ping, name="slow", maxsize=2)
        fast = bus.subscribe(Ping, name="fast", maxsize=10)
        for n in range(1, 6):
            bus.publish(Ping(n))
        assert slow.dropped == 3
        assert [await slow.get(), await slow.get()] == [Ping(4), Ping(5)]
        assert fast.dropped == 0
        assert fast.pending == 5

    asyncio.run(scenario())


def test_publish_without_subscribers_does_nothing():
    EventBus().publish(Ping(1))


def test_close_wakes_a_waiting_reader_and_stops_delivery():
    async def scenario():
        bus = EventBus()
        subscription = bus.subscribe(Ping, name="closing")
        reader = asyncio.create_task(subscription.get())
        await asyncio.sleep(0)
        subscription.close()
        with pytest.raises(SubscriptionClosed):
            await reader
        bus.publish(Ping(1))
        assert subscription.pending == 0

    asyncio.run(scenario())


def test_maxsize_below_one_is_rejected():
    with pytest.raises(ValueError):
        EventBus().subscribe(Ping, name="bad", maxsize=0)


def test_drain_takes_at_most_the_limit_and_leaves_the_rest_in_order():
    async def scenario():
        bus = EventBus()
        pings = bus.subscribe(Ping, name="pings")
        for n in range(3):
            bus.publish(Ping(n))
        assert pings.drain(2) == [Ping(0), Ping(1)]
        assert pings.drain(5) == [Ping(2)]
        assert pings.drain() == []

    asyncio.run(scenario())
