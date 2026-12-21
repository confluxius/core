"""Add, change and remove a device while the platform runs: save a configuration version, start,
restart or stop the resource and instance, and undo all of it if that fails.

The configuration is checked as a whole (both stages) before anything is started, by the same
`activate` that the master data uses. Every change runs under one lock."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Protocol

from confluxius.computed_review import Checked, finding_issue
from confluxius.config.secret_store import SecretStore
from confluxius.config.validation import ConfigIssue
from confluxius.config.versions import ConfigVersions, see_through
from confluxius.config_service import Issue, issue_of
from confluxius.connection_addresses import address_key, holder, label
from confluxius.core.endpoints import default_port
from confluxius.core.export_selection import (
    ExportSelection,
    changed_selection,
    new_selection,
    selection_problem,
)
from confluxius.core.outputs import (
    ATTACHED,
    OUTPUT_LAYOUT,
    ControlState,
    OutputId,
    OutputSetting,
    attached_choices,
    keep_stricter,
)
from confluxius.core.readplan import instance_display
from confluxius.i18n import Translator
from confluxius.plugin_api import OutputKind
from confluxius.plugin_api.schema import Field, hidden_fields, validate

log = logging.getLogger(__name__)
_SECRET = "$secret"  # the key of a reference to the secrets file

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
# where Home Assistant says "online" itself, as long as nobody changed it there
_HA_BIRTH_TOPIC = "homeassistant/status"
_OFF_ATTEMPTS = 3  # of saving the master switch as off, while others write in between
_WITHDRAW_ATTEMPTS = 3  # the same for a release that is withdrawn


# connections of a resource the platform sets up for a server target: a slow target does
# not hold up a second one at the same server
SERVER_CONNECTIONS = 2
# what the caller may say about the connection and the resource of a server target
_SERVER_CONNECTION_KEYS = frozenset({"resource", "address"})
_SERVER_RESOURCE_KEYS = frozenset({"id", "kind", "host", "port"})


@dataclass(frozen=True, slots=True)
class ExportAttachment:
    """How the platform connects an export target that is set up in the interface."""

    kind: str  # "broker" or "server"
    adapter: str
    base_topic: str = ""  # the default of the base topic of a broker target
    port: int | None = None  # the default port of a server target


class LiveStartError(Exception):
    """The live start failed; `code` is `resource_busy`, `resource_unavailable`, `start_failed`
    or `not_available` (no plugin host: diagnose mode)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class LiveHooks(Protocol):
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

    def running(self, integration_id: str) -> bool:
        """The platform runs this instance (whatever file it was configured in)."""
        ...

    def devices_of(self, integration_id: str) -> tuple[str, ...]:
        """The devices the instance registered so far."""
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

    def is_export(self, plugin: str) -> bool:
        """Whether this plugin is an export target."""
        ...

    def broker_adapter(self, plugin: str) -> str | None:
        """The adapter of the broker connection a device or service plugin may bring
        with it, or None if it reads no broker."""
        ...

    def multicast_group(self, plugin: str) -> tuple[str, int] | None:
        """Group and port a device plugin declares for the attachment kind `multicast`, or
        None if it has none."""
        ...

    def known_devices(self) -> tuple[str, ...]:
        """The uids of all devices the platform knows, whoever registered them."""
        ...

    def set_export_selection(self, integration_id: str, selection: ExportSelection | None) -> None:
        """Hand the running export instance what its target gets, without a restart."""
        ...

    def resource_users(self, resource_id: str) -> tuple[str, ...] | None:
        """The plugins of the running instances on this resource, from whatever file; None:
        the platform does not run a resource of this id."""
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


@dataclass(frozen=True, slots=True)
class ChangeResult:
    """Outcome of `remove` and `update`. `code` is None, stale_revision, not_found, from_yaml,
    invalid, not_changeable (`field` names it), invalid_parameter (`field`), plugin_unknown,
    secret_store_unavailable, secret_name_invalid, stop_failed or start_failed."""

    ok: bool
    code: str | None
    state: str | None = None  # state of the instance after an update
    revision: int | None = None
    restart_required: bool = False
    active: int | None = None
    issues: tuple[Issue, ...] = ()
    rolled_back: bool = False
    field: str | None = None
    # an off that was not saved: control is off now, a restart would switch it on again
    control_off_unsaved: bool = False


class _SecretRefused(Exception):
    """A secret setting cannot be kept as a secret; the add is refused with this code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _log_late_end(task: asyncio.Task[bool]) -> None:
    """For a task nobody waits for any more: its error is taken, only the type logged."""
    error = None if task.cancelled() else task.exception()
    if error is not None:
        log.warning("a withdrawal left behind failed: %s", type(error).__name__)


def _is_reference(value: object) -> bool:
    return isinstance(value, Mapping) and _SECRET in value


def _endpoint(resource: Mapping[str, Any]) -> tuple[str, object]:
    """Host and port of an HTTP resource; the spelling of a host does not make another one."""
    host = str(resource.get("host") or "").strip().lower().rstrip(".")
    return host, resource.get("port") or default_port("http", False)


def _without_secrets(
    schema: Field, secret: Collection[str], values: Mapping[str, object]
) -> tuple[Field, dict[str, object]]:
    """Schema and values for a check that never looks at a secret: a secret that has a value
    (a text, a reference) only counts as one that is there, and no rule of its text is
    checked against a stand-in."""
    checkable = replace(
        schema,
        fields={
            k: (
                Field(kind="any", required=f.required, visible_when=f.visible_when)
                if k in secret
                else f
            )
            for k, f in schema.fields.items()
        },
    )
    return checkable, {
        k: ("x" if k in secret and v not in ("", None) else v) for k, v in values.items()
    }


def _is_own_name(name: str, owner: str, field: str) -> bool:
    """Whether `name` is one the platform writes for `field` of `owner`: `<owner>_<field>`, with
    `_<n>` after a collision. Only such a name is ever deleted automatically."""
    return re.fullmatch(rf"{re.escape(owner)}_{re.escape(field)}(_\d+)?", name) is not None


def _mapping_of(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _own_secrets(section: object, owner: str, place: str, *, old: str | None = None) -> list[str]:
    """The secrets the group `place` of a section names, if the platform wrote them: under
    `owner`, or under `old`, the owner of names of an earlier form."""
    group = section.get(place) if isinstance(section, Mapping) else None
    if not isinstance(group, Mapping):
        return []
    named = {field: ref.get(_SECRET) for field, ref in group.items() if isinstance(ref, Mapping)}
    owners = [o for o in (owner, old) if o is not None]
    return [
        name
        for field, name in named.items()
        if isinstance(name, str) and any(_is_own_name(name, o, str(field)) for o in owners)
    ]


def _secret_texts(
    patch: Mapping[str, Any], schema: Field, secret: Collection[str]
) -> dict[str, str] | ChangeResult:
    """The new clear texts of the secret fields in a settings patch, or the refusal of a field
    the plugin does not know or of a secret that is no text."""
    for name in patch:
        if name not in schema.fields:
            return ChangeResult(False, "invalid_parameter", field=f"changes.settings.{name}")
    texts: dict[str, str] = {}
    for name, value in patch.items():
        if name in secret and value is not None:
            if not isinstance(value, str) or not value:  # no reference of one's own either
                return ChangeResult(False, "invalid_parameter", field=f"changes.settings.{name}")
            texts[str(name)] = value
    return texts


def _drop_hidden(
    checkable: Field,
    checked: dict[str, Any],
    merged: dict[str, Any],
    patch: Mapping[str, Any],
    secret: Collection[str],
    replaced: list[str],
) -> None:
    """A stored value of a field that is hidden now leaves the settings (and its secret
    reference goes too, once nothing names it); one the patch sets itself stays."""
    for name in hidden_fields(checkable, checked):
        if patch.get(name) is None and name in merged:
            del merged[name]
            del checked[name]
            if name in secret:
                replaced.append(name)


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


def _merge_settings(stored: Mapping[str, object], patch: Mapping[str, object]) -> dict[str, object]:
    """The settings after a partial change: a value replaces the stored one, `None` removes the
    key (the default of the plugin applies again), a key the patch does not name stays."""
    merged = dict(stored)
    for key, value in patch.items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    return merged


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
        # told which withdrawals the user's own saving ends
        self._control = control
        # how an export is connected in the interface; None: it cannot be set up there
        self._export_attachment = export_attachment
        # plugin, instance, new settings, stored ones -> the review; None: nothing to say
        self._reviewer = reviewer
        self._secrets = secrets
        self._secret_settings = secret_settings  # plugin id -> its secret settings; None: unknown
        self._settings_schema = settings_schema  # plugin id -> its settings schema; None: unknown
        self._versions = versions
        self._hooks = hooks
        # the integration entries the platform runs with, from every file (also the ones written
        # by hand): their addresses are taken too. Set by who runs devices.
        self.configured: Callable[[], Iterable[Mapping[str, Any]]] = lambda: ()
        self._settings = settings
        self._translator = translator
        self._lock = asyncio.Lock()  # one add at a time: the second sees the new revision
        # the running withdrawals, each with (instance id, device key)
        self._withdrawals: dict[asyncio.Task[bool], tuple[str, str]] = {}
        self._closed = False

    async def add(
        self,
        base_revision: int | None,
        integration: Mapping[str, object],
        resource: Mapping[str, object] | None,
    ) -> AddResult:
        async with self._lock:
            checked = self._check_target(integration, resource)  # before any secret is written
            if isinstance(checked, AddResult):
                return checked
            integration, resource = checked
            if self._is_server_target(integration):
                refused_settings = await self._refuse_server_settings(base_revision, integration)
                if refused_settings is not None:
                    return refused_settings
            secret = await self._store_password(integration, resource)
            if secret is not None:
                resource = {**(resource or {}), "password": {_SECRET: secret}}
            try:
                integration, kept = await self._store_setting_secrets(integration)
            except _SecretRefused as refused:
                await self._drop_secret(secret)
                return AddResult(False, refused.code)
            # An exception (a cancelled call, a bug) may come after the version was activated: the
            # line then stays, a stray line is harmless and a missing one stops the next start.
            result = await self._add(base_revision, integration, resource)
            # The line goes with a failed add, unless the version that names it is still active
            # (the undo failed): then it is needed.
            if not result.ok and (result.rolled_back or result.revision is None):
                for name in (secret, *kept):
                    await self._drop_secret(name)
            return result

    def _check_target(
        self, integration: Mapping[str, object], resource: Mapping[str, object] | None
    ) -> AddResult | tuple[Mapping[str, object], Mapping[str, object] | None]:
        """The rules of an export target, and of what only a target may bring: the refusal, or
        both entries as they are to be saved. The platform sets the adapter and the status
        topic of the broker connection itself, and completes the selection."""

        def wrong(field: str) -> AddResult:
            return AddResult(False, "invalid_parameter", field=field)

        plugin = str(integration.get("plugin", ""))
        broker = resource is not None and resource.get("kind") == "mqtt"
        if not self._hooks.is_export(plugin):
            if "export_selection" in integration:
                return wrong("integration.export_selection")
            if resource is not None and resource.get("kind") == "multicast":
                return self._check_multicast_device(integration, resource, plugin)
            if not broker:
                return integration, resource
            return self._check_broker_reader(integration, resource, plugin)
        chosen = integration.get("export_selection")
        if chosen is None or selection_problem(chosen) is not None:
            return wrong("integration.export_selection")
        known = tuple(self._hooks.known_devices())
        if set(chosen.get("devices", {})) - set(known):
            return wrong("integration.export_selection.devices")
        attachment = self._export_attachment(plugin)
        if attachment is None:
            return wrong("integration.plugin")
        completed = {**integration, "export_selection": new_selection(chosen, known)}
        if attachment.kind == "server":
            return self._check_server_target(completed, resource, attachment)
        if not broker:
            return wrong("resource")
        return self._check_broker_target(completed, resource, attachment)

    def _uses_multicast_of_plugin(
        self, previous: Mapping[str, Any], integration: Mapping[str, object]
    ) -> bool:
        """False if the connection names an existing multicast resource that is not the
        plugin's (another group or port, or a plugin without a multicast attachment)."""
        connection = integration.get("connection")
        wanted = connection.get("resource") if isinstance(connection, Mapping) else None
        for entry in previous.get("resources", []):
            if entry.get("id") == wanted and entry.get("kind") == "multicast":
                declared = self._hooks.multicast_group(str(integration.get("plugin", "")))
                return declared is not None and (entry.get("group"), entry.get("port")) == declared
        return True

    def _check_multicast_device(
        self, integration: Mapping[str, object], resource: Mapping[str, object], plugin: str
    ) -> AddResult | tuple[Mapping[str, object], Mapping[str, object]]:
        """A device on a multicast group: the group and port are the plugin's, not the
        client's; the connection names the resource. Only `interface` is the client's."""
        declared = self._hooks.multicast_group(plugin)
        connection = integration.get("connection")
        if (
            declared is None
            or not isinstance(connection, Mapping)
            or connection.get("resource") != resource.get("id")
            or (resource.get("group"), resource.get("port")) != declared
        ):
            return AddResult(False, "invalid_parameter", field="resource")
        return integration, resource

    def _check_broker_reader(
        self, integration: Mapping[str, object], resource: Mapping[str, object], plugin: str
    ) -> AddResult | tuple[Mapping[str, object], Mapping[str, object]]:
        """A device that reads a broker: its connection names the resource, which gets the
        adapter. It publishes nothing, so it has no status topic."""
        adapter = self._hooks.broker_adapter(plugin)
        connection = integration.get("connection")
        if (
            adapter is None
            or not isinstance(connection, Mapping)
            or connection.get("resource") != resource.get("id")
        ):
            return AddResult(False, "invalid_parameter", field="resource")
        return integration, {**resource, "adapter": adapter}

    @staticmethod
    def _check_broker_target(
        integration: Mapping[str, object],
        resource: Mapping[str, object],
        attachment: ExportAttachment,
    ) -> AddResult | tuple[Mapping[str, object], Mapping[str, object]]:
        """A target at a broker: its connection names the resource, which gets the adapter and
        the status topic; the topics to send are the selection, not settings."""

        def wrong(field: str) -> AddResult:
            return AddResult(False, "invalid_parameter", field=field)

        connection = integration.get("connection")
        if not isinstance(connection, Mapping) or connection.get("resource") != resource.get("id"):
            return wrong("resource")
        settings = integration.get("settings")
        settings = settings if isinstance(settings, Mapping) else {}
        for name in ("include", "exclude"):
            if name in settings:
                return wrong(f"integration.settings.{name}")
        base_topic = settings.get("base_topic") or attachment.base_topic
        return (
            integration,
            {**resource, "adapter": attachment.adapter, "status_topic": f"{base_topic}/status"},
        )

    def _check_server_target(
        self,
        integration: Mapping[str, object],
        resource: Mapping[str, object] | None,
        attachment: ExportAttachment,
    ) -> AddResult | tuple[Mapping[str, object], Mapping[str, object]]:
        """A target at an HTTP server: its login is among its settings, and everything about
        the connection but the address is the platform's. Settings of fields that do not apply
        are dropped here, before any of them is kept as a secret."""

        def wrong(field: str) -> AddResult:
            return AddResult(False, "invalid_parameter", field=field)

        connection = integration.get("connection")
        if (
            resource is None
            or resource.get("kind") != "http"
            or set(resource) - _SERVER_RESOURCE_KEYS
            or not isinstance(connection, Mapping)
            or set(connection) - _SERVER_CONNECTION_KEYS
            or connection.get("resource") != resource.get("id")
        ):
            return wrong("resource")
        settings = integration.get("settings")
        settings = settings if isinstance(settings, Mapping) else {}
        for name in ("include", "exclude"):
            if name in settings:
                return wrong(f"integration.settings.{name}")
        schema = self._settings_schema(str(integration.get("plugin", "")))
        if schema is None:
            return wrong("integration.plugin")
        hidden = hidden_fields(schema, settings)
        settings = {k: v for k, v in settings.items() if k not in hidden}
        port = resource.get("port")
        return (
            {
                **integration,
                "settings": settings,
                # two targets may share a connection: each is told apart by its own address
                "connection": {
                    "resource": resource.get("id"),
                    "address": str(integration.get("id")),
                },
            },
            {
                **resource,
                "port": attachment.port if port is None else port,
                "adapter": attachment.adapter,
                "connections": SERVER_CONNECTIONS,
            },
        )

    def _is_server_target(self, integration: Mapping[str, object]) -> bool:
        plugin = str(integration.get("plugin", ""))
        if not self._hooks.is_export(plugin):
            return False
        attachment = self._export_attachment(plugin)
        return attachment is not None and attachment.kind == "server"

    async def _refuse_server_settings(
        self, base_revision: int | None, integration: Mapping[str, object]
    ) -> AddResult | None:
        """The settings of a server target as typed, checked before a secret leaves them: with
        a reference in its place the check could not look at it any more. A stale revision or
        a taken id is left to `_add`."""
        active = self._versions.active_revision
        if base_revision != active:
            return None
        entries = (await self._content(active)).get("integrations", [])
        if any(e.get("id") == integration.get("id") for e in entries):
            return None
        schema = self._settings_schema(str(integration.get("plugin", "")))
        _, found = validate(schema, integration.get("settings"))
        if not found:
            return None
        refused = self._invalid_settings(found, len(entries))
        return AddResult(False, "invalid", issues=refused.issues)

    def _server_connection(
        self,
        previous: Mapping[str, Any],
        integration: Mapping[str, object],
        resource: Mapping[str, object],
    ) -> tuple[Mapping[str, object], Mapping[str, object] | None]:
        """Where a new server target connects: a connection the version already has to this
        server, if only server targets use it (then there is no new resource), else the new
        resource, under the next free name."""
        shared = self._shared_resource(previous, resource)
        if shared is not None:
            wanted, resource = shared, None
        else:
            taken = {str(r.get("id")) for r in previous.get("resources", [])}
            asked = wanted = str(resource.get("id"))
            number = 2
            while wanted in taken or self._hooks.resource_users(wanted) is not None:
                wanted, number = f"{asked}_{number}", number + 1
            resource = {**resource, "id": wanted}
        connection = {**integration["connection"], "resource": wanted}
        return {**integration, "connection": connection}, resource

    def _shared_resource(
        self, previous: Mapping[str, Any], wanted: Mapping[str, object]
    ) -> str | None:
        """A resource of the version that a new server target may use as well."""

        def server_target(plugin: object) -> bool:
            found = self._export_attachment(str(plugin))
            return found is not None and found.kind == "server"

        for resource in previous.get("resources", []):
            if (
                resource.get("kind") != "http"
                or _endpoint(resource) != _endpoint(wanted)
                or resource.get("tls")
                or resource.get("username")
                or resource.get("adapter") != wanted.get("adapter")
                or resource.get("connections", 1) < SERVER_CONNECTIONS
            ):
                continue
            resource_id = str(resource.get("id"))
            running = self._hooks.resource_users(resource_id)
            if running is None:
                continue  # the platform does not have it: a new target would find nothing
            saved = [
                e.get("plugin")
                for e in previous.get("integrations", [])
                if (e.get("connection") or {}).get("resource") == resource_id
            ]
            if all(server_target(plugin) for plugin in (*saved, *running)):
                return resource_id
        return None

    async def _store_password(
        self, integration: Mapping[str, object], resource: Mapping[str, object] | None
    ) -> str | None:
        """Put the clear-text password of a new resource into the secrets file; the name of the
        secret, or None if there is nothing to store."""
        password = None if resource is None else resource.get("password")
        if self._secrets is None or not isinstance(password, str) or not password:
            return None
        try:  # a name that is taken (by a line somebody wrote) is never reused
            return await self._secrets.put_new(f"{integration['id']}_password", password)
        except ValueError:
            return None  # an unusable id: the check names it; the clear text is refused there

    async def _store_setting_secrets(
        self, integration: Mapping[str, object]
    ) -> tuple[Mapping[str, object], list[str]]:
        """Put the clear-text secret settings of a new instance (the plugin names them in its
        settings schema) into the secrets file; the integration with references in their place
        and the names that were written."""
        settings = integration.get("settings")
        names = self._secret_settings(str(integration.get("plugin", "")))
        if not isinstance(settings, Mapping) or not settings:
            return integration, []
        if names is None:  # the schema is unknown: a secret could be among the settings
            raise _SecretRefused("plugin_unknown")
        if not names:
            return integration, []
        texts = {
            field: settings[field]
            for field in names
            if isinstance(settings.get(field), str) and settings[field]
        }  # empty, or already a reference: nothing in clear to keep away
        written = await self._put_secrets(str(integration["id"]), texts)
        changed = {**settings, **{field: {_SECRET: name} for field, name in written.items()}}
        return {**integration, "settings": changed}, list(written.values())

    async def _put_secrets(self, integration_id: str, texts: Mapping[str, str]) -> dict[str, str]:
        """Write the clear texts (field -> text) into the secrets file under `<id>_<field>` (a name
        that is taken is never reused); field -> name. A refusal leaves nothing behind."""
        written: dict[str, str] = {}
        for field, value in texts.items():
            try:
                if self._secrets is None:
                    raise _SecretRefused("secret_store_unavailable")
                try:
                    written[field] = await self._secrets.put_new(f"{integration_id}_{field}", value)
                except ValueError:  # e.g. an id so long that the secret name is invalid
                    raise _SecretRefused("secret_name_invalid") from None
                except Exception as error:  # noqa: BLE001 - e.g. the file cannot be written
                    log.error("cannot write a secret: %s", type(error).__name__)
                    raise _SecretRefused("secret_store_unavailable") from None
            except _SecretRefused:
                for done in written.values():  # nothing stays behind, no clear text is kept
                    await self._drop_secret(done)
                raise
        return written

    async def _drop_secret(self, name: str | None) -> None:
        if name is None or self._secrets is None:
            return
        try:
            await self._secrets.remove(name)
        except Exception as error:  # noqa: BLE001 - the add result matters more
            log.error("cannot remove the secret %s: %s", name, type(error).__name__)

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
        clean = versions.loaded_revision == before  # no other change waits for a restart
        previous = await self._content(before)
        issues = self._new_entry_issues(previous, integration)
        if issues:
            return AddResult(False, "invalid", issues=issues)
        if resource is None and not self._uses_multicast_of_plugin(previous, integration):
            return AddResult(False, "invalid_parameter", field="resource")
        if resource is not None and self._is_server_target(integration):
            integration, resource = self._server_connection(previous, integration, resource)
        content = self._with_entry(previous, integration, resource)
        index = len(previous.get("integrations", []))  # of the new entry
        saved = await versions.save_draft(content, before, origin="ui")
        if not saved.ok:
            return self._refused(saved, index)
        done = await versions.activate(saved.revision, before)
        if not done.ok:
            await versions.discard(saved.revision)  # no draft is left behind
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
        if clean:
            versions.loaded_revision = done.revision
            self._hooks.mark_applied(done.revision)
        return AddResult(True, None, state, done.revision, versions.restart_required)

    def _review_new(
        self, previous: Mapping[str, Any], integration: Mapping[str, object]
    ) -> tuple[Issue, ...]:
        """Why the settings of a new instance must not be saved. A taken id is left to
        the configuration check: its values would only look used."""
        integration_id = str(integration.get("id"))
        entries = previous.get("integrations", [])
        if any(e.get("id") == integration_id for e in entries) or self._hooks.running(
            integration_id
        ):
            return ()
        settings = integration.get("settings")
        settings = settings if isinstance(settings, Mapping) else {}
        plugin = str(integration.get("plugin", ""))
        if self._hooks.is_export(plugin):
            # a target is set up in the platform only: a wrong setting is named at its field
            # here, not by a failed start or at the status topic nobody typed
            schema = self._settings_schema(plugin)
            if schema is not None:
                secret = self._secret_settings(plugin) or ()
                _, found = validate(*_without_secrets(schema, secret, settings))
                if found:
                    return self._invalid_settings(found, len(entries)).issues
                reserved = self._reserved_base_topic(plugin, schema, settings, len(entries))
                if reserved:
                    return reserved
        return self._review(plugin, integration_id, settings, None, len(entries))

    def _new_entry_issues(
        self, previous: Mapping[str, Any], integration: Mapping[str, object]
    ) -> tuple[Issue, ...]:
        """Why a new entry must not be saved: its settings, else an address in use."""
        issues = self._review_new(previous, integration)
        if issues:
            return issues
        taken = self._address_taken(previous, integration, len(previous.get("integrations", [])))
        return tuple(issue for issue in (taken,) if issue is not None)

    def _address_taken(
        self, previous: Mapping[str, Any], integration: Mapping[str, Any], index: int
    ) -> Issue | None:
        """A device at a connection and address another device uses already: it would read
        that device a second time. Devices of every file count, the ones of other files too."""
        connection = integration.get("connection")
        if not isinstance(connection, Mapping):
            return None
        saved = list(previous.get("integrations", []))
        ids = {entry.get("id") for entry in saved}
        others = [*saved, *(e for e in self.configured() if e.get("id") not in ids)]
        found = holder(
            others,
            connection.get("resource"),
            connection.get("address"),
            str(integration.get("id")),
        )
        if found is None:
            return None
        path = ("integrations", index, "connection", "address")
        params = {"address": address_key(connection.get("address")), "device": label(found)}
        language = str(self._settings().get("language", "en"))
        return issue_of(
            ConfigIssue("", path, None, "address_taken", params), language, self._translator
        )

    def _reserved_base_topic(
        self, plugin: str, schema: Field, settings: Mapping[str, object], index: int
    ) -> tuple[Issue, ...]:
        """The status topic of a target lies under its base topic, and the platform publishes
        there on its own. It must never be a topic Home Assistant speaks on."""
        attachment = self._export_attachment(plugin)
        if attachment is None or attachment.kind != "broker":
            return ()

        def value_of(name: str) -> object:
            spec = schema.fields.get(name)
            return settings.get(name) or (None if spec is None else spec.default)

        foreign = {_HA_BIRTH_TOPIC, value_of("birth_topic")}
        prefix = value_of("discovery_prefix")
        if prefix:
            foreign.add(f"{prefix}/status")
        if f"{settings.get('base_topic') or attachment.base_topic}/status" not in foreign:
            return ()
        path = ("integrations", index, "settings", "base_topic")
        found = ConfigIssue("", path, None, "base_topic_reserved")
        language = str(self._settings().get("language", "en"))
        return (issue_of(found, language, self._translator),)

    def _review(
        self,
        plugin: str,
        integration_id: str,
        settings: Mapping[str, object],
        stored: Mapping[str, object] | None,
        index: int,
    ) -> tuple[Issue, ...]:
        """The errors a review of the settings finds; hints are no reason to refuse. Only
        a change through the platform is reviewed, never a configuration file."""
        if plugin == "mqtt_device":
            return self._duplicate_keys(settings, index)
        checked = self._reviewer(plugin, integration_id, settings, stored)
        if checked is None:
            return ()
        if checked.schema:
            return self._invalid_settings(checked.schema, index).issues
        language = str(self._settings().get("language", "en"))
        prefix = ("integrations", index, "settings")
        return tuple(
            finding_issue(finding, prefix, language, self._translator) for finding in checked.errors
        )

    def _duplicate_keys(self, settings: Mapping[str, object], index: int) -> tuple[Issue, ...]:
        """The schema cannot say that the keys of a list differ; the plugin would only
        refuse them at its start, after the change is saved."""
        values = settings.get("values")
        entries = values if isinstance(values, list) else []
        keys = [str(v.get("key")) for v in entries if isinstance(v, Mapping)]
        twice = next((key for key in keys if keys.count(key) > 1), None)
        if twice is None:
            return ()
        path = ("integrations", index, "settings", "values")
        found = ConfigIssue("", path, None, "duplicate_value_key", {"value": twice})
        language = str(self._settings().get("language", "en"))
        return (issue_of(found, language, self._translator),)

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
        saved = await versions.save_draft(back, added, origin="ui", comment="undo add")
        done = await versions.activate(saved.revision, added) if saved.ok else saved
        if not done.ok:
            if saved.ok:
                await versions.discard(saved.revision)
            log.error(
                "adding %s failed and the version could not be undone (%s)",
                integration_id,
                done.code,
            )
            return AddResult(False, code, revision=added, restart_required=True)
        self._check_releases()  # going back may have unlocked something
        self._hooks.target_removed(integration_id)
        if clean:
            versions.loaded_revision = done.revision
            self._hooks.mark_applied(done.revision)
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
        return keep_stricter(previous, await self._content(failed))

    async def saved(self, integration_id: str) -> tuple[int | None, dict | None]:
        """The active revision and the entry of the instance in it, None if it has none."""
        revision = self._versions.active_revision
        content = await self._content(revision)
        return revision, next(
            (e for e in content.get("integrations", []) if e.get("id") == integration_id), None
        )

    async def editable_ids(self) -> set[str]:
        """The instances the user may change or remove: those in the active version."""
        content = await self._content(self._versions.active_revision)
        return {str(e.get("id")) for e in content.get("integrations", [])}

    async def details(self, integration_id: str) -> dict | None:
        """What a dialog may show and change of an instance in the active version: the bus address
        and the entity overrides (roles), the settings without any secret, and the names of the
        secret settings that have a value (never the value, never the reference)."""
        revision = self._versions.active_revision
        content = await self._content(revision)
        entry = next(
            (e for e in content.get("integrations", []) if e.get("id") == integration_id), None
        )
        if entry is None:
            return None
        settings, secrets_set = self._shown_settings(entry)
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

    def _shown_settings(self, entry: Mapping[str, object]) -> tuple[dict[str, object], list[str]]:
        """The settings a dialog may see, and the secret fields that hold a value or a reference.
        An unknown schema shows nothing: any field could be a secret."""
        names = self._secret_settings(str(entry.get("plugin", "")))
        stored = entry.get("settings")
        if names is None or not isinstance(stored, Mapping):
            return {}, []
        secret = set(names)
        shown = {
            str(key): value
            for key, value in stored.items()
            if key not in secret and not _is_reference(value)
        }
        # an empty value is no secret that is set
        set_names = sorted(str(k) for k in secret if k in stored and stored[k] not in ("", None))
        return shown, set_names

    async def remove(self, base_revision: int | None, integration_id: str) -> ChangeResult:
        async with self._lock:
            return await self._remove(base_revision, integration_id)

    async def _remove(self, base_revision: int | None, integration_id: str) -> ChangeResult:
        versions = self._versions
        before = versions.active_revision
        if base_revision != before:
            return ChangeResult(False, "stale_revision", active=before)
        previous = await self._content(before)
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
        refused = await self._activate(content, before)
        if isinstance(refused, ChangeResult):
            return refused
        added = refused  # the new revision
        clean = versions.loaded_revision == before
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
        gone = self._wizard_secret(previous, resource_id, integration_id)
        if gone is not None and not self._secret_used(content, gone):
            await self._drop_secret(gone)
        for name in self._setting_secrets(entry):
            if not self._secret_used(content, name):  # another place may still need it
                await self._drop_secret(name)
        if clean:
            versions.loaded_revision = added
            self._hooks.mark_applied(added)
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

    @staticmethod
    def _secret_used(content: Mapping[str, Any], name: str) -> bool:
        """Whether any place of the configuration (an instance, a resource, whatever) names the
        secret by a reference, at any depth."""

        def names(value: object) -> bool:
            if isinstance(value, Mapping):
                return value.get(_SECRET) == name or any(names(v) for v in value.values())
            if isinstance(value, list):
                return any(names(v) for v in value)
            return False

        return names(content)

    def _setting_secrets(self, entry: Mapping[str, Any]) -> list[str]:
        """The secrets an instance names by the references of its secret settings (whatever the
        name is); the caller keeps those another place still names."""
        return self._references(entry, self._secret_settings(str(entry.get("plugin", ""))) or ())

    async def _drop_unused_secrets(self, names: Iterable[str]) -> None:
        """Remove the secrets that the active version does not name (any more)."""
        names = list(names)
        if not names:
            return
        content = await self._content(self._versions.active_revision)
        for name in names:
            if not self._secret_used(content, name):
                await self._drop_secret(name)

    @staticmethod
    def _wizard_secret(
        content: Mapping[str, Any], resource_id: str | None, integration_id: str
    ) -> str | None:
        """The secret of the password of a resource that was closed, if its name is one the wizard
        writes (`<id>_password`, `_<n>` after a collision, with the id of the resource or of the
        instance that added it); any other name is somebody else's and stays."""
        found = next((r for r in content.get("resources", []) if r.get("id") == resource_id), None)
        password = None if found is None else found.get("password")
        if isinstance(password, Mapping) and isinstance(password.get(_SECRET), str):
            name = password[_SECRET]
            for owner in (str(resource_id), integration_id):
                if _is_own_name(name, owner, "password"):
                    return name
        return None

    async def exports(self) -> tuple[int | None, list[dict[str, Any]]]:
        """The active revision and the export targets: those of the active version can be
        changed, the others the platform runs come from the configuration file."""
        revision = self._versions.active_revision
        content = {} if revision is None else await self._content(revision)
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
        applied = self._with_exports(await self._content(before), targets)
        if isinstance(applied, ChangeResult):
            return applied
        content, blocks = applied
        added = await self._activate(content, before)
        if isinstance(added, ChangeResult):
            return added
        clean = versions.loaded_revision == before
        self._hand_over(blocks)
        if clean:
            versions.loaded_revision = added
            self._hooks.mark_applied(added)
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

    async def set_control_active(self, base_revision: int | None, active: bool) -> ChangeResult:
        """The master switch: saved as a version of its own and applied at once, nothing
        restarts. A switch the YAML file holds cannot be changed, in neither direction.

        Switching off takes effect with the call, before anything is awaited, and stays in
        effect even if it cannot be saved. It only tightens, so `base_revision` does not
        hold it back. Only a later change that was saved lifts it: an off its own, an on
        unless another off arrived since it was asked for."""
        control = self._control
        if control is None:  # nobody knows whose the switch is: nothing is saved
            return ChangeResult(False, "control_not_available")
        if control.yaml_owns_switch:
            return ChangeResult(False, "section_owned_by_yaml")
        if not active:
            control.block_off()
        ticket = control.off_ticket  # no await since the call: nothing came in between
        async with self._lock:
            if active:
                result = await self._save_switch(base_revision, True)
            else:
                result = await self._save_off()
            if result.ok:
                control.lift_block(ticket)
        return result

    async def stored_section(self, name: str) -> tuple[int | None, object]:
        """The active revision and what the active version holds under `name` (None if
        nothing): the base of a change with `save_section`."""
        revision = self._versions.active_revision
        return revision, (await self._content(revision)).get(name)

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
        content = {**await self._content(before), name: value}
        added = await self._activate(content, before)
        if isinstance(added, ChangeResult):
            return added
        if versions.loaded_revision == before:  # no other change waits for a restart
            versions.loaded_revision = added
            self._hooks.mark_applied(added)
        return ChangeResult(True, None, None, added, versions.restart_required)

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
            old = (await self._content(before)).get(name)
            written: dict[str, dict[str, str]] = {}
            try:
                for place, texts in fresh.items():
                    written[place] = await self._put_secrets(f"{name}_{place}", texts)
            except _SecretRefused as refused:
                await self._drop_unused_secrets([n for w in written.values() for n in w.values()])
                return ChangeResult(False, refused.code)
            section = dict(value)
            for place, names in written.items():
                references = {field: {_SECRET: secret} for field, secret in names.items()}
                section[place] = {**_mapping_of(value.get(place)), **references}
            try:
                result = await self._save_section(name, section, base_revision)
            finally:  # after a refusal or an error these are the new ones
                places = set(fresh) | set(_mapping_of(old))
                names = [n for w in written.values() for n in w.values()]
                for place in places:
                    names += _own_secrets(old, f"{name}_{place}", place, old=name)
                await self._drop_unused_secrets(names)
            return result

    async def _save_off(self) -> ChangeResult:
        """Save the off on whatever is active now. Some changes are written without the
        lock (master data), so one may get in between."""
        for _ in range(_OFF_ATTEMPTS):
            result = await self._save_switch(self._versions.active_revision, False)
            if result.code != "stale_revision":
                break
        return result if result.ok else replace(result, control_off_unsaved=True)

    async def _save_switch(self, base_revision: int | None, active: bool) -> ChangeResult:
        versions = self._versions
        before = versions.active_revision
        if base_revision != before:
            return ChangeResult(False, "stale_revision", active=before)
        previous = await self._content(before)
        content = {**previous, "control": {**previous.get("control", {}), "active": active}}
        added = await self._activate(content, before)  # the state takes it over on commit
        if isinstance(added, ChangeResult):
            return added
        if versions.loaded_revision == before:  # no other change waits for a restart
            versions.loaded_revision = added
            self._hooks.mark_applied(added)
        return ChangeResult(True, None, None, added, versions.restart_required)

    async def withdraw_outputs(self, instance_id: str, device_key: str) -> bool:
        """Save as withdrawn what is stored as allowed and has vanished from the device, in
        a version that applies at once. True if nothing is left to save. If it cannot be
        saved the outputs stay locked, until the next start."""
        gone: set[OutputId] = set()
        async with self._lock:
            try:
                for _ in range(_WITHDRAW_ATTEMPTS):
                    refused = await self._save_withdrawal(instance_id, device_key, gone)
                    if refused is None:
                        return True
                    reason = refused.code
                    if reason != "stale_revision":
                        break
            except Exception as error:  # noqa: BLE001 - nobody waits who could be told
                reason = type(error).__name__
            if self._control is not None:
                for released in gone:  # a version may have unlocked them meanwhile
                    self._control.lock_again(released)
                self._control.withdraw_absent(self._hooks.present_outputs)
        log.warning(
            "output_withdraw_not_saved: instance %s device %s (%s)",
            instance_id,
            device_key,
            reason,
        )
        return False

    async def _save_withdrawal(
        self, instance_id: str, device_key: str, gone: set[OutputId]
    ) -> ChangeResult | None:
        """One attempt, on content and revision read anew: others write without the lock.
        None if nothing is left to save, else the refusal. `gone` gets what is to be
        withdrawn."""
        versions = self._versions
        before = versions.active_revision
        content = await self._content(before)
        present = self._hooks.present_outputs(instance_id, device_key)  # as it is now
        entries = content.get("integrations", [])
        entry = next((e for e in entries if e.get("id") == instance_id), None)
        if entry is None:
            return None
        devices = entry.get("devices") or {}
        device = devices.get(device_key) or {}
        outputs = dict(device.get("outputs") or {})
        found = self._withdraw_in(outputs, (instance_id, device_key), present, gone)
        if not found:
            return None
        changed = {**entry, "devices": {**devices, device_key: {**device, "outputs": outputs}}}
        content["integrations"] = [changed if e is entry else e for e in entries]
        added = await self._activate(content, before)
        if isinstance(added, ChangeResult):
            return added
        if versions.loaded_revision == before:  # no other change waits for a restart
            versions.loaded_revision = added
            self._hooks.mark_applied(added)
        for output in found:
            log.warning(
                "output_withdrawn: instance %s device %s output %s",
                instance_id,
                device_key,
                output,
            )
        return None

    def _withdraw_in(
        self,
        outputs: dict[str, Any],
        owner: tuple[str, str],
        present: Collection[str] | None,
        gone: set[OutputId],
    ) -> list[str]:
        """Lock the allowed outputs that are gone (or were seen to be gone) in `outputs`; the
        names found, and `gone` gets their ids."""
        found = []
        for output, raw in outputs.items():  # only values change, never the keys
            if not OutputSetting.from_entry(raw).allowed:
                continue
            output_id = (*owner, output)
            setting = None if self._control is None else self._control.setting(output_id)
            # also one that was seen to be gone and is back before this could be saved: a
            # restart must not allow it again
            locked = setting is not None and setting.withdrawn
            if locked or (present is not None and output not in present):
                outputs[output] = {**raw, "allowed": False, "withdrawn": True}
                found.append(output)
                gone.add(output_id)
        return found

    def start_withdrawal(self, instance_id: str, device_key: str) -> None:
        """Run `withdraw_outputs` in the background, once the lock is free."""
        if self._closed:
            log.warning(
                "output_withdraw_not_saved: instance %s device %s (closed)",
                instance_id,
                device_key,
            )
            return
        task = asyncio.create_task(
            self.withdraw_outputs(instance_id, device_key), name=f"withdraw:{instance_id}"
        )
        self._withdrawals[task] = (instance_id, device_key)
        task.add_done_callback(lambda ended: self._withdrawals.pop(ended, None))

    async def close(self, timeout: float) -> None:
        """Take no further withdrawal; wait for those under way, then cancel them. Returns
        within `timeout` seconds: a commit is seen through even when cancelled, and one
        that hangs is left behind."""
        self._closed = True
        running = dict(self._withdrawals)
        if not running:
            return
        _, pending = await asyncio.wait(running, timeout=timeout / 2)
        if not pending:
            return
        for task in pending:
            task.cancel()
            log.warning(
                "output_withdraw_not_saved: instance %s device %s (stopped)", *running[task]
            )
        _, stuck = await asyncio.wait(pending, timeout=timeout / 2)
        for task in stuck:
            task.add_done_callback(_log_late_end)

    def _check_releases(self) -> None:
        """After a version that may have unlocked something: lock again what is known to
        be gone, and save that, as well as what is locked and allowed by the version, also
        if it is back. To be called with no await since the version applied."""
        if self._control is None:
            return
        gone = self._control.withdraw_absent(self._hooks.present_outputs)
        for device in gone | self._control.unsaved_withdrawals():
            self.start_withdrawal(*device)

    async def _stored_switch(
        self, control: ControlState | None
    ) -> tuple[int | None, Mapping[str, Any] | None]:
        """The active revision and its content (None if it cannot be read while control is
        blocked off: that it is off must be shown even now)."""
        while True:  # the state and the revision it is told with belong together
            revision = self._versions.active_revision
            try:
                content = await self._content(revision)
            except Exception as error:
                if control is None or not control.blocked_off:
                    raise
                log.warning("cannot read the stored switch: %s", type(error).__name__)
                content = None
            if revision == self._versions.active_revision:
                return revision, content

    async def control_info(self) -> dict[str, object]:
        """The master switch as it applies right now, where it comes from, whether it can
        be changed here, and the base revision of a change. `unsaved_off`: it is off, and
        the stored configuration does not say so (or cannot be read)."""
        control = self._control
        revision, content = await self._stored_switch(control)
        owned = control is not None and control.yaml_owns_switch
        section = {} if content is None else content.get("control", {})
        # what cannot be read is taken to be in a version, if there is one
        saved = revision is not None if content is None else "active" in section
        if owned:
            source = "yaml"
        else:
            source = "version" if saved else "default"
        return {
            "active": control is not None and control.active,
            "source": source,
            "editable": control is not None and not owned,
            "revision": revision,
            "unsaved_off": control is not None
            and control.blocked_off
            and section.get("active") is not False,
        }

    async def update(
        self, base_revision: int | None, integration_id: str, changes: Mapping[str, object]
    ) -> ChangeResult:
        # before anything is awaited: what is withdrawn from here on, the request cannot mean
        stamp = 0 if self._control is None else self._control.withdrawal_stamp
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
        previous = await self._content(before)
        entry = next(
            (e for e in previous.get("integrations", []) if e.get("id") == integration_id), None
        )
        if entry is None:
            known = self._hooks.running(integration_id)
            return ChangeResult(False, "from_yaml" if known else "not_found")
        refused = self._refused_for(entry, changes)
        if refused is not None:
            return refused
        refused = self._refused_address(previous, entry, changes)
        if refused is not None:
            return refused
        changed = dict(entry)
        fresh: dict[str, str] = {}  # secret field -> new clear text, written only when all is valid
        replaced: list[str] = []  # secret fields the change sets or removes
        if "settings" in changes:
            index = previous["integrations"].index(entry)
            refused = self._change_settings(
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
        old = self._references(entry, replaced)
        try:
            result = await self._apply_change(
                before, previous, changed, changes, integration_id, stamp
            )
        except BaseException:  # a bug or a cancelled call: the new lines must not pile up
            await self._drop_unused_secrets(written.values())
            raise
        if result.ok:  # only now nothing needs the replaced secrets, unless another place does
            await self._drop_unused_secrets(old)
        else:  # the old ones were never touched; the new ones go unless a version still names them
            await self._drop_unused_secrets(written.values())
        return result

    def _refused_address(
        self, previous: Mapping[str, Any], entry: Mapping[str, Any], changes: Mapping[str, object]
    ) -> ChangeResult | None:
        """A new address another device at the connection uses. Only a new address can clash:
        a clash the entry has already stays as it was."""
        if "address" not in changes:
            return None
        connection = {**(entry.get("connection") or {}), "address": changes["address"]}
        index = previous["integrations"].index(entry)
        taken = self._address_taken(previous, {**entry, "connection": connection}, index)
        return None if taken is None else ChangeResult(False, "invalid", issues=(taken,))

    def _refused_for(
        self, entry: Mapping[str, Any], changes: Mapping[str, object]
    ) -> ChangeResult | None:
        """What this entry does not let change: the address of a server target (it only tells
        it apart from a second one at the same server, and the platform set it) and the fixed
        settings of an export target."""
        if "address" in changes and self._is_server_target(entry):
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
            written = await self._put_secrets(integration_id, fresh)
        except _SecretRefused as refused_secret:
            return ChangeResult(False, refused_secret.code)
        changed["settings"] = {
            **changed["settings"],
            **{field: {_SECRET: name} for field, name in written.items()},
        }
        return written

    def _references(self, entry: Mapping[str, Any], fields: Iterable[str]) -> list[str]:
        """The secrets the settings of `entry` name in the given fields, and only those whose name
        the platform writes itself (`<id>_<field>`, `_<n>` after a collision): any other name is
        the user's, or the configuration file's, and is never deleted."""
        settings = entry.get("settings")
        if not isinstance(settings, Mapping):
            return []
        found = []
        for field in fields:
            value = settings.get(field)
            name = value.get(_SECRET) if isinstance(value, Mapping) else None
            if (
                isinstance(name, str)
                and _is_own_name(name, str(entry.get("id")), str(field))
                and name not in found
            ):
                found.append(name)
        return found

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
        refused = await self._activate(content, before)
        if isinstance(refused, ChangeResult):
            return refused
        added = refused
        clean = versions.loaded_revision == before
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
        if clean:
            versions.loaded_revision = added
            self._hooks.mark_applied(added)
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
        added = await self._activate(content, before)
        if isinstance(added, ChangeResult):
            return added
        clean = versions.loaded_revision == before
        if "display" in changes:
            display = instance_display(changed)["device_display"]
            self._hooks.set_display(integration_id, display)
        self._hand_over(blocks)
        if "outputs" in changes:
            self._end_withdrawals(integration_id, changes["outputs"], stamp)
            # no await in between: a discovery during the activation still counts
            self._check_releases()
        if clean:
            versions.loaded_revision = added
            self._hooks.mark_applied(added)
        return ChangeResult(True, None, None, added, versions.restart_required)

    def _end_withdrawals(self, integration_id: str, saved: Mapping[str, Any], stamp: int) -> None:
        """What the user has just saved counts now, not a withdrawal from before the
        request. One from after it stays, and is saved once the lock is free."""
        if self._control is None:
            return
        for device_key, outputs in saved.items():
            kept = False
            for output in outputs:
                output_id = (integration_id, device_key, output)
                self._control.forget_withdrawn(output_id, stamp)
                setting = self._control.setting(output_id)
                kept = kept or (setting is not None and setting.withdrawn)
            if kept:
                self.start_withdrawal(integration_id, device_key)

    def _change_settings(
        self,
        entry: Mapping[str, Any],
        index: int,
        patch: object,
        changed: dict[str, Any],
        fresh: dict[str, str],
        replaced: list[str],
    ) -> ChangeResult | None:
        """Merge the partial change `patch` into the settings of `changed`; None, or the refusal.
        A secret field holds a new text (it goes to `fresh`, to be written once everything is
        valid, and `changed` gets a placeholder) or null (the reference goes); the fields a patch
        sets or removes are listed in `replaced`. The result must be valid for the plugin."""
        if not isinstance(patch, Mapping) or not patch:
            return ChangeResult(False, "invalid_parameter", field="changes.settings")
        plugin = str(entry.get("plugin", ""))
        schema = self._settings_schema(plugin)
        secret = self._secret_settings(plugin)
        if schema is None or secret is None:  # a secret could hide among the fields
            return ChangeResult(False, "plugin_unknown")
        texts = _secret_texts(patch, schema, secret)
        if isinstance(texts, ChangeResult):
            return texts
        stored = entry.get("settings")
        merged = _merge_settings(stored if isinstance(stored, Mapping) else {}, patch)
        # A secret counts as a value, whatever it is (a reference, an old clear text, the new
        # text); no value of one is ever looked at or named here, and no rule of its text (a
        # pattern, a length) is checked against a stand-in: only that a required one is there.
        checkable, checked = _without_secrets(schema, secret, merged)
        # A stored value of a field that does not apply any more (the user typed a place number,
        # the coordinates are hidden) leaves the settings; a hidden field the patch sets itself
        # stays, and the check refuses it.
        _drop_hidden(checkable, checked, merged, patch, secret, replaced)
        _, found = validate(checkable, checked)
        if found:
            return self._invalid_settings(found, index)
        issues = self._review(  # `checked`: never a clear secret
            plugin,
            str(entry.get("id")),
            checked,
            stored if isinstance(stored, Mapping) else {},
            index,
        )
        if issues:
            return ChangeResult(False, "invalid", issues=issues)
        changed["settings"] = {k: ({_SECRET: ""} if k in texts else v) for k, v in merged.items()}
        fresh.update(texts)
        replaced.extend(str(name) for name in patch if name in secret and name not in replaced)
        return None

    def _invalid_settings(self, found, index: int) -> ChangeResult:
        language = str(self._settings().get("language", "en"))
        issues = tuple(
            issue_of(
                ConfigIssue(
                    "", ("integrations", index, "settings", *i.path), None, i.code, i.params
                ),
                language,
                self._translator,
            )
            for i in found
        )
        return ChangeResult(False, "invalid", issues=issues)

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

    async def _activate(self, content: dict, before: int | None) -> int | ChangeResult:
        """Save and activate `content`; the new revision, or the refusal as a ChangeResult."""
        versions = self._versions
        saved = await versions.save_draft(content, before, origin="ui")
        if not saved.ok:
            return self._refused_change(saved)
        done = await versions.activate(saved.revision, before)
        if not done.ok:
            await versions.discard(saved.revision)  # no draft is left behind
            return self._refused_change(done)
        return done.revision

    def _refused_change(self, result) -> ChangeResult:
        language = str(self._settings().get("language", "en"))
        issues = tuple(issue_of(item, language, self._translator) for item in result.issues)
        if result.code == "stale_revision":
            return ChangeResult(False, "stale_revision", active=result.active_revision)
        return ChangeResult(False, result.code, active=result.active_revision, issues=issues)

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
        saved = await versions.save_draft(back, added, origin="ui", comment="undo change")
        done = await versions.activate(saved.revision, added) if saved.ok else saved
        if not done.ok:
            if saved.ok:
                await versions.discard(saved.revision)
            log.error(
                "%s failed and the version could not be undone (%s)", integration_id, done.code
            )
            return ChangeResult(False, code, revision=added, restart_required=True)
        self._check_releases()  # going back may have unlocked something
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
        if clean:
            versions.loaded_revision = done.revision
            self._hooks.mark_applied(done.revision)
        return ChangeResult(
            False,
            code,
            revision=done.revision,
            restart_required=versions.restart_required or not restarted,
            rolled_back=restarted,
        )

    def _refused(self, result, index: int) -> AddResult:
        language = str(self._settings().get("language", "en"))
        found = (self._as_typed(item, index) for item in result.issues)
        issues = tuple(issue_of(item, language, self._translator) for item in found)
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

    async def _content(self, revision: int | None) -> dict:
        if revision is None:
            return {}
        found = await self._versions.get(revision)
        return {} if found is None else dict(found[1])
