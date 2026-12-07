import asyncio
import sqlite3
from datetime import timedelta
from decimal import Decimal

from test_app import T0, RecordingPlatform, run_app, seed

from confluxius.app import Mode
from confluxius.core.clock import FakeClock
from confluxius.status import AppStatus

START = T0 - timedelta(hours=1)
END = T0 + timedelta(hours=1)


def raw_rows(platform):
    conn = sqlite3.connect(platform.data_dir / "confluxius.db")
    try:
        return conn.execute("SELECT COUNT(*) FROM raw_history").fetchone()[0]
    finally:
        conn.close()


def test_states_reach_the_history_and_the_status_provider_serves_them(tmp_path):
    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)
    clock = FakeClock(T0)

    async def during(app):
        app.states.update(uid, Decimal("42.5"))
        await clock.advance(31)  # one bundle interval
        status = AppStatus(app)
        result = await status.history(uid, START, END, 100)
        nobody = await status.history("sim:1:none", START, END, 100)
        health = status.health().history
        return [p.value for p in result.points], nobody.points, health

    seen = {}

    async def wrapper(app):
        seen["values"], seen["nobody"], seen["health"] = await during(app)

    run_app(platform, wrapper, clock=clock)

    assert seen["values"] == [Decimal("42.5")]
    assert seen["nobody"] == []
    assert seen["health"]["written"] == 1
    assert {"filtered", "dropped", "pending", "deleted_expired", "size_limit_hits"} <= set(
        seen["health"]
    )


def test_stopping_writes_what_is_still_waiting_for_the_next_bundle(tmp_path):
    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)

    async def during(app):
        app.states.update(uid, Decimal("1.5"))

    run_app(platform, during)

    assert raw_rows(platform) == 1


def test_history_can_be_switched_off(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "storage:\n  history:\n    enabled: false\n", encoding="utf-8"
    )
    seen = {}

    async def during(app):
        status = AppStatus(app)
        seen["store"] = app.history_store
        seen["health"] = status.health().history
        seen["result"] = await status.history("a", START, END, 10)

    run_app(platform, during)

    assert seen == {"store": None, "health": None, "result": None}


def _keep_days(platform, uid):
    seen = {}

    async def during(app):
        seen["days"] = AppStatus(app).raw_keep_days(uid)

    run_app(platform, during)
    return seen["days"]


def test_the_status_provider_knows_the_raw_retention(tmp_path):
    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)

    assert _keep_days(platform, uid) == 7


def test_a_rule_changes_the_raw_retention_seen_by_the_status_provider(tmp_path):
    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)
    (platform.config_dir / "confluxius.yaml").write_text(
        "storage:\n  history:\n    rules:\n"
        "      - match: {measurement_classes: [power]}\n        keep_days: 30\n",
        encoding="utf-8",
    )

    assert _keep_days(platform, uid) == 30


def test_without_raw_history_there_is_no_retention(tmp_path):
    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)
    (platform.config_dir / "confluxius.yaml").write_text(
        "storage:\n  history:\n    enabled: false\n", encoding="utf-8"
    )

    assert _keep_days(platform, uid) is None


def test_diagnose_mode_has_no_history(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("lifecycle: klingon\n", encoding="utf-8")
    seen = {}

    async def during(app):
        seen["mode"] = app.mode
        seen["result"] = await AppStatus(app).history("a", START, END, 10)

    run_app(platform, during)

    assert seen == {"mode": Mode.DIAGNOSE, "result": None}


def test_a_damaged_database_starts_with_an_empty_history(tmp_path):
    platform = RecordingPlatform(tmp_path)
    platform.data_dir.mkdir()
    (platform.data_dir / "confluxius.db").write_bytes(b"garbage" * 1000)
    seen = {}

    async def during(app):
        seen["result"] = await AppStatus(app).history("a", START, END, 10)

    run_app(platform, during)

    assert seen["result"].points == []


def test_a_failure_while_loading_falls_back_without_a_history(tmp_path, monkeypatch):
    platform = RecordingPlatform(tmp_path)
    seed(platform)
    from confluxius import app as app_module

    def broken(*args, **kwargs):
        raise ValueError("boom")

    monkeypatch.setattr(app_module.StateStore, "load", broken)
    seen = {}

    async def during(app):
        seen["mode"] = app.mode
        seen["store"] = app.history_store
        await asyncio.sleep(0)

    run_app(platform, during)

    assert seen == {"mode": Mode.DIAGNOSE, "store": None}


def test_the_cleanup_runs_in_the_configured_time_zone(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "location: {latitude: 50.11, longitude: 8.68, timezone: Europe/Berlin}\n",
        encoding="utf-8",
    )
    seen = {}

    async def during(app):
        seen["zone"] = str(app.history_cleaner._tz())

    run_app(platform, during)

    assert seen["zone"] == "Europe/Berlin"


def test_the_size_of_the_database_comes_with_the_limit_of_the_history(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seen = {}

    async def during(app):
        seen["size"] = await app._database_size()

    run_app(platform, during)

    used, limit = seen["size"]
    assert used > 0
    assert limit == 2048 * 1024 * 1024  # the default of max_database_mb


def test_without_history_there_is_no_size_of_the_database(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "storage:" + chr(10) + "  history:" + chr(10) + "    enabled: false" + chr(10),
        encoding="utf-8",
    )
    seen = {}

    async def during(app):
        seen["size"] = await app._database_size()

    run_app(platform, during)

    assert seen["size"] is None
