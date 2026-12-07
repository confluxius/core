"""The shared send loop of export plugins: order of messages and values, pushes, refresh."""

import asyncio
import logging
from datetime import UTC, datetime
from decimal import Decimal

from confluxius.plugin_api import CommunicationError, Message, Quality, StateView
from confluxius.plugin_api.export import ExportRunner, Selection

AT = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


def view(entity_id="sensor.a", value=1):
    return StateView(
        entity_uid=f"uid:{entity_id}",
        entity_id=entity_id,
        value=Decimal(value),
        measured_at=AT,
        quality=Quality.VALID,
        unit="W",
        integration="dev1",
        device_key="SN1",
    )


def message(topic, payload=b"x"):
    return Message(topic, payload, 0, True)


class FakeFeed:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.dropped = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.queue.get()


class FakeConnection:
    def __init__(self):
        self.connections = 0
        self.changed = asyncio.Event()
        self.published = []
        self.failures = []
        self.closed = False

    def connect(self):
        self.connections += 1
        self.changed.set()
        self.changed = asyncio.Event()

    async def wait_connected(self, after=0):
        while True:
            if self.closed:
                raise CommunicationError("closed")
            if self.connections > after:
                return self.connections
            await self.changed.wait()

    async def publish(self, topic, payload, *, qos=0, retain=False):
        if self.failures:
            raise self.failures.pop(0)
        self.published.append(topic)


class FakeContext:
    def __init__(self, snapshot=()):
        self.snapshot = list(snapshot)
        self.feed = FakeFeed()
        self.sleeps = []
        self.log = logging.getLogger("test.export_runner")
        self.deselected = set()  # entity uids the target no longer gets

    def is_exported(self, entity_uid):
        return entity_uid not in self.deselected

    def subscribe_states(self, maxsize=100):
        self.maxsize = maxsize
        return self.feed

    def snapshot_states(self):
        return list(self.snapshot)

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        await asyncio.sleep(0)


def encode(view):
    return Message(f"v/{view.entity_id}", str(view.value).encode(), 0, True)


async def settle(turns=50):
    for _ in range(turns):
        await asyncio.sleep(0)


def make(on_connected=lambda: (), snapshot=()):
    context = FakeContext(snapshot)
    connection = FakeConnection()
    runner = ExportRunner(context, connection, Selection(), encode, on_connected=on_connected)
    return context, connection, runner


async def finish(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def test_on_connected_messages_go_out_before_pushed_messages_and_values():
    async def scenario():
        context, connection, runner = make(lambda: [message("c1"), message("c2")])
        task = asyncio.create_task(runner.run())
        runner.push([message("p1")])
        await context.feed.queue.put(view("sensor.v"))
        await settle()
        assert connection.published == []  # nothing before the first connection
        connection.connect()
        await settle()
        assert connection.published == ["c1", "c2", "p1", "v/sensor.v"]
        await finish(task)

    asyncio.run(scenario())


def test_push_keeps_the_newest_message_per_topic():
    async def scenario():
        _context, connection, runner = make()
        task = asyncio.create_task(runner.run())
        runner.push([message("p1", b"old"), message("p2")])
        runner.push([message("p1", b"new")])
        sent = []
        original = connection.publish

        async def recording(topic, payload, *, qos=0, retain=False):
            sent.append((topic, payload))
            await original(topic, payload, qos=qos, retain=retain)

        connection.publish = recording
        connection.connect()
        await settle()
        assert sent == [("p1", b"new"), ("p2", b"x")]
        await finish(task)

    asyncio.run(scenario())


def test_a_burst_message_drops_a_queued_message_of_the_same_topic():
    async def scenario():
        _context, connection, runner = make(lambda: [message("c1")])
        task = asyncio.create_task(runner.run())
        runner.push([message("c1"), message("p2")])
        connection.connect()
        await settle()
        assert connection.published == ["c1", "p2"]
        await finish(task)

    asyncio.run(scenario())


def test_refresh_resends_on_connected_and_the_snapshot_without_a_new_connection():
    async def scenario():
        _context, connection, runner = make(lambda: [message("c1")], snapshot=[view("sensor.s")])
        task = asyncio.create_task(runner.run())
        connection.connect()
        await settle()
        assert connection.published == ["c1", "v/sensor.s"]
        runner.refresh()
        await settle()
        assert connection.published == ["c1", "v/sensor.s", "c1", "v/sensor.s"]
        assert connection.connections == 1
        await finish(task)

    asyncio.run(scenario())


def test_refresh_before_the_first_connection_waits_for_it():
    async def scenario():
        _context, connection, runner = make(lambda: [message("c1")])
        task = asyncio.create_task(runner.run())
        runner.refresh()
        await settle()
        assert connection.published == []
        connection.connect()
        await settle()
        assert connection.published == ["c1"]
        await finish(task)

    asyncio.run(scenario())


def test_failed_pushed_message_goes_out_after_the_next_connection():
    async def scenario():
        _context, connection, runner = make(lambda: [message("c1")])
        task = asyncio.create_task(runner.run())
        connection.connect()
        await settle()
        connection.failures = [CommunicationError("connection_closed")]
        runner.push([message("p1")])
        await settle()
        assert connection.published == ["c1"]
        connection.connect()
        await settle()
        assert connection.published == ["c1", "c1", "p1"]  # the burst again, then the message
        await finish(task)

    asyncio.run(scenario())


def test_failed_message_waits_for_the_backoff_and_goes_first():
    async def scenario():
        context, connection, runner = make()
        task = asyncio.create_task(runner.run())
        connection.connect()
        await settle()
        connection.failures = [CommunicationError("response_timeout")]
        runner.push([message("p1"), message("p2")])
        await settle()
        assert context.sleeps == [1.0]
        assert connection.published == ["p1", "p2"]
        await finish(task)

    asyncio.run(scenario())


def test_on_connected_is_consumed_lazily():
    async def scenario():
        pulled = []

        def burst():
            for number in range(5):
                pulled.append(number)
                yield message(f"c{number}")

        _context, connection, runner = make(burst)
        gate = asyncio.Event()
        original = connection.publish

        async def slow(topic, payload, *, qos=0, retain=False):
            await gate.wait()
            await original(topic, payload, qos=qos, retain=retain)

        connection.publish = slow
        task = asyncio.create_task(runner.run())
        connection.connect()
        await settle()
        assert pulled == [0]  # the first message is waiting in publish
        gate.set()
        await settle()
        assert pulled == [0, 1, 2, 3, 4]
        assert connection.published == [f"c{n}" for n in range(5)]
        await finish(task)

    asyncio.run(scenario())


def test_messages_sent_counts_messages_not_values():
    async def scenario():
        context, connection, runner = make(lambda: [message("c1"), message("c2")])
        task = asyncio.create_task(runner.run())
        connection.connect()
        await context.feed.queue.put(view("sensor.v"))
        await settle()
        assert runner.messages_sent == 2
        assert runner.counters()["sent"] == 1
        assert set(runner.counters()) == {"sent", "coalesced", "dropped", "send_errors", "pending"}
        await finish(task)

    asyncio.run(scenario())


def test_a_waiting_value_that_was_deselected_never_goes_out():
    async def scenario():
        context, connection, runner = make()
        task = asyncio.create_task(runner.run())
        await context.feed.queue.put(view("sensor.v"))
        await context.feed.queue.put(view("sensor.w"))
        await settle()  # both wait: no connection yet
        context.deselected.add("uid:sensor.v")
        connection.connect()
        await settle()
        assert connection.published == ["v/sensor.w"]
        assert runner.counters()["pending"] == 0
        await finish(task)

    asyncio.run(scenario())


def test_a_failed_value_that_was_deselected_is_not_sent_again():
    async def scenario():
        context, connection, runner = make()
        connection.failures.append(CommunicationError("connection_closed"))
        task = asyncio.create_task(runner.run())
        connection.connect()
        await context.feed.queue.put(view("sensor.v"))
        await settle()  # the send failed, the value waits for the next connection
        assert connection.published == [] and runner.counters()["pending"] == 1
        context.deselected.add("uid:sensor.v")
        connection.connect()
        await settle()
        assert connection.published == []
        await finish(task)

    asyncio.run(scenario())
