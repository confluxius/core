"""Linux as a systemd service: readiness, watchdog and stop notifications go to
the socket systemd passes in NOTIFY_SOCKET; logs go to stderr and thus the journal."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
from collections.abc import Callable, Mapping
from pathlib import Path

from confluxius.platform.base import PlatformServices, install_signal_stop

log = logging.getLogger(__name__)


class LinuxPlatform(PlatformServices):
    name = "linux"

    def __init__(
        self,
        env: Mapping[str, str],
        *,
        timesync_dir: Path = Path("/run/systemd/timesync"),
    ) -> None:
        self._config_dir = Path(env.get("CONFLUXIUS_CONFIG_DIR", "/etc/confluxius")).resolve()
        self._data_dir = Path(env.get("CONFLUXIUS_DATA_DIR", "/var/lib/confluxius")).resolve()
        self._backup_dir = Path(
            env.get("CONFLUXIUS_BACKUP_DIR") or "/var/backups/confluxius"
        ).resolve()
        self._notify_socket = env.get("NOTIFY_SOCKET")
        self._timesync_dir = timesync_dir

    @property
    def config_dir(self) -> Path:
        return self._config_dir

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    @property
    def backup_dir(self) -> Path:
        return self._backup_dir

    @property
    def creates_backup_dir(self) -> bool:
        return False  # the installation makes it, with the right owner

    def log_file(self) -> Path | None:
        return None

    def install_stop_handler(
        self, loop: asyncio.AbstractEventLoop, callback: Callable[[], None]
    ) -> None:
        install_signal_stop(loop, callback)

    def protect_secret_file(self, path: Path) -> None:
        os.chmod(path, 0o600)

    def time_is_synchronized(self) -> bool | None:
        # systemd-timesyncd creates this file after the first successful sync.
        if not self._timesync_dir.is_dir():
            return None
        return (self._timesync_dir / "synchronized").exists()

    def notify_ready(self) -> None:
        self._notify(b"READY=1")

    def notify_alive(self) -> None:
        self._notify(b"WATCHDOG=1")

    def notify_stopping(self) -> None:
        self._notify(b"STOPPING=1")

    def extend_start_timeout(self, seconds: float) -> None:
        self._notify(b"EXTEND_TIMEOUT_USEC=%d" % int(seconds * 1_000_000))

    def _notify(self, message: bytes) -> None:
        if not self._notify_socket:
            return
        address = self._notify_socket
        if address.startswith("@"):  # abstract socket namespace
            address = "\0" + address[1:]
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                sock.sendto(message, address)
        except OSError as error:
            log.debug("service notification failed: %s", error)
