"""Reads the table of the input registers of the Growatt off-grid (SPF) document into the rows that
`build_profile.py` takes: `python tools/growatt/extract_spf.py <pdf>` writes
`tools/growatt/work/spf_input.json`. The document is the manufacturer's and stays out of the
repository (see README.md); only the register table is read, and the output is not committed.

The text of this document differs from the other one: the addresses have two or three digits and no
full stop, the words and the fields are separated by non-breaking spaces, a unit may be split over
two lines (`0.1kW` and `h`), and the table sits under the heading `4.2 Input Reg`."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, replace
from decimal import Decimal
from pathlib import Path

try:  # run as a script and imported as `tools.growatt.extract_spf` alike
    from extract_v139 import Row, _row, duplicate_addresses
except ImportError:  # pragma: no cover - the import path depends on how the tool is started
    from tools.growatt.extract_v139 import Row, _row, duplicate_addresses

START = re.compile(r"^\d\.\d+ Input Reg")
CHAPTER = re.compile(r"^\d(\.\d+)? +[A-Z]")  # one digit: the addresses have two or three
ROW = re.compile(r"^(\d{2,3}) +([A-Za-z].*)$")
SPLIT_UNIT = re.compile(r"k\s?W\s?h\b", re.IGNORECASE)  # `0.1kW` + `h`, `0.1k` + `Wh`
TABLE_END = re.compile(r"^&\*")  # the footnotes after the table
FOOTER = re.compile(  # the page footer and the address block of the company
    r"^\d+ / \d+$|[\u4e00-\u9fff]|^Tel:|info@|www\.|GROWATT NEW ENERGY|Xicheng Industrial"
    r"|Bao'an District|^\d{6}\b|^Zone, |^No\. \d+ Building|^\d{5,6},? China"
)


def _normalize(text: str) -> str:
    return text.replace(" ", " ")


def spf_input_section(text: str) -> str:
    """The lines under the heading `4.2 Input Reg`, up to the next chapter."""
    lines = _normalize(text).splitlines()
    start = next((i for i, line in enumerate(lines) if START.match(line.strip())), None)
    if start is None:
        raise SystemExit("the heading of the input registers was not found in the text")
    end = next(
        (
            i
            for i in range(start + 1, len(lines))
            if CHAPTER.match(lines[i].strip()) or TABLE_END.match(lines[i].strip())
        ),
        len(lines),
    )
    return "\n".join(lines[start + 1 : end])


def parse_spf_rows(text: str) -> list[Row]:
    """The rows of the input table, in the order of the text."""
    collected: list[tuple[int, list[str]]] = []
    for line in spf_input_section(text).splitlines():
        line = line.strip()
        if FOOTER.search(line):
            continue
        matched = ROW.match(line)
        if matched:
            collected.append((int(matched.group(1)), matched.group(2).split()))
        elif collected and line:
            collected[-1][1].extend(line.split())
    rows = []
    for address, words in collected:
        joined = SPLIT_UNIT.sub("kWh", " ".join(words))
        rows.append(_row("input", address, joined.split()))
    return [
        _with_pair_unit(row, following)
        for row, following in zip(rows, [*rows[1:], None], strict=True)
    ]


def _with_pair_unit(row: Row, following: Row | None) -> Row:
    """In this document the first half of a pair (`Name H`) often names no unit; the second half
    (`Name L`, the next row) does, and it is the unit of both."""
    words = row.description.split()
    if row.unit or following is None or not following.unit or not words or words[0] != "H":
        return row
    if following.description.split()[:1] != ["L"] or following.name != row.name:
        return row
    return replace(row, unit=following.unit, scale=following.scale)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out", type=Path, default=Path("tools/growatt/work/spf_input.json"))
    args = parser.parse_args(argv)
    try:
        from pypdf import PdfReader
    except ImportError:
        print("this tool needs pypdf: pip install pypdf", file=sys.stderr)
        return 2
    reader = PdfReader(str(args.pdf))
    text = "\n".join((page.extract_text() or "") for page in reader.pages)
    rows = parse_spf_rows(text)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps([asdict(row) | {"scale": _scale(row)} for row in rows]), encoding="utf-8"
    )
    print(f"{len(rows)} rows of the input registers written to {args.out}")
    if duplicate_addresses(rows):
        print(f"duplicate addresses: {duplicate_addresses(rows)}", file=sys.stderr)
    return 0


def _scale(row: Row) -> str | None:
    scale: Decimal | None = row.scale
    return None if scale is None else str(scale)


if __name__ == "__main__":
    sys.exit(main())
