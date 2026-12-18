import asyncio
import json
import logging
import os
import threading
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import test_backup

from confluxius import backup_service
from confluxius.backup_keeper import BackupKeeper
from confluxius.backup_service import BackupRefused, BackupService
from confluxius.core.clock import FakeClock
from confluxius.storage import backup as storage_backup
from confluxius.storage.backup import BackupError
from confluxius.storage.backup_key import KEY_FILE, new_device_key, save_device_key
from confluxius.storage.backup_package import (
    WORK_PREFIX,
    create_package,
    extract_package,
    list_packages,
)
from confluxius.storage.backup_settings import BackupSettings
from confluxius.storage.history_cleaner import next_run_delay

dirs = test_backup.dirs
BERLIN = ZoneInfo("Europe/Berlin")
KEY = new_device_key("ein langes Passwort", 1, "hash", datetime(2026, 11, 1, tzinfo=UTC))
GRACE = 60.0


def settings(**changes):
    values = {
        "enabled": True,
        "target": None,
        "at": time(3, 30),
        "keep": 2,
        "pages": 0,
        "pause_ms": 0,
    }
    values.update(changes)
    return BackupSettings(**values)


async def settle(condition, seconds=5.0):
    """Real time: the backup runs in a worker thread."""
    for _ in range(int(seconds / 0.01)):
        if condition():
            return True
        await asyncio.sleep(0.01)
    return False


def at(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def build(dirs, start=None, *, key=True, target=None, create=False, notify=None, **changes):
    data, config, standard = dirs
    if key:
        save_device_key(data, KEY)
    clock = FakeClock(start or at(2026, 11, 22, 1, 0))  # 02:00 in Berlin
    target = target or standard
    service = BackupService(
        clock=clock,
        data_dir=data,
        config_dir=config,
        settings=settings(**changes),
        target=target,
        create_target=create,
        keeper=BackupKeeper(data, clock),
        tz=lambda: BERLIN,
        version="0.1.0",
        grace_seconds=GRACE,
        **({} if notify is None else {"notify": notify}),
    )
    return clock, service, target


def run(coro):
    return asyncio.run(coro)


def put(target, moment):
    (target / f"confluxius-backup-{moment:%Y%m%dT%H%M%SZ}.cfxbackup").write_bytes(b"x")


def errors(caplog):
    return [r.getMessage() for r in caplog.records if "backup failed" in r.getMessage()]


async def idle(service):
    assert await settle(lambda: not service.running)


@pytest.mark.parametrize(
    "age, made",
    [(None, 1), (timedelta(hours=25), 1), (timedelta(days=-1500), 1), (timedelta(hours=1), 0)],
    ids=["none", "old", "from-the-future", "fresh"],
)
def test_a_missed_backup_is_caught_up_after_the_wait(dirs, age, made):
    start = at(2026, 11, 22, 10, 0)

    async def body():
        clock, service, target = build(dirs, start, keep=10)
        if age is not None:
            put(target, start - age)
        before = len(list_packages(target))
        task = asyncio.create_task(service.run())
        await clock.advance(GRACE - 1)
        early = len(list_packages(target)) - before
        await clock.advance(2)
        await asyncio.sleep(0.05)
        await idle(service)
        task.cancel()
        return early, len(list_packages(target)) - before

    assert run(body()) == (0, made)


def test_a_backup_is_made_at_the_set_local_time(dirs):
    async def body():
        clock, service, target = build(dirs)
        put(target, clock.utc_now() - timedelta(hours=2))  # nothing to catch up
        task = asyncio.create_task(service.run())
        await clock.advance(1.4 * 3600)  # 03:24 local: not yet
        early = len(list_packages(target))
        await clock.advance(0.2 * 3600)
        done = await settle(lambda: len(list_packages(target)) == 2)
        await idle(service)
        task.cancel()
        return early, done, service.status()

    early, done, status = run(body())

    assert early == 1 and done
    assert status["state"] == "ok" and status["last_error"] is None
    assert status["last_success"] == "2026-11-22T02:30:00Z"  # at the set time


def test_every_local_day_around_the_changeover_gets_one_backup_at_half_past_three(dirs):
    async def body():
        clock, service, target = build(dirs, at(2025, 10, 24, 12, 0), keep=10)
        put(target, clock.utc_now() - timedelta(hours=1))
        task = asyncio.create_task(service.run())
        await clock.advance(GRACE + 1)
        for number in range(2, 6):
            await asyncio.sleep(0.05)  # the loop sleeps until the next 03:30
            delay = next_run_delay(clock.utc_now(), time(3, 30), BERLIN)
            await clock.advance(delay + 1)
            await settle(lambda n=number: len(list_packages(target)) == n)
            await idle(service)
        task.cancel()
        return [info.created for info in list_packages(target)][1:]

    local = [created.astimezone(BERLIN) for created in run(body())]
    assert len(local) == len({d.date() for d in local}) >= 3
    assert all((d.hour, d.minute) == (3, 30) for d in local)


def test_keep_prunes_the_oldest_day(dirs):
    async def body():
        clock, service, target = build(dirs)
        for days in (3, 2, 1):
            put(target, clock.utc_now() - timedelta(days=days))
        await service.backup_once()
        return [info.created.day for info in list_packages(target)]

    assert run(body()) == [21, 22]


def test_a_clock_that_went_back_does_not_cost_the_new_backup(dirs):
    async def body():
        clock, service, target = build(dirs)
        for days in (1, 2, 3):
            put(target, clock.utc_now() - timedelta(days=days))
        for days in (400, 401):
            put(target, clock.utc_now() + timedelta(days=days))
        put(target, clock.utc_now() - timedelta(days=0, hours=30))
        await service.backup_once()
        return [info.created.date().isoformat() for info in list_packages(target)]

    left = run(body())

    assert "2026-11-22" in left and len([day for day in left if day.startswith("2027")]) == 2


def test_the_last_success_comes_from_the_newest_file_that_is_not_from_the_future(dirs):
    start = at(2026, 11, 22, 10, 0)
    put(dirs[2], start - timedelta(hours=30))
    put(dirs[2], start + timedelta(days=900))

    _, service, _ = build(dirs, start)

    assert service.status()["last_success"] == "2026-11-21T04:00:00Z"


def test_off_means_no_schedule_but_a_backup_by_hand(dirs):
    async def body():
        clock, service, target = build(dirs, enabled=False)
        assert service.state() == "off"
        task = asyncio.create_task(service.run())
        await clock.advance(48 * 3600)
        await asyncio.sleep(0.05)
        none = len(list_packages(target))
        service.key_renewed()
        assert not service.running
        service.start_now()
        await idle(service)
        task.cancel()
        return none, len(list_packages(target)), service.state()

    assert run(body()) == (0, 1, "off")


def test_without_a_key_it_waits_for_the_password(dirs, caplog):
    async def body():
        _, service, target = build(dirs, key=False)
        assert service.state() == "waiting_for_password"
        with pytest.raises(BackupRefused) as refused:
            service.start_now()
        await service.backup_once()
        return refused.value.code, service.status(), list_packages(target)

    with caplog.at_level(logging.ERROR, logger="confluxius.backup_service"):
        code, status, made = run(body())

    assert code == "backup_waiting_for_password" and made == []
    assert status["state"] == "waiting_for_password" and status["last_error"] is None
    assert errors(caplog) == []


def test_an_unreadable_key_is_named(dirs):
    (dirs[0] / KEY_FILE).write_text("{", encoding="utf-8")

    async def body():
        _, service, _ = build(dirs, key=False)
        with pytest.raises(BackupRefused) as refused:
            service.start_now()
        return refused.value.code, service.state()

    assert run(body()) == ("backup_key_unreadable", "key_unreadable")


@pytest.mark.parametrize("enabled, expected", [(True, 1), (False, 0)])
def test_the_first_key_starts_the_first_backup_once(dirs, enabled, expected):
    async def body():
        _, service, target = build(dirs, enabled=enabled)
        service.key_renewed()
        await idle(service)
        first = len(list_packages(target))
        service.key_renewed()  # there is a file now
        await idle(service)
        return first, len(list_packages(target))

    assert run(body()) == (expected, expected)


def test_key_renewed_never_raises(dirs):
    async def body():
        _, service, _ = build(dirs, key=False)
        service.key_renewed()

    run(body())


def test_only_one_backup_at_a_time(dirs, monkeypatch):
    release = threading.Event()
    calls = []

    def slow(*args, **kwargs):
        calls.append(1)
        release.wait(5)
        raise BackupError("io_failed")

    monkeypatch.setattr(backup_service, "create_package", slow)

    async def body():
        _, service, _ = build(dirs)
        service.start_now()
        with pytest.raises(BackupRefused) as refused:
            service.start_now()
        running = service.status()["running"]
        other = asyncio.create_task(service.backup_once())
        await asyncio.sleep(0.05)
        release.set()
        await other
        return refused.value.code, running, service.running

    assert run(body()) == ("backup_running", True, False)
    assert calls == [1]


def test_a_stop_during_a_backup_ends_in_time_and_leaves_nothing(dirs, monkeypatch):
    real = backup_service.create_package
    entered = threading.Event()

    def held(*args, cancelled, **kwargs):
        entered.set()
        assert cancelled.wait(5)
        return real(*args, cancelled=cancelled, **kwargs)

    monkeypatch.setattr(backup_service, "create_package", held)

    async def body():
        _, service, target = build(dirs)
        runner = asyncio.create_task(service.run())
        service.start_now()
        assert await settle(entered.is_set)
        runner.cancel()
        started = asyncio.get_running_loop().time()
        await service.close(2.0)
        took = asyncio.get_running_loop().time() - started
        with pytest.raises(BackupRefused):
            service.start_now()
        return took, service.running, service.status()["last_error"], list(target.iterdir())

    took, running, error, left = run(body())

    assert took < 2.0 and not running and error is None and left == []
    assert list(dirs[0].glob(f"{WORK_PREFIX}*")) == []


def test_a_close_does_not_wait_longer_than_its_budget(dirs, monkeypatch, caplog):
    release = threading.Event()

    def stuck(*args, **kwargs):
        release.wait(5)
        raise BackupError("cancelled")

    monkeypatch.setattr(backup_service, "create_package", stuck)

    async def body():
        _, service, _ = build(dirs)
        service.start_now()
        await asyncio.sleep(0.05)
        started = asyncio.get_running_loop().time()
        await service.close(0.2)
        took = asyncio.get_running_loop().time() - started
        release.set()
        await idle(service)
        return took

    with caplog.at_level(logging.WARNING, logger="confluxius.backup_service"):
        assert run(body()) < 1.0
    assert any("did not stop" in r.getMessage() for r in caplog.records)


def test_a_missing_chosen_target_is_not_created(dirs, caplog):
    missing = dirs[2].parent / "usb-stick"

    async def body():
        _, service, _ = build(dirs, target=missing)
        assert service.state() == "target_unusable"
        with pytest.raises(BackupRefused) as refused:
            service.start_now()
        await service.backup_once()
        return refused.value.code, service.status()

    with caplog.at_level(logging.ERROR, logger="confluxius.backup_service"):
        code, status = run(body())

    assert code == "backup_target_unusable" and not missing.exists()
    assert status["state"] == "target_unusable" and status["last_error"] == "target_missing"
    assert errors(caplog) == ["backup failed: target_missing"]


def test_the_standard_folder_is_created_when_it_may_be(dirs):
    standard = dirs[2].parent / "data-backups"

    async def body():
        _, service, _ = build(dirs, target=standard, create=True)
        assert service.state() == "ok"
        await service.backup_once()
        return len(list_packages(standard))

    assert run(body()) == 1


def test_a_target_inside_the_data_directory_is_unusable(dirs):
    _, service, _ = build(dirs, target=dirs[0] / "backups", create=True)

    assert service.state() == "target_unusable"
    assert not (dirs[0] / "backups").exists()


def test_a_failure_is_logged_once_per_kind_and_a_success_clears_it(dirs, monkeypatch, caplog):
    real = backup_service.create_package
    fail = [True]

    def sometimes(*args, **kwargs):
        if fail[0]:
            raise BackupError("no_space")
        return real(*args, **kwargs)

    monkeypatch.setattr(backup_service, "create_package", sometimes)

    async def body():
        _, service, _ = build(dirs)
        await service.backup_once()
        await service.backup_once()
        failed = service.status()
        fail[0] = False
        await service.backup_once()
        return failed, service.status()

    with caplog.at_level(logging.ERROR, logger="confluxius.backup_service"):
        failed, good = run(body())

    assert errors(caplog) == ["backup failed: no_space"]
    assert (failed["state"], failed["last_error"]) == ("failed", "no_space")
    assert failed["last_success"] is None
    assert (good["state"], good["last_error"]) == ("ok", None)
    assert good["last_duration_seconds"] >= 0


def test_an_unexpected_error_is_named_by_its_type_only(dirs, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise RuntimeError(f"secret path {dirs[2]}")

    monkeypatch.setattr(backup_service, "create_package", broken)

    async def body():
        _, service, _ = build(dirs)
        await service.backup_once()
        return service.status()

    with caplog.at_level(logging.ERROR, logger="confluxius.backup_service"):
        status = run(body())

    assert status["last_error"] == "RuntimeError"
    assert str(dirs[2]) not in caplog.text


def test_the_status_has_no_path(dirs):
    async def body():
        _, service, target = build(dirs)
        await service.backup_once()
        return service.status(), str(target)

    status, target = run(body())

    assert set(status) == {
        "enabled",
        "state",
        "running",
        "last_success",
        "last_error",
        "last_duration_seconds",
    }
    assert target not in json.dumps(status)


def test_the_backup_runs_in_a_worker_thread(dirs, monkeypatch):
    seen = []
    real = backup_service.create_package

    def spy(*args, **kwargs):
        seen.append(threading.current_thread() is threading.main_thread())
        return real(*args, **kwargs)

    monkeypatch.setattr(backup_service, "create_package", spy)

    async def body():
        _, service, _ = build(dirs)
        await service.backup_once()

    run(body())

    assert seen == [False]


def test_a_damaged_database_gives_a_backup_with_an_error_status(dirs, tmp_path, caplog):
    data = dirs[0]
    for suffix in ("-wal", "-shm"):
        (data / f"closings.db{suffix}").unlink(missing_ok=True)
    (data / "closings.db").write_bytes(b"garbage" * 500)

    async def body():
        _, service, target = build(dirs)
        await service.backup_once()
        await service.backup_once()
        return service.status(), list_packages(target)

    with caplog.at_level(logging.ERROR, logger="confluxius.backup_service"):
        status, made = run(body())

    assert len(made) == 1  # the same day: the newer file replaced the older one
    assert status["last_error"] == "source_damaged" and status["last_success"] is not None
    assert errors(caplog) == ["backup failed: source_damaged (closings.db)"]
    extract_package(made[-1].path, tmp_path / "out", KEY.key)
    assert not (tmp_path / "out" / "closings.db").exists()


def test_a_stop_during_the_copy_ends_before_the_next_database(dirs, monkeypatch):
    data, config, target = dirs
    target.mkdir(exist_ok=True)
    stop = threading.Event()
    copied = []
    real = storage_backup._copy_database

    def copy(source, *args, **kwargs):
        copied.append(source.name)
        version = real(source, *args, **kwargs)
        stop.set()
        return version

    monkeypatch.setattr(storage_backup, "_copy_database", copy)
    assert len([n for n in storage_backup.DATABASES if (data / n).exists()]) > 1
    with pytest.raises(BackupError, match="^cancelled"):
        create_package(
            data, config, target, key=KEY, now=at(2026, 11, 22, 1), version="0", cancelled=stop
        )
    assert len(copied) == 1
    assert not list(data.glob(f"{WORK_PREFIX}*")) and not list(target.iterdir())


@pytest.mark.parametrize("pages", [0, 1])
def test_a_set_stop_ends_the_copy_of_a_single_database(dirs, tmp_path, pages):
    data, _, _ = dirs
    source = next(data / n for n in storage_backup.DATABASES if (data / n).exists())
    stop = threading.Event()
    stop.set()
    with pytest.raises(BackupError, match="^cancelled"):
        storage_backup._copy_database(source, tmp_path / "copy.db", pages, 0, stop)
    assert not (tmp_path / "copy.db").exists()


def test_a_set_stop_ends_the_checksum(tmp_path):
    (tmp_path / "f").write_bytes(b"x")
    stop = threading.Event()
    stop.set()
    with pytest.raises(BackupError, match="^cancelled"):
        storage_backup.sha256_of(tmp_path / "f", stop)


def test_the_next_run_removes_what_a_killed_run_left_behind(dirs):
    _, service, target = build(dirs)
    data = dirs[0]
    target.mkdir(exist_ok=True)
    work = data / f"{WORK_PREFIX}killed"
    work.mkdir()
    part = target / "confluxius-backup-20261101T000000Z.cfxbackup.part"
    part.write_bytes(b"half")
    old = datetime.now(UTC).timestamp() - 7200
    for path in (work, part):
        os.utime(path, (old, old))
    run(service.backup_once())
    assert not work.exists() and not part.exists()
    assert len(list_packages(target)) == 1


def test_a_failed_run_by_hand_is_shown_while_the_schedule_is_off(dirs, monkeypatch):
    _, service, _ = build(dirs, enabled=False)

    def full(*args, **kwargs):
        raise BackupError("no_space")

    monkeypatch.setattr(backup_service, "create_package", full)
    assert service.state() == "off"
    run(service.backup_once())
    assert service.state() == "failed"
    assert service.status()["last_error"] == "no_space"


def test_a_file_that_may_not_be_looked_at_is_left_out(tmp_path, monkeypatch):
    fine = tmp_path / "confluxius-backup-20261122T033000Z.cfxbackup"
    denied = tmp_path / "confluxius-backup-20261121T033000Z.cfxbackup"
    fine.write_bytes(b"x")
    denied.write_bytes(b"x")
    real = Path.is_symlink

    def is_symlink(path):
        if path.name == denied.name:
            raise PermissionError(13, "denied")
        return real(path)

    monkeypatch.setattr(Path, "is_symlink", is_symlink)
    assert [info.name for info in list_packages(tmp_path)] == [fine.name]


def test_a_failure_is_told_once_per_series_and_the_next_success_says_so(dirs, monkeypatch):
    real = backup_service.create_package
    fail = ["no_space"]
    told = []

    def sometimes(*args, **kwargs):
        if fail[0]:
            raise BackupError(fail[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(backup_service, "create_package", sometimes)

    async def body():
        _, service, _ = build(dirs, notify=lambda event, reason: told.append((event, reason)))
        await service.backup_once()
        fail[0] = "target_missing"  # another reason in the same series is not told again
        await service.backup_once()
        fail[0] = None
        await service.backup_once()
        await service.backup_once()  # a second success says nothing

    run(body())
    assert told == [("failed", "no_space"), ("recovered", None)]


def test_a_failing_notice_does_not_stop_the_backup(dirs, monkeypatch, caplog):
    monkeypatch.setattr(
        backup_service,
        "create_package",
        lambda *a, **k: (_ for _ in ()).throw(BackupError("no_space")),
    )

    def broken(event, reason):
        raise RuntimeError("queue full")

    async def body():
        _, service, _ = build(dirs, notify=broken)
        await service.backup_once()
        return service.status()

    with caplog.at_level(logging.WARNING, logger="confluxius.backup_service"):
        status = run(body())
    assert status["last_error"] == "no_space"
    assert "could not queue a notification about the backup: RuntimeError" in caplog.text
