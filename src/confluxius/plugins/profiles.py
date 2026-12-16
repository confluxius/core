"""Load device profiles (YAML) into DeviceProfile objects, checking structure,
catalog conformance and cross references. Problems carry codes and schema-derived
parameters only, never text from the file."""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Any

from confluxius.config.loader import YamlProblem, load_yaml
from confluxius.config.validation import RESOURCE_SCHEMA
from confluxius.core.catalog import Catalog, CatalogError
from confluxius.core.processing import (
    STAGE_SCHEMAS,
    UNIT_FACTORS,
    WRITABLE_STAGES,
    FormulaError,
    parse_formula,
    references,
    representable,
    width,
)
from confluxius.core.processing.specs import BYTE_TYPES, TYPE_WIDTH
from confluxius.plugin_api.checks import from_hex_text
from confluxius.plugin_api.contracts import WritePoint
from confluxius.plugin_api.firmware import compare_firmware, firmware_numbers
from confluxius.plugin_api.profile import (
    ADDRESSING,
    STAGES,
    DeviceProfile,
    ProfileIdentify,
    ProfilePoint,
    ProfileTestCase,
    ProfileVariant,
    ProfileWrite,
    VariantSetup,
    Verification,
)
from confluxius.plugin_api.schema import Field, Issue, validate
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType

DECODE_TYPES = (
    "u8",
    "s8",
    "u16",
    "s16",
    "u32",
    "s32",
    "u64",
    "s64",
    "f32",
    "f64",
    "string",
    "bool",
)

_ENTITY_SCHEMA = Field(
    kind="object",
    fields={
        "name": Field(kind="string", required=True),
        "entity_type": Field(
            kind="choice", required=True, choices=tuple(t.value for t in EntityType)
        ),
        "measurement_class": Field(kind="string", required=True),
        "unit": Field(kind="string"),
        "value_behavior": Field(kind="string", default="measurement"),
        "sign_convention": Field(kind="string", default="none"),
        "role": Field(kind="string", default="none"),
        "source_rank": Field(kind="integer", default=1, minimum=1),
    },
)

_POINT_SCHEMA = Field(
    kind="object",
    fields={
        "helper": Field(kind="boolean", default=False),
        "entity": Field(kind="any"),  # checked with _ENTITY_SCHEMA only when present
        "stages": Field(kind="any", required=True),
        "write": Field(kind="any"),  # checked with _WRITE_SCHEMA only when present
        "firmware": Field(kind="any"),  # checked with _FIRMWARE_SCHEMA only when present
    },
)

_FIRMWARE_SCHEMA = Field(
    kind="object",
    fields={"from": Field(kind="string"), "to": Field(kind="string")},
)

MAX_PATTERN_LENGTH = 200

_IDENTIFY_SCHEMA = Field(
    kind="object",
    fields={
        "model": Field(
            kind="object",
            fields={"point": Field(kind="string"), "pattern": Field(kind="string")},
        ),
        "firmware": Field(
            kind="object",
            fields={"point": Field(kind="string"), "pattern": Field(kind="string")},
        ),
        "serial": Field(kind="object", fields={"point": Field(kind="string")}),
    },
)

_REGISTERS = 65536  # register addresses 0 to 65535
_GROUPS = Field(kind="list", item=Field(kind="list", item=Field(kind="string")))

_EXPECTED_GROUP = "a group of settings"
_ORDER_CHOICES = ("big", "little")
_REQUEST = Field(kind="string", pattern=r"/[!-~]{0,255}")
_COMMAND = Field(kind="string", required=True, pattern=r"[ -~]{1,64}")

# address data per addressing kind (decision D4)
_ADDRESS_SCHEMAS = {
    "register": Field(
        kind="object",
        fields={
            "table": Field(
                kind="choice", choices=("holding", "input", "coil", "discrete"), default="holding"
            ),
            "address": Field(kind="integer", required=True, minimum=0, maximum=65535),
            "length": Field(kind="integer", minimum=1, maximum=125),
        },
    ),
    "path": Field(
        kind="object",
        fields={"path": Field(kind="string", required=True), "request": _REQUEST},
    ),
    "field": Field(
        kind="object",
        fields={
            "command": _COMMAND,
            "field": Field(kind="integer", required=True, minimum=0),
            "char": Field(kind="integer", minimum=0),
        },
    ),
    "offset": Field(
        kind="object",
        fields={
            "command": _COMMAND,
            "offset": Field(kind="integer", required=True, minimum=0),
            "length": Field(kind="integer", minimum=1, maximum=1024),
        },
    ),
}

_WRITE_SCHEMA = Field(
    kind="object",
    fields={
        "minimum": Field(kind="number", required=True),
        "maximum": Field(kind="number", required=True),
        "step": Field(kind="number"),
        "values": Field(kind="list", item=Field(kind="number")),
        "confirm_seconds": Field(kind="number", default=30),
        "tolerance": Field(kind="number", default=0),
        # no default: the interval protects the device, so the profile must name it
        "min_interval_seconds": Field(kind="number"),
        "address": Field(kind="any"),  # checked with the register schema only when present
        "readback": Field(kind="string"),
        "persistent": Field(kind="boolean", default=False),
    },
)

_OPTIONS_SCHEMA = Field(
    kind="object",
    fields={
        "max_gap": Field(kind="integer", minimum=0, maximum=125),
        "separator": Field(kind="string", pattern=r"[\s\S]{1,4}"),
        "request": _REQUEST,
    },
)

_SETUP_KEYS = ("port", "baudrate", "bytesize", "parity", "stopbits")
_SETUP_SCHEMA = Field(
    kind="object",
    fields={
        "hints": Field(kind="list", item=Field(kind="string")),
        "quirks": Field(kind="list", item=Field(kind="string")),
        "min_pause_seconds": Field(kind="number", minimum=0, maximum=60),
        "defaults": Field(
            kind="object",
            fields={
                **{k: replace(RESOURCE_SCHEMA.fields[k], default=None) for k in _SETUP_KEYS},
                "address": Field(kind="any"),  # integer or text, checked by _check_device_address
            },
        ),
    },
)

_VARIANT_SCHEMA = Field(
    kind="object",
    fields={
        "transport": Field(kind="string", required=True),
        "addressing": Field(kind="string", required=True),
        "options": Field(kind="any"),
        "setup": Field(kind="any"),
        "points": Field(kind="any", required=True),
        "unsupported": Field(kind="list", item=Field(kind="string")),
        "read_together": _GROUPS,
        "no_read_together": _GROUPS,
    },
)

_TEST_CASE_SCHEMA = Field(
    kind="object",
    fields={
        "variant": Field(kind="string", required=True),
        "point": Field(kind="string", required=True),
        "raw": Field(kind="any", required=True),
        "expected": Field(kind="string", required=True),
    },
)

PROFILE_SCHEMA = Field(
    kind="object",
    fields={
        "manufacturer": Field(kind="string", required=True),
        "model": Field(kind="string", required=True),
        "firmware": _FIRMWARE_SCHEMA,
        "identify": Field(kind="any"),  # checked with _IDENTIFY_SCHEMA only when present
        "verification": Field(
            kind="choice",
            required=True,
            # `device_reported` is for profiles built in code, never for a file
            choices=tuple(v.value for v in Verification if v is not Verification.DEVICE_REPORTED),
        ),
        "defaults": Field(
            kind="object",
            fields={
                "byte_order": Field(kind="choice", choices=_ORDER_CHOICES),
                "word_order": Field(kind="choice", choices=_ORDER_CHOICES),
            },
        ),
        "points": Field(kind="any", required=True),
        "variants": Field(kind="any", required=True),
        "test_cases": Field(kind="list", item=_TEST_CASE_SCHEMA),
    },
)


@dataclass(frozen=True, slots=True)
class ProfileProblem:
    file: str
    path: tuple[str | int, ...]
    code: str
    params: Mapping[str, object] = field(default_factory=dict)
    line: int | None = None


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    return value


class _Collector:
    def __init__(self, file: str, lines: Mapping[tuple, int] | None = None) -> None:
        self.file = file
        self.lines: Mapping[tuple, int] = lines or {}
        self.problems: list[ProfileProblem] = []

    def add(self, path: tuple, code: str, params: Mapping[str, object] | None = None) -> None:
        # the line of the key, or of its nearest existing parent
        probe = path
        while probe and probe not in self.lines:
            probe = probe[:-1]
        self.problems.append(
            ProfileProblem(self.file, path, code, params or {}, self.lines.get(probe))
        )

    def issues(self, prefix: tuple, issues: list[Issue]) -> None:
        for issue in issues:
            self.add((*prefix, *issue.path), issue.code, issue.params)


def load_profile(
    path: Path, catalog: Catalog, *, allow_unverified: bool, device: bool = False
) -> tuple[DeviceProfile | None, list[ProfileProblem]]:
    try:
        return _load_profile(path, catalog, allow_unverified=allow_unverified, device=device)
    except RecursionError:  # a deeply nested file overflows the YAML parser or the checks
        return None, [ProfileProblem(path.name, (), "too_deeply_nested")]


def _load_profile(
    path: Path, catalog: Catalog, *, allow_unverified: bool, device: bool
) -> tuple[DeviceProfile | None, list[ProfileProblem]]:
    out = _Collector(path.name)
    try:
        loaded = load_yaml(path)
    except YamlProblem as problem:
        out.problems.append(ProfileProblem(out.file, (), problem.code, {}, problem.line))
        return None, out.problems

    out.lines = loaded.lines
    raw = loaded.data
    if device and isinstance(raw, Mapping):
        # the file of one device says where it was copied from (checked by its reader), and
        # the vendor's examples must not hold back a correction of the user
        raw = {k: v for k, v in raw.items() if k not in ("origin", "test_cases")}
    data, issues = validate(PROFILE_SCHEMA, raw)
    out.issues((), issues)
    if out.problems or not isinstance(data, dict):
        return None, out.problems

    points = _read_points(data["points"], catalog, out)
    variants = _read_variants(data["variants"], points, out)
    cases = _read_cases(data.get("test_cases") or [], out)
    if out.problems:
        return None, out.problems
    identify = _read_identify(data.get("identify"), points, out)
    _check_references(points, variants, out)
    defaults = {k: v for k, v in (data.get("defaults") or {}).items() if v is not None}
    _check_write_points(points, variants, defaults, out)
    _check_identify_addressed(identify, variants, out)
    cases = _check_cases(cases, points, variants, out)

    verification = Verification(data["verification"])
    if verification is Verification.UNVERIFIED and not allow_unverified:
        out.add(("verification",), "unverified_not_allowed")
    if out.problems:
        return None, out.problems

    if verification is Verification.UNVERIFIED and not device:
        # write limits were validated above; the profile itself carries none, so no plugin
        # can use them by mistake
        points = {
            name: replace(point, write=None, write_spec=None) for name, point in points.items()
        }

    firmware = data.get("firmware") or {}
    profile = DeviceProfile(
        key=path.stem,
        manufacturer=data["manufacturer"],
        model=data["model"],
        firmware_from=firmware.get("from"),
        firmware_to=firmware.get("to"),
        verification=verification,
        points=MappingProxyType(points),
        variants=MappingProxyType(variants),
        test_cases=tuple(cases),
        defaults=MappingProxyType(defaults),
        identify=identify,
    )
    return profile, []


def variant_pause(
    profiles: Sequence[DeviceProfile], profile_key: str, variant_name: str
) -> float | None:
    """The pause between two requests that the variant of a profile asks for: the profile by its
    key, the variant by its name (the only one if there is none named). None if the profile, the
    variant or the pause is missing."""
    profile = next((p for p in profiles if p.key == profile_key), None)
    if profile is None:
        return None
    if variant_name:
        variant = profile.variants.get(variant_name)
    else:
        variant = next(iter(profile.variants.values())) if len(profile.variants) == 1 else None
    return None if variant is None else variant.setup.min_pause_seconds


def load_profiles(
    directory: Path, catalog: Catalog, *, allow_unverified: bool
) -> tuple[list[DeviceProfile], list[ProfileProblem]]:
    profiles: list[DeviceProfile] = []
    problems: list[ProfileProblem] = []
    for file in sorted(directory.glob("*.yaml")):
        profile, found = load_profile(file, catalog, allow_unverified=allow_unverified)
        if profile is not None:
            profiles.append(profile)
        problems.extend(found)
    return profiles, problems


def _read_points(raw: object, catalog: Catalog, out: _Collector) -> dict[str, ProfilePoint]:
    if not isinstance(raw, dict):
        out.add(("points",), "wrong_type", {"expected": _EXPECTED_GROUP})
        return {}
    points: dict[str, ProfilePoint] = {}
    for name, body in raw.items():
        point = _read_point(name, body, catalog, out)
        if point is not None:
            points[name] = point
    return points


def _read_point(
    name: object, body: object, catalog: Catalog, out: _Collector
) -> ProfilePoint | None:
    """One entry of `points`, or None when it has problems."""
    where = ("points", name)
    if not isinstance(name, str):
        out.add(where, "wrong_type", {"expected": "text"})
        return None
    before = len(out.problems)
    value, issues = validate(_POINT_SCHEMA, body)
    out.issues(where, issues)
    if len(out.problems) > before or not isinstance(value, dict):
        return None
    for key, schema in (
        ("entity", _ENTITY_SCHEMA),
        ("write", _WRITE_SCHEMA),
        ("firmware", _FIRMWARE_SCHEMA),
    ):
        if value.get(key) is not None:
            value[key], issues = validate(schema, value[key])
            out.issues((*where, key), issues)
    _check_write_address(value.get("write"), (*where, "write", "address"), out)
    if len(out.problems) > before:
        return None
    stages = _check_stages(name, value["stages"], out)
    entity = _read_entity(name, value, catalog, out)
    write, write_spec = _read_write(name, value, out)
    firmware = _read_firmware(name, value.get("firmware"), out)
    has_entity = value.get("entity") is not None
    if has_entity == value["helper"]:
        out.add(where, "entity_or_helper")
    if value["helper"] and value.get("write") is not None:
        out.add((*where, "write"), "helper_not_writable")
        write, write_spec = None, None
    if stages is None:
        return None
    _check_point_rules(name, stages, entity, write, out)
    if write is not None and write_spec is not None:
        _check_write(name, write, write_spec, out)
    return ProfilePoint(
        name=name,
        entity=entity,
        stages=_freeze(stages),
        write=write,
        write_spec=write_spec,
        firmware_from=firmware[0],
        firmware_to=firmware[1],
    )


def _check_write_address(spec: object, path: tuple, out: _Collector) -> None:
    """The write address of a point has the shape of a register address."""
    if not isinstance(spec, dict) or spec.get("address") is None:
        return
    spec["address"], issues = validate(_ADDRESS_SCHEMAS["register"], spec["address"])
    out.issues(path, issues)


def _read_firmware(name: str, spec: dict | None, out: _Collector) -> tuple[str | None, str | None]:
    """The firmware range of a point; both bounds must be readable and in order."""
    if spec is None:
        return None, None
    where = ("points", name, "firmware")
    bounds = {key: spec.get(key) for key in ("from", "to")}
    readable = {}
    for key, text in bounds.items():
        if text is None:
            continue
        numbers = firmware_numbers(text)
        if numbers is None:
            out.add((*where, key), "firmware_invalid")
        else:
            readable[key] = numbers
    if len(readable) == 2 and compare_firmware(readable["from"], readable["to"]) > 0:
        out.add(where, "firmware_invalid")
    return bounds["from"], bounds["to"]


def _check_stages(name: str, stages: object, out: _Collector) -> dict | None:
    where = ("points", name, "stages")
    if not isinstance(stages, dict):
        out.add(where, "wrong_type", {"expected": _EXPECTED_GROUP})
        return None
    before = len(out.problems)
    for stage in stages:
        if stage not in STAGES:
            out.add((*where, stage), "unknown_stage")
    if "decode" not in stages:
        out.add((*where, "decode"), "required")
    for stage, schema in STAGE_SCHEMAS.items():
        if stage in stages:
            _check_stage(where, stage, stages[stage], schema, out)
    postprocess = stages.get("postprocess")
    if "postprocess" in stages and not isinstance(postprocess, bool):
        out.add((*where, "postprocess"), "stage_invalid")
    elif postprocess and any(k in stages for k in ("scale", "combine", "formula", "map")):
        out.add((*where, "postprocess"), "postprocess_exclusive")
    return stages if len(out.problems) == before else None


def _check_point_rules(
    name: str,
    stages: Mapping[str, Any],
    entity: EntityDescription | None,
    write: WritePoint | None,
    out: _Collector,
) -> None:
    """Rules that join the stages with the entity or the write limits."""
    where = ("points", name, "stages")
    normalize = stages.get("normalize")
    from_unit = normalize.get("from_unit") if isinstance(normalize, Mapping) else None
    unit = entity.unit if entity is not None else None
    if from_unit and unit and from_unit != unit and (from_unit, unit) not in UNIT_FACTORS:
        out.add((*where, "normalize", "from_unit"), "unit_conversion_unknown")
    if write is not None and any(stages.get(k) for k in stages if k not in WRITABLE_STAGES):
        out.add(where, "write_not_reversible")


def _check_invalid_stage(path: tuple, spec: Any, out: _Collector) -> None:
    for index, item in enumerate(spec):
        if item is None or isinstance(item, (list, dict)):
            out.add((*path, index), "stage_invalid")


def _check_map_stage(path: tuple, spec: Any, out: _Collector) -> None:
    table = spec["values"]
    if not isinstance(table, dict):
        out.add((*path, "values"), "stage_invalid")
    elif any(isinstance(k, float) and not k.is_integer() for k in table):
        out.add((*path, "values"), "map_key_not_integer")
    elif not all(
        isinstance(k, (str, int)) and not isinstance(k, bool) and isinstance(v, str)
        for k, v in table.items()
    ):
        out.add((*path, "values"), "stage_invalid")


def _check_formula_stage(path: tuple, spec: Any, out: _Collector) -> None:
    try:
        parse_formula(spec["expr"])
    except FormulaError as error:
        out.add((*path, "expr"), "formula_invalid", {"position": error.position})


_STAGE_CONTENT_CHECKS = {
    "invalid": _check_invalid_stage,
    "map": _check_map_stage,
    "formula": _check_formula_stage,
}


def _check_stage(where: tuple, stage: str, spec: object, schema: Field, out: _Collector) -> None:
    """Check one stage with its schema; the content checks the schema cannot express follow."""
    path = (*where, stage)
    _, issues = validate(schema, spec)
    for issue in issues:
        if stage == "decode" and issue.path == ("type",) and issue.code == "not_in_choices":
            continue  # reported as unknown_type below
        out.add((*path, *issue.path), issue.code, issue.params)
    if stage == "decode" and isinstance(spec, dict):
        _check_decode_type(path, spec, out)
    if issues:
        return
    content_check = _STAGE_CONTENT_CHECKS.get(stage)
    if content_check is not None:
        content_check(path, spec, out)


def _check_decode_type(path: tuple, spec: Mapping, out: _Collector) -> None:
    if "type" in spec and spec["type"] not in DECODE_TYPES:
        out.add((*path, "type"), "unknown_type")


def _read_entity(
    name: str, value: dict, catalog: Catalog, out: _Collector
) -> EntityDescription | None:
    entity = value.get("entity")
    if entity is None:
        return None
    try:
        description = EntityDescription(
            point=name,
            name=entity["name"],
            entity_type=EntityType(entity["entity_type"]),
            measurement_class=entity["measurement_class"],
            unit=entity.get("unit"),
            value_behavior=entity["value_behavior"],
            sign_convention=entity["sign_convention"],
            role=entity["role"],
            source_rank=entity["source_rank"],
        )
        catalog.check(description)
    except CatalogError as error:
        out.add(("points", name, "entity"), "entity_invalid", {"reason": error.code})
        return None
    except ValueError:
        out.add(("points", name, "entity"), "entity_invalid", {"reason": "invalid"})
        return None
    return description


def _read_write(
    name: str, value: dict, out: _Collector
) -> tuple[WritePoint | None, ProfileWrite | None]:
    spec = value.get("write")
    if spec is None:
        return None, None
    where = ("points", name, "write")
    if spec.get("min_interval_seconds") is None:
        out.add(where, "write_interval_missing")
        return None, None

    def number(key: str) -> Decimal | None:
        return None if spec.get(key) is None else Decimal(str(spec[key]))

    try:
        write = WritePoint(
            point=name,
            minimum=number("minimum"),
            maximum=number("maximum"),
            step=number("step"),
            confirm_seconds=float(spec["confirm_seconds"]),
            tolerance=number("tolerance"),
            min_interval_seconds=float(spec["min_interval_seconds"]),
            values=tuple(Decimal(str(v)) for v in spec.get("values") or ()),
        )
    except (ValueError, ArithmeticError):
        out.add(where, "write_invalid")
        return None, None
    address = _present(spec.get("address")) or None
    extra = ProfileWrite(
        address=None if address is None else _freeze(address),
        readback=spec.get("readback"),
        persistent=bool(spec["persistent"]),
    )
    return write, extra


_WRITE_TABLES = ("holding", "coil")
_PERSISTENT_MIN_INTERVAL = 300  # seconds; a flash register is not written more often


def _on_grid(value: Decimal, write: WritePoint) -> bool:
    return write.step is None or (value - write.minimum) % write.step == 0


def _tolerance_fits(write: WritePoint) -> bool:
    """The tolerance must stay below the smallest gap between two setpoints, or a readback
    could confirm a neighbouring value."""
    if write.step is not None and write.tolerance >= write.step:
        return False
    gaps = [b - a for a, b in itertools.pairwise(sorted(set(write.values)))]
    return not gaps or write.tolerance < min(gaps)


def _check_write(name: str, write: WritePoint, spec: ProfileWrite, out: _Collector) -> None:
    """The rules of one `write:` block that need no other point and no variant."""
    where = ("points", name, "write")
    if spec.persistent and write.min_interval_seconds < _PERSISTENT_MIN_INTERVAL:
        out.add((*where, "min_interval_seconds"), "write_interval_too_short")
    allowed = (write.minimum <= v <= write.maximum and _on_grid(v, write) for v in write.values)
    if not all(allowed):
        out.add((*where, "values"), "write_values_outside")
    if not _tolerance_fits(write):
        out.add((*where, "tolerance"), "write_tolerance_too_large")
    if spec.address is not None and spec.address.get("table", "holding") not in _WRITE_TABLES:
        out.add((*where, "address"), "write_address_missing")


def _probe_values(write: WritePoint) -> list[Decimal]:
    """The setpoints that must fit the register: both limits, the listed values and, with a
    step, the first step above the minimum."""
    probes = [write.minimum, write.maximum, *write.values]
    if write.step is not None:
        probes.append(write.minimum + write.step)
    return probes


def _check_write_points(
    points: Mapping[str, ProfilePoint],
    variants: Mapping[str, ProfileVariant],
    defaults: Mapping[str, str],
    out: _Collector,
) -> None:
    """The write rules that need the variants (the address) or the other points."""
    for name, point in points.items():
        if point.write is None or point.write_spec is None:
            continue
        where = ("points", name, "write")
        _check_write_addresses(name, point, point.write, point.write_spec, variants, defaults, out)
        readback = point.write_spec.readback
        if readback is None:
            continue
        target = points.get(readback)
        if target is None:
            out.add((*where, "readback"), "unknown_point")
        elif _unit(target) != _unit(point):
            out.add((*where, "readback"), "readback_unit_mismatch")


def _unit(point: ProfilePoint) -> str | None:
    return point.entity.unit if point.entity is not None else None


def _check_write_addresses(
    name: str,
    point: ProfilePoint,
    write: WritePoint,
    spec: ProfileWrite,
    variants: Mapping[str, ProfileVariant],
    defaults: Mapping[str, str],
    out: _Collector,
) -> None:
    """Every register variant of the point: its write address is a holding register or a coil
    and the limits fit its register exactly. Each problem is reported once per point."""
    probes = _probe_values(write)
    reported: set[str] = set()
    for variant in variants.values():
        read = variant.points.get(name)
        if read is None or variant.addressing != "register":
            continue
        address = spec.address or read
        if address.get("table", "holding") not in _WRITE_TABLES:
            reported.add("write_address_missing")
        elif not all(representable(v, point.stages, variant.addressing, defaults) for v in probes):
            reported.add("write_not_representable")
    for code in sorted(reported):
        out.add(("points", name, "write"), code)


def _read_variants(
    raw: object, points: Mapping[str, ProfilePoint], out: _Collector
) -> dict[str, ProfileVariant]:
    if not isinstance(raw, dict):
        out.add(("variants",), "wrong_type", {"expected": _EXPECTED_GROUP})
        return {}
    variants: dict[str, ProfileVariant] = {}
    for name, body in raw.items():
        variant = _read_variant(name, body, points, out)
        if variant is not None:
            variants[name] = variant
    return variants


def _check_address_groups(
    where: tuple, value: object, addresses: object, before: int, out: _Collector
) -> None:
    """The `points` of a variant must be a group of groups; `before` is the problem count
    from which a problem of the variant itself already stands."""
    if isinstance(addresses, dict):
        for point, address in addresses.items():
            if not isinstance(address, dict):
                out.add((*where, "points", point), "wrong_type", {"expected": "a group"})
    elif isinstance(value, dict) and len(out.problems) == before:
        out.add((*where, "points"), "wrong_type", {"expected": _EXPECTED_GROUP})


def _read_variant(
    name: object, body: object, points: Mapping[str, ProfilePoint], out: _Collector
) -> ProfileVariant | None:
    """One entry of `variants`, or None when it has problems."""
    where = ("variants", name)
    if not isinstance(name, str):
        out.add(where, "wrong_type", {"expected": "text"})
        return None
    before = len(out.problems)
    value, issues = validate(_VARIANT_SCHEMA, body)
    out.issues(where, issues)
    addresses = value.get("points") if isinstance(value, dict) else None
    _check_address_groups(where, value, addresses, before, out)
    if len(out.problems) > before or not isinstance(value, dict):
        return None
    addressing = value["addressing"]
    if addressing not in ADDRESSING:
        out.add((*where, "addressing"), "unknown_addressing")
        return None
    options = _read_options(where, value.get("options"), out)
    setup = _read_setup(where, value.get("setup"), out)
    addresses = _read_addresses(where, addressing, addresses, points, out)
    if len(out.problems) > before:
        return None
    return ProfileVariant(
        name=name,
        transport=value["transport"],
        points=_freeze(addresses),
        unsupported=frozenset(value.get("unsupported") or ()),
        read_together=tuple(tuple(g) for g in value.get("read_together") or ()),
        no_read_together=tuple(tuple(g) for g in value.get("no_read_together") or ()),
        addressing=addressing,
        options=MappingProxyType(options),
        setup=setup,
    )


def _read_identify(
    raw: object, points: Mapping[str, ProfilePoint], out: _Collector
) -> ProfileIdentify | None:
    """The identification points: helper points that hold the model, firmware and serial text."""
    if raw is None:
        return None
    value, issues = validate(_IDENTIFY_SCHEMA, raw)
    out.issues(("identify",), issues)
    if issues or not isinstance(value, dict):
        return None
    found: dict[str, str | None] = {}
    for key in ("model", "firmware", "serial"):
        spec = _present(value.get(key))
        point, pattern = spec.get("point"), spec.get("pattern")
        found[f"{key}_point"] = point
        found[f"{key}_pattern"] = pattern
        where = ("identify", key)
        if point is None:
            if pattern is not None:
                out.add((*where, "point"), "required")
            continue
        if point not in points:
            out.add((*where, "point"), "unknown_point")
        elif points[point].entity is not None:
            out.add((*where, "point"), "identify_point_not_helper")
        if pattern is not None and not _pattern_ok(pattern, groups_required=key == "firmware"):
            out.add((*where, "pattern"), "pattern_invalid")
    return ProfileIdentify(
        model_point=found["model_point"],
        model_pattern=found["model_pattern"],
        firmware_point=found["firmware_point"],
        firmware_pattern=found["firmware_pattern"],
        serial_point=found["serial_point"],
    )


def _pattern_ok(pattern: str, *, groups_required: bool) -> bool:
    """A usable pattern: it compiles, is short, and a firmware pattern has a capture group
    (without one the firmware could never be read)."""
    if len(pattern) > MAX_PATTERN_LENGTH:
        return False
    try:
        compiled = re.compile(pattern, re.ASCII)
    except re.error:
        return False
    return compiled.groups >= 1 or not groups_required


def _check_identify_addressed(
    identify: ProfileIdentify | None, variants: Mapping[str, ProfileVariant], out: _Collector
) -> None:
    """Every identification point must be addressed or declared unsupported in each variant."""
    if identify is None:
        return
    wanted = (identify.model_point, identify.firmware_point, identify.serial_point)
    for vname, variant in variants.items():
        for point in wanted:
            if (
                point is not None
                and point not in variant.points
                and point not in variant.unsupported
            ):
                out.add(("variants", vname, "points"), "identify_point_not_addressed")
                break


def _present(value: object) -> dict:
    """The keys of a validated group that were given (the schema fills absent ones with None)."""
    return {k: v for k, v in value.items() if v is not None} if isinstance(value, dict) else {}


def _read_options(where: tuple, raw: object, out: _Collector) -> dict[str, Any]:
    if raw is None:
        return {}
    value, issues = validate(_OPTIONS_SCHEMA, raw)
    out.issues((*where, "options"), issues)
    return _present(value)


def _read_setup(where: tuple, raw: object, out: _Collector) -> VariantSetup:
    if raw is None:
        return VariantSetup()
    path = (*where, "setup")
    value, issues = validate(_SETUP_SCHEMA, raw)
    out.issues(path, issues)
    if not isinstance(value, dict):
        return VariantSetup()
    defaults = _present(value.get("defaults"))
    pause = value.get("min_pause_seconds")
    if isinstance(pause, bool) or not isinstance(pause, int | float | Decimal):
        pause = None  # a wrong value is reported by the schema above
    if "address" in defaults:
        _check_device_address((*path, "defaults", "address"), defaults["address"], out)
    return VariantSetup(
        hints=tuple(value.get("hints") or ()),
        quirks=tuple(value.get("quirks") or ()),
        defaults=MappingProxyType(defaults),
        min_pause_seconds=None if pause is None else float(pause),
    )


def _check_device_address(path: tuple, address: object, out: _Collector) -> None:
    """The device address of an instance: a whole number 0 to 65535 or text of 1 to 64 characters."""
    if isinstance(address, bool) or not isinstance(address, (int, str)):
        out.add(path, "wrong_type", {"expected": "a whole number or text"})
    elif isinstance(address, int):
        if address < 0:
            out.add(path, "too_small", {"minimum": 0})
        elif address > 65535:
            out.add(path, "too_large", {"maximum": 65535})
    elif not address:
        out.add(path, "too_small", {"minimum": 1})
    elif len(address) > 64:
        out.add(path, "too_large", {"maximum": 64})


def _read_addresses(
    where: tuple,
    addressing: str,
    addresses: Mapping[str, Mapping[str, Any]],
    points: Mapping[str, ProfilePoint],
    out: _Collector,
) -> dict[str, dict[str, Any]]:
    """Check the address of every point against the schema of the addressing kind."""
    checked: dict[str, dict[str, Any]] = {}
    for point, address in addresses.items():
        path = (*where, "points", point)
        before = len(out.problems)
        value, issues = validate(_ADDRESS_SCHEMAS[addressing], address)
        out.issues(path, issues)
        if len(out.problems) > before or not isinstance(value, dict):
            continue
        value = _present(value)
        decode = points[point].stages.get("decode") if point in points else None
        if decode is not None:
            _check_address_content(path, addressing, value, decode, out)
        checked[point] = value
    return checked


def _check_path_address(path: tuple, address: dict, out: _Collector) -> None:
    if any(not segment for segment in address["path"].split(".")):
        out.add(path, "address_invalid", {"reason": "empty_segment"})


def _check_register_kind(
    path: tuple, address: dict, decode: Mapping[str, Any], kind: object, out: _Collector
) -> bool:
    """The rules of a register address that depend on the table; True when one was broken
    (no further rule is checked then)."""
    if address["table"] in ("coil", "discrete"):
        if kind != "bool":
            out.add(path, "type_not_addressable")
            return True
    elif kind == "bool" and "bit" not in decode:
        out.add(path, "address_invalid", {"reason": "bit_required"})
        return True
    return False


def _check_address_content(
    path: tuple, addressing: str, address: dict, decode: Mapping[str, Any], out: _Collector
) -> None:
    """Rules that join an address with the decode type of its point."""
    kind = decode.get("type")
    if kind in BYTE_TYPES and addressing != "offset":
        out.add(path, "address_invalid", {"reason": "byte_type_needs_offset"})
        return
    if addressing == "path":
        _check_path_address(path, address, out)
        return
    if addressing == "field":
        return
    if addressing == "register" and _check_register_kind(path, address, decode, kind, out):
        return
    if kind == "string" and "length" not in address:
        out.add(path, "address_invalid", {"reason": "length_required"})
    elif kind != "string" and "length" in address:
        out.add(path, "address_invalid", {"reason": "length_only_for_string"})
    elif (
        addressing == "register"
        and (kind == "string" or kind in TYPE_WIDTH)
        and address["address"] + width(addressing, decode, address) > _REGISTERS
    ):
        out.add(path, "address_invalid", {"reason": "beyond_last_register"})


def _read_cases(raw: list, out: _Collector) -> list[ProfileTestCase]:
    cases = []
    for index, body in enumerate(raw):
        if not isinstance(body["raw"], dict):
            out.add(("test_cases", index, "raw"), "wrong_type", {"expected": _EXPECTED_GROUP})
            continue
        cases.append(
            ProfileTestCase(
                variant=body["variant"],
                point=body["point"],
                raw=_freeze(body["raw"]),
                expected=body["expected"],
            )
        )
    return cases


def _check_point_references(
    name: str,
    point: ProfilePoint,
    points: Mapping[str, ProfilePoint],
    refs: Mapping[str, frozenset[str]],
    out: _Collector,
) -> None:
    where = ("points", name, "stages")
    combine = point.stages.get("combine")
    target = combine.get("with") if isinstance(combine, Mapping) else None
    if isinstance(target, str) and target not in points:
        out.add((*where, "combine", "with"), "unknown_point")
    if "formula" in point.stages:
        for ref in sorted(refs[name] - {target}):
            if ref not in points:
                out.add((*where, "formula", "expr"), "unknown_point")
    if any(ref in points and points[ref].stages.get("postprocess") for ref in refs[name]):
        out.add(where, "reference_to_postprocess")


def _check_group_names(
    where: tuple,
    key: str,
    groups: tuple[tuple[str, ...], ...],
    points: Mapping[str, ProfilePoint],
    out: _Collector,
) -> None:
    for gi, group in enumerate(groups):
        for pi, point in enumerate(group):
            if point not in points:
                out.add((*where, key, gi, pi), "unknown_point")


def _check_variant_names(
    vname: str, variant: ProfileVariant, points: Mapping[str, ProfilePoint], out: _Collector
) -> None:
    """Every point a variant names (addressed, unsupported, in a read group) must exist."""
    where = ("variants", vname)
    for point in variant.points:
        if point not in points:
            out.add((*where, "points", point), "unknown_point")
    for point in sorted(variant.unsupported):
        if point not in points:
            out.add((*where, "unsupported", point), "unknown_point")
    for key in ("read_together", "no_read_together"):
        _check_group_names(where, key, getattr(variant, key), points, out)


def _check_helpers_addressed(
    vname: str,
    variant: ProfileVariant,
    points: Mapping[str, ProfilePoint],
    refs: Mapping[str, frozenset[str]],
    out: _Collector,
) -> None:
    """A point of a variant needs the helper points it refers to in that variant too."""
    for point in variant.points:
        if point not in points or point in variant.unsupported:
            continue
        if any(
            ref in points and (ref not in variant.points or ref in variant.unsupported)
            for ref in refs[point]
        ):
            out.add(("variants", vname, "points", point), "helper_not_addressed")


def _check_references(
    points: dict[str, ProfilePoint], variants: dict[str, ProfileVariant], out: _Collector
) -> None:
    refs = {name: references(point.stages) for name, point in points.items()}
    for name, point in points.items():
        _check_point_references(name, point, points, refs, out)
    for name in _cycle_starts(refs):
        out.add(("points", name, "stages"), "reference_cycle")
    for vname, variant in variants.items():
        _check_variant_names(vname, variant, points, out)
        _check_helpers_addressed(vname, variant, points, refs, out)


def _next_target(
    targets: Iterator[str],
    refs: Mapping[str, frozenset[str]],
    state: dict[str, int],
    found: list[str],
) -> str | None:
    """The next point the search has not seen, or None when `targets` is used up; a target
    on the current path closes a cycle and is recorded."""
    for target in targets:
        if target not in refs:
            continue
        if state.get(target) == 1:
            if target not in found:
                found.append(target)
        elif target not in state:
            return target
    return None


def _cycle_starts(refs: Mapping[str, frozenset[str]]) -> list[str]:
    """One point per reference cycle (the one where the search closes it), in file order."""
    state: dict[str, int] = {}  # 1 on the current path, 2 finished
    found: list[str] = []
    for root in refs:
        if root in state:
            continue
        state[root] = 1
        stack = [(root, iter(sorted(refs[root])))]
        while stack:
            node, targets = stack[-1]
            target = _next_target(targets, refs, state, found)
            if target is None:
                state[node] = 2
                stack.pop()
            else:
                state[target] = 1
                stack.append((target, iter(sorted(refs[target]))))
    return found


def _check_cases(
    cases: list[ProfileTestCase],
    points: dict[str, ProfilePoint],
    variants: dict[str, ProfileVariant],
    out: _Collector,
) -> list[ProfileTestCase]:
    """Check the raw data of every test case against its variant; returns the cases with the
    raw data converted for the chain (bytes for `offset`, tuples for `register`)."""
    checked = []
    for index, case in enumerate(cases):
        where = ("test_cases", index)
        variant = variants.get(case.variant)
        if variant is None:
            out.add(where, "test_case_invalid", {"reason": "variant_unknown"})
            continue
        if case.point not in variant.points or any(p not in variant.points for p in case.raw):
            out.add(where, "test_case_invalid", {"reason": "point_not_addressed"})
            continue
        raw: dict[str, Any] = {}
        for point, data in case.raw.items():
            if point not in points:
                continue  # reported as unknown_point
            decode = points[point].stages["decode"]
            address = variant.points[point]
            try:
                raw[point] = _convert_raw(variant.addressing, address, decode, data)
            except _RawProblem as problem:
                out.add((*where, "raw", point), "test_case_invalid", {"reason": problem.reason})
                break  # one problem per test case
        checked.append(replace(case, raw=_freeze(raw)))
    return checked


class _RawProblem(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _convert_raw(addressing: str, address: Mapping, decode: Mapping, data: Any) -> Any:
    """Raw test data in the form the chain takes, or _RawProblem."""
    if addressing == "register":
        return _register_raw(address, decode, data)
    if addressing == "offset":
        if not isinstance(data, str):
            raise _RawProblem("raw_type")
        try:
            raw = from_hex_text(data)
        except ValueError:
            raise _RawProblem("raw_hex") from None
        if len(raw) != width(addressing, decode, address):
            raise _RawProblem("raw_width")
        return raw
    if addressing == "field":
        if not isinstance(data, str):
            raise _RawProblem("raw_type")
        return data
    if isinstance(data, (bool, str)):  # path
        return data
    if isinstance(data, (int, float)):
        number = Decimal(str(data))
        if not number.is_finite():
            raise _RawProblem("raw_type")
        return number
    raise _RawProblem("raw_type")


def _register_raw(address: Mapping, decode: Mapping, data: Any) -> tuple:
    bits = address["table"] in ("coil", "discrete")
    if not isinstance(data, (list, tuple)):
        raise _RawProblem("raw_type")
    if bits:
        if not all(isinstance(item, bool) for item in data):
            raise _RawProblem("raw_type")
    else:
        if not all(isinstance(item, int) and not isinstance(item, bool) for item in data):
            raise _RawProblem("raw_type")
        if not all(0 <= item <= 0xFFFF for item in data):
            raise _RawProblem("raw_range")
    if len(data) != width("register", decode, address):
        raise _RawProblem("raw_width")
    return tuple(data)
