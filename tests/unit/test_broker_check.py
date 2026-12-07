"""One login at a broker, as the connection test of an export target does it."""

import asyncio

import pytest
from net import free_port

from confluxius.core.broker_check import check_broker, generate_client_id
from confluxius.core.clock import SystemClock
from confluxius.integrations.mqtt.protocol import MqttProtocol
from confluxius.plugin_api import BrokerSettings, Credentials, Secret
from confluxius.simulator.mqtt import MqttBroker
from confluxius.transports.tcp import TcpTransport


def protocol_for(user=None, password=""):
    credentials = None if user is None else Credentials(user, Secret(password))
    return MqttProtocol(BrokerSettings(generate_client_id(), 30, credentials))


async def check(port, user=None, password="", *, timeout=2.0, protocol=None):
    clock = SystemClock()
    return await check_broker(
        TcpTransport(clock, "127.0.0.1", port),
        protocol or protocol_for(user, password),
        clock,
        timeout,
        had_credentials=user is not None,
    )


def at_broker(*login, **options):
    """Run one check against a test broker; the result and the broker."""

    async def scenario():
        broker = MqttBroker(**options)
        port = await broker.start("127.0.0.1", 0)
        try:
            result = await check(port, *login)
            await asyncio.sleep(0.05)  # let the broker read what was sent last
            return result, broker, len(broker._clients)
        finally:
            await broker.close()

    return asyncio.run(scenario())


def at_server(handle, **options):
    async def scenario():
        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        try:
            return await check(server.sockets[0].getsockname()[1], **options)
        finally:
            server.close()
            await server.wait_closed()

    return asyncio.run(scenario())


def test_an_accepted_login_is_none():
    result, broker, _clients = at_broker("u", "p", username="u", password="p")
    assert result is None
    assert broker.stats["connects"] == 1
    assert broker.stats["publishes_in"] == 0 and broker.retained == {}


def test_a_wrong_password_is_auth_failed():
    result, _broker, _clients = at_broker("u", "wrong", username="u", password="p")
    assert result == "auth_failed"


def test_a_missing_login_is_auth_required():
    result, _broker, _clients = at_broker(username="u", password="p")
    assert result == "auth_required"


def test_another_return_code_is_refused():
    result, _broker, _clients = at_broker(refuse=3)
    assert result == "refused"


def test_the_connection_is_closed_afterwards():
    _result, _broker, clients = at_broker()
    assert clients == 0


def test_nobody_listening_is_unreachable():
    assert asyncio.run(check(free_port())) == "unreachable"


async def only_reads(reader, writer):
    await reader.read()
    writer.close()


def test_a_server_that_says_nothing_is_not_a_broker():
    assert at_server(only_reads, timeout=0.3) == "not_a_broker"


def test_a_server_that_hangs_up_is_not_a_broker():
    async def hang_up(reader, writer):
        await reader.read(10)
        writer.close()

    assert at_server(hang_up) == "not_a_broker"


def test_something_that_is_not_mqtt_is_not_a_broker():
    async def web(reader, writer):
        await reader.read(10)
        writer.write(b"HTTP/1.1 400\r\n\r\n")
        await writer.drain()
        await reader.read()
        writer.close()

    assert at_server(web) == "not_a_broker"


@pytest.mark.parametrize("where", ["connect", "receive"])
def test_failing_plugin_code_is_not_a_broker_and_only_its_type_is_logged(where, caplog):
    protocol = protocol_for()

    def fail(*_args):
        raise KeyError("a secret text")

    setattr(protocol, where, fail)

    async def scenario():
        broker = MqttBroker()
        port = await broker.start("127.0.0.1", 0)
        try:
            return await check(port, protocol=protocol)
        finally:
            await broker.close()

    assert asyncio.run(scenario()) == "not_a_broker"
    assert "KeyError" in caplog.text and "secret text" not in caplog.text
