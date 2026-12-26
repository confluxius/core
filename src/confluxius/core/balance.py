"""The energy balance: which entities feed which quantity, and the energy per hour and period
from the hourly statistics, in kWh.

Pure functions: the caller reads the rows and the states. All entities with a role are summed
over the devices; within one device one entity per quantity counts (best rank, then counter
before power, then a directed before a signed role)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta, tzinfo
from decimal import Decimal
from itertools import pairwise
from math import inf
from typing import Literal

from confluxius.core.processing.specs import UNIT_FACTORS
from confluxius.core.registry import EntityRecord
from confluxius.core.state import State
from confluxius.core.statistics import PERIODS, StatRow
from confluxius.core.suncalendar import SunCalendar
from confluxius.plugin_api.vocabulary import NONE

HOUR = 3600
ZERO = Decimal(0)
FIRST_MISSING = 5  # how many missing hours a period names
ENERGY_STEP = Decimal("1e-9")  # kWh: the parts of the statistics leave rests of division
RATIO_STEP = Decimal("1e-6")

QUANTITIES = (
    "pv_production",
    "grid_import",
    "grid_export",
    "battery_charge",
    "battery_discharge",
    "house_consumption",
)
REQUIRED = ("pv_production", "grid_import", "grid_export")
BATTERY = ("battery_charge", "battery_discharge")

# role -> (quantity, field of a power row); a counter always uses `increase`
_FEEDS: Mapping[str, tuple[tuple[str, str], ...]] = {
    **{q: ((q, "energy_positive"),) for q in QUANTITIES},
    "grid_power": (("grid_import", "energy_positive"), ("grid_export", "energy_negative")),
    "battery_power": (
        ("battery_charge", "energy_positive"),
        ("battery_discharge", "energy_negative"),
    ),
}
_SIGNED = frozenset({"grid_power", "battery_power"})

Kind = Literal["counter", "power"]
Spans = Mapping[str, tuple[int, int]]  # the first and the last hour of an entity with a row


@dataclass(frozen=True, slots=True)
class Source:
    """One entity feeding one quantity; `field` is the column of its hourly row, `factor`
    turns that column into kWh."""

    entity_uid: str
    entity_id: str
    device_uid: str
    quantity: str
    role: str
    kind: Kind
    unit: str
    rank: int
    field: str
    factor: Decimal
    orphaned: bool = False  # removed: it counts up to its last row
    siblings: tuple[str, ...] = ()  # what else of the device feeds the quantity, or did


@dataclass(frozen=True, slots=True)
class AssignmentFinding:
    """`unit_unconvertible` (the entity does not count) or `possible_double_count`
    (production and another quantity come from one device; only a hint)."""

    code: str
    entity_uid: str
    device_uid: str
    detail: str = ""
    entity_id: str = ""


@dataclass(frozen=True, slots=True)
class Assignment:
    sources: dict[str, list[Source]]  # per quantity, every key of QUANTITIES
    missing: list[str]  # required quantities without any source
    findings: list[AssignmentFinding] = field(default_factory=list)
    # per quantity and device the best power entity, for the momentary balance
    power: dict[str, dict[str, Source]] = field(default_factory=dict)

    @property
    def uids(self) -> list[str]:
        """The entities whose rows the balance needs, each once."""
        return sorted({s.entity_uid for found in self.sources.values() for s in found})

    @property
    def siblings(self) -> list[str]:
        """The other entities whose first and last row the balance needs."""
        return sorted({uid for found in self.sources.values() for s in found for uid in s.siblings})


def _factor(unit: str, kind: Kind) -> Decimal | None:
    """kWh per unit of the row value: a counter in its unit, a power in unit times hours."""
    energy = unit + "h" if kind == "power" else unit
    if energy == "kWh":
        return Decimal(1)
    return UNIT_FACTORS.get((energy, "kWh"))


def assign(entities: Iterable[EntityRecord], *, history: bool = False) -> Assignment:
    """The sources per quantity from the entities with a role. With `history` also those of
    removed devices, for the time they measured; a removed entity of a device that still has
    another one for the quantity only tells how long the device has been there."""
    findings: list[AssignmentFinding] = []
    candidates: dict[tuple[str, str], list[Source]] = {}
    for record in entities:
        if record.orphaned and not history:
            continue
        for source in _sources_of(record, findings):
            candidates.setdefault((record.device_uid, source.quantity), []).append(source)
    sources: dict[str, list[Source]] = {q: [] for q in QUANTITIES}
    power: dict[str, dict[str, Source]] = {q: {} for q in QUANTITIES}
    for (device, quantity), found in sorted(candidates.items()):
        best = min(
            found,
            key=lambda s: (
                s.orphaned,
                s.rank,
                s.kind != "counter",
                s.role in _SIGNED,
                s.entity_uid,
            ),
        )
        others = tuple(s.entity_uid for s in found if s is not best) if history else ()
        sources[quantity].append(replace(best, siblings=others))
        powers = [s for s in found if s.kind == "power" and not s.orphaned]
        if powers:
            power[quantity][device] = min(
                powers, key=lambda s: (s.rank, s.role in _SIGNED, s.entity_uid)
            )
    findings.extend(_double_counts(sources))
    missing = [q for q in REQUIRED if not sources[q]]
    return Assignment(sources=sources, missing=missing, findings=findings, power=power)


def _sources_of(record: EntityRecord, findings: list[AssignmentFinding]) -> list[Source]:
    """What one entity feeds: a source per quantity of its role; none without a role, and
    none with a finding if its unit does not convert to kWh."""
    description = record.description
    role = description.role
    if role == NONE or role not in _FEEDS:
        return []
    kind: Kind = "counter" if description.measurement_class == "energy" else "power"
    unit = description.unit or ""
    factor = _factor(unit, kind)
    if factor is None:
        findings.append(
            AssignmentFinding(
                "unit_unconvertible", record.uid, record.device_uid, unit, record.entity_id
            )
        )
        return []
    return [
        Source(
            entity_uid=record.uid,
            entity_id=record.entity_id,
            device_uid=record.device_uid,
            quantity=quantity,
            role=role,
            kind=kind,
            unit=unit,
            rank=description.source_rank,
            field="increase" if kind == "counter" else column,
            factor=factor,
            orphaned=record.orphaned,
        )
        for quantity, column in _FEEDS[role]
    ]


def _double_counts(sources: Mapping[str, list[Source]]) -> list[AssignmentFinding]:
    """A hint for every device that feeds production and another quantity."""
    findings: list[AssignmentFinding] = []
    for device in sorted({s.device_uid for s in sources["pv_production"]}):
        others = [q for q in QUANTITIES[1:] if any(s.device_uid == device for s in sources[q])]
        if others:
            pv = next(s for s in sources["pv_production"] if s.device_uid == device)
            findings.append(
                AssignmentFinding(
                    "possible_double_count", pv.entity_uid, device, ",".join(others), pv.entity_id
                )
            )
    return findings


Status = Literal["complete", "partial", "not_computable", "not_assigned"]


@dataclass(frozen=True, slots=True)
class Quantity:
    """One quantity in one period.

    `missing_hours`: hours in which an assigned entity had no row; `first_missing` names the
    first of them (UTC). `catch_up_hours`: hours in which a counter carries the increase of a
    gap before it. `coverage`: share of hours with all rows; `valid_share`: valid time of the
    rows relative to the period (None for a calculated value)."""

    value_kwh: Decimal | None
    status: Status
    origin: Literal["measured", "calculated"] = "measured"
    missing_hours: int = 0
    first_missing: list[str] = field(default_factory=list)
    catch_up_hours: list[str] = field(default_factory=list)
    coverage: Decimal | None = None
    valid_share: Decimal | None = None
    reason: str | None = None  # location_missing, missing_roles


@dataclass(frozen=True, slots=True)
class Kpi:
    value: Decimal | None
    reason: str | None = None  # partial, not_computable, no_production, no_consumption


@dataclass(frozen=True, slots=True)
class BalancePeriod:
    start: str  # like the statistics: hour in UTC, else the local date, month or year
    hours: int
    values: dict[str, Quantity]
    kpis: dict[str, Kpi]
    complete: bool
    # per measured quantity the entity ids that count in the period, sorted
    entities: dict[str, list[str]] = field(default_factory=dict)


def _round(value: Decimal, step: Decimal) -> Decimal:
    try:
        return value.quantize(step)
    except ArithmeticError:  # more digits than the context holds: keep it as it is
        return value


def _utc_text(start: int) -> str:
    return datetime.fromtimestamp(start, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


_KEY_FORMAT = {"day": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}


TWILIGHT = timedelta(hours=1)  # an inverter may still sleep this long after sunrise


class _Night:
    """Whether a missing production hour is no gap: the sun stayed below the horizon, or the
    hour lies within TWILIGHT of sunrise or sunset, when inverters sleep and produce little."""

    def __init__(self, calendar: SunCalendar) -> None:
        self._calendar = calendar

    def __call__(self, hour: int) -> bool:
        start = datetime.fromtimestamp(hour, UTC)
        end = start + timedelta(seconds=HOUR)
        times = self._calendar.times(start.astimezone(self._calendar.zone).date())
        if times.polar is not None:
            return times.polar == "night"
        assert times.sunrise is not None and times.sunset is not None
        return start < times.sunrise + TWILIGHT or end > times.sunset - TWILIGHT


@dataclass(frozen=True, slots=True)
class _Life:
    """The hours in which a source is expected to have a row: from the first row of its device
    for the quantity on, and up to the last one if it was removed."""

    source: Source
    first: float
    last: float

    def meets(self, start: int, end: int) -> bool:
        return self.first <= end and start <= self.last


def _life(source: Source, spans: Spans | None) -> _Life:
    if spans is None:
        return _Life(source, -inf, inf)
    known = [spans[uid] for uid in (source.entity_uid, *source.siblings) if uid in spans]
    if not known:  # it never measured anything
        return _Life(source, inf, -inf)
    last = max(last for _, last in known) if source.orphaned else inf
    return _Life(source, min(first for first, _ in known), last)


@dataclass(slots=True)
class _Hours:
    """One quantity per hour: the energy in kWh (None: not computable), the hours in which a
    counter carries the increase of a gap, the valid milliseconds of the rows and the number of
    sources expected to have one (measured quantities only)."""

    lives: list[_Life] = field(default_factory=list)
    expected: dict[int, int] = field(default_factory=dict)
    values: dict[int, Decimal | None] = field(default_factory=dict)
    catch_up: set[int] = field(default_factory=set)
    valid_ms: dict[int, int] = field(default_factory=dict)


def _catch_up(starts: Sequence[int]) -> set[int]:
    """Hours whose row follows a gap: the row before is older than the hour before."""
    return {b for a, b in pairwise(starts) if b - a > HOUR}


def _measured(
    sources: Sequence[Source],
    rows: Mapping[str, Mapping[int, StatRow]],
    grid: Sequence[int],
    night: _Night | None,
    spans: Spans | None,
) -> _Hours:
    found = _Hours(lives=[_life(source, spans) for source in sources])
    for source in sources:
        if source.kind == "counter":
            found.catch_up |= _catch_up(sorted(rows.get(source.entity_uid, {})))
    quantity = sources[0].quantity
    for hour in grid:
        present = [life.source for life in found.lives if life.meets(hour, hour)]
        found.expected[hour] = len(present)
        if present:
            found.values[hour], found.valid_ms[hour] = _hour_total(present, rows, hour, night)
        else:
            found.values[hour], found.valid_ms[hour] = _without_source(quantity, hour, night), 0
    return found


def _without_source(quantity: str, hour: int, night: _Night | None) -> Decimal | None:
    """An hour before the first or after the last source of a quantity: there was no battery
    then, and at night nothing is produced; anything else is not known."""
    dark = quantity == "pv_production" and night is not None and night(hour)
    return ZERO if quantity in BATTERY or dark else None


def _hour_total(
    sources: Sequence[Source],
    rows: Mapping[str, Mapping[int, StatRow]],
    hour: int,
    night: _Night | None,
) -> tuple[Decimal | None, int]:
    """The kWh of the sources in one hour (None if one is missing) and their valid time; a
    missing production row in a night hour counts as 0."""
    total: Decimal | None = ZERO
    valid = 0
    for source in sources:
        item = rows.get(source.entity_uid, {}).get(hour)
        value = None if item is None else getattr(item, source.field)
        if item is not None:
            valid += item.valid_ms
        if value is None:
            dark = source.quantity == "pv_production" and night is not None and night(hour)
            if item is not None or not dark:
                total = None
        elif total is not None:
            total += value * source.factor
    return total, valid


def _calculated_house(per: Mapping[str, _Hours | None], grid: Sequence[int]) -> _Hours | None:
    """Production + import + discharge - export - charge; a battery without source is 0."""
    if any(per[q] is None for q in REQUIRED):
        return None
    found = _Hours()
    for hour in grid:
        parts: dict[str, Decimal] = {}
        for quantity in (*REQUIRED, *BATTERY):
            hours = per[quantity]
            value = ZERO if hours is None else hours.values[hour]
            if value is None:
                break
            parts[quantity] = value
        else:
            found.values[hour] = (
                parts["pv_production"]
                + parts["grid_import"]
                + parts["battery_discharge"]
                - parts["grid_export"]
                - parts["battery_charge"]
            )
            continue
        found.values[hour] = None
    for quantity in (*REQUIRED, *BATTERY):
        hours = per[quantity]
        if hours is not None:
            found.catch_up |= hours.catch_up
    return found


def _quantity(
    hours: _Hours | None,
    group: Sequence[int],
    *,
    origin: Literal["measured", "calculated"],
    reason: str | None,
) -> Quantity:
    if hours is None:
        status: Status = "not_assigned" if origin == "measured" else "not_computable"
        return Quantity(None, status, origin, reason=reason)
    missing = [h for h in group if hours.values[h] is None]
    present = [v for h in group if (v := hours.values[h]) is not None]
    total: Decimal | None = None
    status = "not_computable"
    if present:
        status = "partial" if missing else "complete"
        total = _round(sum(present, ZERO), ENERGY_STEP)
    valid_share = None
    if origin == "measured":
        possible = sum(hours.expected[h] for h in group) * HOUR * 1000
        valid_share = Decimal(sum(hours.valid_ms[h] for h in group)) / Decimal(possible)
    return Quantity(
        value_kwh=total,
        status=status,
        origin=origin,
        missing_hours=len(missing),
        first_missing=[_utc_text(h) for h in missing[:FIRST_MISSING]],
        catch_up_hours=[_utc_text(h) for h in sorted(hours.catch_up & set(group))],
        coverage=Decimal(len(group) - len(missing)) / Decimal(len(group)),
        valid_share=valid_share,
        reason=reason if missing else None,
    )


def _sums(
    group: Sequence[int], per: Mapping[str, _Hours | None], quantities: Sequence[str]
) -> tuple[dict[str, Decimal], bool] | None:
    """Sums of the quantities over the hours in which all of them are computable, and
    whether hours were left out; None if there is no such hour."""
    tables: dict[str, dict[int, Decimal | None]] = {}
    for quantity in quantities:
        hours = per[quantity]
        if hours is None:
            return None
        tables[quantity] = hours.values
    usable = [h for h in group if all(t[h] is not None for t in tables.values())]
    if not usable:
        return None
    sums = {q: sum((t[h] or ZERO for h in usable), ZERO) for q, t in tables.items()}
    return sums, len(usable) < len(group)


def _own_use(sums: Mapping[str, Decimal], note: str | None) -> dict[str, Kpi]:
    """Own use and its rate. A battery that feeds the grid can make the export larger than the
    production: nothing of the production is known to be used then, so own use is 0."""
    production = sums["pv_production"]
    own = max(production - sums["grid_export"], ZERO)
    rate = Kpi(None, "no_production")
    if production > 0:
        rate = Kpi(_round(own / production, RATIO_STEP), note)
    return {"self_consumption": Kpi(_round(own, ENERGY_STEP), note), "self_consumption_rate": rate}


def _autarky(sums: Mapping[str, Decimal], note: str | None) -> Kpi:
    """The share of the house consumption that did not come from the grid. A calculated
    consumption can fall below 0 (counters with coarse steps): there is no share of it. An
    import above the consumption (it also charges a battery) leaves 0."""
    house = sums["house_consumption"]
    if house <= 0:
        return Kpi(None, "no_consumption")
    return Kpi(_round(max(1 - sums["grid_import"] / house, ZERO), RATIO_STEP), note)


def _kpis(group: Sequence[int], per: Mapping[str, _Hours | None]) -> dict[str, Kpi]:
    """Own use, own use rate and autarky (F3), each over the hours its parts cover."""
    unknown = Kpi(None, "not_computable")
    result = {"self_consumption": unknown, "self_consumption_rate": unknown, "autarky": unknown}
    production = _sums(group, per, ("pv_production", "grid_export"))
    if production is not None:
        sums, partial = production
        result.update(_own_use(sums, "partial" if partial else None))
    consumption = _sums(group, per, ("grid_import", "house_consumption"))
    if consumption is not None:
        sums, partial = consumption
        result["autarky"] = _autarky(sums, "partial" if partial else None)
    return result


def _period_key(hour: int, offset: int, period: str) -> str:
    if period == "hour":
        return _utc_text(hour)
    return datetime.fromtimestamp(hour + offset, UTC).strftime(_KEY_FORMAT[period])


def _offset(hour: int, zone: tzinfo) -> int:
    delta = datetime.fromtimestamp(hour, UTC).astimezone(zone).utcoffset()
    return 0 if delta is None else int(delta.total_seconds())


def balance_periods(
    assignment: Assignment,
    rows: Mapping[str, Sequence[StatRow]],
    start_s: int,
    end_s: int,
    period: str,
    *,
    calendar: SunCalendar | None,
    zone: tzinfo,
    spans: Spans | None = None,
) -> list[BalancePeriod]:
    """The balance per period over the full hours in [start_s, end_s), oldest first.

    An hour belongs to the local period of the offset stored with its rows; an hour without
    rows uses `zone`. With a `calendar`, a missing production hour in which the sun stayed
    below the horizon counts as 0. Rows outside the range only serve to find gaps.

    With `spans`, a source counts only while it was there: the hours before its device measured
    the quantity for the first time, and those after the last row of a removed one, are no gaps.
    A quantity without any source in a period is `not_assigned` there."""
    if period not in PERIODS:
        raise ValueError(f"unknown period {period!r}")
    first = -(-start_s // HOUR) * HOUR
    grid = list(range(first, end_s - HOUR + 1, HOUR))
    by_hour = {uid: {r.period_start: r for r in found} for uid, found in rows.items()}
    night = _Night(calendar) if calendar is not None else None
    per: dict[str, _Hours | None] = {}
    for quantity in QUANTITIES:
        sources = assignment.sources.get(quantity, [])
        per[quantity] = _measured(sources, by_hour, grid, night, spans) if sources else None
    calculated = _calculated_house(per, grid)
    groups = _period_groups(rows, grid, period, zone)
    return [
        _balance_period(key, group, per, calculated, located=calendar is not None)
        for key, group in groups.items()
    ]


def _balance_period(
    key: str,
    group: Sequence[int],
    grid_per: Mapping[str, _Hours | None],
    calculated: _Hours | None,
    *,
    located: bool,
) -> BalancePeriod:
    """The balance of one period from the quantities that had a source in it."""
    per = {q: hours if _had_source(hours, group) else None for q, hours in grid_per.items()}
    entities = {q: _entity_ids(hours, group) for q, hours in per.items() if hours is not None}
    missing = [q for q in REQUIRED if per[q] is None]
    house_measured = per["house_consumption"] is not None
    if not house_measured and not missing:
        per["house_consumption"] = calculated
    values = {
        q: _period_quantity(q, per[q], group, missing, house_measured, located=located)
        for q in QUANTITIES
    }
    needed = [*REQUIRED, "house_consumption", *(q for q in BATTERY if per[q] is not None)]
    return BalancePeriod(
        start=key,
        hours=len(group),
        values=values,
        kpis=_kpis(group, per),
        complete=not missing and all(values[q].status == "complete" for q in needed),
        entities=entities,
    )


def _had_source(hours: _Hours | None, group: Sequence[int]) -> bool:
    return hours is not None and any(hours.expected[h] for h in group)


def _entity_ids(hours: _Hours, group: Sequence[int]) -> list[str]:
    return sorted(life.source.entity_id for life in hours.lives if life.meets(group[0], group[-1]))


def _period_groups(
    rows: Mapping[str, Sequence[StatRow]], grid: Sequence[int], period: str, zone: tzinfo
) -> dict[str, list[int]]:
    """The hours of the grid by period key, each in the local period of the offset stored
    with its rows; an hour without rows uses `zone`."""
    offsets: dict[int, int] = {}
    for found in rows.values():
        for item in found:
            offsets.setdefault(item.period_start, item.utc_offset_seconds)
    groups: dict[str, list[int]] = {}
    for hour in grid:
        offset = offsets.get(hour)
        if offset is None:
            offset = _offset(hour, zone)
        groups.setdefault(_period_key(hour, offset, period), []).append(hour)
    return groups


def _period_quantity(
    quantity: str,
    hours: _Hours | None,
    group: Sequence[int],
    missing: Sequence[str],
    house_measured: bool,
    *,
    located: bool,
) -> Quantity:
    """One quantity in one period; the house consumption may be calculated."""
    measured = quantity != "house_consumption" or house_measured
    reason = None
    if quantity == "pv_production" and not located:
        reason = "location_missing"
    if not measured and missing:
        reason = "missing_roles"
    return _quantity(
        hours,
        group,
        origin="measured" if measured else "calculated",
        reason=reason,
    )


NowStatus = Literal["valid", "not_computable", "not_available", "not_assigned"]


@dataclass(frozen=True, slots=True)
class NowQuantity:
    """One quantity now in W. `not_available`: a device of the quantity has only counters."""

    watts: Decimal | None
    status: NowStatus
    origin: Literal["measured", "calculated"] = "measured"


@dataclass(frozen=True, slots=True)
class NowBalance:
    values: dict[str, NowQuantity]
    complete: bool


def _now_measured(
    assignment: Assignment, quantity: str, states: Mapping[str, State]
) -> NowQuantity:
    devices = {s.device_uid for s in assignment.sources.get(quantity, [])}
    if not devices:
        return NowQuantity(None, "not_assigned")
    powers = assignment.power.get(quantity, {})
    if not devices <= set(powers):
        return NowQuantity(None, "not_available")
    total = ZERO
    for device in sorted(devices):
        source = powers[device]
        current = states.get(source.entity_uid)
        factor = Decimal(1) if source.unit == "W" else UNIT_FACTORS.get((source.unit, "W"))
        if (
            current is None
            or current.quality != "valid"
            or not isinstance(current.value, Decimal)
            or factor is None
        ):
            return NowQuantity(None, "not_computable")
        value = current.value * factor
        if source.field == "energy_negative":
            value = -value
        total += max(value, ZERO)
    return NowQuantity(total, "valid")


def balance_now(assignment: Assignment, states: Mapping[str, State]) -> NowBalance:
    """The momentary balance from the current states, in W."""
    values = {q: _now_measured(assignment, q, states) for q in QUANTITIES}
    if values["house_consumption"].status == "not_assigned":
        parts = [values[q] for q in (*REQUIRED, *BATTERY)]
        if any(p.status not in ("valid", "not_assigned") for p in parts) or assignment.missing:
            values["house_consumption"] = NowQuantity(None, "not_computable", "calculated")
        else:
            w = {q: values[q].watts or ZERO for q in (*REQUIRED, *BATTERY)}
            house = (
                w["pv_production"]
                + w["grid_import"]
                + w["battery_discharge"]
                - w["grid_export"]
                - w["battery_charge"]
            )
            values["house_consumption"] = NowQuantity(house, "valid", "calculated")
    complete = all(v.status in ("valid", "not_assigned") for v in values.values()) and not (
        assignment.missing
    )
    return NowBalance(values=values, complete=complete)
