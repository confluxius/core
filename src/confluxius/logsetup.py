"""Logging: English, UTC, one ring buffer for the web interface, plus either
stderr (collected by the system journal under systemd) or a rotating file."""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from collections import deque
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from confluxius.core.diagnostics import frames_text

log = logging.getLogger(__name__)

FORMAT = "%(asctime)sZ %(levelname)s %(name)s: %(message)s"


def format_exception_safe(exc_info: tuple) -> str:
    """Exception type names and traceback frames only; messages may carry setting values."""
    _, error, trace = exc_info
    return (type(error).__name__ + "\n" + frames_text(trace)).rstrip("\n")


def safe_message(record: logging.LogRecord) -> str:
    """The formatted message; never raises and never includes the message arguments on failure."""
    try:
        return record.getMessage()
    except Exception:  # noqa: BLE001 - any failure of the message arguments
        try:
            return f"{record.msg} [arguments could not be formatted]"
        except Exception:  # noqa: BLE001 - str(record.msg) itself failed
            return f"<{type(record.msg).__name__}> [message could not be formatted]"


def _handle_error(_record: logging.LogRecord) -> None:
    """Report a failing handler with the exception type only (no message, arguments, traceback)."""
    error = sys.exc_info()[1]
    name = type(error).__name__ if error is not None else "unknown"
    try:
        sys.stderr.write(f"confluxius logging error: {name}\n")
    # stderr is gone, nothing left to do
    except Exception:  # noqa: BLE001, S110
        pass


class SafeFormatter(logging.Formatter):
    """Formatter that never prints exception messages, source lines or failing arguments."""

    def format(self, record: logging.LogRecord) -> str:
        # Another handler may have cached the unsafe text in the record already.
        record.exc_text = None
        record.message = safe_message(record)
        if self.usesTime():
            record.asctime = self.formatTime(record, self.datefmt)
        text = self.formatMessage(record)
        if record.exc_info:
            text = f"{text}\n{self.formatException(record.exc_info)}"
        if record.stack_info:
            text = f"{text}\n{self.formatStack(record.stack_info)}"
        return text

    def formatException(self, ei: tuple) -> str:
        return format_exception_safe(ei)

    def formatStack(self, stack_info: str) -> str:
        """Keep the header and the File/line/function lines, drop the source lines."""
        lines = stack_info.splitlines()
        return "\n".join(line for line in lines if line.startswith("  File ") or line == lines[0])


class RingBufferHandler(logging.Handler):
    """Keeps the newest entries; each carries a per-handler sequence number ("seq").

    emit() runs under self.lock (Handler.handle takes it), and records() takes the same lock,
    so the API can read while other threads log."""

    def __init__(self, capacity: int) -> None:
        super().__init__()
        self._records: deque[dict[str, str | int]] = deque(maxlen=capacity)
        self._seq = 0

    def emit(self, record: logging.LogRecord) -> None:
        message = safe_message(record)
        self._seq += 1
        entry: dict[str, str | int] = {
            "seq": self._seq,
            "time": datetime.fromtimestamp(record.created, UTC).isoformat().replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": message,
        }
        if record.exc_info and record.exc_info[1] is not None:
            entry["exception"] = format_exception_safe(record.exc_info)
        self._records.append(entry)

    def records(self, after: int = 0) -> list[dict[str, str | int]]:
        """Entries with seq greater than `after`, oldest first."""
        with self.lock:
            return [entry for entry in self._records if entry["seq"] > after]


def configure_logging(
    *,
    level: str = "INFO",
    ring_buffer_size: int = 2000,
    log_file: Path | None = None,
    max_bytes: int = 5_000_000,
    backup_count: int = 3,
) -> RingBufferHandler:
    """(Re)configure the root logger. Safe to call more than once."""
    if not isinstance(logging.getLevelName(level), int):
        raise ValueError(f"unknown log level {level!r}")  # noqa: TRY004
    reset_logging()
    formatter = SafeFormatter(FORMAT, datefmt="%Y-%m-%dT%H:%M:%S")
    formatter.converter = time.gmtime

    if log_file is None:
        output: logging.Handler = logging.StreamHandler(sys.stderr)
    else:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        output = RotatingFileHandler(
            log_file, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
        )
    output.setFormatter(formatter)
    ring = RingBufferHandler(ring_buffer_size)

    root = logging.getLogger()
    root.setLevel(level)
    for handler in (output, ring):
        handler._confluxius = True  # marks handlers that reset_logging() may remove
        handler.handleError = _handle_error  # type: ignore[method-assign]
        root.addHandler(handler)
    return ring


def loop_exception_handler(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
    """Log what asyncio reports for exceptions nobody retrieved, without their text.

    The default handler prints repr(task), repr(future), the callback with its arguments
    (context["message"]) and the exception message, which can carry setting values or secrets of
    plugin code. Only a fixed text chosen from the context keys, the exception type and the
    frames (no source lines) are logged."""
    error = context.get("exception")
    name = type(error).__name__ if error is not None else "none"
    frames = frames_text(error.__traceback__) if error is not None else ""
    if "handle" in context:
        what = "exception in callback"
    elif "task" in context or "future" in context:
        what = "exception never retrieved"
    else:
        what = "event loop error"
    log.error("event loop: %s (%s)\n%s", what, name, frames)


def reset_logging() -> None:
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_confluxius", False):
            root.removeHandler(handler)
            handler.close()
