"""The limits for connections before there is a request: how many, and how long one may take to
send its request. Over real sockets, as the attack is one on sockets."""

import asyncio
import socket

import pytest
from net import raw_get, wait_until

from confluxius.web import connections, tls
from confluxius.web.connections import CountingSocket, Seats
from confluxius.web.server import WebServer

TIMEOUT = 5
HEAD = b"GET / HTTP/1.1\r\nHost: x\r\n"


async def _app(scope, receive, send):
    """Reads the body to its end, then answers its length; `/early` answers without reading."""
    size, more = 0, scope["path"] != "/early"
    while more:
        message = await receive()
        if message["type"] == "http.disconnect":
            return
        size += len(message.get("body", b""))
        more = message.get("more_body", False)
    if scope["path"] == "/slow":
        await asyncio.sleep(0.8)
    body = str(size).encode()
    headers = [(b"content-length", str(len(body)).encode())]
    await send({"type": "http.response.start", "status": 200, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def serve(scenario, *, seats=None, pair=None):
    async def run():
        server = WebServer(_app, host="127.0.0.1", port=0, tls=pair)
        if seats is not None:
            server.seats = seats
        task = asyncio.create_task(server.run())
        try:
            await wait_until(lambda: server.started or task.done())
            await scenario(server)
        finally:
            server.request_exit()
            await asyncio.wait_for(task, TIMEOUT)

    asyncio.run(run())


async def connect(server, data=b""):
    reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
    writer.write(data)
    await writer.drain()
    return reader, writer


async def closed(reader) -> bytes:
    """What still came until the server closed the connection."""
    try:
        return await asyncio.wait_for(reader.read(), TIMEOUT)
    except ConnectionResetError:
        return b""


async def drip(writer, times, gap):
    for _ in range(times):
        writer.write(b"x")
        await asyncio.sleep(gap)


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(connections, "HEAD_SECONDS", 0.4)
    monkeypatch.setattr(connections, "BODY_SECONDS", 0.4)


@pytest.mark.parametrize("sent", [b"", HEAD])
def test_a_request_head_that_never_ends_is_closed(quick, sent):
    async def scenario(server):
        reader, writer = await connect(server, sent)
        assert await closed(reader) == b""
        writer.close()
        await wait_until(lambda: len(server.seats) == 0)

    serve(scenario)


def test_single_bytes_do_not_prolong_a_head(quick):
    async def scenario(server):
        reader, writer = await connect(server, HEAD + b"X: ")
        dripping = asyncio.create_task(drip(writer, 60, 0.05))
        started = asyncio.get_running_loop().time()
        await closed(reader)
        assert asyncio.get_running_loop().time() - started < 2
        dripping.cancel()
        writer.close()

    serve(scenario)


@pytest.mark.parametrize("path", [b"/", b"/early"])
def test_a_body_that_stays_away_is_closed(quick, path):
    async def scenario(server):
        head = b"POST " + path + b" HTTP/1.1\r\nHost: x\r\nContent-Length: 100\r\n\r\nabc"
        reader, writer = await connect(server, head)
        await closed(reader)
        writer.close()
        await wait_until(lambda: len(server.seats) == 0)

    serve(scenario)


def test_a_slow_body_that_goes_on_is_taken(quick):
    async def scenario(server):
        head = b"POST / HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Length: 10\r\n\r\n"
        reader, writer = await connect(server, head)
        await drip(writer, 10, 0.1)  # longer than the limit in all
        assert (await closed(reader)).endswith(b"10")
        writer.close()

    serve(scenario)


def test_an_answer_may_take_longer_than_the_limits(quick):
    async def scenario(server):
        assert await raw_get(server.port, "/slow") == (200, "0")

    serve(scenario)


def test_a_kept_connection_gets_the_time_for_each_request(quick):
    async def scenario(server):
        reader, writer = await connect(server)
        for _ in range(4):
            writer.write(HEAD + b"\r\n")
            assert await asyncio.wait_for(reader.readuntil(b"\r\n\r\n0"), TIMEOUT)
            await asyncio.sleep(0.2)
        writer.write(HEAD)  # and the next head is limited again
        assert await closed(reader) == b""
        writer.close()

    serve(scenario)


def test_one_more_connection_than_allowed_is_closed_and_a_seat_comes_back(caplog):
    async def scenario(server):
        held = [await connect(server, HEAD) for _ in range(3)]
        await wait_until(lambda: len(server.seats) == 3)
        for _ in range(4):
            reader, writer = await connect(server)
            assert await closed(reader) == b""
            writer.close()
        held.pop()[1].close()
        await wait_until(lambda: len(server.seats) == 2)
        assert (await raw_get(server.port, "/"))[0] == 200
        for _, writer in held:
            writer.close()
        await wait_until(lambda: len(server.seats) == 0)

    with caplog.at_level("WARNING"):
        serve(scenario, seats=Seats(total=10, per_client=3))
    assert caplog.text.count("web_too_many_connections") == 1


def test_a_connection_in_the_tls_handshake_counts(tmp_path):
    from datetime import UTC, datetime

    made = tls.ensure_certificate(tmp_path / "tls", ["127.0.0.1"], datetime.now(UTC))

    async def scenario(server):
        _, silent = await connect(server)  # never says hello
        await wait_until(lambda: len(server.seats) == 1)
        reader, writer = await connect(server)
        assert await closed(reader) == b""
        writer.close()
        silent.close()
        await wait_until(lambda: len(server.seats) == 0)

    serve(scenario, seats=Seats(total=1), pair=(made.cert, made.key))


def test_the_limit_of_all_holds_across_clients():
    seats = Seats(total=3, per_client=2)
    assert [seats.take(key) for key in ("a", "a", "a", "b", "c")] == [
        True,
        True,
        False,
        True,
        False,
    ]
    seats.leave("a")
    assert seats.take("c")
    assert len(seats) == 3


def test_a_connection_dropped_without_a_close_gives_its_seat_back():
    seats = Seats()
    with socket.create_server(("127.0.0.1", 0)) as bound:
        listening = CountingSocket.of(bound, seats)
        with listening, socket.create_connection(bound.getsockname()):
            listening.settimeout(TIMEOUT)
            accepted, _ = listening.accept()
            assert len(seats) == 1
            with pytest.warns(ResourceWarning):
                del accepted
            assert len(seats) == 0
