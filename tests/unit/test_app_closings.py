import asyncio
import json
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from test_app import T0, RecordingPlatform, run_app
from test_app_statistics import seed_balance

from confluxius.core.clock import FakeClock
from confluxius.core.statistics import StatRow
from confluxius.storage.database import Database
from confluxius.storage.statistics import StatisticsStore

DAY = datetime(2025, 12, 31, tzinfo=UTC)
LATER = T0 + timedelta(hours=3)  # the day is over and the wait time has passed


def seed_day(platform, uids, *, skip=()):
    """Statistics rows for every hour of 2025-12-31: 1 kWh produced, 1 kWh imported, 0 exported."""
    pv, imported, exported = uids

    async def scenario():
        db = Database(platform.data_dir / "confluxius.db")
        await db.open(T0)
        try:
            store = StatisticsStore(db)
            rows = []
            for hour in range(24):
                if hour in skip:
                    continue
                start = int((DAY + timedelta(hours=hour)).timestamp())
                rows.append(
                    StatRow(
                        pv, start, 0, 3_600_000, None, None, None, None, Decimal(1000), Decimal(0)
                    )
                )
                for uid, value in ((imported, 1), (exported, 0)):
                    rows.append(
                        StatRow(
                            uid, start, 0, 3_600_000, None, None, None, Decimal(value), None, None
                        )
                    )
            store.write(rows)
            await db.call(lambda conn: None)
        finally:
            await db.close()

    asyncio.run(scenario())


async def first_check(app, clock):
    """Let the first check of the service run and wait until it has written."""
    await clock.advance(61)
    for _ in range(200):
        if await app.closings.range("0000-01-01", "9999-12-31", all_versions=True):
            return
        await asyncio.sleep(0.01)


def stored(platform):
    conn = sqlite3.connect(platform.data_dir / "closings.db")
    try:
        return conn.execute(
            "SELECT day, version, reason, zone, content FROM closings ORDER BY day, version"
        ).fetchall()
    finally:
        conn.close()


def test_the_app_closes_days_and_keeps_recording(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seed_day(platform, seed_balance(platform))
    clock = FakeClock(LATER)
    seen = {}

    async def during(app):
        await first_check(app, clock)
        seen["service"] = app.closings is not None

    _app, code, _events, _logs = run_app(platform, during, clock=clock)

    ((day, version, reason, zone, content),) = stored(platform)
    assert code == 0 and seen["service"] is True
    assert (day, version, reason, zone) == ("2025-12-31", 1, "closed", "UTC")
    assert json.loads(content)["values"]["pv_production"]["energy_kwh"] == "24.000000000"


def test_a_failing_check_does_not_stop_the_recording(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    seed_day(platform, seed_balance(platform))
    clock = FakeClock(LATER)

    async def during(app):
        async def broken(*, recheck):
            raise RuntimeError("boom")

        app.closings.check = broken
        await clock.advance(61)

    with caplog.at_level(logging.ERROR, logger="confluxius.closings"):
        _app, code, _events, _logs = run_app(platform, during, clock=clock)

    assert code == 0
    assert any("closings failed: RuntimeError" in r.getMessage() for r in caplog.records)


def test_closings_can_be_switched_off(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "storage: {closings: {enabled: false}}\n", encoding="utf-8"
    )
    seen = {}

    async def during(app):
        seen["service"] = app.closings

    _app, code, _events, _logs = run_app(platform, during)

    assert code == 0 and seen["service"] is None
    assert not (platform.data_dir / "closings.db").exists()


def test_an_unopenable_closings_file_leaves_the_platform_running(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    (platform.data_dir / "closings.db").mkdir(parents=True)
    seen = {}

    async def during(app):
        seen["service"] = app.closings

    with caplog.at_level(logging.WARNING, logger="confluxius.app"):
        _app, code, _events, _logs = run_app(platform, during)

    assert code == 0 and seen["service"] is None
    assert any("closings are unavailable" in r.getMessage() for r in caplog.records)


def test_the_api_serves_the_closings_the_service_wrote(tmp_path):
    from web_fakes import request

    from confluxius.status import AppStatus
    from confluxius.web.api import create_app

    platform = RecordingPlatform(tmp_path)
    seed_day(platform, seed_balance(platform))
    clock = FakeClock(LATER)
    seen = {}

    async def during(app):
        await first_check(app, clock)
        web = create_app(AppStatus(app), app.translator)
        seen["list"] = await request(web, "/api/v1/balance/closings?from=2025-12-30&to=2025-12-31")
        seen["day"] = await request(web, "/api/v1/balance/closings/2025-12-31")
        seen["csv"] = await request(web, "/api/v1/balance/closings?format=csv&to=2025-12-31")
        seen["missing"] = await request(web, "/api/v1/balance/closings/2025-12-30")

    run_app(platform, during, clock=clock)

    (item,) = seen["list"].json()["items"]
    assert (item["day"], item["version"], item["latest"]) == ("2025-12-31", 1, True)
    assert seen["day"].json()["values"]["pv_production"]["energy_kwh"] == "24.000000000"
    lines = seen["csv"].text.splitlines()
    assert len(lines) == 2 and lines[1].startswith("2025-12-31,1,")
    assert seen["missing"].status_code == 404
