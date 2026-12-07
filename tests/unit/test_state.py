import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.events import StateChanged
from confluxius.core.state import State, StateManager
from confluxius.plugin_api.vocabulary import Flag, Quality

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def setup(**kwargs):
    clock = FakeClock(T0)
    bus = EventBus()
    seen = []
    manager = StateManager(clock, bus, observer=seen.append, **kwargs)
    return clock, bus, manager, seen


def test_update_records_value_times_and_publishes():
    async def scenario():
        _, bus, manager, seen = setup()
        events = bus.subscribe(StateChanged, name="t")
        state = manager.update("e", Decimal("1.50"))
        return state, (await events.get()).state, seen

    state, published, seen = asyncio.run(scenario())
    assert state == State(
        entity_uid="e", value=Decimal("1.50"), measured_at=T0, received_at=T0, quality=Quality.VALID
    )
    assert published == state and seen == [state]


@pytest.mark.parametrize("value", [1.5, 2, Decimal("NaN"), Decimal("Infinity")])
def test_floats_ints_and_non_finite_values_are_rejected(value):
    _, _, manager, _ = setup()
    with pytest.raises((TypeError, ValueError)):
        manager.update("e", value)


def test_value_becomes_stale_after_three_intervals_on_the_monotonic_clock():
    async def scenario():
        clock, _, manager, seen = setup()
        manager.set_interval("e", 10)
        manager.update("e", Decimal(1))
        clock.set_utc(datetime(2030, 1, 1, tzinfo=UTC))  # wall clock jump: irrelevant
        await clock.advance(30)
        fresh = manager.get("e").quality
        await clock.advance(1)
        return fresh, manager.get("e").quality, [s.quality for s in seen]

    fresh, later, observed = asyncio.run(scenario())
    assert fresh is Quality.VALID
    assert later is Quality.STALE
    assert observed == [Quality.VALID, Quality.STALE]


def test_sweep_publishes_the_stale_transition_once():
    async def scenario():
        clock, bus, manager, _ = setup()
        events = bus.subscribe(StateChanged, name="t")
        manager.set_interval("e", 1)
        manager.update("e", Decimal(1))
        await events.get()
        task = asyncio.create_task(manager.run())
        await clock.advance(20)
        task.cancel()
        return [(await events.get()).state.quality] + [None] * events.pending

    assert asyncio.run(scenario()) == [Quality.STALE]


def test_entity_without_interval_never_goes_stale():
    async def scenario():
        clock, _, manager, _ = setup()
        manager.update("e", "on")
        await clock.advance(10_000)
        return manager.get("e").quality

    assert asyncio.run(scenario()) is Quality.VALID


def test_unavailable_keeps_the_last_value():
    _, _, manager, seen = setup()
    assert manager.mark_unavailable("e") is None
    assert seen == []
    manager.update("e", True)
    state = manager.mark_unavailable("e")
    assert (state.value, state.quality) == (True, Quality.UNAVAILABLE)
    assert seen[-1] == state


def test_unavailable_twice_emits_once():
    _, _, manager, seen = setup()
    manager.update("e", True)
    manager.mark_unavailable("e")
    count = len(seen)
    manager.mark_unavailable("e")
    assert len(seen) == count
    assert manager.get("e").quality is Quality.UNAVAILABLE


def test_restored_states_are_stale_until_a_new_value_arrives():
    _, _, manager, seen = setup()
    old = State(
        entity_uid="e",
        value=Decimal(7),
        measured_at=T0,
        received_at=T0,
        quality=Quality.VALID,
        flags=frozenset({Flag.TIME_UNCERTAIN}),
    )
    manager.restore([old])
    restored = manager.get("e")
    assert restored.quality is Quality.STALE
    assert restored.flags == {Flag.TIME_UNCERTAIN, Flag.RESTORED}
    assert seen == []
    assert manager.update("e", Decimal(8)).flags == frozenset()
