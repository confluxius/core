"""The settings of the backup, read from the validated `storage.backup` section.
`target` None: the standard folder of the platform."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time
from pathlib import Path


@dataclass(frozen=True, slots=True)
class BackupSettings:
    enabled: bool
    target: Path | None
    at: time
    keep: int
    pages: int
    pause_ms: int

    @classmethod
    def from_settings(cls, raw: Mapping) -> BackupSettings:
        hour, minute = raw["time"].split(":")
        target = raw["target"].strip()
        return cls(
            enabled=raw["enabled"],
            target=Path(target) if target else None,
            at=time(int(hour), int(minute)),
            keep=raw["keep"],
            pages=raw["pages"],
            pause_ms=raw["pause_ms"],
        )
