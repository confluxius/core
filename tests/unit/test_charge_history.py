"""The state of charge over one day, from a real database."""

import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal as D
from zoneinfo import ZoneInfo

import pytest
from test_battery_groups import translator
from test_battery_storages import LEVEL, level
from test_battery_storages import World as Storages
from test_web_access import VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.battery_storages import BatteryStorages
from confluxius.charge_history import ChargeHistory
from confluxius.core.clock import FakeClock
from confluxius.core.state import Quality
from confluxius.core.statistics import StatRow
from confluxius.storage.database import Database
from confluxius.storage.history import QUALITY_CODE, VALUE_TYPE, HistoryStore, RawRow
from confluxius.storage.states import encode_value
from confluxius.storage.statistics import StatisticsStore
from confluxius.web.api import create_app

BERLIN = ZoneInfo("Europe/Berlin")
NUMBER = VALUE_TYPE[encode_value(D(1))[0]]
UID = "sma:w:soc"
DAY = date(2026, 12, 28)
MINUTE, HOUR = 60, 3600


def at(*args):
    return int(datetime(*args, tzinfo=BERLIN).timestamp())


MIDNIGHT = at(2026, 12, 28)


class Site:
    def __init__(self, db, now=(2026, 12, 28, 14, 20)):
        self.clock = FakeClock(datetime(*now, tzinfo=BERLIN).astimezone(UTC))
        self.statistics, self.history = StatisticsStore(db), HistoryStore(db)
        self.stores = True
        self.world = Storages()
        self.world.device("sma", "w", "Speicher", level(role=LEVEL))
        self.storages = BatteryStorages(
            registry=self.world.registry,
            groups=self.world.service,
            role_source=lambda r: "profile",
            history=ChargeHistory(
                history=lambda: self.history if self.stores else None,
                statistics=lambda: self.statistics if self.stores else None,
                clock=self.clock,
                zone=lambda: BERLIN,
            ),
        )

    def raw(self, *values, uid=UID):
        """(seconds after midnight, value); None: not available."""
        self.history.write(
            [
                RawRow(uid, (MIDNIGHT + t) * 1000, NUMBER, None if v is None else str(v),
                       QUALITY_CODE[Quality.UNAVAILABLE if v is None else Quality.VALID])
                for t, v in values
            ]
        )  # fmt: skip

    def hours(self, *values):
        """(hour of the day, mean, minutes with a valid value)."""
        self.statistics.write(
            [
                StatRow(UID, MIDNIGHT + h * HOUR, 3600, m * 60_000, D(str(v)), D(str(v)), D(str(v)),
                        None, None, None)
                for h, v, m in values
            ]
        )  # fmt: skip

    async def item(self, day=DAY):
        (item,) = (await self.storages.curve(day, "de"))["items"]
        return item


def play(tmp_path, body, **more):
    async def main():
        db = Database(tmp_path / "confluxius.db")
        await db.open(datetime(2026, 12, 28, tzinfo=UTC))
        try:
            return await body(Site(db, **more))
        finally:
            await db.close()

    return asyncio.run(main())


def test_curve_of_a_day(tmp_path):
    async def body(site):
        site.raw(*((t, 20 + t / HOUR) for t in range(0, 14 * HOUR + 20 * MINUTE, 2 * MINUTE)))
        return await site.storages.curve(DAY, "de")

    found = play(tmp_path, body)
    assert (found["date"], found["zone"]) == ("2026-12-28", "Europe/Berlin")
    assert found["start"] == "2026-12-27T23:00:00+00:00"
    (item,) = found["items"]
    assert (item["name"], item["entity_id"], item["slot_seconds"]) == (
        "Speicher", "sensor.w_soc", 900,
    )  # fmt: skip
    assert len(item["values"]) == 14 * 4 + 1  # up to 14:15, the last full quarter
    assert (item["values"][0], item["values"][40]) == ("20", "30")


def test_a_gap_stays_a_gap(tmp_path):
    async def body(site):
        steady = [(t, 50) for t in range(0, 14 * HOUR, 2 * MINUTE) if not 11 <= t / HOUR < 12]
        site.raw(*sorted([*steady, (11 * HOUR, None)]))
        return await site.item()

    values = play(tmp_path, body)["values"]
    assert values[43:49] == ["50", None, None, None, None, "50"]


def test_a_value_every_ten_minutes_has_no_gaps(tmp_path):
    async def body(site):
        site.raw(*((t, 50) for t in range(0, 14 * HOUR + 20 * MINUTE, 10 * MINUTE)))
        return await site.item()

    assert set(play(tmp_path, body)["values"]) == {"50"}


def test_the_value_before_midnight_reaches_into_the_day(tmp_path):
    async def body(site):
        site.raw((-5 * MINUTE, 40), (20 * MINUTE, 41))
        return await site.item()

    assert play(tmp_path, body)["values"][0] == "40"


def test_lowest_and_highest(tmp_path):
    async def body(site):
        def value(t):
            quarter = t // (15 * MINUTE)
            return {27: 23, 30: 23, 50: 97, 52: 97}.get(quarter, 60)

        site.raw(*((t, value(t)) for t in range(0, 14 * HOUR, MINUTE)))
        return await site.item()

    item = play(tmp_path, body)
    assert item["lowest"] == {"value": "23", "at": "2026-12-28T05:45:00+00:00"}
    assert item["highest"] == {"value": "97", "at": "2026-12-28T11:30:00+00:00"}


def test_hours_when_raw_values_are_gone(tmp_path):
    async def body(site):
        site.hours((0, 40, 60), (1, "41.6", 30), (2, 42, 29), (4, 44, 60))
        return await site.item()

    item = play(tmp_path, body)
    assert item["slot_seconds"] == 3600
    assert item["values"] == ["40", "42", None, None, "44", *[None] * 9]
    assert item["highest"] == {"value": "44", "at": "2026-12-28T03:00:00+00:00"}


def test_nothing_stored(tmp_path):
    async def body(site):
        return await site.item()

    item = play(tmp_path, body)
    assert (item["values"], item["lowest"], item["highest"]) == ([], None, None)


def test_without_history_and_statistics(tmp_path):
    async def body(site):
        site.stores = False
        return await site.item()

    assert play(tmp_path, body)["values"] == []


def test_without_a_storage(tmp_path):
    async def body(site):
        site.world.registry.orphan_device("sma:w")
        return await site.storages.curve(DAY, "de")

    assert play(tmp_path, body)["items"] == []


@pytest.mark.parametrize(("day", "count"), [((2027, 3, 28), 92), ((2027, 10, 31), 100)])
def test_days_of_23_and_25_hours(tmp_path, day, count):
    async def body(site):
        site.history.write(
            [RawRow(UID, at(*day, 12) * 1000, NUMBER, "50", QUALITY_CODE[Quality.VALID])]
        )
        return await site.item(date(*day))

    assert len(play(tmp_path, body, now=(2027, 12, 1))["values"]) == count


def test_route(tmp_path):
    async def body(site):
        app = create_app(
            FakeProvider(), translator(), auth=FakeGate(), storages=site.storages, ui_dist=None
        )

        async def get(query, token=VIEWER):
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            return await request(app, f"/api/v1/storages/curve{query}", headers=headers)

        assert (await get("")).json()["date"] == "2026-12-28"
        assert (await get("?date=2026-12-27")).json()["date"] == "2026-12-27"
        assert (await get("", token=None)).status_code == 401
        for wrong in ("2026-12-29", "1999-12-31", "gestern", "20261227"):
            answer = await get(f"?date={wrong}")
            assert (answer.status_code, answer.json()["error"]["code"]) == (
                422,
                "invalid_parameter",
            )

    play(tmp_path, body)
    none = create_app(FakeProvider(), translator(), ui_dist=None)
    assert asyncio.run(request(none, "/api/v1/storages/curve")).status_code == 503
