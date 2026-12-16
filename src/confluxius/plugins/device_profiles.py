"""The profile file of one device.

When a device is set up, the profile of the plugin is copied to a file of its own below the
configuration directory. From then on the device is read by that file only: the user may change
it, an update of the plugin never does. A block `origin` at its top says what it was copied
from; its checksums tell whether what is read has been changed."""

from __future__ import annotations

import logging
import os
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType

from confluxius.config.loader import YamlProblem, load_yaml
from confluxius.core.catalog import Catalog
from confluxius.core.layout import DEVICE_PROFILE_DIR
from confluxius.plugin_api.profile import DeviceProfile, Verification
from confluxius.plugin_api.schema import Field, validate
from confluxius.plugins.problems import PluginProblem
from confluxius.plugins.profile_check import profile_content_hash
from confluxius.plugins.profiles import ProfileProblem, load_profile

log = logging.getLogger(__name__)

PROFILE_DIR = DEVICE_PROFILE_DIR
ORIGIN = "origin"

_ORIGIN_SCHEMA = Field(
    kind="object",
    required=True,
    fields={
        "plugin": Field(kind="string", required=True),
        "profile": Field(kind="string", required=True),
        "plugin_version": Field(kind="string", required=True),
        "verification": Field(
            kind="choice",
            required=True,
            # what a file may say; `device_reported` is only ever built in code
            choices=tuple(v.value for v in Verification if v is not Verification.DEVICE_REPORTED),
        ),
        "variants": Field(kind="any", required=True),
    },
)

_HEAD = """\
# Das Profil dieses Geräts. Sie dürfen es ändern; starten Sie confluxius danach neu.
# Updates des Plugins ändern diese Datei nie. Löschen Sie sie, legt confluxius sie beim
# nächsten Start neu aus dem Plugin an. Den Block `origin` bitte nicht ändern.
"""


@dataclass(frozen=True)
class DeviceProfileResult:
    profile: DeviceProfile | None  # None: see `problem`
    modified: bool  # what is read differs from what was copied
    newer: bool  # the plugin's profile has changed since the copy
    problem: ProfileProblem | None
    path: Path


def device_file(config_dir: Path, instance_id: str) -> Path:
    # the prefix keeps ids such as "con" from being a reserved name on Windows
    return config_dir / PROFILE_DIR / f"device-{instance_id}.yaml"


def retire(config_dir: Path, instance_id: str, now: datetime) -> bool:
    """Put the file of a device aside; False if there is none. Nothing is ever written over."""
    path = device_file(config_dir, instance_id)
    if not path.is_file():
        return False
    stem = f"{path.name}.removed-{now.astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    aside, number = path.with_name(stem), 1
    while aside.exists():
        number += 1
        aside = path.with_name(f"{stem}-{number}")
    path.rename(aside)
    return True


def ensure(
    config_dir: Path,
    instance_id: str,
    plugin_id: str,
    plugin_version: str,
    plugin_profile: DeviceProfile,
    source: Path,
    catalog: Catalog,
    *,
    create: bool,
    now: datetime,
    known: Collection[tuple[str, str]],
) -> DeviceProfileResult:
    """The profile of a device: from its file, which is copied from `source` if there is none.
    Without `create` nothing is written, and a missing file stands for the plugin's profile.
    `known` are the (plugin, profile) pairs that exist: only a file copied from one of them is
    put aside when the integration names another; anything else is a mistake in the file."""
    path = device_file(config_dir, instance_id)

    def unchanged() -> DeviceProfileResult:
        return DeviceProfileResult(plugin_profile, False, False, None, path)

    def failed(problem: ProfileProblem) -> DeviceProfileResult:
        return DeviceProfileResult(None, False, False, problem, path)

    try:
        copied = _copied_from(path) if path.is_file() else None
        if copied not in (None, (plugin_id, plugin_profile.key)):
            if copied not in known:  # a typing mistake must not replace what the user wrote
                return failed(_at(path, (ORIGIN,), "origin_invalid"))
            if not create:
                return unchanged()
            retire(config_dir, instance_id, now)  # the device uses another profile now
            log.warning("integration %s: another profile, the old file is put aside", instance_id)
        if not path.exists():
            if not create:
                return unchanged()
            _write(path, plugin_id, plugin_version, plugin_profile, source)
    except (OSError, UnicodeDecodeError):
        return failed(ProfileProblem(path.name, (), "unwritable"))
    return _read(path, plugin_profile, catalog)


def problem_of(plugin_id: str, found: ProfileProblem) -> PluginProblem:
    """What the status and the log say about a file that cannot be used. It names the file, the
    line and a code, never a text of the file."""
    file = f"{PROFILE_DIR}/{found.file}"
    if found.code == "unwritable":
        return PluginProblem(plugin_id, "device_profile_unwritable", {"file": file})
    where = ".".join(str(part) for part in found.path)
    reason = f"{found.code} at {where}" if where else found.code
    line = "?" if found.line is None else found.line
    return PluginProblem(
        plugin_id, "device_profile_invalid", {"file": file, "line": line, "reason": reason}
    )


def check_files(
    config_dir: Path, catalog: Catalog, variants: Mapping[str, str] | None = None
) -> list[ProfileProblem]:
    """What is wrong with the device files of an installation; nothing is written. `variants`
    names per integration the variant its entry uses (empty: the only one)."""
    found = []
    wanted = {device_file(config_dir, i).name: name for i, name in (variants or {}).items()}
    for path in sorted((config_dir / PROFILE_DIR).glob("device-*.yaml")):
        _, profile, problem = _load(path, catalog)
        name = wanted.get(path.name)
        if problem is None and name and name not in profile.variants:
            problem = misfit(path, "variant_unknown")
        if problem is not None:
            found.append(problem)
    return found


def misfit(path: Path, code: str) -> ProfileProblem:
    """A file that reads but no longer fits the integration it belongs to."""
    return _at(path, ("variants",), code)


def _at(path: Path, where: tuple[str, ...], code: str) -> ProfileProblem:
    try:
        line = load_yaml(path).lines.get(where)
    except (YamlProblem, RecursionError):
        line = None
    return ProfileProblem(path.name, where, code, {}, line)


def _copied_from(path: Path) -> tuple[str, str] | None:
    """Plugin and profile a file was copied from; None if it does not say (reading tells why)."""
    try:
        data = load_yaml(path).data
    except (YamlProblem, RecursionError):
        return None
    origin = data.get(ORIGIN) if isinstance(data, Mapping) else None
    if not isinstance(origin, Mapping):
        return None
    plugin, profile = origin.get("plugin"), origin.get("profile")
    return (plugin, profile) if isinstance(plugin, str) and isinstance(profile, str) else None


def _hashes(profile: DeviceProfile) -> dict[str, str]:
    return {name: profile_content_hash(profile, v) for name, v in profile.variants.items()}


def _write(
    path: Path, plugin_id: str, plugin_version: str, profile: DeviceProfile, source: Path
) -> None:
    lines = [
        f"{ORIGIN}:",
        f"  plugin: {plugin_id}",
        f"  profile: {profile.key}",
        f'  plugin_version: "{plugin_version}"',
        f"  verification: {profile.verification.value}",
        "  variants:",
        *(f"    {name}: {digest}" for name, digest in _hashes(profile).items()),
    ]
    text = _HEAD + "\n".join(lines) + "\n" + source.read_text(encoding="utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8", newline="\n")
    os.replace(part, path)


def _load(
    path: Path, catalog: Catalog
) -> tuple[Mapping, DeviceProfile, None] | tuple[None, None, ProfileProblem]:
    """Origin and profile of one file, or what is wrong with it."""
    try:
        loaded = load_yaml(path)
    except YamlProblem as problem:
        return None, None, ProfileProblem(path.name, (), problem.code, {}, problem.line)
    except RecursionError:  # it must stop this device, never the platform
        return None, None, ProfileProblem(path.name, (), "too_deeply_nested")
    data = loaded.data if isinstance(loaded.data, Mapping) else {}
    origin, issues = validate(_ORIGIN_SCHEMA, data.get(ORIGIN))
    if issues or not isinstance(origin, Mapping) or not isinstance(origin["variants"], Mapping):
        line = loaded.lines.get((ORIGIN,))
        return None, None, ProfileProblem(path.name, (ORIGIN,), "origin_invalid", {}, line)
    profile, problems = load_profile(path, catalog, allow_unverified=True, device=True)
    if profile is None:
        return None, None, problems[0]
    used = {name for variant in profile.variants.values() for name in variant.points}
    for name, point in profile.points.items():
        if point.entity is not None and name not in used:  # it would be left out without a word
            where = ("points", name)
            line = loaded.lines.get(where)
            return None, None, ProfileProblem(path.name, where, "point_without_address", {}, line)
    return origin, profile, None


def _read(path: Path, plugin_profile: DeviceProfile, catalog: Catalog) -> DeviceProfileResult:
    origin, profile, problem = _load(path, catalog)
    if problem is not None:
        return DeviceProfileResult(None, False, False, problem, path)
    copied = dict(origin["variants"])
    modified = _hashes(profile) != copied
    verification = Verification(origin["verification"])
    # nothing written in the file lifts the duty to confirm an unverified profile
    if modified or plugin_profile.verification is Verification.UNVERIFIED:
        verification = Verification.UNVERIFIED
    profile = replace(profile, key=str(origin["profile"]), verification=verification)
    profile = replace(
        profile, points=MappingProxyType(_without_foreign_writes(profile, plugin_profile))
    )
    return DeviceProfileResult(profile, modified, _hashes(plugin_profile) != copied, None, path)


def _without_foreign_writes(profile: DeviceProfile, plugin_profile: DeviceProfile) -> dict:
    """A device file grants no right to write: a write entry holds only if the profile is
    verified and the plugin's profile of today has the very same."""
    points = {}
    for name, point in profile.points.items():
        if point.write is not None:
            theirs = plugin_profile.points.get(name)
            same = (
                theirs is not None
                and theirs.write == point.write
                and theirs.write_spec == point.write_spec
            )
            if not same or profile.verification is Verification.UNVERIFIED:
                point = replace(point, write=None, write_spec=None)
        points[name] = point
    return points
