"""Whether a broker connection is up, asked of the resource manager, against the test broker."""

import asyncio

from net import wait_until

from confluxius.core.bus import EventBus
from confluxius.core.clock import SystemClock
from confluxius.core.resources import ResourceKind, ResourceManager, ResourceSpec
from confluxius.core.session import SessionLimits
from confluxius.integrations.mqtt.protocol import MqttProtocol
from confluxius.plugin_api import BrokerSettings, Credentials, Secret
from confluxius.simulator.mqtt import MqttBroker
from confluxius.transports.tcp import TcpTransport

LIMITS = SessionLimits(
    response_timeout=2.0, frame_gap=0.0, max_requests=8, contiguous_max_requests=64
)


def manager_at(clock, port, password):
    settings = BrokerSettings("test-client", 30, Credentials("u", Secret(password)))
    manager = ResourceManager(clock, EventBus())
    manager.register(
        ResourceSpec(id="b", kind=ResourceKind.MQTT, adapter="mqtt", limits=LIMITS),
        TcpTransport(clock, "127.0.0.1", port),
        broker=lambda: MqttProtocol(settings),
    )
    return manager


def with_broker(password, body):
    async def scenario():
        broker = MqttBroker(username="u", password="richtig")
        port = await broker.start("127.0.0.1", 0)
        clock = SystemClock()
        manager = manager_at(clock, port, password)
        runner = None
        try:
            assert manager.broker_connected("b") is False  # nothing is open yet
            await manager.open_all()
            runner = asyncio.create_task(manager.run())
            await body(manager, broker)
        finally:
            if runner is not None:
                runner.cancel()
                await asyncio.gather(runner, return_exceptions=True)
            await manager.close(clock.monotonic() + 2.0)
            await broker.close()

    asyncio.run(scenario())


def test_connected_follows_the_broker():
    async def body(manager, broker):
        await wait_until(lambda: manager.broker_connected("b") is True)
        broker.drop_connections()
        await wait_until(lambda: manager.broker_connected("b") is False)

    with_broker("richtig", body)


def test_a_wrong_password_never_counts_as_connected():
    async def body(manager, broker):
        await wait_until(lambda: broker.stats["connects"] >= 1)
        for _ in range(20):
            assert manager.broker_connected("b") is False
            await asyncio.sleep(0.01)

    with_broker("falsch", body)


def test_a_closed_manager_is_not_connected():
    async def body(manager, _broker):
        await wait_until(lambda: manager.broker_connected("b") is True)
        await manager.close(SystemClock().monotonic() + 2.0)
        assert manager.broker_connected("b") in (False, None)

    with_broker("richtig", body)


def test_an_unknown_resource_has_no_broker_connection():
    assert ResourceManager(SystemClock(), EventBus()).broker_connected("nobody") is None
