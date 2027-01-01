"""The level of a deviation: fine, a hint or a warning.

Each limit has to be reached without a break for the whole waiting time. A gap in the data
starts the wait again, but never changes the level: silence is no all-clear."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class Level(StrEnum):
    OK = "ok"
    HINT = "hint"
    WARNING = "warning"


_RANK = {Level.OK: 0, Level.HINT: 1, Level.WARNING: 2}


@dataclass(frozen=True, slots=True)
class Limits:
    hint: Decimal
    warning: Decimal
    clear: Decimal
    hold_seconds: float


class Stages:
    def __init__(self, limits: Limits, level: Level = Level.OK) -> None:
        self._limits = limits
        self.level = level
        self._since: dict[Level, float] = {}  # since when a limit is reached (monotonic)

    def step(self, now: float, deviation: Decimal | None) -> Level:
        """Take the deviation of this moment; None while there is none."""
        if deviation is None:
            self._since.clear()
            return self.level
        size = abs(deviation)
        if size < self._limits.clear:
            self._since.clear()
            self.level = Level.OK
            return self.level
        for level, limit in (
            (Level.HINT, self._limits.hint),
            (Level.WARNING, self._limits.warning),
        ):
            if size < limit:
                self._since.pop(level, None)
            elif now - self._since.setdefault(level, now) >= self._limits.hold_seconds:
                self.level = max(self.level, level, key=_RANK.__getitem__)
        return self.level

    def due(self) -> float | None:
        """When the next wait ends that would raise the level."""
        higher = [at for level, at in self._since.items() if _RANK[level] > _RANK[self.level]]
        return min(higher) + self._limits.hold_seconds if higher else None
