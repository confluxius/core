"""Cases found by the final review of phase 7c-3."""

import asyncio
import json
import logging
import sqlite3
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
import test_web_closings
from test_app import T0, RecordingPlatform, run_app
from test_closings_serialize import parsed
from test_closings_service import BERLIN, UIDS, at, day_rows, run
from test_web_closings import call

from confluxius.closings import ClosingService
from confluxius.core.balance import QUANTITIES, BalancePeriod, Kpi, Quantity
from confluxius.core.closings import day_bounds
from confluxius.core.statistics import StatRow
from confluxius.storage.closings import (
    CLOSINGS_DB,
    CLOSINGS_MIGRATIONS,
    StoredClosing,
    get_closing,
    insert_closing,
)
from confluxius.storage.closings_settings import ClosingsSettings
from confluxius.storage.database import Database
from confluxius.web.serialize import balance_item_json, closings_csv

UTC_ZONE = UTC
app = test_web_closings.app  # fixtures of the web tests
provider = test_web_closings.provider
translator = test_web_closings.translator


def local_day_rows(day, zone):
    """Rows on UTC hours for every hour that falls in the local `day` (half-hour zones too)."""
    start, end = day_bounds(day, zone)
    rows = []
    for hour_start in range(start // 3600 * 3600, end, 3600):
        offset = int(
            datetime.fromtimestamp(hour_start, UTC).astimezone(zone).utcoffset().total_seconds()
        )
        if datetime.fromtimestamp(hour_start + offset, UTC).date() != day:
            continue
        for uid in UIDS.values():
            rows.append(
                StatRow(
                    uid, hour_start, offset, 3_600_000, None, None, None, Decimal(1), None, None
                )
            )
    return rows


def second_service(rig, lookback, statistics="same"):
    return ClosingService(
        rig.closings_db,
        rig.store if statistics == "same" else None,
        clock=rig.clock,
        assignment=lambda: rig.assignment,
        calendar=lambda: None,
        zone=lambda: rig.zone,
        settings=ClosingsSettings(True, 120, lookback),
    )


def test_a_day_closed_alone_equals_its_recheck_over_a_wider_window(tmp_path):
    """The counters are silent in the evening and the early morning: the first hour of the
    day carries the increase of the gap before it (catch_up), which only the hour before
    the day shows. A narrower or wider window must not change the day."""

    async def body(rig):
        await rig.write(day_rows(date(2026, 2, 26), UTC, skip=range(18, 24)))
        await rig.write(day_rows(date(2026, 2, 27), UTC, skip=range(7)))
        await rig.set_time(at(2026, 2, 28, 3))
        await rig.service.check(recheck=False)  # lookback 1: the 27th alone
        written = await second_service(rig, 2).check(recheck=True)
        return written, await rig.closings()

    written, rows = run(tmp_path, body, lookback=1, start=at(2026, 2, 28, 0))

    assert written == 1  # the 26th had never been closed
    assert [(c.day, c.version) for c in rows] == [("2026-02-26", 1), ("2026-02-27", 1)]
    closing = rows[1]
    catch_up = json.loads(closing.content)["values"]["grid_import"]["catch_up_hours"]
    assert catch_up == ["2026-02-27T07:00:00Z"]


def test_a_half_hour_zone_keeps_all_24_hours_of_every_day(tmp_path):
    kolkata = ZoneInfo("Asia/Kolkata")

    async def body(rig):
        for n in range(3):
            await rig.write(local_day_rows(date(2026, 2, 26) + timedelta(days=n), kolkata))
        await rig.set_time(at(2026, 3, 1, 12))
        await rig.service.check(recheck=False)
        await rig.service.check(recheck=True)
        return await rig.closings()

    rows = run(tmp_path, body, zone=kolkata, lookback=3, start=at(2026, 2, 26, 0))

    assert [(c.day, c.version) for c in rows] == [
        ("2026-02-26", 1),
        ("2026-02-27", 1),
        ("2026-02-28", 1),
    ]
    assert all(json.loads(c.content)["hours"] == 24 for c in rows)


def test_a_day_keeps_the_zone_it_was_closed_in(tmp_path):
    async def body(rig):
        await rig.write(day_rows(date(2026, 2, 27), UTC))
        await rig.set_time(at(2026, 2, 28, 3))
        await rig.service.check(recheck=False)
        rig.zone = BERLIN  # the location is set later
        written = await rig.service.check(recheck=True)
        return written, await rig.closings()

    written, rows = run(tmp_path, body, lookback=1, start=at(2026, 2, 28, 0))

    assert written == 0 and [(c.day, c.zone) for c in rows] == [("2026-02-27", "UTC")]


def test_without_statistics_the_service_writes_nothing(tmp_path):
    async def body(rig):
        await rig.set_time(at(2026, 3, 1, 3))
        return await second_service(rig, 14, statistics=None).check(recheck=True)

    assert run(tmp_path, body) == 0


def run_store(tmp_path, work):
    async def scenario():
        db = Database(tmp_path / CLOSINGS_DB, migrations=CLOSINGS_MIGRATIONS, thread_name="store")
        await db.open(T0)
        try:
            return await db.call(work)
        finally:
            await db.close()

    return asyncio.run(scenario())


def add(conn, content):
    insert_closing(
        conn,
        day="2026-11-20",
        closed_at="t",
        reason="closed",
        zone="UTC",
        start_s=0,
        end_s=1,
        roles="{}",
        content=content,
    )


def test_replace_cannot_overwrite_a_version(tmp_path):
    def work(conn):
        add(conn, "first")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT OR REPLACE INTO closings VALUES"
                " ('2026-11-20', 1, 't', 'closed', 'UTC', 0, 1, '{}', 'changed')"
            )
        return get_closing(conn, "2026-11-20", 1).content

    assert run_store(tmp_path, work) == "first"


def test_a_damaged_file_is_not_replaced_when_recovery_is_off(tmp_path):
    path = tmp_path / CLOSINGS_DB
    path.write_bytes(b"this is not a database" * 100)

    async def scenario():
        db = Database(path, migrations=CLOSINGS_MIGRATIONS, recover=False)
        with pytest.raises(sqlite3.DatabaseError):
            await db.open(T0)

    asyncio.run(scenario())

    assert path.read_bytes().startswith(b"this is not a database")
    assert [p.name for p in tmp_path.iterdir()] == [CLOSINGS_DB]


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/balance/closings/2026-11-20?version=%C2%B2",
        "/api/v1/balance/closings/2026-W47-5",
        "/api/v1/balance/closings?from=2026-W47-1",
        "/api/v1/balance/closings?from=%EF%BC%92026-11-01",
    ],
)
def test_strange_numbers_and_week_dates_are_422(app, path):
    assert call(app, path).status_code == 422


def test_csv_writes_numbers_without_an_exponent():
    zero = BalancePeriod(
        "2026-11-20",
        24,
        {q: Quantity(Decimal("0E-9"), "complete") for q in QUANTITIES},
        {"self_consumption": Kpi(Decimal("-1E-7")), "autarky": Kpi(Decimal("0E-6"))},
        True,
    )
    row = StoredClosing(
        "2026-11-20", 1, "t", "closed", "UTC", 0, 86400, "{}", json.dumps(balance_item_json(zero))
    )

    (head, cells) = parsed(closings_csv([row]))
    found = dict(zip(head, cells, strict=True))

    assert found["pv_production_kwh"] == "0.000000000"
    assert found["autarky"] == "0.000000" and found["self_consumption"] == "-0.0000001"


def test_a_damaged_closings_file_is_left_alone(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    platform.data_dir.mkdir(parents=True, exist_ok=True)
    damaged = platform.data_dir / "closings.db"
    damaged.write_bytes(b"not a database" * 200)
    seen = {}

    async def during(app):
        seen["service"] = app.closings

    with caplog.at_level(logging.WARNING, logger="confluxius.app"):
        _app, code, _events, _logs = run_app(platform, during)

    assert code == 0 and seen["service"] is None
    assert damaged.read_bytes().startswith(b"not a database")
    assert [p.name for p in platform.data_dir.iterdir() if "closings" in p.name] == ["closings.db"]


def test_the_closings_stay_readable_with_the_statistics_switched_off(tmp_path):
    platform = RecordingPlatform(tmp_path)
    platform.data_dir.mkdir(parents=True, exist_ok=True)

    async def prepare():
        db = Database(
            platform.data_dir / "closings.db", migrations=CLOSINGS_MIGRATIONS, thread_name="prep"
        )
        await db.open(T0)
        try:
            await db.call(lambda conn: add(conn, json.dumps({"hours": 24})))
        finally:
            await db.close()

    asyncio.run(prepare())
    (platform.config_dir / "confluxius.yaml").write_text(
        "storage: {statistics: {enabled: false}}\n", encoding="utf-8"
    )
    seen = {}

    async def during(app):
        seen["rows"] = await app.closings.range("2026-11-01", "2026-11-30", all_versions=True)

    run_app(platform, during)

    assert [r.day for r in seen["rows"]] == ["2026-11-20"]
