"""Add, change and remove a device while the platform runs: save a configuration version, start,
restart or stop the resource and instance, and undo all of it if that fails.

The configuration is checked as a whole (both stages) before anything is started, by the same
`activate` that the master data uses. Every change runs under one lock."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from confluxius.computed_review import Checked
from confluxius.config.secret_store import SECRET, SecretStore
from confluxius.config.validation import ConfigIssue
from confluxius.config.versions import ConfigVersions, see_through
from confluxius.config_service import Issue
from confluxius.core.export_selection import (
    ExportSelection,
    changed_selection,
)
from confluxius.core.outputs import (
    ATTACHED,
    OUTPUT_LAYOUT,
    ControlState,
    attached_choices,
    keep_stricter,
)
from confluxius.core.readplan import instance_display
from confluxius.i18n import Translator
from confluxius.integration_checks import EntryChecks
from confluxius.integration_connections import (
    ConnectionPlatform,
    ConnectionRefused,
    ExportAttachment,
    IntegrationConnections,
)
from confluxius.integration_secrets import (
    IntegrationSecrets,
    SecretRefused,
    own_secrets,
    references,
    references_to,
    resource_secret,
)
from confluxius.output_releases import OutputReleases
from confluxius.plugin_api import OutputKind
from confluxius.plugin_api.schema import Field
from confluxius.version_changes import ChangeResult, VersionChanges

log = logging.getLogger(__name__)

# what `update` may change in an integration entry (an entry has no name: devices are named by their plugin)
CHANGEABLE = frozenset(
    {"settings", "address", "entities", "title", "display", "exports", "outputs", "profile_check"}
    | {"availability"}  # whether the device is expected to be silent at night
)
# changes the running platform takes over without restarting anything
_LIVE = frozenset({"display", "exports", "outputs"})

# codes of the configuration check that mean "this id or this port is already in use"
_ID_TAKEN = frozenset({"duplicate_id", "id_in_yaml_and_version"})
_PORT_BUSY = frozenset({"duplicate_endpoint"})
# what stays as it was set up when a target was added: the base topic is part of the connection
# (the status topic lies under it), and the platform's targets are narrowed by their selection
_FIXED_EXPORT_SETTINGS = ("include", "exclude", "base_topic")


class LiveStartError(Exception):
    """The live start failed; `code` is `resource_busy`, `resource_unavailable`, `start_failed`
    or `not_available` (no plugin host: diagnose mode)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class LiveHooks(ConnectionPlatform, Protocol):
    """What the running platform offers for adding a device."""

    async def start(self, resource_id: str | None, integration_id: str) -> str:
        """Open the new resource (None: the integration uses an existing one) and start the
        integration, both taken from the active configuration. Returns the instance state."""
        ...

    async def stop(self, resource_id: str | None, integration_id: str) -> None:
        """Undo `start`: stop the instance, close the resource that `start` opened."""
        ...

    def mark_applied(self, revision: int) -> None:
        """The running state is that of this configuration version."""
        ...

    def forget_profile(self, integration_id: str) -> None:
        """Put the profile file of a device aside (it is added anew, or it is gone)."""
        ...

    async def forget_memory(self, integration_id: str) -> None:
        """Drop what the plugin instance kept (it is gone)."""
        ...

    def running(self, integration_id: str) -> bool:
        """The platform runs this instance (whatever file it was configured in)."""
        ...

    def devices_of(self, integration_id: str) -> tuple[str, ...]:
        """The devices of the instance, also those that have not answered in this run."""
        ...

    def device_keys(self, integration_id: str) -> tuple[str, ...]:
        """The device keys of the devices the running instance registered so far."""
        ...

    def outputs_of(self, integration_id: str, device_key: str) -> Mapping[str, OutputKind]:
        """The outputs (key -> kind) of a device as they are known now, only for the
        instance that owns the device; empty for every other and for an unknown one."""
        ...

    def present_outputs(self, integration_id: str, device_key: str) -> frozenset[str] | None:
        """The outputs the last discovery of a device showed; None if there was none."""
        ...

    def set_display(
        self, integration_id: str, device_display: Mapping[str, tuple[str, ...]]
    ) -> None:
        """Hand the running instance the values to show per device key, without a restart."""
        ...

    def set_export_selection(self, integration_id: str, selection: ExportSelection | None) -> None:
        """Hand the running export instance what its target gets, without a restart."""
        ...

    def resource_instances(self, resource_id: str) -> tuple[str, ...] | None:
        """The ids of the running instances on this resource, from whatever file; None:
        the platform does not run a resource of this id."""
        ...

    def export_delivery(self, integration_id: str, plugin: str) -> Mapping[str, Any] | None:
        """How far a target of this plugin has got that sends from the history; None for
        every other plugin. One that does not run says nothing (`state` is None).
        Only checked fields, never what the plugin says on its own."""
        ...

    def export_entries(self) -> list[Mapping[str, Any]]:
        """The entries of the export targets the platform runs, from whatever file."""
        ...

    def export_status(self, integration_id: str, plugin: str) -> Mapping[str, Any]:
        """How a target of this plugin is doing: `state` and `counters` of the instance, and
        of its broker connection `peer` and `connected` (None: it has none). If what runs
        under the id has another plugin, all of it is empty."""
        ...

    def target_removed(self, integration_id: str) -> None:
        """The instance is gone for good (removed, or its add was undone): what the platform
        keeps for it as an export target is forgotten. A change stops and starts only."""
        ...

    def orphan(self, device_uids: tuple[str, ...]) -> None:
        """Mark these devices and their entities as orphaned; their data stays."""
        ...

    def rename(self, device_uids: tuple[str, ...], name: str) -> None:
        """Give these devices a new name now, not when they report the next time."""
        ...


@dataclass(frozen=True, slots=True)
class AddResult:
    ok: bool
    code: (
        str | None
    )  # None, invalid, stale_revision, id_taken, resource_busy, resource_unavailable, ...
    state: str | None = None  # state of the new instance
    revision: int | None = None
    restart_required: bool = False
    active: int | None = None  # the active revision (for stale_revision)
    issues: tuple[Issue, ...] = ()
    rolled_back: bool = False
    field: str | None = None  # what is wrong (for invalid_parameter)


def _mapping_of(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _refused_fields(changes: Mapping[str, object]) -> ChangeResult | None:
    """Only the changeable fields, and the outputs only on their own."""
    for field in changes:
        if field not in CHANGEABLE:
            return ChangeResult(False, "not_changeable", field=str(field))
    if "outputs" in changes and len(changes) != 1:
        return ChangeResult(False, "invalid_parameter", field="changes.outputs")
    return None


def _apply_plain_changes(
    entry: Mapping[str, Any], changes: Mapping[str, object], changed: dict[str, Any]
) -> None:
    """The entities, the title and the address of a change into `changed`."""
    if "entities" in changes:
        changed["entities"] = changes["entities"]
    if "title" in changes:
        title = changes["title"]
        title = title.strip() if isinstance(title, str) else title
        if title == "":
            changed.pop("title", None)
        else:
            changed["title"] = title
    if "profile_check" in changes:  # the form is checked by the configuration on saving
        changed["profile_check"] = changes["profile_check"]
    if "availability" in changes:  # a part of it: what is not named stays
        changed["availability"] = {
            **(entry.get("availability") or {}),
            **changes["availability"],
        }
    if "address" in changes:
        changed["connection"] = {
            **(entry.get("connection") or {}),
            "address": changes["address"],
        }


def _drop_display(devices: dict[str, Any], key: str) -> None:
    """Remove the display of a device entry; an entry left empty goes."""
    device = devices.get(key)
    if isinstance(device, dict):
        device.pop("display", None)
        if not device:
            del devices[key]


def _set_or_drop(target: dict[str, Any], key: str, value: Any) -> None:
    """Keep `value` under `key`, or drop the key when it is empty."""
    if value:
        target[key] = value
    else:
        target.pop(key, None)


def _outputs_with(
    outputs: dict[str, Any],
    wishes: Mapping[str, Any],
    known: Mapping[str, OutputKind],
    device_key: str,
) -> dict[str, Any] | ChangeResult:
    """The stored outputs of a device with the wishes applied (None removes an output), or the
    refusal for the first wrong wish."""
    for output, wish in wishes.items():
        if wish is None:
            outputs.pop(output, None)
            continue
        new = _output_entry(wish, known.get(output), output in outputs)
        if isinstance(new, str):
            field = f"changes.outputs.{device_key}.{output}{new}"
            return ChangeResult(False, "invalid_parameter", field=field)
        outputs[output] = new
    return outputs


def _output_entry(
    wish: Mapping[str, Any], kind: OutputKind | None, stored: bool
) -> dict[str, object] | str:
    """The entry to store for what the user wishes of an output, or what is wrong with it:
    "" (the output) or ".attached". `kind` None: the output is not known now. Only a known
    output with an `attached` that fits it can be allowed; locking works for a stored one
    as well. The entry is built anew, so nothing else of the wish gets in."""
    allowed = wish.get("allowed") is True
    attached = wish.get("attached")
    if kind is None and (allowed or not stored):
        return ""
    if attached not in (attached_choices(kind) if allowed else (None, *ATTACHED)):
        return ".attached"
    entry: dict[str, object] = {"allowed": allowed, "layout": OUTPUT_LAYOUT}
    if attached is not None:
        entry["attached"] = attached
    confirm = wish.get("confirm")
    entry["confirm"] = confirm if isinstance(confirm, bool) else attached == "door"
    name = wish.get("name")
    if isinstance(name, str) and name.strip():
        entry["name"] = name.strip()
    return entry


def _has_lists(settings: object) -> bool:
    """Whether the `include` or `exclude` lists of an export name anything."""
    if not isinstance(settings, Mapping):
        return False
    return any(
        isinstance(block, Mapping) and any(block.values())
        for block in (settings.get("include"), settings.get("exclude"))
    )


class IntegrationService:
    def __init__(
        self,
        versions: ConfigVersions,
        *,
        hooks: LiveHooks,
        settings: Callable[[], Mapping[str, object]],
        translator: Translator,
        secrets: SecretStore | None = None,
        secret_settings: Callable[[str], Collection[str] | None] = lambda plugin: (),
        settings_schema: Callable[[str], Field | None] = lambda plugin: None,
        reviewer: Callable[[str, str, Mapping, Mapping | None], Checked | None] = lambda *_: None,
        export_attachment: Callable[[str], ExportAttachment | None] = lambda plugin: None,
        control: ControlState | None = None,
    ) -> None:
        self._changes = VersionChanges(
            versions,
            mark_applied=lambda revision: hooks.mark_applied(revision),
            settings=settings,
            translator=translator,
        )
        self._secrets = IntegrationSecrets(
            secrets, secret_settings, lambda: self._changes.content(versions.active_revision)
        )
        self._connections = IntegrationConnections(hooks, export_attachment, settings_schema)
        self._versions = versions
        self._hooks = hooks
        # the integration entries the platform runs with, from every file (also the ones written
        # by hand): their addresses are taken too. Set by who runs devices.
        self.configured: Callable[[], Iterable[Mapping[str, Any]]] = lambda: ()
        self._checks = EntryChecks(
            hooks,
            settings=settings,
            translator=translator,
            settings_schema=settings_schema,
            reviewer=reviewer,
            secrets=self._secrets,
            connections=self._connections,
            configured=lambda: self.configured(),
        )
        self._lock = asyncio.Lock()  # one add at a time: the second sees the new revision
        # the master switch and the releases, under the same lock
        self.releases = OutputReleases(control, self._changes, hooks, self._lock)

    async def add(
        self,
        base_revision: int | None,
        integration: Mapping[str, object],
        resource: Mapping[str, object] | None,
    ) -> AddResult:
        async with self._lock:
            try:  # before any secret is written
                integration, resource = self._connections.check(integration, resource)
            except ConnectionRefused as wrong:
                return AddResult(False, "invalid_parameter", field=wrong.field)
            if self._connections.is_server_target(integration):
                refused_settings = await self._refuse_server_settings(base_revision, integration)
                if refused_settings is not None:
                    return refused_settings
            secret = await self._secrets.store_password(integration, resource)
            if secret is not None:
                resource = {**(resource or {}), "password": {SECRET: secret}}
            try:
                integration, kept = await self._secrets.store_settings(integration)
            except SecretRefused as refused:
                await self._secrets.drop(secret)
                return AddResult(False, refused.code)
            # An exception (a cancelled call, a bug) may come after the version was activated: the
            # line then stays, a stray line is harmless and a missing one stops the next start.
            result = await self._add(base_revision, integration, resource)
            # The line goes with a failed add, unless the version that names it is still active
            # (the undo failed): then it is needed.
            if not result.ok and (result.rolled_back or result.revision is None):
                for name in (secret, *kept):
                    await self._secrets.drop(name)
            return result

    async def _refuse_server_settings(
        self, base_revision: int | None, integration: Mapping[str, object]
    ) -> AddResult | None:
        """The settings of a server target as typed, checked before a secret leaves them: with
        a reference in its place the check could not look at it any more. A stale revision or
        a taken id is left to `_add`."""
        active = self._versions.active_revision
        if base_revision != active:
            return None
        entries = (await self._changes.content(active)).get("integrations", [])
        if any(e.get("id") == integration.get("id") for e in entries):
            return None
        issues = self._checks.typed_settings(integration, len(entries))
        return AddResult(False, "invalid", issues=issues) if issues else None

    @staticmethod
    def _with_entry(
        previous: Mapping[str, Any],
        integration: Mapping[str, object],
        resource: Mapping[str, object] | None,
    ) -> dict[str, Any]:
        """The content with the new instance and, if it brings one, its resource at the end."""
        content = dict(previous)
        content["integrations"] = [*previous.get("integrations", []), dict(integration)]
        if resource is not None:
            content["resources"] = [*previous.get("resources", []), dict(resource)]
        return content

    async def _add(
        self,
        base_revision: int | None,
        integration: Mapping[str, object],
        resource: Mapping[str, object] | None,
    ) -> AddResult:
        versions = self._versions
        integration = self._clean_title(integration)
        before = versions.active_revision
        if base_revision != before:
            return AddResult(False, "stale_revision", active=before)
        clean = self._changes.runs(before)  # no other change waits for a restart
        previous = await self._changes.content(before)
        issues = self._checks.new_entry(previous, integration)
        if issues:
            return AddResult(False, "invalid", issues=issues)
        if resource is None and not self._connections.fits_existing(previous, integration):
            return AddResult(False, "invalid_parameter", field="resource")
        if resource is not None and self._connections.is_server_target(integration):
            integration, resource = self._connections.place_server_target(
                previous, integration, resource
            )
        content = self._with_entry(previous, integration, resource)
        index = len(previous.get("integrations", []))  # of the new entry
        done = await self._changes.save_and_activate(content, before)
        if not done.ok:
            return self._refused(done, index)
        resource_id = None if resource is None else str(resource["id"])
        integration_id = str(integration["id"])
        self._hooks.forget_profile(integration_id)  # a new device gets a fresh file
        try:
            state = await self._hooks.start(resource_id, integration_id)
        except Exception as error:  # noqa: BLE001
            # whatever failed, the state is undone
            code = error.code if isinstance(error, LiveStartError) else "start_failed"
            if not isinstance(error, LiveStartError):
                log.error("adding %s failed: %s", integration_id, type(error).__name__)
            return await self._roll_back(
                before, done.revision, previous, clean, resource_id, integration_id, code
            )
        assert done.revision is not None  # it is active
        self._changes.take_over(done.revision, clean)
        return AddResult(True, None, state, done.revision, versions.restart_required)

    async def _roll_back(
        self,
        before: int | None,
        added: int,
        previous: dict,
        clean: bool,
        resource_id: str | None,
        integration_id: str,
        code: str,
    ) -> AddResult:
        """Stop what was started and activate the content of before the add as a new version."""
        versions = self._versions
        try:
            await self._hooks.stop(resource_id, integration_id)
        except Exception as error:  # noqa: BLE001 - the version is still undone
            log.error("undoing %s: stop failed: %s", integration_id, type(error).__name__)
        self._hooks.forget_profile(integration_id)
        back = await self._to_go_back_to(previous, added)
        done = await self._changes.save_and_activate(back, added, comment="undo add")
        if not done.ok:
            log.error(
                "adding %s failed and the version could not be undone (%s)",
                integration_id,
                done.code,
            )
            return AddResult(False, code, revision=added, restart_required=True)
        self.releases.check()  # going back may have unlocked something
        self._hooks.target_removed(integration_id)
        assert done.revision is not None  # it is active
        self._changes.take_over(done.revision, clean)
        return AddResult(
            False,
            code,
            revision=done.revision,
            restart_required=versions.restart_required,
            rolled_back=True,
        )

    async def _to_go_back_to(self, previous: Mapping[str, Any], failed: int) -> dict:
        """What undoing the version `failed` activates: the content from before it, without
        reviving a release or a master switch that version had taken back."""
        return keep_stricter(previous, await self._changes.content(failed))

    async def saved(self, integration_id: str) -> tuple[int | None, dict | None]:
        """The active revision and the entry of the instance in it, None if it has none."""
        revision = self._versions.active_revision
        content = await self._changes.content(revision)
        return revision, next(
            (e for e in content.get("integrations", []) if e.get("id") == integration_id), None
        )

    async def editable_ids(self) -> set[str]:
        """The instances the user may change or remove: those in the active version."""
        content = await self._changes.content(self._versions.active_revision)
        return {str(e.get("id")) for e in content.get("integrations", [])}

    async def details(self, integration_id: str) -> dict | None:
        """What a dialog may show and change of an instance in the active version: the bus address
        and the entity overrides (roles), the settings without any secret, and the names of the
        secret settings that have a value (never the value, never the reference)."""
        revision = self._versions.active_revision
        content = await self._changes.content(revision)
        entry = next(
            (e for e in content.get("integrations", []) if e.get("id") == integration_id), None
        )
        if entry is None:
            return None
        settings, secrets_set = self._secrets.shown(entry)
        return {
            "id": integration_id,
            "revision": revision,  # the base revision of a change
            "plugin": entry.get("plugin"),
            "title": entry.get("title", ""),
            "address": (entry.get("connection") or {}).get("address"),
            "entities": dict(entry.get("entities") or {}),
            "availability": dict(entry.get("availability") or {}),
            # the stored choice per device key, and the keys the running instance has
            "display": {
                str(key): list(device["display"])
                for key, device in (entry.get("devices") or {}).items()
                if isinstance(device, Mapping) and "display" in device
            },
            "device_keys": list(self._hooks.device_keys(integration_id)),
            "settings": settings,
            "secrets_set": secrets_set,
        }

    async def remove(self, base_revision: int | None, integration_id: str) -> ChangeResult:
        async with self._lock:
            return await self._remove(base_revision, integration_id)

    async def _remove(self, base_revision: int | None, integration_id: str) -> ChangeResult:
        versions = self._versions
        before = versions.active_revision
        if base_revision != before:
            return ChangeResult(False, "stale_revision", active=before)
        previous = await self._changes.content(before)
        entry = next(
            (e for e in previous.get("integrations", []) if e.get("id") == integration_id), None
        )
        if entry is None:
            known = self._hooks.running(integration_id)
            return ChangeResult(False, "from_yaml" if known else "not_found")
        remaining = [e for e in previous["integrations"] if e.get("id") != integration_id]
        content = dict(previous)
        content["integrations"] = remaining
        resource_id = self._resource_to_close(previous, entry, remaining)
        if resource_id is not None:
            content["resources"] = [r for r in previous["resources"] if r.get("id") != resource_id]
        refused = await self._changes.activate(content, before)
        if isinstance(refused, ChangeResult):
            return refused
        added = refused  # the new revision
        clean = self._changes.runs(before)
        devices = self._hooks.devices_of(integration_id)  # before the instance stops
        try:
            await self._hooks.stop(resource_id, integration_id)
        except Exception as error:  # noqa: BLE001
            # whatever failed, the state is undone
            log.error("removing %s failed: %s", integration_id, type(error).__name__)
            return await self._undo_change(
                before, added, previous, clean, resource_id, integration_id, "stop_failed"
            )
        self._hooks.orphan(devices)
        self._hooks.target_removed(integration_id)
        self._hooks.forget_profile(integration_id)  # kept aside, never deleted
        await self._hooks.forget_memory(integration_id)
        gone = resource_secret(previous, resource_id, integration_id)
        await self._secrets.drop_unnamed(content, [gone, *self._secrets.named_by(entry)])
        self._changes.take_over(added, clean)
        return ChangeResult(True, None, revision=added, restart_required=versions.restart_required)

    @staticmethod
    def _clean_title(integration: Mapping[str, object]) -> Mapping[str, object]:
        """The title without surrounding blanks; an empty one is no title."""
        title = integration.get("title")
        if not isinstance(title, str):
            return integration
        cleaned = {k: v for k, v in integration.items() if k != "title"}
        if title.strip():
            cleaned["title"] = title.strip()
        return cleaned

    @staticmethod
    def _with_display(entry: Mapping[str, Any], display: Mapping[str, Any]) -> dict[str, Any]:
        """The `devices` block of the entry with the display of the named device keys set (a list)
        or removed (None); a device left without any entry goes, and so does an empty block."""
        devices = {
            key: dict(device) if isinstance(device, Mapping) else device
            for key, device in (entry.get("devices") or {}).items()
        }
        for key, tokens in display.items():
            device = devices.get(key)
            if tokens is None:
                _drop_display(devices, key)
            else:
                devices[key] = {**(device if isinstance(device, dict) else {}), "display": tokens}
        return devices

    def _with_outputs(
        self, entry: Mapping[str, Any], integration_id: str, wanted: Mapping[str, Any]
    ) -> dict[str, Any] | ChangeResult:
        """The `devices` block of the entry with the settings of the named outputs replaced
        (an entry) or removed (None); empty blocks go. The first wrong one refuses all."""
        devices = dict(entry.get("devices") or {})
        for device_key, wishes in wanted.items():
            device = dict(devices.get(device_key) or {})
            known = self._hooks.outputs_of(integration_id, device_key)
            outputs = _outputs_with(dict(device.get("outputs") or {}), wishes, known, device_key)
            if isinstance(outputs, ChangeResult):
                return outputs
            _set_or_drop(device, "outputs", outputs)
            _set_or_drop(devices, device_key, device)
        return devices

    @staticmethod
    def _set_devices(entry: dict[str, Any], devices: Mapping[str, Any]) -> None:
        if devices:
            entry["devices"] = devices
        else:
            entry.pop("devices", None)

    async def exports(self) -> tuple[int | None, list[dict[str, Any]]]:
        """The active revision and the export targets: those of the active version can be
        changed, the others the platform runs come from the configuration file."""
        revision = self._versions.active_revision
        content = {} if revision is None else await self._changes.content(revision)
        held = content.get("integrations", [])
        found = {
            str(e["id"]): (e, True) for e in held if self._hooks.is_export(str(e.get("plugin")))
        }
        ids = {e.get("id") for e in held}
        for entry in self._hooks.export_entries():
            if entry["id"] not in ids:
                found[str(entry["id"])] = (entry, False)
        items = []
        for target in sorted(found):
            entry, editable = found[target]
            status = self._hooks.export_status(target, str(entry.get("plugin")))
            connected = status["connected"]
            items.append(
                {
                    "id": target,
                    "plugin": entry.get("plugin"),
                    "title": entry.get("title") or "",
                    "editable": editable,
                    "selection": entry.get("export_selection"),
                    "file_filter": _has_lists(entry.get("settings")),
                    "state": status["state"],
                    "counters": dict(status["counters"]),
                    # named one by one: nothing else of a connection is ever shown
                    "connection": None
                    if connected is None
                    else {"peer": status["peer"], "connected": connected},
                    "delivery": self._hooks.export_delivery(target, str(entry.get("plugin"))),
                }
            )
        return revision, items

    async def set_exports(
        self, base_revision: int | None, targets: Mapping[str, Mapping[str, object]]
    ) -> ChangeResult:
        """Change what several export targets get, all in one version or not at all. Nothing
        restarts: the running instances take their selection over."""
        async with self._lock:
            return await self._set_exports(base_revision, targets)

    async def _set_exports(
        self, base_revision: int | None, targets: Mapping[str, Mapping[str, object]]
    ) -> ChangeResult:
        versions = self._versions
        before = versions.active_revision
        if base_revision != before:
            return ChangeResult(False, "stale_revision", active=before)
        applied = self._with_exports(await self._changes.content(before), targets)
        if isinstance(applied, ChangeResult):
            return applied
        content, blocks = applied
        added = await self._changes.activate(content, before)
        if isinstance(added, ChangeResult):
            return added
        clean = self._changes.runs(before)
        self._hand_over(blocks)
        self._changes.take_over(added, clean)
        return ChangeResult(True, None, None, added, versions.restart_required)

    def _with_exports(
        self, content: Mapping[str, Any], targets: object
    ) -> tuple[dict, dict[str, dict]] | ChangeResult:
        """`content` with the changed selections, and the new block of every named target; the
        first target that is wrong refuses all of them."""
        if not isinstance(targets, Mapping) or not targets:
            return ChangeResult(False, "invalid_parameter", field="targets")
        entries = {e.get("id"): e for e in content.get("integrations", [])}
        known = self._hooks.known_devices()
        blocks: dict[str, dict] = {}
        for target, change in targets.items():
            entry = entries.get(target)
            if entry is None:
                running = self._hooks.running(target)
                return ChangeResult(False, "from_yaml" if running else "not_found")
            if not self._hooks.is_export(str(entry.get("plugin"))):
                return ChangeResult(False, "invalid_parameter", field=f"targets.{target}")
            current = entry.get("export_selection")
            held = set((current or {}).get("devices", {}))
            if set(change.get("devices", {})) - held - set(known):
                return ChangeResult(False, "invalid_parameter", field=f"targets.{target}.devices")
            blocks[target] = changed_selection(current, change, known)
        changed = dict(content)
        changed["integrations"] = [
            {**e, "export_selection": blocks[e["id"]]} if e.get("id") in blocks else e
            for e in content.get("integrations", [])
        ]
        return changed, blocks

    def _hand_over(self, blocks: Mapping[str, dict]) -> None:
        for target, block in blocks.items():
            self._hooks.set_export_selection(target, ExportSelection.from_entry(block))

    async def stored_section(self, name: str) -> tuple[int | None, object]:
        """The active revision and what the active version holds under `name` (None if
        nothing): the base of a change with `save_section`."""
        revision = self._versions.active_revision
        return revision, (await self._changes.content(revision)).get(name)

    async def save_section(
        self, name: str, value: object, base_revision: int | None
    ) -> ChangeResult:
        """Replace one section of the top level by `value` in a version of its own, applied
        at once (through the activation listeners). The caller has seen to it that the
        section is not held by the YAML file. Under the lock, like every change."""
        async with self._lock:
            return await self._save_section(name, value, base_revision)

    async def _save_section(
        self, name: str, value: object, base_revision: int | None
    ) -> ChangeResult:
        versions = self._versions
        before = versions.active_revision
        if base_revision != before:
            return ChangeResult(False, "stale_revision", active=before)
        content = {**await self._changes.content(before), name: value}
        return await self._changes.apply(content, before)

    async def save_section_with_secrets(
        self,
        name: str,
        value: Mapping[str, Any],
        fresh: Mapping[str, Mapping[str, str]],
        base_revision: int | None,
    ) -> ChangeResult:
        """`save_section` for a section with secrets in groups: `fresh` (group -> field -> clear
        text) goes to the secrets file as `<name>_<group>_<field>`, and the version gets
        references. What the active version no longer names is removed from the file, but only
        a name that was written here (also one of the earlier form `<name>_<field>`)."""
        async with self._lock:
            before = self._versions.active_revision
            if base_revision != before:  # checked first: nothing is written in vain
                return ChangeResult(False, "stale_revision", active=before)
            old = (await self._changes.content(before)).get(name)
            written: dict[str, dict[str, str]] = {}
            try:
                for place, texts in fresh.items():
                    written[place] = await self._secrets.put(f"{name}_{place}", texts)
            except SecretRefused as refused:
                await self._secrets.drop_unused([n for w in written.values() for n in w.values()])
                return ChangeResult(False, refused.code)
            section = dict(value)
            for place, names in written.items():
                section[place] = {**_mapping_of(value.get(place)), **references_to(names)}
            try:
                result = await self._save_section(name, section, base_revision)
            finally:  # after a refusal or an error these are the new ones
                places = set(fresh) | set(_mapping_of(old))
                names = [n for w in written.values() for n in w.values()]
                for place in places:
                    names += own_secrets(old, f"{name}_{place}", place, old=name)
                await self._secrets.drop_unused(names)
            return result

    async def update(
        self, base_revision: int | None, integration_id: str, changes: Mapping[str, object]
    ) -> ChangeResult:
        # before anything is awaited: what is withdrawn from here on, the request cannot mean
        stamp = self.releases.stamp
        async with self._lock:
            return await self._update(base_revision, integration_id, changes, stamp)

    async def _update(
        self,
        base_revision: int | None,
        integration_id: str,
        changes: Mapping[str, object],
        stamp: int,
    ) -> ChangeResult:
        refused = _refused_fields(changes)
        if refused is not None:
            return refused
        versions = self._versions
        before = versions.active_revision
        if base_revision != before:
            return ChangeResult(False, "stale_revision", active=before)
        previous = await self._changes.content(before)
        entry = next(
            (e for e in previous.get("integrations", []) if e.get("id") == integration_id), None
        )
        if entry is None:
            known = self._hooks.running(integration_id)
            return ChangeResult(False, "from_yaml" if known else "not_found")
        refused = self._refused_for(entry, changes)
        if refused is not None:
            return refused
        refused = self._checks.refused_address(previous, entry, changes)
        if refused is not None:
            return refused
        changed = dict(entry)
        fresh: dict[str, str] = {}  # secret field -> new clear text, written only when all is valid
        replaced: list[str] = []  # secret fields the change sets or removes
        if "settings" in changes:
            index = previous["integrations"].index(entry)
            refused = self._checks.change_settings(
                entry, index, changes["settings"], changed, fresh, replaced
            )
            if refused is not None:
                return refused
        _apply_plain_changes(entry, changes, changed)
        refused = self._change_devices(entry, integration_id, changes, changed)
        if refused is not None:
            return refused
        written = await self._write_fresh(integration_id, fresh, changed)
        if isinstance(written, ChangeResult):
            return written
        old = references(entry, replaced)
        try:
            result = await self._apply_change(
                before, previous, changed, changes, integration_id, stamp
            )
        except BaseException:  # a bug or a cancelled call: the new lines must not pile up
            await self._secrets.drop_unused(written.values())
            raise
        if result.ok:  # only now nothing needs the replaced secrets, unless another place does
            await self._secrets.drop_unused(old)
        else:  # the old ones were never touched; the new ones go unless a version still names them
            await self._secrets.drop_unused(written.values())
        return result

    def _refused_for(
        self, entry: Mapping[str, Any], changes: Mapping[str, object]
    ) -> ChangeResult | None:
        """What this entry does not let change: the address of a server target (it only tells
        it apart from a second one at the same server, and the platform set it) and the fixed
        settings of an export target."""
        if "address" in changes and self._connections.is_server_target(entry):
            return ChangeResult(False, "invalid_parameter", field="changes.address")
        patch = changes.get("settings")
        if isinstance(patch, Mapping) and self._hooks.is_export(str(entry.get("plugin"))):
            for name in _FIXED_EXPORT_SETTINGS:
                if name in patch:
                    return ChangeResult(False, "not_changeable", field=f"changes.settings.{name}")
        return None

    def _change_devices(
        self,
        entry: Mapping[str, Any],
        integration_id: str,
        changes: Mapping[str, object],
        changed: dict[str, Any],
    ) -> ChangeResult | None:
        """The display and output settings of the devices into `changed`, or the refusal."""
        if "display" in changes:
            known = set(self._hooks.device_keys(integration_id))
            if not isinstance(changes["display"], Mapping) or set(changes["display"]) - known:
                return ChangeResult(False, "invalid_parameter", field="changes.display")
            self._set_devices(changed, self._with_display(entry, changes["display"]))
        if "outputs" in changes:
            devices = self._with_outputs(entry, integration_id, changes["outputs"])
            if isinstance(devices, ChangeResult):
                return devices
            self._set_devices(changed, devices)
        return None

    async def _write_fresh(
        self, integration_id: str, fresh: Mapping[str, str], changed: dict[str, Any]
    ) -> dict[str, str] | ChangeResult:
        """Write the new clear texts to the secrets file and name them in the settings of
        `changed`; returns the names written by field, or the refusal."""
        if not fresh:
            return {}
        try:
            written = await self._secrets.put(integration_id, fresh)
        except SecretRefused as refused_secret:
            return ChangeResult(False, refused_secret.code)
        changed["settings"] = {**changed["settings"], **references_to(written)}
        return written

    async def _apply_change(
        self,
        before: int | None,
        previous: dict,
        changed: dict[str, Any],
        changes: Mapping[str, object],
        integration_id: str,
        stamp: int,
    ) -> ChangeResult:
        """Activate the content with the changed instance and restart it; undo on a failure."""
        versions = self._versions
        content = dict(previous)
        content["integrations"] = [
            changed if e.get("id") == integration_id else e for e in previous["integrations"]
        ]
        blocks: dict[str, dict] = {}
        if "exports" in changes:
            applied = self._with_exports(content, changes["exports"])
            if isinstance(applied, ChangeResult):
                return applied
            content, blocks = applied
        if set(changes) <= _LIVE:  # nothing to restart: the running instances take it over
            done: list[ChangeResult] = []

            async def apply() -> None:
                done.append(
                    await self._apply_live(
                        before, content, changed, changes, integration_id, blocks, stamp
                    )
                )

            # a cancelled caller must not leave a committed version half taken over
            await see_through(apply())
            return done[0]
        refused = await self._changes.activate(content, before)
        if isinstance(refused, ChangeResult):
            return refused
        added = refused
        clean = self._changes.runs(before)
        try:
            await self._hooks.stop(None, integration_id)  # the resource stays open
        except Exception as error:  # noqa: BLE001
            # whatever failed, the state is undone
            log.error("stopping %s failed: %s", integration_id, type(error).__name__)
            return await self._undo_change(
                before, added, previous, clean, None, integration_id, "stop_failed"
            )
        try:
            state = await self._hooks.start(None, integration_id)
        except Exception as error:  # noqa: BLE001
            # whatever failed, the state is undone
            code = error.code if isinstance(error, LiveStartError) else "start_failed"
            log.error("changing %s failed: %s", integration_id, type(error).__name__)
            return await self._undo_change(
                before, added, previous, clean, None, integration_id, code, stop_first=True
            )
        self._hand_over(blocks)  # only now: a failed start takes the selections back
        self._changes.take_over(added, clean)
        title = changed.get("title")
        if "title" in changes and isinstance(title, str):
            self._hooks.rename(self._hooks.devices_of(integration_id), title)
        return ChangeResult(True, None, state, added, restart_required=versions.restart_required)

    async def _apply_live(
        self,
        before: int | None,
        content: dict,
        changed: Mapping[str, Any],
        changes: Mapping[str, object],
        integration_id: str,
        blocks: Mapping[str, dict],
        stamp: int,
    ) -> ChangeResult:
        """Activate a change the running platform takes over as it is."""
        versions = self._versions
        added = await self._changes.activate(content, before)
        if isinstance(added, ChangeResult):
            return added
        clean = self._changes.runs(before)
        if "display" in changes:
            display = instance_display(changed)["device_display"]
            self._hooks.set_display(integration_id, display)
        self._hand_over(blocks)
        if "outputs" in changes:
            self.releases.end_withdrawals(integration_id, _mapping_of(changes["outputs"]), stamp)
            # no await in between: a discovery during the activation still counts
            self.releases.check()
        self._changes.take_over(added, clean)
        return ChangeResult(True, None, None, added, versions.restart_required)

    def _resource_to_close(self, previous: dict, entry: Mapping, remaining: list) -> str | None:
        """The resource goes with its last instance, and only if this version holds it (a
        resource from the YAML file stays open). It stays too while another instance runs on
        it, one of the YAML file: without it the new version would not be valid."""
        wanted = (entry.get("connection") or {}).get("resource")
        if wanted is None or any(
            (e.get("connection") or {}).get("resource") == wanted for e in remaining
        ):
            return None
        held = {r.get("id") for r in previous.get("resources", [])}
        if wanted not in held:
            return None
        running = self._hooks.resource_instances(str(wanted)) or ()
        if any(instance != entry.get("id") for instance in running):
            return None
        return str(wanted)

    async def _undo_change(
        self,
        before: int | None,
        added: int,
        previous: dict,
        clean: bool,
        resource_id: str | None,
        integration_id: str,
        code: str,
        *,
        stop_first: bool = False,
    ) -> ChangeResult:
        """Activate the content from before the change again and start the instance as it was.
        `stop_first`: a failed restart may have left the instance half registered. After a failed
        stop (`stop_failed`) nothing is started: the instance may still run and a second start
        would collide with it. If the instance cannot be started again, the version is back but
        the result is no `rolled_back`: it says a restart is needed."""
        versions = self._versions
        back = await self._to_go_back_to(previous, added)
        done = await self._changes.save_and_activate(back, added, comment="undo change")
        if not done.ok:
            log.error(
                "%s failed and the version could not be undone (%s)", integration_id, done.code
            )
            return ChangeResult(False, code, revision=added, restart_required=True)
        self.releases.check()  # going back may have unlocked something
        restarted = True
        if code != "stop_failed":
            try:
                if stop_first:
                    await self._hooks.stop(resource_id, integration_id)
                await self._hooks.start(resource_id, integration_id)
            except Exception as error:  # noqa: BLE001 - the version is back; a restart fixes it
                restarted = False
                log.error(
                    "restarting %s after an undo failed: %s", integration_id, type(error).__name__
                )
        assert done.revision is not None  # it is active
        self._changes.take_over(done.revision, clean)
        return ChangeResult(
            False,
            code,
            revision=done.revision,
            restart_required=versions.restart_required or not restarted,
            rolled_back=restarted,
        )

    def _refused(self, result, index: int) -> AddResult:
        issues = self._checks.issues(self._as_typed(item, index) for item in result.issues)
        codes = {item.code for item in result.issues}
        if result.code == "stale_revision":
            return AddResult(False, "stale_revision", active=result.active_revision)
        if codes & _ID_TAKEN:
            return AddResult(False, "id_taken", issues=issues)
        if codes & _PORT_BUSY:
            return AddResult(False, "resource_busy", issues=issues)
        return AddResult(False, result.code, active=result.active_revision, issues=issues)

    @staticmethod
    def _as_typed(item: ConfigIssue, index: int) -> ConfigIssue:
        """Two targets at one broker must not share a status topic. The user typed no such
        topic (and no device brings a broker), so the finding names what they did type: the
        base topic of the new target."""
        if item.code != "duplicate_status_topic":
            return item
        path = ("integrations", index, "settings", "base_topic")
        return ConfigIssue(item.file, path, None, "base_topic_taken")
