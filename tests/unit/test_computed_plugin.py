"""The bundled plugin `computed`: values calculated from the values of other devices."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

from confluxius.app import entity_namer
from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.events import StateChanged
from confluxius.core.registry import EntityOverrides, Registry, device_uid, entity_uid
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.i18n import Translator
from confluxius.integrations.computed import values as rules
from confluxius.integrations.computed.plugin import ComputedValues
from confluxius.plugin_api import (
    Discovery,
    EntityDescription,
    EntityType,
    Flag,
    PluginError,
    PluginKind,
    Quality,
)
from confluxius.plugin_api.schema import validate
from confluxius.plugins.context import HostContext
from confluxius.plugins.contract import check_plugin, errors
from confluxius.plugins.problems import CONFIGURATION_CODES
from confluxius.plugins.source_watch import SourceGraph

T0 = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
DIRECTORY = Path(__file__).resolve().parents[2] / "src" / "confluxius" / "integrations" / "computed"


def source(point):
    return entity_uid("meter", "src", point)


def target(key, instance="calc"):
    return entity_uid("computed", instance, key)


def value(key, formula, inputs, **more):
    """`inputs`: name -> source uid, or -> (source uid, replacement)."""
    entries = []
    for name, used in inputs.items():
        if isinstance(used, tuple):
            entries.append({"name": name, "source": used[0], "replacement": used[1]})
        else:
            entries.append({"name": name, "source": used})
    return {
        "key": key,
        "name": more.pop("name", key.title()),
        "formula": formula,
        "inputs": entries,
        "measurement_class": "power",
        "unit": "W",
        **more,
    }


def counter(key, formula, inputs, **more):
    return value(
        key,
        formula,
        inputs,
        measurement_class="energy",
        unit="Wh",
        value_behavior="total_increasing",
        **more,
    )


class World:
    def __init__(self, points=("a", "b", "c")):
        self.clock = FakeClock(T0)
        self.bus = EventBus()
        self.selector = SourceSelector(self.clock, self.bus, hold_seconds=60)
        self.states = StateManager(self.clock, self.bus, observer=self.selector.observe)
        self.registry = Registry(default_catalog())
        self.graph = SourceGraph(self.registry)
        self.events = self.bus.subscribe(StateChanged, name="test", maxsize=10_000)
        self.source = self.context("src", "meter", PluginKind.DEVICE)
        self.source.register_device(
            Discovery(
                device_key="src",
                name="Meter",
                entities=tuple(
                    EntityDescription(
                        point=point,
                        name=point,
                        entity_type=EntityType.SENSOR,
                        measurement_class="power",
                        unit="W",
                    )
                    for point in points
                ),
            )
        )
        self.tasks = []

    def add_counters(self):
        """A second source device: daily counters `day1`, `day2`, lifetime `life1`, `life2`."""
        self.counters = self.context("cnt", "meter", PluginKind.DEVICE)
        self.counters.register_device(
            Discovery(
                device_key="cnt",
                name="Counters",
                entities=tuple(
                    EntityDescription(
                        point=point,
                        name=point,
                        entity_type=EntityType.SENSOR,
                        measurement_class="energy",
                        unit="Wh",
                        value_behavior=behavior,
                    )
                    for point, behavior in (
                        ("day1", "total_resetting"),
                        ("day2", "total_resetting"),
                        ("life1", "total_increasing"),
                        ("life2", "total_increasing"),
                    )
                ),
            )
        )

    async def count(self, point, number, **more):
        value = None if number is None else D(number)
        self.counters.publish("cnt", point, value, **more)
        await self.settle()

    def context(self, instance, plugin, kind, settings=None, **more):
        return HostContext(
            instance_id=instance,
            plugin_id=plugin,
            settings=settings or {},
            profiles=(),
            kind=kind,
            clock=self.clock,
            bus=self.bus,
            registry=self.registry,
            states=self.states,
            sources=self.selector,
            source_graph=self.graph,
            **more,
        )

    async def start(self, entries, instance="calc"):
        settings, issues = validate(ComputedValues.settings_schema, {"values": entries})
        assert issues == []
        context = self.context(
            instance, "computed", PluginKind.SERVICE, settings, reads_values=True
        )
        plugin = ComputedValues()
        await plugin.setup(context)
        self.tasks.append(asyncio.create_task(plugin.run()))
        await self.settle()
        return plugin, context

    async def settle(self):
        for _ in range(100):
            await asyncio.sleep(0)

    async def send(self, point, number, **more):
        self.source.publish("src", point, None if number is None else D(number), **more)
        await self.settle()

    def state(self, key, instance="calc"):
        return self.states.get(target(key, instance))

    def result(self, key, instance="calc"):
        state = self.state(key, instance)
        return state.value if state.quality is Quality.VALID else str(state.quality)

    def history(self, key, instance="calc"):
        """Every state of the target since the last call."""
        uid = target(key, instance)
        return [e.state for e in self.events.drain() if e.state.entity_uid == uid]


def play(body, **world):
    async def main():
        made = World(**world)
        try:
            await body(made)
            for task in made.tasks:
                assert not task.done() or task.exception() is None
        finally:
            for task in made.tasks:
                task.cancel()

    asyncio.run(main())


def test_two_sources_are_summed_and_follow_changes():
    async def body(world):
        await world.send("a", 1250, measured_at=T0)
        await world.send("b", 980, measured_at=T0 + timedelta(seconds=5))
        inputs = {"wr1": source("a"), "wr2": source("b")}
        await world.start([value("gesamt", "sum(wr1, wr2) / 1000", inputs, unit="kW")])

        assert world.result("gesamt") == D("2.23")
        assert world.state("gesamt").measured_at == T0 + timedelta(seconds=5)
        assert world.registry.entity(target("gesamt")).description.unit == "kW"

        await world.send("a", 2000, measured_at=T0 + timedelta(seconds=10))
        assert world.result("gesamt") == D("2.98")
        assert world.state("gesamt").measured_at == T0 + timedelta(seconds=10)
        assert world.state("gesamt").flags == frozenset()

    play(body)


def test_a_signed_value_splits_into_import_and_export():
    async def body(world):
        await world.start(
            [
                value("einspeisung", "max(a, 0)", {"a": source("a")}),
                value("bezug", "max(-a, 0)", {"a": source("a")}),
            ]
        )
        await world.send("a", -300)
        assert (world.result("einspeisung"), world.result("bezug")) == (D(0), D(300))
        await world.send("a", 800)
        assert (world.result("einspeisung"), world.result("bezug")) == (D(800), D(0))

    play(body)


def test_a_missing_source_makes_the_value_unavailable_and_it_comes_back():
    async def body(world):
        await world.start([value("v", "a + b", {"a": source("a"), "b": source("b")})])
        assert world.result("v") == "unavailable"
        await world.send("a", 1)
        await world.send("b", 2)
        assert world.result("v") == D(3)
        await world.send("b", 2, quality=Quality.UNAVAILABLE)
        assert world.result("v") == "unavailable"
        assert world.state("v").value is None
        await world.send("b", 4)
        assert world.result("v") == D(5)

    play(body)


def test_a_replacement_or_sum_marks_the_result_substituted_and_the_mark_goes_again():
    async def body(world):
        await world.start(
            [
                value("replaced", "a + b", {"a": source("a"), "b": (source("b"), 0)}),
                value("summed", "sum(a, b)", {"a": source("a"), "b": source("b")}),
            ]
        )
        assert world.result("replaced") == "unavailable"  # no real input at all
        assert world.result("summed") == "unavailable"
        await world.send("a", 7)
        for key in ("replaced", "summed"):
            assert world.result(key) == D(7)
            assert world.state(key).flags == frozenset({Flag.SUBSTITUTED})
        await world.send("b", 0)  # the same number, but nothing stands in any more
        for key in ("replaced", "summed"):
            assert world.result(key) == D(7)
            assert world.state(key).flags == frozenset()

    play(body)


def test_a_counter_ignores_replacement_and_sum_stays_strict():
    async def body(world):
        plugin, _ = await world.start(
            [
                counter("summed", "sum(a, b)", {"a": source("a"), "b": source("b")}),
                counter("replaced", "a + b", {"a": source("a"), "b": (source("b"), 0)}),
            ]
        )
        await world.send("a", 5000)
        assert world.result("summed") == "unavailable"
        assert world.result("replaced") == "unavailable"
        await world.send("b", 3000)
        assert world.result("summed") == D(8000)
        assert world.result("replaced") == D(8000)
        world.history("summed")
        await world.send("b", None, quality=Quality.UNAVAILABLE)
        assert [s.value for s in world.history("summed")] == [None]  # never 5000
        assert plugin.describe() == {"problems": {"replaced": "counter_replacement"}}

    play(body)


def test_a_chain_in_one_device_settles():
    async def body(world):
        # `b` is listed first: the order of the settings must not matter
        await world.start(
            [
                value("b", "x * 2", {"x": target("a")}),
                value("a", "s + 1", {"s": source("a")}),
            ]
        )
        await world.send("a", 1)
        assert (world.result("a"), world.result("b")) == (D(2), D(4))
        world.events.drain()
        await world.send("a", 5)
        changed = [e.state.entity_uid for e in world.events.drain()]
        assert changed == [source("a"), target("a"), target("b")]
        await world.settle()
        assert world.events.drain() == []

    play(body)


def test_a_cycle_is_unavailable_and_publishes_once():
    async def body(world):
        await world.send("a", 1)
        plugin, _ = await world.start(
            [value("self", "x + s", {"x": target("self"), "s": source("a")})]
        )
        assert world.result("self") == "unavailable"
        assert plugin.describe() == {"problems": {"self": "cycle"}}
        assert len(world.history("self")) == 1

        first, _ = await world.start(
            [value("x", "sum(y, s)", {"y": target("y", "two"), "s": source("a")})], "one"
        )
        assert world.result("x", "one") == D(1)  # the other half does not exist yet
        second, _ = await world.start([value("y", "x + 1", {"x": target("x", "one")})], "two")
        await world.send("a", 2)
        assert world.result("x", "one") == "unavailable"
        assert world.result("y", "two") == "unavailable"
        assert first.describe() == {"problems": {"x": "cycle"}}
        assert second.describe() == {"problems": {"y": "cycle"}}
        world.events.drain()
        await world.settle()
        assert world.events.drain() == []

    play(body)


def test_a_cycle_ends_when_the_other_instance_ends():
    async def body(world):
        await world.send("a", 1)
        first, _ = await world.start(
            [value("x", "sum(y, s)", {"y": target("y", "two"), "s": source("a")})], "one"
        )
        _, context = await world.start([value("y", "x + 1", {"x": target("x", "one")})], "two")
        assert world.result("x", "one") == "unavailable"
        world.tasks.pop().cancel()
        context.close()
        await world.settle()
        assert world.result("x", "one") == D(1)
        assert first.describe() == {"problems": {}}

    play(body)


def test_one_read_of_two_points_gives_no_mixed_result():
    async def body(world):
        await world.send("a", 1000)
        await world.send("b", 1000)
        await world.start([value("v", "a + b", {"a": source("a"), "b": source("b")})])
        world.history("v")
        world.source.publish("src", "a", D(0))  # one telegram: no pause in between
        world.source.publish("src", "b", D(2000))
        await world.settle()
        assert world.history("v") == []  # still 2000
        world.source.publish("src", "a", D(500))
        world.source.publish("src", "b", D(2500))
        await world.settle()
        assert [s.value for s in world.history("v")] == [D(3000)]

    play(body)


def test_an_untaken_branch_does_not_fail():
    async def body(world):
        await world.start(
            [value("q", "if(b != 0, a / b, 0)", {"a": source("a"), "b": source("b")})]
        )
        await world.send("a", 1)
        await world.send("b", 0)
        assert world.result("q") == D(0)

    play(body)


@pytest.mark.parametrize(
    ("faulty", "code", "registered"),
    [
        (value("bad", "a +", {"a": source("a")}), "formula_invalid", True),
        (value("bad", "a + z", {"a": source("a")}), "unknown_name", True),
        (
            {
                **value("bad", "a", {"a": source("a")}),
                "inputs": [
                    {"name": "a", "source": source("a")},
                    {"name": "a", "source": source("b")},
                ],
            },
            "duplicate_input",
            True,
        ),
        (value("bad", "1 + 1", {}), "no_inputs", True),
        (value("bad", "bad + 1", {"bad": target("bad")}), "cycle", True),
        (value("bad", "a", {"a": source("a")}, unit=""), "unit_not_allowed", False),
        (
            value("bad", "a", {"a": source("a")}, measurement_class="nonsense"),
            "unknown_entry",
            False,
        ),
        (
            value("bad", "a", {"a": source("a")}, value_behavior="total_increasing"),
            "behavior_needs_counter",
            False,
        ),
    ],
)
def test_a_faulty_value_leaves_the_others_working(faulty, code, registered):
    async def body(world):
        await world.send("a", 1)
        plugin, _ = await world.start([faulty, value("good", "a * 2", {"a": source("a")})])
        assert world.result("good") == D(2)
        assert plugin.describe() == {"problems": {"bad": code}}
        points = {
            r.description.point
            for r in world.registry.entities(device_uid("computed", "calc"))
            if r.active
        }
        assert points == ({"good", "bad"} if registered else {"good"})
        if registered:
            assert world.result("bad") == "unavailable"

    play(body)


def test_each_problem_is_logged_once(caplog):
    async def body(world):
        await world.start([value("bad", "a +", {"a": source("a")})])
        await world.send("a", 1)
        await world.send("a", 2)

    play(body)
    said = [r for r in caplog.records if "formula_invalid" in r.getMessage()]
    assert len(said) == 1
    assert "a +" not in said[0].getMessage()


def test_a_problem_that_comes_back_after_the_value_was_fine_is_logged_again(caplog):
    async def body(world):
        await world.start([value("v", "a + b", {"a": source("a"), "b": source("b")})])
        naive = datetime(2026, 11, 25, 12, 0)  # cannot be compared with a time with a zone
        await world.send("b", 2, measured_at=T0)
        await world.send("a", 1, measured_at=naive)
        await world.send("a", 2, measured_at=naive)  # the same problem again: no news
        await world.send("a", 1, measured_at=T0)
        assert world.result("v") == D(3)
        await world.send("a", 1, measured_at=naive)

    play(body)
    said = [r for r in caplog.records if "v: failed" in r.getMessage()]
    assert len(said) == 2


def test_an_unused_input_is_no_error_and_is_not_watched():
    async def body(world):
        await world.send("a", 1)
        plugin, _ = await world.start([value("v", "a", {"a": source("a"), "b": source("b")})])
        assert world.result("v") == D(1)
        assert plugin.describe() == {"problems": {}}
        assert not world.graph.cyclic(target("v"))

    play(body)


@pytest.mark.parametrize(
    "entries",
    [
        [],
        [value("v", "a", {"a": source("a")}), value("v", "a", {"a": source("a")})],
    ],
)
def test_an_empty_list_or_a_duplicate_key_fails_the_instance(entries):
    async def body(world):
        settings, _ = validate(ComputedValues.settings_schema, {"values": entries})
        context = world.context("calc", "computed", PluginKind.SERVICE, settings, reads_values=True)
        with pytest.raises(PluginError) as refused:
            await ComputedValues().setup(context)
        assert refused.value.code == "invalid_settings"
        assert "invalid_settings" in CONFIGURATION_CODES

    play(body)


def test_the_static_check_names_the_faulty_values():
    entries = [
        value("good", "a", {"a": source("a")}),
        value("syntax", "a +", {"a": source("a")}),
        counter("c", "a", {"a": (source("a"), 0)}),
    ]
    settings, _ = validate(ComputedValues.settings_schema, {"values": entries})

    assert rules.check(settings["values"]) == {
        "syntax": "formula_invalid",
        "c": "counter_replacement",
    }


def test_no_role_and_no_stale_timer():
    async def body(world):
        await world.send("a", 1)
        await world.start([value("v", "a", {"a": source("a")})])
        description = world.registry.entity(target("v")).description
        assert (description.role, description.sign_convention) == ("none", "none")
        await world.clock.advance(100_000)
        assert world.state("v").quality is Quality.VALID

    play(body)


@pytest.mark.parametrize(
    "typed",
    ["awattar.point.price_now", "{channel}", "{name}", "{", "settings.values.label", "label"],
)
def test_typed_names_are_shown_unchanged(typed):
    async def body(world):
        translator = Translator()
        translator.load_namespace("plugin.computed", DIRECTORY / "locales")
        await world.start([value("v", "a", {"a": source("a")}, name=typed)])
        for language in ("de", "en"):
            namer = entity_namer(world.registry, translator, language)
            exporter = world.context("out", "export", PluginKind.EXPORT, entity_name=namer)
            names = {i.entity_uid: i.name for i in exporter.describe_entities()}
            assert names[target("v")] == typed

    play(body)


def test_the_device_is_named_after_the_title_or_by_default():
    async def body(world):
        await world.start([value("v", "a", {"a": source("a")})])
        assert world.registry.device(device_uid("computed", "calc")).name == "Berechnete Werte"

    play(body)


def test_the_plugin_passes_the_contract_kit():
    assert errors(check_plugin(DIRECTORY)) == []


def test_the_device_list_shows_the_computed_values_whatever_their_kind():
    entities = tuple(
        EntityDescription(
            point=f"v{number}",
            name="label",
            entity_type=EntityType.SENSOR,
            measurement_class="other",
            unit=None,
        )
        for number in range(7)
    )

    assert ComputedValues().display_defaults(entities) == ("v0", "v1", "v2", "v3", "v4")


@pytest.mark.parametrize("instances", [1, 2])
def test_a_partial_result_stays_marked_along_a_chain_and_never_feeds_a_counter(instances):
    async def body(world):
        home = "calc" if instances == 1 else "first"
        both = value("both", "sum(a, b)", {"a": source("a"), "b": source("b")})
        used = {"x": target("both", home)}
        dependants = [
            value("kilo", "x / 1000", used),
            counter("total", "x", used),
            counter("deeper", "k * 1000", {"k": target("kilo")}),
        ]
        if instances == 1:
            await world.start([both, *dependants])
        else:
            await world.start([both], home)
            await world.start(dependants)
        await world.send("a", 5000)
        await world.send("b", 3000)
        assert [world.result(k) for k in ("kilo", "total", "deeper")] == [D(8), D(8000), D(8000)]
        world.events.drain()

        await world.send("b", None, quality=Quality.UNAVAILABLE)
        assert world.result("both", home) == D(5000)
        assert world.result("kilo") == D(5)
        assert world.state("kilo").flags == frozenset({Flag.SUBSTITUTED})
        events = [e.state for e in world.events.drain()]
        for key in ("total", "deeper"):
            assert world.result(key) == "unavailable"
            assert [s.value for s in events if s.entity_uid == target(key)] == [None]

        await world.send("b", 3000)
        assert world.state("kilo").flags == frozenset()
        assert [world.result(k) for k in ("total", "deeper")] == [D(8000), D(8000)]

    play(body)


def test_an_unexpected_failure_of_one_value_leaves_the_instance_running(caplog):
    async def body(world):
        plugin, _ = await world.start(
            [
                value("both", "a + b", {"a": source("a"), "b": source("b")}),
                value("good", "c * 2", {"c": source("c")}),
            ]
        )
        # a time without a zone beside one with a zone cannot be compared
        await world.send("a", 1, measured_at=datetime(2026, 11, 25, 12, 0))
        await world.send("b", 2, measured_at=T0)
        await world.send("c", 5)
        assert world.result("good") == D(10)
        assert world.result("both") == "unavailable"
        assert plugin.describe() == {"problems": {"both": "failed"}}
        await world.send("a", 1, measured_at=T0)
        assert world.result("both") == D(3)
        assert plugin.describe() == {"problems": {}}

    play(body)
    assert len([r for r in caplog.records if "both: failed" in r.getMessage()]) == 1


def counted(point):
    return entity_uid("meter", "cnt", point)


def resetting(key, formula, inputs):
    return {**counter(key, formula, inputs), "value_behavior": "total_resetting"}


def pair(first, second):
    return {"a": counted(first), "b": counted(second)}


@pytest.mark.parametrize(
    "refused",
    [
        resetting("v", "sum(a, b)", pair("day1", "day2")),
        resetting("v", "a + b", pair("life1", "life2")),  # declared to reset: no sum either
        counter("v", "sum(a, b)", pair("day1", "day2")),  # called lifetime, but they reset
        counter("v", "a - b", pair("life1", "day1")),
    ],
)
def test_a_counter_from_several_resetting_sources_is_refused(refused):
    async def body(world):
        world.add_counters()
        plugin, _ = await world.start([refused])
        for point in ("day1", "day2", "life1", "life2"):
            await world.count(point, 100)
        assert world.result("v") == "unavailable"
        assert plugin.describe() == {"problems": {"v": "resetting_inputs"}}
        assert all(s.value is None for s in world.history("v"))

    play(body)


@pytest.mark.parametrize(
    ("allowed", "expected"),
    [
        (counter("v", "sum(a, b)", pair("life1", "life2")), D(300)),
        (resetting("v", "a / 1000", {"a": counted("day1")}), D("0.1")),
        (resetting("v", "a + b", pair("day1", "day1")), D(200)),  # one source twice
        (counter("v", "a * 2", {"a": counted("day1")}), D(200)),
        (value("v", "sum(a, b)", pair("day1", "day2")), D(300)),  # a plain value
    ],
)
def test_other_combinations_of_counters_remain(allowed, expected):
    async def body(world):
        world.add_counters()
        plugin, _ = await world.start([allowed])
        for point, number in (("day1", 100), ("day2", 200), ("life1", 100), ("life2", 200)):
            await world.count(point, number)
        assert world.result("v") == expected
        assert plugin.describe() == {"problems": {}}

    play(body)


@pytest.mark.parametrize("instances", [1, 2])
@pytest.mark.parametrize("behavior", ["total_resetting", "total_increasing"])
def test_the_refusal_cannot_be_avoided_through_an_intermediate_value(instances, behavior):
    async def body(world):
        world.add_counters()
        home = "calc" if instances == 1 else "first"
        both = value("both", "sum(a, b)", pair("day1", "day2"))
        total = {**counter("total", "x", {"x": target("both", home)}), "value_behavior": behavior}
        if instances == 1:
            plugin, _ = await world.start([total, both])
        else:
            plugin, _ = await world.start([total])  # before the instance it builds on
            await world.start([both], home)
        # a morning: one device repeats yesterday's reading, then each one resets
        for point, number in (
            ("day1", 15000),
            ("day2", 12000),
            ("day1", 0),
            ("day2", 0),
            ("day1", 100),
        ):
            await world.count(point, number)
        assert world.result("both", home) == D(100)
        assert world.result("total") == "unavailable"
        assert plugin.describe() == {"problems": {"total": "resetting_inputs"}}
        assert all(s.value is None for s in world.history("total"))

    play(body)


def test_a_removed_source_is_named_as_the_problem():
    async def body(world):
        plugin, _ = await world.start(
            [
                value("plain", "a + b", {"a": source("a"), "b": source("b")}),
                value("replaced", "a + b", {"a": source("a"), "b": (source("b"), 0)}),
                value("summed", "sum(a, b)", {"a": source("a"), "b": source("b")}),
            ]
        )
        await world.send("a", 1)
        await world.send("b", 2)
        assert plugin.describe() == {"problems": {}}

        # no current value is no problem: the inverter sleeps
        await world.send("b", 2, quality=Quality.STALE)
        assert plugin.describe() == {"problems": {}}

        record = world.registry.entity(source("b"))
        world.registry.set_overrides(record.uid, EntityOverrides(enabled=False))
        await world.settle()
        assert plugin.describe() == {
            "problems": dict.fromkeys(("plain", "replaced", "summed"), "source_missing")
        }
        assert world.result("plain") == "unavailable"
        assert world.result("replaced") == D(1)  # the rules for missing inputs stay as they are
        assert world.result("summed") == D(1)
        assert world.state("summed").flags == {Flag.SUBSTITUTED}

        world.registry.set_overrides(record.uid, EntityOverrides())
        await world.send("b", 3)
        assert plugin.describe() == {"problems": {}}
        assert world.result("plain") == D(4)

    play(body)
