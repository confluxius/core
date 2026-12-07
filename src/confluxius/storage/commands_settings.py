"""The settings of the command core, read from the validated `control` section."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CommandsSettings:
    enabled: bool
    dedup_seconds: int
    device_min_interval_seconds: float
    execute_timeout_seconds: float
    queue_limit: int
    keep_days: int
    active: bool = False
    devices: frozenset[str] = frozenset()
    reconcile_seconds: float = 300

    @classmethod
    def from_settings(cls, raw: Mapping) -> CommandsSettings:
        return cls(
            enabled=raw["enabled"],
            dedup_seconds=raw["dedup_seconds"],
            device_min_interval_seconds=raw["device_min_interval_seconds"],
            execute_timeout_seconds=raw["execute_timeout_seconds"],
            queue_limit=raw["queue_limit"],
            keep_days=raw["keep_days"],
            active=raw["active"],
            devices=frozenset(raw["devices"]),
            reconcile_seconds=raw["reconcile_seconds"],
        )
