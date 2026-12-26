# tests/sim/test_mqtt_simulator.py: ResourceManager + create_transports + MqttAdapter against
# MqttBroker on 127.0.0.1:0, with the system clock
import ast
import asyncio
import contextlib
import hashlib
import json
import logging
import os
import queue
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from confluxius.config.validation import RESOURCE_SCHEMA
from confluxius.core.bus import EventBus
from confluxius.core.clock import SystemClock
from confluxius.core.events import ResourceStateChanged
from confluxius.core.health import BackoffPolicy, DeviceHealth
from confluxius.core.messages import BrokerSession
from confluxius.core.resources import ResourceManager
from confluxius.integrations.mqtt.plugin import MqttAdapter
from confluxius.integrations.mqtt.protocol import MqttProtocol
from confluxius.platform_connections import broker_factory
from confluxius.plugin_api import BrokerSettings, CommunicationError, Message
from confluxius.plugin_api.schema import validate
from confluxius.simulator.__main__ import main
from confluxius.simulator.mqtt import MqttBroker
from confluxius.transports import create_transports, resource_spec
from confluxius.transports.resolver import Resolver
from confluxius.transports.tcp import TcpTransport

TLS_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "tls"
SOURCE = Path(__file__).resolve().parents[2] / "src"


class Bench:
    def __init__(self, manager, events, brokers, port):
        self.manager = manager
        self.events = events
        self.brokers = brokers  # every broker of this bench, closed on every path
        self.port = port

    @property
    def broker(self):
        return self.brokers[-1]

    @property
    def session(self):
        return self.manager.broker("dev")

    def info(self):
        return self.manager.info()[0]

    async def wait_for(self, status, seconds=10.0):
        deadline = time.monotonic() + seconds
        while self.info().status != status and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert self.info().status == status

    async def until(self, condition, seconds=10.0):
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert condition()

    async def take(self, subscription, count, seconds=10.0):
        """The next `count` messages of a subscription."""
        async with asyncio.timeout(seconds):
            return [await anext(subscription) for _ in range(count)]


def drained(b):
    return [event.state for event in b.events.drain()]


@contextlib.asynccontextmanager
async def bench(*, broker=None, entry=None, tls_context=None, run=True, open_all=True):
    broker = MqttBroker(**(broker or {}))
    brokers = [broker]
    clock = SystemClock()
    resolver = Resolver()
    manager = None
    runner = None
    try:
        port = await broker.start("127.0.0.1", 0, ssl=tls_context)
        bus = EventBus()
        events = bus.subscribe(ResourceStateChanged, name="test", maxsize=1000)
        manager = ResourceManager(clock, bus)
        raw = {
            "id": "dev",
            "kind": "mqtt",
            "host": "127.0.0.1",
            "port": port,
            "adapter": "mqtt",
            "response_timeout_seconds": 2.0,
            "reopen_initial_seconds": 0.1,
            **(entry or {}),
        }
        validated, _ = validate(RESOURCE_SCHEMA, raw)
        spec = resource_spec(validated)
        manager.register(
            spec,
            create_transports(validated, clock, resolver),
            broker=broker_factory(MqttAdapter(), "mqtt", spec),
        )
        current = Bench(manager, events, brokers, port)
        if open_all:
            await manager.open_all()
        if run:
            runner = asyncio.create_task(manager.run())
        yield current
    finally:
        if runner is not None:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)
        if manager is not None:
            await manager.close(clock.monotonic() + 2.0)
        resolver.close()
        for item in brokers:
            await item.close()
    # our own client must never send a packet the broker finds malformed
    assert [item.stats["malformed"] for item in brokers] == [0] * len(brokers)


def test_subscribe_receives_ticks_and_own_publishes():
    async def scenario():
        async with bench(broker={"tick": [("load/tick", 0.05)]}) as b:
            await b.wait_for("open")
            async with b.session.subscribe("load/#") as sub:
                await b.until(lambda: b.broker.stats["subscribes"] == 1)  # sent in the background
                await b.session.publish(Message("load/out", b"1", 1))
                topics = set()
                async with asyncio.timeout(10):
                    while "load/out" not in topics:
                        topics.add((await anext(sub)).topic)
                assert "load/out" in topics
                assert b.broker.stats["publishes_in"] == 1

    asyncio.run(scenario())


def test_broker_restart_keeps_subscribers():
    async def scenario():
        async with bench(broker={"tick": [("load/tick", 0.05)]}) as b:
            await b.wait_for("open")
            async with b.session.subscribe("load/tick") as sub:
                await b.take(sub, 1)
                b.broker.stop_ticks()  # nothing new can reach the subscriber from now on
                states = []
                b.broker.drop_connections()
                await b.until(lambda: "failed" in (states.extend(drained(b)) or states))
                await b.wait_for("open")
                await b.until(lambda: b.broker.stats["subscribes"] == 2)  # one per connection
                # a message published after the resubscribe; ticks queued before the drop
                # are skipped on the way to it
                await b.session.publish(Message("load/tick", b"marker", 1))
                async with asyncio.timeout(10):
                    while (await anext(sub)).payload != b"marker":
                        pass
                assert b.broker.stats["connects"] == 2

    asyncio.run(scenario())


def test_silent_broker_is_detected_by_keepalive():
    async def scenario():
        broker = MqttBroker(silent=True)
        clock = SystemClock()
        resolver = Resolver()
        port = await broker.start("127.0.0.1", 0)
        transport = TcpTransport(clock, "127.0.0.1", port, resolver=resolver)
        failures = []
        health = DeviceHealth(clock, EventBus(), "dev", BackoffPolicy())
        session = BrokerSession(
            clock,
            transport,
            lambda: MqttProtocol(BrokerSettings("test-client", 1, None)),
            health,
            0.5,
            1,
            on_io_error=failures.append,
        )
        runner = None
        try:
            await transport.open()
            await session.start()
            started = time.monotonic()
            runner = asyncio.create_task(session.run())
            async with asyncio.timeout(5):
                await runner
            assert failures == ["response_timeout"]
            assert time.monotonic() - started <= 3.0
        finally:
            session.close()
            if runner is not None:
                runner.cancel()
                await asyncio.gather(runner, return_exceptions=True)
            await transport.close(1.0)
            resolver.close()
            await broker.close()
        assert broker.stats["malformed"] == 0

    asyncio.run(scenario())


def test_wrong_password_is_logged_without_secrets(caplog):
    caplog.set_level(logging.DEBUG)
    secrets_ = {
        "username": "user-unique-123",
        "password": "pw-unique-456",
        "client_id": "client-unique-789",
    }

    async def scenario():
        wrong = {**secrets_, "password": "wrong-unique-000"}
        broker = {"username": secrets_["username"], "password": secrets_["password"]}
        async with bench(broker=broker, entry=wrong, run=False) as b:
            assert b.info().status != "open"
            async with b.session.subscribe("topic/unique-abc"):
                await asyncio.sleep(0.05)

    asyncio.run(scenario())
    text = caplog.text
    assert "refused by broker: 4" in text  # the scenario did log; now look for leaks
    for forbidden in (
        *secrets_.values(),
        "wrong-unique-000",
        "127.0.0.1",
        "topic/unique-abc",
    ):
        assert forbidden not in text


def test_right_password_connects():
    async def scenario():
        login = {"username": "user", "password": "pw"}
        async with bench(broker=login, entry=login) as b:
            await b.wait_for("open")
            assert b.broker.stats["connects"] == 1

    asyncio.run(scenario())


def test_refused_filter_reaches_the_subscriber():
    async def scenario():
        async with bench() as b:
            await b.wait_for("open")
            for refused in ("refuse/x", "refuse/#"):
                async with b.session.subscribe(refused) as sub:
                    with pytest.raises(CommunicationError) as raised:
                        async with asyncio.timeout(10):
                            await anext(sub)
                    assert raised.value.code == "subscription_refused"

    asyncio.run(scenario())


def test_overlapping_filters_get_one_copy_each():
    async def scenario():
        async with bench(broker={"tick": [("load/tick", 0.05)]}) as b:
            await b.wait_for("open")
            async with (
                b.session.subscribe("load/tick") as narrow,
                b.session.subscribe("load/#") as wide,
            ):
                await b.until(lambda: b.broker.filters() == {"load/tick", "load/#"})
                first = await b.take(narrow, 10)
                second = await b.take(wide, 10)
                b.broker.stop_ticks()
                await asyncio.sleep(0.2)  # what is still on the way arrives
                sent = b.broker.stats["publishes_out"]  # one client: one copy per tick
                for sub, got in ((narrow, first), (wide, second)):
                    with contextlib.suppress(TimeoutError):
                        async with asyncio.timeout(0.1):
                            while True:
                                got.append(await anext(sub))
                # a double delivery would show as a repeated number
                for got in (first, second):
                    numbers = [int(m.payload) for m in got]
                    assert len(numbers) >= 10 and numbers[-1] == sent
                    assert numbers == list(range(numbers[0], numbers[0] + len(numbers)))
                assert b.info().messages == sent

    asyncio.run(scenario())


def test_retained_flood_on_hash_does_not_block_the_loop():
    async def scenario():
        async with bench() as b:
            await b.wait_for("open")
            for number in range(1000):
                b.broker.retained[f"x/{number}"] = (b"v", 0)
            async with (
                b.session.subscribe("#"),  # never read
                b.session.subscribe("x/1") as other,
            ):
                (message,) = await b.take(other, 1)
                assert message.topic == "x/1" and message.retain
                await b.until(lambda: b.info().messages >= 1000)
                assert b.info().dropped >= 744

    asyncio.run(scenario())


def test_retained_message_is_delivered_on_subscribe():
    async def scenario():
        async with bench() as b:
            await b.wait_for("open")
            await b.session.publish(Message("state/last", b"on", 1, True))
            async with b.session.subscribe("state/+") as sub:
                (message,) = await b.take(sub, 1)
                assert (message.topic, message.payload, message.retain) == (
                    "state/last",
                    b"on",
                    True,
                )

    asyncio.run(scenario())


def test_fifty_concurrent_qos1_publishes_are_all_acknowledged():
    async def scenario():
        async with bench() as b:
            await b.wait_for("open")
            async with asyncio.timeout(10):
                await asyncio.gather(
                    *(b.session.publish(Message(f"out/{n}", b"x", 1)) for n in range(50))
                )
            assert b.broker.stats["publishes_in"] == 50

    asyncio.run(scenario())


def test_tls_with_fingerprint():
    async def scenario():
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(TLS_DIR / "cert.pem", TLS_DIR / "key.pem")
        der = ssl.PEM_cert_to_DER_cert((TLS_DIR / "cert.pem").read_text())
        entry = {"tls": True, "tls_fingerprint": hashlib.sha256(der).hexdigest()}
        async with bench(entry=entry, tls_context=context) as b:
            await b.wait_for("open")
            await b.session.publish(Message("out/1", b"x", 1))
            assert b.broker.stats["connects"] == 1

    asyncio.run(scenario())


def test_command_line_prints_its_endpoint():
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "confluxius.simulator",
            "mqtt",
            "--port",
            "0",
            "--tick",
            "load/tick:0.5",
        ],
        stdout=subprocess.PIPE,
        text=True,
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join(
                filter(None, [str(SOURCE), os.environ.get("PYTHONPATH")])
            ),
        },
    )
    lines = queue.Queue()
    threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    try:
        line = json.loads(lines.get(timeout=20))
        assert line["host"] == "127.0.0.1" and line["port"] > 0 and line["tls"] is False
    finally:
        process.kill()
        process.communicate(timeout=10)


def test_simulator_codec_is_independent():
    tree = ast.parse((SOURCE / "confluxius" / "simulator" / "mqtt.py").read_text(encoding="utf-8"))
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    assert imported  # the walk found something
    assert not [name for name in imported if name.startswith("confluxius.integrations")]


def test_broker_counts_malformed_packets_and_closes_idle_connections():
    async def scenario():
        broker = MqttBroker()
        port = await broker.start("127.0.0.1", 0)
        try:
            _idle_reader, idle_writer = await asyncio.open_connection("127.0.0.1", port)
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"\x82\x00")  # SUBSCRIBE before CONNECT
            await writer.drain()
            assert await asyncio.wait_for(reader.read(), 5) == b""  # closed by the broker
            writer.close()
            assert broker.stats["malformed"] == 1
        finally:
            await asyncio.wait_for(broker.close(), 5)  # the idle connection must not block
            idle_writer.close()

    asyncio.run(scenario())


def test_tick_without_colon_is_rejected():
    with pytest.raises(SystemExit) as raised:
        main(["mqtt", "--tick", "nocolon"])
    assert raised.value.code == 2


async def _raw_client(port, settings, topic_filter=None):
    """A bare client on MqttProtocol: CONNECT (and SUBSCRIBE), answers read off the socket."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    proto = MqttProtocol(settings)
    writer.write(proto.connect())
    await writer.drain()
    await asyncio.wait_for(reader.readexactly(4), 5)  # CONNACK
    if topic_filter is not None:
        _token, packet = proto.subscribe([topic_filter])
        writer.write(packet)
        await writer.drain()
        await asyncio.wait_for(reader.readexactly(5), 5)  # SUBACK with one code
    return reader, writer, proto


WILL = Message("confluxius/status", b"offline", qos=1, retain=True)


def test_will_is_published_on_abnormal_end():
    async def scenario():
        broker = MqttBroker()
        port = await broker.start("127.0.0.1", 0)
        try:
            _r, a_writer, _p = await _raw_client(port, BrokerSettings("a", 60, None, will=WILL))
            b_reader, b_writer, b_proto = await _raw_client(
                port, BrokerSettings("b", 60, None), "confluxius/status"
            )
            a_writer.close()  # no DISCONNECT: the broker publishes the will
            data = await asyncio.wait_for(b_reader.read(64), 5)
            [event] = b_proto.receive(data)
            assert event.message.topic == "confluxius/status"
            assert event.message.payload == b"offline"
            assert broker.retained["confluxius/status"] == (b"offline", 1)
            b_writer.close()
        finally:
            await asyncio.wait_for(broker.close(), 5)

    asyncio.run(scenario())


def test_dropped_connections_publish_their_wills():
    async def scenario():
        broker = MqttBroker()
        port = await broker.start("127.0.0.1", 0)
        try:
            await _raw_client(port, BrokerSettings("a", 60, None, will=WILL))
            broker.drop_connections()
            await asyncio.sleep(0.2)
            assert broker.retained["confluxius/status"] == (b"offline", 1)
        finally:
            await asyncio.wait_for(broker.close(), 5)

    asyncio.run(scenario())


def test_disconnect_discards_the_will():
    async def scenario():
        broker = MqttBroker()
        port = await broker.start("127.0.0.1", 0)
        try:
            reader, writer, proto = await _raw_client(
                port, BrokerSettings("a", 60, None, will=WILL)
            )
            writer.write(proto.disconnect())
            await writer.drain()
            assert await asyncio.wait_for(reader.read(), 5) == b""
            writer.close()
            await asyncio.sleep(0.1)
            assert "confluxius/status" not in broker.retained
        finally:
            await asyncio.wait_for(broker.close(), 5)

    asyncio.run(scenario())


def test_status_topic_online_will_offline_and_online_again():
    async def scenario():
        async with bench(entry={"status_topic": "confluxius/status"}) as b:
            await b.wait_for("open")
            assert b.broker.retained["confluxius/status"] == (b"online", 1)
            b.broker.drop_connections()
            await b.until(lambda: b.broker.retained["confluxius/status"] == (b"offline", 1))
            # the broker keeps "online" on the PUBLISH, the session counts after the PUBACK
            await b.until(
                lambda: (
                    b.broker.retained["confluxius/status"] == (b"online", 1)
                    and b.session.connections == 2
                )
            )
            broker = b.broker
        assert broker.retained["confluxius/status"] == (b"offline", 1)  # orderly stop

    asyncio.run(scenario())


def test_status_texts_are_configurable():
    async def scenario():
        entry = {"status_topic": "x/s", "status_online": "1", "status_offline": "0"}
        async with bench(entry=entry) as b:
            await b.wait_for("open")
            assert b.broker.retained["x/s"] == (b"1", 1)
            broker = b.broker
        assert broker.retained["x/s"] == (b"0", 1)

    asyncio.run(scenario())


# --- retained messages of a filter somebody already subscribed ---------------------------------

TOPIC = "haus/temp"


async def silent(subscription, seconds=0.4):
    """Whether a subscription gets nothing for a while."""
    waiting = asyncio.ensure_future(anext(subscription))
    done, _ = await asyncio.wait({waiting}, timeout=seconds)
    waiting.cancel()
    await asyncio.gather(waiting, return_exceptions=True)
    return not done


def with_retained(scenario):
    async def main():
        async with bench() as b:
            b.broker.retained[TOPIC] = (b"21.5", 0)
            await b.wait_for("open")
            await scenario(b)

    asyncio.run(main())


def test_a_second_subscriber_of_a_filter_gets_the_retained_message_the_first_not_again():
    async def scenario(b):
        async with b.session.subscribe(TOPIC) as first:
            assert (await b.take(first, 1))[0].payload == b"21.5"
            async with b.session.subscribe(TOPIC) as second:
                (message,) = await b.take(second, 1)
                assert (message.payload, message.retain) == (b"21.5", True)
                assert await silent(first)
                await b.session.publish(Message(TOPIC, b"22", 0, False))
                assert [(await b.take(s, 1))[0].payload for s in (first, second)] == [b"22"] * 2

    with_retained(scenario)


def test_an_old_retained_message_does_not_come_after_a_newer_value():
    async def scenario(b):
        async with b.session.subscribe(TOPIC) as first:
            await b.take(first, 1)
            await b.session.publish(Message(TOPIC, b"22", 0, False))  # newer, not retained
            await b.take(first, 1)
            async with b.session.subscribe("haus/+") as other, b.session.subscribe(TOPIC) as same:
                assert (await b.take(other, 1))[0].payload == b"21.5"
                assert (await b.take(same, 1))[0].payload == b"21.5"
                assert await silent(first)

    with_retained(scenario)


def test_a_subscription_that_ends_and_starts_again_at_once_gets_the_retained_message():
    async def scenario(b):
        first = b.session.subscribe(TOPIC)
        await b.take(first, 1)
        await first.aclose()
        async with b.session.subscribe(TOPIC) as again:
            assert (await b.take(again, 1))[0].payload == b"21.5"

    with_retained(scenario)


def test_a_reconnect_brings_the_retained_message_to_every_subscriber_again():
    async def scenario(b):
        async with b.session.subscribe(TOPIC) as first, b.session.subscribe(TOPIC) as second:
            for subscription in (first, second):
                await b.take(subscription, 1)
            b.broker.drop_connections()
            for subscription in (first, second):
                assert (await b.take(subscription, 1))[0].payload == b"21.5"

    with_retained(scenario)
