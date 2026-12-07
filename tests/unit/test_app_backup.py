import asyncio
import json
import logging
import os
import time

from net import free_port, wait_until
from test_app import T0, RecordingPlatform, run_app
from test_app_auth import web_config

from confluxius.auth import SETUP_CODE_FILE
from confluxius.core.clock import FakeClock
from confluxius.status import AppStatus
from confluxius.storage.backup_key import new_device_key, save_device_key
from confluxius.storage.backup_package import list_packages

PASSWORD = "correct horse battery"


def standard(platform):
    return platform.data_dir.parent / "data-backups"


def configure(platform, body):
    (platform.config_dir / "confluxius.yaml").write_text(
        "storage:\n  backup:\n" + body, encoding="utf-8"
    )


def target_line(target):
    return f"    target: {json.dumps(str(target).replace(chr(92), '/'))}\n"


def give_key(platform):
    save_device_key(platform.data_dir, new_device_key(PASSWORD, 1, "hash", T0))


async def wait_for(condition, seconds=10.0):
    for _ in range(int(seconds / 0.01)):
        if condition():
            return True
        await asyncio.sleep(0.01)
    return False


def health(app):
    return AppStatus(app).health().backup


def test_backup_is_on_by_default_and_waits_for_a_password(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seen = {}

    async def during(app):
        seen["backup"] = health(app)

    run_app(platform, during)

    assert seen["backup"]["enabled"] is True
    assert seen["backup"]["state"] == "waiting_for_password"
    assert not standard(platform).exists()


def test_the_first_setup_makes_the_first_backup(tmp_path):
    platform = RecordingPlatform(tmp_path)
    web_config(platform, free_port())
    seen = {}

    async def during(app):
        await wait_until(lambda: app.auth is not None and app.auth.setup_pending)
        code = (platform.data_dir / SETUP_CODE_FILE).read_text(encoding="utf-8")
        await app.auth.setup(code, "adminperson", PASSWORD)
        assert await wait_for(lambda: health(app)["last_success"] is not None)
        seen["backup"] = health(app)

    _, code, _, _ = run_app(platform, during, start_web=True)

    assert code == 0 and seen["backup"]["state"] == "ok"
    assert len(list_packages(standard(platform))) == 1
    assert "adminperson" not in json.dumps(seen["backup"])
    assert "data-backups" not in json.dumps(seen["backup"])


def test_the_app_catches_up_after_the_time_sync_wait(tmp_path):
    platform = RecordingPlatform(tmp_path)
    clock = FakeClock(T0)

    async def during(app):
        give_key(platform)
        await clock.advance(app.settings["scheduler"]["time_sync_grace_seconds"] + 1)
        assert await wait_for(lambda: health(app)["last_success"] is not None)

    run_app(platform, during, clock=clock)

    assert len(list_packages(standard(platform))) == 1


def test_switched_off_the_state_says_so_and_nothing_is_scheduled(tmp_path):
    platform = RecordingPlatform(tmp_path)
    configure(platform, "    enabled: false\n")
    clock = FakeClock(T0)
    seen = {}

    async def during(app):
        give_key(platform)
        # a daily backup falls due once within 26 h, in every zone; every further simulated
        # hour only wakes the periodic timers of the app and costs seconds
        await clock.advance(26 * 3600)
        await asyncio.sleep(0.1)
        seen["backup"] = health(app)

    run_app(platform, during, clock=clock)

    assert seen["backup"]["state"] == "off" and seen["backup"]["enabled"] is False
    assert not standard(platform).exists()


def test_a_target_in_the_data_dir_is_unusable_but_the_recording_goes_on(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    configure(platform, target_line(platform.data_dir / "backups"))
    seen = {}

    async def during(app):
        seen["backup"] = health(app)
        seen["mode"] = app.mode.value

    with caplog.at_level(logging.WARNING, logger="confluxius.app"):
        _app, code, _events, _logs = run_app(platform, during)

    assert code == 0 and seen["mode"] == "normal"
    assert seen["backup"]["state"] == "target_unusable"
    assert any("backup target unusable" in r.getMessage() for r in caplog.records)


def test_a_target_that_is_not_mounted_is_not_created(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    configure(platform, target_line(tmp_path / "usb-stick"))
    seen = {}

    async def during(app):
        seen["backup"] = health(app)

    with caplog.at_level(logging.WARNING, logger="confluxius.app"):
        run_app(platform, during)

    assert seen["backup"]["state"] == "target_unusable"
    assert not (tmp_path / "usb-stick").exists()
    assert any("backup target unusable: target_missing" in r.getMessage() for r in caplog.records)


def test_a_target_on_the_same_device_is_warned_about(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    target = tmp_path / "backups"
    target.mkdir()
    configure(platform, target_line(target))

    with caplog.at_level(logging.WARNING, logger="confluxius.app"):
        run_app(platform, None)

    assert any("same device" in r.getMessage() for r in caplog.records)


def test_include_secrets_only_warns(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    configure(platform, "    include_secrets: true\n")

    with caplog.at_level(logging.WARNING, logger="confluxius.app"):
        run_app(platform, None)

    lines = [r.getMessage() for r in caplog.records if "include_secrets" in r.getMessage()]
    assert lines == ["backup include_secrets has no effect"]


def test_leftovers_of_an_aborted_run_are_removed_at_the_start(tmp_path):
    platform = RecordingPlatform(tmp_path)
    old = platform.data_dir / "backup-work-abc"
    old.mkdir(parents=True)
    past = time.time() - 7200
    os.utime(old, (past, past))

    run_app(platform, None)

    assert not old.exists()


def test_a_backup_does_not_block_the_database_thread(tmp_path):
    platform = RecordingPlatform(tmp_path)
    configure(platform, "    pages: 1\n    pause_ms: 20\n")
    seen = {}

    async def during(app):
        give_key(platform)
        app.backup.start_now()
        await asyncio.sleep(0.05)  # the backup is under way (a page and a pause at a time)
        started = asyncio.get_running_loop().time()
        await asyncio.wait_for(app.database.call(lambda conn: 1), 1.0)
        seen["call_seconds"] = asyncio.get_running_loop().time() - started

    run_app(platform, during)

    assert seen["call_seconds"] < 1.0
