"""The plugin `mqtt_device` against a context and a broker connection the test drives. The
way through a real broker is in test_mqtt_device_end_to_end.py."""

import asyncio
import logging
from decimal import Decimal

import pytest

from confluxius.core.catalog import CatalogError, default_catalog
from confluxius.core.clock import FakeClock
from confluxius.integrations.homeassistant_mqtt.format import classes
from confluxius.integrations.mqtt_device.plugin import MqttDevice
from confluxius.plugin_api import CommunicationError, EntityInfo, Message, PluginError, Quality
from confluxius.plugin_api.schema import validate

LOST = (None, Quality.UNAVAILABLE)


class FakeSubscription:
    def __init__(self):
        self.queue = asyncio.Queue()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    def __aiter__(self):
        return self

    async def __anext__(self):
        return Message("t", await self.queue.get())


class FakeLink:
    def __init__(self):
        self.connections = 0
        self.connected = False
        self.changed = asyncio.Event()
        self.topics: dict[str, FakeSubscription] = {}
        self.asked: list[str] = []

    def _notify(self):
        changed, self.changed = self.changed, asyncio.Event()
        changed.set()

    def connect(self):
        self.connections += 1
        self.connected = True
        self._notify()

    def drop(self):
        self.connected = False
        self._notify()

    def send(self, topic, payload):
        self.topics[topic].queue.put_nowait(payload)

    def subscribe(self, topic):
        self.asked.append(topic)
        self.topics[topic] = FakeSubscription()
        return self.topics[topic]

    async def wait_connected(self, after=0):
        while not (self.connected and self.connections > after):
            await self.changed.wait()
        return self.connections

    async def wait_disconnected(self, connection):
        while self.connected and self.connections == connection:
            await self.changed.wait()


class FakeContext:
    def __init__(self, *values):
        settings, issues = validate(MqttDevice.settings_schema, {"values": list(values)})
        assert issues == [], issues
        self.settings = settings
        self.instance_id = "wp"
        self.log = logging.getLogger("test.mqtt_device")
        self.clock = FakeClock()
        self.link = FakeLink()
        self.devices = []
        self.history: dict[str, list[tuple]] = {}
        self._catalog = default_catalog()

    def connection(self):
        return self.link

    def check_entity(self, description):
        try:
            self._catalog.check(description)
        except CatalogError as error:
            return error.code
        return None

    def register_device(self, discovery):
        self.devices.append(discovery)

    def publish(self, device_key, point, value, *, quality=Quality.VALID):
        assert device_key == "wp"
        self.history.setdefault(point, []).append((value, quality))
        return True

    def monotonic(self):
        return self.clock.monotonic()

    async def sleep(self, seconds):
        await self.clock.sleep(seconds)

    def last(self, point):
        return self.history[point][-1]


def value(key, topic=None, **more):
    return {"key": key, "name": key.title(), "topic": topic or f"haus/{key}", **more}


def valid(item):
    return (item, Quality.VALID)


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


def run(body, *values):
    context = FakeContext(*values)
    plugin = MqttDevice()

    async def scenario():
        await plugin.setup(context)
        task = asyncio.ensure_future(plugin.run())
        await settle()
        try:
            await body(plugin, context, context.link)
            assert not task.done(), task.exception()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    return context


def test_values_are_unavailable_before_the_first_message():
    async def body(plugin, context, link):
        assert context.history == {"leistung": [LOST]}

    run(body, value("leistung"))


def test_a_message_becomes_a_value():
    async def body(plugin, context, link):
        link.connect()
        link.send("haus/leistung", b"1250")
        link.send("haus/modus", b'{"modus": "heizen"}')
        await settle()
        assert context.last("leistung") == valid(Decimal(1250))
        assert context.last("modus") == valid("heizen")

    context = run(
        body,
        value("leistung", unit="W"),
        value("modus", type="text", path="modus", unit="W"),
    )
    entities = {e.point: e for e in context.devices[0].entities}
    assert (entities["leistung"].entity_type, entities["leistung"].unit) == ("sensor", "W")
    assert (entities["modus"].entity_type, entities["modus"].unit) == ("text", None)
    assert entities["modus"].name_params_map == {"name": "Modus"}


def test_two_values_share_a_topic_and_one_may_fail():
    async def body(plugin, context, link):
        link.connect()
        link.send("haus/status", b'{"t": 1}')
        await settle()
        assert link.asked == ["haus/status"]
        assert context.last("t") == valid(Decimal(1))
        assert context.last("m") == LOST
        assert plugin.describe() == {"problems": {"m": "field_missing"}}
        await context.clock.advance(2)
        link.send("haus/status", b'{"t": 1, "m": 2}')
        await settle()
        assert context.last("m") == valid(Decimal(2))
        assert plugin.describe() == {"problems": {}}

    run(body, value("t", "haus/status", path="t"), value("m", "haus/status", path="m"))


def test_a_lost_connection_makes_all_values_unavailable():
    async def body(plugin, context, link):
        link.connect()
        link.send("haus/a", b"1")
        await settle()
        link.drop()
        await settle()
        assert context.last("a") == LOST

    run(body, value("a"))


def test_the_same_value_returns_after_a_reconnect():
    async def body(plugin, context, link):
        link.connect()
        link.send("haus/a", b"1")
        await settle()
        link.drop()
        await settle()
        link.connect()
        link.send("haus/a", b"1")
        await settle()
        assert context.last("a") == valid(Decimal(1))

    run(body, value("a"))


@pytest.mark.parametrize("watcher_first", [True, False])
def test_a_new_value_after_a_reconnect_comes_after_unavailable(watcher_first):
    """Whichever of the two tasks runs first, nothing goes from the old value to the new."""

    async def body(plugin, context, link):
        link.connect()
        link.send("haus/a", b"aus")
        await settle()
        if watcher_first:
            link.drop()
            await settle()
            link.connect()
            link.send("haus/a", b"heizen")
        else:
            link.send("haus/a", b"heizen")  # queued first: its task runs before the watcher
            link.drop()
            link.connect()
        await settle()
        states = context.history["a"]
        if not watcher_first:
            # unavailable and the new value in one step would hide the break from a rule
            assert states[-1] == LOST
            await context.clock.advance(1)
            await settle()
        assert states[-1] == valid("heizen")
        assert states[-2] == LOST
        assert valid("aus") in states

    run(body, value("a", type="text"))


def test_a_reason_does_not_outlive_its_connection():
    async def body(plugin, context, link):
        link.connect()
        link.send("haus/a", b"kaputt")
        await settle()
        assert plugin.describe()["problems"] == {"a": "not_a_number", "b": "unknown_entry"}
        link.drop()
        await settle()
        # what is wrong with the configuration stays
        assert plugin.describe()["problems"] == {"b": "unknown_entry"}

    run(body, value("a"), value("b", unit="bar"))


def test_nothing_is_published_while_the_broker_is_down():
    async def body(plugin, context, link):
        link.connect()
        await settle()
        link.send("haus/a", b"1")  # still in the buffer when the connection goes
        link.drop()
        await settle()
        assert context.history["a"][-1] == LOST
        assert valid(Decimal(1)) not in context.history["a"]

    run(body, value("a"))


def test_a_change_within_a_second_follows_when_the_second_is_over():
    async def body(plugin, context, link):
        link.connect()
        link.send("haus/a", b"1")
        await settle()
        link.send("haus/a", b"2")
        await settle()
        assert context.last("a") == valid(Decimal(1))
        await context.clock.advance(1.0)
        await settle()
        assert context.last("a") == valid(Decimal(2))

    run(body, value("a"))


def test_a_silent_value_turns_unavailable_after_its_timeout():
    async def body(plugin, context, link):
        link.connect()
        link.send("haus/a", b"1")
        await settle()
        await context.clock.advance(30)
        link.send("haus/a", b"1")  # the same again: it counts as a sign of life
        await settle()
        await context.clock.advance(59)
        await settle()
        assert context.last("a") == valid(Decimal(1))
        await context.clock.advance(1)
        await settle()
        assert context.last("a") == LOST

    run(body, value("a", timeout_minutes=1))


def test_an_unknown_unit_is_reported_and_the_other_values_run():
    async def body(plugin, context, link):
        link.connect()
        link.send("haus/b", b"2")
        await settle()
        assert context.last("b") == valid(Decimal(2))
        assert link.asked == ["haus/b"]
        assert set(plugin.describe()["problems"]) == {"a"}

    context = run(body, value("a", unit="bar"), value("b"))
    assert [e.point for e in context.devices[0].entities] == ["b"]


def test_duplicate_keys_are_refused():
    context = FakeContext(value("a"), value("a", "haus/other"))
    with pytest.raises(PluginError) as refused:
        asyncio.run(MqttDevice().setup(context))
    assert refused.value.code == "invalid_settings"


@pytest.mark.parametrize("topic", ["haus/+", "haus/#", ""])
def test_a_topic_filter_is_no_topic(topic):
    settings = {"values": [{"key": "a", "name": "A", "topic": topic}]}
    _, issues = validate(MqttDevice.settings_schema, settings)
    assert issues


def test_the_log_names_the_code_of_a_refused_subscription(caplog):
    caplog.set_level(logging.DEBUG)

    class Refusing(FakeLink):
        def subscribe(self, topic):
            self.asked.append(topic)

            class Refused(FakeSubscription):
                async def __anext__(self):
                    raise CommunicationError("subscription_refused")

            return Refused()

    context = FakeContext(value("a", "geheim/thema"))
    context.link = Refusing()
    plugin = MqttDevice()

    async def scenario():
        await plugin.setup(context)
        task = asyncio.ensure_future(plugin.run())
        await settle()
        assert plugin.describe()["problems"] == {"a": "subscription_refused"}
        await context.clock.advance(2)
        await settle()
        assert len(context.link.asked) == 1  # a refusal is not asked about at once again
        await context.clock.advance(60)
        await settle()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    assert "subscription_refused" in caplog.text
    assert "geheim" not in caplog.text
    assert len(context.link.asked) == 2


def test_a_text_value_gets_no_state_class():
    info = EntityInfo(
        entity_uid="u",
        entity_id="sensor.a",
        name="a",
        entity_type="text",
        measurement_class="other",
        unit=None,
        value_behavior="measurement",
        device=None,
        integration="wp",
        device_key="wp",
    )
    assert classes(info) == {}
