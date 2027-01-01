"""The plugin: values of a group, pauses, the level over a restart."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.events import StateChanged
from confluxius.core.registry import Registry, device_uid, entity_uid
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.integrations.battery_group.plugin import BatteryGroup
from confluxius.plugin_api import (
    Discovery,
    EntityDescription,
    EntityType,
    PluginError,
    PluginKind,
    Quality,
)
from confluxius.plugin_api.schema import validate
from confluxius.plugins.context import HostContext
from confluxius.plugins.contract import check_plugin, errors
from confluxius.plugins.source_watch import SourceGraph

T0 = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
MINUTE = 60


def uid(device, point):
    return entity_uid("akku", device, point)


SHUNT = uid("shunt", "soc")


def member(device, **more):
    return {
        "soc": uid(device, "soc"),
        "remaining": uid(device, "capacity_remaining"),
        "capacity": uid(device, "capacity"),
        **more,
    }


def described(point, measurement_class="other", unit=None):
    return EntityDescription(
        point=point,
        name=point,
        entity_type=EntityType.SENSOR,
        measurement_class=measurement_class,
        unit=unit,
    )


class Memory:
    """Like `InstanceMemory`, without the file and its thread: time stands still here."""

    def __init__(self):
        self.kept = {}
        self.writes = 0

    def get(self, instance):
        return self.kept.get(instance, {})

    async def put(self, instance, data):
        self.kept[instance] = dict(data)
        self.writes += 1


class World:
    def __init__(self, power_unit="W"):
        self.clock = FakeClock(T0)
        self.bus = EventBus()
        self.selector = SourceSelector(self.clock, self.bus, hold_seconds=60)
        self.states = StateManager(self.clock, self.bus, observer=self.selector.observe)
        self.registry = Registry(default_catalog())
        self.graph = SourceGraph(self.registry)
        self.events = self.bus.subscribe(StateChanged, name="test", maxsize=100_000)
        self.memory = Memory()
        self.akku = self.context("akku", "akku", PluginKind.DEVICE, {})
        for device in ("a", "b", "c", "d", "shunt"):
            points = [described("soc", "battery_level", "%")]
            points += [described("capacity_remaining"), described("capacity")]
            points += [described("power", "power", power_unit)]
            self.akku.register_device(
                Discovery(device_key=device, name=device, entities=tuple(points))
            )
        self.running = []

    def context(self, instance, plugin, kind, settings, **more):
        return HostContext(
            instance_id=instance,
            plugin_id=plugin,
            settings=settings,
            profiles=(),
            kind=kind,
            clock=self.clock,
            bus=self.bus,
            registry=self.registry,
            states=self.states,
            sources=self.selector,
            source_graph=self.graph,
            memory=self.memory,
            **more,
        )

    async def start(self, **settings):
        given = {"batteries": [member(d) for d in "abcd"], "reference": SHUNT, **settings}
        checked, issues = validate(BatteryGroup.settings_schema, given)
        assert issues == []
        context = self.context(
            "bank", "battery_group", PluginKind.SERVICE, checked, reads_values=True
        )
        plugin = BatteryGroup()
        await plugin.setup(context)
        self.running.append((asyncio.create_task(plugin.run()), context))
        await self.clock.advance(0)
        return plugin

    async def stop(self):
        while self.running:
            task, context = self.running.pop()
            context.close()
            await asyncio.wait_for(task, 1)

    def send(self, device, soc, remaining=None, capacity=100):
        self.akku.publish(device, "soc", D(soc))
        if remaining is not None:
            self.akku.publish(device, "capacity_remaining", D(remaining))
            self.akku.publish(device, "capacity", D(capacity))

    def send_all(self, shunt=81, silent=""):
        """272 of 400 Ah: 68 %."""
        for device, rest in zip("abcd", (70, 68, 67, 67), strict=True):
            if device not in silent:
                self.send(device, rest, rest)
        if shunt is not None:
            self.send("shunt", shunt)

    async def minutes(self, count, **more):
        for _ in range(count):
            await self.clock.advance(MINUTE)
            self.send_all(**more)
            await self.clock.advance(0)

    def state(self, point):
        return self.states.get(entity_uid("battery_group", "bank", point))

    def value(self, point):
        state = self.state(point)
        return state.value if state is not None and state.quality is Quality.VALID else None


def play(body, **more):
    async def scenario():
        world = World(**more)
        try:
            await body(world)
        finally:
            await world.stop()

    asyncio.run(scenario())


def test_values_of_the_group():
    async def body(world):
        world.send_all()
        await world.start()
        found = {p: world.value(p) for p in ("soc", "remaining", "capacity", "deviation", "level")}
        assert found == {
            "soc": D(68),
            "remaining": D(272),
            "capacity": D(400),
            "deviation": D(13),
            "level": "ok",
        }
        assert world.state("soc").measured_at == T0

    play(body)


def test_without_reference():
    async def body(world):
        world.send_all(shunt=None)
        plugin = await world.start(reference="")
        assert world.value("soc") == 68
        points = {
            e.description.point
            for e in world.registry.entities(device_uid("battery_group", "bank"))
        }
        assert points == {"soc", "remaining", "capacity", "power"}
        assert plugin.describe()["reference"] is None

    play(body)


def test_a_silent_battery_pauses_by_itself():
    async def body(world):
        world.send_all()
        plugin = await world.start()
        await world.minutes(4, silent="b")
        assert world.value("soc") == 68
        await world.clock.advance(MINUTE)
        assert world.value("soc") == 68  # exactly five minutes
        await world.clock.advance(1)
        assert world.value("soc") is None and world.value("deviation") is None
        assert world.value("remaining") is None and world.value("level") == "ok"
        assert plugin.describe()["gaps"] == [{"source": uid("b", "soc"), "gap": "old"}]

    play(body)


def test_a_silent_shunt_leaves_the_group():
    async def body(world):
        world.send_all()
        plugin = await world.start()
        await world.minutes(6, shunt=None)
        assert (world.value("soc"), world.value("deviation")) == (D(68), None)
        assert plugin.describe()["gaps"] == [{"source": SHUNT, "gap": "old"}]
        assert plugin.describe()["reference"] is None

    play(body)


def test_warning_comes_without_a_new_value_at_that_moment():
    async def body(world):
        world.send_all()
        await world.start()
        await world.minutes(29)
        await world.clock.advance(30)
        world.send_all()
        await world.clock.advance(29)
        assert world.value("level") == "ok"
        await world.clock.advance(1)
        assert world.value("level") == "warning"
        assert world.state("level").measured_at == T0 + timedelta(minutes=30)

    play(body)


def test_removed_battery():
    async def body(world):
        world.send_all()
        plugin = await world.start()
        world.registry.orphan_device(device_uid("akku", "b"))
        await world.clock.advance(1)
        assert plugin.describe()["gaps"] == [{"source": uid("b", "soc"), "gap": "missing"}]
        assert world.value("soc") is None
        await world.minutes(40)
        assert world.value("level") == "ok"

    play(body)


def test_level_survives_a_restart():
    async def body(world):
        world.send_all()
        plugin = await world.start()
        await world.minutes(31)
        before = plugin.describe()
        assert before["level"] == "warning"
        await world.stop()
        plugin = await world.start()
        assert plugin.describe()["level_since"] == before["level_since"]
        assert world.value("level") == "warning"
        world.send_all(shunt=70)
        await world.clock.advance(0)
        assert world.value("level") == "ok"

    play(body)


def test_another_setup_starts_at_ok():
    async def body(world):
        world.send_all()
        first = await world.start()
        await world.minutes(31)
        setup = first.describe()["setup"]
        await world.stop()
        limits = await world.start(hint=6, warning=9)
        assert (limits.describe()["level"], limits.describe()["setup"]) == ("warning", setup)
        await world.stop()
        other = await world.start(batteries=[member(d) for d in "abc"])
        assert other.describe()["level"] == "ok" and other.describe()["setup"] != setup
        await world.stop()
        again = await world.start()  # the first one again: what was before is over
        assert again.describe()["level"] == "ok"

    play(body)


def test_clock_jump():
    async def body(world):
        world.send_all()
        await world.start()
        await world.minutes(20)
        world.clock._utc += timedelta(hours=3)
        await world.clock.advance(MINUTE)
        assert world.value("soc") is None and world.value("level") == "ok"
        await world.minutes(30)
        assert world.value("level") == "ok"
        await world.minutes(1)
        assert world.value("level") == "warning"

    play(body)


def test_publishes_only_changes():
    async def body(world):
        world.send_all()
        await world.start()
        world.events.drain()
        await world.clock.advance(4 * MINUTE)
        assert world.events.drain() == []
        assert world.memory.writes == 0  # nothing worth keeping yet

    play(body)


def test_nothing_is_said_before_the_first_result():
    async def body(world):
        checked, _ = validate(BatteryGroup.settings_schema, {"batteries": [member("a")]})
        plugin = BatteryGroup()
        await plugin.setup(
            world.context("bank", "battery_group", PluginKind.SERVICE, checked, reads_values=True)
        )
        assert plugin.describe() == {}

    play(body)


@pytest.mark.parametrize(
    "settings",
    [
        {"clear": 5}, {"hint": 10}, {"clear": 12}, {"batteries": []},
        {"batteries": [member("a"), member("a")]},
        {"batteries": [member("a", capacity="", capacity_ah=None)]},
        {"reference": uid("a", "soc")},
    ],
)  # fmt: skip
def test_settings_that_make_no_sense_are_refused(settings):
    async def body(world):
        with pytest.raises(PluginError) as refused:
            await world.start(**settings)
        assert refused.value.code == "invalid_settings"

    play(body)


def with_power(devices="abcd"):
    return [member(d, power=uid(d, "power")) for d in devices]


def test_the_power_of_the_group():
    async def body(world):
        world.send_all()
        for device, watts in zip("abcd", (200, 210, 190, 250), strict=True):
            world.akku.publish(device, "power", D(watts))
        plugin = await world.start(batteries=with_power())
        assert world.value("power") == 850
        assert world.state("power").measured_at == T0
        description = world.registry.entity(world.state("power").entity_uid).description
        assert (description.sign_convention, description.role) == ("positive_charge", "none")
        world.akku.publish("b", "power", None, quality=Quality.UNAVAILABLE)
        await world.clock.advance(0)
        assert (world.value("power"), world.value("soc")) == (None, D(68))
        assert plugin.describe()["gaps"] == []

    play(body)


def test_kilowatts_count_as_watts():
    async def body(world):
        world.send_all()
        world.akku.publish("a", "power", D("0.2"))
        await world.start(batteries=with_power("a"))
        assert world.value("power") == 200

    play(body, power_unit="kW")


def test_an_old_power_goes_by_itself():
    async def body(world):
        world.send_all()
        for device in "abcd":
            world.akku.publish(device, "power", D(100))
        await world.start(batteries=with_power())
        await world.minutes(5)
        assert world.value("power") == 400
        await world.clock.advance(1)
        assert (world.value("power"), world.value("soc")) == (None, D(68))

    play(body)


def test_without_the_sources_of_the_power():
    async def body(world):
        world.send_all()
        await world.start()  # as saved before there was a power
        assert (world.value("soc"), world.value("power")) == (D(68), None)
        assert world.state("power").quality is Quality.UNAVAILABLE

    play(body)


def test_adding_the_power_keeps_the_level():
    async def body(world):
        world.send_all()
        await world.start()
        await world.minutes(31)
        assert world.value("level") == "warning"
        await world.stop()
        plugin = await world.start(batteries=with_power())
        assert plugin.describe()["level"] == "warning"

    play(body)


def test_the_plugin_passes_the_contract_kit():
    assert errors(check_plugin(Path(__file__).resolve().parents[1])) == []
