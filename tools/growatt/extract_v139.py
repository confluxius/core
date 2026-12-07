"""Reads the table of the input registers from the PDF of the Growatt Modbus RTU protocol (V1.39).

Usage: python tools/growatt/extract_v139.py PDF [--out tools/growatt/work/v139_input.json]

The PDF is the manufacturer's document and stays outside the repository; so does the table this
writes (`tools/growatt/work/` is in `.gitignore`). Needs `pypdf` (`pip install pypdf`), only here.

`parse_register_rows` is the part that matters: it turns the text of the PDF into rows. A row of
the PDF looks like `3003. Vpv1 PV1 voltage 0.1V`: the register, the name of the variable (the first
word), the description, and somewhere in the description or the following lines the unit with its
factor (`0.1V` is 0.1 volt per step). The two halves of a 32-bit value are two rows (`Ppv H` and
`Ppv L`). Lines that start no row continue the description of the row before; page numbers and
the dots of a skipped range are ignored.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path

ROW = re.compile(r"^(\d{1,5})\.(?:\s+(.*))?$")  # `0.1V` is a unit, not the register 0
GLUED = re.compile(r"(?<=[A-Za-z)])(?=\d{4,5}\.\s)")  # `power3024. Pac L`: two rows on a line
UNIT = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s?(kWh|kWH|kwh|kvarh|kW|VA|Var|W|w|V|A|Hz|mA|kΩ|KΩ|℃|%|s|S|C)(?![A-Za-z])"
)
UNIT_NAMES = {"℃": "°C", "C": "°C", "KΩ": "kΩ", "kWH": "kWh", "kwh": "kWh", "S": "s", "w": "W"}
SKIPPED = re.compile(r"^(\d{1,3}|[….\s]+|reversed|reserved)$", re.IGNORECASE)
START = re.compile(r"^\d+\.\d+ Input register\s*$")
END = re.compile(r"^\d+\.\d+ Meter register")


@dataclass(frozen=True)
class Row:
    """One register of the table. `scale` is the value of one step in `unit`; None if the row
    names no unit (a state, a bit field, the second half of a pair)."""

    table: str
    address: int
    name: str
    description: str
    scale: Decimal | None
    unit: str
    notes: str


def _row(table: str, address: int, words: list[str]) -> Row:
    name = words[0] if words else ""
    description = " ".join(words[1:])
    found = UNIT.search(description)
    if found is None:
        return Row(table, address, name, description, None, "", "")
    unit = UNIT_NAMES.get(found.group(2), found.group(2))
    return Row(
        table,
        address,
        name,
        description,
        Decimal(found.group(1)),
        unit,
        description[found.end() :].strip(),
    )


def parse_register_rows(text: str, table: str) -> list[Row]:
    """The rows of a text of the register table, in the order of the text."""
    collected: list[tuple[int, list[str]]] = []
    for line in GLUED.sub("\n", text).splitlines():
        line = line.strip()
        matched = ROW.match(line)
        if matched:
            collected.append((int(matched.group(1)), (matched.group(2) or "").split()))
        elif collected and line and not SKIPPED.match(line):
            collected[-1][1].extend(line.split())
    # a foot note numbered like the table ("7. 1 The first registers ...") names a number, not a variable
    return [
        _row(table, address, words)
        for address, words in collected
        if not (words and words[0].isdigit())
    ]


def duplicate_addresses(rows: Sequence[Row]) -> list[int]:
    """The addresses that more than one row of the same table claims, sorted."""
    seen: set[tuple[str, int]] = set()
    twice: set[int] = set()
    for row in rows:
        if (row.table, row.address) in seen:
            twice.add(row.address)
        seen.add((row.table, row.address))
    return sorted(twice)


def input_section(text: str) -> str:
    """The lines between the headings `2.2 Input register` and `2.3 Meter register`."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if START.match(line)), None)
    if start is None:
        raise SystemExit("the heading of the input registers was not found in the text")
    end = next((i for i in range(start + 1, len(lines)) if END.match(lines[i])), len(lines))
    return "\n".join(lines[start + 1 : end])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out", type=Path, default=Path("tools/growatt/work/v139_input.json"))
    args = parser.parse_args(argv)
    try:
        from pypdf import PdfReader
    except ImportError:
        print("this tool needs pypdf: pip install pypdf", file=sys.stderr)
        return 2
    reader = PdfReader(str(args.pdf))
    text = "\n".join((page.extract_text() or "") for page in reader.pages)
    rows = parse_register_rows(input_section(text), "input")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(
            [asdict(row) | {"scale": None if row.scale is None else str(row.scale)} for row in rows]
        ),
        encoding="utf-8",
    )
    print(f"{len(rows)} rows of the input registers written to {args.out}")
    if duplicate_addresses(rows):
        print(f"duplicate addresses: {duplicate_addresses(rows)}", file=sys.stderr)
    return 0


def load_rows(path: Path) -> list[Row]:
    """The rows `main` wrote."""
    return [
        Row(**{**item, "scale": None if item["scale"] is None else Decimal(item["scale"])})
        for item in json.loads(path.read_text(encoding="utf-8"))
    ]


if __name__ == "__main__":
    sys.exit(main())
