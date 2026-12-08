"""What the tests of the GoodWe profiles share: loading them, the registers a device would answer
with, and what the platform makes of them."""

import struct

from confluxius.core.catalog import default_catalog
from confluxius.core.processing import evaluate_group
from confluxius.core.scheduler import point_addresses, reader_options
from confluxius.integrations.modbus.reading import ModbusReader
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.identity import Identity, report_for
from confluxius.plugins.profiles import load_profile

PLUGIN = BUILTIN_ROOT / "goodwe"


def profile(name):
    loaded, problems = load_profile(
        PLUGIN / "profiles" / f"{name}.yaml", default_catalog(), allow_unverified=True
    )
    assert problems == []
    return loaded


def all_profiles():
    return [profile(path.stem) for path in sorted((PLUGIN / "profiles").glob("*.yaml"))]


def _words(raw: bytes):
    return tuple(int.from_bytes(raw[i : i + 2], "big") for i in range(0, len(raw), 2))


def _ordered(raw: bytes, order: str):
    words = _words(raw)
    return words if order == "abcd" else words[::-1]


def u16(value):
    return (value & 0xFFFF,)


def u32(value, order):
    return _ordered(value.to_bytes(4, "big"), order)


def u64(value):
    return _words(value.to_bytes(8, "big"))


def f32(value, order):
    return _ordered(struct.pack(">f", value), order)


def text(value, registers):
    return _words(value.encode("ascii").ljust(2 * registers, b"\0"))


def evaluate(name, raws):
    loaded = profile(name)
    found = evaluate_group(loaded, loaded.variants["modbus"], raws, last_valid={})
    return {point: (outcome.quality, outcome.value) for point, outcome in found.items()}


def roles(loaded):
    return {
        name: loaded.points[name].entity.role
        for name in loaded.entity_points()
        if loaded.points[name].entity.role not in (None, "none")
    }


def uncovered_registers(loaded):
    """The registers a request asks for although no point of it names them."""
    variant = loaded.variants["modbus"]
    names = sorted(variant.points)
    widths = {
        a.point: (int(a.address["address"]), a.width)
        for a in point_addresses(loaded, variant, names)
    }
    found = []
    for request in ModbusReader().plan(
        point_addresses(loaded, variant, names), reader_options(variant)
    ):
        start, count = request.data["start"], request.data["count"]
        named = {r for p in request.points for r in range(widths[p][0], sum(widths[p]))}
        found += sorted(set(range(start, start + count)) - named)
    return found


def report(name, reported):
    """The checks of the profile `name` for a device that reports the text `reported` as model."""
    return report_for(profile(name), all_profiles(), Identity(reported, None, "1", None, True))
