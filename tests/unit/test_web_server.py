import asyncio
import json
import signal
import socket
from decimal import Decimal

import pytest
from net import raw_get, wait_until
from web_fakes import T0, FakeProvider

from confluxius.core.events import StateChanged
from confluxius.core.state import State
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.plugin_api.vocabulary import Quality
from confluxius.web import tls
from confluxius.web.api import create_app
from confluxius.web.server import WebServer, WebStartFailed

TIMEOUT = 5


def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


async def stop(server, task):
    server.request_exit()
    try:
        await asyncio.wait_for(task, TIMEOUT)
    except (WebStartFailed, asyncio.CancelledError):
        pass


async def start(provider):
    server = WebServer(create_app(provider, translator()), host="127.0.0.1", port=0)
    task = asyncio.create_task(server.run())
    try:
        await wait_until(lambda: server.started or task.done())
    except BaseException:
        await stop(server, task)
        raise
    return server, task


def test_server_answers_and_leaves_signal_handlers_alone():
    outer = signal.getsignal(signal.SIGINT)

    async def scenario():
        before = signal.getsignal(signal.SIGINT)  # asyncio.run installs its own handler
        server, task = await start(FakeProvider())
        try:
            assert signal.getsignal(signal.SIGINT) is before
            assert server.port is not None and server.port > 0
            status, body = await raw_get(server.port, "/api/v1/health")
            assert status == 200
            assert json.loads(body)["status"] == "ok"
        finally:
            await stop(server, task)
        assert task.done() and task.exception() is None
        assert signal.getsignal(signal.SIGINT) is before

    asyncio.run(scenario())
    assert signal.getsignal(signal.SIGINT) is outer


def test_port_in_use_raises_web_start_failed(caplog):
    with socket.socket() as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        port = blocker.getsockname()[1]

        async def scenario():
            server = WebServer(
                create_app(FakeProvider(), translator()), host="127.0.0.1", port=port
            )
            with pytest.raises(WebStartFailed):
                await asyncio.wait_for(server.run(), TIMEOUT)
            assert not server.started

        with caplog.at_level("ERROR"):
            asyncio.run(scenario())
    assert f"web server cannot listen on 127.0.0.1:{port}" in caplog.text


def test_stream_end_to_end_and_subscription_released_on_disconnect():
    provider = FakeProvider()

    async def read_until(reader, marker):
        data = b""
        while marker not in data:
            chunk = await asyncio.wait_for(reader.read(4096), TIMEOUT)
            assert chunk, data
            data += chunk
        return data

    async def scenario():
        server, task = await start(provider)
        try:
            before = len(provider.bus._subscriptions)
            reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
            try:
                writer.write(
                    f"GET /api/v1/events HTTP/1.1\r\nHost: 127.0.0.1:{server.port}\r\n\r\n".encode()
                )
                await writer.drain()
                first = await read_until(reader, b"event: snapshot")
                assert b"200" in first.split(b"\r\n", 1)[0]
                assert len(provider.bus._subscriptions) == before + 1
                provider.bus.publish(
                    StateChanged(
                        state=State(
                            entity_uid="a",
                            value=Decimal(2),
                            measured_at=T0,
                            received_at=T0,
                            quality=Quality.VALID,
                        )
                    )
                )
                await read_until(reader, b"event: state")
            finally:
                writer.close()
            await wait_until(lambda: len(provider.bus._subscriptions) == before, 2)
        finally:
            await stop(server, task)

    asyncio.run(scenario())


def test_server_speaks_https_when_it_has_a_certificate(tmp_path):
    from datetime import UTC, datetime

    made = tls.ensure_certificate(tmp_path / "tls", ["localhost", "127.0.0.1"], datetime.now(UTC))

    async def scenario():
        server = WebServer(
            create_app(FakeProvider(), translator()),
            host="127.0.0.1",
            port=0,
            tls=(made.cert, made.key),
        )
        task = asyncio.create_task(server.run())
        try:
            await wait_until(lambda: server.started or task.done())
            status, body = await raw_get(server.port, "/api/v1/health", cafile=made.cert)
            assert status == 200 and json.loads(body)["status"] == "ok"
            with pytest.raises(Exception):  # noqa: B017 - the client may fail in many ways
                await raw_get(server.port, "/api/v1/health")  # plain HTTP is not understood
        finally:
            await stop(server, task)

    asyncio.run(scenario())
