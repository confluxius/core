"""Several batteries as one device, compared with a shunt.

The level of the deviation is all this plugin says about it; the platform sends the message."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Mapping, Sequence
from contextlib import suppress
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from confluxius.integrations.battery_group.rules import (
    Battery,
    Charge,
    Flow,
    Gap,
    Reading,
    charge_of,
    checked,
    percent,
    power_of,
    strands,
)
from confluxius.integrations.battery_group.stages import Level, Limits, Stages
from confluxius.plugin_api import (
    Discovery,
    EntityDescription,
    EntityType,
    Field,
    PluginContext,
    PluginError,
    Quality,
    ServiceIntegration,
    SourceWatch,
)

SOC, REMAINING, CAPACITY = "soc", "remaining", "capacity"
POWER = "power"
DEVIATION, LEVEL = "deviation", "level"
_PERCENT = Decimal("0.1")
_AMPERE_HOURS = Decimal("0.01")
_WATT = Decimal(1)
DEVICE_NAME = "Batteriegruppe"
SHORTEST, LONGEST = 1.0, 60.0  # seconds between two looks without a new value


def _field(name: str, kind: str, **more: Any) -> Field:
    key = f"settings.{name}"
    return Field(kind=kind, label_key=f"{key}.label", help_key=f"{key}.help", **more)


def _source(name: str, **more: Any) -> Field:
    return _field(f"batteries.{name}", "string", maximum=200, **more)


_BATTERY = Field(
    kind="object",
    required=True,
    fields={
        "soc": _source("soc", required=True),
        "remaining": _source("remaining", default=""),
        "capacity": _source("capacity", default=""),
        "power": _source("power", default=""),
        "capacity_ah": _field("batteries.capacity_ah", "number", minimum=0.1, maximum=100000),
        "strand": _field("batteries.strand", "integer", default=0, minimum=0, maximum=32),
    },
)


def _points(name: str, default: float) -> Field:
    return _field(name, "number", default=default, minimum=0.1, maximum=100)


def _entity(
    point: str, measurement_class: str, unit: str | None, sign_convention: str = "none"
) -> EntityDescription:
    return EntityDescription(
        point=point,
        name=f"battery_group.point.{point}",
        entity_type=EntityType.SENSOR if unit else EntityType.TEXT,
        measurement_class=measurement_class,
        unit=unit,
        sign_convention=sign_convention,
    )


def _decimal(number: Any) -> Decimal:
    return Decimal(str(number))


def _batteries(settings: Mapping[str, Any]) -> list[Battery]:
    return [
        Battery(
            soc=entry["soc"],
            remaining=entry["remaining"],
            capacity=entry["capacity"],
            capacity_ah=None if entry["capacity_ah"] is None else _decimal(entry["capacity_ah"]),
            strand=entry["strand"],
            power=entry["power"],
        )
        for entry in settings["batteries"]
    ]


def _limits(settings: Mapping[str, Any]) -> Limits:
    limits = Limits(
        hint=_decimal(settings["hint"]),
        warning=_decimal(settings["warning"]),
        clear=_decimal(settings["clear"]),
        hold_seconds=settings["hold_minutes"] * 60.0,
    )
    if not limits.clear < limits.hint < limits.warning:
        raise PluginError("invalid_settings", reason="limits")
    return limits


def _check(batteries: Sequence[Battery], reference: str) -> None:
    sources = [battery.soc for battery in batteries]
    if not sources or len(set(sources)) != len(sources) or reference in sources:
        raise PluginError("invalid_settings", reason="batteries")
    if any(not battery.capacity and battery.capacity_ah is None for battery in batteries):
        raise PluginError("invalid_settings", reason="capacity")


def _setup_mark(batteries: Sequence[Battery], reference: str) -> str:
    """Changes with what is compared. A level found for something else says nothing; the power
    is not compared."""
    parts = sorted(
        [b.soc, b.remaining, b.capacity, str(b.capacity_ah), b.strand] for b in batteries
    )
    return hashlib.sha256(json.dumps([parts, reference]).encode()).hexdigest()


class BatteryGroup(ServiceIntegration):
    settings_schema = Field(
        kind="object",
        fields={
            "batteries": _field("batteries", "list", item=_BATTERY, required=True, maximum=32),
            "reference": _field("reference", "string", default="", maximum=200),
            "max_age_minutes": _field(
                "max_age_minutes", "integer", default=5, minimum=2, maximum=1440
            ),
            "hint": _points("hint", 5),
            "warning": _points("warning", 10),
            "clear": _points("clear", 3),
            "hold_minutes": _field("hold_minutes", "integer", default=30, minimum=1, maximum=1440),
            "notify": _field("notify", "boolean", default=True),
        },
    )

    def __init__(self) -> None:
        self._published: dict[str, tuple[object, datetime | None]] = {}
        self._said: Mapping[str, object] = {}

    def describe(self) -> Mapping[str, object]:
        return self._said

    async def setup(self, context: PluginContext) -> None:
        settings = context.settings
        self._context = context
        self._batteries = _batteries(settings)
        self._reference: str = settings["reference"]
        limits = _limits(settings)
        _check(self._batteries, self._reference)
        self._max_age = timedelta(minutes=settings["max_age_minutes"])
        self._mark = _setup_mark(self._batteries, self._reference)
        self._since: str | None = None
        self._stages = Stages(limits, self._level_before())
        entities = [
            _entity(SOC, "battery_level", "%"),
            _entity(REMAINING, "other", "Ah"),
            _entity(CAPACITY, "other", "Ah"),
        ]
        compared = []
        if self._reference:
            compared = [_entity(DEVIATION, "other", "%"), _entity(LEVEL, "other", None)]
        power = _entity(POWER, "power", "W", "positive_charge")
        device = context.instance_id
        context.register_device(
            Discovery(device_key=device, name=DEVICE_NAME, entities=(*entities, power, *compared))
        )
        members = [u for b in self._batteries for u in (b.soc, b.remaining, b.capacity) if u]
        targets = {context.entity_uid(device, e.point): members for e in entities}
        for entity in compared:
            targets[context.entity_uid(device, entity.point)] = [*members, self._reference]
        powers = [b.power for b in self._batteries if b.power]
        if powers:
            targets[context.entity_uid(device, POWER)] = powers
        self._watch: SourceWatch = context.watch_sources(targets)

    def _level_before(self) -> Level:
        kept = self._context.remembered()
        if not self._reference or kept.get("setup") != self._mark:
            return Level.OK
        try:
            level = Level(kept.get("level"))
        except ValueError:
            return Level.OK
        since = kept.get("since")
        self._since = since if isinstance(since, str) else None
        return level

    async def run(self) -> None:
        """Looks at every change, and by itself when a value gets too old or a wait ends."""
        changed: asyncio.Task[None] | None = None
        try:
            while True:
                if changed is None:
                    changed = asyncio.ensure_future(self._watch.changed())
                pause = asyncio.ensure_future(self._context.sleep(self._until_next()))
                try:
                    await asyncio.wait({changed, pause}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    pause.cancel()
                if changed.done():
                    changed.result()
                    changed = None
                await self._look()
        except PluginError:  # the instance ends
            return
        finally:
            if changed is not None:
                changed.cancel()

    def _until_next(self) -> float:
        """Seconds until the state changes without a new value."""
        waits = [LONGEST]
        due = self._stages.due()
        if due is not None:
            waits.append(due - self._context.monotonic())
        now = self._context.utc_now()
        for uid in self._sources():
            reading = self._read(uid)
            if reading is not None and reading.measured_at is not None:
                left = (reading.measured_at + self._max_age - now).total_seconds()
                if left >= 0:  # what is too old already changes only with a new value
                    waits.append(left + 0.001)
        return max(SHORTEST, min(waits))

    def _sources(self) -> list[str]:
        used = [u for b in self._batteries for u in (b.soc, b.remaining, b.capacity, b.power) if u]
        return [*used, self._reference] if self._reference else used

    def _read(self, uid: str) -> Reading | None:
        found = self._watch.read(uid)
        return None if found is None else Reading(found.value, found.measured_at)

    def _read_power(self, uid: str) -> Reading | None:
        found = self._watch.read(uid)
        if found is None:
            return None
        watts = found.value
        if watts is not None and found.unit == "kW":
            watts *= 1000
        return Reading(watts, found.measured_at)

    async def _look(self) -> None:
        now = self._context.utc_now()
        gaps: dict[str, Gap] = {}
        bank = self._bank(now, gaps)
        reference = self._shunt(now, gaps) if self._reference else None
        soc = None if bank is None else percent(bank)
        deviation = None if soc is None or reference is None else reference - soc
        self._publish_bank(bank, soc)
        self._publish_power(power_of(self._batteries, self._read_power, now, self._max_age))
        changed = self._judge(now, deviation, bank) if self._reference else False
        self._said = {
            "setup": self._mark,
            "notify": self._context.settings["notify"],
            "level": self._stages.level.value,
            "level_since": self._since,
            "soc": _shown(soc),
            "reference": _shown(reference),
            "deviation": _shown(deviation),
            "gaps": [{"source": uid, "gap": gap.value} for uid, gap in gaps.items()],
        }
        if changed:
            await self._keep()

    def _bank(self, now: datetime, gaps: dict[str, Gap]) -> Charge | None:
        charges: list[Charge] = []
        for battery in self._batteries:
            found = charge_of(battery, self._read, now, self._max_age)
            if isinstance(found, Gap):
                gaps[battery.soc] = found
            else:
                charges.append(found)
        return None if gaps else strands(self._batteries, charges)

    def _shunt(self, now: datetime, gaps: dict[str, Gap]) -> Decimal | None:
        reading = self._read(self._reference)
        gap = checked(reading, now, self._max_age)
        value = None if reading is None else reading.value
        if gap is None and value is not None and not 0 <= value <= 100:
            gap = Gap.IMPLAUSIBLE
        if gap is not None:
            gaps[self._reference] = gap
            return None
        return value

    def _publish_bank(self, bank: Charge | None, soc: Decimal | None) -> None:
        if bank is None or soc is None:
            for point in (SOC, REMAINING, CAPACITY):
                self._publish(point, None, None)
            return
        self._publish(SOC, soc.quantize(_PERCENT), bank.measured_at)
        self._publish(REMAINING, bank.remaining.quantize(_AMPERE_HOURS), bank.measured_at)
        self._publish(CAPACITY, bank.capacity.quantize(_AMPERE_HOURS), bank.measured_at)

    def _publish_power(self, flow: Flow | None) -> None:
        if flow is None:
            self._publish(POWER, None, None)
        else:
            self._publish(POWER, flow.watts.quantize(_WATT), flow.measured_at)

    def _judge(self, now: datetime, deviation: Decimal | None, bank: Charge | None) -> bool:
        """Takes the deviation to the level; whether the level has to be kept anew."""
        before = self._stages.level
        level = self._stages.step(self._context.monotonic(), deviation)
        if deviation is None or bank is None:
            self._publish(DEVIATION, None, None)
        else:
            self._publish(DEVIATION, deviation.quantize(_PERCENT), bank.measured_at)
        if level is not before:
            self._since = now.isoformat()
            self._context.log.info("battery group: level %s", level.value)
        if self._published.get(LEVEL, (None, None))[0] != level.value:
            self._publish(LEVEL, level.value, now)
        kept_mark = self._context.remembered().get("setup")
        return level is not before or kept_mark not in (None, self._mark)

    async def _keep(self) -> None:
        kept = {"setup": self._mark, "level": self._stages.level.value, "since": self._since}
        with suppress(PluginError):  # closed meanwhile: the next start finds the one before
            await self._context.remember(kept)

    def _publish(self, point: str, value: Decimal | str | None, at: datetime | None) -> None:
        """Only what changed: every publication is a line in the history."""
        if self._published.get(point) == (value, at):
            return
        quality = Quality.UNAVAILABLE if value is None else Quality.VALID
        self._context.publish(
            self._context.instance_id, point, value, measured_at=at, quality=quality
        )
        self._published[point] = (value, at)


def _shown(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(_PERCENT))
