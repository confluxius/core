import asyncio

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.datagrams import QUEUE_DATAGRAMS
from confluxius.core.events import DeviceAvailabilityChanged
from confluxius.core.resources import ResourceError, ResourceKind, ResourceManager, ResourceSpec
from confluxius.core.session import SessionLimits
from confluxius.transports.memory import MemoryDatagramTransport

LIMITS = SessionLimits(
    response_timeout=1.0, frame_gap=0.0, max_requests=8, contiguous_max_requests=64
)


async def nxt(receiver):
    """The next datagram; a real timeout makes a missing one a failure, not a stuck run."""
    return await asyncio.wait_for(receiver.__anext__(), 1.0)


def spec(resource_id="meters", **extra):
    return ResourceSpec(
        id=resource_id,
        kind=ResourceKind.MULTICAST,
        adapter="",
        limits=LIMITS,
        absence=10.0,
        **extra,
    )


async def setup(clock, keys=frozenset({"multicast:239.12.255.254:9522:"})):
    bus = EventBus()
    events = bus.subscribe(DeviceAvailabilityChanged, name="test", maxsize=100)
    manager = ResourceManager(clock, bus)
    transport = MemoryDatagramTransport(clock, keys=keys)
    manager.register(spec(), transport)
    await manager.open_all()
    runner = asyncio.create_task(manager.run())
    await clock.advance(0.1)
    return manager, transport, events, runner


async def finish(manager, clock, runner):
    runner.cancel()
    await asyncio.gather(runner, return_exceptions=True)
    await manager.close(clock.monotonic() + 1.0)


def test_hub_fans_out_every_datagram():
    async def scenario():
        clock = FakeClock()
        manager, transport, _, runner = await setup(clock)
        first = manager.datagrams("meters")
        second = manager.datagrams("meters")
        for i in range(5):
            transport.push(bytes([i]))
        await clock.advance(0.1)
        for receiver in (first, second):
            assert [await nxt(receiver) for _ in range(5)] == [bytes([i]) for i in range(5)]
        info = manager.info()[0]
        assert (info.messages, info.dropped) == (5, 0)
        await first.aclose()
        await first.aclose()  # idempotent
        transport.push(b"x")
        await clock.advance(0.1)
        assert await nxt(second) == b"x"
        await second.aclose()
        await finish(manager, clock, runner)

    asyncio.run(scenario())


def test_slow_receiver_loses_only_its_own():
    async def scenario():
        clock = FakeClock()
        manager, transport, _, runner = await setup(clock)
        slow = manager.datagrams("meters")
        fast = manager.datagrams("meters")
        got = []
        for i in range(70):
            transport.push(bytes([i]))
            await clock.advance(0.01)
            got.append(await nxt(fast))
        assert got == [bytes([i]) for i in range(70)]
        assert manager.info()[0].dropped == 70 - QUEUE_DATAGRAMS == 6
        first = await nxt(slow)
        assert first == bytes([6])  # the six oldest are gone
        await slow.aclose()
        await fast.aclose()
        await finish(manager, clock, runner)

    asyncio.run(scenario())


def test_hub_absence_marks_resource_unavailable():
    async def scenario():
        clock = FakeClock()
        manager, transport, events, runner = await setup(clock)
        transport.push(b"a")
        await clock.advance(1.0)
        await clock.advance(11.0)
        transport.push(b"b")
        await clock.advance(1.0)
        assert [(e.device, e.availability) for e in events.drain()] == [
            ("", "online"),
            ("", "offline"),
            ("", "online"),
        ]
        await finish(manager, clock, runner)

    asyncio.run(scenario())


def test_io_error_reopens_like_other_kinds():
    async def scenario():
        clock = FakeClock()
        manager, transport, _, runner = await setup(clock)
        assert transport.opened == 1
        transport.fail(OSError())
        await clock.advance(0.1)
        assert manager.status_of("meters").value == "failed"
        await clock.advance(6.0)  # reopen_initial
        assert manager.status_of("meters").value == "open"
        assert transport.opened == 2
        receiver = manager.datagrams("meters")
        transport.push(b"again")
        await clock.advance(1.5)
        assert await nxt(receiver) == b"again"
        await receiver.aclose()
        await finish(manager, clock, runner)

    asyncio.run(scenario())


def test_close_while_waiting_fails_the_resource_without_hanging():
    async def scenario():
        clock = FakeClock()
        manager, transport, _, runner = await setup(clock)
        await finish(manager, clock, runner)
        assert transport.closed >= 1

    asyncio.run(scenario())


def test_register_refuses_same_multicast_key():
    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        keys = frozenset({"multicast:239.12.255.254:9522:"})
        manager.register(spec("a"), MemoryDatagramTransport(clock, keys=keys))
        with pytest.raises(ResourceError) as raised:
            manager.register(spec("b"), MemoryDatagramTransport(clock, keys=keys))
        assert raised.value.code == "duplicate_resource"

    asyncio.run(scenario())


def test_datagrams_of_another_kind_is_refused():
    async def scenario():
        clock = FakeClock()
        manager, _, _, runner = await setup(clock)
        manager.register(
            ResourceSpec(id="x", kind=ResourceKind.SERIAL_STREAM, adapter="", limits=LIMITS),
            MemoryDatagramTransport(clock, keys=frozenset({"other"})),
        )
        with pytest.raises(ResourceError) as raised:
            manager.datagrams("x")
        assert raised.value.code == "not_multicast"
        with pytest.raises(ResourceError):
            manager.datagrams("nope")
        await finish(manager, clock, runner)

    asyncio.run(scenario())


def test_remove_ends_waiting_receivers():
    async def scenario():
        clock = FakeClock()
        manager, _, _, runner = await setup(clock)
        receiver = manager.datagrams("meters")
        waiting = asyncio.create_task(receiver.__anext__())
        await clock.advance(0.1)
        await manager.remove("meters", 1.0)
        with pytest.raises(Exception) as raised:
            await asyncio.wait_for(waiting, 1.0)
        assert getattr(raised.value, "code", "") == "closed"
        await finish(manager, clock, runner)

    asyncio.run(scenario())


def test_receiver_attached_before_a_failure_keeps_receiving_after_reopen():
    async def scenario():
        clock = FakeClock()
        manager, transport, _, runner = await setup(clock)
        receiver = manager.datagrams("meters")
        transport.fail(OSError())
        await clock.advance(0.1)
        assert manager.status_of("meters").value == "failed"
        await clock.advance(6.0)
        assert manager.status_of("meters").value == "open"
        transport.push(b"after")
        await clock.advance(1.5)
        assert await nxt(receiver) == b"after"
        await receiver.aclose()
        await finish(manager, clock, runner)

    asyncio.run(scenario())


def test_a_failed_multicast_open_logs_the_errno(caplog):
    import errno

    class Refusing(MemoryDatagramTransport):
        async def open(self):
            raise OSError(errno.EADDRNOTAVAIL, "")

    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        manager.register(spec(), Refusing(clock))
        await manager.open_all()
        assert manager.info()[0].status == "failed"
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())
    assert f"errno {errno.EADDRNOTAVAIL}" in caplog.text
