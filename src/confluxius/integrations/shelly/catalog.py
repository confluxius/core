"""Shelly catalog: turns a device's own description and status into an in-memory profile.

Pure functions, no I/O. Generation 1 answers `/status`, generation 2 `/rpc/Shelly.GetStatus`;
every point is addressed by a dot path into that answer (`relays.0.ison`, `switch:0.apower`).
A point exists only for a value the device reports (present and not null).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Any

from confluxius.plugin_api import (
    DeviceProfile,
    Discovery,
    EntityDescription,
    EntityType,
    OutputAction,
    OutputKind,
    ProfilePoint,
    ProfileVariant,
    ReadGroup,
    Verification,
    WritePoint,
)

_DEGREE_C = "\N{DEGREE SIGN}C"
_SIGMA = "\N{GREEK CAPITAL LETTER SIGMA}"
# generation 1 models whose lights are written through `/light/N` (Dimmer, Bulb, Duo, Vintage);
# the RGBW2 uses `/white/N` and gets no light points
_GEN1_LIGHT_MODELS = ("SHDM", "SHBLB", "SHBDUO", "SHVIN")
_NUMBER = {"type": "f64"}
_BOOL = {"type": "bool"}
_TEXT = {"type": "string"}
# (min, max, confirm seconds, tolerance, min interval) of the written points
_STATE = (0, 1, 10, 0, 2)
_LEVEL = (1, 100, 10, 2, 2)  # 1..100: the documented range of a dimmer
_PULSE = (1, 1, 10, 0, 5)
_POSITION = (0, 100, 120, 2, 10)  # it needs time to arrive
_UP_DOWN = (1, 1, 10, 0, 10)
_STOP = (1, 1, 10, 0, 0)

# components of generation 2 that need no entity (matched by the type before the colon)
_GEN2_IGNORED = frozenset(
    {"ble", "cloud", "mqtt", "sys", "wifi", "ws", "eth", "ui", "script", "devicepower"}
)
# (status field path, point suffix, art suffix, measurement) of a component that measures
_METER_FIELDS = (
    (("apower",), "power", "power", "power"),
    (("voltage",), "voltage", "voltage", "voltage"),
    (("current",), "current", "current", "current"),
    (("aenergy", "total"), "energy", "energy", "energy"),
    (("ret_aenergy", "total"), "returned_energy", "returned_energy", "energy"),  # fed back
)
_PHASES = (("a", "L1"), ("b", "L2"), ("c", "L3"), ("total", _SIGMA))
# em:N: (field template, measurement); `{p}` is the phase prefix
_EM_FIELDS = (
    ("{p}_act_power", "power"),
    ("{p}_voltage", "voltage"),
    ("{p}_current", "current"),
)


@dataclass(frozen=True, slots=True)
class ShellyInfo:
    gen: int
    model: str
    mac: str
    firmware: str
    auth: bool
    name: str
    num_meters: int | None


@dataclass(frozen=True, slots=True)
class Built:
    profile: DeviceProfile
    discovery: Discovery
    unknown: tuple[str, ...]  # components of generation 2 that the catalog does not know


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse_info(shelly: Mapping[str, Any], settings_or_config: Mapping[str, Any]) -> ShellyInfo:
    """Identity of a device from its `/shelly` answer and its settings (gen 1) or config (gen 2)."""
    gen = _int(shelly.get("gen")) or 1
    if gen == 1:
        return ShellyInfo(
            gen=1,
            model=_text(shelly.get("type")),
            mac=_text(shelly.get("mac")),
            firmware=_text(shelly.get("fw")),
            auth=shelly.get("auth") is True,
            name=_text(settings_or_config.get("name")),
            num_meters=_int(shelly.get("num_meters")),
        )
    device = _mapping(_mapping(settings_or_config.get("sys")).get("device"))
    return ShellyInfo(
        gen=gen,
        model=_text(shelly.get("model")),
        mac=_text(shelly.get("mac")),
        firmware=_text(shelly.get("ver")),
        auth=shelly.get("auth_en") is True,
        name=_text(device.get("name")),
        num_meters=None,
    )


def device_key(mac: str) -> str:
    return re.sub(r"[^0-9A-Fa-f]", "", mac).upper()


class _Points:
    """Collects the points: entity, stages, address and write limit of each."""

    def __init__(self) -> None:
        self.profile_points: dict[str, ProfilePoint] = {}
        self.addresses: dict[str, Mapping[str, Any]] = {}
        self.writes: list[WritePoint] = []

    def add(
        self,
        point: str,
        path: str,
        art: str,
        decode: Mapping[str, Any],
        params: Mapping[str, str] | None = None,
        *,
        entity_type: EntityType = EntityType.SENSOR,
        measurement_class: str = "other",
        unit: str | None = None,
        behavior: str = "measurement",
        scale: Mapping[str, Any] | None = None,
        write: tuple[int, int, float, int, float] | None = None,  # min, max, confirm, tol, gap
        output: tuple[str, OutputKind, OutputAction] | None = None,
    ) -> None:
        stages: dict[str, Any] = {"decode": dict(decode)}
        if scale is not None:
            stages["scale"] = dict(scale)
        description = EntityDescription(
            point=point,
            name=f"shelly.point.{art}",
            entity_type=entity_type,
            measurement_class=measurement_class,
            unit=unit,
            value_behavior=behavior,
            name_params=params or {},
        )
        write_point = None
        if write is not None and output is not None:
            write_point = self._write_point(point, write, output)
        self.profile_points[point] = ProfilePoint(
            name=point, entity=description, stages=stages, write=write_point
        )
        self.addresses[point] = MappingProxyType({"path": path})

    def _write_point(
        self,
        point: str,
        write: tuple[int, int, float, int, float],
        output: tuple[str, OutputKind, OutputAction],
    ) -> WritePoint:
        write_point = WritePoint(
            point=point,
            minimum=Decimal(write[0]),
            maximum=Decimal(write[1]),
            step=Decimal(1),
            confirm_seconds=write[2],
            tolerance=Decimal(write[3]),
            min_interval_seconds=write[4],
            output=output[0],
            kind=output[1],
            action=output[2],
        )
        self.writes.append(write_point)
        return write_point

    def button(
        self,
        point: str,
        art: str,
        params: Mapping[str, str],
        write: tuple[int, int, float, int, float],
        output: tuple[str, OutputKind, OutputAction],
    ) -> None:
        """A button has no value: no address in the variant, no stages, no read."""
        description = EntityDescription(
            point=point,
            name=f"shelly.point.{art}",
            entity_type=EntityType.BUTTON,
            measurement_class="other",
            unit=None,
            value_behavior="measurement",
            name_params=params,
        )
        self.profile_points[point] = ProfilePoint(
            name=point,
            entity=description,
            stages={},
            write=self._write_point(point, write, output),
        )

    def power(
        self, point: str, path: str, art: str, params: Mapping[str, str] | None = None
    ) -> None:
        self.add(point, path, art, _NUMBER, params, measurement_class="power", unit="W")

    def voltage(
        self, point: str, path: str, art: str, params: Mapping[str, str] | None = None
    ) -> None:
        self.add(point, path, art, _NUMBER, params, measurement_class="voltage", unit="V")

    def current(
        self, point: str, path: str, art: str, params: Mapping[str, str] | None = None
    ) -> None:
        self.add(point, path, art, _NUMBER, params, measurement_class="current", unit="A")

    def energy(
        self,
        point: str,
        path: str,
        art: str,
        params: Mapping[str, str] | None = None,
        scale: Mapping[str, Any] | None = None,
    ) -> None:
        self.add(
            point,
            path,
            art,
            _NUMBER,
            params,
            measurement_class="energy",
            unit="Wh",
            behavior="total_increasing",
            scale=scale,
        )

    def temperature(
        self, point: str, path: str, art: str, params: Mapping[str, str] | None = None
    ) -> None:
        self.add(point, path, art, _NUMBER, params, measurement_class="temperature", unit=_DEGREE_C)

    def flag(
        self, point: str, path: str, art: str, params: Mapping[str, str] | None = None
    ) -> None:
        self.add(point, path, art, _BOOL, params)

    def text(
        self, point: str, path: str, art: str, params: Mapping[str, str] | None = None
    ) -> None:
        self.add(point, path, art, _TEXT, params)

    def position(
        self,
        point: str,
        path: str,
        art: str,
        params: Mapping[str, str] | None = None,
        *,
        output: str,
        calibrated: bool = True,
    ) -> None:
        """A position is read always; it is written only for a roller the device says is
        calibrated (an uncalibrated one cannot go to a position)."""
        self.add(
            point,
            path,
            art,
            _NUMBER,
            params,
            entity_type=EntityType.NUMBER,
            unit="%",
            write=_POSITION if calibrated else None,
            output=(output, OutputKind.ROLLER, OutputAction.POSITION),
        )

    def roller_buttons(
        self, output: str, art: str, params: Mapping[str, str] | None = None
    ) -> None:
        """Open, close and stop of a roller, calibrated or not."""
        params = params or {}
        for suffix, write, action in (
            ("open", _UP_DOWN, OutputAction.UP),
            ("close", _UP_DOWN, OutputAction.DOWN),
            ("stop", _STOP, OutputAction.STOP),
        ):
            self.button(
                f"{output}_{suffix}",
                f"{art}_{suffix}",
                params,
                write,
                (output, OutputKind.ROLLER, action),
            )

    def switch(
        self,
        point: str,
        path: str,
        art: str,
        params: Mapping[str, str] | None = None,
        *,
        kind: OutputKind = OutputKind.SWITCH,
    ) -> None:
        self.add(
            point,
            path,
            art,
            _BOOL,
            params,
            entity_type=EntityType.SWITCH,
            write=_STATE,
            output=(point, kind, OutputAction.STATE),
        )
        if kind is OutputKind.SWITCH:  # a light has no pulse
            self.button(
                f"{point}_pulse",
                f"{art}_pulse",
                params or {},
                _PULSE,
                (point, OutputKind.SWITCH, OutputAction.PULSE),
            )

    def brightness(
        self, point: str, path: str, art: str, params: Mapping[str, str] | None = None
    ) -> None:
        self.add(
            point,
            path,
            art,
            _NUMBER,
            params,
            entity_type=EntityType.NUMBER,
            unit="%",
            write=_LEVEL,
            output=(point.removesuffix("_brightness"), OutputKind.LIGHT, OutputAction.LEVEL),
        )

    def measure(
        self,
        measurement: str,
        point: str,
        path: str,
        art: str,
        params: Mapping[str, str] | None = None,
    ) -> None:
        {
            "power": self.power,
            "voltage": self.voltage,
            "current": self.current,
            "energy": self.energy,
        }[measurement](point, path, art, params)


def _value(node: object, *path: str) -> object:
    """The value at a path of keys, None if a key is missing."""
    for key in path:
        if not isinstance(node, Mapping):
            return None
        node = node.get(key)
    return node


def _present(node: object, *path: str) -> bool:
    """A point exists only for a value the device reports; null never decodes."""
    return _value(node, *path) is not None


def _items(status: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    """The channels of a gen 1 list; an entry that is no object counts as empty."""
    value = status.get(key)
    return [_mapping(item) for item in value] if isinstance(value, list) else []


def _channel(index: int) -> dict[str, str]:
    """Name parameters of a channel, counted from 1 for people."""
    return {"channel": str(index + 1)}


def _gen1_meters(info: ShellyInfo, status: Mapping[str, Any], points: _Points) -> None:
    if info.num_meters is None or info.num_meters <= 0:
        return
    for i, meter in enumerate(_items(status, "meters")[: info.num_meters]):
        if _present(meter, "power"):
            points.power(f"power_{i}", f"meters.{i}.power", "power", _channel(i))
        if _present(meter, "total"):  # watt-minutes
            points.energy(
                f"energy_{i}", f"meters.{i}.total", "energy", _channel(i), {"divisor": 60}
            )


# a meter of the EM and 3EM (`emeters`): (field, point suffix, art suffix, measurement);
# the energies are in Wh there, unlike the watt-minutes of `meters`
_GEN1_EMETER_FIELDS = (
    ("power", "power", "power", "power"),
    ("voltage", "voltage", "voltage", "voltage"),
    ("current", "current", "current", "current"),
    ("total", "energy", "energy", "energy"),
    ("total_returned", "returned_energy", "returned_energy", "energy"),
)


def _gen1_emeters(status: Mapping[str, Any], points: _Points) -> None:
    """The meters of the EM and 3EM; a meter has a channel, the 3EM one per phase."""
    for i, meter in enumerate(_items(status, "emeters")):
        for field, suffix, art, measurement in _GEN1_EMETER_FIELDS:
            if _present(meter, field):
                points.measure(
                    measurement,
                    f"emeter_{i}_{suffix}",
                    f"emeters.{i}.{field}",
                    f"emeter_{art}",
                    _channel(i),
                )


def _gen1_roller(i: int, roller: Mapping[str, Any], points: _Points) -> None:
    base = f"rollers.{i}"
    if _present(roller, "current_pos"):
        points.position(
            f"roller_{i}_position",
            f"{base}.current_pos",
            "roller_position",
            _channel(i),
            output=f"roller_{i}",
            calibrated=roller.get("positioning") is not False,
        )
    if _present(roller, "state"):
        points.text(f"roller_{i}_state", f"{base}.state", "roller_state", _channel(i))
        points.roller_buttons(f"roller_{i}", "roller", _channel(i))
    if _present(roller, "power"):
        points.power(f"roller_{i}_power", f"{base}.power", "roller_power", _channel(i))


def _gen1_lights(status: Mapping[str, Any], points: _Points) -> None:
    for i, light in enumerate(_items(status, "lights")):
        if _present(light, "ison"):
            points.switch(
                f"light_{i}", f"lights.{i}.ison", "light", _channel(i), kind=OutputKind.LIGHT
            )
        if _present(light, "brightness"):
            points.brightness(
                f"light_{i}_brightness",
                f"lights.{i}.brightness",
                "light_brightness",
                _channel(i),
            )


def _gen1(info: ShellyInfo, status: Mapping[str, Any], points: _Points) -> None:
    for i, relay in enumerate(_items(status, "relays")):
        if _present(relay, "ison"):
            points.switch(f"relay_{i}", f"relays.{i}.ison", "relay", _channel(i))
    _gen1_meters(info, status, points)
    _gen1_emeters(status, points)
    for i, roller in enumerate(_items(status, "rollers")):
        _gen1_roller(i, roller, points)
    if info.model.upper().startswith(_GEN1_LIGHT_MODELS):  # their endpoint is `/light/N`
        _gen1_lights(status, points)
    for i, item in enumerate(_items(status, "inputs")):
        if _present(item, "input"):
            points.flag(f"input_{i}", f"inputs.{i}.input", "input", _channel(i))
    if _present(status, "temperature"):
        points.temperature("temperature", "temperature", "temperature")
    if _present(status, "voltage"):
        points.voltage("voltage", "voltage", "voltage")
    if _present(status, "overtemperature"):
        points.flag("overtemperature", "overtemperature", "overtemperature")


def _gen2_measuring(key: str, kind: str, n: int, data: Mapping[str, Any], points: _Points) -> None:
    """Power, voltage, current and energy of a component that measures."""
    for path, suffix, art, measurement in _METER_FIELDS:
        if _present(data, *path):
            points.measure(
                measurement,
                f"{kind}_{n}_{suffix}",
                ".".join((key, *path)),
                f"{kind}_{art}",
                _channel(n),
            )


def _gen2_switch(key: str, kind: str, n: int, data: Mapping[str, Any], points: _Points) -> None:
    if _present(data, "output"):
        points.switch(f"switch_{n}", f"{key}.output", "switch", _channel(n))
    _gen2_measuring(key, kind, n, data, points)
    if _present(data, "temperature", "tC"):
        points.temperature(
            f"switch_{n}_temperature", f"{key}.temperature.tC", "switch_temperature", _channel(n)
        )


def _gen2_cover(key: str, kind: str, n: int, data: Mapping[str, Any], points: _Points) -> None:
    if _present(data, "current_pos"):
        points.position(
            f"cover_{n}_position",
            f"{key}.current_pos",
            "cover_position",
            _channel(n),
            output=f"cover_{n}",
            calibrated=data.get("pos_control") is not False,
        )
    if _present(data, "state"):
        points.text(f"cover_{n}_state", f"{key}.state", "cover_state", _channel(n))
        points.roller_buttons(f"cover_{n}", "cover", _channel(n))
    _gen2_measuring(key, kind, n, data, points)


def _gen2_light(key: str, kind: str, n: int, data: Mapping[str, Any], points: _Points) -> None:
    if _present(data, "output"):
        points.switch(f"light_{n}", f"{key}.output", "light", _channel(n), kind=OutputKind.LIGHT)
    if _present(data, "brightness"):
        points.brightness(
            f"light_{n}_brightness", f"{key}.brightness", "light_brightness", _channel(n)
        )


def _gen2_input(key: str, kind: str, n: int, data: Mapping[str, Any], points: _Points) -> None:
    if _present(data, "state"):
        points.flag(f"input_{n}", f"{key}.state", "input", _channel(n))


def _gen2_em(key: str, kind: str, n: int, data: Mapping[str, Any], points: _Points) -> None:
    """Three-phase meter `em:N`: power, voltage and current per phase and in total."""
    for prefix, label in _PHASES:
        params = {**_channel(n), "phase": label}
        for template, measurement in _EM_FIELDS:
            field = template.format(p=prefix)
            if _present(data, field):
                points.measure(
                    measurement,
                    f"em_{n}_{prefix}_{measurement}",
                    f"{key}.{field}",
                    f"em_{measurement}",
                    params,
                )


# emdata:N: (field of the total, field template of a phase, point and art suffix)
_EMDATA_FIELDS = (
    ("total_act", "{p}_total_act_energy", "energy"),
    ("total_act_ret", "{p}_total_act_ret_energy", "returned_energy"),  # fed back
)
# em1data:N: (field, point and art suffix)
_EM1DATA_FIELDS = (
    ("total_act_energy", "energy"),
    ("total_act_ret_energy", "returned_energy"),  # fed back
)


def _gen2_emdata(key: str, kind: str, n: int, data: Mapping[str, Any], points: _Points) -> None:
    """Energy totals (Wh) of `emdata:N`; they belong to the entities of `em:N`."""
    for prefix, label in _PHASES:
        for total, template, suffix in _EMDATA_FIELDS:
            field = total if prefix == "total" else template.format(p=prefix)
            if _present(data, field):
                points.energy(
                    f"em_{n}_{prefix}_{suffix}",
                    f"{key}.{field}",
                    f"em_{suffix}",
                    {**_channel(n), "phase": label},
                )


def _gen2_em1data(key: str, kind: str, n: int, data: Mapping[str, Any], points: _Points) -> None:
    """Energy totals (Wh) of `em1data:N`; they belong to the entities of `em1:N`."""
    for field, suffix in _EM1DATA_FIELDS:
        if _present(data, field):
            points.energy(f"em1_{n}_{suffix}", f"{key}.{field}", f"em1_{suffix}", _channel(n))


_GEN2_HANDLERS: Mapping[str, Callable[[str, str, int, Mapping[str, Any], _Points], None]] = {
    "switch": _gen2_switch,
    "cover": _gen2_cover,
    "light": _gen2_light,
    "input": _gen2_input,
    "pm1": _gen2_measuring,
    "em1": _gen2_measuring,
    "em": _gen2_em,
    "emdata": _gen2_emdata,
    "em1data": _gen2_em1data,
}


def _gen2(status: Mapping[str, Any], points: _Points) -> tuple[str, ...]:
    unknown: list[str] = []
    for key, component in status.items():
        kind, _, number = key.partition(":")
        if kind in _GEN2_IGNORED:
            continue
        handler = _GEN2_HANDLERS.get(kind)
        if handler is None or not number.isdigit():
            unknown.append(key)
            continue
        handler(key, kind, int(number), _mapping(component), points)
    return tuple(unknown)


_SUM_POWER = "sum:power"  # same literal as `confluxius.core.display.SUM_POWER`
_MAX_DEFAULT = 5  # same value as `confluxius.core.display.MAX_DEFAULT`
_CHANNEL_POINT = re.compile(r"(?:(relay|switch|light)_(\d+)|(roller|cover)_(\d+)_state)")
POSITION_POINT = re.compile(r"(?:roller|cover)_\d+_position")
_KEEP_FIRST = 2  # rank of the states and positions: they are cut last


def default_display(
    points: Iterable[str], uncalibrated: frozenset[str] = frozenset()
) -> tuple[str, ...]:
    """The values a device row shows by default, by kind of channel: a socket or relay shows
    its state and its power, a roller or cover its position (only if the device reports one)
    and state, a light its state and brightness. Two or more measuring channels end the row
    with the sum of the power. Over the maximum, the cut takes first the single powers, then
    the brightnesses, then the states from the last channel on. `uncalibrated` are positions
    of rollers that cannot go to a position: they stay out (the state shows the movement)."""
    known = set(points)
    channels: list[tuple[tuple[int, str], list[tuple[str, int]]]] = []
    for point in known:
        found = _CHANNEL_POINT.fullmatch(point)
        if found is None:
            continue
        kind, n = found.group(1) or found.group(3), found.group(2) or found.group(4)
        channels.append(((int(n), kind), _channel_items(point, kind, n, known, uncalibrated)))
    channels.sort(key=lambda channel: channel[0])
    row = [item for _, items in channels for item in items]
    # only the power of sockets counts here: a light has none in the catalog
    if sum(1 for _, rank in row if rank == 0) >= 2:
        row.append((_SUM_POWER, _KEEP_FIRST + 1))
    while len(row) > _MAX_DEFAULT:
        weakest = min(rank for _, rank in row)
        last = max(i for i, (_, rank) in enumerate(row) if rank == weakest)
        del row[last]
    return tuple(token for token, _ in row)


def _channel_items(
    point: str, kind: str, n: str, known: set[str], uncalibrated: frozenset[str]
) -> list[tuple[str, int]]:
    """The values of one channel in the row, each with its rank in the cut."""
    if kind in ("roller", "cover"):
        items = [(f"{kind}_{n}_position", _KEEP_FIRST), (point, _KEEP_FIRST)]
        return [item for item in items if item[0] in known and item[0] not in uncalibrated]
    items = [(point, _KEEP_FIRST)]
    if kind == "light":
        extra, rank = f"light_{n}_brightness", 1
    else:
        extra, rank = (f"power_{n}" if kind == "relay" else f"switch_{n}_power"), 0
    if extra in known:
        items.append((extra, rank))
    return items


def build(info: ShellyInfo, status: Mapping[str, Any], interval: float) -> Built:
    """Profile and discovery of one device, from what its status shows."""
    points = _Points()
    unknown: tuple[str, ...] = ()
    if info.gen == 1:
        _gen1(info, status, points)
        request = "/status"
    else:
        unknown = _gen2(status, points)
        request = "/rpc/Shelly.GetStatus"
    names = tuple(points.addresses)  # a button is neither read nor addressed
    variant = ProfileVariant(
        name="http",
        transport="http",
        points=MappingProxyType(dict(points.addresses)),
        addressing="path",
        options=MappingProxyType({"request": request}),
    )
    profile = DeviceProfile(
        key="shelly_" + re.sub(r"\W+", "_", info.model).strip("_").lower(),
        manufacturer="Shelly",
        model=info.model,
        firmware_from=None,
        firmware_to=None,
        # built from what the device reports; the release of each device decides on writing
        verification=Verification.DEVICE_REPORTED,
        points=MappingProxyType(dict(points.profile_points)),
        variants={"http": variant},
        test_cases=(),
    )
    groups = (ReadGroup(name="status", points=names, interval_seconds=interval),) if names else ()
    discovery = Discovery(
        device_key=device_key(info.mac),
        name=info.name or f"Shelly {info.model}",
        manufacturer="Shelly",
        model=info.model,
        firmware=info.firmware,
        entities=tuple(p.entity for p in points.profile_points.values() if p.entity is not None),
        read_groups=groups,
        write_points=tuple(points.writes),
    )
    return Built(profile=profile, discovery=discovery, unknown=unknown)
