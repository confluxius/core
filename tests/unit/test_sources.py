import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.events import ActiveSourceChanged
from confluxius.core.registry import EntityOverrides, Registry, device_uid
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType


def grid(point, rank):
    return EntityDescription(
        point=point,
        name=point,
        entity_type=EntityType.SENSOR,
        measurement_class="power",
        unit="W",
        role="grid_power",
        sign_convention="positive_import",
        source_rank=rank,
    )


def setup(hold=60):
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    bus = EventBus()
    registry = Registry(default_catalog())
    registry.add_device("x", "d", name="D")
    meter = registry.add_entity(device_uid("x", "d"), grid("meter", 1)).uid
    cloud = registry.add_entity(device_uid("x", "d"), grid("cloud", 2)).uid
    selector = SourceSelector(clock, bus, hold_seconds=hold)
    selector.load(registry.entities())
    states = StateManager(clock, bus, observer=selector.observe)
    return clock, bus, registry, selector, states, meter, cloud


def test_best_valid_source_wins_and_failure_switches_at_once():
    async def scenario():
        _, bus, _, selector, states, meter, cloud = setup()
        events = bus.subscribe(ActiveSourceChanged, name="t")
        states.update(cloud, Decimal(1))
        first = selector.active("grid_power")
        states.mark_unavailable(cloud)
        states.update(meter, Decimal(1))
        return (
            first,
            selector.active("grid_power"),
            [(await events.get()).entity_uid for _ in range(events.pending)],
        )

    first, second, changes = asyncio.run(scenario())
    _, _, _, _, _, meter, cloud = setup()
    assert (first, second) == (cloud, meter)
    assert changes == [cloud, meter]


def test_switch_back_waits_for_the_hold_time_on_the_monotonic_clock():
    async def scenario():
        clock, _, _, selector, states, meter, cloud = setup()
        states.update(meter, Decimal(1))
        states.mark_unavailable(meter)
        states.update(cloud, Decimal(1))
        states.update(meter, Decimal(1))
        clock.set_utc(datetime(2031, 1, 1, tzinfo=UTC))  # wall clock jump: irrelevant
        await clock.advance(59)
        states.update(cloud, Decimal(2))
        held = selector.active("grid_power")
        await clock.advance(1)
        states.update(meter, Decimal(2))
        return held, selector.active("grid_power"), meter, cloud

    held, after, meter, cloud = asyncio.run(scenario())
    assert held == cloud
    assert after == meter


def test_flapping_source_restarts_its_hold_time():
    async def scenario():
        clock, _, _, selector, states, meter, cloud = setup()
        states.update(cloud, Decimal(1))
        states.update(meter, Decimal(1))
        await clock.advance(50)
        states.mark_unavailable(meter)
        states.update(meter, Decimal(1))
        await clock.advance(30)
        states.update(cloud, Decimal(1))
        return selector.active("grid_power"), cloud

    active, cloud = asyncio.run(scenario())
    assert active == cloud


def test_disabled_and_none_role_entities_are_no_candidates():
    _, _, registry, selector, states, meter, _ = setup()
    registry.set_overrides(meter, EntityOverrides(enabled=False))
    selector.load(registry.entities())
    states.update(meter, Decimal(1))
    assert selector.active("grid_power") is None
    assert selector.active("none") is None


def test_reload_keeps_valid_states_of_new_candidates():
    _, _, registry, selector, states, _, cloud = setup()
    states.update(cloud, Decimal(5))
    selector.load([])  # a registry change that has not been announced yet
    selector.reload(registry.entities(), states.all())
    assert selector.active("grid_power") == cloud


def test_reload_keeps_hold_time_and_selection():
    clock, bus, registry, selector, states, meter, cloud = setup(hold=60)
    changes = bus.subscribe(ActiveSourceChanged, name="test")

    async def scenario():
        states.update(cloud, Decimal(5))
        states.update(meter, Decimal(4))  # better source valid since now
        await clock.advance(10)
        before = changes.pending
        selector.reload(registry.entities(), states.all())
        assert selector.active("grid_power") == cloud  # hold not over: no switch
        assert changes.pending == before  # unchanged selection is not announced
        await clock.advance(55)  # 65 s since the meter became valid: hold is over
        selector.reevaluate()
        assert selector.active("grid_power") == meter

    asyncio.run(scenario())


def test_reload_removed_active_source_frees_the_role():
    _, _, registry, selector, states, _, cloud = setup()
    states.update(cloud, Decimal(5))
    assert selector.active("grid_power") == cloud
    remaining = [record for record in registry.entities() if record.uid != cloud]
    selector.reload(remaining, states.all())
    assert selector.active("grid_power") is None


def test_switch_back_happens_after_hold_without_new_observation():
    clock, _, _, selector, states, meter, cloud = setup(hold=60)

    async def scenario():
        states.update(cloud, Decimal(5))
        states.update(meter, Decimal(4))  # better source is valid, hold not yet over
        assert selector.active("grid_power") == cloud
        task = asyncio.create_task(selector.run(every=5.0))
        await clock.advance(65)
        task.cancel()
        assert selector.active("grid_power") == meter

    asyncio.run(scenario())


def test_reload_frees_a_role_whose_active_source_took_another_role():
    # the user gave the active source another role: it must not stay active for the old one
    import dataclasses

    _, _, registry, selector, states, meter, cloud = setup()
    states.update(meter, Decimal(5))
    states.update(cloud, Decimal(6))
    assert selector.active("grid_power") == meter
    records = [
        dataclasses.replace(
            record, description=dataclasses.replace(record.description, role="battery_power")
        )
        if record.uid == meter
        else record
        for record in registry.entities()
    ]
    selector.reload(records, states.all())
    selector.reevaluate()  # what the run loop does every few seconds
    assert selector.active("grid_power") == cloud
    assert selector.active("battery_power") == meter
