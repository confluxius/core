"""The settings of the raw history, read from the validated `storage.history` section."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time
from decimal import Decimal

from confluxius.plugin_api.export import Matcher

DEFAULT_MIN_INTERVAL_SECONDS = 10.0
DEFAULT_SUPPORT_MINUTES = 60.0


@dataclass(frozen=True, slots=True)
class Policy:
    """How one entity is stored: `every`, `on_change`, `interval` or `never`."""

    strategy: str
    threshold: Decimal
    min_interval_seconds: float
    support_minutes: float


@dataclass(frozen=True, slots=True)
class Rule:
    """The first rule that matches an entity decides; `policy` None changes only the retention."""

    match: Matcher
    measurement_classes: frozenset[str]
    policy: Policy | None
    keep_days: int | None


@dataclass(frozen=True, slots=True)
class HistorySettings:
    enabled: bool
    bundle_seconds: float
    raw_days: int
    max_database_mb: int
    cleanup_time: time
    rules: tuple[Rule, ...]

    @classmethod
    def from_settings(cls, raw: Mapping) -> HistorySettings:
        hour, minute = raw["cleanup_time"].split(":")
        return cls(
            enabled=raw["enabled"],
            bundle_seconds=raw["bundle_seconds"],
            raw_days=raw["raw_days"],
            max_database_mb=raw["max_database_mb"],
            cleanup_time=time(int(hour), int(minute)),
            rules=tuple(_rule(entry) for entry in raw["rules"]),
        )


def _rule(entry: Mapping) -> Rule:
    match = entry["match"]
    policy = None
    if entry["strategy"] is not None:
        threshold = entry["threshold"]
        interval = entry["min_interval_seconds"]
        support = entry["support_minutes"]
        policy = Policy(
            entry["strategy"],
            Decimal(0) if threshold is None else Decimal(str(threshold)),
            DEFAULT_MIN_INTERVAL_SECONDS if interval is None else float(interval),
            DEFAULT_SUPPORT_MINUTES if support is None else float(support),
        )
    return Rule(
        match=Matcher.from_settings(match),
        measurement_classes=frozenset(match["measurement_classes"]),
        policy=policy,
        keep_days=entry["keep_days"],
    )


def ignored_thresholds(raw: Mapping) -> list[int]:
    """Indexes of the rules whose `threshold` has no effect: only `on_change` uses it."""
    return [
        index
        for index, entry in enumerate(raw["rules"])
        if entry["threshold"] is not None and entry["strategy"] != "on_change"
    ]
