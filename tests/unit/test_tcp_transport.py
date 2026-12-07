import asyncio
import contextlib
import errno
import hashlib
import socket
import ssl
import struct
import time
from pathlib import Path

import pytest

from confluxius.core.clock import FakeClock, SystemClock
from confluxius.core.request_queue import RequestQueue
from confluxius.core.session import Session, SessionLimits
from confluxius.core.transport import PeerClosed
from confluxius.plugin_api import CommunicationError, Priority
from confluxius.transports import tcp as tcp_module
from confluxius.transports.resolver import ResolveFailed
from confluxius.transports.tcp import TcpTransport
from confluxius.transports.tls import TlsFingerprintMismatch


def test_tcp_round_trip_and_peer_close_is_an_oserror():
    async def scenario():
        async def echo(reader, writer):
            data = await reader.readexactly(3)
            writer.write(data)
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(echo, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        transport = TcpTransport(SystemClock(), "127.0.0.1", port)
        assert transport.keys == {f"tcp:127.0.0.1:{port}"} and transport.byte_seconds == 0.0
        try:
            await transport.open()
            await transport.write(b"abc")
            assert await transport.read(3, timeout=1.0) == b"abc"
            with pytest.raises(OSError):
                await transport.read(1, timeout=1.0)
        finally:
            await transport.close(timeout=1.0)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_unreachable_host_is_an_oserror_or_timeout():
    async def scenario():
        transport = TcpTransport(SystemClock(), "127.0.0.1", 1, connect_timeout=1.0)
        with pytest.raises(OSError):
            await transport.open()

    asyncio.run(scenario())


def test_never_opened_close_is_true_and_calls_fail_with_oserror():
    async def scenario():
        transport = TcpTransport(SystemClock(), "127.0.0.1", 1)
        assert await transport.close(timeout=1.0) is True
        for call in (
            transport.write(b"x"),
            transport.read(1, timeout=0.1),
            transport.read_some(0.1),
        ):
            with pytest.raises(OSError):
                await call

    asyncio.run(scenario())


def test_read_some_discard_and_concurrent_close():
    async def scenario():
        sent = asyncio.Event()

        async def handler(reader, writer):
            writer.write(b"hello")
            await writer.drain()
            sent.set()
            await reader.read(1)  # stays open until the client closes
            writer.close()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        transport = TcpTransport(SystemClock(), "127.0.0.1", port)
        try:
            await transport.open()
            await sent.wait()
            assert await transport.read_some(1.0) == b"hello"
            assert await transport.read_some(0.05) == b""
            await transport.discard_input()
            reading = asyncio.create_task(transport.read(1, timeout=30.0))
            await asyncio.sleep(0.05)
            results = await asyncio.gather(
                transport.close(timeout=1.0), transport.close(timeout=1.0)
            )
            assert results == [True, True]
            with pytest.raises(OSError):
                await asyncio.wait_for(reading, 2.0)
        finally:
            await transport.close(timeout=1.0)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_read_some_after_the_peer_closed_is_an_oserror():
    async def scenario():
        async def handler(reader, writer):
            writer.close()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        transport = TcpTransport(SystemClock(), "127.0.0.1", port)
        try:
            await transport.open()
            with pytest.raises(OSError):
                await transport.read_some(1.0)
        finally:
            await transport.close(timeout=1.0)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_close_during_open_leaves_no_connection():
    async def scenario():
        async def handler(reader, writer):
            writer.close()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        transport = TcpTransport(SystemClock(), "127.0.0.1", port)
        try:
            opening = asyncio.create_task(transport.open())
            await asyncio.sleep(0)
            await transport.close(timeout=1.0)
            result = (await asyncio.gather(opening, return_exceptions=True))[0]
            assert isinstance(result, OSError)
            with pytest.raises(OSError):
                await transport.write(b"x")
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_drain_input_drops_buffered_bytes_without_waiting_for_a_quiet_line():
    async def scenario():
        sent = asyncio.Event()

        async def handler(reader, writer):
            writer.write(b"stale")
            await writer.drain()
            sent.set()
            await reader.read(1)
            writer.close()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        clock = FakeClock()  # time never moves: a drain that waits on the clock would hang
        transport = TcpTransport(clock, "127.0.0.1", port)
        try:
            await transport.open()
            await sent.wait()
            await asyncio.sleep(0.05)  # the bytes are in the stream reader
            await asyncio.wait_for(transport.drain_input(), 1.0)
            await asyncio.wait_for(transport.drain_input(), 1.0)  # nothing left: still at once
            assert await transport.read_some(0.0) == b""
        finally:
            await transport.close(timeout=1.0)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


# ---- connections on demand, TLS, name resolution (plan 4b, task 3) ----------------------------

TLS_DIR = Path(__file__).parent.parent / "fixtures" / "tls"
CERT = TLS_DIR / "cert.pem"


def server_context(prefix: str = "") -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(TLS_DIR / f"{prefix}cert.pem", TLS_DIR / f"{prefix}key.pem")
    return context


def fingerprint_of(path: Path) -> bytes:
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(path.read_text())).digest()


@contextlib.asynccontextmanager
async def serving(handler, context=None):
    server = await asyncio.start_server(handler, "127.0.0.1", 0, ssl=context)
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        server.close()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(server.wait_closed(), 5.0)


class FixedResolver:
    """Answers every name with the given addresses (after an optional pause)."""

    def __init__(self, addresses, pause=0.0):
        self.addresses = tuple(addresses)
        self.pause = pause

    async def resolve(self, clock, host, port, timeout):
        if self.pause:
            await asyncio.sleep(self.pause)
        return self.addresses


class Counting:
    """Handler: counts connections, answers `ok` to three bytes, then optionally closes."""

    def __init__(self, close_after_answer=True):
        self.connections = 0
        self.close_after_answer = close_after_answer

    async def __call__(self, reader, writer):
        self.connections += 1
        try:
            while True:
                await reader.readexactly(3)
                writer.write(b"ok")
                await writer.drain()
                if self.close_after_answer:
                    break
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()


def test_on_demand_reconnects_on_the_next_write_after_peer_close():
    async def scenario():
        handler = Counting()
        async with serving(handler) as port:
            transport = TcpTransport(SystemClock(), "127.0.0.1", port, on_demand=True)
            assert transport.connect_seconds == 5.0
            try:
                await transport.open()
                await transport.write(b"abc")
                assert await transport.read(2, 1.0) == b"ok"
                with pytest.raises(PeerClosed):
                    await transport.read_some(1.0)
                await transport.write(b"abc")
                assert await transport.read(2, 1.0) == b"ok"
                assert handler.connections == 2
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


def test_peer_close_without_on_demand_stays_an_oserror():
    async def scenario():
        handler = Counting()
        async with serving(handler) as port:
            transport = TcpTransport(SystemClock(), "127.0.0.1", port)
            assert transport.connect_seconds == 0.0
            try:
                await transport.open()
                await transport.write(b"abc")
                assert await transport.read(2, 1.0) == b"ok"
                with pytest.raises(OSError):
                    await transport.read_some(1.0)
                with pytest.raises(OSError):
                    await transport.read(1, 1.0)
                assert handler.connections == 1
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


def test_on_demand_discard_input_closes_the_connection():
    async def scenario():
        handler = Counting(close_after_answer=False)
        async with serving(handler) as port:
            transport = TcpTransport(SystemClock(), "127.0.0.1", port, on_demand=True)
            try:
                await transport.open()
                await transport.write(b"abc")
                await transport.discard_input()
                await asyncio.sleep(0.1)
                await transport.write(b"abc")  # builds a new connection, no error
                assert await transport.read(2, 1.0) == b"ok"
                assert handler.connections == 2
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


def test_on_demand_drain_and_discard_without_connection_do_nothing():
    async def scenario():
        transport = TcpTransport(SystemClock(), "127.0.0.1", 1, on_demand=True)
        await transport.drain_input()
        await transport.discard_input()
        with pytest.raises(OSError):
            await transport.write(b"x")  # never opened: not a reconnect

    asyncio.run(scenario())


def test_on_demand_drain_input_drops_a_connection_with_stale_bytes():
    async def scenario():
        async def handler(reader, writer):
            writer.write(b"stale")
            await writer.drain()
            await reader.read()
            writer.close()

        async with serving(handler) as port:
            transport = TcpTransport(SystemClock(), "127.0.0.1", port, on_demand=True)
            try:
                await transport.open()
                await asyncio.sleep(0.1)
                await transport.drain_input()  # never raises
                assert transport._writer is None
                await transport.drain_input()
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


def test_session_survives_a_server_that_closes_an_idle_connection():
    async def scenario():
        requests = []

        async def handler(reader, writer):
            try:
                requests.append(await reader.readexactly(4))
                writer.write(b"pong")
                await writer.drain()
                await asyncio.sleep(0.05)  # idle, then the server closes the connection
            except (asyncio.IncompleteReadError, ConnectionError):
                pass
            finally:
                writer.close()

        failures = []
        limits = SessionLimits(
            response_timeout=1.0, frame_gap=0.0, max_requests=2, contiguous_max_requests=5
        )
        clock = SystemClock()
        async with serving(handler) as port:
            transport = TcpTransport(clock, "127.0.0.1", port, on_demand=True)
            session = Session(
                clock, transport, RequestQueue(clock), limits, on_io_error=failures.append
            )
            try:
                await transport.open()
                for _ in range(3):
                    async with session.transaction("1", Priority.SCHEDULED) as link:
                        await link.send(b"ping")
                        assert await link.receive(4) == b"pong"
                    await asyncio.sleep(0.2)
            finally:
                await transport.close(timeout=1.0)
        assert requests == [b"ping"] * 3
        assert failures == []

    asyncio.run(scenario())


def test_tls_with_ca_file_connects_and_checks_the_hostname():
    async def scenario():
        handler = Counting(close_after_answer=False)
        async with serving(handler, server_context()) as port:
            transport = TcpTransport(
                SystemClock(), "127.0.0.1", port, tls=True, tls_ca_file=str(CERT)
            )
            wrong = TcpTransport(
                SystemClock(),
                "wrong.example",
                port,
                tls=True,
                tls_ca_file=str(CERT),
                resolver=FixedResolver(["127.0.0.1"]),
            )
            try:
                await transport.open()
                await transport.write(b"abc")
                assert await transport.read(2, 2.0) == b"ok"
                with pytest.raises(OSError) as info:
                    await wrong.open()
                assert not isinstance(info.value, TlsFingerprintMismatch)
                assert "wrong.example" not in str(info.value)
            finally:
                await transport.close(timeout=1.0)
                await wrong.close(timeout=1.0)

    asyncio.run(scenario())


def test_tls_context_is_built_lazily_and_a_missing_ca_file_fails_only_open():
    async def scenario():
        transport = TcpTransport(SystemClock(), "127.0.0.1", 1, tls=True, tls_ca_file="fehlt.pem")
        for _ in range(2):
            with pytest.raises(OSError) as info:
                await transport.open()
            assert "fehlt" not in str(info.value)

    asyncio.run(scenario())


@pytest.mark.parametrize("operation", ["read", "read_some"])
@pytest.mark.parametrize("on_demand", [True, False])
def test_peer_reset_becomes_peer_closed_on_demand(operation, on_demand):
    async def scenario():
        async def handler(reader, writer):
            await reader.readexactly(1)
            sock = writer.get_extra_info("socket")
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            writer.close()  # a reset instead of an orderly close

        async with serving(handler) as port:
            transport = TcpTransport(SystemClock(), "127.0.0.1", port, on_demand=on_demand)
            try:
                await transport.open()
                await transport.write(b"x")
                await asyncio.sleep(0.2)
                calls = {
                    "read": lambda: transport.read(1, 1.0),
                    "read_some": lambda: transport.read_some(1.0),
                }
                with pytest.raises(PeerClosed if on_demand else OSError):
                    await calls[operation]()
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


@pytest.mark.parametrize("on_demand", [True, False])
def test_a_reset_while_writing_becomes_peer_closed_on_demand(on_demand):
    async def scenario():
        async with serving(Counting(close_after_answer=False)) as port:
            transport = TcpTransport(SystemClock(), "127.0.0.1", port, on_demand=on_demand)
            try:
                await transport.open()

                async def reset():
                    raise ConnectionResetError(errno.ECONNRESET, "secret os text")

                transport._writer.drain = reset
                with pytest.raises(PeerClosed if on_demand else OSError) as info:
                    await transport.write(b"abc")
                assert "secret" not in str(info.value)
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


def test_on_demand_write_after_the_peer_ended_the_connection_builds_a_new_one():
    async def scenario():
        handler = Counting()
        async with serving(handler) as port:
            transport = TcpTransport(SystemClock(), "127.0.0.1", port, on_demand=True)
            try:
                await transport.open()
                await transport.write(b"abc")
                assert await transport.read(2, 1.0) == b"ok"
                await asyncio.sleep(0.2)  # the server's close has arrived
                await transport.write(b"abc")  # no PeerClosed: the connection is rebuilt first
                assert await transport.read(2, 1.0) == b"ok"
                assert handler.connections == 2
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


@pytest.mark.parametrize("on_demand", [True, False])
def test_tls_close_without_notify_becomes_peer_closed_on_demand(on_demand):
    async def scenario():
        async def handler(reader, writer):
            await reader.readexactly(1)
            writer.transport.abort()  # no close_notify

        async with serving(handler, server_context()) as port:
            transport = TcpTransport(
                SystemClock(),
                "127.0.0.1",
                port,
                tls=True,
                tls_ca_file=str(CERT),
                on_demand=on_demand,
            )
            try:
                await transport.open()
                await transport.write(b"x")
                with pytest.raises(PeerClosed if on_demand else OSError):
                    await transport.read_some(2.0)
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


def test_close_during_a_read_is_an_oserror_and_does_not_reconnect():
    async def scenario():
        handler = Counting(close_after_answer=False)
        async with serving(handler) as port:
            transport = TcpTransport(SystemClock(), "127.0.0.1", port, on_demand=True)
            try:
                await transport.open()
                reading = asyncio.create_task(transport.read(1, 30.0))
                await asyncio.sleep(0.1)
                await transport.close(timeout=1.0)
                result = (await asyncio.gather(reading, return_exceptions=True))[0]
                assert isinstance(result, OSError) and result.errno == errno.ECONNABORTED
                with pytest.raises(OSError) as info:
                    await transport.write(b"abc")
                assert info.value.errno == errno.ENOTCONN
                await asyncio.sleep(0.1)
                assert handler.connections == 1
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


def test_tls_with_fingerprint_accepts_the_pinned_and_rejects_another_certificate():
    async def scenario():
        pinned = fingerprint_of(CERT)
        handler = Counting(close_after_answer=False)
        async with serving(handler, server_context()) as port:
            transport = TcpTransport(SystemClock(), "127.0.0.1", port, tls=True, fingerprint=pinned)
            try:
                await transport.open()
                await transport.write(b"abc")
                assert await transport.read(2, 2.0) == b"ok"
            finally:
                await transport.close(timeout=1.0)
        async with serving(handler, server_context("other-")) as port:
            transport = TcpTransport(SystemClock(), "127.0.0.1", port, tls=True, fingerprint=pinned)
            try:
                with pytest.raises(TlsFingerprintMismatch) as info:
                    await transport.open()
                assert str(info.value) == ""
                assert transport._writer is None
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


def test_tls_without_ca_rejects_a_self_signed_certificate():
    async def scenario():
        async with serving(Counting(), server_context()) as port:
            transport = TcpTransport(SystemClock(), "127.0.0.1", port, tls=True)
            try:
                with pytest.raises(OSError) as info:
                    await transport.open()
                assert type(info.value) is ssl.SSLCertVerificationError
                assert info.value.args == ()  # no text
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


def test_open_honours_cancellation_and_leaves_no_socket():
    async def scenario():
        closed = asyncio.Event()

        async def handler(reader, writer):
            await reader.read()  # a plain server never answers the TLS handshake
            closed.set()
            writer.close()

        async with serving(handler) as port:
            transport = TcpTransport(
                SystemClock(), "127.0.0.1", port, tls=True, tls_ca_file=str(CERT)
            )
            opening = asyncio.create_task(transport.open())
            await asyncio.sleep(0.3)
            assert not opening.done()
            opening.cancel()
            with pytest.raises(asyncio.CancelledError):
                await opening
            assert transport._writer is None and transport._reader is None
            await asyncio.wait_for(closed.wait(), 2.0)
            await transport.close(timeout=1.0)

    asyncio.run(scenario())


def test_open_tries_the_next_address_within_one_overall_deadline(monkeypatch):
    attempts = []
    real_open_connection = asyncio.open_connection

    async def recording(address, *args, **kwargs):
        try:
            return await real_open_connection(address, *args, **kwargs)
        except OSError:
            attempts.append((address, "failed"))
            raise
        finally:
            if (address, "failed") not in attempts:
                attempts.append((address, "ok"))

    monkeypatch.setattr(asyncio, "open_connection", recording)

    async def scenario():
        handler = Counting(close_after_answer=False)
        async with serving(handler) as port:
            resolver = FixedResolver(["::1", "127.0.0.1"])
            transport = TcpTransport(SystemClock(), "name.example", port, resolver=resolver)
            try:
                await transport.open()
                await transport.write(b"abc")
                assert await transport.read(2, 1.0) == b"ok"
                assert attempts == [("::1", "failed"), ("127.0.0.1", "ok")]
            finally:
                await transport.close(timeout=1.0)

        closed = asyncio.Event()

        async def stalled(reader, writer):
            await reader.read()
            closed.set()
            writer.close()

        async with serving(stalled) as port:  # accepts, never finishes the TLS handshake
            transport = TcpTransport(
                SystemClock(),
                "name.example",
                port,
                connect_timeout=0.5,
                resolver=FixedResolver(["127.0.0.1"], pause=0.25),
                tls=True,
                tls_ca_file=str(CERT),
            )
            begin = time.monotonic()
            try:
                with pytest.raises(TimeoutError):
                    await transport.open()
                assert time.monotonic() - begin < 0.7  # resolution counts against the deadline
                await asyncio.wait_for(closed.wait(), 2.0)
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


def test_a_name_without_a_resolver_fails_to_resolve():
    async def scenario():
        transport = TcpTransport(SystemClock(), "name.example", 1)
        with pytest.raises(ResolveFailed):
            await transport.open()

    asyncio.run(scenario())


def test_silent_peer_gives_a_read_timeout_and_the_transport_stays_usable():
    async def scenario():
        async def handler(reader, writer):
            await reader.readexactly(4)
            await reader.read()  # never answers
            writer.close()

        failures = []
        limits = SessionLimits(
            response_timeout=0.2, frame_gap=0.0, max_requests=2, contiguous_max_requests=5
        )
        clock = SystemClock()
        async with serving(handler) as port:
            transport = TcpTransport(clock, "127.0.0.1", port)
            session = Session(
                clock, transport, RequestQueue(clock), limits, on_io_error=failures.append
            )
            try:
                await transport.open()
                with pytest.raises(TimeoutError):
                    await transport.read(1, 0.1)
                assert await transport.read_some(0.1) == b""
                with pytest.raises(CommunicationError) as raised:
                    async with session.transaction("1", Priority.SCHEDULED) as link:
                        await link.send(b"ping")
                        await link.receive(4)
                assert raised.value.code == "response_timeout"
                assert failures == []  # the resource stays open
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


def test_discard_input_stops_after_the_round_limit_for_a_chatty_peer():
    async def scenario():
        async def handler(reader, writer):
            try:
                while True:
                    writer.write(b"x" * 64)
                    await writer.drain()
                    await asyncio.sleep(0)
            except ConnectionError:
                pass
            finally:
                writer.close()

        async with serving(handler) as port:
            transport = TcpTransport(SystemClock(), "127.0.0.1", port)
            calls = 0
            original = transport.read_some

            async def counting(timeout):
                nonlocal calls
                calls += 1
                return await original(timeout)

            transport.read_some = counting
            try:
                await transport.open()
                await asyncio.wait_for(transport.discard_input(), 10.0)
                assert calls == tcp_module._DISCARD_ROUNDS
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())


class FailingResolver:
    async def resolve(self, clock, host, port, timeout):
        raise AssertionError("no lookup for a host with a zone id")


@pytest.mark.parametrize("resolver", [None, FailingResolver()])
def test_a_host_with_a_zone_id_is_rejected_before_any_lookup(resolver):
    async def scenario():
        transport = TcpTransport(SystemClock(), "fe80::1%eth0", 80, resolver=resolver)
        with pytest.raises(ResolveFailed) as info:
            await transport.open()
        assert str(info.value) == ""
        assert transport._writer is None

    asyncio.run(scenario())


def test_close_during_a_write_triggered_reconnect_leaves_no_connection():
    async def scenario():
        handler = Counting()
        async with serving(handler) as port:
            transport = TcpTransport(
                SystemClock(),
                "name.example",
                port,
                on_demand=True,
                resolver=FixedResolver(["127.0.0.1"], pause=0.3),
            )
            try:
                await transport.open()
                await transport.write(b"abc")
                assert await transport.read(2, 1.0) == b"ok"
                with pytest.raises(PeerClosed):
                    await transport.read_some(1.0)
                writing = asyncio.create_task(transport.write(b"abc"))
                await asyncio.sleep(0.1)  # it sits in the resolver pause
                await transport.close(timeout=1.0)
                result = (await asyncio.gather(writing, return_exceptions=True))[0]
                assert isinstance(result, OSError) and result.errno == errno.ECONNABORTED
                await asyncio.sleep(0.4)  # the pending connect ends; its socket is dropped
                assert transport._writer is None and transport._reader is None
                seen = handler.connections  # 2 at most: the aborted connect
                with pytest.raises(OSError) as info:
                    await transport.write(b"abc")
                assert info.value.errno == errno.ENOTCONN
                await asyncio.sleep(0.1)
                assert handler.connections == seen <= 2
            finally:
                await transport.close(timeout=1.0)

    asyncio.run(scenario())
