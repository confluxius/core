"""The watched devices of the running platform: their condition, and the loop over them."""

import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from confluxius.config.notifications import NotificationSettings, NtfyTarget, TelegramTarget
from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.health import Availability, BackoffPolicy, DeviceHealth
from confluxius.core.outages import Condition, OutageWatch, Watched
from confluxius.core.resources import ResourceError, ResourceKind, ResourceStatus
from confluxius.notification_runtime import Device, NotificationRuntime, PlatformFacts
from confluxius.notify_delivery import Delivery
from confluxius.notify_ntfy import SendError
from confluxius.notify_text import Message
from confluxius.plugin_api.contracts import PluginKind
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType, Flag, Quality
from confluxius.plugins.instances import InstanceState

UP, DOWN, QUIET, UNKNOWN, ABSENT = (
    Condition.UP,
    Condition.DOWN,
    Condition.QUIET,
    Condition.UNKNOWN,
    Condition.ABSENT,
)
START = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)


class World:
    """What `PlatformFacts` reads: one device `wr` on the bus `bus` with the address 1."""

    def __init__(self):
        self.clock = FakeClock(START)
        self.kind = ResourceKind.SERIAL
        self.status = ResourceStatus.OPEN
        self.state = InstanceState.RUNNING
        self.plugin_kind = PluginKind.DEVICE
        self.category = "inverter"
        self.health_of = DeviceHealth(self.clock, EventBus(), "bus", BackoffPolicy())
        self.known = {"bus"}
        self.device = SimpleNamespace(
            name="Wechselrichter Dach", device_key="k", manufacturer="", model=""
        )
        self.entities = []
        self.values = {}
        self.entries = {"wr": self.entry("wr")}
        self.language = "de"

    def entry(self, name, resource="bus", address=1, enabled=True, title=""):
        return {
            "id": name,
            "plugin": "growatt",
            "enabled": enabled,
            "title": title,
            "connection": {"resource": resource, "address": address},
        }

    # the resources
    def spec(self, resource):
        if resource not in self.known:
            raise ResourceError("unknown_resource")
        return SimpleNamespace(kind=self.kind)

    def status_of(self, resource):
        self.spec(resource)
        return self.status

    def health(self, resource):
        self.spec(resource)
        return self.health_of

    def facts(self):
        world = self
        host = SimpleNamespace(
            state_of=lambda i: world.state if i in world.entries else None,
            kind=lambda i: world.plugin_kind,
            category=lambda i: world.category,
            devices_of=lambda i: ("d",) if world.device else (),
        )
        registry = SimpleNamespace(
            device=lambda uid: world.device, entities=lambda uid: world.entities
        )
        return PlatformFacts(
            world.clock,
            host=host,
            resources=world,
            registry=registry,
            states=SimpleNamespace(get=lambda uid: world.values.get(uid)),
            entries=lambda: world.entries,
            language=lambda: world.language,
        )

    def condition(self):
        (found,) = self.facts().observe(["wr"])
        return found.condition

    def value(self, uid, value, unit, role="none"):
        description = EntityDescription(
            point=uid,
            name=uid,
            entity_type=EntityType.SENSOR,
            measurement_class="",
            role=role,
            unit=unit,
        )
        self.entities.append(SimpleNamespace(uid=uid, description=description, orphaned=False))
        measured = self.clock.utc_now()
        self.values[uid] = SimpleNamespace(
            value=value, measured_at=measured, quality=Quality.VALID, flags=frozenset()
        )

    def last_value(self):
        self.status = ResourceStatus.FAILED
        (found,) = self.facts().observe(["wr"])
        return found.last_value


def condition_of(facts):
    (found,) = facts.observe(["wr"])
    return found.condition


@pytest.fixture
def world():
    return World()


@pytest.mark.parametrize(
    ("availability", "condition"),
    [
        (Availability.ONLINE, UP),
        (Availability.OFFLINE, DOWN),
        (Availability.EXPECTED_OFFLINE, QUIET),
        (Availability.UNKNOWN, UNKNOWN),
    ],
)
def test_the_condition_follows_the_availability(world, availability, condition):
    world.health_of.set_availability("1", availability)
    assert world.condition() is condition


@pytest.mark.parametrize("state", [InstanceState.FAILED, InstanceState.RETRYING])
def test_an_instance_that_does_not_run_is_down(world, state):
    world.state = state
    world.health_of.set_availability("1", Availability.ONLINE)
    assert world.condition() is DOWN


@pytest.mark.parametrize(
    "state", [InstanceState.STARTING, InstanceState.REJECTED, InstanceState.CONFIG_INVALID]
)
def test_an_instance_that_starts_or_is_set_up_wrongly_says_nothing(world, state):
    world.state = state
    world.health_of.set_availability("1", Availability.OFFLINE)
    assert world.condition() is UNKNOWN


def test_a_stopped_or_unknown_instance_is_absent(world):
    world.state = InstanceState.STOPPED
    assert world.condition() is ABSENT
    assert [w.condition for w in world.facts().observe(["weg"])] == [ABSENT]


def test_a_failed_resource_is_down(world):
    world.status = ResourceStatus.FAILED
    assert world.condition() is DOWN


def test_a_rejected_resource_says_nothing(world):
    world.known.clear()
    assert world.condition() is UNKNOWN


def test_a_retrying_inverter_at_night_is_quiet(world):
    world.state = InstanceState.RETRYING
    world.status = ResourceStatus.FAILED
    world.health_of.expect_offline("1", lambda now: True)
    assert world.condition() is QUIET


@pytest.mark.parametrize("broken", ["resource", "instance"])
def test_an_inverter_that_answered_by_day_is_quiet_at_night(world, broken):
    """Its connection is refused: nothing tells the health that the last answer is old."""
    facts = world.facts()
    world.health_of.expect_offline("1", lambda now: True)
    world.health_of.record("1", True)
    if broken == "resource":
        world.status = ResourceStatus.FAILED
    else:
        world.state = InstanceState.RETRYING
    assert condition_of(facts) is QUIET
    world.status, world.state = ResourceStatus.OPEN, InstanceState.RUNNING
    assert condition_of(facts) is QUIET  # the connection is there again, the device is not
    world.health_of.expect_offline("1", None)
    world.status = ResourceStatus.FAILED
    assert condition_of(facts) is DOWN  # and is missed in the morning


@pytest.mark.parametrize("broken", ["resource", "instance"])
def test_only_an_answer_after_the_failure_is_a_return(world, broken):
    facts = world.facts()
    world.health_of.record("1", True)
    assert condition_of(facts) is UP
    if broken == "resource":
        world.status = ResourceStatus.FAILED
    else:
        world.state = InstanceState.RETRYING
    asyncio.run(world.clock.advance(5))
    assert condition_of(facts) is DOWN
    world.status, world.state = ResourceStatus.OPEN, InstanceState.RUNNING
    asyncio.run(world.clock.advance(5))
    assert condition_of(facts) is UNKNOWN
    world.health_of.record("1", True)
    assert condition_of(facts) is UP


def test_a_gateway_that_accepts_and_fails_again_and_again_is_reported(world):
    facts, watch, notices = world.facts(), OutageWatch(900), []
    world.health_of.record("1", True)
    for step in range(240):
        asyncio.run(world.clock.advance(5))
        world.status = ResourceStatus.OPEN if step % 3 else ResourceStatus.FAILED
        notices += watch.step(world.clock.monotonic(), facts.observe(["wr"]))
    assert [n.kind for n in notices] == ["down"]


def test_a_broker_that_is_connected_is_up_whatever_happened_before(world):
    world.kind = ResourceKind.MQTT
    facts = world.facts()
    world.health_of.set_availability("", Availability.ONLINE)
    world.state = InstanceState.RETRYING
    assert condition_of(facts) is DOWN
    world.state = InstanceState.RUNNING
    asyncio.run(world.clock.advance(5))
    assert condition_of(facts) is UP  # it is told once, at the connect


def test_a_meter_at_a_head_is_back_with_its_next_byte(world):
    world.kind = ResourceKind.SERIAL_STREAM
    facts = world.facts()
    world.health_of.set_availability("", Availability.ONLINE)
    world.state = InstanceState.RETRYING
    assert condition_of(facts) is DOWN
    world.state = InstanceState.RUNNING
    asyncio.run(world.clock.advance(5))
    assert condition_of(facts) is UNKNOWN
    world.health_of.set_availability("", Availability.ONLINE)
    assert condition_of(facts) is UP


def test_an_inverter_that_answers_at_night_is_up(world):
    world.health_of.expect_offline("1", lambda now: True)
    world.health_of.set_availability("1", Availability.ONLINE)
    assert world.condition() is UP


@pytest.mark.parametrize(
    "kind", [ResourceKind.SERIAL_STREAM, ResourceKind.MQTT, ResourceKind.MULTICAST]
)
def test_the_resource_stands_for_the_device(world, kind):
    world.kind = kind
    world.health_of.set_availability("", Availability.OFFLINE)
    assert world.condition() is DOWN


def multicast(world):
    """A meter on a multicast group on which something is sending."""
    world.kind = ResourceKind.MULTICAST
    world.value("import_power", 100, "W")
    world.value("frequency", 50, "Hz")
    world.health_of.set_availability("", Availability.ONLINE)


def test_a_multicast_device_that_sends_is_up(world):
    multicast(world)
    assert world.condition() is UP
    # one value that is missing or wrong is no outage
    world.values["frequency"].quality = Quality.UNAVAILABLE
    world.values["import_power"].quality = Quality.IMPLAUSIBLE
    assert world.condition() is UP


def test_a_silent_multicast_device_is_down_while_another_one_sends(world):
    multicast(world)
    for state in world.values.values():
        state.quality = Quality.UNAVAILABLE
    assert world.condition() is DOWN


def test_a_multicast_device_that_never_sent_is_down(world):
    multicast(world)
    world.device = None  # it registers with its first packet
    assert world.condition() is DOWN


def test_values_from_before_a_restart_do_not_count_as_sending(world):
    multicast(world)
    for state in world.values.values():
        state.quality, state.flags = Quality.STALE, frozenset({Flag.RESTORED})
    assert world.condition() is DOWN


def test_a_multicast_device_is_unknown_until_anything_arrives(world):
    world.kind = ResourceKind.MULTICAST
    world.device = None
    assert world.condition() is UNKNOWN


def test_devices_at_one_resource_share_the_group(world):
    world.entries["b"] = world.entry("b", address=2)
    assert {w.group for w in world.facts().observe(["wr", "b"])} == {"bus"}


def test_exports_services_and_computed_values_cannot_be_chosen(world):
    def chosen():
        return [d.instance for d in world.facts().devices()]

    assert chosen() == ["wr"]
    world.plugin_kind = PluginKind.EXPORT
    assert chosen() == []
    world.plugin_kind, world.category = PluginKind.DEVICE, "service"
    assert chosen() == []
    world.category = "meter"
    world.entries = {
        "aus": world.entry("aus", enabled=False),
        "rechnet": world.entry("rechnet", resource=""),
    }
    assert chosen() == []


def test_only_a_device_that_produces_solar_power_may_be_silent_at_night(world):
    assert world.facts().devices()[0].solar is False
    world.value("p", 1, "W", role="pv_production")
    assert world.facts().devices()[0].solar is True
    world.device = None  # it has not answered yet
    assert world.facts().devices()[0].solar is True
    world.category = "meter"
    assert world.facts().devices()[0].solar is False


def test_an_mqtt_device_is_limited(world):
    assert world.facts().devices() == [Device("wr", "Wechselrichter Dach", False)]
    world.kind = ResourceKind.MQTT
    assert world.facts().devices()[0].limited is True


def test_the_name_never_is_the_instance_id(world):
    world.device = None
    world.entries["wr"]["title"] = "Dach"
    assert world.facts().devices()[0].name == "Dach"
    world.entries["wr"]["title"] = ""
    assert world.facts().devices()[0].name == ""
    assert world.facts().observe(["wr"])[0].name == ""


@pytest.mark.parametrize(
    ("name", "key", "maker", "model", "told"),
    [
        ("EMH metering 00123456", "0a01454d480000123456", "EMH metering", "", "EMH metering"),
        ("wr", "wr", "Growatt", "MIC 3000", "Growatt MIC 3000"),  # a plugin without a profile
        ("192.168.1.5:502", "192.168.1.5:502", "", "", ""),
        ("shellyplus1-a8032ab1cdef", "A8032AB1CDEF", "Shelly", "Plus 1", "Shelly Plus 1"),
        ("Shelly Plus 1PM", "a8032ab1cdef", "Shelly", "", "Shelly Plus 1PM"),
        ("Keller", "a8032ab1cdef", "Shelly", "", "Keller"),
    ],
)
def test_a_message_names_no_serial_number_and_no_id(world, name, key, maker, model, told):
    world.device = SimpleNamespace(name=name, device_key=key, manufacturer=maker, model=model)
    facts = world.facts()
    assert facts.observe(["wr"])[0].name == told
    assert facts.devices()[0].name == name  # the page says it as the list of devices does
    world.entries["wr"]["title"] = "Zähler 00123456"  # what the person wrote is meant
    assert facts.observe(["wr"])[0].name == "Zähler 00123456"


@pytest.mark.parametrize(
    ("value", "unit", "language", "shown"),
    [
        (2310, "W", "de", "2.310 W"),
        (2310, "W", "en", "2,310 W"),
        (2.31, "kW", "de", "2,31 kW"),
        (0, "W", "de", "0 W"),
        (12345.678, "kWh", "de", "12.345,678 kWh"),
    ],
)
def test_the_last_value(world, value, unit, language, shown):
    world.language = language
    world.value("p", value, unit)
    assert world.last_value() == shown


def test_power_comes_before_a_meter_reading_and_old_values_are_left_out(world):
    assert world.last_value() is None
    world.value("e", 5, "kWh")
    world.value("p", 7, "W")
    assert world.last_value() == "7 W"
    world.value("p2", 1, "V")
    world.values["p"].measured_at -= timedelta(hours=2)
    assert world.last_value() is None


def test_one_device_that_cannot_be_read_does_not_stop_the_others(world, caplog):
    world.entries["b"] = world.entry("b")
    world.entries["wr"]["connection"] = None
    facts = world.facts()
    for _ in range(3):
        assert [w.condition for w in facts.observe(["wr", "b"])] == [UNKNOWN, UNKNOWN]
    assert len(caplog.records) == 1
    assert "wr" not in caplog.text.replace("TypeError", "")


# --- the loop ---


class FakeFacts:
    def __init__(self):
        self.conditions = {"a": UP, "b": UP}
        self.names = {"a": "Dach", "b": "Zähler"}
        self.page_name = None
        self.error = None

    def devices(self):
        return [Device(i, self.page_name or self.names[i], False) for i in self.conditions]

    def observe(self, instances):
        if self.error is not None:
            raise self.error
        return [
            Watched(i, self.names[i], i, self.conditions[i], None)
            for i in instances
            if i in self.conditions
        ]

    def levels(self):
        return []


class Sender:
    def __init__(self):
        self.sent = []
        self.failing = False

    async def send(self, target, message):
        if self.failing:
            raise SendError("notifications_busy", True)
        where = target.chat_name if isinstance(target, TelegramTarget) else target.topic
        self.sent.append((where, message.title))


def settings(**over):
    base = NotificationSettings(True, 15, frozenset({"a"}), NtfyTarget("https://ntfy.sh", "thema"))
    return replace(base, **over)


@pytest.fixture(autouse=True)
def writes_at_once(monkeypatch):
    """The fake clock does not wait for a thread."""

    async def inline(function, *args):
        return function(*args)

    monkeypatch.setattr("confluxius.notify_delivery.asyncio.to_thread", inline)


def loop(tmp_path, scenario, name="Dach", first=UP, page_name=None, **over):
    async def main():
        clock, facts, sender = FakeClock(START), FakeFacts(), Sender()
        facts.names["a"], facts.page_name = name, page_name
        facts.conditions["a"] = first
        runtime = NotificationRuntime(
            clock,
            facts,
            lambda target: Delivery(
                clock,
                sender,
                tmp_path / "notifications.json",
                target=target,
                compose=lambda kind, n: Message(f"{kind} {'+'.join(n.names)}", ""),
            ),
            settings(**over),
            fallback_name=lambda: "Gerät",
        )
        tasks = [asyncio.create_task(runtime.run()), asyncio.create_task(runtime.deliver())]
        try:
            await clock.advance(0)
            return await scenario(runtime, clock, facts, sender)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    return asyncio.run(main())


def test_an_outage_and_its_end_are_sent(tmp_path):
    async def scenario(runtime, clock, facts, sender):
        facts.conditions["a"] = facts.conditions["b"] = DOWN
        await clock.advance(890)
        assert [(o.name, o.reported) for o in runtime.open()] == [("Dach", False)]
        assert sender.sent == []
        await clock.advance(20)
        facts.conditions["a"] = UP
        await clock.advance(10)
        assert sender.sent == [("thema", "down Dach"), ("thema", "up Dach")]
        assert runtime.open() == []

    loop(tmp_path, scenario)


def test_nothing_happens_while_it_is_off(tmp_path):
    async def scenario(runtime, clock, facts, sender):
        facts.conditions["a"] = DOWN
        await clock.advance(2000)
        assert (sender.sent, runtime.open()) == ([], [])

    loop(tmp_path, scenario, enabled=False)


def test_switching_off_forgets_the_outages(tmp_path):
    async def scenario(runtime, clock, facts, sender):
        facts.conditions["a"] = DOWN
        await clock.advance(1000)
        runtime.apply(settings(enabled=False))
        assert runtime.open() == []
        runtime.apply(settings())
        facts.conditions["a"] = UP
        await clock.advance(100)
        assert len(sender.sent) == 1

    loop(tmp_path, scenario)


def test_a_device_that_is_no_longer_ticked_ends_without_a_message(tmp_path):
    async def scenario(runtime, clock, facts, sender):
        facts.conditions["a"] = DOWN
        await clock.advance(1000)
        runtime.apply(settings(devices=frozenset({"b"})))
        assert runtime.open() == []
        await clock.advance(100)
        facts.conditions["a"] = UP
        runtime.apply(settings())
        await clock.advance(100)
        assert len(sender.sent) == 1

    loop(tmp_path, scenario)


def test_new_settings_apply_at_once(tmp_path):
    async def scenario(runtime, clock, facts, sender):
        facts.conditions["a"] = DOWN
        await clock.advance(400)
        runtime.apply(settings(after_minutes=5, target=NtfyTarget("https://ntfy.sh", "neu")))
        await clock.advance(10)
        assert sender.sent == [("neu", "down Dach")]

    loop(tmp_path, scenario)


def test_a_restart_during_an_outage(tmp_path):
    async def before(runtime, clock, facts, sender):
        facts.conditions["a"] = DOWN
        await clock.advance(1000)
        assert len(sender.sent) == 1

    async def after(runtime, clock, facts, sender):
        await clock.advance(2000)
        assert sender.sent == []
        facts.conditions["a"] = UP
        await clock.advance(10)
        assert sender.sent == [("thema", "up Dach")]

    loop(tmp_path, before)
    loop(tmp_path, after, name="", first=DOWN)  # the plugin has not registered its device yet


def test_a_device_without_a_name(tmp_path):
    async def scenario(runtime, clock, facts, sender):
        facts.conditions["a"] = DOWN
        await clock.advance(1000)
        assert sender.sent == [("thema", "down Gerät")]
        assert runtime.devices()[0].name == "Gerät"

    loop(tmp_path, scenario, name="")


def test_an_error_of_the_loop_is_logged_once_and_it_goes_on(tmp_path, caplog):
    caplog.set_level(logging.ERROR)

    async def scenario(runtime, clock, facts, sender):
        facts.error = RuntimeError("192.168.1.5")
        await clock.advance(60)
        facts.error = None
        facts.conditions["a"] = DOWN
        await clock.advance(1000)
        assert len(sender.sent) == 1

    loop(tmp_path, scenario)
    assert [r.getMessage() for r in caplog.records] == ["watching the devices failed: RuntimeError"]


def test_a_stopping_platform_is_no_outage(tmp_path):
    async def scenario(runtime, clock, facts, sender):
        facts.conditions["a"] = DOWN
        await clock.advance(890)
        runtime.freeze()
        await clock.advance(100)
        assert sender.sent == []

    loop(tmp_path, scenario)


def test_the_name_on_the_page_does_not_get_into_a_message(tmp_path):
    async def scenario(runtime, clock, facts, sender):
        runtime.devices()  # the page is open
        facts.names["a"] = ""
        facts.conditions["a"] = DOWN
        await clock.advance(1000)
        assert sender.sent == [("thema", "down Gerät")]

    loop(tmp_path, scenario, name="", page_name="EMH 00123456")


def test_an_outage_its_end_and_the_delivery_are_logged(tmp_path, caplog):
    """Who looks into the log sees what was found and what went out, never the topic."""

    async def scenario(runtime, clock, facts, sender):
        facts.conditions["a"] = DOWN
        await clock.advance(910)
        facts.conditions["a"] = UP
        await clock.advance(10)

    with caplog.at_level(logging.INFO, logger="confluxius"):
        loop(tmp_path, scenario)
    lines = [r.getMessage() for r in caplog.records if r.name.startswith("confluxius.notif")]
    assert lines == [
        "device a does not answer: a notification is queued",
        "notification delivered: outage of a",
        "device a answers again: a notification is queued",
        "notification delivered: return of a",
    ]
    assert "thema" not in caplog.text


def test_switching_on_and_off_is_logged(tmp_path, caplog):
    async def scenario(runtime, clock, facts, sender):
        runtime.apply(settings(enabled=False))
        runtime.apply(settings(enabled=False, after_minutes=5))
        runtime.apply(settings())

    with caplog.at_level(logging.INFO, logger="confluxius"):
        loop(tmp_path, scenario)
    lines = [r.getMessage() for r in caplog.records if r.name.startswith("confluxius.notif")]
    assert lines == ["notifications switched off", "notifications switched on"]


def test_a_waiting_message_goes_the_new_way(tmp_path):
    """After switching to Telegram, what waits goes over Telegram, and the old failure is gone."""

    async def scenario(runtime, clock, facts, sender):
        sender.failing = True
        facts.conditions["a"] = DOWN
        await clock.advance(910)
        assert runtime.status().problem == "notifications_busy"
        sender.failing = False
        telegram = TelegramTarget("1:" + "a" * 30, "7", "Stefan")
        runtime.apply(settings(channel="telegram", telegram=telegram))
        assert runtime.status().problem is None
        await clock.advance(1)
        assert sender.sent == [("Stefan", "down Dach")]

    loop(tmp_path, scenario)


def test_a_new_name_of_the_chat_is_no_new_way(tmp_path):
    """Only the shown name changes: the failure and its wait stay."""

    async def scenario(runtime, clock, facts, sender):
        telegram = TelegramTarget("1:" + "a" * 30, "7", "Stefan")
        runtime.apply(settings(channel="telegram", telegram=telegram))
        sender.failing = True
        facts.conditions["a"] = DOWN
        await clock.advance(910)
        assert runtime.status().problem == "notifications_busy"
        runtime.apply(settings(channel="telegram", telegram=replace(telegram, chat_name="Ich")))
        assert runtime.status().problem == "notifications_busy"

    loop(tmp_path, scenario)
