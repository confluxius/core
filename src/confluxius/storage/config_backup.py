"""A JSON copy of the active configuration version after every activation.

The copies are a safeguard, not an input: they are never edited by hand. They let the
platform start with the last active version when config.db is missing or damaged.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

BACKUP_DIR = "config-backup"
_NAME = re.compile(r"rev-(\d{6,})\.json")


@dataclass(frozen=True)
class Backup:
    revision: int
    activated_at: str
    content: str


def _backups(folder: Path) -> list[tuple[int, Path]]:
    found = []
    for path in folder.iterdir():
        match = _NAME.fullmatch(path.name)
        if match:
            found.append((int(match.group(1)), path))
    return sorted(found, reverse=True)


def write_backup(data_dir: Path, backup: Backup, *, keep: int = 20) -> None:
    """Write the copy atomically (temporary file, fsync, replace), then keep the newest
    `keep`. Raises OSError if the copy cannot be written."""
    folder = data_dir / BACKUP_DIR
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(
        {
            "revision": backup.revision,
            "activated_at": backup.activated_at,
            "content": backup.content,
        },
        ensure_ascii=False,
    )
    handle, temporary = tempfile.mkstemp(prefix=".rev-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, folder / f"rev-{backup.revision:06d}.json")
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    for _, old in _backups(folder)[keep:]:
        old.unlink(missing_ok=True)


def newest_backup(data_dir: Path) -> Backup | None:
    """The newest readable copy; unreadable or invalid ones are skipped with a warning."""
    folder = data_dir / BACKUP_DIR
    try:
        candidates = _backups(folder)
    except OSError:
        return None
    for revision, path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            backup = Backup(int(data["revision"]), str(data["activated_at"]), data["content"])
            if backup.revision != revision or not isinstance(backup.content, str):
                raise ValueError("revision or content does not match")
            json.loads(backup.content)
        except (OSError, ValueError, KeyError, TypeError) as error:
            log.warning(
                "configuration backup %s is unreadable and skipped (%s)",
                path.name,
                type(error).__name__,
            )
            continue
        return backup
    return None
