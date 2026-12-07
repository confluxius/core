"""The settings of the hourly statistics, read from the validated `storage.statistics` section."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class StatisticsSettings:
    enabled: bool
    flush_seconds: float

    @classmethod
    def from_settings(cls, raw: Mapping) -> StatisticsSettings:
        return cls(enabled=raw["enabled"], flush_seconds=raw["flush_seconds"])
