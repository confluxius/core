"""The power over one day: means of 15 minutes from the stored values, per quantity in W."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from decimal import Decimal
from itertools import pairwise

from confluxius.core.balance import BATTERY, QUANTITIES, REQUIRED, Assignment, Source
from confluxius.core.processing.specs import UNIT_FACTORS

SLOT_MS = 900_000
HOLD_MS = 300_000  # a stored value stands for at most this long: no line over a standstill
HOUR_MS = 3_600_000
ZERO = Decimal(0)

# time in ms and value (None: not valid), by time; floats: a curve needs no exact sums
Points = Sequence[tuple[int, float | None]]
Slots = list[Decimal | None]
Night = Callable[[int], bool]  # whether the hour that starts at this time (s) is dark


def slot_means(points: Points, start_ms: int, end_ms: int, *, hold_ms: int = HOLD_MS) -> Slots:
    """The mean per slot of [start_ms, end_ms), weighted by time; None with valid values for
    less than half of the slot. Points before the window count as far as they reach into it.
    A negative value (the other direction, an inverter's own use) counts as 0."""
    count = -(-(end_ms - start_ms) // SLOT_MS)
    sums = [0.0] * count
    covered = [0] * count
    for (time, value), (following, _) in pairwise([*points, (end_ms, None)]):
        if value is None:
            continue
        begin, stop = max(time, start_ms), min(following, time + hold_ms, end_ms)
        while begin < stop:
            slot = (begin - start_ms) // SLOT_MS
            until = min(stop, start_ms + (slot + 1) * SLOT_MS)
            if value > 0:
                sums[slot] += value * (until - begin)
            covered[slot] += until - begin
            begin = until
    return [
        Decimal(round(total / ms)) if 2 * ms >= SLOT_MS else None
        for total, ms in zip(sums, covered, strict=True)
    ]


def power_curve(
    assignment: Assignment,
    points: Mapping[str, Points],
    start_ms: int,
    end_ms: int,
    *,
    night: Night | None,
    leave_out: Collection[str] = (),
    since: Mapping[str, int] | None = None,
) -> dict[str, Slots]:
    """The curve of every quantity whose devices all report a power, and the consumption that
    follows from them. `leave_out`: quantities whose curve would lack a device; `since`: when
    (ms) an entity was there for the first time, if that lies in the window. A quantity
    without a single stored power has no curve: a night alone would only show zeros."""
    found: dict[str, Slots] = {}
    for quantity in QUANTITIES:
        sources = _powers(assignment, quantity)
        if sources and quantity not in leave_out:
            dark = night if quantity == "pv_production" else None
            if not any(v is not None for s in sources for _, v in points.get(s.entity_uid, ())):
                continue
            firsts = [(since or {}).get(s.entity_uid, start_ms) for s in sources]
            parts = [
                _from(first, _slots(s, points, start_ms, end_ms, dark), start_ms)
                for first, s in zip(firsts, sources, strict=True)
            ]
            slots = [_sum(values) for values in zip(*parts, strict=True)]
            nobody = (min(firsts) - start_ms) // SLOT_MS
            found[quantity] = [None if i < nobody else v for i, v in enumerate(slots)]
    house = _consumption(assignment, found, leave_out)
    if house is not None:
        found["house_consumption"] = house
    return found


def _powers(assignment: Assignment, quantity: str) -> list[Source]:
    """The power of each device of the quantity; none if one has only a counter."""
    devices = {s.device_uid for s in assignment.sources.get(quantity, [])}
    powers = assignment.power.get(quantity, {})
    if not devices <= set(powers):
        return []
    return [powers[device] for device in sorted(devices)]


def _slots(
    source: Source, points: Mapping[str, Points], start_ms: int, end_ms: int, night: Night | None
) -> Slots:
    factor = Decimal(1) if source.unit == "W" else UNIT_FACTORS.get((source.unit, "W"))
    own = points.get(source.entity_uid, ()) if factor is not None else ()
    sign = -1 if source.field == "energy_negative" else 1
    scale = float(sign * (factor or ZERO))
    split = own if scale == 1 else [(t, None if v is None else v * scale) for t, v in own]
    slots = slot_means(split, start_ms, end_ms)
    if night is None:
        return slots
    return [
        ZERO if value is None and night(_hour(start_ms + i * SLOT_MS)) else value
        for i, value in enumerate(slots)
    ]


def _from(first_ms: int, slots: Slots, start_ms: int) -> Slots:
    """Before a device was there it adds nothing."""
    before = (first_ms - start_ms) // SLOT_MS
    return [ZERO if i < before else value for i, value in enumerate(slots)]


def _hour(ms: int) -> int:
    return ms // HOUR_MS * 3600


def _sum(values: Sequence[Decimal | None]) -> Decimal | None:
    total = ZERO
    for value in values:
        if value is None:
            return None
        total += value
    return total


def _consumption(
    assignment: Assignment, found: Mapping[str, Slots], leave_out: Collection[str]
) -> Slots | None:
    """Production + import + discharge - export - charge, if it is not measured itself."""
    if assignment.sources.get("house_consumption") or "house_consumption" in leave_out:
        return None
    needed = [*REQUIRED, *(q for q in BATTERY if assignment.sources.get(q) or q in leave_out)]
    if any(q not in found for q in needed):
        return None
    signed = [_signed(found[q], q in ("grid_export", "battery_charge")) for q in needed]
    return [_sum(values) for values in zip(*signed, strict=True)]


def _signed(slots: Slots, negative: bool) -> Slots:
    return [None if v is None else -v for v in slots] if negative else slots
