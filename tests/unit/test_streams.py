import asyncio

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.events import DeviceAvailabilityChanged, ResourceStateChanged
from confluxius.core.resources import ResourceError, ResourceKind, ResourceManager, ResourceSpec
from confluxius.core.session import SessionLimits
from confluxius.core.streams import RECEIVE_PAUSE_SECONDS
from confluxius.plugin_api import CommunicationError
from confluxius.transports.memory import MemoryTransport

LIMITS = SessionLimits(
    response_timeout=1.0, frame_gap=0.0, max_requests=8, contiguous_max_requests=64
)


def stream_manager(clock, transport_class=MemoryTransport):
    bus = EventBus()
    events = bus.subscribe(DeviceAvailabilityChanged, name="test", maxsize=100)
    states = bus.subscribe(ResourceStateChanged, name="states", maxsize=100)
    manager = ResourceManager(clock, bus)
    ours, meter = transport_class.pair(clock, keys=frozenset({"serial:/dev/ir"}))
    manager.register(
        ResourceSpec(
            id="meter", kind=ResourceKind.SERIAL_STREAM, adapter="", limits=LIMITS, absence=10.0
        ),
        ours,
    )
    return manager, ours, meter, events, states


async def finish(manager, clock, runner):
    runner.cancel()
    await asyncio.gather(runner, return_exceptions=True)
    await manager.close(clock.monotonic() + 1.0)


def test_one_receiver_gets_the_chunks_and_a_second_is_busy():
    async def scenario():
        clock = FakeClock()
        manager, _, meter, _, _ = stream_manager(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        chunks = manager.stream("meter")
        with pytest.raises(CommunicationError) as raised:
            await manager.stream("meter").__anext__()
        assert raised.value.code == "stream_busy"
        await meter.write(b"/ISK5")
        await clock.advance(1.0)
        assert await chunks.__anext__() == b"/ISK5"
        await chunks.aclose()
        again = manager.stream("meter")  # free again
        await again.aclose()
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())


def test_silence_reports_unavailable_and_data_brings_it_back():
    async def scenario():
        clock = FakeClock()
        manager, _, meter, events, _ = stream_manager(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        await meter.write(b"x")
        await clock.advance(1.0)
        await clock.advance(11.0)
        await meter.write(b"y")
        await clock.advance(1.0)
        assert [(e.device, e.availability) for e in events.drain()] == [
            ("", "online"),
            ("", "offline"),
            ("", "online"),
        ]
        await finish(manager, clock, runner)

    asyncio.run(scenario())


def test_slow_receiver_loses_the_oldest_chunks():
    async def scenario():
        clock = FakeClock()
        manager, _, meter, _, _ = stream_manager(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        chunks = manager.stream("meter")  # attached, but nobody reads yet
        await clock.advance(0)  # the read loop runs
        for number in range(70):
            await meter.write(bytes([number]))
            await clock.advance(RECEIVE_PAUSE_SECONDS)  # the loop takes this chunk first
        assert manager.info()[0].dropped == 6
        received = [await chunks.__anext__() for _ in range(64)]
        assert received == [bytes([number]) for number in range(6, 70)]  # the 64 newest
        await chunks.aclose()
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)
        await manager.close(clock.monotonic() + 1.0)

    asyncio.run(scenario())


def test_chunks_without_a_receiver_are_discarded_and_not_counted():
    async def scenario():
        clock = FakeClock()
        manager, _, meter, _, _ = stream_manager(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        for number in range(70):
            await meter.write(bytes([number]))
            await clock.advance(RECEIVE_PAUSE_SECONDS)
        assert manager.info()[0].dropped == 0
        chunks = manager.stream("meter")
        await meter.write(b"new")
        await clock.advance(0)
        assert await chunks.__anext__() == b"new"  # nothing old is delivered
        await chunks.aclose()
        await finish(manager, clock, runner)

    asyncio.run(scenario())


def test_stream_of_a_transactional_resource_is_rejected():
    clock = FakeClock()
    manager = ResourceManager(clock, EventBus())
    ours, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/a"}))
    manager.register(
        ResourceSpec(id="bus", kind=ResourceKind.SERIAL, adapter="modbus_rtu", limits=LIMITS),
        ours,
    )
    with pytest.raises(ResourceError) as raised:
        manager.stream("bus")
    assert raised.value.code == "not_a_stream"
    with pytest.raises(ResourceError) as raised:
        manager.stream("nope")
    assert raised.value.code == "unknown_resource"


def test_a_failure_ends_the_loop_and_the_reopened_resource_reads_again(caplog):
    async def scenario():
        clock = FakeClock()
        manager, ours, meter, _, _ = stream_manager(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        chunks = manager.stream("meter")
        await clock.advance(0)
        ours.break_link()
        await clock.advance(0)
        assert manager.info()[0].status == "failed"
        assert not any(task_name == "read" for _, task_name in manager._tasks)  # loop ended
        ours.repair()
        await clock.advance(5.0)
        assert manager.info()[0].status == "open"
        await meter.write(b"again")
        await clock.advance(1.0)
        assert await chunks.__anext__() == b"again"  # the same receiver continues
        await chunks.aclose()
        await finish(manager, clock, runner)

    asyncio.run(scenario())
    assert "meter" in caplog.text and "OSError" in caplog.text
    assert "memory link broken" not in caplog.text


def test_close_ends_the_loop_and_the_waiting_receiver():
    async def scenario():
        clock = FakeClock()
        manager, ours, _, _, states = stream_manager(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        chunks = manager.stream("meter")
        waiting = asyncio.create_task(chunks.__anext__())
        await clock.advance(0)
        ours.break_link()  # a transport error while closing is no failure
        await manager.close(clock.monotonic() + 1.0)
        await clock.advance(0)
        results = await asyncio.gather(waiting, runner, return_exceptions=True)
        assert isinstance(results[0], CommunicationError) and results[0].code == "closed"
        assert asyncio.all_tasks() == {asyncio.current_task()}
        seen = [s.state for s in states.drain()]
        assert seen[-1] == "closed"
        assert "failed" not in seen

    asyncio.run(scenario())


def test_aclose_wakes_a_waiting_receiver():
    async def scenario():
        clock = FakeClock()
        manager, _, _, _, _ = stream_manager(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        chunks = manager.stream("meter")
        waiting = asyncio.create_task(chunks.__anext__())
        await clock.advance(0)
        await chunks.aclose()
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(waiting, 1.0)
        with pytest.raises(StopAsyncIteration):
            await chunks.__anext__()
        await finish(manager, clock, runner)

    asyncio.run(scenario())


def test_async_with_and_break_release_the_stream_at_once():
    async def scenario():
        clock = FakeClock()
        manager, _, meter, _, _ = stream_manager(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        stream = manager.stream("meter")
        await meter.write(b"a")
        await clock.advance(1.0)
        async with stream as chunks:
            async for chunk in chunks:
                assert chunk == b"a"
                break
        # `stream` is still referenced here: no del, no gc
        again = manager.stream("meter")
        await meter.write(b"z")
        await clock.advance(1.0)
        assert await again.__anext__() == b"z"
        await again.aclose()
        await again.aclose()  # idempotent
        await finish(manager, clock, runner)

    asyncio.run(scenario())


def test_a_consumer_cancelled_inside_async_with_releases_the_stream():
    async def scenario():
        clock = FakeClock()
        manager, _, meter, _, _ = stream_manager(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())

        async def consume():
            async with manager.stream("meter") as chunks:
                async for _chunk in chunks:
                    pass

        consumer = asyncio.create_task(consume())
        await clock.advance(0)
        consumer.cancel()
        await asyncio.gather(consumer, return_exceptions=True)
        async with manager.stream("meter") as again:
            await meter.write(b"q")
            await clock.advance(1.0)
            assert await again.__anext__() == b"q"
        await finish(manager, clock, runner)

    asyncio.run(scenario())


def test_an_unexpected_error_in_the_loop_fails_the_resource_once():
    class Broken(MemoryTransport):
        async def read_some(self, timeout):
            raise RuntimeError("secret text")

    async def scenario():
        clock = FakeClock()
        manager, _, _, _, states = stream_manager(clock, Broken)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        await clock.advance(0)
        assert manager.info()[0].status == "failed"
        await finish(manager, clock, runner)
        assert [s.state for s in states.drain()].count("failed") == 1

    asyncio.run(scenario())


def test_a_failed_stream_resource_is_offline_until_the_next_byte_after_the_reopen():
    async def scenario():
        clock = FakeClock()
        manager, ours, meter, events, _ = stream_manager(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        chunks = manager.stream("meter")
        await meter.write(b"x")
        await clock.advance(1.0)
        assert [(e.device, e.availability) for e in events.drain()] == [("", "online")]
        ours.break_link()
        await clock.advance(0)
        assert manager.info()[0].status == "failed"
        assert [(e.device, e.availability) for e in events.drain()] == [("", "offline")]
        await clock.advance(20.0)  # reopen attempts fail while the link is broken: no repeat
        assert events.drain() == []
        ours.repair()
        await clock.advance(40.0)
        assert manager.info()[0].status == "open"
        assert events.drain() == []  # reopened, but no byte seen yet
        await meter.write(b"again")
        await clock.advance(1.0)
        assert [(e.device, e.availability) for e in events.drain()] == [("", "online")]
        await chunks.aclose()
        await finish(manager, clock, runner)

    asyncio.run(scenario())


class _TrickleTransport:
    """A line at `rate` bytes/s of fake time: a read returns what the OS buffer holds, at least
    one byte once it is there; an empty read waits like a port would."""

    def __init__(self, clock, total, rate):
        self.clock = clock
        self.total = total
        self.rate = rate
        self.sent = 0
        self.calls = 0

    def _due(self):
        return min(self.total, int((self.clock.monotonic() - 1000.0) * self.rate))

    async def read_some(self, timeout):
        self.calls += 1
        while self._due() <= self.sent:
            if self.sent >= self.total:
                await self.clock.sleep(timeout)
                return b""
            await self.clock.sleep(1.0 / self.rate)  # one byte at a time becomes available
        data = bytes((i + 1) % 256 for i in range(self.sent, self._due()))
        self.sent = self._due()
        return data


def test_receiver_coalesces_single_byte_reads_and_keeps_silence_detection():
    from confluxius.core.streams import StreamReceiver

    async def scenario():
        clock = FakeClock()
        transport = _TrickleTransport(clock, total=960, rate=960)
        states = []

        class Health:
            def set_availability(self, device, availability):
                states.append(str(availability))

        health = Health()
        receiver = StreamReceiver(
            clock, health, transport, 10.0, on_io_error=lambda code: states.append(code)
        )
        chunks = receiver.attach()
        task = asyncio.create_task(receiver.run())
        await clock.advance(1.0)
        assert transport.calls <= 25
        got = b""
        while receiver._queue:
            got += await chunks.__anext__()
        assert got == bytes(((i + 1) % 256) for i in range(len(got)))
        assert len(got) == transport.sent
        await clock.advance(12.0)
        assert states[-1].lower().endswith("offline")
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_a_meter_that_sends_all_the_time_wakes_the_program_only_a_few_times_a_second():
    from confluxius.core.streams import StreamReceiver

    class Health:
        def set_availability(self, device, availability):
            """Not looked at here."""

    async def scenario():
        clock = FakeClock()
        transport = _TrickleTransport(clock, total=9600, rate=960)  # 9600 baud
        receiver = StreamReceiver(clock, Health(), transport, 10.0, on_io_error=lambda code: None)
        chunks = receiver.attach()
        task = asyncio.create_task(receiver.run())
        await clock.advance(5.0)
        assert transport.calls <= 5 * 5
        got = b"".join([await chunks.__anext__() for _ in range(receiver.chunks)])
        assert got == bytes((i + 1) % 256 for i in range(transport.sent))
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_messages_count_the_chunks_handed_to_the_receiver():
    async def scenario():
        clock = FakeClock()
        manager, _, meter, _, _ = stream_manager(clock)
        await manager.open_all()
        runner = asyncio.create_task(manager.run())
        await meter.write(b"lost")  # nobody listens yet: not counted
        await clock.advance(1.0)
        chunks = manager.stream("meter")
        await clock.advance(0)
        for number in range(3):
            await meter.write(bytes([number]))
            await clock.advance(1.0)
        info = manager.info()[0]
        await chunks.aclose()
        await finish(manager, clock, runner)
        return info.messages

    assert asyncio.run(scenario()) == 3
