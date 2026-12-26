import asyncio

import pytest

from confluxius.core.clock import FakeClock
from confluxius.core.request_queue import RequestQueue
from confluxius.core.session import DeviceTiming, Session, SessionLimits
from confluxius.core.transport import PeerClosed, byte_seconds, frame_gap
from confluxius.plugin_api import CommunicationError, Credentials, Priority, Secret
from confluxius.transports.memory import MemoryTransport

LIMITS = SessionLimits(
    response_timeout=1.0, frame_gap=0.0, max_requests=2, contiguous_max_requests=5
)


class Health:
    def __init__(self, blocked=0.0):
        self.records = []
        self.blocked = blocked

    def record(self, device, success):
        self.records.append((device, success))

    def blocked_for(self, device):
        return self.blocked


class ReadRaises(MemoryTransport):
    error: Exception = OSError(5, "secret os text")

    async def read(self, size, timeout):
        raise self.error


class ReadTimesOut(ReadRaises):
    error = TimeoutError()


def setup(clock, limits=LIMITS, seconds_per_byte=0.0, **kwargs):
    ours, peer = MemoryTransport.pair(clock, seconds_per_byte=seconds_per_byte)
    session = Session(clock, ours, RequestQueue(clock), limits, **kwargs)
    return session, peer


def test_byte_seconds_and_frame_gap():
    assert byte_seconds(9600, 8, "E", 1) == pytest.approx(11 / 9600)
    assert byte_seconds(2400, 8, "N", 1) == pytest.approx(10 / 2400)
    assert frame_gap(9600, 11 / 9600) == pytest.approx(3.5 * 11 / 9600)
    assert frame_gap(38400, 11 / 38400) == pytest.approx(0.00175)
    assert frame_gap(19200, 11 / 19200) == pytest.approx(3.5 * 11 / 19200)


def test_transaction_sends_and_receives():
    async def scenario():
        clock = FakeClock()
        health = Health()
        session, peer = setup(clock, health=health)
        async with session.transaction("3", Priority.SCHEDULED) as link:
            assert link.address == "3"
            await link.send(b"ping")
            assert await peer.read(4, timeout=0.0) == b"ping"
            await peer.write(b"pong")
            assert await link.receive(4) == b"pong"
        assert health.records == [("3", True)] and session.transactions == 1

    asyncio.run(scenario())


def test_timeout_is_a_failure_and_releases_the_slot():
    async def scenario():
        clock = FakeClock()
        health = Health()
        session, _peer = setup(clock, health=health)

        async def silent():
            async with session.transaction("3", Priority.SCHEDULED) as link:
                await link.send(b"q")
                await link.receive(2)

        task = asyncio.create_task(silent())
        await clock.advance(1.0 + 0.001)
        with pytest.raises(CommunicationError) as raised:
            await task
        assert raised.value.code == "response_timeout"
        assert health.records == [("3", False)]
        async with session.transaction("4", Priority.SCHEDULED):
            pass  # the slot is free again

    asyncio.run(scenario())


def test_late_answer_is_discarded_before_the_next_transaction():
    async def scenario():
        clock = FakeClock()
        session, peer = setup(clock)

        async def first():
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"a?")
                await link.receive(2)

        task = asyncio.create_task(first())
        await clock.advance(1.5)
        with pytest.raises(CommunicationError):
            await task
        await peer.write(b"A!")  # answer for device 1, too late
        async with session.transaction("2", Priority.SCHEDULED) as link:
            await link.send(b"b?")
            await peer.write(b"B!")
            assert await link.receive(2) == b"B!"

    asyncio.run(scenario())


def test_answer_after_a_frame_error_is_discarded_for_the_same_address():
    async def scenario():
        clock = FakeClock()
        session, peer = setup(clock)

        class Garbled(Exception):
            pass

        with pytest.raises(Garbled):
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"r1")
                await peer.write(b"X")
                await link.receive(1)
                raise Garbled  # stands for a client that found a bad frame
        await peer.write(b"OLD")  # rest of the old answer arrives late
        async with session.transaction("1", Priority.SCHEDULED) as link:
            await link.send(b"r2")
            await peer.write(b"NEW")
            assert await link.receive(3) == b"NEW"

    asyncio.run(scenario())


def test_cancel_during_receive_releases_the_slot():
    async def scenario():
        clock = FakeClock()
        session, _peer = setup(clock)

        async def waiting():
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"x")
                await link.receive(10)

        task = asyncio.create_task(waiting())
        await clock.advance(0.1)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        async with session.transaction("2", Priority.CONTROL):
            pass

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("transport_class", "code", "io_errors"),
    [(ReadRaises, "resource_unavailable", 1), (ReadTimesOut, "response_timeout", 0)],
)
def test_plain_oserror_fails_the_resource_but_a_timeout_does_not(transport_class, code, io_errors):
    async def scenario():
        clock = FakeClock()
        failures = []
        ours, _peer = transport_class.pair(clock)
        session = Session(clock, ours, RequestQueue(clock), LIMITS, on_io_error=failures.append)
        with pytest.raises(CommunicationError) as raised:
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"q")
                await link.receive(2)
        assert raised.value.code == code
        assert "secret" not in str(raised.value)
        assert len(failures) == io_errors

    asyncio.run(scenario())


def test_error_while_closing_is_closed_and_not_a_device_failure():
    async def scenario():
        clock = FakeClock()
        health = Health()
        failures = []
        session, peer = setup(clock, health=health, on_io_error=failures.append)

        async def waiting():
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"x")
                await link.receive(4)

        task = asyncio.create_task(waiting())
        await clock.advance(0.1)
        session.close()
        peer.break_link()  # wakes the running read with OSError
        with pytest.raises(CommunicationError) as raised:
            await task
        assert raised.value.code == "closed"
        assert health.records == [] and failures == []

    asyncio.run(scenario())


def test_closed_is_checked_before_unavailable():
    async def scenario():
        clock = FakeClock()
        up = [False]
        session, _peer = setup(clock, available=lambda: up[0])
        with pytest.raises(CommunicationError) as raised:
            async with session.transaction("1", Priority.CONTROL):
                pass
        assert raised.value.code == "resource_unavailable"
        up[0] = True
        async with session.transaction("1", Priority.CONTROL):
            pass
        up[0] = False
        session.close()
        with pytest.raises(CommunicationError) as raised:
            async with session.transaction("1", Priority.CONTROL):
                pass
        assert raised.value.code == "closed"

    asyncio.run(scenario())


def test_wait_idle_returns_after_the_running_transaction_ends():
    async def scenario():
        clock = FakeClock()
        session, _peer = setup(clock)
        assert session.active == 0
        await session.wait_idle()  # idle at once
        entered = asyncio.Event()
        leave = asyncio.Event()

        async def hold():
            async with session.transaction("1", Priority.SCHEDULED):
                entered.set()
                await leave.wait()

        task = asyncio.create_task(hold())
        await entered.wait()
        assert session.active == 1
        waiter = asyncio.create_task(session.wait_idle())
        await clock.advance(0)
        assert not waiter.done()
        leave.set()
        await task
        await waiter
        assert session.active == 0

    asyncio.run(scenario())


def test_request_limit_and_contiguous_limit():
    async def scenario():
        clock = FakeClock()
        session, _peer = setup(clock)
        async with session.transaction("1", Priority.SCHEDULED) as link:
            await link.send(b"1")
            await link.send(b"2")
            with pytest.raises(CommunicationError) as raised:
                await link.send(b"3")
            assert raised.value.code == "transaction_limit"
        async with session.transaction("1", Priority.SCHEDULED, contiguous=True) as link:
            for _ in range(5):
                await link.send(b".")

    asyncio.run(scenario())


def test_duration_limit_ends_a_long_transaction():
    async def scenario():
        clock = FakeClock()
        session, _peer = setup(clock)
        async with session.transaction("1", Priority.SCHEDULED) as link:
            await link.send(b"1")
            await clock.advance(LIMITS.max_seconds(2, 0.0) + 0.01)
            with pytest.raises(CommunicationError) as raised:
                await link.send(b"2")
            assert raised.value.code == "transaction_limit"

    asyncio.run(scenario())


def test_frame_gap_between_telegrams():
    async def scenario():
        clock = FakeClock()
        limits = SessionLimits(
            response_timeout=1.0, frame_gap=0.5, max_requests=4, contiguous_max_requests=4
        )
        session, peer = setup(clock, limits=limits)

        async def two():
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"1")
                await link.send(b"2")

        task = asyncio.create_task(two())
        await clock.advance(0.0)
        assert await peer.read_some(timeout=0.0) == b"1"
        await clock.advance(0.49)
        assert await peer.read_some(timeout=0.0) == b""
        await clock.advance(0.01)
        await task
        assert await peer.read_some(timeout=0.0) == b"2"

    asyncio.run(scenario())


def test_minimum_pause_per_device():
    async def scenario():
        clock = FakeClock()
        session, _peer = setup(clock)
        timing = DeviceTiming(min_pause=2.0)
        async with session.transaction("1", Priority.SCHEDULED, timing=timing):
            pass
        start = clock.monotonic()
        task = asyncio.create_task(_enter(session, "1", timing))
        await clock.advance(2.0)
        await task
        assert clock.monotonic() - start == pytest.approx(2.0)

    async def _enter(session, address, timing):
        async with session.transaction(address, Priority.SCHEDULED, timing=timing):
            pass

    asyncio.run(scenario())


def test_receive_deadline_grows_with_size_at_2400_baud():
    async def scenario():
        clock = FakeClock()
        per_byte = byte_seconds(2400, 8, "E", 1)
        session, peer = setup(clock, seconds_per_byte=per_byte)

        async def read_long():
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"q")
                return await link.receive(255)

        task = asyncio.create_task(read_long())
        await clock.advance(1.0)
        writer = asyncio.create_task(peer.write(bytes(255)))  # 255 bytes take 1.17 s on the wire
        await clock.advance(1.17)
        await writer
        assert len(await task) == 255

    asyncio.run(scenario())


def test_blocked_device_is_refused_for_scheduled_but_not_for_control():
    async def scenario():
        clock = FakeClock()
        session, _peer = setup(clock, health=Health(blocked=12.34))
        with pytest.raises(CommunicationError) as raised:
            async with session.transaction("1", Priority.SCHEDULED):
                pass
        assert raised.value.code == "device_blocked" and raised.value.params == {"retry_in": 12.3}
        async with session.transaction("1", Priority.CONTROL):
            pass

    asyncio.run(scenario())


def test_io_error_becomes_resource_unavailable():
    async def scenario():
        clock = FakeClock()
        failures = []
        session, peer = setup(clock, on_io_error=failures.append)
        peer.break_link()
        with pytest.raises(CommunicationError) as raised:
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"x")
        assert raised.value.code == "resource_unavailable" and failures == ["OSError"]

    asyncio.run(scenario())


def test_closed_session_refuses_the_next_telegram():
    async def scenario():
        clock = FakeClock()
        session, _peer = setup(clock)
        async with session.transaction("1", Priority.SCHEDULED) as link:
            await link.send(b"1")
            session.close()
            with pytest.raises(CommunicationError) as raised:
                await link.send(b"2")
            assert raised.value.code == "closed"

    asyncio.run(scenario())


def test_max_seconds_counts_two_frame_gaps_and_the_wire_time_per_request():
    limits = SessionLimits(
        response_timeout=1.0, frame_gap=0.5, max_requests=2, contiguous_max_requests=5
    )
    assert limits.max_seconds(2, 0.001) == pytest.approx(2 * (1.0 + 2 * 256 * 0.001 + 2 * 0.5))
    assert limits.max_seconds(2, 0.001) == pytest.approx(5.024)


class Hanging(MemoryTransport):
    """A transport whose calls never come back, as a driver that hangs would."""

    hang: frozenset[str] = frozenset()

    async def write(self, data):
        if "write" in self.hang:
            await asyncio.Event().wait()
        await super().write(data)

    async def read(self, size, timeout):
        if "read" in self.hang:
            await asyncio.Event().wait()
        return await super().read(size, timeout)

    async def discard_input(self):
        if "discard" in self.hang:
            await asyncio.Event().wait()
        await super().discard_input()

    async def drain_input(self):
        if "drain" in self.hang:
            await asyncio.Event().wait()
        await super().drain_input()


def hanging(hang):
    class Specific(Hanging):
        pass

    Specific.hang = frozenset(hang)
    return Specific


@pytest.mark.parametrize("hang", [{"write"}, {"read"}, {"discard"}, {"drain"}])
def test_a_transport_call_that_never_returns_fails_the_resource(hang):
    async def scenario():
        clock = FakeClock()
        failures = []
        health = Health()
        ours, _peer = hanging(hang).pair(clock)
        session = Session(
            clock, ours, RequestQueue(clock), LIMITS, on_io_error=failures.append, health=health
        )

        async def work():
            async with session.transaction("1", Priority.SCHEDULED) as link:
                if "discard" in hang:
                    session._slots[0].dirty = True
                await link.send(b"q")
                await link.receive(2)

        task = asyncio.create_task(work())
        await clock.advance(1.5)
        assert not task.done()  # response timeout 1.0 plus a margin is not over yet
        await clock.advance(10.0)
        with pytest.raises(CommunicationError) as raised:
            await asyncio.wait_for(task, 1.0)
        assert raised.value.code == "resource_unavailable"  # not response_timeout
        assert failures == ["TimeoutError"]
        assert health.records == []  # the device is not blamed
        assert session.active == 0

    asyncio.run(scenario())


def test_a_late_answer_that_follows_a_completed_transaction_is_not_taken_by_the_next():
    async def scenario():
        clock = FakeClock()
        session, peer = setup(clock)
        async with session.transaction("1", Priority.SCHEDULED) as link:
            await link.send(b"r1")
            await peer.write(b"AA")
            assert await link.receive(2) == b"AA"
        await peer.write(b"ZZ")  # the late answer of an earlier telegram: same unit, same size
        async with session.transaction("1", Priority.SCHEDULED) as link:
            await link.send(b"r2")
            await peer.write(b"BB")
            assert await link.receive(2) == b"BB"

    asyncio.run(scenario())


class CountingDrain(MemoryTransport):
    discards = 0

    async def discard_input(self):
        type(self).discards += 1
        await super().discard_input()


def test_the_flush_before_a_transaction_does_not_use_the_waiting_discard():
    async def scenario():
        clock = FakeClock()
        CountingDrain.discards = 0
        ours, _peer = CountingDrain.pair(clock)
        session = Session(clock, ours, RequestQueue(clock), LIMITS)
        for _ in range(3):
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"q")
        assert CountingDrain.discards == 0

    asyncio.run(scenario())


def test_a_transaction_held_without_sending_loses_the_slot_after_its_limit():
    async def scenario():
        clock = FakeClock()
        session, _peer = setup(clock)  # two telegrams may take 2.0 s
        sent = asyncio.Event()
        got_in = []

        async def holder():
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"x")
                sent.set()
                await clock.sleep(10.0)  # holds the bus without touching it
                with pytest.raises(CommunicationError) as raised:
                    await link.send(b"y")
                assert raised.value.code == "transaction_limit"
                with pytest.raises(CommunicationError) as raised:
                    await link.receive(1)
                assert raised.value.code == "transaction_limit"

        async def waiter():
            async with session.transaction("2", Priority.SCHEDULED, max_wait=30.0):
                got_in.append(clock.monotonic())

        first = asyncio.create_task(holder())
        await sent.wait()
        start = clock.monotonic()
        second = asyncio.create_task(waiter())
        await clock.advance(1.5)
        assert got_in == []
        await clock.advance(0.6)  # beyond the 2.0 s limit
        assert len(got_in) == 1 and got_in[0] - start <= 2.1
        await clock.advance(10.0)
        await asyncio.gather(first, second)
        assert session.active == 0

    asyncio.run(asyncio.wait_for(scenario(), 5.0))


class Tracking(MemoryTransport):
    """Counts transport calls that run at the same time."""

    running = 0
    peak = 0

    async def _tracked(self, call):
        cls = type(self)
        cls.running += 1
        cls.peak = max(cls.peak, cls.running)
        try:
            return await call
        finally:
            cls.running -= 1

    async def write(self, data):
        return await self._tracked(super().write(data))

    async def read(self, size, timeout):
        return await self._tracked(super().read(size, timeout))

    async def discard_input(self):
        return await self._tracked(super().discard_input())

    async def drain_input(self):
        return await self._tracked(super().drain_input())


def test_the_slot_of_an_expired_transaction_waits_for_its_call_in_flight():
    async def scenario():
        clock = FakeClock()
        Tracking.running = Tracking.peak = 0
        ours, _peer = Tracking.pair(clock)
        session = Session(clock, ours, RequestQueue(clock), LIMITS)
        entered = []

        async def holder():
            timing = DeviceTiming(response_timeout=5.0)
            async with session.transaction("1", Priority.SCHEDULED, timing=timing) as link:
                await link.send(b"x")
                with pytest.raises(CommunicationError) as raised:
                    await link.receive(2)  # in flight when the 2.0 s limit passes
                assert raised.value.code == "response_timeout"

        async def waiter():
            async with session.transaction("2", Priority.SCHEDULED, max_wait=30.0) as link:
                entered.append(clock.monotonic())
                await link.send(b"y")

        first = asyncio.create_task(holder())
        await clock.advance(0.1)
        start = clock.monotonic() - 0.1
        second = asyncio.create_task(waiter())
        await clock.advance(3.0)  # the limit has passed, the read still runs
        assert entered == []
        await clock.advance(3.0)
        await asyncio.gather(first, second)
        assert entered and entered[0] - start >= 5.0
        assert Tracking.peak == 1  # never two calls on the transport at once

    asyncio.run(asyncio.wait_for(scenario(), 5.0))


def test_after_an_expired_transaction_the_next_one_flushes_with_the_waiting_discard():
    async def scenario():
        clock = FakeClock()
        CountingDrain.discards = 0
        ours, _peer = CountingDrain.pair(clock)
        session = Session(clock, ours, RequestQueue(clock), LIMITS)
        sent = asyncio.Event()

        async def holder():
            async with session.transaction("1", Priority.SCHEDULED):
                pass

        async def expiring():
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"x")
                sent.set()
                await clock.sleep(5.0)

        task = asyncio.create_task(expiring())
        await sent.wait()
        await clock.advance(2.5)
        async with session.transaction("2", Priority.SCHEDULED) as link:
            await link.send(b"y")
        assert CountingDrain.discards == 1
        await clock.advance(5.0)
        await task

    asyncio.run(asyncio.wait_for(scenario(), 5.0))


def test_leaving_an_expired_transaction_does_not_free_the_slot_of_the_next_one():
    async def scenario():
        clock = FakeClock()
        session, _peer = setup(clock)
        sent = asyncio.Event()
        leave = asyncio.Event()
        second_in = asyncio.Event()
        second_leave = asyncio.Event()
        third_in = []

        async def first():
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"x")
                sent.set()
                await leave.wait()

        async def second():
            async with session.transaction("2", Priority.SCHEDULED):
                second_in.set()
                await second_leave.wait()

        async def third():
            async with session.transaction("3", Priority.SCHEDULED, max_wait=60.0):
                third_in.append(True)

        one = asyncio.create_task(first())
        await sent.wait()
        two = asyncio.create_task(second())
        three = asyncio.create_task(third())
        await clock.advance(2.5)  # first expires, second takes the slot
        assert second_in.is_set()
        leave.set()  # first leaves late: its release must not free the slot of second
        await clock.advance(0.1)
        assert third_in == []
        second_leave.set()
        await clock.advance(0.1)
        await asyncio.gather(one, two, three)
        assert third_in == [True]

    asyncio.run(asyncio.wait_for(scenario(), 5.0))


def test_receive_some_returns_what_is_buffered():
    async def scenario():
        clock = FakeClock()
        session, peer = setup(clock)
        async with session.transaction("1", Priority.SCHEDULED) as link:
            await link.send(b"q")
            await peer.write(b"abc")
            assert await link.receive_some() == b"abc"

    asyncio.run(scenario())


def test_receive_some_without_data_is_response_timeout_and_marks_dirty():
    async def scenario():
        clock = FakeClock()
        session, _peer = setup(clock)
        with pytest.raises(CommunicationError) as raised:
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"q")
                task = asyncio.create_task(link.receive_some())
                await clock.advance(1.5)
                await task
        assert raised.value.code == "response_timeout"
        assert session._slots[0].dirty
        calls = []
        original = session._slots[0].transport.discard_input

        async def spy():
            calls.append("discard")
            await original()

        session._slots[0].transport.discard_input = spy
        async with session.transaction("1", Priority.SCHEDULED) as link:
            await link.send(b"q")
        assert calls == ["discard"]

    asyncio.run(scenario())


class PeerClosing(MemoryTransport):
    closing: frozenset[str] = frozenset()

    async def write(self, data):
        if "write" in self.closing:
            raise PeerClosed
        await super().write(data)

    async def read_some(self, timeout):
        if "read_some" in self.closing:
            raise PeerClosed
        return await super().read_some(timeout)


def closing(*where):
    class Specific(PeerClosing):
        pass

    Specific.closing = frozenset(where)
    return Specific


def test_peer_closed_becomes_connection_closed_without_failing_the_resource():
    async def scenario():
        clock = FakeClock()
        failures = []
        health = Health()
        ours, _peer = closing("read_some").pair(clock)
        session = Session(
            clock, ours, RequestQueue(clock), LIMITS, on_io_error=failures.append, health=health
        )
        with pytest.raises(CommunicationError) as raised:
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"q")
                await link.receive_some()
        assert raised.value.code == "connection_closed"
        assert raised.value.__context__ is None
        assert failures == [] and health.records == []

    asyncio.run(scenario())


@pytest.mark.parametrize("where", ["write", "read_some"])
def test_peer_closed_in_write_and_in_receive_some_becomes_connection_closed(where):
    async def scenario():
        clock = FakeClock()
        failures = []
        ours, _peer = closing(where).pair(clock)
        session = Session(clock, ours, RequestQueue(clock), LIMITS, on_io_error=failures.append)
        with pytest.raises(CommunicationError) as raised:
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"q")
                await link.receive_some()
        assert raised.value.code == "connection_closed"
        assert failures == []

    asyncio.run(scenario())


class SlowConnect(MemoryTransport):
    connect = 0.0

    @property
    def connect_seconds(self):
        return self.connect

    async def write(self, data):
        await self._clock.sleep(2.5)
        await super().write(data)


@pytest.mark.parametrize(("connect", "code"), [(3.0, None), (0.0, "resource_unavailable")])
def test_write_bound_includes_connect_seconds(connect, code):
    async def scenario():
        clock = FakeClock()
        limits = SessionLimits(
            response_timeout=1.0, frame_gap=0.0, max_requests=5, contiguous_max_requests=5
        )

        class Specific(SlowConnect):
            pass

        Specific.connect = connect
        ours, _peer = Specific.pair(clock)
        session = Session(clock, ours, RequestQueue(clock), limits)

        async def work():
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"q")

        task = asyncio.create_task(work())
        await clock.advance(3.0)
        await clock.advance(3.0)
        if code is None:
            await asyncio.wait_for(task, 1.0)
        else:
            with pytest.raises(CommunicationError) as raised:
                await asyncio.wait_for(task, 1.0)
            assert raised.value.code == code

    asyncio.run(scenario())


def test_reset_makes_the_next_transaction_discard_first():
    async def scenario():
        clock = FakeClock()
        session, _peer = setup(clock)
        calls = []
        original = session._slots[0].transport.discard_input

        async def spy():
            calls.append("discard")
            await original()

        session._slots[0].transport.discard_input = spy
        async with session.transaction("1", Priority.SCHEDULED) as link:
            link.reset()
        assert calls == []
        async with session.transaction("1", Priority.SCHEDULED) as link:
            await link.send(b"q")
        assert calls == ["discard"]

    asyncio.run(scenario())


def test_link_exposes_peer_credentials_and_memo():
    async def scenario():
        clock = FakeClock()
        credentials = Credentials("admin", Secret("geheim"))
        session, _peer = setup(clock, peer="dev.local", credentials=credentials)
        async with session.transaction("1", Priority.SCHEDULED) as link:
            assert link.peer == "dev.local"
            assert link.credentials is credentials
            link.memo["nonce"] = "n1"
        async with session.transaction("1", Priority.SCHEDULED) as link:
            assert link.memo == {"nonce": "n1"}
        session.clear_memo()
        async with session.transaction("1", Priority.SCHEDULED) as link:
            assert link.memo == {}

    asyncio.run(scenario())


def two_slot_session(clock, **kwargs):
    ours = []
    peers = []
    for _ in range(2):
        transport, peer = MemoryTransport.pair(clock)
        ours.append(transport)
        peers.append(peer)
    session = Session(clock, ours, RequestQueue(clock, capacity=2), LIMITS, **kwargs)
    return session, ours, peers


def test_two_slots_use_their_own_transport_and_dirty_state():
    async def scenario():
        clock = FakeClock()
        session, ours, peers = two_slot_session(clock)
        discards = []
        for index, transport in enumerate(ours):
            original = transport.discard_input

            async def spy(original=original, index=index):
                discards.append(index)
                await original()

            transport.discard_input = spy
        # a read timeout on slot 0 makes only slot 0 dirty
        with pytest.raises(CommunicationError) as raised:
            async with session.transaction("1", Priority.SCHEDULED) as link:
                await link.send(b"q")
                task = asyncio.create_task(link.receive(2))
                await clock.advance(1.5)
                await task
        assert raised.value.code == "response_timeout"
        discards.clear()
        assert await peers[0].read(1, timeout=0.0) == b"q"
        assert session._slots[0].dirty and not session._slots[1].dirty
        # slot 0 is dirty; a transaction on slot 1 must not flush
        async with session.transaction("2", Priority.SCHEDULED) as holder:
            assert holder._slot is session._slots[0]
            await holder.send(b"a")
            assert await peers[0].read(1, timeout=0.0) == b"a"
            async with session.transaction("3", Priority.SCHEDULED) as other:
                assert other._slot is session._slots[1]
                await other.send(b"b")
                assert await peers[1].read(1, timeout=0.0) == b"b"
        assert 1 not in discards and 0 in discards

    asyncio.run(scenario())


def test_min_pause_holds_across_slots():
    async def scenario():
        clock = FakeClock()
        session, _ours, _peers = two_slot_session(clock)
        timing = DeviceTiming(min_pause=1.0)
        slots = []
        async with session.transaction("2", Priority.SCHEDULED) as holder:
            assert holder._slot is session._slots[0]
            async with session.transaction("1", Priority.SCHEDULED, timing=timing) as first:
                slots.append(first._slot)
                await first.send(b"a")
        ended = clock.monotonic()  # slot 0 is free again, slot 1 was used by device 1
        started = []

        async def second():
            async with session.transaction("1", Priority.SCHEDULED, timing=timing) as link:
                slots.append(link._slot)
                started.append(clock.monotonic())
                await link.send(b"b")

        task = asyncio.create_task(second())
        await clock.advance(0.5)
        assert started == []
        await clock.advance(0.6)
        await task
        assert slots == [session._slots[1], session._slots[0]]  # two different slots
        assert started[0] >= ended + 1.0

    asyncio.run(scenario())


def test_one_device_may_use_two_slots_at_once():
    async def scenario():
        clock = FakeClock()
        session, _ours, peers = two_slot_session(clock)
        timing = DeviceTiming(min_pause=1.0)
        async with session.transaction("1", Priority.SCHEDULED, timing=timing) as first:
            await first.send(b"a")
            begin = clock.monotonic()
            async with session.transaction("1", Priority.SCHEDULED, timing=timing) as second:
                await second.send(b"b")
            assert clock.monotonic() == begin  # not paused against the running one
            assert await peers[0].read(1, timeout=0.0) == b"a"
            assert await peers[1].read(1, timeout=0.0) == b"b"

    asyncio.run(scenario())


def test_memo_is_per_slot_and_clear_memo_clears_all():
    async def scenario():
        clock = FakeClock()
        session, _ours, _peers = two_slot_session(clock)
        async with session.transaction("1", Priority.SCHEDULED) as first:
            first.memo["k"] = 1
            async with session.transaction("2", Priority.SCHEDULED) as second:
                assert "k" not in second.memo
                second.memo["k"] = 2
        session.clear_memo()
        assert all(not slot.memo for slot in session._slots)

    asyncio.run(scenario())


def test_failure_on_one_slot_voids_the_exchange_on_the_other():
    async def scenario():
        clock = FakeClock()
        failures = []
        session, ours, _peers = two_slot_session(clock, on_io_error=failures.append)

        async def broken_write(data):
            raise OSError(5, "text")

        ours[1].write = broken_write
        outcomes = []

        async def first():
            try:
                async with session.transaction("1", Priority.SCHEDULED) as link:
                    await link.send(b"a")
                    await link.receive(2)
            except CommunicationError as error:
                outcomes.append(error.code)

        task = asyncio.create_task(first())
        await clock.advance(0)
        with pytest.raises(CommunicationError) as raised:
            async with session.transaction("2", Priority.SCHEDULED) as link:
                await link.send(b"b")
        assert raised.value.code == "resource_unavailable" and failures == ["OSError"]
        await clock.advance(2.0)
        await task
        assert outcomes == ["resource_unavailable"]  # not response_timeout
        assert session.active == 0

    asyncio.run(scenario())


async def _answer_in_two_parts(timing):
    """An answer in two parts, both after the longest duration the resource allows: the read
    already under way delivers the first, only the next one meets the limit."""
    clock = FakeClock()
    session, peer = setup(clock)
    limit = LIMITS.max_seconds(LIMITS.max_requests, 0.0)
    parts = []

    async def work():
        async with session.transaction("1", Priority.MANUAL, timing=timing) as link:
            await link.send(b"q")
            parts.append(await link.receive_some())
            parts.append(await link.receive_some())

    task = asyncio.create_task(work())
    await clock.advance(limit + 0.5)
    await peer.write(b"head")
    await clock.advance(0.5)
    await peer.write(b"body")
    await clock.advance(0.1)
    await task
    return parts


def test_a_longer_response_timeout_of_the_device_lengthens_the_transaction():
    timing = DeviceTiming(response_timeout=10 * LIMITS.response_timeout, extends_transaction=True)

    assert asyncio.run(_answer_in_two_parts(timing)) == [b"head", b"body"]


def test_without_the_flag_a_longer_device_timeout_does_not_lengthen_the_transaction():
    timing = DeviceTiming(response_timeout=10 * LIMITS.response_timeout)

    with pytest.raises(CommunicationError) as raised:
        asyncio.run(_answer_in_two_parts(timing))

    assert raised.value.code == "transaction_limit"


def test_max_seconds_takes_the_longer_of_both_response_timeouts():
    assert LIMITS.max_seconds(2, 0.0, 10.0) == pytest.approx(20.0)
    assert LIMITS.max_seconds(2, 0.0, 0.1) == LIMITS.max_seconds(2, 0.0)


@pytest.mark.parametrize("call", ["receive", "receive_some"])
def test_closed_session_refuses_to_receive(call):
    async def scenario():
        clock = FakeClock()
        session, peer = setup(clock)
        async with session.transaction("1", Priority.SCHEDULED) as link:
            await link.send(b"1")
            await peer.write(b"2")
            session.close()
            with pytest.raises(CommunicationError) as raised:
                await (link.receive(1) if call == "receive" else link.receive_some())
            assert raised.value.code == "closed"

    asyncio.run(scenario())


# --- the pause of a device leaves the bus to the others -----------------------------------------


async def _use(session, clock, address, timing, log, *, seconds=0.0, **options):
    async with session.transaction(address, Priority.SCHEDULED, timing=timing, **options):
        log.append((address, clock.monotonic()))
        await clock.sleep(seconds)


async def _used_once(clock, timing):
    """A session on which device "1" has just ended a transaction, and the time of its end."""
    session, _peer = setup(clock)
    async with session.transaction("1", Priority.SCHEDULED, timing=timing):
        pass
    return session, clock.monotonic()


def test_a_pausing_device_leaves_the_bus_to_the_others():
    async def scenario():
        clock, log, timing = FakeClock(), [], DeviceTiming(min_pause=2.0)
        session, start = await _used_once(clock, timing)
        pausing = asyncio.create_task(_use(session, clock, "1", timing, log))
        await clock.advance(0.5)
        other = asyncio.create_task(_use(session, clock, "2", DeviceTiming(), log))
        await clock.advance(1.0)
        assert log == [("2", start + 0.5)]
        assert session.active == 0  # a pause is no running transaction
        await clock.advance(0.5)
        await asyncio.gather(pausing, other)
        assert log[1] == ("1", pytest.approx(start + 2.0))

    asyncio.run(scenario())


def test_the_pause_holds_between_two_waiting_transactions_of_a_device():
    async def scenario():
        clock, log, timing = FakeClock(), [], DeviceTiming(min_pause=2.0)
        session, start = await _used_once(clock, timing)
        tasks = [
            asyncio.create_task(_use(session, clock, "1", timing, log, seconds=1.0))
            for _ in range(3)
        ]
        for _ in range(24):
            await clock.advance(0.5)
        await asyncio.gather(*tasks)
        assert [at - start for _, at in log] == pytest.approx([2.0, 5.0, 8.0])

    asyncio.run(scenario())


def test_a_pause_longer_than_the_queue_time_is_no_failure():
    async def scenario():
        clock, log, timing = FakeClock(), [], DeviceTiming(min_pause=60.0)
        session, start = await _used_once(clock, timing)
        task = asyncio.create_task(_use(session, clock, "1", timing, log, max_wait=30.0))
        await clock.advance(60.0)
        await task
        assert log == [("1", pytest.approx(start + 60.0))]

    asyncio.run(scenario())


def test_the_queue_time_is_limited_over_all_attempts():
    async def scenario():
        clock, log, timing = FakeClock(), [], DeviceTiming(min_pause=1.0)
        session, _start = await _used_once(clock, timing)
        tasks = [
            asyncio.create_task(_use(session, clock, "1", timing, log, seconds=1.5, max_wait=2.0))
            for _ in range(4)
        ]
        for _ in range(60):
            await clock.advance(0.5)
        results = await asyncio.gather(*tasks, return_exceptions=True)
        # the others wait 1.5 s in the queue in the first round, so 0.5 s are left for the second
        codes = [getattr(result, "code", "done") for result in results]
        assert sorted(codes) == ["done", "done", "overdue", "overdue"]
        assert len(log) == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("end", ["closed", "cancelled"])
def test_a_pause_that_does_not_come_to_a_transaction_leaves_nothing_behind(end):
    async def scenario():
        clock, log, timing = FakeClock(), [], DeviceTiming(min_pause=2.0)
        session, _start = await _used_once(clock, timing)
        task = asyncio.create_task(_use(session, clock, "1", timing, log))
        await clock.advance(1.0)
        if end == "closed":
            session.close()
        else:
            task.cancel()
        await clock.advance(1.0)
        (result,) = await asyncio.gather(task, return_exceptions=True)
        assert getattr(result, "code", "cancelled") == end
        assert (log, session.active, session._queue.stats.active) == ([], 0, 0)

    asyncio.run(scenario())
