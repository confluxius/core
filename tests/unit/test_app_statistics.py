import asyncio
import sqlite3
from datetime import timedelta
from decimal import Decimal

from test_app import T0, RecordingPlatform, run_app, seed
from web_fakes import request

from confluxius.app import Mode
from confluxius.core.clock import FakeClock
from confluxius.status import AppStatus
from confluxius.web.api import create_app

START = T0 - timedelta(hours=1)
END = T0 + timedelta(hours=2)
BERLIN = "location: {latitude: 50.11, longitude: 8.68, timezone: Europe/Berlin}\n"


def stored(platform):
    conn = sqlite3.connect(platform.data_dir / "confluxius.db")
    try:
        return conn.execute(
            "SELECT entity_uid, utc_offset_seconds, valid_ms, mean FROM statistics"
        ).fetchall()
    finally:
        conn.close()


def test_states_reach_the_statistics_and_the_status_provider_serves_them(tmp_path):
    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)
    clock = FakeClock(T0)
    seen = {}

    async def during(app):
        app.states.update(uid, Decimal("42.5"))
        await clock.advance(301)  # one flush interval
        status = AppStatus(app)
        seen["available"] = status.statistics_available()
        seen["hours"] = await status.statistics(uid, START, END, "hour")
        seen["days"] = await status.statistics(uid, START, END, "day")
        seen["nobody"] = await status.statistics("sim:1:none", START, END, "hour")
        seen["health"] = status.health().statistics

    run_app(platform, during, clock=clock)

    (hour,) = seen["hours"]
    assert seen["available"] is True
    assert (hour.mean, hour.valid_seconds, hour.hours) == (Decimal("42.5"), 300, 1)
    assert seen["days"][0].start == "2026-01-01"
    assert seen["nobody"] == []
    assert seen["health"]["rows"] == 1 and seen["health"]["errors"] == 0


def test_the_energy_view_uses_the_place_and_the_day_of_the_plant(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(BERLIN, encoding="utf-8")
    clock = FakeClock(T0.replace(hour=23, minute=30))

    seen = {}

    async def during(app):
        status = AppStatus(app)
        seen["today"] = status.local_today()
        seen["view"] = await status.energy_view("month", seen["today"])

    run_app(platform, during, clock=clock)
    today, view = seen["today"], seen["view"]
    assert today == T0.date() + timedelta(days=1)
    assert (view.zone, view.day) == ("Europe/Berlin", today.replace(day=1).isoformat())
    assert [h.code for h in view.hints] == ["missing_role"] * 3


def test_stopping_writes_what_is_still_waiting_for_the_next_flush(tmp_path):
    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)

    async def during(app):
        app.states.update(uid, Decimal(3))
        await asyncio.sleep(0.05)

    run_app(platform, during)

    rows = stored(platform)
    assert [row[0] for row in rows] == [uid]


def test_the_offset_of_the_configured_time_zone_is_stored_with_the_hour(tmp_path):
    (tmp_path / "berlin").mkdir()
    (tmp_path / "plain").mkdir()
    berlin = RecordingPlatform(tmp_path / "berlin")
    (berlin.config_dir / "confluxius.yaml").write_text(BERLIN, encoding="utf-8")
    uid = seed(berlin)
    plain = RecordingPlatform(tmp_path / "plain")
    seed(plain)

    async def during(app):
        app.states.update(uid, Decimal(1))
        await app.clock.advance(301)

    run_app(berlin, during, clock=FakeClock(T0))
    run_app(plain, during, clock=FakeClock(T0))

    assert stored(berlin)[0][1] == 3600  # January in Berlin
    assert stored(plain)[0][1] == 0  # without a zone: UTC


def test_statistics_can_be_switched_off(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "storage:\n  statistics:\n    enabled: false\n", encoding="utf-8"
    )
    seen = {}

    async def during(app):
        status = AppStatus(app)
        seen["service"] = app.statistics_service
        seen["available"] = status.statistics_available()
        seen["health"] = status.health().statistics
        seen["result"] = await status.statistics("a", START, END, "hour")

    run_app(platform, during)

    assert seen == {"service": None, "available": False, "health": None, "result": None}


def test_diagnose_mode_has_no_statistics(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("lifecycle: klingon\n", encoding="utf-8")
    seen = {}

    async def during(app):
        seen["mode"] = app.mode
        seen["available"] = AppStatus(app).statistics_available()

    run_app(platform, during)

    assert seen == {"mode": Mode.DIAGNOSE, "available": False}


def test_a_damaged_database_starts_with_empty_statistics(tmp_path):
    platform = RecordingPlatform(tmp_path)
    platform.data_dir.mkdir()
    (platform.data_dir / "confluxius.db").write_bytes(b"garbage" * 1000)
    seen = {}

    async def during(app):
        seen["result"] = await AppStatus(app).statistics("a", START, END, "hour")

    run_app(platform, during)

    assert seen["result"] == []


def test_a_failure_while_loading_falls_back_without_statistics(tmp_path, monkeypatch):
    platform = RecordingPlatform(tmp_path)
    seed(platform)
    from confluxius.storage.states import StateStore

    def broken(*args, **kwargs):
        raise ValueError("boom")

    monkeypatch.setattr(StateStore, "load", broken)
    seen = {}

    async def during(app):
        seen["mode"] = app.mode
        seen["service"] = app.statistics_service
        await asyncio.sleep(0)

    run_app(platform, during)

    assert seen == {"mode": Mode.DIAGNOSE, "service": None}


def seed_counter(platform, saved):
    """An energy counter whose last session saved `saved` but never flushed a statistic."""
    from confluxius.core.catalog import default_catalog
    from confluxius.core.registry import Registry, device_uid
    from confluxius.core.state import State
    from confluxius.plugin_api.vocabulary import EntityDescription, EntityType, Quality
    from confluxius.storage.database import Database
    from confluxius.storage.metadata import MetadataStore
    from confluxius.storage.states import StateStore

    async def scenario():
        db = Database(platform.data_dir / "confluxius.db")
        await db.open(T0)
        try:
            registry = Registry(default_catalog(), MetadataStore(db))
            registry.add_device("sim", "1", name="Sim")
            uid = registry.add_entity(
                device_uid("sim", "1"),
                EntityDescription(
                    point="e",
                    name="E",
                    entity_type=EntityType.SENSOR,
                    measurement_class="energy",
                    unit="kWh",
                    value_behavior="total_increasing",
                ),
            ).uid
            state = State(
                entity_uid=uid, value=saved, measured_at=T0, received_at=T0, quality=Quality.VALID
            )
            StateStore(db).save([state])
            return uid
        finally:
            await db.close()

    return asyncio.run(scenario())


def test_a_restored_value_is_no_baseline_of_a_counter(tmp_path):
    platform = RecordingPlatform(tmp_path)
    uid = seed_counter(platform, Decimal(5))  # e.g. saved while the entity was a power
    clock = FakeClock(T0)
    seen = {}

    async def during(app):
        app.states.update(uid, Decimal(1000))
        await clock.advance(301)
        seen["hours"] = await AppStatus(app).statistics(uid, START, END, "hour")

    run_app(platform, during, clock=clock)

    assert all(not hour.increase for hour in seen["hours"])


def seed_balance(platform):
    """A database with a production power and two grid counters, as a previous run left it."""
    from confluxius.core.catalog import default_catalog
    from confluxius.core.registry import Registry, device_uid
    from confluxius.plugin_api.vocabulary import EntityDescription, EntityType
    from confluxius.storage.database import Database
    from confluxius.storage.metadata import MetadataStore

    def describe(point, role, counter):
        return EntityDescription(
            point=point,
            name=point,
            entity_type=EntityType.SENSOR,
            measurement_class="energy" if counter else "power",
            unit="kWh" if counter else "W",
            value_behavior="total_increasing" if counter else "measurement",
            role=role,
        )

    async def scenario():
        db = Database(platform.data_dir / "confluxius.db")
        await db.open(T0)
        try:
            registry = Registry(default_catalog(), MetadataStore(db))
            registry.add_device("sim", "inv", name="Inverter")
            registry.add_device("sim", "meter", name="Meter")
            inv, meter = device_uid("sim", "inv"), device_uid("sim", "meter")
            return [
                registry.add_entity(inv, describe("p", "pv_production", False)).uid,
                registry.add_entity(meter, describe("in", "grid_import", True)).uid,
                registry.add_entity(meter, describe("out", "grid_export", True)).uid,
            ]
        finally:
            await db.close()

    return asyncio.run(scenario())


def test_the_status_provider_serves_the_balance(tmp_path):
    platform = RecordingPlatform(tmp_path)
    pv, imported, exported = seed_balance(platform)
    clock = FakeClock(T0)
    seen = {}

    async def during(app):
        status = AppStatus(app)
        app.states.update(pv, Decimal(1000))
        app.states.update(imported, Decimal(100))
        app.states.update(exported, Decimal(10))
        await clock.advance(3599)
        app.states.update(imported, Decimal("100.5"))
        app.states.update(exported, Decimal("10.2"))
        seen["now"] = status.balance_now()
        await clock.advance(302)
        seen["hours"] = await status.balance(T0, T0 + timedelta(hours=1), "hour")
        seen["assignment"] = status.balance_assignment()
        web = create_app(status, app.translator)
        window = "from=2026-01-01T00:00:00Z&to=2026-01-01T01:00:00Z"
        seen["http"] = (await request(web, f"/api/v1/balance?period=hour&{window}")).json()
        seen["http_now"] = (await request(web, "/api/v1/balance/now")).json()
        seen["http_assignment"] = (await request(web, "/api/v1/balance/assignment")).json()

    run_app(platform, during, clock=clock)

    (hour,) = seen["hours"]
    values = {q: v.value_kwh for q, v in hour.values.items()}
    assert values["pv_production"] == Decimal(1)
    assert (values["grid_import"], values["grid_export"]) == (Decimal("0.5"), Decimal("0.2"))
    assert values["house_consumption"] == Decimal("1.3")
    assert seen["now"].values["pv_production"].watts == Decimal(1000)
    assert seen["now"].values["grid_import"].status == "not_available"
    view = seen["assignment"]
    assert [s.entity_uid for s in view.assignment.sources["grid_export"]] == [exported]
    assert view.role_sources[pv] == "profile"
    (item,) = seen["http"]["items"]
    assert item["values"]["house_consumption"]["energy_kwh"] == "1.300000000"
    assert seen["http_now"]["values"]["pv_production"]["power_w"] == "1000"
    assert seen["http_assignment"]["missing_roles"] == []


def test_without_statistics_there_is_no_balance(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seen = {}

    async def during(app):
        seen["balance"] = await AppStatus(app).balance(START, END, "day")

    (platform.config_dir / "confluxius.yaml").write_text(
        "storage: {statistics: {enabled: false}}\n", encoding="utf-8"
    )
    run_app(platform, during)
    assert seen["balance"] is None


def test_missing_roles_are_logged_once_after_the_start(tmp_path, caplog):
    import logging

    platform = RecordingPlatform(tmp_path)
    seed(platform)
    clock = FakeClock(T0)

    async def during(app):
        await clock.advance(121)
        await clock.advance(3600)

    with caplog.at_level(logging.WARNING, logger="confluxius.app"):
        run_app(platform, during, clock=clock)
    lines = [r.getMessage() for r in caplog.records if "balance" in r.getMessage()]
    assert lines == ["balance: missing roles pv_production, grid_import, grid_export"]


def test_roles_of_devices_no_integration_registered_are_reported(tmp_path):
    platform = RecordingPlatform(tmp_path)
    pv, _imported, _exported = seed_balance(platform)
    seen = {}

    async def during(app):
        seen["view"] = AppStatus(app).balance_assignment()
        web = create_app(AppStatus(app), app.translator)
        seen["http"] = (await request(web, "/api/v1/balance/assignment")).json()

    run_app(platform, during)
    absent = [s.entity_uid for s in seen["view"].absent_sources]
    assert pv in absent and len(absent) == 3
    codes = {f["code"] for f in seen["http"]["findings"]}
    assert "source_not_present" in codes


def test_a_removed_device_stays_in_the_balance_of_its_hours(tmp_path):
    platform = RecordingPlatform(tmp_path)
    pv, imported, exported = seed_balance(platform)
    clock = FakeClock(T0)

    async def during(app):
        app.states.update(pv, Decimal(1000))
        app.states.update(imported, Decimal(100))
        app.states.update(exported, Decimal(10))
        await clock.advance(3599)
        app.states.update(imported, Decimal("100.5"))
        app.states.update(exported, Decimal("10.2"))
        await clock.advance(302)
        status = AppStatus(app)
        [before] = await status.balance(T0, T0 + timedelta(hours=1), "hour")
        app.registry.orphan_device(app.registry.entity(pv).device_uid)
        [after] = await status.balance(T0, T0 + timedelta(hours=1), "hour")
        return before, after, status.balance_now()

    seen = {}

    async def keep(app):
        seen["all"] = await during(app)

    run_app(platform, keep, clock=clock)
    before, after, now = seen["all"]
    assert before.complete and after == before
    assert now.values["pv_production"].status == "not_assigned"


def test_the_balance_uses_its_own_sun_calendar(tmp_path, monkeypatch):
    from confluxius import status as module

    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(BERLIN, encoding="utf-8")
    seed_balance(platform)
    seen = {}
    original = module.balance_periods

    def recording(*args, calendar, **kwargs):
        seen["calendar"] = calendar
        return original(*args, calendar=calendar, **kwargs)

    monkeypatch.setattr(module, "balance_periods", recording)

    async def during(app):
        seen["shared"] = app.sun_calendar
        await AppStatus(app).balance(START, END, "hour")

    run_app(platform, during)
    assert seen["calendar"] is not None and seen["calendar"] is not seen["shared"]


def test_a_failing_balance_check_does_not_stop_the_recording(tmp_path, caplog):
    import logging

    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)
    clock = FakeClock(T0)
    seen = {}

    def broken(self):
        raise RuntimeError("boom")

    async def during(app):
        app.checks._balance_findings = broken.__get__(app.checks)
        await clock.advance(121)
        app.states.update(uid, Decimal(7))
        await clock.advance(301)
        seen["hours"] = await AppStatus(app).statistics(uid, START, END, "hour")

    with caplog.at_level(logging.ERROR, logger="confluxius.platform_checks"):
        _app, code, _events, _logs = run_app(platform, during, clock=clock)
    assert code == 0 and seen["hours"]
    assert any("balance check failed" in r.getMessage() for r in caplog.records)


def test_absent_sources_are_logged_once(tmp_path, caplog):
    import logging

    platform = RecordingPlatform(tmp_path)
    pv, _imported, _exported = seed_balance(platform)
    clock = FakeClock(T0)

    async def during(app):
        await clock.advance(121)
        await clock.advance(121)

    with caplog.at_level(logging.WARNING, logger="confluxius.app"):
        run_app(platform, during, clock=clock)
    lines = [r.getMessage() for r in caplog.records if "source_not_present" in r.getMessage()]
    assert f"balance: source_not_present {pv}" in lines and len(lines) == 3
