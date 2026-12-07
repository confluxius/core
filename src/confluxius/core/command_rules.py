"""Small books the command manager keeps in memory: which command identifiers are inside their
deduplication window, and when an output or a device may be written again. Times are
monotonic seconds; nothing here reads a clock."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from confluxius.core.commands import WriteTarget


@dataclass(frozen=True, slots=True)
class DedupFirst:
    command_id: int
    entity_id: str
    setpoint: Decimal
    anchored_at: float


class DedupBook:
    """Identifiers of accepted commands. An identifier stands for one setpoint of one entity.
    The window starts at the first accepted command and does not slide. An empty identifier
    is no identifier."""

    def __init__(self, window: float) -> None:
        self._window = window
        self._first: dict[str, DedupFirst] = {}

    def _open(self, key: str, now: float) -> DedupFirst | None:
        first = self._first.get(key) if key else None
        if first is None or now - first.anchored_at >= self._window:
            return None
        return first

    def check(
        self, key: str, entity_id: str, setpoint: Decimal, now: float
    ) -> tuple[Literal["new", "duplicate", "conflict"], int | None]:
        first = self._open(key, now)
        if first is None:
            return "new", None
        if first.entity_id == entity_id and first.setpoint == setpoint:
            return "duplicate", first.command_id
        return "conflict", first.command_id

    def held_by_another(self, key: str, entity_id: str, now: float) -> bool:
        """Whether the identifier stands for another entity right now."""
        first = self._open(key, now)
        return first is not None and first.entity_id != entity_id

    def anchor(
        self, key: str, command_id: int, entity_id: str, setpoint: Decimal, now: float
    ) -> None:
        if key:
            self._first[key] = DedupFirst(command_id, entity_id, setpoint, now)

    def forget(self, key: str) -> None:
        self._first.pop(key, None)

    def prune(self, now: float) -> int:
        expired = [k for k, f in self._first.items() if now - f.anchored_at >= self._window]
        for key in expired:
            del self._first[key]
        return len(expired)


class SpacingBook:
    """When an output (the interval of the command asking) and a device (one shared interval)
    may be written again. The book keeps only when each value was last sent; which values form
    the output, and which are stops, the target says at the time of the check, as the log read
    at a start does not know it. A stop starts neither interval. A command that waits in a
    queue holds a reservation, so a second one for the same output or device is refused
    instead of slipping through before the first is sent."""

    def __init__(self, device_interval: float) -> None:
        self._device_interval = device_interval
        # device -> point -> when it was last sent
        self._sent: dict[tuple[str, str], dict[str, float]] = {}
        self._reserved: dict[int, WriteTarget] = {}

    def mark_sent(self, target: WriteTarget, now: float) -> None:
        self.seed(target.point, now)

    def seed(self, point: tuple[str, str, str], sent_at: float) -> None:
        """A command from the log that was sent at `sent_at` (monotonic, may be negative)."""
        integration, device_key, name = point
        values = self._sent.setdefault((integration, device_key), {})
        values[name] = max(sent_at, values.get(name, sent_at))

    def reserve(self, target: WriteTarget, command_id: int) -> None:
        if not target.is_stop:
            self._reserved[command_id] = target

    def release(self, command_id: int) -> None:
        self._reserved.pop(command_id, None)

    def retry_after(
        self, target: WriteTarget, now: float, *, own: int | None = None, reserved: bool = True
    ) -> float:
        """Seconds until the target may be written; 0.0 if it may be written now. `own` is the
        command asking, whose own reservation does not count; `reserved=False` looks at what was
        sent only (the check right before sending)."""
        interval = target.write_point.min_interval_seconds
        output = target.output_points or (target.write_point.point,)
        wait = 0.0
        for name, sent in self._sent.get(target.device, {}).items():
            if name in output:
                wait = max(wait, sent + interval - now)
            if name not in target.stop_points:
                wait = max(wait, sent + self._device_interval - now)
        for command_id, other in self._reserved.items() if reserved else ():
            if command_id == own or other.device != target.device:
                continue
            wait = max(wait, self._device_interval)
            if other.write_point.point in output:
                wait = max(wait, interval)
        return wait
