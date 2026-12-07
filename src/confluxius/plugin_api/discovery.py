"""Helper for device plugins that are driven by a profile (decision D13)."""

from __future__ import annotations

from confluxius.plugin_api.contracts import Discovery, ReadGroup
from confluxius.plugin_api.profile import DeviceProfile, ProfileVariant
from confluxius.plugin_api.vocabulary import EntityType


def discovery_from_profile(
    profile: DeviceProfile,
    variant: ProfileVariant,
    *,
    device_key: str,
    name: str | None = None,
    interval_seconds: float = 10.0,
) -> Discovery:
    """Describe the device of a profile variant: the entities of all points with an entity, one
    read group `main` with every entity point the variant supports, and the write points.
    A button has nothing to read and is in no group."""
    entities = tuple(point.entity for point in profile.points.values() if point.entity is not None)
    readable = tuple(
        point_name
        for point_name, point in profile.points.items()
        if point.entity is not None
        and point.entity.entity_type is not EntityType.BUTTON
        and point_name in variant.points
        and point_name not in variant.unsupported
    )
    groups = (
        (ReadGroup(name="main", points=readable, interval_seconds=interval_seconds),)
        if readable
        else ()
    )
    return Discovery(
        device_key=device_key,
        name=name if name is not None else f"{profile.manufacturer} {profile.model}",
        manufacturer=profile.manufacturer,
        model=profile.model,
        entities=entities,
        read_groups=groups,
        write_points=tuple(profile.write_points().values()),
    )
