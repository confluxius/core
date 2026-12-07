"""Platform for development and tests on any operating system: runs in a console,
has no service manager, and keeps its directories wherever it is told."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable, Mapping
from pathlib import Path

from confluxius.platform.base import PlatformServices, install_signal_stop


class GenericPlatform(PlatformServices):
    name = "generic"

    def __init__(self, config_dir: Path, data_dir: Path, backup_dir: Path | None = None) -> None:
        self._config_dir = config_dir
        self._data_dir = data_dir
        self._backup_dir = backup_dir

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> GenericPlatform:
        return cls(
            Path(env.get("CONFLUXIUS_CONFIG_DIR", "config")).resolve(),
            Path(env.get("CONFLUXIUS_DATA_DIR", "data")).resolve(),
            Path(env["CONFLUXIUS_BACKUP_DIR"]).resolve()
            if env.get("CONFLUXIUS_BACKUP_DIR")
            else None,
        )

    @property
    def config_dir(self) -> Path:
        return self._config_dir

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    @property
    def backup_dir(self) -> Path:
        if self._backup_dir is not None:
            return self._backup_dir
        return self._data_dir.parent / f"{self._data_dir.name}-backups"

    @property
    def creates_backup_dir(self) -> bool:
        return True

    def log_file(self) -> Path | None:
        return None

    def install_stop_handler(
        self, loop: asyncio.AbstractEventLoop, callback: Callable[[], None]
    ) -> None:
        install_signal_stop(loop, callback)

    def protect_secret_file(self, path: Path) -> None:
        # Owner-only on POSIX. On Windows chmod can only toggle read-only, so the
        # development platform leaves the file as it is; the service platform for
        # Windows sets an access control list instead.
        if os.name == "posix":
            os.chmod(path, 0o600)

    def time_is_synchronized(self) -> bool | None:
        return None
