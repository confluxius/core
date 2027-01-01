"""The charge of a group of batteries.

A group is only ever as good as all of its members: one value that is missing, invalid or too
old, and there is no result. Part of a bank must never be compared with the whole."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

_FULL = Decimal(100)
_OVERFULL = Decimal("1.05")  # a new battery holds a little more than its nominal capacity


@dataclass(frozen=True, slots=True)
class Battery:
    """Where the values of one battery come from (entity uids, empty: there is none)."""

    soc: str
    remaining: str
    capacity: str
    capacity_ah: Decimal | None  # typed in, for a battery that does not report it
    strand: int  # batteries in series share a number; 0: a strand of its own
    power: str = ""


@dataclass(frozen=True, slots=True)
class Reading:
    value: Decimal | None  # None: not valid
    measured_at: datetime | None


class Gap(StrEnum):
    MISSING = "missing"  # there is no such value (any more)
    INVALID = "invalid"
    OLD = "old"
    IMPLAUSIBLE = "implausible"


@dataclass(frozen=True, slots=True)
class Charge:
    remaining: Decimal
    capacity: Decimal
    measured_at: datetime  # of the oldest value used


@dataclass(frozen=True, slots=True)
class Flow:
    watts: Decimal  # positive: the batteries are charged
    measured_at: datetime  # of the oldest value used


Read = Callable[[str], Reading | None]


def checked(reading: Reading | None, now: datetime, max_age: timedelta) -> Gap | None:
    """What keeps a reading from being used, if anything does."""
    if reading is None:
        return Gap.MISSING
    at = reading.measured_at
    if at is not None and now - at > max_age:
        return Gap.OLD
    if reading.value is None:
        return Gap.INVALID
    return Gap.OLD if at is None else None


def charge_of(battery: Battery, read: Read, now: datetime, max_age: timedelta) -> Charge | Gap:
    found: dict[str, tuple[Decimal, datetime]] = {}
    for uid in (battery.soc, battery.remaining, battery.capacity):
        if not uid:
            continue
        reading = read(uid)
        gap = checked(reading, now, max_age)
        if gap is not None:
            return gap
        assert reading is not None and reading.value is not None
        assert reading.measured_at is not None
        found[uid] = (reading.value, reading.measured_at)
    return _charge(battery, found)


def _charge(battery: Battery, found: dict[str, tuple[Decimal, datetime]]) -> Charge | Gap:
    soc = found[battery.soc][0]
    capacity = found[battery.capacity][0] if battery.capacity else battery.capacity_ah
    if capacity is None or capacity <= 0 or not 0 <= soc <= _FULL:
        return Gap.IMPLAUSIBLE
    remaining = found[battery.remaining][0] if battery.remaining else capacity * soc / _FULL
    if not 0 <= remaining <= capacity * _OVERFULL:
        return Gap.IMPLAUSIBLE
    return Charge(min(remaining, capacity), capacity, min(at for _, at in found.values()))


def strands(batteries: Sequence[Battery], charges: Sequence[Charge]) -> Charge:
    """The whole bank. Batteries in series carry the same current: the weakest ends both
    charging and discharging, so a strand counts as much as that one."""
    grouped: dict[int, list[Charge]] = {}
    for index, (battery, charge) in enumerate(zip(batteries, charges, strict=True)):
        grouped.setdefault(battery.strand or -1 - index, []).append(charge)
    return Charge(
        _sum(min(c.remaining for c in members) for members in grouped.values()),
        _sum(min(c.capacity for c in members) for members in grouped.values()),
        min(c.measured_at for c in charges),
    )


def power_of(
    batteries: Sequence[Battery], read: Read, now: datetime, max_age: timedelta
) -> Flow | None:
    """What flows into the whole bank, in series as well as in parallel; None unless every
    battery says it. `read` answers in W."""
    found: list[tuple[Decimal, datetime]] = []
    for battery in batteries:
        reading = read(battery.power) if battery.power else None
        if reading is None or checked(reading, now, max_age) is not None:
            return None
        assert reading.value is not None and reading.measured_at is not None
        found.append((reading.value, reading.measured_at))
    return Flow(_sum(watts for watts, _ in found), min(at for _, at in found)) if found else None


def _sum(values: Iterable[Decimal]) -> Decimal:
    return sum(values, Decimal(0))


def percent(bank: Charge) -> Decimal:
    return bank.remaining / bank.capacity * _FULL
