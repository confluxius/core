import asyncio
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry, entity_uid
from confluxius.core.state import StateManager
from confluxius.plugin_api.export import Matcher
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType, Flag
from confluxius.storage.database import Database
from confluxius.storage.history import HistoryStore
from confluxius.storage.history_policy import PolicyResolver
from confluxius.storage.history_settings import HistorySettings, Policy, Rule
from confluxius.storage.history_writer import HistoryWriter

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
UID = entity_uid("sgi", "1", "ac_power")


class NoSink:
    def device_saved(self, record):
        pass

    def entity_saved(self, record):
        pass


def make_registry():
    registry = Registry(default_catalog(), NoSink())
    registry.add_device("sgi", "1", name="Inverter")
    registry.add_entity(
        "sgi:1",
        EntityDescription(
            point="ac_power",
            name="AC power",
            entity_type=EntityType.SENSOR,
            measurement_class="power",
            unit="W",
        ),
    )
    return registry


def settings(strategy="every", threshold=0):
    rule = Rule(Matcher(), frozenset(), Policy(strategy, Decimal(threshold), 10.0, 60.0), None)
    return HistorySettings(True, 30, 7, 2048, time(3, 30), (rule,))


class Rig:
    def __init__(self, path, strategy="every", threshold=0, max_pending=50_000):
        self.clock = FakeClock(NOW)
        self.bus = EventBus()
        self.states = StateManager(self.clock, self.bus)
        self.db = Database(path)
        self.strategy, self.threshold, self.max_pending = strategy, threshold, max_pending

    async def start(self):
        await self.db.open(NOW)
        self.store = HistoryStore(self.db)
        resolver = PolicyResolver(settings(self.strategy, self.threshold), lambda key: False)
        self.registry = make_registry()
        if self.strategy is None:  # no rule: the default of the measurement class
            resolver = PolicyResolver(
                replace(settings(), rules=()),
                lambda key: default_catalog().measurement_classes.get(key).counter,
            )
        self.writer = HistoryWriter(
            clock=self.clock,
            bus=self.bus,
            registry=self.registry,
            store=self.store,
            resolver=resolver,
            bundle_seconds=30,
            max_pending=self.max_pending,
        )
        self.tasks = [
            asyncio.ensure_future(self.writer.read()),
            asyncio.ensure_future(self.writer.flush_periodically()),
        ]
        return self

    async def stop(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.db.close()

    async def values(self, uid=UID):
        result = await self.store.read(uid, 0, 2**62, 1000)
        return None if result is None else [p.value for p in result.points]


def run(coro):
    return asyncio.run(coro)


def test_a_state_reaches_the_table_only_after_the_bundle_interval(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "a.db").start()
        try:
            rig.states.update(UID, Decimal(1))
            await rig.clock.advance(29)
            before = await rig.values()
            await rig.clock.advance(1)
            return before, await rig.values(), rig.writer.counters()
        finally:
            await rig.stop()

    before, after, counters = run(main())

    assert before is None
    assert after == [Decimal(1)]
    assert counters["written"] == 1


def test_settle_writes_what_still_waits_in_the_subscription_and_keeps_listening(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "s.db").start()
        try:
            rig.states.update(UID, Decimal(1))
            rig.writer.settle()  # before the reading task had its turn
            at_once = await rig.values()
            rig.states.update(UID, Decimal(2))
            await rig.clock.advance(31)
            return at_once, await rig.values()
        finally:
            await rig.stop()

    assert run(main()) == ([Decimal(1)], [Decimal(1), Decimal(2)])


def test_on_change_filters_the_same_value_and_counts_it(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "b.db", strategy="on_change").start()
        try:
            for value in (1, 1, 2):
                rig.states.update(UID, Decimal(value))
                await rig.clock.advance(1)
            await rig.clock.advance(30)
            return await rig.values(), rig.writer.counters()
        finally:
            await rig.stop()

    values, counters = run(main())

    assert values == [Decimal(1), Decimal(2)]
    assert counters["filtered"] == 1


def test_a_restored_state_is_never_written(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "c.db").start()
        try:
            rig.states.update(UID, Decimal(1), flags=frozenset({Flag.RESTORED}))
            await rig.clock.advance(31)
            return await rig.values()
        finally:
            await rig.stop()

    assert run(main()) is None


def test_an_entity_the_registry_does_not_know_is_skipped_and_counted(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "d.db").start()
        try:
            rig.states.update("ghost:1:x", Decimal(1))
            rig.states.update(UID, Decimal(2))
            await rig.clock.advance(31)
            return await rig.values(), await rig.values("ghost:1:x"), rig.writer.counters()
        finally:
            await rig.stop()

    values, ghost, counters = run(main())

    assert values == [Decimal(2)]
    assert ghost is None
    assert counters["unknown_entity"] == 1


def test_a_full_buffer_drops_the_oldest_value_and_counts(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "e.db", max_pending=2).start()
        try:
            for value in (1, 2, 3):
                rig.states.update(UID, Decimal(value))
                await rig.clock.advance(0.001)
            counters_before = rig.writer.counters()
            await rig.clock.advance(31)
            return counters_before, await rig.values()
        finally:
            await rig.stop()

    counters, values = run(main())

    assert counters["dropped"] == 1
    assert counters["pending"] == 2
    assert values == [Decimal(2), Decimal(3)]


def test_drain_and_flush_hands_over_the_rest_when_stopping(tmp_path):
    path = tmp_path / "f.db"

    async def main():
        rig = await Rig(path).start()
        rig.states.update(UID, Decimal(7))
        for task in rig.tasks:
            task.cancel()
        await asyncio.gather(*rig.tasks, return_exceptions=True)
        rig.writer.drain_and_flush()
        await rig.db.close()
        again = await Rig(path).start()
        try:
            return await again.values()
        finally:
            await again.stop()

    assert run(main()) == [Decimal(7)]


def test_a_value_after_the_last_bundle_is_lost_on_an_abort_but_an_earlier_one_stays(tmp_path):
    path = tmp_path / "g.db"

    async def main():
        rig = await Rig(path).start()
        rig.states.update(UID, Decimal(1))
        await rig.clock.advance(30)  # bundle written
        rig.states.update(UID, Decimal(2))
        await rig.clock.advance(5)  # no bundle yet: "power loss"
        await rig.db.close()
        for task in rig.tasks:
            task.cancel()
        await asyncio.gather(*rig.tasks, return_exceptions=True)
        again = await Rig(path).start()
        try:
            return await again.values()
        finally:
            await again.stop()

    assert run(main()) == [Decimal(1)]


def test_a_discarded_writer_no_longer_listens_to_the_bus(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "h.db").start()
        try:
            rig.writer.discard()
            rig.states.update(UID, Decimal(1))
            await rig.clock.advance(31)
            return await rig.values(), rig.writer.counters()["pending"]
        finally:
            await rig.stop()

    assert run(main()) == (None, 0)


async def rows_of(rig, uid=UID):
    result = await rig.store.read(uid, 0, 2**62, 1000)
    return [] if result is None else [(p.value, p.quality) for p in result.points]


def test_a_stale_transition_is_a_new_row_and_keeps_the_last_valid_value(tmp_path):
    from confluxius.plugin_api.vocabulary import Quality

    async def main():
        rig = await Rig(tmp_path / "s.db", strategy="on_change").start()
        try:
            rig.states.set_interval(UID, 5)
            rig.states.update(UID, Decimal("412.5"))
            await rig.clock.advance(31)  # written
            await rig.clock.advance(20)
            rig.states.all()  # the sweep notices the missing update: stale
            await rig.clock.advance(31)
            return await rows_of(rig)
        finally:
            await rig.stop()

    assert run(main()) == [
        (Decimal("412.5"), Quality.VALID),
        (Decimal("412.5"), Quality.STALE),
    ]


def test_unavailable_is_a_row_without_a_value_after_the_last_valid_one(tmp_path):
    from confluxius.plugin_api.vocabulary import Quality

    async def main():
        rig = await Rig(tmp_path / "u.db", strategy="on_change").start()
        try:
            rig.states.update(UID, Decimal(7))
            await rig.clock.advance(31)
            rig.states.mark_unavailable(UID)
            await rig.clock.advance(31)
            return await rows_of(rig)
        finally:
            await rig.stop()

    assert run(main()) == [(Decimal(7), Quality.VALID), (None, Quality.UNAVAILABLE)]


def test_a_restored_state_that_nobody_confirms_leaves_a_gap_in_the_history(tmp_path):
    from confluxius.core.state import State
    from confluxius.plugin_api.vocabulary import Quality
    from confluxius.storage.history import raw_row

    async def main():
        rig = await Rig(tmp_path / "r.db", strategy="on_change").start()
        try:
            before = rig.clock.utc_now() - timedelta(hours=1)
            old = State(
                entity_uid=UID,
                value=Decimal(5),
                measured_at=before,
                received_at=before,
                quality=Quality.VALID,
            )
            rig.store.write([raw_row(old)])  # the row of the previous run
            rig.states.restore([old])
            await rig.clock.advance(61)  # past the restore grace period
            rig.states.all()  # unavailable, still flagged restored
            await rig.clock.advance(31)
            return await rows_of(rig)
        finally:
            await rig.stop()

    assert run(main()) == [(Decimal(5), Quality.VALID), (None, Quality.UNAVAILABLE)]


def test_a_failing_rule_or_database_does_not_end_the_writer_tasks(tmp_path):
    from confluxius.storage.history import RawRow

    async def main():
        rig = await Rig(tmp_path / "x.db").start()
        try:
            rig.writer._resolver = None  # every state now raises inside the writer
            rig.states.update(UID, Decimal(1))
            await rig.clock.advance(31)
            alive = [not task.done() for task in rig.tasks]
            await rig.db.close()  # a flush into a closed database
            rig.writer._pending.append(RawRow(UID, 1000, 1, "1", 0))
            rig.writer.flush()
            return alive, rig.writer.counters()["errors"]
        finally:
            for task in rig.tasks:
                task.cancel()
            await asyncio.gather(*rig.tasks, return_exceptions=True)

    alive, errors = run(main())

    assert alive == [True, True]
    assert errors >= 2


async def times_of(rig, uid=UID):
    result = await rig.store.read(uid, 0, 2**62, 1000)
    return [] if result is None else [(p.ts_ms, p.quality) for p in result.points]


def _ms(moment):
    return int(moment.timestamp() * 1000)


def test_an_implausible_value_keeps_the_device_time(tmp_path):
    from confluxius.plugin_api.vocabulary import Quality

    async def main():
        rig = await Rig(tmp_path / "i.db").start()
        try:
            first = NOW - timedelta(seconds=5)
            rig.states.update(UID, Decimal(1), measured_at=first, quality=Quality.IMPLAUSIBLE)
            await rig.clock.advance(10)
            second = NOW + timedelta(seconds=8)
            rig.states.update(UID, Decimal(2), measured_at=second, quality=Quality.IMPLAUSIBLE)
            await rig.clock.advance(31)
            return await times_of(rig), first, second
        finally:
            await rig.stop()

    rows, first, second = run(main())

    assert rows == [(_ms(first), Quality.IMPLAUSIBLE), (_ms(second), Quality.IMPLAUSIBLE)]


def test_an_implausible_value_older_than_the_last_row_takes_the_time_it_was_noticed(tmp_path):
    from confluxius.plugin_api.vocabulary import Quality

    async def main():
        rig = await Rig(tmp_path / "j.db").start()
        try:
            rig.states.update(UID, Decimal(1))
            await rig.clock.advance(10)
            old = NOW - timedelta(seconds=60)
            rig.states.update(UID, Decimal(2), measured_at=old, quality=Quality.IMPLAUSIBLE)
            await rig.clock.advance(31)
            return await times_of(rig)
        finally:
            await rig.stop()

    rows = run(main())

    assert rows == [
        (_ms(NOW), Quality.VALID),
        (_ms(NOW + timedelta(seconds=10)), Quality.IMPLAUSIBLE),
    ]


def test_the_storage_strategy_follows_a_changed_class(tmp_path):
    async def two_changes(rig, first):
        for number in (first, first + 1):
            rig.states.update(UID, Decimal(number))
            await rig.clock.advance(2)

    async def main():
        rig = await Rig(tmp_path / "k.db", strategy=None).start()
        try:
            await two_changes(rig, 1)  # a power: at most one row in ten seconds
            (record,) = rig.registry.entities("sgi:1")
            rig.registry.sync_entities(
                "sgi:1",
                [replace(record.description, measurement_class="energy", unit="Wh")],
            )
            await rig.clock.advance(20)
            await two_changes(rig, 10)  # an energy: every change
            await rig.clock.advance(30)
            return await rig.values()
        finally:
            await rig.stop()

    assert run(main()) == [Decimal(1), Decimal(10), Decimal(11)]
