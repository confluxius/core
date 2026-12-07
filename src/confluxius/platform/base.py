"""Everything that depends on the operating system sits behind this interface.
No other module may use systemd, signals, fixed paths or file permissions."""

from __future__ import annotations

import asyncio
import signal
import sys
from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path


class PlatformServices(ABC):
    name: str

    @property
    @abstractmethod
    def config_dir(self) -> Path: ...

    @property
    @abstractmethod
    def data_dir(self) -> Path: ...

    @property
    @abstractmethod
    def backup_dir(self) -> Path:
        """Where backups go while the configuration names no target of its own."""

    @property
    @abstractmethod
    def creates_backup_dir(self) -> bool:
        """Whether the platform may create `backup_dir` itself."""

    @abstractmethod
    def log_file(self) -> Path | None:
        """File to log to, or None when stderr is collected by the system."""

    @abstractmethod
    def install_stop_handler(
        self, loop: asyncio.AbstractEventLoop, callback: Callable[[], None]
    ) -> None:
        """Arrange for callback to run inside the loop when the system asks us to stop."""

    @abstractmethod
    def protect_secret_file(self, path: Path) -> None:
        """Restrict the file to the account the platform runs as."""

    @abstractmethod
    def time_is_synchronized(self) -> bool | None:
        """True or False if the system can tell, None if it cannot."""

    def notify_ready(self) -> None:
        """Tell the service manager that startup is complete."""

    def notify_alive(self) -> None:
        """Tell the service manager that the event loop is still running."""

    def notify_stopping(self) -> None:
        """Tell the service manager that a controlled shutdown has begun."""

    def extend_start_timeout(self, seconds: float) -> None:
        """Tell the service manager that startup may take `seconds` more from now."""


def install_signal_stop(loop: asyncio.AbstractEventLoop, callback: Callable[[], None]) -> None:
    """Stop on SIGINT/SIGTERM (POSIX) or Ctrl+C/Ctrl+Break (Windows console)."""
    if sys.platform == "win32":
        for number in (signal.SIGINT, signal.SIGBREAK):
            signal.signal(number, lambda *_: loop.call_soon_threadsafe(callback))
    else:
        for number in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(number, callback)
