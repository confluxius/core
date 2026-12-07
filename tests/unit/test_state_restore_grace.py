import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.state import State, StateManager
from confluxius.plugin_api.vocabulary import Flag, Quality

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def restored():
    return State(
        entity_uid="e", value=Decimal(5), measured_at=T0, received_at=T0, quality=Quality.VALID
    )


def test_restored_state_unavailable_after_grace():
    async def scenario():
        clock = FakeClock(T0)
        manager = StateManager(clock, EventBus(), restore_grace_seconds=60)
        manager.restore([restored()])
        await clock.advance(59)
        assert manager.get("e").quality is Quality.STALE
        await clock.advance(2)
        state = manager.get("e")
        assert state.quality is Quality.UNAVAILABLE
        assert Flag.RESTORED in state.flags

    asyncio.run(scenario())


def test_sweep_publishes_the_transition_once():
    async def scenario():
        clock = FakeClock(T0)
        seen = []
        manager = StateManager(clock, EventBus(), observer=seen.append, sweep_seconds=5)
        manager.restore([restored()])
        task = asyncio.create_task(manager.run())
        await clock.advance(80)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert [s.quality for s in seen] == [Quality.UNAVAILABLE]

    asyncio.run(scenario())


def test_restored_state_refreshed_stays_valid():
    async def scenario():
        clock = FakeClock(T0)
        manager = StateManager(clock, EventBus(), restore_grace_seconds=60)
        manager.restore([restored()])
        await clock.advance(10)
        manager.update("e", Decimal(6))
        await clock.advance(61)
        state = manager.get("e")
        assert state.quality is Quality.VALID and Flag.RESTORED not in state.flags

    asyncio.run(scenario())
