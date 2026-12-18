"""Notifications about the platform itself, beside those about devices: a backup that failed,
and the first one that worked again after that.

They go the way the page "notifications" set up, only while notifications are on and the
switch for backups is too. A message that cannot be sent is tried again a few times; it is not
kept over a restart, the next failure of a backup tells again. The texts name no path, no
server and no text of an error."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from confluxius.config.notifications import NotificationSettings
from confluxius.core.clock import Clock
from confluxius.i18n import Translator
from confluxius.notify_delivery import Sender
from confluxius.notify_ntfy import SendError
from confluxius.notify_text import Message

log = logging.getLogger(__name__)

TRIES = 3
GAP_SECONDS = 120.0
# the reasons of a failure, in words; any other is told as "other"
REASONS = frozenset(
    {
        "target_missing",
        "target_unusable",
        "target_unreachable",
        "target_inside_data_dir",
        "no_space",
        "source_damaged",
        "key_unreadable",
        "copy_auth_failed",
        "copy_host_key_changed",
        "copy_unreachable",
        "copy_folder_missing",
        "copy_no_space",
    }
)


class SystemNotices:
    def __init__(
        self,
        clock: Clock,
        sender: Sender,
        settings: Callable[[], NotificationSettings | None],
        *,
        language: Callable[[], str],
        translator: Translator,
        tries: int = TRIES,
        gap: float = GAP_SECONDS,
    ) -> None:
        self._clock = clock
        self._sender = sender
        self._settings = settings
        self._language = language
        self._translator = translator
        self._tries = tries
        self._gap = gap
        self._tasks: set[asyncio.Task[None]] = set()

    def _text(self, key: str) -> str:
        return self._translator.translate(f"core.notify.backup.{key}", self._language())

    def message(self, event: str, reason: str | None) -> Message:
        """`failed` (with its reason), `copy_failed`, `recovered` or `copy_recovered`."""
        title = self._text(f"{event}.title")
        if event in ("failed", "copy_failed"):
            known = reason if reason in REASONS else "other"
            return Message(title, self._text(f"reason.{known}"), priority=4)
        return Message(title, self._text(f"{event}.body"))

    def backup_changed(self, event: str, reason: str | None = None) -> None:
        """A backup failed or works again: tell it, if that is wanted."""
        settings = self._settings()
        if settings is None or not settings.enabled or not settings.backup:
            return
        message = self.message(event, reason)
        task = asyncio.get_running_loop().create_task(
            self._send(settings, message), name="notify-backup"
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send(self, settings: NotificationSettings, message: Message) -> None:
        for attempt in range(1, self._tries + 1):
            try:
                await self._sender.send(settings.active, message)
            except SendError as error:
                if attempt == self._tries or not error.temporary:
                    log.warning("a notification about the backup could not be sent: %s", error.code)
                    return
                await self._clock.sleep(self._gap)
            else:
                log.info("a notification about the backup was sent")
                return

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
