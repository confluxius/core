"""The notifications that wait to be delivered, and what has to survive a restart.

All times in here are monotonic, and one from before this start is kept with its UTC. A Raspberry Pi has no clock of its own: after a power cut it may
run for hours with a wrong date until the time service answers. UTC is therefore only made
when a message is written and when the state is saved."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol

from confluxius.config.notifications import Target
from confluxius.core.clock import Clock
from confluxius.core.levels import LevelNotice, Told
from confluxius.core.outages import OpenOutage, OutageNotice
from confluxius.notify_ntfy import SendError
from confluxius.notify_text import Kind, Message

log = logging.getLogger(__name__)

MAX_WAITING = 50
RETRY_INITIAL = 60.0
RETRY_MAX = 3600.0
EXPIRE_SECONDS = 86400.0  # of running time: the clock of the day may be wrong at a start
SAVE_WAITED = 3600.0
CLOCK_SHIFT = 60.0  # a clock that moved by more than this makes the saved times wrong
FORMAT = 1
_EMPTY = ((), (), ())  # the state without outages, messages and levels
_TOLD = {
    "down": "outage",
    "up": "return",
    "missed": "outage and return",
    "level": "level",
}  # for the log

_NOT_A_MESSAGE = "not a message"  # what the file holds instead of one


class Sender(Protocol):
    async def send(self, target: Target, message: Message) -> None: ...


@dataclass(frozen=True, slots=True)
class DeliveryStatus:
    waiting: int
    dropped: int
    last_delivered: datetime | None
    problem: str | None


Notice = OutageNotice | LevelNotice


@dataclass(eq=False, slots=True)
class _Waiting:
    kind: Kind
    notice: Notice
    created: float
    in_flight: bool = field(default=False)


def _ids(notice: Notice) -> tuple[str, ...]:
    return (notice.instance,) if isinstance(notice, LevelNotice) else notice.instances


def _part(notice: OutageNotice, wanted: Callable[[str], bool]) -> OutageNotice | None:
    """The notice for only those of its devices; None if there are none."""
    pairs = [p for p in zip(notice.instances, notice.names, strict=True) if wanted(p[0])]
    if not pairs:
        return None
    if len(pairs) == len(notice.instances):
        return notice
    return replace(notice, instances=tuple(p[0] for p in pairs), names=tuple(p[1] for p in pairs))


class Delivery:
    def __init__(
        self,
        clock: Clock,
        sender: Sender,
        path: Path,
        *,
        target: Callable[[], Target],
        compose: Callable[[Kind, Notice], Message],
    ) -> None:
        self._clock = clock
        self._sender = sender
        self._path = path
        self._target = target
        self._compose = compose
        self._queue: list[_Waiting] = []
        self._dropped = 0
        self._delivered: float | None = None
        self._problem: str | None = None
        self._delay = RETRY_INITIAL
        self._next = clock.monotonic()  # no request before this time
        self._targets = 0  # counts the changes of the target
        self._wake = asyncio.Event()
        self._saved: object = _EMPTY  # what the file holds; nothing without a file
        self._saved_shift = self._shift()
        self._write_failing = False
        # moments from before this start, with the UTC the file had for them: the clock of now
        # may be wrong and be set later
        self._before: dict[float, datetime] = {}
        self.told_levels: dict[str, Told] = {}  # of the battery groups, as `load` found them

    # --- the queue ---

    def add(self, notice: OutageNotice) -> None:
        """Queue a notice. The end of an outage nobody was told about yet becomes one message
        with it."""
        rest: OutageNotice | None = notice
        if notice.kind == "up":
            rest = self._join_untold(notice)
        if rest is not None:
            self._append(rest.kind, rest)
        self._wake.set()

    def _join_untold(self, notice: OutageNotice) -> OutageNotice | None:
        """Take the returned devices out of the outages that still wait; the notice for the
        devices whose outage was told."""
        rest: OutageNotice | None = notice
        for item in [w for w in self._queue if w.kind == "down" and not w.in_flight]:
            if rest is None or not isinstance(item.notice, OutageNotice):
                break
            untold, back = set(item.notice.instances), set(rest.instances)
            missed = _part(item.notice, back.__contains__)
            if missed is None:
                continue
            left = _part(item.notice, lambda i, back=back: i not in back)
            if left is None:
                self._queue.remove(item)
            else:
                item.notice = left
            self._append("missed", replace(missed, ended=notice.ended, last_value=None))
            rest = _part(rest, lambda i, untold=untold: i not in untold)
        return rest

    def add_level(self, notice: LevelNotice) -> None:
        """Queue the new level of a battery group in place of one nobody was told about yet."""
        untold = self.drop_levels(notice.instance)
        before = untold[0].before if untold else notice.before
        if notice.level != before:
            self._append("level", replace(notice, before=before))
        self._wake.set()

    def drop_levels(self, instance: str) -> list[LevelNotice]:
        """Take back what still waits about a battery group, the oldest first."""
        found = []
        for item in [w for w in self._queue if not w.in_flight]:
            if isinstance(item.notice, LevelNotice) and item.notice.instance == instance:
                self._queue.remove(item)
                found.append(item.notice)
        return found

    def _append(self, kind: Kind, notice: Notice) -> None:
        self._queue.append(_Waiting(kind, notice, self._clock.monotonic()))
        while len(self._queue) > MAX_WAITING:
            self._drop(self._queue[0])

    def _drop(self, item: _Waiting) -> None:
        self._queue.remove(item)
        self._dropped += 1
        log.warning("a notification could not be delivered and is dropped")

    def clear(self) -> None:
        self._queue.clear()
        self.target_changed()

    def target_changed(self) -> None:
        """Another server, topic or token: what went wrong before says nothing about it."""
        self._targets += 1
        self._problem = None
        self._delay = RETRY_INITIAL
        self._next = self._clock.monotonic()
        self._wake.set()

    def status(self) -> DeliveryStatus:
        told = None if self._delivered is None else self.moment(self._delivered)
        return DeliveryStatus(len(self._queue), self._dropped, told, self._problem)

    # --- delivery ---

    async def run(self) -> None:
        while True:
            self._wake.clear()
            now = self._clock.monotonic()
            for item in [w for w in self._queue if now - w.created >= EXPIRE_SECONDS]:
                self._drop(item)
            if not self._queue:
                await self._wake.wait()
            elif now < self._next:
                expires = self._queue[0].created + EXPIRE_SECONDS
                await self._pause(min(self._next, expires) - now)
            else:
                await self._deliver(self._queue[0])

    async def _pause(self, seconds: float) -> None:
        """Wait that long, or until something changes."""
        waits = [
            asyncio.ensure_future(self._clock.sleep(seconds)),
            asyncio.ensure_future(self._wake.wait()),
        ]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()
            await asyncio.gather(*waits, return_exceptions=True)

    async def _deliver(self, item: _Waiting) -> None:
        targets = self._targets
        item.in_flight = True
        try:
            await self._sender.send(self._target(), self._compose(item.kind, item.notice))
        except SendError as error:
            if targets == self._targets:
                self._failed(error)
            return
        except Exception as error:  # noqa: BLE001 - the watch and the other messages go on
            log.error("sending a notification failed: %s", type(error).__name__)
            if targets == self._targets:
                self._failed(SendError("notifications_unreachable", True))
            return
        finally:
            item.in_flight = False
        if item in self._queue:
            self._queue.remove(item)
        # the ids only: a name may hold what the owner would not put in a log
        log.info("notification delivered: %s of %s", _TOLD[item.kind], ", ".join(_ids(item.notice)))
        self._delivered = self._clock.monotonic()
        if self._problem is not None:
            log.info("notifications are delivered again")
        self._problem = None
        self._delay = RETRY_INITIAL

    def _failed(self, error: SendError) -> None:
        if self._problem != error.code:
            log.warning("a notification cannot be delivered: %s", error.code)
        self._problem = error.code
        delay = self._delay if error.temporary else RETRY_MAX
        if error.retry_after is not None:
            delay = min(max(delay, error.retry_after), RETRY_MAX)
        self._next = self._clock.monotonic() + delay
        self._delay = min(self._delay * 2, RETRY_MAX)

    # --- the state file ---

    def moment(self, moment: float) -> datetime:
        """The UTC of a monotonic time."""
        before = self._before.get(moment)
        if before is not None:
            return before
        return self._clock.utc_now() - timedelta(seconds=self._clock.monotonic() - moment)

    def _shift(self) -> float:
        return self._clock.utc_now().timestamp() - self._clock.monotonic()

    def _iso(self, moment: float | None) -> str | None:
        return None if moment is None else self.moment(moment).isoformat()

    def _monotonic(self, text: str) -> float:
        """A monotonic time that stands for a saved moment, never one after now."""
        utc = datetime.fromisoformat(text).astimezone(UTC)
        age = (self._clock.utc_now() - utc).total_seconds()
        found = self._clock.monotonic() - max(0.0, age)
        while self._before.setdefault(found, utc) != utc:  # several lie in the future
            found = math.nextafter(found, -math.inf)
        return found

    def load(self) -> list[OpenOutage]:
        """Take over the messages that waited when the platform ended; the reported outages of
        then. A file that cannot be used counts as empty."""
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if data["version"] != FORMAT:
                raise ValueError("unknown format")
            queue = [self._read_waiting(raw) for raw in data["queue"]]
            outages = [
                OpenOutage(
                    str(raw["instance"]),
                    str(raw["name"]),
                    str(raw["group"]),
                    self._monotonic(raw["started"]),
                    True,
                )
                for raw in data["outages"]
            ]
            levels = {
                str(raw["instance"]): Told(str(raw["setup"]), str(raw["level"]))
                for raw in data.get("levels", ())  # not in a file from before 0.11
            }
        except FileNotFoundError:
            return []
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            log.warning("cannot read the state of the notifications: %s", type(error).__name__)
            self._saved = None  # what is there is to be replaced
            return []
        self._queue = queue[-MAX_WAITING:]
        self.told_levels = levels
        self._saved = self._content(outages, levels)
        self._wake.set()
        return outages

    def _read_waiting(self, raw: Mapping[str, Any]) -> _Waiting:
        kind = raw["kind"]
        waited = max(0.0, float(raw["waited"]))
        created = self._clock.monotonic() - waited
        if kind == "level":
            return _Waiting(kind, self._read_level(raw["notice"]), created)
        instances, names = tuple(map(str, raw["instances"])), tuple(map(str, raw["names"]))
        if kind not in ("down", "up", "missed") or not names or len(instances) != len(names):
            raise ValueError(_NOT_A_MESSAGE)
        ended = None if raw["ended"] is None else self._monotonic(raw["ended"])
        if (ended is None) is not (kind == "down"):
            raise ValueError(_NOT_A_MESSAGE)
        value = None if raw["last_value"] is None else str(raw["last_value"])
        notice = OutageNotice(
            "down" if kind == "down" else "up",
            instances,
            names,
            self._monotonic(raw["started"]),
            ended,
            value,
        )
        return _Waiting(kind, notice, created)

    def _read_level(self, raw: Mapping[str, Any]) -> LevelNotice:
        notice = LevelNotice(**{**raw, "at": self._monotonic(raw["at"])})
        if notice.level not in ("ok", "hint", "warning"):
            raise ValueError(_NOT_A_MESSAGE)
        return notice

    def _content(self, reported: Sequence[OpenOutage], levels: Mapping[str, Told]) -> tuple:
        return (
            tuple(reported),
            # the hours it waited: without them, restarts would start the 24 hours again
            tuple(
                (w.kind, w.notice, (self._clock.monotonic() - w.created) // SAVE_WAITED)
                for w in self._queue
            ),
            tuple(sorted((instance, t.setup, t.level) for instance, t in levels.items())),
        )

    async def save(
        self, reported: Sequence[OpenOutage], levels: Mapping[str, Told] = MappingProxyType({})
    ) -> None:
        """Write the state if it is another one than the file holds."""
        content = self._content(reported, levels)
        shift = self._shift()
        moved = content != _EMPTY and abs(shift - self._saved_shift) > CLOCK_SHIFT
        if content == self._saved and not moved:
            return
        text = json.dumps(
            {
                "version": FORMAT,
                "outages": [
                    {
                        "instance": o.instance,
                        "name": o.name,
                        "group": o.group,
                        "started": self._iso(o.started),
                    }
                    for o in reported
                ],
                "queue": [self._written(w) for w in self._queue],
                "levels": [
                    {"instance": instance, "setup": t.setup, "level": t.level}
                    for instance, t in levels.items()
                ],
            },
            ensure_ascii=False,
        )
        try:
            await asyncio.to_thread(self._write, text)
        except OSError as error:
            if not self._write_failing:
                log.warning("cannot save the notifications: %s", type(error).__name__)
            self._write_failing = True
            return
        self._write_failing = False
        self._saved, self._saved_shift = content, shift

    def _written(self, item: _Waiting) -> dict[str, object]:
        notice, waited = item.notice, self._clock.monotonic() - item.created
        if isinstance(notice, LevelNotice):
            told = {**asdict(notice), "at": self._iso(notice.at)}
            return {"kind": item.kind, "notice": told, "waited": waited}
        return {
            "kind": item.kind,
            "instances": notice.instances,
            "names": notice.names,
            "started": self._iso(notice.started),
            "ended": self._iso(notice.ended),
            "last_value": notice.last_value,
            "waited": waited,
        }

    def _write(self, text: str) -> None:
        temporary = self._path.with_suffix(".tmp")
        try:
            temporary.write_text(text, encoding="utf-8")
            os.replace(temporary, self._path)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise
