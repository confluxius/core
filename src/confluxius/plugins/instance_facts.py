"""Questions about the plugin instances, answered without changing anything: state and counters,
the profile in use, devices, outputs and values to show. What only wants to know something gets
this object, not the host that starts and stops the instances.

Plugin code is asked under a guard: its exceptions are reported by type only."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

from confluxius.core.clock import Clock
from confluxius.core.display import EffectiveDisplay, effective_display
from confluxius.core.outputs import is_value
from confluxius.core.registry import (
    EntityRecord,
    Registry,
    RegistryError,
)
from confluxius.plugin_api import (
    DeviceIntegration,
    Plugin,
    WritePoint,
    writes,
)
from confluxius.plugin_api.contracts import PluginKind
from confluxius.plugins.context import RoleFinding, RoleOverrides
from confluxius.plugins.discovery import BUILTIN_ROOT, Candidate
from confluxius.plugins.identity import IdentityReport
from confluxius.plugins.instances import (
    Instance,
    InstanceState,
    InstanceStatus,
    chosen_profile,
    instance_profiles,
)
from confluxius.plugins.profile_check import (
    STATE_MODIFIED,
    STATE_NOT_REQUIRED,
    check_state,
    profile_content_hash,
    record_entry,
)
from confluxius.plugins.profile_writer import Writer

log = logging.getLogger(__name__)


def _expects_device(candidate: Candidate | None) -> bool:
    manifest = None if candidate is None else candidate.manifest
    return manifest is not None and manifest.kind in (PluginKind.DEVICE, PluginKind.SERVICE)


def _first_time(inst: Instance, question: str) -> int:
    """The level for an unanswered question: the status asks again every few seconds."""
    if question in inst.unanswered:
        return logging.DEBUG
    inst.unanswered.add(question)
    return logging.WARNING


class InstanceFacts:
    def __init__(
        self,
        instances: Mapping[str, Instance],
        *,
        clock: Clock,
        registry: Registry,
        skip_confirmation: bool,
    ) -> None:
        self._instances = instances  # of the host, which adds and removes them
        self._clock = clock
        self._registry = registry
        self._skip_confirmation = skip_confirmation
        self._display_warned: set[tuple[str, str]] = set()

    def describe(self, instance_id: str) -> Mapping[str, object]:
        """What a running instance says about itself; {} if it says nothing or fails."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.plugin is None or inst.state is not InstanceState.RUNNING:
            return {}
        try:
            described = dict(inst.plugin.describe())
        except Exception as error:  # noqa: BLE001 - a plugin must not break the status
            log.log(
                _first_time(inst, "describe"),
                "%s cannot describe itself: %s",
                instance_id,
                type(error).__name__,
            )
            return {}
        inst.unanswered.discard("describe")
        return described

    def devices_of(self, instance_id: str) -> tuple[str, ...]:
        """The devices an instance has registered so far (a learning instance registers them
        with its data); `()` for an unknown instance."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.context is None:
            return ()
        return tuple(sorted(inst.context.device_uids))

    def device_keys_of(self, instance_id: str) -> tuple[str, ...]:
        """The device keys an instance has registered so far; `()` for an unknown instance."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.context is None:
            return ()
        return tuple(sorted(inst.context.device_keys))

    def plugin(self, instance_id: str) -> Plugin | None:
        """The plugin object of a running instance; None if it has none (read-only access)."""
        inst = self._instances.get(instance_id)
        return None if inst is None else inst.plugin

    def state_of(self, instance_id: str) -> InstanceState | None:
        """The state of an instance; None for an unknown one."""
        inst = self._instances.get(instance_id)
        return None if inst is None else inst.state

    def category(self, instance_id: str) -> str:
        """The category of the plugin of an instance, empty if it has none."""
        inst = self._instances.get(instance_id)
        return "" if inst is None or inst.candidate is None else inst.candidate.manifest.category

    def kind(self, instance_id: str) -> PluginKind | None:
        """The kind of the plugin of an instance; None for an unknown or unprepared one."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.candidate is None:
            return None
        return inst.candidate.manifest.kind

    def identity(self, instance_id: str) -> IdentityReport | None:
        """What the host learned about the device of an instance (identification read, checks
        against its profile, suggestions); None if the instance has no identification."""
        inst = self._instances.get(instance_id)
        return None if inst is None or inst.identity is None else inst.identity.report

    def profile_check_record(self, instance_id: str) -> dict[str, object] | None:
        """The confirmation stored with an instance, in the form of its configuration entry;
        None for an unknown instance or one without a confirmation."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.config.profile_check is None:
            return None
        return record_entry(inst.config.profile_check)

    def profile_in_use(self, instance_id: str) -> dict[str, str] | None:
        """The profile an instance reads with, for a report on it: key, variant, content hash,
        and model and firmware as the device told them (empty before it answered). Without a
        chosen profile it is the one the plugin learned from the device; None for an unknown
        instance or one without either."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.candidate is None:
            return None
        profiles = instance_profiles(inst.config.device_profile, inst.candidate.profiles)
        profile, variant = chosen_profile(inst.config, profiles)
        if (profile is None or variant is None) and inst.context is not None:
            profile, variant = inst.context.learned_profile or (None, None)
        if profile is None or variant is None:
            return None
        report = None if inst.identity is None else inst.identity.report
        identity = None if report is None else report.identity
        return {
            "profile": profile.key,
            "variant": variant.name,
            "content_hash": profile_content_hash(profile, variant),
            "model": (identity.model if identity else None) or "",
            "firmware": (identity.firmware if identity else None) or "",
        }

    def resource(self, instance_id: str) -> str | None:
        """The id of the resource an instance reaches its device through; None without one."""
        inst = self._instances.get(instance_id)
        connection = None if inst is None else inst.config.connection
        return getattr(connection, "resource", None)

    def profile_file(self, instance_id: str) -> tuple[str, bool]:
        """The profile file of an instance (empty: it has none) and whether the plugin's
        profile has changed since the file was made."""
        inst = self._instances.get(instance_id)
        if inst is None:
            return "", False
        return inst.config.profile_file, inst.config.profile_newer

    def feedback_kind(self, instance_id: str) -> str | None:
        """What a report on this instance is about: `profile` for the profile it reads with,
        verified or not, `message` for what a plugin received itself, otherwise nothing. A
        profile that is checked at the device goes before a message, a verified one after it."""
        if self.profile_check_state(instance_id) != STATE_NOT_REQUIRED:
            return "profile"
        if self._reporter(instance_id) is not None:
            return "message"
        return None if self.profile_in_use(instance_id) is None else "profile"

    def _reporter(self, instance_id: str) -> Callable[[], Mapping[str, Any] | None] | None:
        """The report method of a running instance of a built-in plugin. A foreign plugin is
        not asked: nobody has seen what it would put into a report that leaves the home."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.plugin is None or inst.state is not InstanceState.RUNNING:
            return None
        if inst.candidate is None or inst.candidate.directory.resolve().parent != BUILTIN_ROOT:
            return None
        return getattr(inst.plugin, "feedback_message", None)

    def feedback_message(self, instance_id: str) -> Mapping[str, Any] | None:
        """What a built-in plugin received last, ready for a report; None if there is nothing
        or it fails."""
        report = self._reporter(instance_id)
        if report is None:
            return None
        inst = self._instances[instance_id]
        try:
            found = report()
        except Exception as error:  # noqa: BLE001 - a plugin must not break the status
            log.log(
                _first_time(inst, "feedback_message"),
                "%s cannot report what it received: %s",
                instance_id,
                type(error).__name__,
            )
            return None
        inst.unanswered.discard("feedback_message")
        if found is None or inst.candidate is None or inst.candidate.manifest is None:
            return found
        return {**found, "plugin_version": inst.candidate.manifest.version}

    def profile_check_state(self, instance_id: str) -> str:
        """The state of the check of the profile of an instance at its device: `not_required`,
        `confirmed`, `firmware_changed` (confirmed, but the device reports another firmware),
        `modified` (the file of the device was changed) or `unconfirmed`. An unknown instance, or one without a chosen profile and variant, needs
        no check."""
        inst = self._instances.get(instance_id)
        if inst is None or inst.candidate is None:
            return STATE_NOT_REQUIRED
        own = inst.config.device_profile
        profile, variant = chosen_profile(
            inst.config, instance_profiles(own, inst.candidate.profiles)
        )
        if profile is None or variant is None:
            return STATE_NOT_REQUIRED
        if inst.config.profile_modified:
            return STATE_MODIFIED
        report = None if inst.identity is None else inst.identity.report
        return check_state(
            profile,
            variant,
            inst.config.profile_check,
            skip=self._skip_confirmation,
            firmware=None if report is None else report.identity.firmware,
        )

    def status(self) -> list[InstanceStatus]:
        now = self._clock.monotonic()
        result = []
        for inst in sorted(self._instances.values(), key=lambda i: i.config.id):
            retry_in = None
            if inst.state is InstanceState.RETRYING and inst.retry_at is not None:
                retry_in = max(0.0, inst.retry_at - now)
            result.append(
                InstanceStatus(
                    instance_id=inst.config.id,
                    plugin_id=inst.config.plugin,
                    state=inst.state,
                    attempts=inst.attempts,
                    problem=inst.problem,
                    issues=inst.issues,
                    next_retry_in=retry_in,
                    entry_issues=inst.config.entry_issues,
                    counters=self._counters(inst),
                    title=inst.config.title,
                    expects_device=_expects_device(inst.candidate),
                )
            )
        return result

    @staticmethod
    def _counters(inst: Instance) -> Mapping[str, int]:
        if inst.plugin is None or inst.state is not InstanceState.RUNNING:
            return {}
        try:
            counters = inst.plugin.counters()
            found = {str(name): int(value) for name, value in counters.items()}
        except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
            log.log(
                _first_time(inst, "counters"),
                "instance %s: counters failed: %s",
                inst.config.id,
                type(error).__name__,
            )
            return {}
        inst.unanswered.discard("counters")
        return found

    def role_findings(self) -> list[RoleFinding]:
        """The configured roles that did not take effect, over all instances of this run."""
        return [
            finding
            for inst in self._instances.values()
            if inst.context is not None
            for finding in [*inst.context.role_findings, *inst.context.unseen_role_devices()]
        ]

    def role_source(self, record: EntityRecord) -> str:
        """ "config" if the configuration of the owning instance sets the role of this entity
        (also "none"), else "profile"."""
        owner = self.device_owner(record.device_uid)
        inst = self._instances.get(owner) if owner is not None else None
        if inst is None:
            return "profile"
        try:
            key = self._registry.device(record.device_uid).device_key
        except RegistryError:
            return "profile"
        roles = RoleOverrides(inst.config.entity_roles, inst.config.device_roles)
        return "config" if record.description.point in roles.for_device(key) else "profile"

    def display_of(self, device_uid: str) -> EffectiveDisplay | None:
        """The values the device list shows for a device: the stored choice of its instance,
        else the defaults of its plugin, else the basic rule. None while no instance owns the
        device."""
        owner = self.device_owner(device_uid)
        inst = self._instances.get(owner) if owner is not None else None
        if inst is None:
            return None
        try:
            key = self._registry.device(device_uid).device_key
        except RegistryError:
            return None
        # neither an orphaned entity (the point vanished) nor a button is offered or shown
        entities = [
            r.description
            for r in self._registry.entities(device_uid)
            if not r.orphaned and is_value(r.description)
        ]
        defaults: tuple[str, ...] = ()
        if inst.plugin is not None:
            try:
                defaults = inst.plugin.display_defaults(entities)
            except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
                warned = (inst.config.id, type(error).__name__)
                if warned not in self._display_warned:
                    self._display_warned.add(warned)
                    log.warning("instance %s: display_defaults failed: %s", *warned)
        return effective_display(entities, defaults, inst.config.device_display.get(key))

    def write_points(self, device_uid: str) -> Mapping[str, WritePoint]:
        """The write points of a device by point name, from the profile the device is read by
        and only if that profile is verified. A write point the discovery does not list
        (the firmware has not got it) is left out as well. Each has `output` and `kind` set
        (`resolve_outputs`). Empty for an unknown device."""
        owner = self.device_owner(device_uid)
        inst = self._instances.get(owner) if owner is not None else None
        return {} if inst is None else inst.write_points.get(device_uid, {})

    def writer(self, device_uid: str) -> Writer | None:
        """What writes to a device: the running plugin that registered it if it overrides
        `DeviceIntegration.write` (it keeps precedence), else the profile writer of the device
        (a verified, unchanged profile with write points, an adapter that can write). None while
        its instance does not run."""
        owner = self.device_owner(device_uid)
        inst = self._instances.get(owner) if owner is not None else None
        if inst is None or inst.state is not InstanceState.RUNNING:
            return None
        plugin = inst.plugin
        if isinstance(plugin, DeviceIntegration) and writes(plugin):
            return plugin
        return inst.profile_writers.get(device_uid)

    def device_owner(self, device_uid: str) -> str | None:
        """The instance that registered a device in this run, None while none has."""
        for inst in self._instances.values():
            if inst.context is not None and device_uid in inst.context.device_uids:
                return inst.config.id
        return None
