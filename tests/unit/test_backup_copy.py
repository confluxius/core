import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_backup_remote import HOST_KEY

from confluxius.backup_copy import BackupCopier, CopyRefused
from confluxius.core.clock import FakeClock
from confluxius.storage.backup_remote import RemoteError, RemoteSettings

ON = RemoteSettings(True, "nas", 22, "sicherung", "backups", HOST_KEY)
NOW = datetime(2026, 12, 18, 2, 30, tzinfo=UTC)


class Remote:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.copied = []
        self.hang = False

    async def copy(self, settings, source, keep, now=None):
        if self.hang:
            await asyncio.sleep(60)
        self.copied.append((source.name, keep))
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome is not None:
            raise outcome
        return []


def build(remote, settings=ON, newest="b.cfxbackup", told=None):
    return BackupCopier(
        FakeClock(NOW),
        remote,
        settings,
        keep=lambda: 7,
        newest=lambda: None if newest is None else Path(newest),
        available=True,
        notify=lambda event, reason: (told if told is not None else []).append((event, reason)),
    )


def test_a_failure_is_told_once_per_series_and_the_next_copy_says_so(tmp_path):
    told = []
    remote = Remote(RemoteError("copy_unreachable"), RemoteError("copy_auth_failed"), None, None)
    copier = build(remote, told=told)

    async def body():
        for _ in range(4):
            await copier.after_backup(tmp_path / "a.cfxbackup", NOW)

    asyncio.run(body())
    assert told == [("copy_failed", "copy_unreachable"), ("copy_recovered", None)]
    assert copier.status()["last_error"] is None
    assert copier.status()["last_copy"] == "2026-12-18T02:30:00Z"


def test_switched_off_or_incomplete_nothing_is_copied(tmp_path):
    remote = Remote()
    incomplete = build(remote, RemoteSettings(True, "nas", 22, "sicherung", "", ""))
    off = build(remote, RemoteSettings())

    async def body():
        await incomplete.after_backup(tmp_path / "a", NOW)
        await off.after_backup(tmp_path / "a", NOW)

    asyncio.run(body())
    assert remote.copied == []
    with pytest.raises(CopyRefused, match="backup_copy_off"):
        off.start_now()


def test_switching_off_forgets_the_last_error(tmp_path):
    copier = build(Remote(RemoteError("copy_no_space")))
    asyncio.run(copier.after_backup(tmp_path / "a", NOW))
    assert copier.status()["last_error"] == "copy_no_space"
    copier.apply(RemoteSettings())
    assert copier.status() == {
        "enabled": False,
        "running": False,
        "last_copy": None,
        "last_error": None,
    }


def test_copy_now_takes_the_newest_backup_and_only_one_at_a_time():
    remote = Remote()

    async def body():
        copier = build(remote)
        copier.start_now()
        with pytest.raises(CopyRefused, match="backup_copy_running"):
            copier.start_now()
        await copier._task
        nothing = build(remote, newest=None)
        with pytest.raises(CopyRefused, match="backup_copy_nothing"):
            nothing.start_now()

    asyncio.run(body())
    assert remote.copied == [("b.cfxbackup", 7)]


def test_closing_stops_a_copy_under_way():
    remote = Remote()
    remote.hang = True

    async def body():
        copier = build(remote)
        copier.start_now()
        await asyncio.sleep(0.05)
        assert copier.status()["running"] is True
        await copier.close()
        assert copier._task.cancelled()
        with pytest.raises(CopyRefused, match="backup_copy_off"):
            copier.start_now()

    asyncio.run(body())
