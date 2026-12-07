import asyncio
import logging
import sqlite3
from datetime import timedelta

from test_app import T0, RecordingPlatform, run_app

from confluxius.core.clock import FakeClock
from confluxius.core.commands import CommandState as S
from confluxius.status import AppStatus
from confluxius.storage.commands import (
    COMMANDS_DB,
    COMMANDS_MIGRATIONS,
    NewCommand,
    insert_command,
    iso,
    set_state,
)
from confluxius.storage.database import Database


def seed(platform, steps, *, at=None):
    """A command log of an earlier process with one command that went through `steps`."""
    stamp = iso(at or T0)

    async def scenario():
        db = Database(
            platform.data_dir / COMMANDS_DB,
            migrations=COMMANDS_MIGRATIONS,
            thread_name="seed-commands",
        )
        await db.open(T0)
        try:

            def work(conn):
                command_id = insert_command(
                    conn,
                    NewCommand(
                        key="k",
                        entity_id="number.dimmer",
                        integration="shelly",
                        device_key="abc",
                        point="brightness",
                        setpoint="50",
                        origin="user",
                        created_at=stamp,
                        state=S.QUEUED,
                        at=stamp,
                    ),
                )
                for step in steps:
                    set_state(
                        conn, command_id, step, at=stamp, sent_at=stamp if step is S.SENT else None
                    )

            await db.call(work)
        finally:
            await db.close()

    asyncio.run(scenario())


def test_commands_db_is_created_and_health_shows_it(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seen = {}

    async def during(app):
        seen["health"] = AppStatus(app).health().commands

    _app, code, _events, _logs = run_app(platform, during)

    assert code == 0
    assert (platform.data_dir / COMMANDS_DB).exists()
    assert seen["health"]["available"] is True
    assert seen["health"]["recovered"] == {"failed": 0, "unknown": 0}
    assert seen["health"]["unknown"] == 0


def test_open_failure_switches_only_the_command_core_off(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    garbage = platform.data_dir / COMMANDS_DB
    garbage.parent.mkdir(parents=True, exist_ok=True)
    garbage.write_bytes(b"this is not a database" * 100)
    seen = {}

    async def during(app):
        seen["health"] = AppStatus(app).health().commands
        seen["status"] = AppStatus(app).health().status

    with caplog.at_level(logging.WARNING):
        _app, code, _events, _logs = run_app(platform, during)

    assert code == 0
    assert seen["health"]["available"] is False
    assert seen["status"] != "diagnose"  # reading and recording go on
    assert garbage.read_bytes().startswith(b"this is not a database")  # not moved aside
    assert any("cannot open command log" in r.getMessage() for r in caplog.records)


def test_start_runs_recovery_before_anything_else(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seed(platform, (S.SENT,))
    seen = {}

    async def during(app):
        seen["health"] = AppStatus(app).health().commands

    _app, code, _events, _logs = run_app(platform, during)

    assert code == 0
    assert seen["health"]["recovered"] == {"failed": 0, "unknown": 1}
    assert seen["health"]["unknown"] == 1
    conn = sqlite3.connect(platform.data_dir / COMMANDS_DB)
    try:
        assert conn.execute("SELECT state, reason FROM commands").fetchall() == [
            ("unknown", "restart")
        ]
    finally:
        conn.close()


def test_control_disabled_opens_nothing(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "control: {enabled: false}\n", encoding="utf-8"
    )
    seen = {}

    async def during(app):
        seen["health"] = AppStatus(app).health().commands
        seen["manager"] = app.commands

    _app, code, _events, _logs = run_app(platform, during)

    assert code == 0
    assert seen == {"health": None, "manager": None}
    assert not (platform.data_dir / COMMANDS_DB).exists()


def test_the_prune_task_deletes_only_old_end_rows(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "control: {keep_days: 30}\n", encoding="utf-8"
    )
    seed(platform, (S.SENT, S.CONFIRMED), at=T0 - timedelta(days=40))
    clock = FakeClock(T0)

    async def during(app):
        await clock.advance(3601)
        for _ in range(200):
            conn = sqlite3.connect(platform.data_dir / COMMANDS_DB)
            try:
                left = conn.execute("SELECT COUNT(*) FROM commands").fetchone()[0]
            finally:
                conn.close()
            if left == 0:
                return
            await asyncio.sleep(0.01)

    _app, code, _events, _logs = run_app(platform, during, clock=clock)

    conn = sqlite3.connect(platform.data_dir / COMMANDS_DB)
    try:
        assert code == 0
        assert conn.execute("SELECT COUNT(*) FROM commands").fetchone()[0] == 0
    finally:
        conn.close()
