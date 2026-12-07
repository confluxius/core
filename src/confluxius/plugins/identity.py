"""Which device is connected: identification texts, firmware filter, checks and suggestions.

Pure functions over a profile; reading and planning are the host's. Texts (model, firmware,
serial number) are data of the device: they are returned and shown, never logged."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from confluxius.core.processing import references
from confluxius.core.scheduler import LastRun
from confluxius.plugin_api import DeviceProfile, Discovery
from confluxius.plugin_api.firmware import MAX_TEXT_LENGTH, firmware_in_range, firmware_numbers
from confluxius.plugin_api.vocabulary import Quality

CHECK_MODEL_MISMATCH = "model_mismatch"
CHECK_FIRMWARE_OUT_OF_RANGE = "firmware_out_of_range"
CHECK_FIRMWARE_UNKNOWN = "firmware_unknown"


@dataclass(frozen=True, slots=True)
class Identity:
    """What a device told about itself. `read` is True if at least one identification point
    was read validly; `numbers` are the version numbers of `firmware`."""

    model: str | None
    firmware: str | None
    serial: str | None
    numbers: tuple[int, ...] | None
    read: bool


UNKNOWN = Identity(None, None, None, None, False)


@dataclass(frozen=True, slots=True)
class IdentityReport:
    """The identity with the checks against the chosen profile, for the connection test.

    `suggestions` are keys of profiles that fit; `firmware_unchecked` are points left out
    because the firmware version is unknown."""

    identity: Identity
    checks: tuple[str, ...] = ()
    suggestions: tuple[str, ...] = ()
    firmware_unchecked: tuple[str, ...] = ()


def identification_points(profile: DeviceProfile) -> tuple[str, ...]:
    """The points named under `identify`, without repeats."""
    identify = profile.identify
    if identify is None:
        return ()
    named = (identify.model_point, identify.firmware_point, identify.serial_point)
    return tuple(dict.fromkeys(p for p in named if p is not None and p in profile.points))


def _text(run: LastRun, point: str | None) -> str | None:
    """The final value of a point as text if it was read validly and is not empty."""
    entry = None if point is None else run.points.get(point)
    if entry is None:
        return None
    outcome = entry[1]
    if outcome.quality is not Quality.VALID or outcome.value is None:
        return None
    text = str(outcome.value)
    return text or None


def identity_from_run(profile: DeviceProfile, run: LastRun) -> Identity:
    """The identity from the valid identification points of a run."""
    identify = profile.identify
    if identify is None:
        return UNKNOWN
    model = _text(run, identify.model_point)
    firmware = _text(run, identify.firmware_point)
    serial = _text(run, identify.serial_point)
    numbers = None if firmware is None else firmware_numbers(firmware, identify.firmware_pattern)
    return Identity(
        model, firmware, serial, numbers, any(t is not None for t in (model, firmware, serial))
    )


def merge(old: Identity, new: Identity) -> Identity:
    """`new` where it has a text, `old` where it has none: a later read that reaches only some
    points does not forget the others. The numbers always belong to the firmware text."""
    firmware = new.firmware if new.firmware is not None else old.firmware
    numbers = new.numbers if new.firmware is not None else old.numbers
    return Identity(
        new.model if new.model is not None else old.model,
        firmware,
        new.serial if new.serial is not None else old.serial,
        numbers,
        old.read or new.read,
    )


def firmware_excluded(profile: DeviceProfile, numbers: tuple[int, ...] | None) -> frozenset[str]:
    """The points that do not exist for this firmware, or whose existence is unknown because the
    firmware is. A point that refers to an excluded point is excluded as well. Identification
    points are never excluded: they are what tells the firmware."""
    identification = set(identification_points(profile))
    excluded = {
        name
        for name, point in profile.points.items()
        if name not in identification
        and firmware_in_range(numbers, point.firmware_from, point.firmware_to) is not True
    }
    changed = bool(excluded)
    while changed:
        changed = False
        for name, point in profile.points.items():
            if name in excluded or name in identification:
                continue
            if references(point.stages) & excluded:
                excluded.add(name)
                changed = True
    return frozenset(excluded)


def restrict_discovery(
    discovery: Discovery, excluded: frozenset[str], identity: Identity
) -> Discovery:
    """The discovery without the excluded points, and with the model and firmware text the
    identity has (so that registering does not wipe a stored firmware text)."""
    groups = []
    for group in discovery.read_groups:
        points = tuple(p for p in group.points if p not in excluded)
        if points:
            groups.append(replace(group, points=points))
    return replace(
        discovery,
        entities=tuple(e for e in discovery.entities if e.point not in excluded),
        read_groups=tuple(groups),
        write_points=tuple(w for w in discovery.write_points if w.point not in excluded),
        capabilities=tuple(c for c in discovery.capabilities if c.point not in excluded),
        firmware=identity.firmware if identity.firmware is not None else discovery.firmware,
        model=identity.model if identity.model is not None else discovery.model,
    )


def profile_checks(profile: DeviceProfile, identity: Identity) -> tuple[str, ...]:
    """What does not fit between the identity and the profile; empty if all fits or is unknown
    for the model."""
    checks: list[str] = []
    identify = profile.identify
    model = identity.model
    if identify is not None and identify.model_pattern is not None and model is not None:
        # profile patterns may backtrack: a text this long counts as a mismatch unmatched
        compiled = re.compile(identify.model_pattern, re.ASCII)
        if len(model) > MAX_TEXT_LENGTH or compiled.fullmatch(model) is None:
            checks.append(CHECK_MODEL_MISMATCH)
    fits = firmware_in_range(identity.numbers, profile.firmware_from, profile.firmware_to)
    if fits is False:
        checks.append(CHECK_FIRMWARE_OUT_OF_RANGE)
    elif fits is None:
        checks.append(CHECK_FIRMWARE_UNKNOWN)
    return tuple(checks)


def suggest_profiles(profiles: Sequence[DeviceProfile], identity: Identity) -> tuple[str, ...]:
    """The keys of the profiles that fit the identity; none if nothing was read."""
    if not identity.read:
        return ()
    return tuple(p.key for p in profiles if profile_checks(p, identity) == ())


def report_for(
    profile: DeviceProfile, profiles: Sequence[DeviceProfile], identity: Identity
) -> IdentityReport:
    unchecked = (
        () if identity.numbers is not None else tuple(sorted(firmware_excluded(profile, None)))
    )
    return IdentityReport(
        identity=identity,
        checks=profile_checks(profile, identity),
        suggestions=suggest_profiles(profiles, identity),
        firmware_unchecked=unchecked,
    )
