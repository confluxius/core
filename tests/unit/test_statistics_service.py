import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry, entity_uid
from confluxius.core.state import StateManager
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType
from confluxius.storage.database import Database
from confluxius.storage.statistics import StatisticsStore
from confluxius.storage.statistics_service import StatisticsService

START = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
HOUR0 = int(START.timestamp())
POWER = entity_uid("sgi", "1", "ac_power")
COUNTER = entity_uid("sgi", "1", "energy_total")
FLAG = entity_uid("sgi", "1", "flag")


class NoSink:
    def device_saved(self, record):
        pass

    def entity_saved(self, record):
        pass


def make_registry():
    registry = Registry(default_catalog(), NoSink())
    registry.add_device("sgi", "1", name="Inverter")
    for point, cls, unit, behavior in (
        ("ac_power", "power", "W", "measurement"),
        ("energy_total", "energy", "Wh", "total_increasing"),
        ("flag", "other", None, "measurement"),
    ):
        registry.add_entity(
            "sgi:1",
            EntityDescription(
                point=point,
                name=point,
                entity_type=EntityType.SENSOR,
                measurement_class=cls,
                unit=unit,
                value_behavior=behavior,
            ),
        )
    return registry


class Rig:
    def __init__(self, path, *, flush_seconds=300, stored=None, clock=None, bus=None, states=None):
        self.clock = clock or FakeClock(START)
        self.bus = bus or EventBus()
        self.states = states or StateManager(self.clock, self.bus)
        self.db = Database(path)
        self.flush_seconds = flush_seconds
        self.stored = stored or {}

    async def start(self, reopen=False):
        if not reopen:
            await self.db.open(START)
        self.store = StatisticsStore(self.db)
        if self.stored:
            self.store.write([], counters=self.stored)  # a reading stored by a previous session
        stored = await self.store.load_counters()
        self.registry = make_registry()
        self.service = StatisticsService(
            clock=self.clock,
            bus=self.bus,
            registry=self.registry,
            store=self.store,
            offset_for=lambda ts: 3600,
            flush_seconds=self.flush_seconds,
            stored_counters=stored,
        )
        self.tasks = [
            asyncio.ensure_future(self.service.read()),
            asyncio.ensure_future(self.service.flush_periodically()),
        ]
        return self

    async def stop_tasks(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def stop(self):
        await self.stop_tasks()
        await self.db.close()

    async def rows(self, uid=POWER):
        return await self.store.read_hours(uid, 0, 2**40)


def run(coro):
    return asyncio.run(coro)


def test_a_power_gives_a_row_with_mean_minimum_maximum_and_energy(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "a.db").start()
        try:
            rig.states.update(POWER, Decimal(400))
            await rig.clock.advance(300)
            return await rig.rows(), rig.service.counters()
        finally:
            await rig.stop()

    (row,), counters = run(main())

    assert row.period_start == HOUR0 and row.utc_offset_seconds == 3600
    assert row.valid_ms == 300_000
    assert (row.mean, row.minimum, row.maximum) == (400, 400, 400)
    assert row.energy_positive == Decimal(400) * 300 / 3600
    assert row.energy_negative == 0
    assert counters["rows"] == 1 and counters["entities"] == 1


def continuous_and_restarted(tmp_path):
    async def continuous():
        rig = await Rig(tmp_path / "c1.db", flush_seconds=3600).start()
        try:
            rig.states.update(POWER, Decimal(10))
            await rig.clock.advance(1200)
            rig.states.update(POWER, Decimal(30))
            await rig.clock.advance(2400)
            rig.service.drain_and_flush()
            return await rig.rows()
        finally:
            await rig.stop()

    async def restarted():
        first = await Rig(tmp_path / "c2.db", flush_seconds=3600).start()
        first.states.update(POWER, Decimal(10))
        await first.clock.advance(1200)
        await first.stop_tasks()
        first.service.drain_and_flush()  # the platform stops inside the hour
        second = Rig(tmp_path / "c2.db", flush_seconds=3600, clock=first.clock, bus=first.bus)
        second.db = first.db
        second.states = first.states
        await second.start(reopen=True)
        try:
            second.states.update(POWER, Decimal(30))
            await second.clock.advance(2400)
            second.service.drain_and_flush()
            return await second.rows()
        finally:
            await second.stop()

    return run(continuous()), run(restarted())


def test_a_restart_inside_the_hour_gives_the_same_row_as_one_run(tmp_path):
    (whole,), (merged,) = continuous_and_restarted(tmp_path)

    assert merged == whole
    assert whole.valid_ms == 3_600_000


def test_a_counter_counts_against_the_stored_reading_and_not_without_one(tmp_path):
    async def with_baseline():
        rig = await Rig(tmp_path / "k1.db", stored={COUNTER: Decimal(1000)}).start()
        try:
            rig.states.update(COUNTER, Decimal(1005))
            await rig.clock.advance(300)
            return await rig.rows(COUNTER)
        finally:
            await rig.stop()

    async def without():
        rig = await Rig(tmp_path / "k2.db").start()
        try:
            rig.states.update(COUNTER, Decimal(1005))
            await rig.clock.advance(100)
            rig.states.update(COUNTER, Decimal(1007))
            await rig.clock.advance(200)
            return await rig.rows(COUNTER)
        finally:
            await rig.stop()

    (a,) = run(with_baseline())
    (b,) = run(without())

    assert a.increase == 5 and a.mean is None and a.minimum is None
    assert b.increase == 2


def test_truth_values_and_texts_give_no_rows_and_an_unknown_entity_is_skipped(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "t.db").start()
        try:
            rig.states.update(FLAG, True)
            rig.states.update(FLAG, "text")
            rig.states.update("ghost:1:x", Decimal(1))
            await rig.clock.advance(300)
            return await rig.rows(FLAG), await rig.rows("ghost:1:x"), rig.service.counters()
        finally:
            await rig.stop()

    flag_rows, ghost_rows, counters = run(main())

    assert flag_rows == [] and ghost_rows == []
    assert counters["rows"] == 0 and counters["errors"] == 0


def test_a_stale_value_stops_counting_valid_seconds(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "s.db").start()
        try:
            rig.states.set_interval(POWER, 5)
            rig.states.update(POWER, Decimal(50))
            await rig.clock.advance(20)
            rig.states.all()  # the sweep notices that nothing arrived: stale
            await rig.clock.advance(300)
            return await rig.rows()
        finally:
            await rig.stop()

    (row,) = run(main())

    assert row.valid_ms == 20_000


def test_numbers_at_the_decimal_limit_and_a_failing_store_do_not_end_the_tasks(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "x.db").start()
        try:
            rig.states.update(POWER, Decimal("9E+999999"))
            await rig.clock.advance(300)
            overflow = rig.service.counters()["errors"]
            await rig.db.close()  # the next flush goes into a closed database
            rig.states.update(POWER, Decimal(1))
            await rig.clock.advance(300)
            return overflow, rig.service.counters()["errors"], [not t.done() for t in rig.tasks]
        finally:
            await rig.stop_tasks()

    overflow, errors, alive = run(main())

    assert overflow >= 1
    assert errors > overflow
    assert alive == [True, True]


def test_drain_and_flush_hands_over_the_rest_and_discard_stops_listening(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "d.db", flush_seconds=3600).start()
        try:
            rig.states.update(POWER, Decimal(7))
            await rig.clock.advance(100)
            await rig.stop_tasks()
            rig.states.update(POWER, Decimal(9))  # still queued on the bus
            rig.service.drain_and_flush()
            after_drain = await rig.rows()
            rig.service.discard()
            rig.states.update(POWER, Decimal(11))
            return after_drain, rig.service.counters()["rows"]
        finally:
            await rig.db.close()

    rows, written = run(main())

    assert rows and rows[0].valid_ms == 100_000
    assert written == 1


def test_a_crash_does_not_count_the_increase_twice(tmp_path):
    async def main():
        first = await Rig(tmp_path / "crash.db", stored={COUNTER: Decimal(1000)}).start()
        first.states.update(COUNTER, Decimal(1010))
        await first.clock.advance(300)  # flushed: 10 counted, the last value 1010 stored
        await first.stop_tasks()  # a power loss: no drain, no further flush
        second = Rig(tmp_path / "crash.db", clock=first.clock, bus=EventBus())
        second.db = first.db
        await second.start(reopen=True)
        try:
            second.states.update(COUNTER, Decimal(1012))
            await second.clock.advance(300)
            return await second.rows(COUNTER)
        finally:
            await second.stop()

    rows = run(main())

    assert sum(r.increase for r in rows) == 12


def test_a_jump_of_the_wall_clock_is_not_counted_as_valid_time(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "jump.db", flush_seconds=3600).start()
        try:
            rig.states.update(POWER, Decimal(3000))
            await rig.clock.advance(100)
            rig.clock.set_utc(rig.clock.utc_now() + timedelta(hours=6))  # a time sync after boot
            await rig.clock.advance(100)
            rig.service.drain_and_flush()
            return await rig.rows()
        finally:
            await rig.stop()

    rows = run(main())

    assert sum(r.valid_ms for r in rows) == 200_000
    assert len(rows) == 1


def test_rows_count_only_parts_the_database_merged(tmp_path):
    async def main():
        rig = await Rig(tmp_path / "rows.db").start()
        try:
            await rig.db.call(
                lambda conn: conn.executescript(
                    "CREATE TRIGGER no_stats BEFORE INSERT ON statistics"
                    " BEGIN SELECT RAISE(ABORT, 'test'); END;"
                )
            )
            rig.states.update(POWER, Decimal(5))
            await rig.clock.advance(300)
            await rig.db.call(lambda conn: None)
            return rig.service.counters()["rows"]
        finally:
            await rig.stop()

    assert run(main()) == 0


def become(registry, cls, unit, behavior, point="ac_power"):
    """The description of one entity changes while the platform runs."""
    registry.sync_entities(
        "sgi:1",
        [
            replace(record.description, measurement_class=cls, unit=unit, value_behavior=behavior)
            if record.description.point == point
            else record.description
            for record in registry.entities("sgi:1")
        ],
    )


def readings(rig, *values):
    async def feed():
        for number in values:
            rig.states.update(POWER, Decimal(number))
            await rig.clock.advance(60)

    return feed()


def changing(tmp_path, *steps):
    """`steps`: a description to switch to (class, unit, behaviour), or values to publish.
    Returns the stored rows of the entity."""

    async def main():
        rig = await Rig(tmp_path / "k.db", flush_seconds=3000).start()
        try:
            for step in steps:
                if isinstance(step, tuple):
                    become(rig.registry, *step)
                else:
                    await readings(rig, *step)
            rig.service.drain_and_flush()
            return await rig.rows()
        finally:
            await rig.stop()

    return run(main())


MEASUREMENT = ("power", "W", "measurement")
METER = ("energy", "Wh", "total_increasing")


def test_a_value_that_becomes_a_counter_is_counted_without_a_restart(tmp_path):
    (row,) = changing(tmp_path, [10], METER, [100, 130])

    assert row.increase == Decimal(30)  # 100 is only where counting starts
    assert row.mean == Decimal(10)  # what was collected before stays a measurement


def test_a_counter_that_becomes_a_value_stops_counting(tmp_path):
    (row,) = changing(tmp_path, METER, [100, 130], MEASUREMENT, [500, 700])

    assert row.increase == Decimal(30)
    assert row.mean is not None and row.maximum == Decimal(700)


def test_a_reading_is_no_baseline_after_a_kind_change(tmp_path):
    (row,) = changing(tmp_path, METER, [100, 130], MEASUREMENT, [5], METER, [1000, 1040])

    assert row.increase == Decimal(70)  # 30 + 40, and nothing for the way from 130 to 1000
