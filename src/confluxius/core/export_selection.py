"""Which values an export target gets: the block `export_selection` of its configuration entry.

`new_devices` says how a device without an entry starts; an entry is "all", "none" or the list
of the chosen points. A target without the block is not filtered at all."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from urllib.parse import quote, unquote

ALL = "all"
NONE = "none"


def _points_ok(points: object) -> bool:
    return (
        isinstance(points, list | tuple)
        and all(isinstance(point, str) and point for point in points)
        and len(set(points)) == len(points)
    )


def _device_id_ok(uid: object) -> bool:
    """Whether `uid` can be a device id at all (registry.device_uid): an id that no device can
    have would leave the device it means without an entry, and then it counts as new."""
    parts = uid.split(":") if isinstance(uid, str) else ()
    return len(parts) == 2 and all(part and quote(unquote(part), safe="") == part for part in parts)


def selection_problem(raw: object) -> str | None:
    """Why `raw` is no selection, as a short word; None if it is one or there is none."""
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        return "not_a_mapping"
    if set(raw) - {"new_devices", "devices"}:
        return "unknown_key"
    if not isinstance(raw.get("new_devices"), bool):
        return "new_devices"
    devices = raw.get("devices", {})
    if not isinstance(devices, Mapping):
        return "devices"
    for uid, chosen in devices.items():
        if not _device_id_ok(uid):
            return "device"
        if chosen not in (ALL, NONE) and not _points_ok(chosen):
            return "choice"
    return None


@dataclass(frozen=True, slots=True)
class ExportSelection:
    """A checked selection, ready to ask."""

    new_devices: bool
    devices: Mapping[str, str | frozenset[str]] = field(default_factory=dict)

    @classmethod
    def from_entry(cls, raw: object) -> ExportSelection | None:
        """The selection of a configuration entry; None if it has none. Something that is no
        selection raises: it must never count as "no selection", which sends everything."""
        problem = selection_problem(raw)
        if problem is not None:
            raise ValueError(f"not an export selection: {problem}")
        if raw is None:
            return None
        devices = {
            uid: chosen if chosen in (ALL, NONE) else frozenset(chosen)
            for uid, chosen in raw.get("devices", {}).items()
        }
        return cls(raw["new_devices"], devices)

    def allows(self, device_uid: str, point: str) -> bool:
        chosen = self.devices.get(device_uid)
        if chosen is None:
            return self.new_devices
        if isinstance(chosen, str):
            return chosen == ALL
        return point in chosen


def _stored(chosen: object) -> str | list[str]:
    if isinstance(chosen, str):
        return chosen
    return sorted(chosen) or NONE


def new_selection(chosen: Mapping[str, object], known_devices: Iterable[str]) -> dict:
    """The block of a new target: what was chosen, and for every other known device an entry
    that follows the switch. Unlike a first change, nothing went out so far."""
    switch = chosen["new_devices"]
    devices = {uid: _stored(picked) for uid, picked in chosen.get("devices", {}).items()}
    for uid in known_devices:
        devices.setdefault(uid, ALL if switch else NONE)
    return {"new_devices": switch, "devices": devices}


def changed_selection(
    current: object, change: Mapping[str, object], known_devices: Iterable[str]
) -> dict:
    """The block to store: `current` with `change` applied. With the first block and whenever
    the switch moves, every known device without an entry gets one for what it had so far, so
    that no known device moves with the switch."""
    first = current is None
    block = {} if first else current
    before = True if first else block["new_devices"]  # without a block everything went out
    switch = change.get("new_devices", True if first else before)
    devices = {
        uid: chosen if isinstance(chosen, str) else list(chosen)
        for uid, chosen in block.get("devices", {}).items()
    }
    if first or switch != before:
        for uid in known_devices:
            devices.setdefault(uid, ALL if before else NONE)
    for uid, chosen in change.get("devices", {}).items():
        devices[uid] = _stored(chosen)
    return {"new_devices": switch, "devices": devices}
