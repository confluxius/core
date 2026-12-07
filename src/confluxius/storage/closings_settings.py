"""The settings of the daily closings, read from the validated `storage.closings` section."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ClosingsSettings:
    enabled: bool
    wait_minutes: int
    lookback_days: int

    @classmethod
    def from_settings(cls, raw: Mapping) -> ClosingsSettings:
        return cls(
            enabled=raw["enabled"],
            wait_minutes=raw["wait_minutes"],
            lookback_days=raw["lookback_days"],
        )
