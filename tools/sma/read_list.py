"""Reads one of the HTML register lists of SMA into entries per register.

The lists come in three layouts that differ only in their header texts; the columns are found
by those. The lists are the manufacturer's and stay out of the repository."""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

_COLUMNS = {
    "register": r"sma.*regist.*ad|register adres?se? sma",
    "object": r"object name sma|objekt name sma|^channel$",
    "type": r"data type",
    "format": r"data format",
    "access": r"access",
}
_UNIT_ID = r"^unit id$"
_PREFIX = re.compile(r"^(Measurement|Parameter)\.")


class ListError(Exception):
    """The file is not a register list the tool understands."""


@dataclass(frozen=True)
class Entry:
    register: int
    object_name: str
    data_type: str
    data_format: str
    access: str
    unit_ids: tuple[int, ...]  # empty: the list has no column for the unit id


class _Tables(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "table":
            self.tables.append([])
        elif tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip -= 1
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None and self.tables:
            self.tables[-1].append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if not self._skip and self._cell is not None:
            self._cell.append(data)


def _find(header: list[str], pattern: str) -> int | None:
    for index, title in enumerate(header):
        if re.search(pattern, title, re.IGNORECASE):
            return index
    return None


def parse_list(text: str) -> dict[int, tuple[Entry, ...]]:
    """The distinct entries of every register of the largest table."""
    parser = _Tables()
    parser.feed(text)
    if not parser.tables:
        raise ListError("the file has no table")
    header, *rows = max(parser.tables, key=len) or [[]]
    columns: dict[str, int] = {}
    for name, pattern in _COLUMNS.items():
        found = _find(header, pattern)
        if found is None:
            raise ListError(f"the table has no column for the {name}")
        columns[name] = found
    unit_column = _find(header, _UNIT_ID)
    entries: dict[int, tuple[Entry, ...]] = {}
    for row in rows:
        cells = {name: row[i] if i < len(row) else "" for name, i in columns.items()}
        if not re.fullmatch(r"[0-9]+", cells["register"]):
            continue
        units = row[unit_column] if unit_column is not None and unit_column < len(row) else ""
        data_format = cells["format"].upper()
        entry = Entry(
            register=int(cells["register"]),
            object_name=_PREFIX.sub("", cells["object"]),
            data_type=cells["type"].upper(),
            data_format="TEMP" if data_format == "TEMPERATURE" else data_format,
            access=cells["access"].upper(),
            unit_ids=tuple(int(n) for n in re.findall(r"[0-9]+", units)),
        )
        known = entries.get(entry.register, ())
        if entry not in known:
            entries[entry.register] = (*known, entry)
    return entries


def load_list(path: Path) -> dict[int, tuple[Entry, ...]]:
    return parse_list(path.read_text(encoding="utf-8-sig", errors="replace"))
