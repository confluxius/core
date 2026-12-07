"""Compares a profile with the register lists of the community project Growatt_ModbusTCP (MIT).

Usage: python tools/growatt/compare_community.py PROFILE.yaml COMMUNITY_PROFILE.py

The community project keeps one Python file per family (`custom_components/growatt_modbus/
profiles/min.py`), each with a dictionary of `input_registers` by address with `scale`, `unit`
and, for the low half of a 32-bit value, `combined_scale` and `combined_unit`. This tool reads
such a file as data (it is never imported) and reports every point of our profile whose address,
factor or unit the community file states differently. A second source that agrees is the check
that a profile from the manufacturer's table has no typo; it does not make the profile verified.
"""

from __future__ import annotations

import ast
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml


def community_registers(source: str) -> dict[int, dict[str, Any]]:
    """The `input_registers` of every dictionary in the source that has them, read as data."""
    found: dict[int, dict[str, Any]] = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and key.value == "input_registers":
                    try:
                        registers = ast.literal_eval(value)
                    except ValueError:
                        continue
                    found.update({int(a): dict(entry) for a, entry in registers.items()})
    return found


def _ours(profile: dict[str, Any]) -> list[tuple[str, int, Decimal, str, bool]]:
    """Each measuring point of the profile: name, address, factor, unit and whether it is a pair."""
    variant = next(iter(profile["variants"].values()))
    result = []
    for name, point in profile["points"].items():
        entity = point.get("entity")
        address = variant["points"].get(name, {}).get("address")
        if entity is None or address is None:
            continue
        stages = point["stages"]
        divisor = stages.get("scale", {}).get("divisor")
        factor = stages.get("scale", {}).get("factor")
        scale = Decimal(1) / Decimal(divisor) if divisor else Decimal(str(factor or 1))
        pair = stages["decode"]["type"] == "u32"
        result.append((name, int(address), scale, entity.get("unit", ""), pair))
    return result


def compare(profile_yaml: str, community_source: str) -> list[str]:
    """The differences, one line each, and a last line `unknown: N` with the number of points
    the community file does not know."""
    theirs = community_registers(community_source)
    lines: list[str] = []
    unknown = 0
    for name, address, scale, unit, pair in _ours(yaml.safe_load(profile_yaml)):
        if pair:
            entry = theirs.get(address + 1)  # the low half carries the combined values
            if entry is None or "combined_scale" not in entry:
                unknown += 1
                continue
            their_scale, their_unit = entry["combined_scale"], entry.get("combined_unit", "")
        else:
            entry = theirs.get(address)
            if entry is None:
                unknown += 1
                continue
            their_scale, their_unit = entry.get("scale", 1), entry.get("unit", "")
        if Decimal(str(their_scale)) != scale or their_unit not in (unit, ""):
            lines.append(
                f"differs: {name} at {address}: ours {scale} {unit}, "
                f"community {their_scale} {their_unit or '(no unit)'}"
            )
    lines.append(f"unknown: {unknown}")
    return lines


def main(argv: list[str] | None = None) -> int:
    if len(argv or sys.argv[1:]) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    profile, source = (Path(a) for a in (argv or sys.argv[1:]))
    report = compare(profile.read_text(encoding="utf-8"), source.read_text(encoding="utf-8"))
    print("\n".join(report))
    return 0 if len(report) == 1 else 1


if __name__ == "__main__":
    sys.exit(main())
