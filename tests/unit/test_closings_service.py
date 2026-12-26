import asyncio
import json
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from confluxius.closings import ClosingService
from confluxius.core.balance import Assignment, Source
from confluxius.core.clock import FakeClock
from confluxius.core.closings import day_bounds
from confluxius.core.statistics import StatRow
from confluxius.storage.closings import CLOSINGS_MIGRATIONS, list_range
from confluxius.storage.closings_settings import ClosingsSettings
from confluxius.storage.database import Database
from confluxius.storage.statistics import StatisticsStore

BERLIN = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 3, 1, tzinfo=UTC)
UIDS = {"pv_production": "u:pv", "grid_import": "u:in", "grid_export": "u:out"}


def make_assignment(ids=None, missing=()):
    ids = ids or {q: f"sensor.{q}" for q in UIDS}
    sources = {
        q: [Source(uid, ids[q], "dev", q, q, "counter", "kWh", 0, "increase", Decimal(1))]
        for q, uid in UIDS.items()
    }
    return Assignment(sources=sources, missing=list(missing), findings=[], power={})


def day_rows(day, zone, *, skip=(), value="1"):
    """One counter row per hour and entity for a local day; `skip` lists local hours."""
    start, end = day_bounds(day, zone)
    rows = []
    for hour_start in range(start, end, 3600):
        local_hour = (hour_start - start) // 3600
        if local_hour in skip:
            continue
        offset = datetime.fromtimestamp(hour_start, UTC).astimezone(zone).utcoffset()
        for uid in UIDS.values():
            rows.append(
                StatRow(
                    uid,
                    hour_start,
                    int(offset.total_seconds()),
                    3_600_000,
                    None,
                    None,
                    None,
                    Decimal(value),
                    None,
                    None,
                )
            )
    return rows


def at(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


class Rig:
    def __init__(self, tmp_path, *, zone=UTC, start=NOW, lookback=14, wait=120):
        self.tmp_path = tmp_path
        self.zone = zone
        self.clock = FakeClock(start)
        self.assignment = make_assignment()
        self.lookback, self.wait = lookback, wait

    async def __aenter__(self):
        self.stats_db = Database(self.tmp_path / "stats.db")
        await self.stats_db.open(NOW)
        self.closings_db = Database(
            self.tmp_path / "closings.db", migrations=CLOSINGS_MIGRATIONS, thread_name="closings"
        )
        await self.closings_db.open(NOW)
        self.store = StatisticsStore(self.stats_db)
        self.service = ClosingService(
            self.closings_db,
            self.store,
            clock=self.clock,
            assignment=lambda: self.assignment,
            calendar=lambda: None,
            zone=lambda: self.zone,
            settings=ClosingsSettings(True, self.wait, self.lookback),
        )
        return self

    async def __aexit__(self, *exc):
        await self.stats_db.close()
        await self.closings_db.close()

    async def write(self, rows):
        self.store.write(rows)
        await self.stats_db.call(lambda conn: None)  # returns after the queued writes

    async def closings(self):
        return await self.closings_db.call(
            lambda conn: list_range(conn, "0000-00-00", "9999-99-99", all_versions=True)
        )

    async def set_time(self, moment):
        await self.clock.advance((moment - self.clock.utc_now()).total_seconds())


def run(tmp_path, body, **kwargs):
    async def main():
        async with Rig(tmp_path, **kwargs) as rig:
            return await body(rig)

    return asyncio.run(main())


def summary(rows):
    return [(c.day, c.version, c.reason) for c in rows]


def test_a_finished_day_is_closed_once_with_version_1(tmp_path):
    async def body(rig):
        await rig.write(day_rows(date(2026, 2, 28), UTC))
        await rig.set_time(at(2026, 3, 1, 3))
        written = await rig.service.check(recheck=False)
        return written, await rig.closings()

    written, rows = run(tmp_path, body)

    (closing,) = rows
    content = json.loads(closing.content)
    assert (written, summary(rows)) == (1, [("2026-02-28", 1, "closed")])
    assert (content["hours"], content["complete"]) == (24, True)
    assert content["values"]["pv_production"]["energy_kwh"] == "24.000000000"
    assert json.loads(closing.roles)["grid_import"] == ["sensor.grid_import"]
    assert closing.zone == "UTC" and closing.end_s - closing.start_s == 86400


def test_a_second_check_writes_nothing_more(tmp_path):
    async def body(rig):
        await rig.write(day_rows(date(2026, 2, 28), UTC))
        await rig.set_time(at(2026, 3, 1, 3))
        await rig.service.check(recheck=False)
        return (
            await rig.service.check(recheck=False),
            await rig.service.check(recheck=True),
            await rig.closings(),
        )

    first, second, rows = run(tmp_path, body)

    assert (first, second, len(rows)) == (0, 0, 1)


def test_the_day_waits_for_the_wait_time(tmp_path):
    async def body(rig):
        await rig.write(day_rows(date(2026, 2, 28), UTC))
        await rig.set_time(at(2026, 3, 1, 1, 30))
        early = await rig.service.check(recheck=False)
        await rig.clock.advance(31 * 60)
        late = await rig.service.check(recheck=False)
        return early, late

    assert run(tmp_path, body) == (0, 1)


def test_late_data_makes_version_2_and_keeps_version_1(tmp_path):
    async def body(rig):
        day = date(2026, 2, 28)
        await rig.write(day_rows(day, UTC, skip=(10, 11)))
        await rig.set_time(at(2026, 3, 1, 3))
        await rig.service.check(recheck=False)
        await rig.write(day_rows(day, UTC))  # the missing hours arrive
        await rig.service.check(recheck=True)
        return await rig.closings()

    first, second = run(tmp_path, body)

    assert summary([first, second]) == [("2026-02-28", 1, "closed"), ("2026-02-28", 2, "late_data")]
    assert json.loads(first.content)["complete"] is False
    assert json.loads(second.content)["complete"] is True


def test_two_role_changes_make_versions_2_and_3_in_order(tmp_path):
    base = {q: f"sensor.{q}" for q in UIDS}

    async def body(rig):
        await rig.write(day_rows(date(2026, 2, 28), UTC))
        await rig.set_time(at(2026, 3, 1, 3))
        await rig.service.check(recheck=False)
        rig.assignment = make_assignment({**base, "grid_import": "sensor.a"})
        await rig.service.check(recheck=True)
        rig.assignment = make_assignment({**base, "grid_import": "sensor.b"})
        await rig.service.check(recheck=True)
        await rig.service.check(recheck=True)  # unchanged: nothing more
        return await rig.closings()

    assert summary(run(tmp_path, body)) == [
        ("2026-02-28", 1, "closed"),
        ("2026-02-28", 2, "roles_changed"),
        ("2026-02-28", 3, "roles_changed"),
    ]


def test_without_recheck_closed_days_are_not_recomputed(tmp_path):
    async def body(rig):
        day = date(2026, 2, 28)
        await rig.write(day_rows(day, UTC, skip=(10,)))
        await rig.set_time(at(2026, 3, 1, 3))
        await rig.service.check(recheck=False)
        await rig.write(day_rows(day, UTC))
        written = await rig.service.check(recheck=False)
        return written, len(await rig.closings())

    assert run(tmp_path, body) == (0, 1)


def test_days_without_data_and_without_required_roles_are_skipped(tmp_path):
    async def body(rig):
        await rig.write(day_rows(date(2026, 2, 28), UTC))
        await rig.set_time(at(2026, 3, 1, 3))
        rig.assignment = make_assignment(missing=["grid_export"])
        without_roles = await rig.service.check(recheck=False)
        rig.assignment = make_assignment()
        later = await rig.service.check(recheck=False)  # the days before 02-28 have no rows
        return without_roles, later, summary(await rig.closings())

    assert run(tmp_path, body) == (0, 1, [("2026-02-28", 1, "closed")])


def test_the_changeover_day_has_23_hours(tmp_path):
    async def body(rig):
        await rig.write(day_rows(date(2025, 3, 30), BERLIN))
        await rig.set_time(at(2025, 3, 31, 6))
        await rig.service.check(recheck=False)
        (closing,) = await rig.closings()
        return closing

    closing = run(tmp_path, body, zone=BERLIN, start=at(2025, 3, 31, 0))

    assert json.loads(closing.content)["hours"] == 23
    assert (closing.end_s - closing.start_s) / 3600 == 23 and closing.zone == "Europe/Berlin"


def test_thirty_days_with_gaps_in_fast_forward(tmp_path):
    first = date(2026, 3, 1)
    gaps = {5: (10, 11, 12), 12: (0, 1), 20: tuple(range(8, 16))}

    async def body(rig):
        for n in range(30):
            day = first + timedelta(days=n)
            await rig.write(day_rows(day, UTC, skip=gaps.get(n, ())))
            end = datetime.combine(day + timedelta(days=1), time.min, UTC)
            await rig.set_time(end + timedelta(hours=3))
            await rig.service.check(recheck=False)
        return await rig.closings()

    rows = run(tmp_path, body, start=at(2026, 3, 1, 0))

    assert [c.day for c in rows] == [(first + timedelta(days=n)).isoformat() for n in range(30)]
    assert all(c.version == 1 for c in rows)
    incomplete = {c.day for c in rows if not json.loads(c.content)["complete"]}
    assert incomplete == {(first + timedelta(days=n)).isoformat() for n in gaps}


def test_a_late_start_closes_only_the_lookback_window(tmp_path):
    async def body(rig):
        for n in range(30):
            await rig.write(day_rows(date(2026, 3, 1) + timedelta(days=n), UTC))
        await rig.set_time(at(2026, 3, 31, 3))
        await rig.service.check(recheck=True)
        return await rig.closings()

    rows = run(tmp_path, body, start=at(2026, 3, 1, 0))

    assert len(rows) == 14
    assert (rows[0].day, rows[-1].day) == ("2026-03-17", "2026-03-30")


def test_a_gap_that_is_filled_later_becomes_version_2_only_for_that_day(tmp_path):
    async def body(rig):
        for n in range(3):
            day = date(2026, 3, 1) + timedelta(days=n)
            await rig.write(day_rows(day, UTC, skip=(4,) if n == 1 else ()))
        await rig.set_time(at(2026, 3, 4, 3))
        await rig.service.check(recheck=False)
        await rig.write(day_rows(date(2026, 3, 2), UTC))
        await rig.service.check(recheck=True)
        return summary(await rig.closings())

    assert run(tmp_path, body, start=at(2026, 3, 1, 0)) == [
        ("2026-03-01", 1, "closed"),
        ("2026-03-02", 1, "closed"),
        ("2026-03-02", 2, "late_data"),
        ("2026-03-03", 1, "closed"),
    ]


def with_second_inverter(*, orphaned=False):
    found = make_assignment()
    second = Source(
        "u:pv2", "sensor.pv2", "dev2", "pv_production", "pv_production", "counter", "kWh", 0,
        "increase", Decimal(1), orphaned=orphaned,
    )  # fmt: skip
    found.sources["pv_production"].append(second)
    return found


def second_rows(day):
    return [replace(r, entity_uid="u:pv2") for r in day_rows(day, UTC) if r.entity_uid == "u:pv"]


def test_adding_a_device_does_not_rewrite_closed_days(tmp_path):
    async def body(rig):
        await rig.write(day_rows(date(2026, 2, 27), UTC) + day_rows(date(2026, 2, 28), UTC))
        await rig.set_time(at(2026, 3, 1, 3))
        await rig.service.check(recheck=False)
        rig.assignment = with_second_inverter()
        await rig.service.check(recheck=True)  # it has no row yet
        await rig.write(day_rows(date(2026, 3, 1), UTC) + second_rows(date(2026, 3, 1)))
        await rig.service.check(recheck=True)
        return await rig.closings()

    rows = run(tmp_path, body)
    assert summary(rows) == [("2026-02-27", 1, "closed"), ("2026-02-28", 1, "closed")]


def test_removing_a_device_does_not_rewrite_closed_days(tmp_path):
    async def body(rig):
        day = date(2026, 2, 28)
        rig.assignment = with_second_inverter()
        await rig.write(day_rows(day, UTC) + second_rows(day))
        await rig.set_time(at(2026, 3, 1, 3))
        await rig.service.check(recheck=False)
        rig.assignment = with_second_inverter(orphaned=True)
        await rig.service.check(recheck=True)
        return await rig.closings()

    [closing] = run(tmp_path, body)
    assert json.loads(closing.content)["values"]["pv_production"]["energy_kwh"] == "48.000000000"
    assert json.loads(closing.roles)["pv_production"] == ["sensor.pv2", "sensor.pv_production"]


def test_a_day_without_a_required_role_is_not_closed(tmp_path):
    async def body(rig):
        rig.assignment.sources["grid_import"][0] = replace(
            rig.assignment.sources["grid_import"][0], orphaned=True
        )
        await rig.write(day_rows(date(2026, 2, 27), UTC))
        rest = [r for r in day_rows(date(2026, 2, 28), UTC) if r.entity_uid != "u:in"]
        await rig.write(rest)
        await rig.set_time(at(2026, 3, 1, 3))
        await rig.service.check(recheck=False)
        return await rig.closings()

    assert summary(run(tmp_path, body)) == [("2026-02-27", 1, "closed")]
