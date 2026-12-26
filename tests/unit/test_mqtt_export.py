"""The MQTT exporter: plugin level against a fake context and connection, end to end against
the broker simulator."""

import asyncio
import json
import logging
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from confluxius.integrations.mqtt_export.plugin import MqttExport
from confluxius.plugin_api import (
    CommunicationError,
    DeviceInfo,
    EntityInfo,
    PluginError,
    Quality,
    StateView,
)
from confluxius.plugin_api.export import SELECTION_SCHEMA
from confluxius.plugin_api.schema import validate

AT = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


def view(entity_id="sensor.a", value=1, quality=Quality.VALID, integration="dev1", key="SN1"):
    return StateView(
        entity_uid=f"uid:{entity_id}",
        entity_id=entity_id,
        value=value if value is None or isinstance(value, bool | str) else Decimal(value),
        measured_at=AT,
        quality=quality,
        unit="W",
        integration=integration,
        device_key=key,
    )


class FakeFeed:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.dropped = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.queue.get()


class FakeConnection:
    """A broker connection the test drives: `connect()` makes the next connection, `publish`
    records, or raises what `failures` holds, or blocks while `blocked` is set."""

    def __init__(self, status_topic="confluxius/status"):
        self.status_topic = status_topic
        self.connections = 0
        self.changed = asyncio.Event()
        self.published = []
        self.failures = []  # exceptions raised by the next publishes, in order
        self.blocked = None  # an Event: publish waits for it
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
        if self.blocked is not None:
            await self.blocked.wait()
        if self.failures:
            raise self.failures.pop(0)
        self.published.append((topic, payload, qos, retain))


def info(entity_id="sensor.a", integration="dev1", key="SN1"):
    return EntityInfo(
        entity_uid=f"uid:{entity_id}",
        entity_id=entity_id,
        name=entity_id,
        entity_type="sensor",
        measurement_class="power",
        unit="W",
        value_behavior="measurement",
        device=DeviceInfo(uid=f"{integration}:{key}", name=key),
        integration=integration,
        device_key=key,
    )


class FakeContext:
    def __init__(self, settings=None, connection=None, snapshot=(), infos=()):
        raw = {"base_topic": "confluxius", **(settings or {})}
        values, issues = validate(MqttExport.settings_schema, raw)
        assert issues == []
        self.settings = values
        self._connection = connection or FakeConnection()
        self.snapshot = list(snapshot)
        self.feed = FakeFeed()
        self.sleeps = []
        self.log = logging.getLogger("test.mqtt_export")
        self.infos = list(infos)  # every entity there is; describe_entities filters
        self.deselected = set()
        self.revision = 0
        self.changed = asyncio.Event()

    def connection(self):
        return self._connection

    def subscribe_states(self, maxsize=100):
        self.maxsize = maxsize
        return self.feed

    def snapshot_states(self):
        return list(self.snapshot)

    def is_exported(self, entity_uid):
        return entity_uid not in self.deselected

    def describe_entities(self):
        return [i for i in self.infos if self.is_exported(i.entity_uid)]

    async def wait_registry_change(self, after=0):
        while self.revision <= after:
            await self.changed.wait()
        return self.revision

    def change(self):
        self.revision += 1
        changed, self.changed = self.changed, asyncio.Event()
        changed.set()

    def deselect(self, entity_id):
        self.deselected.add(f"uid:{entity_id}")
        self.change()

    def select(self, entity_id):
        self.deselected.discard(f"uid:{entity_id}")
        self.change()

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        await asyncio.sleep(0)


async def settle(turns=50):
    for _ in range(turns):
        await asyncio.sleep(0)


async def running(context):
    plugin = MqttExport()
    await plugin.setup(context)
    task = asyncio.create_task(plugin.run())
    await settle()
    return plugin, task


async def finish(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def topics(connection):
    return [(topic, payload) for topic, payload, _qos, _retain in connection.published]


def test_settings_defaults():
    values, issues = validate(MqttExport.settings_schema, {})
    assert issues == []
    assert values["base_topic"] == "confluxius"
    assert (values["payload"], values["retain"], values["qos"]) == ("value", True, 0)
    empty, _ = validate(SELECTION_SCHEMA, {})
    assert values["include"] == empty and values["exclude"] == empty


@pytest.mark.parametrize("base", ["a/#", "a/+/b", "a/", ""])
def test_invalid_base_topic(base):
    _, issues = validate(MqttExport.settings_schema, {"base_topic": base})
    assert [issue.path for issue in issues] == [("base_topic",)]


def test_status_topic_required():
    async def scenario():
        context = FakeContext({"base_topic": "home"}, FakeConnection(status_topic=""))
        with pytest.raises(PluginError) as raised:
            await MqttExport().setup(context)
        assert raised.value.code == "status_topic_required"
        assert raised.value.params == {"expected": "home/status"}

    asyncio.run(scenario())


def test_snapshot_goes_out_after_the_connection_then_new_values():
    async def scenario():
        context = FakeContext(snapshot=[view("sensor.a", 1), view("sensor.b", 2)])
        connection = context.connection()
        plugin, task = await running(context)
        assert connection.published == []  # nothing before the first connection
        connection.connect()
        await settle()
        assert connection.published == [
            ("confluxius/sensor.a", b"1", 0, True),
            ("confluxius/sensor.b", b"2", 0, True),
        ]
        context.feed.queue.put_nowait(view("sensor.a", 5))
        await settle()
        assert topics(connection)[-1] == ("confluxius/sensor.a", b"5")
        assert plugin.counters()["sent"] == 3
        await finish(task)

    asyncio.run(scenario())


def test_qos_retain_and_json_payload_from_the_settings():
    async def scenario():
        context = FakeContext({"payload": "json", "qos": 1, "retain": False})
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        context.feed.queue.put_nowait(view("sensor.a", 7))
        await settle()
        [(topic, payload, qos, retain)] = connection.published
        assert (topic, qos, retain) == ("confluxius/sensor.a", 1, False)
        assert json.loads(payload)["value"] == 7
        await finish(task)

    asyncio.run(scenario())


def test_broker_absent_at_start():
    async def scenario():
        context = FakeContext()
        connection = context.connection()
        plugin, task = await running(context)
        for index in range(100):
            context.feed.queue.put_nowait(view(f"sensor.e{index % 3}", index))
        await settle(300)
        assert connection.published == [] and context.sleeps == []  # no busy loop
        assert plugin.counters()["pending"] == 3
        assert plugin.counters()["coalesced"] == 97
        connection.connect()
        await settle()
        assert sorted(topics(connection)) == [
            ("confluxius/sensor.e0", b"99"),
            ("confluxius/sensor.e1", b"97"),
            ("confluxius/sensor.e2", b"98"),
        ]
        await finish(task)

    asyncio.run(scenario())


def test_reconnect_resends_the_snapshot_and_only_the_newest_value():
    async def scenario():
        context = FakeContext(snapshot=[view("sensor.a", 1)])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.failures = [CommunicationError("connection_closed")]
        context.feed.queue.put_nowait(view("sensor.a", 2))
        await settle()
        for value in (3, 4, 5):
            context.feed.queue.put_nowait(view("sensor.a", value))
        await settle()
        assert topics(connection) == [("confluxius/sensor.a", b"1")]  # waits for the broker
        context.snapshot = [view("sensor.a", 5)]
        connection.connect()
        await settle()
        assert topics(connection) == [("confluxius/sensor.a", b"1"), ("confluxius/sensor.a", b"5")]
        await finish(task)

    asyncio.run(scenario())


def test_reconnect_while_idle_resends_the_snapshot():
    async def scenario():
        context = FakeContext(snapshot=[view("sensor.a", 1)])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.connect()  # the broker came back while nothing was pending
        await settle()
        assert topics(connection) == [("confluxius/sensor.a", b"1")] * 2
        await finish(task)

    asyncio.run(scenario())


def test_unsendable_value_is_dropped():
    async def scenario():
        context = FakeContext()
        connection = context.connection()
        plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.failures = [ValueError("too large")]
        context.feed.queue.put_nowait(view("sensor.big", "x" * 300_000))
        context.feed.queue.put_nowait(view("sensor.b", 2))
        await settle()
        assert topics(connection) == [("confluxius/sensor.b", b"2")]
        assert plugin.counters()["send_errors"] == 1
        assert plugin.counters()["pending"] == 0
        assert context.sleeps == []
        await finish(task)

    asyncio.run(scenario())


def test_missing_puback_retries_with_backoff():
    async def scenario():
        context = FakeContext({"qos": 1})
        connection = context.connection()
        plugin, task = await running(context)
        connection.connect()
        await settle()
        connection.failures = [CommunicationError("response_timeout")] * 3
        context.feed.queue.put_nowait(view("sensor.a", 1))
        await settle(200)
        assert context.sleeps == [1, 2, 4]
        assert topics(connection) == [("confluxius/sensor.a", b"1")]
        assert plugin.counters()["send_errors"] == 3
        connection.failures = [CommunicationError("response_timeout")]
        context.feed.queue.put_nowait(view("sensor.a", 2))
        await settle(200)
        assert context.sleeps == [1, 2, 4, 1]  # success resets the pause
        await finish(task)

    asyncio.run(scenario())


@pytest.mark.parametrize(("mode", "sent"), [("value", 0), ("json", 1)])
def test_restored_values_in_snapshot(mode, sent):
    async def scenario():
        context = FakeContext({"payload": mode}, snapshot=[view("sensor.a", 1, Quality.STALE)])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        assert len(connection.published) == sent
        if sent:
            assert json.loads(connection.published[0][1])["quality"] == "stale"
        await finish(task)

    asyncio.run(scenario())


def test_invalid_value_does_not_replace_a_pending_valid_one():
    async def scenario():
        context = FakeContext()
        connection = context.connection()
        _plugin, task = await running(context)
        context.feed.queue.put_nowait(view("sensor.a", 1))
        context.feed.queue.put_nowait(view("sensor.a", None, Quality.UNAVAILABLE))
        await settle()
        connection.connect()
        await settle()
        assert topics(connection) == [("confluxius/sensor.a", b"1")]
        await finish(task)

    asyncio.run(scenario())


def test_large_snapshot_yields():
    async def scenario():
        context = FakeContext(snapshot=[view(f"sensor.e{n}", n) for n in range(1000)])
        connection = context.connection()
        _plugin, task = await running(context)
        ticks = []

        async def ticker():
            while True:
                ticks.append(len(connection.published))
                await asyncio.sleep(0)

        other = asyncio.create_task(ticker())
        connection.connect()
        await settle(3000)
        assert len(connection.published) == 1000
        assert len({t for t in ticks if 0 < t < 1000}) > 100  # the ticker ran in between
        other.cancel()
        await finish(task)

    asyncio.run(scenario())


def test_blocked_broker_keeps_one_value_per_entity():
    async def scenario():
        context = FakeContext()
        connection = context.connection()
        connection.blocked = asyncio.Event()
        plugin, task = await running(context)
        connection.connect()
        for index in range(10_000):
            context.feed.queue.put_nowait(view(f"sensor.e{index % 10}", index))
        await settle(500)
        assert context.feed.queue.empty()  # the feed is read although the broker blocks
        assert plugin.counters()["pending"] <= 10
        connection.blocked.set()
        connection.blocked = None
        await settle(500)
        latest = {topic: payload for topic, payload in topics(connection)}
        assert latest == {f"confluxius/sensor.e{n}": str(9990 + n).encode() for n in range(10)}
        assert plugin.counters()["pending"] == 0
        await finish(task)

    asyncio.run(scenario())


def test_selection_applies_to_feed_and_snapshot():
    async def scenario():
        settings = {
            "include": {"integrations": ["dev1", "dev2"]},
            "exclude": {"entities": ["sensor.secret*"]},
        }
        snapshot = [view("sensor.a"), view("sensor.secret_a"), view("sensor.m", integration="m")]
        context = FakeContext(settings, snapshot=snapshot)
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        context.feed.queue.put_nowait(view("sensor.b", integration="dev2"))
        context.feed.queue.put_nowait(view("sensor.secret_b", integration="dev2"))
        context.feed.queue.put_nowait(view("sensor.n", integration="n"))
        await settle()
        assert sorted(t for t, _ in topics(connection)) == [
            "confluxius/sensor.a",
            "confluxius/sensor.b",
        ]
        await finish(task)

    asyncio.run(scenario())


def test_exclusion_applies_before_the_device_instance_registers():
    async def scenario():
        restored = view("sensor.x", 1, Quality.STALE, integration="")
        context = FakeContext(
            {"payload": "json", "exclude": {"integrations": ["shelly1"]}}, snapshot=[restored]
        )
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        assert connection.published == []
        await finish(task)

    asyncio.run(scenario())


async def exporting(context):
    """Running and connected, the snapshot sent."""
    _plugin, task = await running(context)
    context.connection().connect()
    await settle()
    return task


def two_values(**settings):
    return FakeContext(
        settings,
        snapshot=[view("sensor.a", 1), view("sensor.b", 2)],
        infos=[info("sensor.a"), info("sensor.b")],
    )


def test_a_deselected_value_clears_its_retained_topic():
    async def scenario():
        context = two_values(qos=1)
        connection = context.connection()
        task = await exporting(context)
        del connection.published[:]
        context.deselect("sensor.a")
        await settle()
        assert connection.published == [("confluxius/sensor.a", b"", 1, True)]
        context.change()  # a later change does not clear it again
        await settle()
        assert len(connection.published) == 1
        await finish(task)

    asyncio.run(scenario())


def test_without_retain_nothing_is_cleared():
    async def scenario():
        context = two_values(retain=False)
        connection = context.connection()
        task = await exporting(context)
        del connection.published[:]
        context.deselect("sensor.a")
        await settle()
        assert connection.published == []
        await finish(task)

    asyncio.run(scenario())


def test_a_change_that_deselects_nothing_sends_nothing():
    async def scenario():
        context = two_values()
        connection = context.connection()
        task = await exporting(context)
        del connection.published[:]
        context.change()
        await settle()
        assert connection.published == []
        await finish(task)

    asyncio.run(scenario())


def test_a_value_without_a_state_is_cleared_too():
    async def scenario():
        context = FakeContext(infos=[info("sensor.quiet")])  # described, never sent
        connection = context.connection()
        task = await exporting(context)
        context.deselect("sensor.quiet")
        await settle()
        assert connection.published == [("confluxius/sensor.quiet", b"", 0, True)]
        await finish(task)

    asyncio.run(scenario())


def test_a_value_described_only_later_is_cleared_too():
    async def scenario():
        context = FakeContext()
        connection = context.connection()
        task = await exporting(context)
        context.infos.append(info("sensor.late"))
        context.change()
        await settle()
        context.deselect("sensor.late")
        await settle()
        assert connection.published == [("confluxius/sensor.late", b"", 0, True)]
        await finish(task)

    asyncio.run(scenario())


def test_a_value_the_yaml_lists_leave_out_is_never_cleared():
    async def scenario():
        context = FakeContext(
            {"exclude": {"entities": ["sensor.secret*"]}}, infos=[info("sensor.secret_a")]
        )
        connection = context.connection()
        task = await exporting(context)
        context.deselect("sensor.secret_a")
        await settle()
        assert connection.published == []
        await finish(task)

    asyncio.run(scenario())


def test_a_removed_value_keeps_its_topic():
    async def scenario():
        context = two_values()
        connection = context.connection()
        task = await exporting(context)
        del connection.published[:]
        del context.infos[0]  # gone, but nobody deselected it
        context.change()
        await settle()
        assert connection.published == []
        await finish(task)

    asyncio.run(scenario())


def test_a_renamed_value_clears_its_old_topic():
    async def scenario():
        context = two_values()
        connection = context.connection()
        task = await exporting(context)
        del connection.published[:]
        context.infos[0] = replace(context.infos[0], entity_id="sensor.renamed")
        context.change()
        await settle()
        assert connection.published == [("confluxius/sensor.a", b"", 0, True)]
        context.change()  # a later change does not clear it again
        await settle()
        assert len(connection.published) == 1
        await finish(task)

    asyncio.run(scenario())


def test_cleared_while_the_broker_is_away_goes_out_after_the_connection():
    async def scenario():
        context = two_values()
        connection = context.connection()
        _plugin, task = await running(context)
        context.deselect("sensor.a")
        await settle()
        assert connection.published == []
        context.snapshot = [view("sensor.b", 2)]
        connection.connect()
        await settle()
        assert topics(connection) == [
            ("confluxius/sensor.a", b""),
            ("confluxius/sensor.b", b"2"),
        ]
        await finish(task)

    asyncio.run(scenario())


def test_deselected_and_chosen_again_while_away_ends_with_the_value():
    async def scenario():
        context = two_values()
        connection = context.connection()
        _plugin, task = await running(context)
        context.deselect("sensor.a")
        await settle()
        context.select("sensor.a")
        context.feed.queue.put_nowait(view("sensor.a", 1))  # what the platform injects
        await settle()
        connection.connect()
        await settle()
        on_a = [payload for topic, payload in topics(connection) if topic.endswith("sensor.a")]
        assert on_a[0] == b"" and on_a[-1] == b"1"
        await finish(task)

    asyncio.run(scenario())


def test_closed_resource_ends_the_run():
    async def scenario():
        context = FakeContext()
        connection = context.connection()
        _plugin, task = await running(context)
        connection.closed = True
        connection.connect()
        await settle()
        assert task.done() and task.exception() is None

    asyncio.run(scenario())


def test_counters_include_the_feed_drops():
    async def scenario():
        context = FakeContext()
        plugin, task = await running(context)
        context.feed.dropped = 4
        assert plugin.counters() == {
            "sent": 0,
            "coalesced": 0,
            "dropped": 4,
            "send_errors": 0,
            "pending": 0,
        }
        assert context.maxsize == 1000
        await finish(task)

    asyncio.run(scenario())


# --- end to end: App, broker simulator, mqtt_load as the source of values --------------------


def _e2e_config(platform, port, *, status_topic="confluxius/status"):
    from test_app import example_plugins

    status = f", status_topic: {status_topic}" if status_topic else ""
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{example_plugins().as_posix()}']}}\n"
        "resources:\n"
        f"  - {{id: source, kind: mqtt, host: 127.0.0.1, port: {port}, adapter: mqtt,"
        " reopen_initial_seconds: 0.1}\n"
        f"  - {{id: out, kind: mqtt, host: 127.0.0.1, port: {port}, adapter: mqtt,"
        f" reopen_initial_seconds: 0.1{status}}}\n"
        "integrations:\n"
        "  - {id: ml, plugin: mqtt_load, settings: {subscribe: 'load/#',"
        " publish_topic: load/out/m1, interval_seconds: 1},"
        " connection: {resource: source}}\n"
        "  - {id: x1, plugin: mqtt_export, connection: {resource: out}}\n",
        encoding="utf-8",
    )


def _exported(broker):
    return {t: p for t, (p, _q) in broker.retained.items() if t.startswith("confluxius/sensor.")}


def test_end_to_end_values_status_will_and_reconnect(tmp_path):
    from net import free_port, wait_until
    from test_app import RecordingPlatform

    from confluxius.app import App
    from confluxius.simulator.mqtt import MqttBroker

    platform = RecordingPlatform(tmp_path)
    port = free_port()
    _e2e_config(platform, port)
    broker = MqttBroker(tick=[("load/tick", 0.05)])
    seen = {}

    async def scenario():
        await broker.start("127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: broker.retained.get("confluxius/status") == (b"online", 1))
            await wait_until(lambda: bool(_exported(broker)), timeout=10)
            seen["first"] = dict(_exported(broker))
            broker.drop_connections()

            def sent():
                [info] = [i for i in app.plugins.facts.status() if i.instance_id == "x1"]
                return dict(info.counters)

            await wait_until(
                lambda: (
                    broker.retained.get("confluxius/status") == (b"online", 1)
                    and app.resources.broker("out").connections >= 2
                    and sent().get("sent", 0) >= 2  # the snapshot after the reconnect is out
                ),
                timeout=10,
            )
            seen["counters"] = sent()
            app.request_stop()
            return await asyncio.wait_for(task, 60)
        finally:
            if not task.done():
                app.request_stop()
                await asyncio.wait_for(task, 60)
            await broker.close()

    assert asyncio.run(scenario()) == 0
    [(topic, payload)] = seen["first"].items()
    assert topic.endswith("_received") and payload.isdigit()
    assert seen["counters"]["sent"] >= 2  # first value, and the snapshot after the reconnect
    assert broker.retained["confluxius/status"] == (b"offline", 1)  # orderly stop


def test_end_to_end_without_status_topic_the_instance_reports_it(tmp_path):
    from net import free_port, wait_until
    from test_app import RecordingPlatform

    from confluxius.app import App
    from confluxius.simulator.mqtt import MqttBroker

    platform = RecordingPlatform(tmp_path)
    port = free_port()
    _e2e_config(platform, port, status_topic="")
    broker = MqttBroker()
    seen = {}

    def problem(app):
        infos = [i for i in app.plugins.facts.status() if i.instance_id == "x1"]
        return infos[0].problem if infos and infos[0].problem else None

    async def scenario():
        await broker.start("127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: app.plugins is not None and problem(app) is not None)
            found = problem(app)
            seen["problem"] = (found.code, dict(found.params))
            app.request_stop()
            return await asyncio.wait_for(task, 60)
        finally:
            if not task.done():
                app.request_stop()
                await asyncio.wait_for(task, 60)
            await broker.close()

    assert asyncio.run(scenario()) == 0
    assert seen["problem"] == ("status_topic_required", {"expected": "confluxius/status"})


def test_held_back_value_goes_out_once_its_device_is_registered():
    async def scenario():
        restored = view("sensor.x", 1, integration="")
        context = FakeContext({"exclude": {"integrations": ["other"]}}, snapshot=[restored])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        assert connection.published == []  # owner unknown: held back
        context.snapshot = [view("sensor.x", 1, integration="dev1")]
        context.feed.queue.put_nowait(view("sensor.y", 2, integration="dev1"))
        await settle()
        assert sorted(topics(connection)) == [
            ("confluxius/sensor.x", b"1"),
            ("confluxius/sensor.y", b"2"),
        ]
        await finish(task)

    asyncio.run(scenario())


def test_held_back_value_of_an_excluded_integration_stays_out():
    async def scenario():
        restored = view("sensor.x", 1, integration="")
        context = FakeContext({"exclude": {"integrations": ["shelly1"]}}, snapshot=[restored])
        connection = context.connection()
        _plugin, task = await running(context)
        connection.connect()
        await settle()
        context.snapshot = [view("sensor.x", 1, integration="shelly1")]
        context.feed.queue.put_nowait(view("sensor.y", 2, integration="shelly1"))
        await settle()
        assert connection.published == []
        await finish(task)

    asyncio.run(scenario())
