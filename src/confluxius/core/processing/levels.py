"""When a value that `max_step` or `monotonic` rejects is no error but a new level: a swapped
meter, or an old level that was one absurd reading.

Both compare with the last valid value, which only a valid reading moves: without a way out,
every reading after a real jump would be rejected until the next start."""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass
from typing import Any

from confluxius.core.processing.chain import Outcome
from confluxius.core.processing.decode import StageFailure
from confluxius.core.processing.stages import apply_plausible
from confluxius.plugin_api.contracts import Value
from confluxius.plugin_api.vocabulary import Quality

# Both must be reached. The time keeps out a meter that reports 0 for a while after a restart:
# the statistics would count the way back to its real reading as energy.
NEW_LEVEL_SECONDS = 600.0
NEW_LEVEL_READINGS = 3

_COMPARED = frozenset({"step_too_large", "decreasing"})


@dataclass(slots=True)
class _Level:
    value: Value
    since: float
    readings: int = 1


class LevelWatch:
    """Keeps the last valid values of one device or read group."""

    def __init__(self) -> None:
        self._levels: dict[str, _Level] = {}

    def learn(
        self,
        memory: MutableMapping[str, Value],
        point: str,
        outcome: Outcome,
        spec: Mapping[str, Any] | None,
        now: float,
    ) -> bool:
        """Take an outcome into `memory`, the last valid values by point. `spec` is the
        `plausible` stage of the point, `now` monotonic. True if the rejected readings have
        become the new level: the memory of the point is empty then, and its next reading is
        checked like the first after a start."""
        if outcome.quality is Quality.VALID and outcome.value is not None:
            memory[point] = outcome.value
            self._levels.pop(point, None)
            return False
        if outcome.reason not in _COMPARED or not spec or not outcome.steps:
            return False
        level = self._follow(point, outcome.steps[-1].value, spec, now)
        if level.readings < NEW_LEVEL_READINGS or now - level.since < NEW_LEVEL_SECONDS:
            return False
        del self._levels[point]
        memory.pop(point, None)
        return True

    def _follow(self, point: str, value: Value, spec: Mapping[str, Any], now: float) -> _Level:
        """The level with one more reading, or a new one if the reading does not fit it."""
        level = self._levels.get(point)
        if level is None or not _fits(value, spec, level.value):
            level = self._levels[point] = _Level(value, now)
        else:
            level.value = value
            level.readings += 1
        return level


def _fits(value: Value, spec: Mapping[str, Any], previous: Value) -> bool:
    try:
        apply_plausible(value, spec, previous)
    except StageFailure:
        return False
    return True
