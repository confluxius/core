"""Effective read groups: what a device with a profile variant really reads (decision D14)."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from confluxius.core.processing import references
from confluxius.core.schedule import Every, Schedule, ScheduleSet, parse_schedules
from confluxius.plugin_api.contracts import ReadGroup
from confluxius.plugin_api.profile import DeviceProfile, ProfileVariant

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PlannedGroup:
    """One read group after planning; `publish` are the requested points with an entity.

    Helper points added for a computation are in `points` but never in `publish`, even if they
    have an entity: the group that asked for them does not publish them."""

    name: str
    points: tuple[str, ...]
    publish: frozenset[str]
    # the shortest `every` of the schedules; 3600 for a group with only `at` or `sun` triggers
    interval_seconds: float
    contiguous: bool
    schedules: ScheduleSet = frozenset()


@dataclass(frozen=True, slots=True)
class DeviceSchedules:
    """The schedules configured for one device of an integration."""

    schedules: ScheduleSet | None = None
    entities: Mapping[str, ScheduleSet] = field(default_factory=dict)


def effective_schedules(
    point: str,
    *,
    device: DeviceSchedules | None,
    entities: Mapping[str, ScheduleSet],
    integration: ScheduleSet,
    group_interval: float | None,
    default_interval: float,
) -> ScheduleSet:
    """The schedules that apply to a point: the first of entity on the device, entity of the
    integration, device, integration, interval of the plugin's group, default interval."""
    if device is not None and point in device.entities:
        return device.entities[point]
    if point in entities:
        return entities[point]
    if device is not None and device.schedules:
        return device.schedules
    if integration:
        return integration
    interval = default_interval if group_interval is None else group_interval
    return frozenset({Schedule(Every(float(interval)))})


def instance_schedules(entry: Mapping) -> dict:
    """The schedules of a validated integration entry as the fields of `InstanceConfig`."""

    def read(raw: object) -> ScheduleSet:
        found, _ = parse_schedules(raw, ())  # validated before: no issues here
        return found

    def points(raw: Mapping) -> dict[str, ScheduleSet]:
        return {
            point: read(item["schedules"]) for point, item in raw.items() if "schedules" in item
        }

    devices = {
        str(key): DeviceSchedules(
            schedules=read(device["schedules"]) if "schedules" in device else None,
            entities=points(device.get("entities", {})),
        )
        for key, device in entry.get("devices", {}).items()
    }
    return {
        "schedules": read(entry.get("schedules", [])),
        "entity_schedules": points(entry.get("entities", {})),
        "device_schedules": devices,
    }


def instance_roles(entry: Mapping) -> dict:
    """The roles set per point of a validated integration entry, as the fields of
    `InstanceConfig`: for the whole integration and per device key."""

    def points(raw: Mapping) -> dict[str, str]:
        return {str(point): item["role"] for point, item in raw.items() if "role" in item}

    return {
        "entity_roles": points(entry.get("entities", {})),
        "device_roles": {
            str(key): roles
            for key, device in entry.get("devices", {}).items()
            if (roles := points(device.get("entities", {})))
        },
    }


def instance_display(entry: Mapping) -> dict:
    """The display selection per device key of a validated integration entry, as the field of
    `InstanceConfig`."""
    return {
        "device_display": {
            str(key): tuple(device["display"])
            for key, device in entry.get("devices", {}).items()
            if "display" in device
        }
    }


def shortest_every(schedules: ScheduleSet) -> float | None:
    found = [s.trigger.seconds for s in schedules if isinstance(s.trigger, Every)]
    return min(found) if found else None


def _extra_name(group: str, schedules: ScheduleSet) -> str:
    text = repr(sorted(schedules, key=repr))
    return f"{group}~{hashlib.sha256(text.encode('utf-8')).hexdigest()[:8]}"


def _readable(variant: ProfileVariant, point: str) -> bool:
    return point in variant.points and point not in variant.unsupported


def _split_by_schedule(
    group: ReadGroup,
    points: list[str],
    instance: str,
    *,
    default_interval: float,
    device: DeviceSchedules | None,
    entities: Mapping[str, ScheduleSet],
    integration: ScheduleSet,
) -> tuple[ScheduleSet, dict[ScheduleSet, list[str]]]:
    """The schedule set of the group itself and its points by effective schedule set (all in
    one for a contiguous group, which ignores schedules of single points)."""

    def resolve(point: str) -> ScheduleSet:
        return effective_schedules(
            point,
            device=device,
            entities=entities,
            integration=integration,
            group_interval=group.interval_seconds,
            default_interval=default_interval,
        )

    own = effective_schedules(
        "",
        device=None if device is None else DeviceSchedules(device.schedules, {}),
        entities={},
        integration=integration,
        group_interval=group.interval_seconds,
        default_interval=default_interval,
    )
    parts: dict[ScheduleSet, list[str]] = {}
    if group.contiguous:
        if any(resolve(p) != own for p in points):
            log.warning("read group %s of %s: schedule_ignored_contiguous", group.name, instance)
        parts[own] = points
    else:
        for point in points:
            parts.setdefault(resolve(point), []).append(point)
    return own, parts


def plan_groups(
    profile: DeviceProfile,
    variant: ProfileVariant,
    read_groups: Sequence[ReadGroup],
    *,
    default_interval: float,
    instance: str = "",
    device: DeviceSchedules | None = None,
    entities: Mapping[str, ScheduleSet] | None = None,
    integration: ScheduleSet = frozenset(),
) -> list[PlannedGroup]:
    """The groups to read: points without an address in the variant and unsupported points
    are dropped, points are split by their effective schedules (one extra group per distinct
    schedule set), helper points that remaining points refer to (transitively) are added.

    A group without any readable point is left out with a warning."""
    entities = {} if entities is None else entities
    _warn_unknown(profile, instance, entities, device)
    planned: list[PlannedGroup] = []
    for group in read_groups:
        points = [p for p in group.points if p in profile.points and _readable(variant, p)]
        if not points:
            log.warning("read group %s of %s has no readable points", group.name, instance)
            continue
        own, parts = _split_by_schedule(
            group,
            points,
            instance,
            default_interval=default_interval,
            device=device,
            entities=entities,
            integration=integration,
        )
        for schedules, requested in parts.items():
            name = group.name if schedules == own else _extra_name(group.name, schedules)
            planned.append(_planned(profile, variant, group, name, requested, schedules))
    return planned


def _planned(
    profile: DeviceProfile,
    variant: ProfileVariant,
    group: ReadGroup,
    name: str,
    requested: list[str],
    schedules: ScheduleSet,
) -> PlannedGroup:
    points = list(requested)
    queue = list(points)
    for point in queue:  # the queue grows while it is walked: transitive closure
        for ref in sorted(references(profile.points[point].stages)):
            if ref in profile.points and _readable(variant, ref) and ref not in points:
                points.append(ref)
                queue.append(ref)
    shortest = shortest_every(schedules)
    return PlannedGroup(
        name=name,
        points=tuple(points),
        publish=frozenset(p for p in requested if profile.points[p].entity is not None),
        interval_seconds=shortest if shortest is not None else 3600.0,
        contiguous=group.contiguous,
        schedules=schedules,
    )


def _warn_unknown(
    profile: DeviceProfile,
    instance: str,
    entities: Mapping[str, ScheduleSet],
    device: DeviceSchedules | None,
) -> None:
    named = set(entities) | (set() if device is None else set(device.entities))
    for point in sorted(named - set(profile.points)):
        log.warning("schedules of %s/%s: schedule_unknown_point", instance, point)
