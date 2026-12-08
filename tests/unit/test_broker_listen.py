"""Listening at a broker: what the setup of a device shows to choose from."""

import asyncio

from broker_fakes import ScriptedProtocol, settle
from net import free_port, wait_until

from confluxius.core.broker_check import generate_client_id
from confluxius.core.broker_listen import listen_broker
from confluxius.core.clock import FakeClock, SystemClock
from confluxius.integrations.mqtt.protocol import MqttProtocol
from confluxius.plugin_api import BrokerSettings, Credentials, Delivered, Message, Secret
from confluxius.simulator.mqtt import MqttBroker
from confluxius.transports.memory import MemoryTransport
from confluxius.transports.tcp import TcpTransport


def protocol_for(password="p"):
    credentials = Credentials("u", Secret(password))
    return MqttProtocol(BrokerSettings(generate_client_id(), 30, credentials))


async def listen(port, topic_filter="haus/#", seconds=1.0, password="p"):
    clock = SystemClock()
    return await listen_broker(
        TcpTransport(clock, "127.0.0.1", port),
        protocol_for(password),
        clock,
        topic_filter,
        seconds,
        had_credentials=True,
    )


def at_broker(body):
    async def scenario():
        broker = MqttBroker(username="u", password="p")
        port = await broker.start("127.0.0.1", 0)
        try:
            return await body(broker, port)
        finally:
            await broker.close()

    return asyncio.run(scenario())


def test_it_collects_the_last_payload_of_each_topic_and_what_the_broker_holds():
    async def body(broker, port):
        broker.retained["haus/alt"] = (b"7", 0)
        listening = asyncio.ensure_future(listen(port))
        await wait_until(lambda: "haus/#" in broker.filters(), timeout=5)
        broker.deliver("haus/neu", b"1")
        broker.deliver("haus/neu", b"2", qos=1)
        broker.deliver("woanders", b"3")
        return await listening, broker.stats["publishes_in"]

    heard, published = at_broker(body)
    assert (heard.problem, heard.truncated, published) == (None, False, 0)
    assert heard.messages == {"haus/alt": (b"7", True), "haus/neu": (b"2", False)}


def test_a_wrong_password_is_auth_failed():
    async def body(broker, port):
        return await listen(port, password="falsch")

    assert at_broker(body).problem == "auth_failed"


def test_nobody_there_is_unreachable():
    assert asyncio.run(listen(free_port())).problem == "unreachable"


class Chatter(ScriptedProtocol):
    """Every read brings another topic, at QoS 1, for ever."""

    number = 0
    size = 1

    def receive(self, data):
        events = super().receive(data)
        found = []
        for event in events:
            if isinstance(event, Delivered):
                Chatter.number += 1
                message = Message(f"t/{Chatter.number}", b"x" * Chatter.size, 1)
                found.append(Delivered(message, event.reply))
            else:
                found.append(event)
        return found


def flood(max_topics=200, size=1):
    """Listen on a FakeClock while the broker never stops talking."""
    Chatter.number, Chatter.size = 0, size

    async def scenario():
        clock = FakeClock()
        ours, theirs = MemoryTransport.pair(clock, seconds_per_byte=0.0)
        listening = asyncio.ensure_future(
            listen_broker(
                ours,
                Chatter(),
                clock,
                "t/#",
                10.0,
                had_credentials=False,
                max_topics=max_topics,
            )
        )
        await theirs.open()
        await settle()
        await theirs.write(b"c;")
        sent = bytearray()
        for _ in range(300):
            await theirs.write(b"qt;s;")
            await settle()
            sent += await theirs.read_some(0.0)
        await clock.advance(9.0)
        early = listening.done()
        await theirs.write(b"qt;")
        await clock.advance(1.0)
        await settle()
        assert listening.done(), "it must end on time however much arrives"
        sent += await theirs.read_some(0.0)
        return listening.result(), early, bytes(sent)

    return asyncio.run(scenario())


def test_it_ends_on_time_keeps_the_first_topics_and_acknowledges():
    heard, early, sent = flood(max_topics=200)
    assert early is False
    assert (len(heard.messages), heard.truncated, heard.problem) == (200, True, None)
    assert sent.count(b"A;") >= 300
    assert sent.endswith(b"D;")


def test_a_payload_too_large_to_use_is_not_kept():
    heard, _early, _sent = flood(max_topics=2, size=65537)
    assert list(heard.messages.values()) == [(None, False), (None, False)]
