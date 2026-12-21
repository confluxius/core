import asyncio
import errno
import socket
import struct
import sys

import pytest

from confluxius.core.clock import FakeClock
from confluxius.core.endpoints import multicast_key
from confluxius.transports.memory import MemoryDatagramTransport
from confluxius.transports.multicast import MulticastTransport

GROUP = "239.12.255.254"
LOOPBACK = "127.0.0.1"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("", 0))
        return probe.getsockname()[1]


@pytest.fixture
def port() -> int:
    """A free UDP port; skips when this host refuses multicast membership on loopback."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        request = struct.pack("4s4s", socket.inet_aton(GROUP), socket.inet_aton(LOOPBACK))
        try:
            probe.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, request)
        except OSError as exc:
            pytest.skip(f"host refuses IP_ADD_MEMBERSHIP on loopback: {exc.strerror or exc}")
    return _free_port()


def _sender() -> socket.socket:
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sender.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(LOOPBACK))
    sender.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    return sender


def test_multicast_key_lowercases_interface():
    assert multicast_key(GROUP, 9522, "ABC") == f"multicast:{GROUP}:9522:abc"
    assert MulticastTransport(GROUP, 9522, "").keys == frozenset({f"multicast:{GROUP}:9522:"})


def test_two_receivers_share_the_port(port):
    async def scenario():
        first = MulticastTransport(GROUP, port, LOOPBACK)
        second = MulticastTransport(GROUP, port, LOOPBACK)
        await first.open()
        await second.open()
        sender = _sender()
        try:
            try:
                for index in range(3):
                    sender.sendto(b"packet-%d" % index, (GROUP, port))
            except OSError as exc:
                pytest.skip(f"host cannot send multicast on loopback: {exc.strerror or exc}")
            for receiver in (first, second):
                got = []
                for _ in range(3):
                    got.append(await receiver.receive(2.0))
                if got[0] is None:
                    pytest.skip("host does not loop multicast back on 127.0.0.1")
                assert got == [b"packet-0", b"packet-1", b"packet-2"]
        finally:
            sender.close()
            assert await first.close(1.0)
            assert await second.close(1.0)

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux binds to the group address")
def test_linux_ignores_unicast_to_the_port(port):
    async def scenario():
        receiver = MulticastTransport(GROUP, port, LOOPBACK)
        await receiver.open()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                sender.sendto(b"unicast", (LOOPBACK, port))
            assert await receiver.receive(0.3) is None
        finally:
            await receiver.close(1.0)

    asyncio.run(scenario())


def test_receive_returns_none_on_timeout(port):
    async def scenario():
        receiver = MulticastTransport(GROUP, port, LOOPBACK)
        await receiver.open()
        try:
            assert await receiver.receive(0.05) is None
        finally:
            await receiver.close(1.0)

    asyncio.run(scenario())


def test_close_is_idempotent_and_receive_after_close_fails(port):
    async def scenario():
        receiver = MulticastTransport(GROUP, port, LOOPBACK)
        assert await receiver.close(1.0)  # never opened
        await receiver.open()
        assert await receiver.close(1.0)
        assert await receiver.close(1.0)
        with pytest.raises(OSError):
            await receiver.receive(0.05)

    asyncio.run(scenario())


def test_memory_datagram_transport_delivers_in_order_and_times_out():
    async def scenario():
        clock = FakeClock()
        transport = MemoryDatagramTransport(clock)
        await transport.open()
        transport.push(b"a")
        transport.push(b"b")
        assert await transport.receive(0.0) == b"a"
        assert await transport.receive(1.0) == b"b"
        waiting = asyncio.create_task(transport.receive(1.0))
        await clock.advance(1.0)
        assert await waiting is None
        waiting = asyncio.create_task(transport.receive(5.0))
        await asyncio.sleep(0)
        transport.push(b"late")
        assert await waiting == b"late"
        assert await transport.close(1.0)
        assert transport.closed == 1

    asyncio.run(scenario())


def test_memory_datagram_transport_fail_raises_once_then_recovers():
    async def scenario():
        clock = FakeClock()
        transport = MemoryDatagramTransport(clock)
        waiting = asyncio.create_task(transport.receive(5.0))
        await asyncio.sleep(0)
        transport.fail(OSError("down"))
        with pytest.raises(OSError):
            await waiting
        transport.push(b"x")
        assert await transport.receive(0.0) == b"x"

    asyncio.run(scenario())


def test_close_during_receive_raises_oserror(port):
    async def scenario():
        receiver = MulticastTransport(GROUP, port, LOOPBACK)
        await receiver.open()
        waiting = asyncio.create_task(receiver.receive(5.0))
        await asyncio.sleep(0.05)
        assert await receiver.close(1.0)
        with pytest.raises(OSError) as raised:
            await asyncio.wait_for(waiting, 1.0)
        assert not isinstance(raised.value, TimeoutError)  # a hang would be a TimeoutError
        assert raised.value.errno == errno.ECONNABORTED

    asyncio.run(scenario())


def test_external_cancel_of_receive_stays_cancelled(port):
    async def scenario():
        receiver = MulticastTransport(GROUP, port, LOOPBACK)
        await receiver.open()
        try:
            waiting = asyncio.create_task(receiver.receive(5.0))
            await asyncio.sleep(0.05)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
        finally:
            await receiver.close(1.0)

    asyncio.run(scenario())


def test_the_largest_datagram_fits(port):
    """Windows reports a datagram that is larger than the buffer as an error."""
    largest = 65_507  # what UDP over IPv4 can carry

    async def scenario():
        receiver = MulticastTransport(GROUP, port, LOOPBACK)
        await receiver.open()
        sender = _sender()
        try:
            try:
                sender.sendto(bytes(largest), (GROUP, port))
            except OSError as exc:
                pytest.skip(f"host cannot send multicast on loopback: {exc.strerror or exc}")
            got = await receiver.receive(2.0)
            if got is None:
                pytest.skip("host does not loop multicast back on 127.0.0.1")
            assert len(got) == largest
        finally:
            sender.close()
            await receiver.close(1.0)

    asyncio.run(scenario())
