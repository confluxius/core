"""The Home Assistant discovery plugin against fakes of context and broker connection."""

import asyncio
import json
import logging
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from confluxius.integrations.homeassistant_mqtt.format import OFFLINE, Topics, ident
from confluxius.integrations.homeassistant_mqtt.plugin import (
    OWNER_GRACE,
    SWEEP_SECONDS,
    HomeAssistantMqtt,
)
from confluxius.plugin_api import (
    CommunicationError,
    DeviceInfo,
    EntityInfo,
    Message,
    PluginError,
    Quality,
    StateView,
)
from confluxius.plugin_api.schema import validate

AT = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
TOPICS = Topics("homeassistant", "confluxius/ha", "confluxius_ha1")
DEVICE = DeviceInfo(uid="dev:SN1", name="SGI 1", manufacturer="Schüco")


def info(name="a", integration="sgi_1", entity_type="sensor", device=DEVICE, entity_id=None):
    return EntityInfo(
        entity_uid=f"uid:{name}",
        entity_id=entity_id or f"sensor.{name}",
        name=name.upper(),
        entity_type=entity_type,
        measurement_class="power",
        unit="W",
        value_behavior="measurement",
        device=device,
        integration=integration,
        device_key="SN1",
    )


def view(name="a", value=1, integration="sgi_1"):
    return StateView(
        entity_uid=f"uid:{name}",
        entity_id=f"sensor.{name}",
        value=Decimal(value),
        measured_at=AT,
        quality=Quality.VALID,
        unit="W",
        integration=integration,
        device_key="SN1",
    )


def config_topic(name):
    return TOPICS.config(ident(f"uid:{name}"))


def state_topic(name):
    return TOPICS.state(ident(f"uid:{name}"))


class FakeFeed:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.dropped = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.queue.get()


class FakeSubscription:
    def __init__(self):
        self.queue = asyncio.Queue()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return None

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await self.queue.get()
        if isinstance(item, Exception):
            raise item
        return item

    async def aclose(self):
        return None


class FakeConnection:
    def __init__(self, status_topic="confluxius/ha/status"):
        self.status_topic = status_topic
        self.status_online = "online" if status_topic else ""
        self.status_offline = "offline" if status_topic else ""
        self.connections = 0
        self.changed = asyncio.Event()
        self.published = []
        self.subscriptions = {}
        self.closed = False

    def connect(self):
        self.connections += 1
        self.changed.set()
        self.changed = asyncio.Event()

    async def wait_connected(self, after=0):
        while True:
            if self.closed:
                raise CommunicationError("closed")
            if self.connections > after:
                return self.connections
            await self.changed.wait()

    async def publish(self, topic, payload, *, qos=0, retain=False):
        self.published.append((topic, payload, qos, retain))

    def subscribe(self, topic_filter):
        subscription = self.subscriptions[topic_filter] = FakeSubscription()
        return subscription

    def deliver(self, topic_filter, topic, payload, retain=False):
        self.subscriptions[topic_filter].queue.put_nowait(Message(topic, payload, 0, retain))


class FakeContext:
    def __init__(self, settings=None, connection=None, infos=(), snapshot=(), instance="ha1"):
        values, issues = validate(HomeAssistantMqtt.settings_schema, dict(settings or {}))
        assert issues == []
        self.settings = values
        self.instance_id = instance
        self._connection = connection or FakeConnection()
        self.infos = list(infos)
        self.snapshot = list(snapshot)
        self.revision = 0
        self.changed = asyncio.Event()
        self.feed = FakeFeed()
        self.sleeps = []
        self.sweep_end = asyncio.Event()  # the sweep after a connection lasts until this is set
        self.grace_end = asyncio.Event()  # the wait for owners lasts until this is set
        self.log = logging.getLogger("test.homeassistant_mqtt")

    def connection(self):
        return self._connection

    def subscribe_states(self, maxsize=100):
        return self.feed

    def snapshot_states(self):
        return list(self.snapshot)

    def is_exported(self, entity_uid):
        return True

    def describe_entities(self):
        return list(self.infos)

    async def wait_registry_change(self, after=0):
        while self.revision <= after:
            await self.changed.wait()
        return self.revision

    def change(self, infos):
        self.infos = list(infos)
        self.revision += 1
        self.changed.set()
        self.changed = asyncio.Event()

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        if seconds == SWEEP_SECONDS:
            await self.sweep_end.wait()
        if seconds == OWNER_GRACE:
            await self.grace_end.wait()
        await asyncio.sleep(0)


async def settle(turns=80):
    for _ in range(turns):
        await asyncio.sleep(0)


async def running(context, pause=7.5):
    plugin = HomeAssistantMqtt()
    plugin.uniform = staticmethod(lambda low, high: pause)
    await plugin.setup(context)
    task = asyncio.create_task(plugin.run())
    await settle()
    return plugin, task


async def finish(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def sent(connection):
    return [(topic, payload) for topic, payload, _qos, _retain in connection.published]


def topics_of(connection):
    return [topic for topic, _payload in sent(connection)]


def test_settings_defaults_and_node_id_from_the_instance():
    async def scenario():
        context = FakeContext(instance="ha 1")
        plugin = HomeAssistantMqtt()
        await plugin.setup(context)
        assert context.settings["discovery_prefix"] == "homeassistant"
        assert context.settings["base_topic"] == "confluxius/ha"
        assert context.settings["birth_topic"] == "homeassistant/status"
        assert context.settings["retain"] is True
        assert context.settings["qos"] == 0
        assert plugin.node_id == "confluxius_ha_1"
        context = FakeContext({"node_id": "haus-2"})
        await plugin.setup(context)
        assert plugin.node_id == "haus-2"

    asyncio.run(scenario())


@pytest.mark.parametrize("node_id", ["a/b", "a+b", "x" * 65])
def test_invalid_node_id(node_id):
    _values, issues = validate(HomeAssistantMqtt.settings_schema, {"node_id": node_id})
    assert issues


def test_status_topic_required():
    async def scenario():
        context = FakeContext(connection=FakeConnection(status_topic=""))
        with pytest.raises(PluginError) as caught:
            await HomeAssistantMqtt().setup(context)
        assert caught.value.code == "status_topic_required"
        assert caught.value.params == {"expected": "confluxius/ha/status"}

    asyncio.run(scenario())


def test_descriptions_go_out_before_the_state_after_each_connection():
    async def scenario():
        context = FakeContext(infos=[info("a"), info("b")], snapshot=[view("a", 5), view("b", 6)])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        assert topics_of(connection) == [
            config_topic("a"),
            config_topic("b"),
            state_topic("a"),
            state_topic("b"),
        ]
        for _topic, _payload, qos, retain in connection.published:
            assert (qos, retain) == (0, True)
        assert json.loads(sent(connection)[2][1]) == {"value": 5, "available": "online"}
        connection.published.clear()
        connection.connect()
        await settle()
        assert topics_of(connection)[:2] == [config_topic("a"), config_topic("b")]
        await finish(task)

    asyncio.run(scenario())


def test_descriptions_are_retained_even_without_retain():
    async def scenario():
        context = FakeContext({"retain": False, "qos": 1}, infos=[info("a")], snapshot=[view("a")])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        assert [(q, r) for _t, _p, q, r in connection.published] == [(1, True), (1, False)]
        await finish(task)

    asyncio.run(scenario())


def test_state_only_for_described_entities():
    async def scenario():
        context = FakeContext(infos=[info("a")], snapshot=[view("a"), view("z")])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await context.feed.queue.put(view("y"))
        await settle()
        assert topics_of(connection) == [config_topic("a"), state_topic("a")]
        await finish(task)

    asyncio.run(scenario())


def test_button_and_excluded_entities_are_not_described():
    async def scenario():
        context = FakeContext(
            {"exclude": {"entities": ["sensor.b"]}},
            infos=[info("a"), info("b"), info("c", entity_type="button")],
        )
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        assert topics_of(connection) == [config_topic("a")]
        await finish(task)

    asyncio.run(scenario())


def test_new_entity_gets_a_description_and_its_state():
    async def scenario():
        context = FakeContext(infos=[info("a")])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.published.clear()
        context.snapshot = [view("b", 3)]
        context.change([info("a"), info("b")])
        await settle()
        assert topics_of(connection) == [config_topic("b"), state_topic("b")]
        await finish(task)

    asyncio.run(scenario())


def test_rename_resends_the_description_with_the_same_unique_id_and_state_topic():
    async def scenario():
        context = FakeContext(infos=[info("a")])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        before = json.loads(sent(connection)[0][1])
        connection.published.clear()
        context.change([replace(info("a"), entity_id="sensor.renamed", name="Neu")])
        await settle()
        [(topic, payload)] = sent(connection)
        after = json.loads(payload)
        assert topic == config_topic("a")
        assert after["name"] == "Neu"
        assert (after["unique_id"], after["state_topic"]) == (
            before["unique_id"],
            before["state_topic"],
        )
        await finish(task)

    asyncio.run(scenario())


def test_device_change_resends_the_descriptions_of_its_entities():
    async def scenario():
        context = FakeContext(infos=[info("a"), info("b")])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.published.clear()
        newer = replace(DEVICE, firmware="2.0")
        context.change([info("a", device=newer), info("b", device=newer)])
        await settle()
        assert topics_of(connection) == [config_topic("a"), config_topic("b")]
        assert json.loads(sent(connection)[0][1])["device"]["sw_version"] == "2.0"
        await finish(task)

    asyncio.run(scenario())


def test_deactivated_or_excluded_entity_gets_offline_and_never_an_empty_description():
    async def scenario():
        context = FakeContext(infos=[info("a"), info("b")])
        connection = context.connection()
        plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.published.clear()
        context.change([info("a")])  # b deactivated, orphaned or excluded
        await settle()
        assert sent(connection) == [(state_topic("b"), OFFLINE)]
        assert all(payload for _topic, payload in sent(connection))
        assert plugin.counters()["unavailable"] == 1
        connection.published.clear()
        context.snapshot = [view("b", 4)]
        context.change([info("a"), info("b")])  # active again
        await settle()
        assert topics_of(connection) == [config_topic("b"), state_topic("b")]
        await finish(task)

    asyncio.run(scenario())


def test_registry_change_during_the_burst_ends_with_the_newest_description():
    async def scenario():
        names = [f"e{number}" for number in range(20)]
        context = FakeContext(infos=[info(name) for name in names])
        connection = context.connection()
        gate = asyncio.Event()
        original = connection.publish

        async def slow(topic, payload, *, qos=0, retain=False):
            await gate.wait()
            await original(topic, payload, qos=qos, retain=retain)

        connection.publish = slow
        _plugin, task = await running(context)
        connection.connect()
        await settle()  # the first description waits in publish
        context.change([replace(info(name), name="NEU") for name in names])
        await settle()
        gate.set()
        await settle(400)
        last = {}
        for topic, payload in sent(connection):
            last[topic] = payload
        for name in names:
            assert json.loads(last[config_topic(name)])["name"] == "NEU"
        await finish(task)

    asyncio.run(scenario())


def test_birth_online_resends_after_the_random_pause():
    async def scenario():
        context = FakeContext(infos=[info("a")], snapshot=[view("a")])
        connection = context.connection()
        _plugin, task = await running(context, pause=7.5)
        connection.connect()
        await settle()
        connection.published.clear()
        connection.deliver("homeassistant/status", "homeassistant/status", b"offline")
        await settle()
        assert sent(connection) == []
        connection.deliver("homeassistant/status", "homeassistant/status", b"online")
        await settle()
        assert 7.5 in context.sleeps
        assert topics_of(connection) == [config_topic("a"), state_topic("a")]
        await finish(task)

    asyncio.run(scenario())


def test_two_births_within_the_pause_give_one_round():
    async def scenario():
        context = FakeContext(infos=[info("a")])
        connection = context.connection()
        plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.published.clear()
        gate = asyncio.Event()
        rounds = []

        async def held_sleep(seconds):
            rounds.append(seconds)
            await gate.wait()

        context.sleep = held_sleep
        connection.deliver("homeassistant/status", "homeassistant/status", b"online")
        await settle()
        connection.deliver("homeassistant/status", "homeassistant/status", b"online")
        await settle()
        gate.set()
        await settle()
        assert len(rounds) == 1
        assert topics_of(connection) == [config_topic("a")]
        assert plugin is not None
        await finish(task)

    asyncio.run(scenario())


def test_retained_description_of_an_unknown_entity_gets_offline():
    async def scenario():
        context = FakeContext(infos=[info("a")])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.published.clear()
        old = config_topic("gone")
        connection.deliver(TOPICS.config_filter, old, b'{"name":"GONE"}', retain=True)
        connection.deliver(TOPICS.config_filter, config_topic("a"), b"{}", retain=True)
        await settle()
        assert sent(connection) == [(state_topic("gone"), OFFLINE)]
        await finish(task)

    asyncio.run(scenario())


def test_emptied_description_is_left_alone():
    async def scenario():
        context = FakeContext(infos=[info("a")])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.published.clear()
        connection.deliver(TOPICS.config_filter, config_topic("gone"), b"", retain=True)
        await settle()
        assert sent(connection) == []
        await finish(task)

    asyncio.run(scenario())


def test_other_nodes_are_ignored():
    async def scenario():
        context = FakeContext(infos=[info("a")])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.published.clear()
        other = Topics("homeassistant", "confluxius/ha", "other").config("x")
        connection.deliver(TOPICS.config_filter, other, b"{}", retain=True)
        await settle()
        assert sent(connection) == []
        await finish(task)

    asyncio.run(scenario())


def test_refused_subscription_does_not_end_the_export():
    async def scenario():
        context = FakeContext(infos=[info("a")], snapshot=[view("a")])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.subscriptions["homeassistant/status"].queue.put_nowait(
            CommunicationError("subscription_refused")
        )
        await settle()
        connection.connect()
        await settle()
        assert not task.done()
        assert topics_of(connection) == [config_topic("a"), state_topic("a")]
        await finish(task)

    asyncio.run(scenario())


def test_a_refusing_broker_is_warned_about_once_per_streak(caplog):
    async def scenario():
        context = FakeContext(infos=[info("a")], snapshot=[view("a")])
        context.sweep_end.set()  # the pause before subscribing again is as long as the sweep
        connection = context.connection()
        _plugin, task = await running(context)

        async def refuse():
            connection.subscriptions["homeassistant/status"].queue.put_nowait(
                CommunicationError("subscription_refused")
            )
            await settle()

        with caplog.at_level(logging.WARNING, logger="test.homeassistant_mqtt"):
            for _ in range(3):
                await refuse()
            first = len(caplog.records)
            connection.subscriptions["homeassistant/status"].queue.put_nowait(
                Message("homeassistant/status", b"online", 0, False)
            )
            await settle()
            await refuse()
            second = len(caplog.records)
        await finish(task)
        return first, second

    first, second = asyncio.run(scenario())
    assert first == 1  # three refusals, one warning
    assert second == 2  # after a message a refusal is news again


def test_counters():
    async def scenario():
        context = FakeContext(infos=[info("a"), info("b")], snapshot=[view("a")])
        connection = context.connection()
        plugin, task = await running(context)
        connection.connect()
        await settle()
        counters = plugin.counters()
        assert counters["descriptions"] == 2
        assert counters["sent"] == 1
        assert counters["unavailable"] == 0
        assert {"coalesced", "dropped", "send_errors", "pending"} <= set(counters)
        await finish(task)

    asyncio.run(scenario())


def test_thousand_descriptions_do_not_block_the_loop():
    async def scenario():
        context = FakeContext(infos=[info(f"e{number}") for number in range(1000)])
        connection = context.connection()
        _plugin, task = await running(context)
        ticks = 0
        done = asyncio.Event()

        async def ticker():
            nonlocal ticks
            while not done.is_set():
                ticks += 1
                await asyncio.sleep(0)

        side = asyncio.create_task(ticker())
        connection.connect()
        for _ in range(5000):
            await asyncio.sleep(0)
            if len(connection.published) >= 1000:
                break
        done.set()
        await side
        assert len(connection.published) == 1000
        assert ticks >= 900  # the loop ran between the descriptions
        await finish(task)

    asyncio.run(scenario())


# --- end to end: App, broker simulator, mqtt_load as the source of values --------------------


def _e2e_config(platform, port):
    from test_app import example_plugins

    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{example_plugins().as_posix()}']}}\n"
        "resources:\n"
        f"  - {{id: source, kind: mqtt, host: 127.0.0.1, port: {port}, adapter: mqtt,"
        " reopen_initial_seconds: 0.1}\n"
        f"  - {{id: out, kind: mqtt, host: 127.0.0.1, port: {port}, adapter: mqtt,"
        " reopen_initial_seconds: 0.1, status_topic: confluxius/ha/status}\n"
        "integrations:\n"
        "  - {id: ml, plugin: mqtt_load, settings: {subscribe: 'load/#',"
        " publish_topic: load/out/m1, interval_seconds: 1},"
        " connection: {resource: source}}\n"
        "  - {id: ha, plugin: homeassistant_mqtt, connection: {resource: out}}\n",
        encoding="utf-8",
    )


def _configs(broker):
    prefix = "homeassistant/sensor/confluxius_ha/"
    return {t: p for t, (p, _q) in broker.retained.items() if t.startswith(prefix)}


def _states(broker):
    prefix = "confluxius/ha/confluxius_ha/"
    return {t: p for t, (p, _q) in broker.retained.items() if t.startswith(prefix)}


def test_end_to_end_descriptions_values_birth_and_reconnect(tmp_path, monkeypatch):
    import random
    import sys

    from net import free_port, wait_until
    from test_app import RecordingPlatform

    from confluxius.app import App
    from confluxius.simulator.mqtt import MqttBroker

    # patch what the class picks up when it is defined, and forget a plugin module an earlier
    # test loaded: the App would take it from the cache, with the real pause of up to 15 s
    for name in [n for n in sys.modules if ".homeassistant_mqtt" in n and "_plugins" in n]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(random, "uniform", lambda low, high: 0.0)
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    _e2e_config(platform, port)
    broker = MqttBroker(tick=[("load/tick", 0.05)])
    seen = {}
    bursts = []  # one entry per description received by the broker
    on_publish = broker._on_publish

    def counting(client, flags, body):
        if b"homeassistant/sensor/confluxius_ha/" in body[:80]:
            bursts.append(1)
        on_publish(client, flags, body)

    broker._on_publish = counting

    def online_states():
        return [p for p in _states(broker).values() if json.loads(p)["available"] == "online"]

    async def scenario():
        await broker.start("127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: broker.retained.get("confluxius/ha/status") == (b"online", 1))
            await wait_until(lambda: bool(_configs(broker)) and bool(online_states()), timeout=10)
            seen["configs"] = dict(_configs(broker))
            first = len(bursts)
            broker.deliver("homeassistant/status", b"online")
            await wait_until(lambda: len(bursts) > first, timeout=10)
            second = len(bursts)
            broker.drop_connections()
            await wait_until(
                lambda: (
                    broker.retained.get("confluxius/ha/status") == (b"online", 1)
                    and app.resources.broker("out").connections >= 2
                    and len(bursts) > second
                ),
                timeout=10,
            )
            [status] = [i for i in app.plugins.facts.status() if i.instance_id == "ha"]
            seen["counters"] = dict(status.counters)
            app.request_stop()
            return await asyncio.wait_for(task, 60)
        finally:
            if not task.done():
                app.request_stop()
                await asyncio.wait_for(task, 60)
            await broker.close()

    assert asyncio.run(scenario()) == 0
    for raw in seen["configs"].values():
        data = json.loads(raw)
        assert data["availability"][0]["topic"] == "confluxius/ha/status"
        assert data["availability_mode"] == "all"
        assert data["device"]["identifiers"][0].startswith("confluxius_ha_")
        assert data["state_topic"].startswith("confluxius/ha/confluxius_ha/")
    assert seen["counters"]["descriptions"] >= 3 * len(seen["configs"])
    assert broker.retained["confluxius/ha/status"] == (b"offline", 1)  # orderly stop
    assert all(payload for payload in _configs(broker).values())  # nothing was removed


def test_an_owner_learned_after_the_start_does_not_resend_the_description():
    async def scenario():
        context = FakeContext(infos=[info("a", integration="")])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        context.change([info("a")])  # the device instance registered: owner now known
        await settle()
        assert topics_of(connection).count(config_topic("a")) == 1
        await finish(task)

    asyncio.run(scenario())


def test_a_held_description_waiting_for_its_owner_is_not_marked_offline():
    async def scenario():
        context = FakeContext(
            {"include": {"integrations": ["sgi_1"]}}, infos=[info("a", integration="")]
        )
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.deliver(TOPICS.config_filter, config_topic("a"), b"{}", retain=True)
        await settle()
        assert (state_topic("a"), OFFLINE) not in sent(connection)
        await finish(task)

    asyncio.run(scenario())


def test_retained_descriptions_are_read_only_for_a_while_after_each_connection():
    async def scenario():
        context = FakeContext(infos=[info("a")])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        assert SWEEP_SECONDS in context.sleeps
        first = connection.subscriptions[TOPICS.config_filter]
        context.sweep_end.set()
        await settle()
        connection.published.clear()
        first.queue.put_nowait(Message(config_topic("gone"), b"{}", 0, True))
        await settle()
        assert sent(connection) == []  # the sweep is over: nothing read any more
        context.sweep_end = asyncio.Event()
        connection.connect()
        await settle()
        assert connection.subscriptions[TOPICS.config_filter] is not first
        connection.deliver(TOPICS.config_filter, config_topic("gone"), b"{}", retain=True)
        await settle()
        assert (state_topic("gone"), OFFLINE) in sent(connection)
        await finish(task)

    asyncio.run(scenario())


def test_a_retained_entity_whose_owner_never_comes_gets_offline_after_the_grace():
    async def scenario():
        context = FakeContext(
            {"include": {"integrations": ["sgi_1"]}}, infos=[info("a", integration="")]
        )
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.deliver(TOPICS.config_filter, config_topic("a"), b"{}", retain=True)
        await settle()
        assert (state_topic("a"), OFFLINE) not in sent(connection)
        context.grace_end.set()
        await settle()
        assert sent(connection).count((state_topic("a"), OFFLINE)) == 1
        await finish(task)

    asyncio.run(scenario())


def test_a_waiting_entity_whose_owner_turns_out_excluded_gets_offline():
    async def scenario():
        context = FakeContext(
            {"include": {"integrations": ["sgi_1"]}}, infos=[info("a", integration="")]
        )
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.deliver(TOPICS.config_filter, config_topic("a"), b"{}", retain=True)
        await settle()
        context.sweep_end.set()
        await settle()
        context.change([info("a", integration="other")])  # owner known: not selected
        await settle()
        assert (state_topic("a"), OFFLINE) in sent(connection)
        await finish(task)

    asyncio.run(scenario())
