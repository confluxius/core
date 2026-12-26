"""From the device of a plugin instance to its read jobs: the identification, the read groups of
the profile in use, and what that profile allows to be written. Nothing here starts or stops an
instance, and a failure never fails one."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from confluxius.core.clock import Clock
from confluxius.core.draftload import is_number
from confluxius.core.outputs import resolve_outputs
from confluxius.core.readplan import PlannedGroup, plan_groups
from confluxius.core.registry import (
    Registry,
    device_uid,
)
from confluxius.core.scheduler import ReadJob, Scheduler
from confluxius.plugin_api import (
    DeviceIntegration,
    DeviceProfile,
    Discovery,
    Plugin,
    ProfileVariant,
    WritePoint,
)
from confluxius.plugin_api.profile_device import INTERVAL
from confluxius.plugins.context import HostContext
from confluxius.plugins.device_identity import DeviceIdentity, identity_job
from confluxius.plugins.instances import (
    HostSettings,
    Instance,
    instance_profiles,
)
from confluxius.plugins.profile_writer import ProfileWriter

log = logging.getLogger(__name__)


def _outputs_in_use(
    discovery: Discovery, profile: DeviceProfile | None
) -> tuple[dict[str, WritePoint], list[str]]:
    """The write points of the profile in use, limited to those `discovery` lists, with their
    outputs resolved (`resolve_outputs`, whose findings come second). What the discovery
    itself says about outputs never counts."""
    listed = {write.point for write in discovery.write_points}
    allowed = {} if profile is None else profile.write_points()
    types = {entity.point: entity.entity_type for entity in discovery.entities}
    return resolve_outputs({name: p for name, p in allowed.items() if name in listed}, types)


def _interval_setting(plugin: Plugin, context: HostContext) -> float | None:
    """The plugin setting `interval_seconds` in effect; None for a plugin without it."""
    schema = getattr(plugin, "settings_schema", None)
    field = None if schema is None else (schema.fields or {}).get(INTERVAL)
    if field is None:
        return None
    value = context.settings.get(INTERVAL, field.default)
    return float(value) if is_number(value) else None


class ReadPlanning:
    def __init__(
        self,
        *,
        clock: Clock,
        registry: Registry,
        settings: HostSettings,
        scheduler: Scheduler | None,
        on_outputs: Callable[[str, str, frozenset[str]], None] | None,
    ) -> None:
        self._clock = clock
        self._registry = registry
        self._default_interval = settings.default_interval
        self._read_budget = settings.setup_timeout / 3  # of the first identification
        self._scheduler = scheduler
        self._on_outputs = on_outputs

    async def start_device(
        self, inst: Instance, plugin: Plugin, context: HostContext, discovery: Discovery
    ) -> None:
        """Register the device and plan its reading. A profile with `identify` is first asked
        who the device is: points the firmware does not have are left out of both."""
        profile, variant = context.profile, context.variant
        found = discovery
        if profile is not None and profile.identify is not None:
            identity = self._identity_of(inst, plugin, context, discovery, profile, variant)
            found = await identity.read_first()
            inst.identity = identity
        context.register_device(found)
        self._renew_plan(inst, plugin, context, found, profile, variant, initial=True)
        self._report_outputs(inst, discovery, profile)

    def _identity_of(
        self,
        inst: Instance,
        plugin: Plugin,
        context: HostContext,
        discovery: Discovery,
        profile: DeviceProfile,
        variant: ProfileVariant | None,
    ) -> DeviceIdentity:
        """What asks the device of this run who it is; without a job (no variant, no reader,
        nothing to read) only the registry is asked."""
        assert inst.candidate is not None
        reader = self._reader(inst)
        job = None
        if variant is not None and reader is not None:
            job = identity_job(
                inst.config.id,
                profile,
                variant,
                lambda group: self._job(
                    inst, plugin, context, discovery, profile, variant, group, reader
                ),
            )
        return DeviceIdentity(
            inst.config.id,
            discovery,
            profile,
            instance_profiles(inst.config.device_profile, inst.candidate.profiles),
            job,
            clock=self._clock,
            registry=self._registry,
            device_uid=device_uid(context.plugin_id, discovery.device_key),
            read_budget=self._read_budget,
        )

    def watch_identity(self, inst: Instance, plugin: Plugin, context: HostContext) -> None:
        """Keep asking the device who it is; a new firmware renews the read plan."""
        if inst.identity is None:
            return

        def renew(found: Discovery) -> bool:
            return self._renew_plan(inst, plugin, context, found, context.profile, context.variant)

        inst.identity.watch(context.register_device, None if self._scheduler is None else renew)

    def reschedule(
        self,
        inst: Instance,
        context: HostContext,
        discovery: Discovery,
        profile: DeviceProfile,
        variant: ProfileVariant,
    ) -> None:
        """Replace the read jobs of an instance by those of a profile a learning plugin chose.
        If they cannot be built or planned the old jobs stay."""
        plugin = inst.plugin
        if plugin is None:  # the release began
            return
        self._note_write_points(inst, context, discovery, profile, variant)
        # with no await in between: what is gone is locked before a command can reach it
        self._report_outputs(inst, discovery, profile)
        if self._scheduler is None:
            return
        self._renew_plan(inst, plugin, context, discovery, profile, variant)

    def _renew_plan(
        self,
        inst: Instance,
        plugin: Plugin,
        context: HostContext,
        discovery: Discovery,
        profile: DeviceProfile | None,
        variant: ProfileVariant | None,
        *,
        initial: bool = False,
    ) -> bool:
        """Hand the effective read groups of a device to the scheduler.

        The first planning of an instance (`initial`) adds the jobs one by one: a group the
        reader cannot plan is skipped and the others run. A re-plan replaces all jobs at once
        or, if that fails, changes nothing. Never raises; a failure never fails the instance."""
        self._note_write_points(inst, context, discovery, profile, variant)
        if self._scheduler is None:
            return False
        try:
            jobs = self._build_jobs(inst, plugin, context, discovery, profile, variant)
            if initial:
                for job in jobs:
                    self._scheduler.add(job)
                return True
            return self._scheduler.replace(inst.config.id, jobs)
        except Exception as error:  # noqa: BLE001 - scheduling must not fail the instance
            log.error(
                "plugin instance %s: cannot schedule: %s", inst.config.id, type(error).__name__
            )
            return False

    @staticmethod
    def _reader(inst: Instance) -> Any:
        connection = inst.config.connection
        return None if connection is None else getattr(connection, "reader", lambda: None)()

    def _build_jobs(
        self,
        inst: Instance,
        plugin: Plugin,
        context: HostContext,
        discovery: Discovery,
        profile: DeviceProfile | None,
        variant: ProfileVariant | None,
    ) -> list[ReadJob]:
        """The read jobs of the effective read groups of a device with a profile variant.

        A device without read groups, profile, variant or point reader gets none: that is the
        way of plugins with their own `run()`."""
        reader = self._reader(inst)
        if not discovery.read_groups or profile is None or variant is None or reader is None:
            self._warn_not_applicable(inst, discovery.device_key)
            return []
        groups = plan_groups(
            profile,
            variant,
            discovery.read_groups,
            default_interval=self._default_interval,
            instance=inst.config.id,
            device=inst.config.device_schedules.get(discovery.device_key),
            entities=inst.config.entity_schedules,
            integration=inst.config.schedules,
        )
        return [
            self._job(inst, plugin, context, discovery, profile, variant, group, reader)
            for group in groups
        ]

    @staticmethod
    def _warn_not_applicable(inst: Instance, device_key: str) -> None:
        """Schedules configured for a device the platform does not read (it reports by
        itself): they have no effect; said once per device."""
        config = inst.config
        configured = (
            config.schedules or config.entity_schedules or device_key in config.device_schedules
        )
        if not configured or device_key in inst.schedule_warnings:
            return
        inst.schedule_warnings.add(device_key)
        log.warning(
            "plugin instance %s: schedule_not_applicable (device %s is not read by schedule)",
            config.id,
            device_key,
        )

    @staticmethod
    def warn_unknown_devices(inst: Instance, plugin: Plugin, context: HostContext) -> None:
        """Device schedules for keys no device of the instance has: they have no effect.
        Plugins that learn their devices while running are left out."""
        if isinstance(plugin, DeviceIntegration) and plugin.learns_devices:
            return
        for key in sorted(set(inst.config.device_schedules) - context.device_keys):
            log.warning("plugin instance %s: schedule_unknown_device %s", inst.config.id, key)

    @staticmethod
    def _job(
        inst: Instance,
        plugin: Plugin,
        context: HostContext,
        discovery: Discovery,
        profile: DeviceProfile,
        variant: ProfileVariant,
        group: PlannedGroup,
        reader: Any,
    ) -> ReadJob:
        postprocess = None
        if (
            isinstance(plugin, DeviceIntegration)
            and type(plugin).postprocess is not DeviceIntegration.postprocess
        ):
            postprocess = plugin.postprocess
        connection = inst.config.connection
        assert connection is not None
        return ReadJob(
            instance=inst.config.id,
            device_key=discovery.device_key,
            device_uid=device_uid(inst.config.plugin, discovery.device_key),
            group=group,
            profile=profile,
            variant=variant,
            connection=connection,
            reader=reader,
            publish=lambda key, point, value, at, quality, flags=frozenset(): context.publish(
                key, point, value, measured_at=at, quality=quality, flags=flags
            ),
            postprocess=postprocess,
            offline_expected=getattr(connection, "offline_expected", None),
            night=inst.config.night,
            resource=getattr(connection, "resource", None),
            min_pause=float(getattr(connection, "min_pause", 0.0)),
            read_groups=tuple(discovery.read_groups),
            interval_setting=_interval_setting(plugin, context),
        )

    def _note_write_points(
        self,
        inst: Instance,
        context: HostContext,
        discovery: Discovery,
        profile: DeviceProfile | None,
        variant: ProfileVariant | None,
    ) -> None:
        """Remember what the profile in use allows to be written and what it says about
        outputs, never what a discovery claims: the write points of an unverified profile are
        none."""
        uid = device_uid(context.plugin_id, discovery.device_key)
        points, findings = _outputs_in_use(discovery, profile)
        inst.write_points[uid] = points
        self._note_profile_writer(inst, uid, profile, variant)
        for code in findings:
            if code not in inst.output_findings:
                inst.output_findings.add(code)
                log.warning("plugin instance %s: outputs: %s", inst.config.id, code)

    @staticmethod
    def _note_profile_writer(
        inst: Instance, uid: str, profile: DeviceProfile | None, variant: ProfileVariant | None
    ) -> None:
        """Keep a writer for the device if the profile it is read by has write points (a
        verified, unchanged one: `write_points()` is empty otherwise) and the adapter of its
        connection has a point writer; drop it otherwise."""
        inst.profile_writers.pop(uid, None)
        connection = inst.config.connection
        if (
            profile is None
            or variant is None
            or connection is None
            or inst.config.profile_modified
            or not profile.write_points()
        ):
            return
        reader = ReadPlanning._reader(inst)
        writer = getattr(connection, "writer", lambda: None)()
        if reader is None or writer is None:
            return
        inst.profile_writers[uid] = ProfileWriter(
            profile=profile, variant=variant, connection=connection, reader=reader, writer=writer
        )

    def _report_outputs(
        self, inst: Instance, discovery: Discovery, profile: DeviceProfile | None
    ) -> None:
        """Tell which outputs a device has, after each successful discovery. `discovery` is
        what the plugin delivered, not narrowed by the identification: a point that is only
        left out while the firmware is unknown must not count as gone. Never raises."""
        if self._on_outputs is None:
            return
        try:
            points, _ = _outputs_in_use(discovery, profile)
            outputs = frozenset(point.output for point in points.values())
            self._on_outputs(inst.config.id, discovery.device_key, outputs)
        except Exception as error:  # noqa: BLE001 - this runs inside calls of the plugin
            log.error(
                "plugin instance %s: outputs not reported: %s",
                inst.config.id,
                type(error).__name__,
            )
