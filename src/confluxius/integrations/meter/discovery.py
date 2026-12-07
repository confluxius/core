"""The set of entities of a meter, kept steady although telegrams differ in size."""

from __future__ import annotations

from collections.abc import Mapping

from confluxius.plugin_api import EntityDescription

GRACE_TELEGRAMS = 10  # a known point must be missing from this many consecutive telegrams ...
GRACE_SECONDS = 60.0  # ... and for this long before it is orphaned


class EntitySet:
    """Some meters alternate between a short and a long data set. New points are added at
    once, a missing point is dropped only after a grace period, so the entities do not flap."""

    def __init__(self) -> None:
        self.entities: dict[str, EntityDescription] = {}
        self._missing: dict[str, tuple[int, float]] = {}  # point -> (telegrams, first time)

    def clear(self) -> None:
        self.entities.clear()
        self._missing.clear()

    def update(self, present: Mapping[str, EntityDescription], now: float) -> bool:
        """Take over a telegram's points; True if the set of points really changed."""
        changed = False
        for point, description in present.items():
            if point not in self.entities:
                changed = True
            self.entities[point] = description
            self._missing.pop(point, None)
        for point in [p for p in self.entities if p not in present]:
            count, since = self._missing.get(point, (0, now))
            self._missing[point] = (count + 1, since)
            if count + 1 >= GRACE_TELEGRAMS and now - since >= GRACE_SECONDS:
                del self.entities[point]
                del self._missing[point]
                changed = True
        return changed
