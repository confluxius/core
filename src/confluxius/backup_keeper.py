"""Keeps the device key of the backups up to date with the password of the first operator.

The platform calls `password_seen` wherever it holds that password in clear text anyway
(setup, login, change of password). Synchronous and slow (scrypt): run it in a worker thread.
"""

from __future__ import annotations

import logging
from pathlib import Path

from confluxius.core.clock import Clock
from confluxius.storage.backup_key import (
    DeviceKey,
    KeyFileError,
    load_device_key,
    needs_wrap,
    new_device_key,
    save_device_key,
)

log = logging.getLogger(__name__)


class BackupKeeper:
    def __init__(self, data_dir: Path, clock: Clock) -> None:
        self._data_dir = data_dir
        self._clock = clock

    def _load(self) -> tuple[DeviceKey | None, str | None]:
        try:
            return load_device_key(self._data_dir), None
        except KeyFileError:
            return None, "key_unreadable"

    def current(self) -> DeviceKey | None:
        return self._load()[0]

    def problem(self) -> str | None:
        return self._load()[1]

    def password_seen(self, user_id: int, password: str, password_hash: str) -> bool:
        """`password` of the first operator, matching `password_hash`. True when a new key was
        written: the first time, after a change of password or user, or over a broken file."""
        current, problem = self._load()
        if not needs_wrap(current, user_id, password_hash):
            return False
        key = new_device_key(password, user_id, password_hash, self._clock.utc_now())
        save_device_key(self._data_dir, key)
        if problem is not None:
            log.warning("the unreadable backup key file was replaced")
        return True
