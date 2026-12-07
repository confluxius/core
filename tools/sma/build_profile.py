"""Builds the profile of an SMA family from our register catalog, the selection of the family
and the register list of the manufacturer.

Usage: python tools/sma/build_profile.py [SELECTION ...] [--lists herstellerdoku/sma] [--out DIR]

Without a selection all of `tools/sma/selection/*.yaml` are built. The catalog
(`catalog.yaml`) and the selections are ours: which registers become which entities, with
which limits and roles. The build refuses what does not fit the list: a register that is not
there, another object name, type or format, a register that cannot be read or that the list
does not offer under unit id 3. So a typo in an address does not end up in a profile.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

try:  # run as a script and imported as `tools.sma.build_profile` alike
    from read_list import Entry, ListError, load_list
except ImportError:  # pragma: no cover - the import path depends on how the tool is started
    from tools.sma.read_list import Entry, ListError, load_list

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PROFILES = ROOT / "src" / "confluxius" / "integrations" / "sma" / "profiles"
UNIT_ID = 3
MAX_VALUES = 5  # the manufacturer asks for no more than five values at once
MAX_GAP = 8
_WIDTH = {"u32": 2, "s32": 2, "u64": 4}
_NO_VALUE = {"u32": 4294967295, "s32": -2147483648, "u64": 18446744073709551615}
_NO_STATE = [16777213, _NO_VALUE["u32"]]
_DIVISOR = {"FIX0": 1, "FIX1": 10, "FIX2": 100, "FIX3": 1000, "TEMP": 10, "RAW": 1, "TAGLIST": 1}
_STATES = {35: "fault", 303: "off", 307: "ok", 455: "warning"}


class BuildError(Exception):
    """The selection does not fit the catalog or the list."""


def read_splits(
    points: Sequence[tuple[str, int, int]], max_values: int = MAX_VALUES, max_gap: int = MAX_GAP
) -> list[list[str]]:
    """The pairs of points that must not share a read, so that no read of all `points`
    (name, address, width) carries more than `max_values`. A gap wider than `max_gap`
    separates two reads by itself."""
    splits: list[list[str]] = []
    count, end, last = 0, 0, ""
    for name, address, width in sorted(points, key=lambda p: (p[1], p[1] + p[2])):
        if count and address - end > max_gap:
            count = 0
        elif count == max_values:
            splits.append([last, name])
            count = 0
        end = address + width if not count else max(end, address + width)
        count, last = count + 1, name
    return splits


def _check(name: str, wanted: Mapping[str, Any], entries: Mapping[int, tuple[Entry, ...]]) -> None:
    """The list must offer the register of the catalog, readable under unit id 3."""
    register = int(wanted["register"])
    found = entries.get(register)
    if not found:
        raise BuildError(f"{name}: the register {register} is not in the list")
    expected = (wanted["object"], str(wanted["type"]).upper(), wanted["format"])
    fitting = [e for e in found if (e.object_name, e.data_type, e.data_format) == expected]
    if not fitting:
        seen = found[0]
        raise BuildError(
            f"{name}: register {register} is {seen.object_name} {seen.data_type} "
            f"{seen.data_format} in the list, not {' '.join(expected)}"
        )
    readable = [e for e in fitting if e.access == "RO"]
    if not readable:
        raise BuildError(f"{name}: register {register} is not read only in the list")
    if not any(not e.unit_ids or UNIT_ID in e.unit_ids for e in readable):
        raise BuildError(f"{name}: register {register} is not offered under unit id {UNIT_ID}")


def _stages(wanted: Mapping[str, Any]) -> dict[str, Any]:
    kind = str(wanted["type"])
    stages: dict[str, Any] = {"decode": {"type": kind}}
    if wanted.get("status"):
        stages["invalid"] = list(_NO_STATE)
        stages["map"] = {"values": dict(_STATES)}
        return stages
    stages["invalid"] = [_NO_VALUE[kind]]
    divisor = _DIVISOR[wanted["format"]] * (1000 if wanted.get("unit") == "kWh" else 1)
    if divisor != 1:
        stages["scale"] = {"divisor": divisor}
    return stages


def _entity(name: str, wanted: Mapping[str, Any], role: str | None) -> dict[str, Any]:
    entity: dict[str, Any] = {
        "name": f"entity.{name}",
        "entity_type": "text" if wanted.get("status") else "sensor",
        "measurement_class": wanted["class"],
    }
    if wanted.get("unit"):
        entity["unit"] = wanted["unit"]
    if role:
        entity["role"] = role
    if wanted.get("behavior"):
        entity["value_behavior"] = wanted["behavior"]
    return entity


def _source(name: str, catalog: Mapping[str, Any], chosen: Sequence[str]) -> Mapping[str, Any]:
    """The catalog entry that says which register a point is read from."""
    wanted = catalog["points"][name]
    if "computed" not in wanted:
        return wanted
    for reference in re.findall(r"[a-z][a-z0-9_]*", wanted["computed"]):
        if reference not in chosen:
            raise BuildError(f"{name}: needs the point {reference}")
    return catalog["points"][wanted["at"]]


def _point(
    name: str,
    selection: Mapping[str, Any],
    catalog: Mapping[str, Any],
    entries: Mapping[int, tuple[Entry, ...]],
) -> tuple[dict[str, Any], int, int]:
    """The profile point of a selected name, its address and its width."""
    if name not in catalog["points"]:
        raise BuildError(f"{name}: not in the catalog")
    wanted = catalog["points"][name]
    source = _source(name, catalog, selection["points"])
    _check(name, source, entries)
    stages = _stages(source)
    if "computed" in wanted:
        stages.pop("scale", None)
        stages["formula"] = {"expr": wanted["computed"]}
    if wanted.get("unit"):
        limits = (selection.get("plausible") or {}).get(name)
        if not limits:
            raise BuildError(f"{name}: the selection names no plausible limits")
        stages["plausible"] = dict(limits)
    role = (selection.get("roles") or {}).get(name)
    described = {"entity": _entity(name, wanted, role), "stages": stages}
    return described, int(source["register"]), _WIDTH[str(source["type"])]


def build_profile(
    selection: Mapping[str, Any],
    catalog: Mapping[str, Any],
    entries: Mapping[int, tuple[Entry, ...]],
) -> str:
    """The text of the profile file."""
    for key in ("key", "model", "list", "device_types", "points"):
        if key not in selection:
            raise BuildError(f"the selection has no {key!r}")
    chosen = list(selection["points"])
    for table in ("plausible", "roles"):
        for name in selection.get(table) or {}:
            if name not in chosen:
                raise BuildError(f"{table} names {name}, which is not selected")
    points: dict[str, Any] = {}
    addresses: dict[str, Any] = {}
    for name, helper in catalog["helpers"].items():
        _check(name, helper, entries)
        stages = {"decode": {"type": helper["type"]}, "invalid": [_NO_VALUE[helper["type"]]]}
        points[name] = {"helper": True, "stages": stages}
        addresses[name] = {"address": int(helper["register"]), "table": "holding"}
    read: list[tuple[str, int, int]] = []
    for name in chosen:
        if name in points:
            raise BuildError(f"{name}: the name is used twice")
        points[name], address, width = _point(name, selection, catalog, entries)
        addresses[name] = {"address": address, "table": "holding"}
        read.append((name, address, width))
    hints = ["setup.modbus_enable", "setup.unit_id"]
    if any(name.startswith("grid_") for name in chosen):
        hints.append("setup.grid_values")
    variant: dict[str, Any] = {
        "transport": "modbus",
        "addressing": "register",
        "options": {"max_gap": MAX_GAP},
        "setup": {"min_pause_seconds": 1.0, "defaults": {"address": UNIT_ID}, "hints": hints},
    }
    splits = read_splits(read)
    if splits:
        variant["no_read_together"] = splits
    variant["points"] = addresses
    document = {
        "manufacturer": "SMA",
        "model": selection["model"],
        "verification": "unverified",
        "defaults": {"byte_order": "big", "word_order": "big"},
        "identify": {
            "model": {"point": "device_type", "pattern": str(selection["device_types"])},
            "serial": {"point": "serial"},
        },
        "points": points,
        "variants": {"modbus": variant},
    }
    header = (
        "# Generated by tools/sma/build_profile.py from tools/sma/catalog.yaml, the selection of\n"
        f"# the family and the register list {selection['list']} of the manufacturer.\n"
        "# Change the selection, not this file.\n"
    )
    return header + yaml.safe_dump(document, sort_keys=False, allow_unicode=True, width=100)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("selection", type=Path, nargs="*")
    parser.add_argument("--lists", type=Path, default=ROOT / "herstellerdoku" / "sma")
    parser.add_argument("--out", type=Path, default=PROFILES)
    args = parser.parse_args(argv)
    catalog = yaml.safe_load((HERE / "catalog.yaml").read_text(encoding="utf-8"))
    for path in args.selection or sorted((HERE / "selection").glob("*.yaml")):
        selection = yaml.safe_load(path.read_text(encoding="utf-8"))
        try:
            text = build_profile(selection, catalog, load_list(args.lists / selection["list"]))
        except (BuildError, ListError, OSError) as error:
            print(f"build refused: {path.name}: {error}", file=sys.stderr)
            return 1
        out = args.out / f"{selection['key']}.yaml"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8", newline="\n")
        print(f"written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
