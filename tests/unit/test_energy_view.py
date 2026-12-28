"""The service behind the energy page: window, first day, curve and what it keeps."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from test_balance import BERLIN, CAL, H, entity, grid_meters, row

from confluxius.core.clock import FakeClock
from confluxius.core.registry import EntityRecord
from confluxius.core.state import Quality
from confluxius.energy_view import KEPT, EnergyViews
from confluxius.storage.database import Database
from confluxius.storage.history import QUALITY_CODE, VALUE_TYPE, HistoryStore, RawRow
from confluxius.storage.states import encode_value
from confluxius.storage.statistics import StatisticsStore

PV = entity("wr", "ac", "pv_production")
NOW = datetime(2026, 12, 27, 14, 30, tzinfo=BERLIN)


def at(*args):
    return int(datetime(*args, tzinfo=BERLIN).timestamp())


class CountingStatistics(StatisticsStore):
    def __init__(self, db):
        super().__init__(db)
        self.reads = []

    async def read_hours_of(self, uids, start_s, end_s):
        self.reads.append((start_s, end_s))
        await asyncio.sleep(0)
        return await super().read_hours_of(uids, start_s, end_s)


class Plant:
    """A real database with one inverter and one grid meter, first hour 2026-11-10 08:00."""

    def __init__(self, db):
        self.records: list[EntityRecord] = [PV, *grid_meters()]
        self.clock = FakeClock(NOW.astimezone(UTC))
        self.statistics = CountingStatistics(db)
        self.history = HistoryStore(db)
        self.place = {"latitude": 50.0, "longitude": 8.0}
        self.views = EnergyViews(
            statistics=lambda: self.statistics,
            history=lambda: self.history,
            entities=lambda: self.records,
            calendar=lambda: CAL if self.place else None,
            place=lambda: self.place,
            zone=lambda: BERLIN,
            clock=self.clock,
            write_delay=lambda: 300.0,
        )

    def fill(self, first, last, production=1000):
        rows = []
        for start in range(first, last, H):
            rows += [
                row("wr:ac", start, positive=production, offset=3600),
                row("meter:import", start, increase="0.3", offset=3600),
                row("meter:export", start, increase="0.21", offset=3600),
            ]
        self.statistics.write(rows)

    def powers(self, first, last, step=60, value=500):
        kind = VALUE_TYPE[encode_value(Decimal(1))[0]]
        self.history.write(
            [
                RawRow("wr:ac", t * 1000, kind, str(value), QUALITY_CODE[Quality.VALID])
                for t in range(first, last, step)
            ]
        )

    async def get(self, span, *day):
        return await self.views.get(span, date(*day))


def with_plant(tmp_path, body):
    async def main():
        db = Database(tmp_path / "confluxius.db")
        await db.open(NOW)
        try:
            plant = Plant(db)
            plant.fill(at(2026, 11, 10, 8), at(2026, 12, 27, 14))
            await plant.statistics.count()  # written before the first view
            return await body(plant)
        finally:
            await db.close()

    return asyncio.run(main())


def test_today_reaches_to_the_last_full_hour(tmp_path):
    async def body(plant):
        return await plant.get("day", 2026, 12, 27)

    found = with_plant(tmp_path, body)
    assert (found.start, found.until) == (
        datetime(2026, 12, 27, tzinfo=BERLIN),
        datetime(2026, 12, 27, 14, tzinfo=BERLIN),
    )
    assert found.first_day == "2026-11-10"
    assert found.view.total.hours == 14
    assert found.view.total.values["pv_production"].value_kwh == 14
    assert (found.span, found.day, found.zone) == ("day", "2026-12-27", "Europe/Berlin")


def test_hours_before_the_first_data_are_not_missing(tmp_path):
    async def body(plant):
        return await plant.get("month", 2026, 11, 5), plant.statistics.reads

    found, reads = with_plant(tmp_path, body)
    assert found.view.total.hours == 24 * 20 + 16
    assert found.hints == []
    assert min(start for start, _ in reads) == at(2026, 11, 10, 8)


def test_a_day_before_the_first_data_is_empty(tmp_path):
    async def body(plant):
        return await plant.get("day", 2026, 10, 1)

    found = with_plant(tmp_path, body)
    assert found.view.total is None
    assert found.curve is None


def test_a_finished_view_is_read_once(tmp_path):
    async def body(plant):
        first = await plant.get("month", 2026, 11, 20)
        count = len(plant.statistics.reads)
        plant.clock.set_utc(plant.clock.utc_now() + timedelta(days=300))
        second = await plant.get("month", 2026, 11, 3)  # another day of the same month
        return first, second, count, len(plant.statistics.reads)

    first, second, before, after = with_plant(tmp_path, body)
    assert second.view is first.view
    assert before == after


@pytest.mark.parametrize(("span", "seconds"), [("day", 60), ("month", 60), ("year", 900)])
def test_a_running_view_is_read_again_after_its_time(tmp_path, span, seconds):
    async def body(plant):
        counts = []
        for wait in (0, seconds - 1, 2):
            await plant.clock.advance(wait)
            await plant.get(span, 2026, 12, 27)
            counts.append(len(plant.statistics.reads))
        return counts

    first, kept, again = with_plant(tmp_path, body)
    assert first == kept < again


def test_a_late_row_in_the_time_of_a_kept_view_counts(tmp_path):
    async def body(plant):
        before = await plant.get("day", 2026, 11, 20)
        plant.fill(at(2026, 12, 1, 5), at(2026, 12, 1, 6))
        await plant.statistics.count()
        same = await plant.get("day", 2026, 11, 20)
        plant.fill(at(2026, 11, 20, 5), at(2026, 11, 20, 6), production=700)
        await plant.statistics.count()
        return before, same, await plant.get("day", 2026, 11, 20)

    before, same, after = with_plant(tmp_path, body)
    assert same is before
    values = [v.view.total.values["pv_production"].value_kwh for v in (before, after)]
    assert values[1] - values[0] == Decimal("0.7")


def test_a_changed_role_or_place_counts_at_once(tmp_path):
    async def body(plant):
        first = await plant.get("month", 2026, 11, 20)
        plant.records = [PV, grid_meters()[0]]
        second = await plant.get("month", 2026, 11, 20)
        plant.place = {}
        third = await plant.get("month", 2026, 11, 20)
        return first, second, third

    first, second, third = with_plant(tmp_path, body)
    assert first.hints == []
    assert [h.code for h in second.hints] == ["missing_role"]
    assert third is not second


def test_two_requests_for_one_view_compute_it_once(tmp_path):
    async def body(plant):
        found = await asyncio.gather(*(plant.get("year", 2026, 12, 27) for _ in range(3)))
        return found, plant.statistics.reads

    found, reads = with_plant(tmp_path, body)
    assert found[0] is found[1] is found[2]
    assert len(reads) == len(set(reads))


def test_only_some_views_are_kept(tmp_path):
    async def body(plant):
        for i in range(KEPT + 3):
            await plant.views.get("day", date(2026, 11, 11) + timedelta(days=i))
        return plant.views.kept

    assert with_plant(tmp_path, body) == KEPT


def test_the_database_reads_a_month_at_most_at_once(tmp_path):
    async def body(plant):
        await plant.get("year", 2026, 12, 27)
        return plant.statistics.reads

    reads = with_plant(tmp_path, body)
    assert len(reads) == 2
    assert all(end - start <= 31 * 24 * H for start, end in reads)


def test_the_curve_of_today_ends_now(tmp_path):
    async def body(plant):
        plant.powers(at(2026, 12, 27, 11), at(2026, 12, 27, 14, 30))
        return await plant.get("day", 2026, 12, 27)

    curve = with_plant(tmp_path, body).curve
    assert set(curve) == {"pv_production"}  # the grid meter only counts
    slots = curve["pv_production"]
    assert len(slots) == 58
    assert slots[44:] == [500] * 14
    assert slots[0] == 0  # night
    assert slots[43] is None


def test_no_curve_without_raw_values(tmp_path):
    async def body(plant):
        gone = await plant.get("day", 2026, 12, 20)
        plant.powers(at(2026, 12, 19, 10), at(2026, 12, 19, 12))
        plant.history = None
        return gone.curve, (await plant.get("day", 2026, 12, 19)).curve

    assert with_plant(tmp_path, body) == (None, None)


def test_a_day_with_very_many_values_has_a_curve_too(tmp_path):
    async def body(plant):
        plant.powers(at(2026, 12, 20, 10), at(2026, 12, 20, 14), step=1)
        return (await plant.get("day", 2026, 12, 20)).curve

    assert with_plant(tmp_path, body)["pv_production"][40:56] == [500] * 16


def test_without_statistics_there_is_no_view(tmp_path):
    async def body(plant):
        plant.statistics = None
        return await plant.get("day", 2026, 12, 27)

    assert with_plant(tmp_path, body) is None


def test_no_assigned_entity_at_all(tmp_path):
    async def body(plant):
        plant.records = []
        return await plant.get("day", 2026, 12, 27)

    found = with_plant(tmp_path, body)
    assert found.view.total is None
    assert found.first_day is None
    assert [h.code for h in found.hints] == ["missing_role"] * 3


def test_today_is_the_day_of_the_place(tmp_path):
    async def body(plant):
        plant.clock.set_utc(datetime(2026, 12, 31, 23, 30, tzinfo=UTC))
        found = await plant.get("day", 2027, 1, 1)
        return plant.views.today(), found.view.total

    assert with_plant(tmp_path, body) == (date(2027, 1, 1), None)


def test_an_hour_counts_once_its_last_minutes_are_written(tmp_path):
    async def body(plant):
        found = []
        for minute in (1, 5, 6):
            plant.clock.set_utc(datetime(2026, 12, 27, 14, minute, tzinfo=BERLIN).astimezone(UTC))
            await plant.clock.advance(61)
            found.append((await plant.get("day", 2026, 12, 27)).until.hour)
        plant.clock.set_utc(datetime(2026, 12, 28, 0, 1, tzinfo=BERLIN).astimezone(UTC))
        await plant.clock.advance(61)
        yesterday = await plant.get("day", 2026, 12, 27)
        return found, yesterday.until.hour, (await plant.get("day", 2026, 12, 28)).view.total

    assert with_plant(tmp_path, body) == ([13, 14, 14], 23, None)


def test_a_gap_before_the_window_is_read(tmp_path):
    async def body(plant):
        plant.fill(at(2026, 12, 27, 14), at(2026, 12, 27, 15))
        await plant.get("day", 2026, 12, 27)
        return plant.statistics.reads

    assert min(start for start, _ in with_plant(tmp_path, body)) == at(2026, 12, 25)


def test_a_device_added_later_leaves_the_curve_of_the_days_before(tmp_path):
    second = entity("wr2", "ac", "pv_production")

    async def body(plant):
        for day in (25, 26):
            plant.powers(at(2026, 12, day, 9), at(2026, 12, day, 16))
        plant.records = [PV, second, *grid_meters()]
        plant.statistics.write(
            [
                row("wr2:ac", at(2026, 12, 26, h), positive=100, offset=3600)
                for h in (12, 13, 14, 15)
            ]
        )
        kind = VALUE_TYPE[encode_value(Decimal(1))[0]]
        good = QUALITY_CODE[Quality.VALID]
        plant.history.write(
            [
                RawRow("wr2:ac", t * 1000, kind, "100", good)
                for t in range(at(2026, 12, 26, 12), at(2026, 12, 26, 16), 60)
            ]
        )
        await plant.statistics.count()
        return [(await plant.get("day", 2026, 12, d)).curve["pv_production"] for d in (25, 26)]

    before, added = with_plant(tmp_path, body)
    assert before[36:64] == [500] * 28
    assert added[36:64] == [500] * 12 + [600] * 16


def test_a_curve_without_any_measured_value_is_none(tmp_path):
    async def body(plant):
        # values of another device of the plant only: the inverter sent no power this day
        plant.records = [PV, entity("bat", "out", "battery_discharge"), *grid_meters()]
        plant.statistics.write([row("bat:out", at(2026, 12, 20, 1), positive=5, offset=3600)])
        await plant.statistics.count()
        kind = VALUE_TYPE[encode_value(Decimal(1))[0]]
        start = at(2026, 12, 20, 1)
        plant.history.write(
            [
                RawRow("bat:out", t * 1000, kind, "5", QUALITY_CODE[Quality.VALID])
                for t in range(start, start + H, 60)
            ]
        )
        return (await plant.get("day", 2026, 12, 20)).curve

    assert set(with_plant(tmp_path, body)) == {"battery_discharge"}
