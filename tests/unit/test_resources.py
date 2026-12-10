import asyncio
from typing import ClassVar

import pytest
from broker_fakes import ScriptedProtocol, settle

from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.events import ResourceStateChanged
from confluxius.core.resources import ResourceError, ResourceKind, ResourceManager, ResourceSpec
from confluxius.core.session import SessionLimits
from confluxius.plugin_api import CommunicationError, Credentials, Priority
from confluxius.transports.memory import MemoryTransport

LIMITS = SessionLimits(
    response_timeout=1.0, frame_gap=0.0, max_requests=8, contiguous_max_requests=64
)


def spec(resource_id="bus1", kind=ResourceKind.SERIAL):
    return ResourceSpec(id=resource_id, kind=kind, adapter="modbus_rtu", limits=LIMITS)


def manager_with(clock, keys=frozenset({"serial:/dev/a"})):
    bus = EventBus()
    events = bus.subscribe(ResourceStateChanged, name="test", maxsize=100)
    manager = ResourceManager(clock, bus)
    ours, peer = MemoryTransport.pair(clock, keys=keys)
    manager.register(spec(), ours)
    return manager, ours, peer, events


def test_overlapping_keys_are_rejected():
    clock = FakeClock()
    manager, *_ = manager_with(clock, keys=frozenset({"serial:/dev/a", "hwid:x"}))
    other, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/b", "hwid:x"}))
    with pytest.raises(ResourceError) as raised:
        manager.register(spec("bus2"), other)
    assert raised.value.code == "duplicate_resource" and raised.value.params == {"other": "bus1"}
    assert [info.id for info in manager.info()] == ["bus1"]


def test_unknown_resource_and_stream_without_session():
    clock = FakeClock()
    manager, *_ = manager_with(clock)
    with pytest.raises(ResourceError) as raised:
        manager.session("nope")
    assert raised.value.code == "unknown_resource"
    stream, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/s"}))
    manager.register(spec("meter", ResourceKind.SERIAL_STREAM), stream)
    with pytest.raises(ResourceError) as raised:
        manager.session("meter")
    assert raised.value.code == "not_transactional"


def test_open_failure_marks_failed_and_reopens_with_growing_delay():
    async def scenario():
        clock = FakeClock()
        manager, ours, *_ = manager_with(clock)
        ours.break_link()
        await manager.open_all()
        assert manager.info()[0].status == "failed" and ours.opened == 1
        runner = asyncio.create_task(manager.run())
        attempts = []
        for wait in (5.0, 10.0, 20.0):
            await clock.advance(wait)
            attempts.append(ours.opened)
        ours.repair()
        await clock.advance(40.0)
        assert manager.info()[0].status == "open"
        assert attempts == [2, 3, 4]  # opened counts every call, the failed first one too
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())


def test_io_error_fails_waiters_and_reopens_with_growing_delay(caplog):
    async def scenario():
        clock = FakeClock()
        manager, ours, _, events = manager_with(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        session = manager.session("bus1")

        async def active():
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"x")
                await link.receive(1)

        async def waiting():
            async with session.transaction("2", Priority.SCHEDULED):
                pass

        first = asyncio.create_task(active())
        await clock.advance(0)
        second = asyncio.create_task(waiting())
        await clock.advance(0)
        ours.break_link()  # wakes the pending receive with OSError
        await clock.advance(0)
        results = await asyncio.gather(first, second, return_exceptions=True)
        assert [r.code for r in results] == ["resource_unavailable", "resource_unavailable"]
        assert manager.info()[0].status == "failed"
        ours.repair()
        await clock.advance(5.0)
        assert manager.info()[0].status == "open"
        assert [e.state for e in events.drain()] == ["open", "failed", "open"]
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())
    assert "bus1" in caplog.text and "OSError" in caplog.text  # resource and error type
    assert "memory link broken" not in caplog.text  # never the OS text


def test_session_before_open_all_is_unavailable():
    async def scenario():
        clock = FakeClock()
        manager, *_ = manager_with(clock)
        with pytest.raises(CommunicationError) as raised:
            async with manager.session("bus1").transaction("1", Priority.CONTROL):
                pass
        assert raised.value.code == "resource_unavailable"
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())


class RecordingClose(MemoryTransport):
    timeouts: ClassVar[list[float]] = []

    async def close(self, timeout):
        self.timeouts.append(timeout)
        return await super().close(timeout)


def test_close_gives_a_transport_only_the_time_that_is_left():
    async def scenario():
        clock = FakeClock()
        bus = EventBus()
        manager = ResourceManager(clock, bus)
        RecordingClose.timeouts.clear()
        ours, _peer = RecordingClose.pair(clock, keys=frozenset({"serial:/dev/a"}))
        manager.register(spec(), ours)
        await manager.open_all()
        await manager.close(clock.monotonic())  # no time left at all: no extension
        assert RecordingClose.timeouts == [0.0]

    asyncio.run(scenario())


def test_close_caps_the_time_of_one_transport():
    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        RecordingClose.timeouts.clear()
        ours, _peer = RecordingClose.pair(clock, keys=frozenset({"serial:/dev/a"}))
        manager.register(spec(), ours)
        await manager.open_all()
        await manager.close(clock.monotonic() + 50.0)
        assert RecordingClose.timeouts == [3.0]

    asyncio.run(scenario())


def test_close_with_a_hanging_transport_returns_by_its_deadline():
    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        ours, _peer = HangingClose.pair(clock, keys=frozenset({"serial:/dev/a"}))
        manager.register(spec(), ours)
        await manager.open_all()
        start = clock.monotonic()
        closing = asyncio.create_task(manager.close(start + 2.0))
        await clock.advance(2.0)
        await clock.advance(0.3)  # a small margin beyond the deadline, nothing more
        assert closing.done()
        await closing

    asyncio.run(scenario())


def test_close_refuses_new_work_and_closes_the_transport():
    async def scenario():
        clock = FakeClock()
        manager, ours, *_ = manager_with(clock)
        await manager.open_all()
        await manager.close(clock.monotonic() + 2.0)
        assert ours.closed == 1
        with pytest.raises(CommunicationError) as raised:
            async with manager.session("bus1").transaction("1", Priority.CONTROL):
                pass
        assert raised.value.code == "closed"

    asyncio.run(scenario())


class HangingOpen(MemoryTransport):
    async def open(self):
        self.opened += 1
        await asyncio.Event().wait()


class HangingClose(MemoryTransport):
    async def close(self, timeout):
        self.closed += 1
        await asyncio.Event().wait()
        return True


def test_hanging_open_is_bounded_and_marks_failed():
    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        ours, _peer = HangingOpen.pair(clock, keys=frozenset({"serial:/dev/a"}))
        manager.register(spec(), ours)
        opening = asyncio.create_task(manager.open_all())
        await clock.advance(60.0)
        await asyncio.wait_for(opening, 1.0)
        assert manager.info()[0].status == "failed"
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())


def test_close_ends_a_running_reopen_loop_and_run():
    async def scenario():
        clock = FakeClock()
        manager, ours, *_ = manager_with(clock)
        ours.break_link()
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        await clock.advance(1.0)  # reopen is sleeping its first delay
        await manager.close(clock.monotonic() + 1.0)
        await clock.advance(0)
        assert runner.done() and runner.exception() is None  # run ends after close
        assert asyncio.all_tasks() == {asyncio.current_task()}
        opened = ours.opened
        await clock.advance(600.0)
        assert ours.opened == opened  # nothing reopens after close
        assert manager.info()[0].status == "closed"

    asyncio.run(scenario())


def test_run_after_close_returns_at_once():
    async def scenario():
        clock = FakeClock()
        manager, *_ = manager_with(clock)
        await manager.close(clock.monotonic() + 1.0)
        await asyncio.wait_for(manager.run(), 1.0)

    asyncio.run(scenario())


def test_close_is_bounded_when_a_transport_hangs(caplog):
    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        ours, _peer = HangingClose.pair(clock, keys=frozenset({"serial:/dev/a"}))
        manager.register(spec(), ours)
        await manager.open_all()
        closing = asyncio.create_task(manager.close(clock.monotonic() + 1.0))
        await clock.advance(5.0)
        await asyncio.wait_for(closing, 1.0)

    asyncio.run(scenario())
    assert "resource bus1 did not close in time" in caplog.text


def test_close_waits_for_the_running_telegram_then_refuses_the_next():
    async def scenario():
        clock = FakeClock()
        manager, _, peer, _ = manager_with(clock)
        await manager.open_all()
        session = manager.session("bus1")
        outcome = []

        async def work():
            try:
                async with session.transaction("1", Priority.CONTROL) as link:
                    await link.send(b"a")
                    await link.receive(1)  # answered below
                    await link.send(b"b")
            except CommunicationError as error:
                outcome.append(error.code)

        task = asyncio.create_task(work())
        await clock.advance(0)
        closing = asyncio.create_task(manager.close(clock.monotonic() + 10.0))
        await clock.advance(0)
        await peer.write(b"x")
        await clock.advance(0)
        await asyncio.wait_for(closing, 1.0)
        await task
        assert outcome == ["closed"]

    asyncio.run(scenario())


class TrackedOpen(MemoryTransport):
    """open() waits for `release`, then the transport counts as open until closed."""

    def __init__(self, *args):
        super().__init__(*args)
        self.release = asyncio.Event()
        self.is_open = False

    async def open(self):
        self.opened += 1
        await self.release.wait()
        self.is_open = True

    async def close(self, timeout):
        self.is_open = False
        return await super().close(timeout)


def test_close_during_the_first_open_does_not_leave_the_transport_open():
    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        ours, _peer = TrackedOpen.pair(clock, keys=frozenset({"serial:/dev/a"}))
        manager.register(spec(), ours)
        opening = asyncio.create_task(manager.open_all())
        await clock.advance(0)
        await manager.close(clock.monotonic() + 1.0)  # open() is still in flight
        ours.release.set()
        await clock.advance(0)
        await asyncio.wait_for(opening, 1.0)
        assert ours.opened == 1 and not ours.is_open
        assert manager.info()[0].status == "closed"

    asyncio.run(scenario())


class OpenAfterRepair(TrackedOpen):
    async def open(self):
        self.opened += 1
        self._check()
        if self.opened > 1:
            await self.release.wait()
        self.is_open = True


def test_close_during_a_reopen_leaves_no_task_and_no_open_transport():
    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        ours, _peer = OpenAfterRepair.pair(clock, keys=frozenset({"serial:/dev/a"}))
        manager.register(spec(), ours)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        ours.break_link()
        manager._failed("bus1", "OSError")
        await clock.advance(0)
        ours.repair()
        await clock.advance(5.0)  # the reopen is now inside open()
        assert ours.opened == 2
        await manager.close(clock.monotonic() + 1.0)
        ours.release.set()
        await clock.advance(0)
        await asyncio.wait_for(runner, 1.0)
        assert not ours.is_open
        assert asyncio.all_tasks() == {asyncio.current_task()}

    asyncio.run(scenario())


def test_an_error_caused_by_the_shutdown_is_not_a_failure(caplog):
    async def scenario():
        clock = FakeClock()
        manager, ours, _, events = manager_with(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        session = manager.session("bus1")

        async def active():
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"x")
                await link.receive(1)

        work = asyncio.create_task(active())
        await clock.advance(0)
        closing = asyncio.create_task(manager.close(clock.monotonic() + 10.0))
        await clock.advance(0)
        assert manager.info()[0].status == "open"  # close still waits for the telegram
        manager._failed("bus1", "OSError")  # the transport error caused by the shutdown
        await clock.advance(0)
        assert manager.info()[0].status == "open"
        ours.break_link()
        await asyncio.wait_for(closing, 1.0)
        await asyncio.gather(work, runner, return_exceptions=True)
        assert [e.state for e in events.drain()] == ["open", "closed"]
        assert ours.opened == 1  # no reopen

    asyncio.run(scenario())
    assert "failed" not in caplog.text


def slot_manager(clock, count=2, keys=frozenset({"tcp:dev:80"})):
    bus = EventBus()
    events = bus.subscribe(ResourceStateChanged, name="test", maxsize=100)
    manager = ResourceManager(clock, bus)
    ours, peers = [], []
    for _ in range(count):
        transport, peer = MemoryTransport.pair(clock, keys=keys)
        ours.append(transport)
        peers.append(peer)
    manager.register(spec("net", ResourceKind.TCP), ours)
    return manager, ours, peers, events


def test_two_slots_run_two_transactions_at_once():
    async def scenario():
        clock = FakeClock()
        manager, _ours, peers, _ = slot_manager(clock)
        await manager.open_all()
        session = manager.session("net")
        async with session.transaction("1", Priority.SCHEDULED) as first:
            await first.send(b"a")
            async with session.transaction("2", Priority.SCHEDULED) as second:
                await second.send(b"b")
                assert session.active == 2
        assert await peers[0].read(1, timeout=0.0) == b"a"
        assert await peers[1].read(1, timeout=0.0) == b"b"

    asyncio.run(scenario())


def test_slots_of_one_resource_do_not_reject_each_other():
    async def scenario():
        clock = FakeClock()
        manager, *_ = slot_manager(clock, count=3)
        assert [info.id for info in manager.info()] == ["net"]
        other, _ = MemoryTransport.pair(clock, keys=frozenset({"tcp:dev:80"}))
        with pytest.raises(ResourceError):
            manager.register(spec("other", ResourceKind.TCP), other)

    asyncio.run(scenario())


def test_info_reports_connections():
    async def scenario():
        clock = FakeClock()
        manager, *_ = slot_manager(clock, count=3)
        assert manager.info()[0].connections == 3
        single, *_ = manager_with(clock)
        assert single.info()[0].connections == 1

    asyncio.run(scenario())


def test_failure_of_one_slot_fails_the_resource_and_reopens_all():
    async def scenario():
        clock = FakeClock()
        manager, ours, _peers, _ = slot_manager(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        session = manager.session("net")

        async def broken_write(data):
            raise OSError(5, "text")

        ours[1].write = broken_write
        outcomes = []

        async def running():
            try:
                async with session.transaction("1", Priority.SCHEDULED) as link:
                    link.memo["login"] = True
                    await link.send(b"a")
                    await link.receive(2)
            except CommunicationError as error:
                outcomes.append(error.code)

        first = asyncio.create_task(running())
        await clock.advance(0)
        with pytest.raises(CommunicationError) as raised:
            async with session.transaction("2", Priority.SCHEDULED) as link:
                await link.send(b"b")
        outcomes.append(raised.value.code)
        assert manager.info()[0].status == "failed"
        await clock.advance(2.0)
        await first
        assert outcomes == ["resource_unavailable", "resource_unavailable"]
        await clock.advance(5.0)
        await clock.advance(0)
        assert manager.info()[0].status == "open"
        assert [t.opened for t in ours] == [2, 2]
        assert all(not slot.memo for slot in session._slots)
        await manager.close(clock.monotonic() + 1.0)
        await asyncio.wait_for(runner, 1.0)

    asyncio.run(scenario())


def test_partial_open_closes_the_opened_slots_and_retries():
    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        first, _p1 = MemoryTransport.pair(clock, keys=frozenset({"tcp:dev:80"}))
        second, _p2 = MemoryTransport.pair(clock, keys=frozenset({"tcp:dev:80"}))
        manager.register(spec("net", ResourceKind.TCP), [first, second])
        second.break_link()
        await manager.open_all()
        assert manager.info()[0].status == "failed"
        assert first.closed == 1  # the slot that did open was closed again
        runner = asyncio.create_task(manager.run())
        await clock.advance(0)
        second.repair()
        await clock.advance(5.0)
        await clock.advance(0)
        assert manager.info()[0].status == "open"
        await manager.close(clock.monotonic() + 1.0)
        await asyncio.wait_for(runner, 1.0)

    asyncio.run(scenario())


# --- mqtt resources: the broker session as the third operating mode (plan 4c) -----------------

MQTT_LIMITS = SessionLimits(
    response_timeout=5.0, frame_gap=0.0, max_requests=8, contiguous_max_requests=64
)


def mqtt_manager(clock, **spec_fields):
    bus = EventBus()
    states = bus.subscribe(ResourceStateChanged, name="states", maxsize=100)
    manager = ResourceManager(clock, bus)
    ours, broker_end = MemoryTransport.pair(clock, keys=frozenset({"tcp:broker:1883"}))
    manager.register(
        ResourceSpec(
            id="broker1", kind=ResourceKind.MQTT, adapter="mqtt", limits=MQTT_LIMITS, **spec_fields
        ),
        ours,
        broker=ScriptedProtocol,
    )
    return manager, ours, broker_end, states


async def handshake(broker_end, *filters):
    """Answer CONNECT and, if there are filters, the one SUBSCRIBE; return what was on the wire."""
    await settle()
    wire = await broker_end.read_some(0.0)
    await broker_end.write(b"c;")
    await settle()
    if filters:
        wire += await broker_end.read_some(0.0)
        await broker_end.write(b"a1;")
        await settle()
    return wire


async def open_mqtt(manager, broker_end, *filters):
    opening = asyncio.ensure_future(manager.open_all())
    wire = await handshake(broker_end, *filters)
    await opening
    return wire


async def end_mqtt(manager, clock, runner):
    runner.cancel()
    await asyncio.gather(runner, return_exceptions=True)
    await manager.close(clock.monotonic() + 1.0)


def test_mqtt_resource_opens_and_starts_the_broker_session():
    async def scenario():
        clock = FakeClock()
        manager, ours, broker_end, _ = mqtt_manager(clock)
        sub = manager.broker("broker1").subscribe("a/#")
        wire = await open_mqtt(manager, broker_end, "a/#")
        assert wire == b"C;Sa/#;"
        assert manager.info()[0].status == "open" and ours.opened == 1
        runner = asyncio.create_task(manager.run())
        await settle()
        await broker_end.write(b"ma/b;")
        await settle()
        assert (await sub.__anext__()).topic == "a/b"
        await end_mqtt(manager, clock, runner)
        assert await broker_end.read_some(0.0) == b"D;"  # DISCONNECT before the transport closes
        assert ours.closed >= 1
        await sub.aclose()
        assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task()] == []

    asyncio.run(scenario())


def test_reconnect_resubscribes_all_filters_once():
    async def scenario():
        clock = FakeClock()
        manager, ours, broker_end, states = mqtt_manager(clock)
        broker = manager.broker("broker1")
        first, second = broker.subscribe("a/#"), broker.subscribe("b")
        await open_mqtt(manager, broker_end, "a/#", "b")
        runner = asyncio.create_task(manager.run())
        await settle()
        ours.break_link()
        await settle()
        assert manager.info()[0].status == "failed"
        ours.repair()
        await clock.advance(5.0)
        wire = await handshake(broker_end, "a/#", "b")
        assert wire == b"C;Sa/#,b;"  # one SUBSCRIBE for all filters, after every connect
        assert manager.info()[0].status == "open"
        assert await broker_end.read_some(0.0) == b""
        await broker_end.write(b"ma/x;mb;")
        await settle()
        assert (await first.__anext__()).topic == "a/x"
        assert (await second.__anext__()).topic == "b"
        assert [e.state for e in states.drain()] == ["open", "failed", "open"]
        await end_mqtt(manager, clock, runner)
        await first.aclose()
        await second.aclose()

    asyncio.run(scenario())


def test_refused_connect_reopens_with_growing_delay(caplog):
    async def scenario():
        clock = FakeClock()
        manager, _, broker_end, _ = mqtt_manager(
            clock,
            reopen_max=20.0,
            peer="secret-host.example:1883",
            client_id="secret-client",
            credentials=Credentials("secret-user", "secret-pass"),
        )
        opening = asyncio.ensure_future(manager.open_all())
        await settle()
        assert await broker_end.read_some(0.0) == b"C;"
        await broker_end.write(b"r5;")
        await opening
        assert manager.info()[0].status == "failed"
        runner = asyncio.create_task(manager.run())
        attempts = []
        for second in range(1, 61):
            await clock.advance(1.0)
            if await broker_end.read_some(0.0) == b"C;":
                attempts.append(second)
                await broker_end.write(b"r5;")
                await settle()
        await end_mqtt(manager, clock, runner)
        return attempts

    attempts = asyncio.run(scenario())
    # the existing mechanics: pause 5 s, doubled after each failed attempt, capped at reopen_max
    assert attempts == [5, 15, 35, 55]
    assert "resource broker1 refused by broker: 5" in caplog.text
    for secret in ("secret-host", "secret-client", "secret-user", "secret-pass"):
        assert secret not in caplog.text


def test_transaction_and_stream_on_mqtt_are_refused():
    async def scenario():
        clock = FakeClock()
        manager, *_ = mqtt_manager(clock)
        with pytest.raises(ResourceError) as raised:
            manager.session("broker1")
        assert raised.value.code == "not_transactional"
        with pytest.raises(ResourceError) as raised:
            manager.stream("broker1")
        assert raised.value.code == "not_a_stream"
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())


def test_mqtt_needs_a_protocol_factory():
    clock = FakeClock()
    manager = ResourceManager(clock, EventBus())
    ours, _ = MemoryTransport.pair(clock)
    with pytest.raises(ResourceError) as raised:
        manager.register(
            ResourceSpec(id="b", kind=ResourceKind.MQTT, adapter="mqtt", limits=MQTT_LIMITS), ours
        )
    assert raised.value.code == "no_broker"


def test_broker_on_a_tcp_resource_is_not_a_broker():
    async def scenario():
        clock = FakeClock()
        manager, *_ = manager_with(clock)
        with pytest.raises(ResourceError) as raised:
            manager.broker("bus1")
        assert raised.value.code == "not_a_broker"
        with pytest.raises(ResourceError) as raised:
            manager.broker("nope")
        assert raised.value.code == "unknown_resource"
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())


def test_info_reports_messages_and_dropped_for_mqtt():
    async def scenario():
        clock = FakeClock()
        manager, _, broker_end, _ = mqtt_manager(clock)
        sub = manager.broker("broker1").subscribe("a/#")
        await open_mqtt(manager, broker_end, "a/#")
        runner = asyncio.create_task(manager.run())
        await settle()
        for i in range(300):
            await broker_end.write(b"ma/%d;" % i)
        await settle()
        info = manager.info()[0]
        assert (info.kind, info.messages, info.dropped) == ("mqtt", 300, 44)
        await end_mqtt(manager, clock, runner)
        await sub.aclose()

    asyncio.run(scenario())


def test_a_failed_start_closes_the_transport_and_the_resource_fails(caplog):
    async def scenario():
        clock = FakeClock()
        manager, ours, _broker_end, _ = mqtt_manager(clock)
        opening = asyncio.ensure_future(manager.open_all())
        await settle()
        await clock.advance(5.0)  # no CONNACK
        await opening
        assert manager.info()[0].status == "failed"
        assert ours.closed == 1
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())
    assert "cannot be opened: TimeoutError" in caplog.text


def test_a_broken_connack_is_logged_with_its_code(caplog):
    async def scenario():
        clock = FakeClock()
        manager, _, broker_end, _ = mqtt_manager(clock)
        opening = asyncio.ensure_future(manager.open_all())
        await settle()
        await broker_end.write(b"!;")
        await opening
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())
    assert "cannot be opened: frame_error" in caplog.text


def test_two_broker_resources_may_share_an_endpoint():
    from broker_fakes import ScriptedProtocol

    clock = FakeClock()
    manager = ResourceManager(clock, EventBus())
    for name in ("a", "b"):
        ours, _broker = MemoryTransport.pair(clock, keys=frozenset({"tcp:broker:1883"}))
        spec = ResourceSpec(id=name, kind=ResourceKind.MQTT, adapter="mqtt", limits=LIMITS)
        manager.register(spec, ours, broker=ScriptedProtocol)
    assert [info.id for info in manager.info()] == ["a", "b"]


def test_a_late_io_error_after_remove_is_ignored():
    # a task that was abandoned on `remove` may still report its failure afterwards
    async def scenario():
        clock = FakeClock()
        manager, *_ = manager_with(clock)
        await manager.open_all()
        session = manager.session("bus1")
        await manager.remove("bus1", timeout=1.0)
        session._on_io_error("OSError")
        return [info.id for info in manager.info()]

    assert asyncio.run(scenario()) == []
