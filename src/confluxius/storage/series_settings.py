"""The settings of the series store, read from the validated `storage.series` section."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SeriesSettings:
    enabled: bool
    keep_days: int

    @classmethod
    def from_settings(cls, raw: Mapping) -> SeriesSettings:
        return cls(enabled=raw["enabled"], keep_days=raw["keep_days"])
