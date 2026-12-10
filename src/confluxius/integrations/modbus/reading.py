"""Modbus point reader: block building over register tables and single-point fallback."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from confluxius.integrations.modbus.client import ModbusClient
from confluxius.plugin_api import CommunicationError, PointAddress, ReadRequest, ReadSplit
from confluxius.plugin_api.reading import Raw

DEFAULT_MAX_GAP = 8
_BIT_TABLES = frozenset({"coil", "discrete"})
_MAX_REGISTERS = 125
_MAX_BITS = 2000


def _limit(table: str) -> int:
    return _MAX_BITS if table in _BIT_TABLES else _MAX_REGISTERS


@dataclass(slots=True)
class _Unit:
    """Points that must be read in one request (one point, or a `read_together` set)."""

    start: int
    end: int  # exclusive
    members: list[tuple[str, int, int]]  # point, address, width

    @property
    def names(self) -> set[str]:
        return {name for name, _, _ in self.members}


def _name_sets(options: Mapping[str, Any], key: str) -> list[set[str]]:
    return [set(names) for names in options.get(key, ())]


class ModbusReader:
    addressing = "register"

    def plan(
        self, addresses: Sequence[PointAddress], options: Mapping[str, Any]
    ) -> list[ReadRequest]:
        max_gap = int(options.get("max_gap", DEFAULT_MAX_GAP))
        separate = _name_sets(options, "no_read_together")
        together = _name_sets(options, "read_together")
        by_table: dict[str, list[PointAddress]] = {}
        table_of: dict[str, str] = {}
        for item in addresses:
            table = item.address.get("table", "holding")
            table_of[item.point] = table
            by_table.setdefault(table, []).append(item)
        for names in together:
            if len({table_of[name] for name in names if name in table_of}) > 1:
                raise ValueError("read_together_too_far")
        requests: list[ReadRequest] = []
        for table, items in by_table.items():
            units = self._units(items, together)
            units.sort(key=lambda unit: (unit.start, unit.end))
            self._check_units(table, units, separate)
            requests.extend(self._blocks(table, units, max_gap, separate))
        return requests

    @staticmethod
    def _units(items: list[PointAddress], together: list[set[str]]) -> list[_Unit]:
        entries = {
            item.point: (item.point, int(item.address["address"]), item.width) for item in items
        }
        parent = {name: name for name in entries}

        def find(name: str) -> str:
            while parent[name] != name:
                parent[name] = parent[parent[name]]
                name = parent[name]
            return name

        for names in together:
            present = [name for name in names if name in entries]
            for name in present[1:]:
                parent[find(name)] = find(present[0])
        groups: dict[str, list[tuple[str, int, int]]] = {}
        for item in items:
            groups.setdefault(find(item.point), []).append(entries[item.point])
        return [
            _Unit(
                start=min(address for _, address, _ in members),
                end=max(address + width for _, address, width in members),
                members=sorted(members, key=lambda member: member[1]),
            )
            for members in groups.values()
        ]

    @staticmethod
    def _check_units(table: str, units: list[_Unit], separate: list[set[str]]) -> None:
        for unit in units:
            if len(unit.members) < 2:
                continue
            too_wide = unit.end - unit.start > _limit(table)
            if too_wide or any(len(names & unit.names) > 1 for names in separate):
                raise ValueError("read_together_too_far")

    @staticmethod
    def _blocks(
        table: str, units: list[_Unit], max_gap: int, separate: list[set[str]]
    ) -> list[ReadRequest]:
        blocks: list[list[_Unit]] = []
        for unit in units:
            if blocks and _fits(table, blocks[-1], unit, max_gap, separate):
                blocks[-1].append(unit)
            else:
                blocks.append([unit])
        requests = []
        for block in blocks:
            start = min(unit.start for unit in block)
            end = max(unit.end for unit in block)
            members = tuple(
                (name, address - start, width)
                for unit in block
                for name, address, width in unit.members
            )
            requests.append(
                ReadRequest(
                    key=f"{table}:{start}",
                    points=tuple(name for name, _, _ in members),
                    data={
                        "table": table,
                        "start": start,
                        "count": end - start,
                        "members": members,
                        # how many members, in order, form each unit (one point or a
                        # `read_together` set): a split keeps a unit in one request
                        "units": tuple(len(unit.members) for unit in block),
                    },
                )
            )
        return requests

    async def read(self, client: ModbusClient, request: ReadRequest) -> Mapping[str, Raw]:
        table = request.data["table"]
        start = request.data["start"]
        members = request.data["members"]
        try:
            words = await _fetch(client, table, start, request.data["count"])
        except CommunicationError as error:
            if error.code != "device_exception":
                raise
            units = _split_units(members, request.data.get("units"))
            if len(units) < 2:
                return {}
            # the device refuses the block: hand back one request per unit (a point, or a
            # `read_together` set that must stay one request), so that every telegram runs
            # inside the budget of a transaction
            raise ReadSplit([_unit_request(table, start, unit) for unit in units]) from None
        return {name: words[offset : offset + width] for name, offset, width in members}


def _split_units(
    members: Sequence[tuple[str, int, int]], sizes: Sequence[int] | None
) -> list[Sequence[tuple[str, int, int]]]:
    """The members grouped by unit; without sizes every member is its own unit."""
    if sizes is None or sum(sizes) != len(members):
        return [(member,) for member in members]
    units = []
    first = 0
    for size in sizes:
        units.append(members[first : first + size])
        first += size
    return units


def _unit_request(table: str, start: int, unit: Sequence[tuple[str, int, int]]) -> ReadRequest:
    """A request for one unit of a block, in the shape `plan` gives it alone."""
    low = min(offset for _, offset, _ in unit)
    high = max(offset + width for _, offset, width in unit)
    members = tuple((name, offset - low, width) for name, offset, width in unit)
    return ReadRequest(
        key=f"{table}:{start + low}",
        points=tuple(name for name, _, _ in unit),
        data={
            "table": table,
            "start": start + low,
            "count": high - low,
            "members": members,
            "units": (len(unit),),
        },
    )


def _fits(
    table: str, block: list[_Unit], unit: _Unit, max_gap: int, separate: list[set[str]]
) -> bool:
    start = min(item.start for item in block)
    end = max(item.end for item in block)
    if unit.start - end > max_gap or max(end, unit.end) - start > _limit(table):
        return False
    names = {name for item in block for name in item.names}
    return not any(group & names and group & unit.names for group in separate)


async def _fetch(client: ModbusClient, table: str, address: int, count: int) -> tuple[Any, ...]:
    if table == "holding":
        return await client.read_holding_registers(address, count)
    if table == "input":
        return await client.read_input_registers(address, count)
    if table == "coil":
        return await client.read_coils(address, count)
    if table == "discrete":
        return await client.read_discrete_inputs(address, count)
    raise ValueError(f"unknown table: {table}")
