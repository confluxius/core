"""Watching selected source values (plugin API 0.18.0)."""

import asyncio
import random
from datetime import UTC, datetime
from decimal import Decimal as D

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.events import StateChanged
from confluxius.core.registry import EntityOverrides, Registry, entity_uid
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.plugin_api import (
    API_VERSION,
    Discovery,
    EntityDescription,
    EntityType,
    Flag,
    PluginError,
    PluginKind,
    Quality,
    SourceValue,
)
from confluxius.plugins.context import HostContext
from confluxius.plugins.source_watch import (
    Reach,
    SourceGraph,
    cyclic_in,
    origins_in,
    source_value,
)
from confluxius.storage.database import Database
from confluxius.storage.migrations import MIGRATIONS
from confluxius.storage.states import StateStore

T0 = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)


def description(point, measurement_class="power", unit="W"):
    return EntityDescription(
        point=point,
        name=point,
        entity_type=EntityType.SENSOR,
        measurement_class=measurement_class,
        unit=unit,
    )


class World:
    def __init__(self):
        self.clock = FakeClock(T0)
        self.bus = EventBus()
        self.selector = SourceSelector(self.clock, self.bus, hold_seconds=60)
        self.states = StateManager(self.clock, self.bus, observer=self.selector.observe)
        self.registry = Registry(default_catalog())
        self.graph = SourceGraph(self.registry)

    def context(self, instance, plugin, points=(), *, reads_values=False):
        context = HostContext(
            instance_id=instance,
            plugin_id=plugin,
            settings={},
            profiles=(),
            kind=PluginKind.SERVICE,
            clock=self.clock,
            bus=self.bus,
            registry=self.registry,
            states=self.states,
            sources=self.selector,
            source_graph=self.graph,
            reads_values=reads_values,
        )
        if points:
            context.register_device(
                Discovery(
                    device_key=instance,
                    name=instance,
                    entities=tuple(description(p) for p in points),
                )
            )
        return context


def uid(plugin, instance, point):
    return entity_uid(plugin, instance, point)


A = uid("meter", "src", "a")
B = uid("meter", "src", "b")
OTHER = uid("meter", "src", "other")
TARGET = uid("computed", "calc", "sum")


def setup(sources=(A, B)):
    world = World()
    source = world.context("src", "meter", ("a", "b", "other"))
    calc = world.context("calc", "computed", ("sum",), reads_values=True)
    return world, source, calc, calc.watch_sources({TARGET: list(sources)})


async def wakes(watch, within=0.05):
    try:
        await asyncio.wait_for(watch.changed(), within)
    except TimeoutError:
        return False
    return True


def test_the_api_is_0_18_0():
    assert API_VERSION == "0.29.0"


def test_the_first_call_returns_at_once():
    async def body():
        _, _, _, watch = setup()
        assert await wakes(watch)
        assert not await wakes(watch)

    asyncio.run(body())


def test_a_change_of_a_declared_source_wakes_and_a_foreign_one_does_not():
    async def body():
        _, source, _, watch = setup()
        await watch.changed()
        source.publish("src", "other", D(1))
        assert not await wakes(watch)
        waiting = asyncio.create_task(watch.changed())
        await asyncio.sleep(0)
        source.publish("src", "a", D(1))
        await asyncio.wait_for(waiting, 1)

    asyncio.run(body())


def test_all_publishes_made_without_a_pause_are_seen_in_one_wake():
    async def body():
        _, source, _, watch = setup()
        await watch.changed()
        seen = []

        async def reader():
            while True:
                await watch.changed()
                seen.append((watch.read(A).value, watch.read(B).value))

        task = asyncio.create_task(reader())
        await asyncio.sleep(0.01)
        source.publish("src", "a", D(1))
        source.publish("src", "b", D(2))
        await asyncio.sleep(0.05)
        task.cancel()
        assert seen == [(D(1), D(2))]

    asyncio.run(body())


def test_read_gives_value_time_and_unit():
    async def body():
        _, source, _, watch = setup()
        source.publish("src", "a", D("1.5"), measured_at=T0)
        assert watch.read(A) == SourceValue(D("1.5"), T0, "W")
        assert watch.read(B) == SourceValue(None, None, "W")  # nothing reported yet

    asyncio.run(body())


@pytest.mark.parametrize(
    ("value", "quality"),
    [
        (D(1), Quality.UNAVAILABLE),
        (D(1), Quality.STALE),
        (D(1), Quality.IMPLAUSIBLE),
        ("on", Quality.VALID),
        (True, Quality.VALID),
        (None, Quality.VALID),
    ],
)
def test_a_source_that_is_not_valid_reads_without_a_value(value, quality):
    async def body():
        _, source, _, watch = setup()
        source.publish("src", "a", value, quality=quality)
        assert watch.read(A).value is None

    asyncio.run(body())


def test_a_restored_state_reads_without_a_value():
    async def body():
        world, source, _, watch = setup()
        source.publish("src", "a", D(1))
        restored = world.states.get(A)
        world.states.restore([restored])
        assert watch.read(A).value is None

    asyncio.run(body())


def test_an_unknown_inactive_or_orphaned_source_reads_as_none_and_wakes():
    async def body():
        world, source, _, watch = setup(sources=(A, B, "no such uid"))
        source.publish("src", "a", D(1))
        await watch.changed()
        assert watch.read("no such uid") is None

        world.registry.set_overrides(A, EntityOverrides(enabled=False))
        assert await wakes(watch)
        assert watch.read(A) is None

        world.registry.orphan_device(world.registry.entity(B).device_uid)
        assert await wakes(watch)
        assert watch.read(B) is None

    asyncio.run(body())


def test_an_undeclared_source_may_not_be_read():
    async def body():
        _, _, _, watch = setup()
        with pytest.raises(PluginError) as refused:
            watch.read(OTHER)
        assert refused.value.code == "not_allowed"

    asyncio.run(body())


def test_dropped_events_still_wake():
    async def body():
        _, source, _, watch = setup(sources=(A,))
        await watch.changed()
        source.publish("src", "a", D(1))
        for number in range(5000):  # pushes the event of `a` out of the queue
            source.publish("src", "other", D(number))
        assert await wakes(watch)
        assert watch.read(A).value == D(1)
        assert not await wakes(watch)

    asyncio.run(body())


def test_a_cycle_over_two_instances_is_seen_by_both_and_ends_when_one_closes():
    async def body():
        world = World()
        first = world.context("one", "computed", ("x",), reads_values=True)
        second = world.context("two", "computed", ("y",), reads_values=True)
        x, y = uid("computed", "one", "x"), uid("computed", "two", "y")
        watch = first.watch_sources({x: [y]})
        await watch.changed()
        assert not watch.cyclic(x)
        other = second.watch_sources({y: [x]})
        assert await wakes(watch)  # the graph changed
        assert watch.cyclic(x) and other.cyclic(y)
        second.close()
        assert await wakes(watch)
        assert not watch.cyclic(x)

    asyncio.run(body())


def test_only_the_members_of_a_cycle_are_cyclic():
    async def body():
        world = World()
        calc = world.context("one", "computed", ("x", "y", "z"), reads_values=True)
        x, y, z = (uid("computed", "one", p) for p in "xyz")
        watch = calc.watch_sources({x: [x], y: [x], z: []})
        assert watch.cyclic(x)
        assert not watch.cyclic(y) and not watch.cyclic(z)

    asyncio.run(body())


def test_closing_the_context_marks_the_targets_unavailable():
    async def body():
        world, _, calc, watch = setup()
        calc.publish("calc", "sum", D(3))
        calc.close()
        assert world.states.get(TARGET).quality is Quality.UNAVAILABLE
        with pytest.raises(PluginError):
            await watch.changed()

    asyncio.run(body())


def test_closing_ends_a_waiting_call():
    async def body():
        _, _, calc, watch = setup()
        await watch.changed()
        waiting = asyncio.create_task(watch.changed())
        await asyncio.sleep(0.01)
        calc.close()
        with pytest.raises(PluginError):
            await asyncio.wait_for(waiting, 1)

    asyncio.run(body())


def test_without_reads_values_or_for_a_foreign_target_it_is_not_allowed():
    async def body():
        _world, source, calc, _ = setup()
        for context, target in ((source, A), (calc, A), (calc, "no such uid")):
            with pytest.raises(PluginError) as refused:
                context.watch_sources({target: [B]})
            assert refused.value.code == "not_allowed"

    asyncio.run(body())


def test_a_plugin_gets_the_uid_of_its_own_point():
    calc = World().context("calc", "computed")
    assert calc.entity_uid("calc", "sum") == TARGET


def test_check_entity_returns_the_catalog_code():
    calc = World().context("calc", "computed")
    assert calc.check_entity(description("p", "power", None)) == "unit_not_allowed"
    assert calc.check_entity(description("p", "other", None)) is None
    assert calc.check_entity(description("p", "nonsense", None)) == "unknown_entry"


def test_the_substituted_flag_survives_storage(tmp_path):
    async def body():
        world, _, calc, _ = setup()
        calc.publish("calc", "sum", D(3), flags=frozenset({Flag.SUBSTITUTED}))
        db = Database(tmp_path / "core.db", migrations=MIGRATIONS, thread_name="watch-test")
        await db.open(T0)
        try:
            store = StateStore(db)
            store.save([world.states.get(TARGET)])
            loaded = await store.load()
        finally:
            await db.close()
        assert loaded[0].flags == frozenset({Flag.SUBSTITUTED})

    asyncio.run(body())


def test_a_state_event_is_still_delivered_to_other_subscribers():
    async def body():
        world, source, _, watch = setup()
        other = world.bus.subscribe(StateChanged, name="test")
        source.publish("src", "a", D(1))
        await watch.changed()
        assert other.pending == 1

    asyncio.run(body())


def test_source_value_is_the_rule_of_the_watch():
    world, source, _, _ = setup()

    def read():
        return source_value(world.registry, world.states, A)

    assert source_value(world.registry, world.states, uid("meter", "src", "nope")) is None
    assert read() == SourceValue(None, None, "W")  # nothing reported yet

    source.publish("src", "a", D(5), measured_at=T0, flags=frozenset({Flag.SUBSTITUTED}))
    assert read() == SourceValue(D(5), T0, "W", substituted=True)

    source.publish("src", "a", D(5), measured_at=T0, quality=Quality.STALE)
    assert read().value is None and read().substituted is False

    world.registry.set_overrides(A, EntityOverrides(enabled=False))
    assert read() is None


def test_edges_answer_cycles_and_origins_without_a_graph():
    edges = {"t": {"s1", "u"}, "u": {"s2"}}

    assert origins_in(edges, "t") == {"s1", "s2"}
    assert cyclic_in(edges, "t") is False
    assert cyclic_in({**edges, "u": {"s2", "t"}}, "t") is True
    assert origins_in({}, "t") == set()


def test_the_graph_tells_its_declarations():
    world, *_ = setup()

    assert world.graph.declarations() == {TARGET: frozenset({A, B})}


def test_one_pass_judges_like_the_walks_of_the_runtime():
    """Random graphs: cycles agree, and the few origins it keeps decide what all would."""
    from confluxius.integrations.computed.values import blocked

    dice = random.Random(7)
    for _ in range(600):
        targets = [f"t{n}" for n in range(dice.randint(1, 9))]
        leaves = [f"s{n}" for n in range(dice.randint(0, 5))]
        resetting = {leaf for leaf in leaves if dice.random() < 0.3}
        edges = {
            one: set(dice.sample(targets + leaves, dice.randint(0, min(4, len(targets)))))
            for one in targets
        }
        reach = Reach(edges, resetting.__contains__)
        for one in [*targets, "unknown", *leaves]:
            assert reach.cyclic(one) is cyclic_in(edges, one), (edges, one)
            if reach.cyclic(one):
                continue
            full, few = origins_in(edges, one), reach.origins(one)
            assert few <= full and len(few) <= 3, (edges, one)
            for behavior in ("total_increasing", "total_resetting"):
                kinds = [
                    {
                        uid: "total_resetting" if uid in resetting else "total_increasing"
                        for uid in found
                    }
                    for found in (full, few)
                ]
                assert blocked(behavior, False, kinds[0]) == blocked(behavior, False, kinds[1])


def test_one_pass_takes_long_chains_without_recursion():
    edges = {f"t{n}": {f"t{n - 1}"} for n in range(1, 5000)}
    edges["t0"] = {"leaf"}

    reach = Reach(edges, lambda _: False)

    assert reach.origins("t4999") == {"leaf"} and not reach.cyclic("t4999")
