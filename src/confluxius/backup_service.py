"""The backup of the platform: once a day at the set local time, caught up after a start,
and on request, each time as one encrypted file made in a worker thread.

The copy runs with connections of its own (see `storage.backup`), never in the database
thread, so the recording is not held up. Only one backup runs at a time; a failure is logged
once per kind and the loop goes on. A stop asks the worker to end and waits a bounded time.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, tzinfo
from pathlib import Path

from confluxius.backup_keeper import BackupKeeper
from confluxius.core.clock import Clock
from confluxius.storage.backup import CONFIG_FILE, BackupError
from confluxius.storage.backup_package import (
    create_package,
    list_packages,
    prune_packages,
    remove_leftovers,
)
from confluxius.storage.backup_settings import BackupSettings
from confluxius.storage.backup_target import bounded, target_kind
from confluxius.storage.history_cleaner import next_run_delay

log = logging.getLogger(__name__)

_RECENT = timedelta(hours=24)
_AHEAD = timedelta(minutes=5)  # a file dated further ahead comes from a wrong clock


class BackupRefused(Exception):
    """A backup that cannot be started now. `code`: backup_running,
    backup_waiting_for_password, backup_target_unusable, backup_key_unreadable."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def target_problem(target: Path, data_dir: Path, create_target: bool) -> str | None:
    """Why `target` cannot take backups (a keyword), or None. Writes nothing: it is asked
    for every status."""
    try:
        target.resolve().relative_to(data_dir.resolve())
    except (ValueError, OSError):
        pass
    else:
        return "target_inside_data_dir"
    try:
        if not target.exists():
            # an unmounted stick is not turned into a directory on the system disk
            return None if create_target else "target_missing"
        if not target.is_dir() or not os.access(target, os.W_OK | os.X_OK):
            return "target_unusable"
    except OSError:
        return "target_unusable"
    return None


def _timestamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class BackupService:
    def __init__(
        self,
        *,
        clock: Clock,
        data_dir: Path,
        config_dir: Path,
        settings: BackupSettings,
        target: Path,
        create_target: bool,
        keeper: BackupKeeper,
        tz: Callable[[], tzinfo | None],
        version: str,
        grace_seconds: float,
        config_name: str = CONFIG_FILE,
        notify: Callable[[str, str | None], None] = lambda event, reason: None,
        after: Callable[[Path, datetime], Awaitable[None]] | None = None,
    ) -> None:
        self._clock = clock
        self._data_dir = data_dir
        self._config_dir = config_dir
        self._config_name = config_name
        self._settings = settings
        self.target = target
        self._create_target = create_target
        self._keeper = keeper
        self._tz = tz
        self._version = version
        self._grace = grace_seconds
        self._task: asyncio.Task[None] | None = None
        self._cancelled = threading.Event()
        self._closed = False
        newest = self._dated()
        self._last_success = _timestamp(newest[-1]) if newest else None
        self._last_error: str | None = None
        self._last_duration: float | None = None
        self._reported: set[str] = set()
        # `failed` was told and no backup worked since: the next one that works says so
        self._notify = notify
        self._told_failure = False
        self._after = after  # the copy to another server, after a backup that was written

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def _dated(self) -> list[datetime]:
        """When the files of the target were made, oldest first, without those from the
        future."""
        limit = self._clock.utc_now() + _AHEAD
        found = bounded(f"list:{self.target}", lambda: list_packages(self.target), [])
        return [info.created for info in found if info.created <= limit]

    def _target_problem(self) -> str | None:
        # a network drive whose server is off must not hold up the platform
        return bounded(
            f"problem:{self.target}",
            lambda: target_problem(self.target, self._data_dir, self._create_target),
            "target_unreachable",
        )

    def state(self) -> str:
        """off | target_unusable | key_unreadable | waiting_for_password | failed | ok"""
        if not self._settings.enabled:
            # a run by hand that failed must not hide behind the schedule being off
            return "off" if self._last_error is None else "failed"
        if self._target_problem() is not None:
            return "target_unusable"
        if self._keeper.problem() is not None:
            return "key_unreadable"
        if self._keeper.current() is None:
            return "waiting_for_password"
        return "failed" if self._last_error is not None else "ok"

    def status(self) -> dict[str, object]:
        """What the health endpoint shows; never the target path."""
        return {
            "enabled": self._settings.enabled,
            "state": self.state(),
            "running": self.running,
            "last_success": self._last_success,
            "last_error": self._last_error,
            "last_duration_seconds": self._last_duration,
        }

    def next_run(self) -> str | None:
        """When the schedule makes the next backup; None while it is off."""
        if not self._settings.enabled:
            return None
        now = self._clock.utc_now()
        delay = next_run_delay(now, self._settings.at, self._tz())
        return _timestamp(now + timedelta(seconds=delay))

    def same_device(self) -> bool:
        """Whether the backups lie on the disk of the data they should save."""
        return self.target_kind() == "same_device"

    def target_kind(self) -> str:
        """network | other_device | same_device | unknown (unreachable or not there)."""
        return target_kind(self.target, self._data_dir)

    @property
    def keep(self) -> int:
        return self._settings.keep

    def newest(self) -> Path | None:
        """The newest backup file, None while there is none or the folder does not answer."""
        found = self.packages()
        return found[-1].path if found else None

    def packages(self) -> list:
        """The backup files of the folder, oldest first; none while it does not answer."""
        return bounded(f"list:{self.target}", lambda: list_packages(self.target), [])

    def start_now(self) -> None:
        """Start a backup in the background, also while the schedule is off."""
        if self.running:
            raise BackupRefused("backup_running")
        if self._closed or self._target_problem() is not None:
            raise BackupRefused("backup_target_unusable")
        if self._keeper.problem() is not None:
            raise BackupRefused("backup_key_unreadable")
        if self._keeper.current() is None:
            raise BackupRefused("backup_waiting_for_password")
        self._spawn()

    def _spawn(self) -> asyncio.Task[None]:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._make(), name="backup")
        return self._task

    async def backup_once(self) -> None:
        """Make a backup, or wait for the one under way. Never raises for a failed one."""
        if not self._closed:
            # shielded: a cancelled caller leaves the run to `close`
            await asyncio.shield(self._spawn())

    def key_renewed(self) -> None:
        """The key was made or renewed: if there is no backup yet, make the first one now."""
        try:
            if self._settings.enabled and not self.packages():
                self.start_now()
        except BackupRefused as refused:
            log.info("no first backup yet: %s", refused.code)
        except Exception as error:  # noqa: BLE001 - signing in must not fail for this
            log.warning("no first backup yet: %s", type(error).__name__)

    def target_check(self) -> str | None:
        """Why the folder cannot take backups now, or None; waits two seconds at most."""
        return self._target_problem()

    def _tell(self, event: str, reason: str | None = None) -> None:
        try:
            self._notify(event, reason)
        except Exception as error:  # noqa: BLE001 - telling must never stop the backup
            log.warning("could not queue a notification about the backup: %s", type(error).__name__)

    def _failed(self, kind: str, detail: str = "") -> None:
        self._last_error = kind
        if kind not in self._reported:
            self._reported.add(kind)
            log.error("backup failed: %s%s", kind, detail)
        if not self._told_failure:
            self._told_failure = True
            self._tell("failed", kind)

    def _no_key(self) -> None:
        problem = self._keeper.problem()
        if problem is not None:
            self._failed(problem)
        else:
            log.info("no backup yet: waiting for the password of the first operator")

    async def _make(self) -> None:
        try:
            key = self._keeper.current()
            if key is None:
                self._no_key()
                return
            settings = self._settings
            now = self._clock.utc_now()
            # a run that was killed leaves its work folder behind; the next one takes it away
            await asyncio.to_thread(remove_leftovers, self._data_dir, self.target)
            result = await asyncio.to_thread(
                create_package,
                self._data_dir,
                self._config_dir,
                self.target,
                key=key,
                now=now,
                version=self._version,
                pages=settings.pages,
                pause_ms=settings.pause_ms,
                create_target=self._create_target,
                cancelled=self._cancelled,
                config_name=self._config_name,
            )
            self._last_success = _timestamp(now)
            self._last_duration = result.seconds
            log.info("backup written (%.1f s)", result.seconds)
            await asyncio.to_thread(
                prune_packages, self.target, settings.keep, now=now, protect=result.path
            )
            if self._after is not None:
                await self._after(result.path, now)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - the recording must go on
            kind = str(error).split()[0] if isinstance(error, BackupError) else type(error).__name__
            if kind == "cancelled":
                log.info("backup stopped")
            else:
                self._failed(kind)
            return
        if result.damaged:  # written, but without the damaged databases
            self._failed("source_damaged", f" ({', '.join(result.damaged)})")
        else:
            self._succeeded()

    def _succeeded(self) -> None:
        self._reported.clear()
        self._last_error = None
        if self._told_failure:
            self._told_failure = False
            self._tell("recovered")

    async def run(self) -> None:
        """The loop of the state group: catch up once, then daily."""
        if not self._settings.enabled:
            return
        # a device without a clock of its own needs a moment until the time is right
        await self._clock.sleep(self._grace)
        now = self._clock.utc_now()
        if not any(created > now - _RECENT for created in self._dated()):
            await self.backup_once()
        while True:
            await self._clock.sleep(
                next_run_delay(self._clock.utc_now(), self._settings.at, self._tz())
            )
            await self.backup_once()

    async def close(self, timeout: float) -> None:
        """Stop: ask the worker to end and give it `timeout` seconds."""
        self._closed = True
        self._cancelled.set()
        task = self._task
        if task is None or task.done():
            return
        done, _ = await asyncio.wait({task}, timeout=max(timeout, 0.0))
        if not done:
            log.warning("backup did not stop within %.1f s", timeout)
