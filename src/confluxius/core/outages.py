"""When the silence of a device is worth a message, and when it is over.

`OutageWatch` gets the condition of every watched device again and again and says what is to be
told. It reads and sends nothing itself, and knows only the monotonic time it is handed."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

# messages of devices at the same connection are joined within this time
JOIN_SECONDS = 60.0
# a device that is gone this long was removed; a restart of its instance is shorter
GONE_SECONDS = 60.0


class Condition(StrEnum):
    UP = "up"
    DOWN = "down"
    QUIET = "quiet"  # silent, and expected to be (night)
    UNKNOWN = "unknown"  # nothing can be said yet
    ABSENT = "absent"  # the device is not there (any more)


@dataclass(frozen=True, slots=True)
class Watched:
    instance: str
    name: str
    group: str  # the connection: devices that share it fail together
    condition: Condition
    last_value: str | None


@dataclass(frozen=True, slots=True)
class OutageNotice:
    kind: Literal["down", "up"]
    instances: tuple[str, ...]
    names: tuple[str, ...]
    started: float  # monotonic, like `ended`
    ended: float | None
    last_value: str | None


@dataclass(frozen=True, slots=True)
class OpenOutage:
    instance: str
    name: str
    group: str
    started: float
    reported: bool


@dataclass(slots=True)
class _Outage:
    instance: str
    name: str
    group: str
    started: float
    reported: bool = False
    last_value: str | None = None
    down: bool = True  # in the last step
    returned: float | None = None  # a reported outage is over, but that is not told yet
    absent: float | None = None


def _notice(kind: Literal["down", "up"], outages: list[_Outage]) -> OutageNotice:
    ended = [o.returned for o in outages if o.returned is not None]
    return OutageNotice(
        kind,
        tuple(o.instance for o in outages),
        tuple(o.name for o in outages),
        min(o.started for o in outages),
        max(ended) if kind == "up" else None,
        outages[0].last_value if len(outages) == 1 else None,
    )


class OutageWatch:
    def __init__(self, after_seconds: float) -> None:
        self._after = after_seconds
        self._open: dict[str, _Outage] = {}

    def set_after(self, seconds: float) -> None:
        self._after = seconds

    def open(self) -> list[OpenOutage]:
        return [
            OpenOutage(o.instance, o.name, o.group, o.started, o.reported)
            for o in self._open.values()
        ]

    def restore(self, outages: Iterable[OpenOutage]) -> None:
        for o in outages:
            self._open[o.instance] = _Outage(o.instance, o.name, o.group, o.started, o.reported)

    def clear(self) -> None:
        self._open.clear()

    def step(self, now: float, watched: Sequence[Watched]) -> list[OutageNotice]:
        present = {w.instance: w for w in watched if w.condition is not Condition.ABSENT}
        for device in present.values():
            self._observe(now, device)
        for instance in [i for i in self._open if i not in present]:
            self._absent(now, self._open[instance])
        notices: list[OutageNotice] = []
        for group in dict.fromkeys(o.group for o in self._open.values()):
            members = [o for o in self._open.values() if o.group == group]
            notices += self._due(now, members) + self._over(now, members)
        return notices

    def _observe(self, now: float, device: Watched) -> None:
        outage = self._open.get(device.instance)
        if outage is None:
            if device.condition is Condition.DOWN:
                self._open[device.instance] = _Outage(
                    device.instance, device.name, device.group, now, last_value=device.last_value
                )
            return
        outage.name, outage.group, outage.absent = device.name, device.group, None
        outage.down = device.condition is Condition.DOWN
        if outage.reported:
            self._observe_reported(now, outage, device.condition)
        elif device.condition in (Condition.UP, Condition.QUIET):
            del self._open[device.instance]

    @staticmethod
    def _observe_reported(now: float, outage: _Outage, condition: Condition) -> None:
        if condition is Condition.DOWN:
            outage.returned = None  # it did not last
        elif condition is Condition.UP and outage.returned is None:
            outage.returned = now

    def _absent(self, now: float, outage: _Outage) -> None:
        outage.down = False
        if outage.absent is None:
            outage.absent = now
        elif now - outage.absent >= GONE_SECONDS:
            del self._open[outage.instance]

    def _due(self, now: float, members: list[_Outage]) -> list[OutageNotice]:
        """The outages of a connection that lasted long enough, as one message. One that will
        be due shortly is waited for."""
        waiting = [o for o in members if not o.reported]
        ready = [o for o in waiting if o.down and o.started + self._after <= now]
        if not ready:
            return []
        until = min(o.started for o in ready) + self._after + JOIN_SECONDS
        if any(o.down and now < o.started + self._after <= until for o in waiting):
            return []
        for outage in ready:
            outage.reported = True
        return [_notice("down", ready)]

    def _over(self, now: float, members: list[_Outage]) -> list[OutageNotice]:
        """The end of reported outages of a connection, as one message once all are back, or
        a minute after the first."""
        reported = [o for o in members if o.reported]
        back = [o for o in reported if o.returned is not None]
        if not back:
            return []
        first = min(o.returned for o in back if o.returned is not None)
        if len(back) < len(reported) and now < first + JOIN_SECONDS:
            return []
        for outage in back:
            del self._open[outage.instance]
        return [_notice("up", back)]
