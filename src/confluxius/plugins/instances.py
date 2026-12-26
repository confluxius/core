"""What the plugin host knows of its instances: the configured entry, the state, the run."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from confluxius.core.export_selection import ExportSelection
from confluxius.core.readplan import DeviceSchedules
from confluxius.core.schedule import ScheduleSet
from confluxius.core.scheduler import NightMode
from confluxius.core.supervisor import SupervisedGroup
from confluxius.plugin_api import (
    Connection,
    DeviceProfile,
    Plugin,
    ProfileVariant,
    SiteLocation,
    WritePoint,
)
from confluxius.plugin_api.schema import Issue
from confluxius.plugins.context import HostContext
from confluxius.plugins.device_identity import DeviceIdentity
from confluxius.plugins.discovery import Candidate
from confluxius.plugins.problems import PluginProblem
from confluxius.plugins.profile_check import (
    ProfileCheckRecord,
)
from confluxius.plugins.profile_writer import ProfileWriter


class InstanceState(StrEnum):
    REJECTED = "rejected"
    CONFIG_INVALID = "config_invalid"
    STARTING = "starting"
    RUNNING = "running"
    RETRYING = "retrying"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass(frozen=True, slots=True, kw_only=True)
class InstanceConfig:
    id: str
    plugin: str
    enabled: bool
    settings: Mapping[str, Any]
    path: tuple[str | int, ...]  # ("integrations", index) for issue locations
    connection: Connection | None = None  # what context.connection() hands to the plugin
    profile: str = ""  # key of a device profile of the plugin
    variant: str = ""  # variant of that profile; empty: the only one
    # what a person confirmed about an unverified profile at this device (never a write right)
    profile_check: ProfileCheckRecord | None = None
    # findings about the entry itself (profile, variant), paths from the configuration root
    entry_issues: tuple[Issue, ...] = ()
    # the profile of the file of this device; it stands in for the plugin's profile of its key
    device_profile: DeviceProfile | None = None
    profile_modified: bool = False  # the file was changed: no confirmation, never a write
    profile_newer: bool = False  # the plugin's profile has changed since the file was made
    profile_file: str = ""  # below the configuration directory; empty: the device has none
    profile_problem: PluginProblem | None = None  # the file cannot be used
    # configured schedules: of the integration, of its points, of single devices
    schedules: ScheduleSet = frozenset()
    entity_schedules: Mapping[str, ScheduleSet] = field(default_factory=dict)
    device_schedules: Mapping[str, DeviceSchedules] = field(default_factory=dict)
    night: NightMode | None = None  # the device sleeps at night (offline_at_night)
    # configured roles per point: of the integration, of single devices (they win)
    entity_roles: Mapping[str, str] = field(default_factory=dict)
    device_roles: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    # the values a person chose to show per device key (empty tuple: show none)
    device_display: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    title: str = ""  # the name the person gave the device; replaces the name of the plugin
    # what the target of an export instance gets; None: everything
    export_selection: ExportSelection | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class HostSettings:
    setup_timeout: float = 30.0
    stop_timeout: float = 10.0
    retry_initial: float = 5.0
    retry_max: float = 300.0
    retry_attempts: int = 5
    stable_after: float = 600.0
    default_interval: float = 30.0  # read interval of a group that names none (D14)
    location: SiteLocation | None = None  # the site location plugins see
    # the expert switch: an unverified profile needs no confirmation (writing stays locked)
    skip_confirmation: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class InstanceStatus:
    instance_id: str
    plugin_id: str
    state: InstanceState
    attempts: int
    problem: PluginProblem | None
    issues: tuple[Issue, ...]  # settings issues, paths relative to the instance
    next_retry_in: float | None
    entry_issues: tuple[Issue, ...] = ()  # paths from the configuration root
    counters: Mapping[str, int] = field(default_factory=dict)  # of the running plugin
    title: str = ""  # the name the person gave the device
    expects_device: bool = False  # a device or service: it registers one once it has answered


@dataclass(slots=True)
class Instance:
    config: InstanceConfig
    candidate: Candidate | None = None
    settings: Mapping[str, Any] = field(default_factory=dict)
    state: InstanceState = InstanceState.STOPPED
    attempts: int = 0
    problem: PluginProblem | None = None
    issues: tuple[Issue, ...] = ()
    retry_at: float | None = None
    running_since: float | None = None
    plugin: Plugin | None = None
    context: HostContext | None = None
    group: SupervisedGroup | None = None
    task: asyncio.Task[None] | None = None
    identity: DeviceIdentity | None = None  # who the device is (profiles with `identify`)
    uses_location: bool = False  # it read the site location: a change starts it again
    leaving: bool = False  # it is being removed: nothing starts it again
    # one at a time ends a run: a restart for a new location, or the removal
    ending: asyncio.Lock = field(default_factory=asyncio.Lock)
    schedule_warnings: set[str] = field(default_factory=set)  # warned once per device key
    # the questions the plugin object failed to answer; each is a warning only the first time
    unanswered: set[str] = field(default_factory=set)
    # the write points of the profile each device is read by (empty for an unverified profile),
    # with their outputs resolved
    write_points: dict[str, Mapping[str, WritePoint]] = field(default_factory=dict)
    output_findings: set[str] = field(default_factory=set)  # warned once per code
    # the writer of each device whose profile has write points and whose adapter can write
    profile_writers: dict[str, ProfileWriter] = field(default_factory=dict)


def instance_profiles(
    own: DeviceProfile | None, profiles: Sequence[DeviceProfile]
) -> Sequence[DeviceProfile]:
    """The profiles one instance sees: those of its plugin, with the profile of its device in
    place of the one it was copied from."""
    if own is None:
        return profiles
    return [own if profile.key == own.key else profile for profile in profiles]


def chosen_profile(
    config: InstanceConfig, profiles: Sequence[DeviceProfile]
) -> tuple[DeviceProfile | None, ProfileVariant | None]:
    """The profile and variant an instance names; a profile with one variant needs no name."""
    profile = next((p for p in profiles if p.key == config.profile), None)
    if profile is None:
        return None, None
    if config.variant:
        return profile, profile.variants.get(config.variant)
    if len(profile.variants) == 1:
        return profile, next(iter(profile.variants.values()))
    return profile, None
