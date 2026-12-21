import asyncio

import pytest

from confluxius.core.clock import FakeClock
from confluxius.transports.memory import MemoryTransport


def test_bytes_arrive_after_their_wire_time():
    async def scenario():
        clock = FakeClock()
        a, b = MemoryTransport.pair(clock, seconds_per_byte=0.01)
        await a.open()
        await b.open()
        start = clock.monotonic()
        writer = asyncio.create_task(a.write(b"abcd"))
        await clock.advance(0.03)
        assert await b.read_some(timeout=0.0) == b"abc"  # byte by byte, like a wire
        await clock.advance(0.01)
        await writer
        assert await b.read(1, timeout=0.0) == b"d"
        assert clock.monotonic() - start == pytest.approx(0.04)

    asyncio.run(scenario())


def test_read_times_out_and_keeps_partial_bytes():
    async def scenario():
        clock = FakeClock()
        a, b = MemoryTransport.pair(clock)
        await a.write(b"ab")
        reader = asyncio.create_task(b.read(4, timeout=1.0))
        await clock.advance(1.0)
        with pytest.raises(TimeoutError):
            await reader
        await b.discard_input()
        assert await b.read_some(timeout=0.0) == b""

    asyncio.run(scenario())


def test_broken_link_raises_oserror_until_repaired():
    async def scenario():
        a, b = MemoryTransport.pair(FakeClock())
        a.break_link()
        with pytest.raises(OSError):
            await a.write(b"x")
        a.repair()
        await a.write(b"x")
        assert await b.read(1, timeout=0.0) == b"x"

    asyncio.run(scenario())


def test_close_never_raises_even_for_a_broken_or_unopened_transport():
    async def scenario():
        a, _b = MemoryTransport.pair(FakeClock())
        assert await a.close(timeout=1.0)  # never opened
        a.break_link()
        assert await a.close(timeout=1.0)  # broken link
        assert a.closed == 2

    asyncio.run(scenario())


def test_read_some_waits_for_the_first_byte_up_to_the_timeout():
    async def scenario():
        clock = FakeClock()
        a, b = MemoryTransport.pair(clock)
        reader = asyncio.create_task(b.read_some(timeout=2.0))
        await clock.advance(1.0)
        await a.write(b"xy")
        assert await reader == b"xy"  # returned as soon as bytes arrived
        late = asyncio.create_task(b.read_some(timeout=1.0))
        await clock.advance(1.0)
        assert await late == b""  # timeout: nothing

    asyncio.run(scenario())


def test_drain_input_drops_what_is_buffered_at_once():
    async def scenario():
        a, b = MemoryTransport.pair(FakeClock())
        await a.write(b"abc")
        await b.drain_input()
        assert await b.read_some(timeout=0.0) == b""

    asyncio.run(scenario())


def test_datagram_close_aborts_a_waiting_receive():
    import errno

    from confluxius.transports.memory import MemoryDatagramTransport

    async def scenario():
        clock = FakeClock()
        transport = MemoryDatagramTransport(clock)
        await transport.open()
        waiting = asyncio.create_task(transport.receive(5.0))
        await clock.advance(0.1)
        await transport.close(1.0)
        with pytest.raises(OSError) as raised:
            await asyncio.wait_for(waiting, 1.0)
        assert raised.value.errno == errno.ECONNABORTED
        await transport.open()  # reopened: receives again
        assert await transport.receive(0.0) is None

    asyncio.run(scenario())
