"""The backup of the platform: the service that writes it, its key, the copy to another server
and the notices about both. Also the other way: a restore confirmed in the first setup is put in
place at the next start."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import tzinfo
from pathlib import Path

from confluxius import __version__
from confluxius.backup_admin import BackupAdmin
from confluxius.backup_copy import BackupCopier
from confluxius.backup_keeper import BackupKeeper
from confluxius.backup_service import BackupService
from confluxius.config.notifications import NotificationSettings
from confluxius.config.secret_store import SecretStore
from confluxius.config.versions import ConfigVersions
from confluxius.core.clock import Clock
from confluxius.i18n import Translator
from confluxius.notify_channels import ChannelSender
from confluxius.notify_system import SystemNotices
from confluxius.platform import PlatformServices
from confluxius.storage.backup_package import remove_leftovers
from confluxius.storage.backup_remote import RemoteCopy, RemoteSettings
from confluxius.storage.backup_remote import available as remote_available
from confluxius.storage.backup_settings import BackupSettings
from confluxius.storage.backup_target import bounded
from confluxius.storage.restore import KNOWN_SCHEMAS
from confluxius.storage.restore_pending import PENDING_DIR, Outcome, apply_pending

log = logging.getLogger(__name__)

# while a restore is applied at the start: ask this often for this much more time
RESTORE_EXTEND_EVERY = 30.0
RESTORE_EXTEND_SECONDS = 120.0


class PlatformBackup:
    """The backup: always there, also to be started by hand; whether it runs on its own is a
    setting."""

    def __init__(
        self,
        platform: PlatformServices,
        clock: Clock,
        config_file: Path,
        settings: Callable[[], Mapping],
        *,
        zone: Callable[[], tzinfo | None],
        notifications: Callable[[], NotificationSettings | None],
        translator: Translator,
    ) -> None:
        self._clock = clock
        self._data_dir = platform.data_dir
        self._settings = settings
        self._translator = translator
        self.keeper = BackupKeeper(self._data_dir, clock)
        section = settings()["storage"]["backup"]
        if section["include_secrets"]:
            log.warning("backup include_secrets has no effect")
        own = BackupSettings.from_settings(section)
        self._scheduled = own.enabled
        self.notices = SystemNotices(
            clock,
            ChannelSender.for_version(__version__),
            notifications,
            language=lambda: str(settings()["language"]),
            translator=translator,
        )
        self.service = BackupService(
            clock=clock,
            data_dir=self._data_dir,
            config_dir=config_file.parent,
            config_name=config_file.name,
            settings=own,
            target=own.target or platform.backup_dir,
            create_target=own.target is None and platform.creates_backup_dir,
            keeper=self.keeper,
            tz=zone,
            version=__version__,
            grace_seconds=settings()["scheduler"]["time_sync_grace_seconds"],
            notify=self.notices.backup_changed,
            after=lambda path, now: self.copier.after_backup(path, now),
        )
        self.copier = BackupCopier(
            clock,
            RemoteCopy(self._data_dir),
            RemoteSettings.from_settings(section.get("remote")),
            keep=lambda: self.service.keep,
            newest=self.service.newest,
            available=remote_available(),
            notify=self.notices.backup_changed,
        )

    def check_target(self) -> None:
        """Clear what an aborted backup left and warn about a target that does not serve. An
        unusable target stops only the backup."""
        target = self.service.target
        # a network drive whose server is off must not hold up the start: each look at the
        # folder waits two seconds at most, the leftovers go with the next backup
        bounded(f"leftovers:{target}", lambda: remove_leftovers(self._data_dir, target), None)
        if not self._scheduled:
            return
        reason = self.service.target_check()
        if reason is not None:
            log.warning("backup target unusable: %s; no backups are made", reason)
            return
        if self.service.same_device():
            log.warning(
                "backup target is on the same device as the data directory;"
                " a failing disk takes both"
            )

    def admin(
        self,
        *,
        versions: ConfigVersions | None,
        secrets: SecretStore,
        yaml_sections: Callable[[], frozenset[str]],
        user_name: Callable[[int], Awaitable[str | None]],
    ) -> BackupAdmin:
        """The service of the backup page."""
        return BackupAdmin(
            self.service,
            copier=self.copier,
            keeper=self.keeper,
            versions=versions,
            secrets=secrets,
            data_dir=self._data_dir,
            settings=self._settings,
            yaml_sections=yaml_sections,
            user_name=user_name,
            translator=self._translator,
        )

    async def close(self, deadline: float) -> None:
        """End a backup under way by `deadline` (monotonic); what it has not finished is
        removed."""
        await self.copier.close()
        await self.service.close(deadline - self._clock.monotonic())
        await self.notices.close()


async def apply_confirmed_restore(
    platform: PlatformServices, config_file: Path, clock: Clock
) -> Outcome | None:
    """Put a restore confirmed in the first setup in place: before the configuration is read and
    before a database is opened, which are both part of it. The service manager is asked for
    more time while it runs (a large history takes a while on a small device). None if there is
    nothing to restore."""
    if not (platform.data_dir / PENDING_DIR).exists():
        return None
    work = asyncio.create_task(
        asyncio.to_thread(
            apply_pending,
            platform.data_dir,
            config_file.parent,
            now=clock.utc_now(),
            known_schemas=KNOWN_SCHEMAS,
            config_name=config_file.name,
        )
    )
    while True:
        platform.extend_start_timeout(RESTORE_EXTEND_SECONDS)
        done, _ = await asyncio.wait({work}, timeout=RESTORE_EXTEND_EVERY)
        if done:
            return work.result()
