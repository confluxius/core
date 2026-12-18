"""The copy of the backups to another server: after each backup that was written, and on
request the newest one. Its state stands beside that of the backup; a copy that fails does not
make the backup fail. A failure is told once per series, like that of the backup.

The settings apply at once when the page saves them."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from confluxius.core.clock import Clock
from confluxius.storage.backup_remote import (
    RemoteCopy,
    RemoteError,
    RemoteSettings,
    settings_problem,
)

log = logging.getLogger(__name__)


def _timestamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class CopyRefused(Exception):
    """`code`: backup_copy_off, backup_copy_running, backup_copy_nothing."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class BackupCopier:
    def __init__(
        self,
        clock: Clock,
        remote: RemoteCopy,
        settings: RemoteSettings,
        *,
        keep: Callable[[], int],
        newest: Callable[[], Path | None],
        available: bool,
        notify: Callable[[str, str | None], None] = lambda event, reason: None,
    ) -> None:
        self._clock = clock
        self._remote = remote
        self._keep = keep
        self._newest = newest
        self.available = available
        self._notify = notify
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._running = False
        self._current: asyncio.Task | None = None  # the task that copies now, to stop it
        self._last_copy: str | None = None
        self._last_error: str | None = None
        self._told_failure = False
        self._closed = False
        self.settings = settings
        self.apply(settings)

    @property
    def remote(self) -> RemoteCopy:
        return self._remote

    def apply(self, settings: RemoteSettings) -> None:
        """New settings, from now on."""
        problem = settings_problem(settings)
        if settings.enabled and problem is not None:
            log.warning("the copy of backups is off: %s %s", problem[0], problem[1])
        if settings != self.settings and not settings.enabled:
            self._last_error = None  # switched off: what went wrong before no longer counts
        self.settings = settings

    @property
    def active(self) -> bool:
        return self.available and self.settings.enabled and settings_problem(self.settings) is None

    def status(self) -> dict[str, object]:
        return {
            "enabled": self.active,
            "running": self._running,
            "last_copy": self._last_copy,
            "last_error": self._last_error,
        }

    async def after_backup(self, path: Path, now: datetime) -> None:
        """A backup was written: copy it over, if a copy is wanted."""
        if self.active and not self._closed:
            await self._copy(path, now)

    def start_now(self) -> None:
        """Copy the newest backup now, in the background."""
        if not self.active or self._closed:
            raise CopyRefused("backup_copy_off")
        if self._running or (self._task is not None and not self._task.done()):
            raise CopyRefused("backup_copy_running")
        newest = self._newest()
        if newest is None:
            raise CopyRefused("backup_copy_nothing")
        self._task = asyncio.get_running_loop().create_task(
            self._copy(newest, self._clock.utc_now()), name="backup-copy"
        )

    async def _copy(self, path: Path, now: datetime) -> None:
        async with self._lock:
            self._running = True
            self._current = asyncio.current_task()
            started = self._clock.monotonic()
            try:
                gone = await self._remote.copy(self.settings, path, self._keep(), now)
            except asyncio.CancelledError:
                raise
            except RemoteError as error:
                self._failed(error.code)
                return
            except Exception as error:  # noqa: BLE001 - the backup goes on
                log.warning("copy of the backup failed: %s", type(error).__name__)
                self._failed("copy_failed")
                return
            finally:
                self._running = False
                self._current = None
            log.info(
                "backup copied to the other server (%.1f s, %d old removed there)",
                self._clock.monotonic() - started,
                len(gone),
            )
            self._last_copy = _timestamp(self._clock.utc_now())
            self._last_error = None
            if self._told_failure:
                self._told_failure = False
                self._tell("copy_recovered")

    def _failed(self, kind: str) -> None:
        if self._last_error != kind:
            log.error("copy of the backup failed: %s", kind)
        self._last_error = kind
        if not self._told_failure:
            self._told_failure = True
            self._tell("copy_failed", kind)

    def _tell(self, event: str, reason: str | None = None) -> None:
        try:
            self._notify(event, reason)
        except Exception as error:  # noqa: BLE001 - telling must never stop the copy
            log.warning("could not queue a notification about the copy: %s", type(error).__name__)

    async def close(self) -> None:
        """Stop a copy under way; OpenSSH is ended with it."""
        self._closed = True
        tasks = {t for t in (self._task, self._current) if t is not None and not t.done()}
        for task in tasks:
            task.cancel()  # the backup itself is written already when its copy runs
        if tasks:
            await asyncio.wait(tasks, timeout=10)
