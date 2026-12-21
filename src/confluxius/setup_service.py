"""What the device wizard needs besides the port list and passive listening (`system_tools`): the
setup forms of the device plugins, and a connection test.

The test runs the ordinary probe on a throwaway configuration: a temporary directory holds a
configuration file with the one resource and the one integration of the draft and an empty data
directory, so nothing of the running platform (database, states, history) is touched and nothing
is added to its configuration. The port must be one the system lists and no running resource uses."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import tempfile
from collections.abc import Awaitable, Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, contextmanager
from pathlib import Path
from typing import Any

from confluxius.broker_preview import preview
from confluxius.config.validation import ConfigIssue
from confluxius.config_service import issue_of
from confluxius.connection_addresses import taken
from confluxius.core.broker_check import check_broker, generate_client_id
from confluxius.core.broker_listen import Heard, listen_broker
from confluxius.core.clock import Clock, within
from confluxius.core.endpoints import default_port, is_serial_bus
from confluxius.core.netguard import check_target, check_targets
from confluxius.core.session import Session
from confluxius.core.tool_errors import ToolError
from confluxius.core.transport import DatagramTransport, Transport
from confluxius.i18n import Translator, description_text, value_texts
from confluxius.platform.base import PlatformServices
from confluxius.plugin_api import (
    TARGET_PROBLEMS,
    BrokerProtocol,
    BrokerSettings,
    Connection,
    Credentials,
    EntityDescription,
    EntityType,
    ExportIntegration,
    PluginKind,
    Secret,
)
from confluxius.plugin_api.schema import Field, hidden_fields, validate
from confluxius.plugin_api.setup import Attachment, check_setup
from confluxius.plugin_api.setup import Heard as Sender
from confluxius.plugins.discovery import Candidate
from confluxius.plugins.profile_check import (
    needs_confirmation,
    profile_check_block,
    record_entry,
    record_for,
)
from confluxius.plugins.raw_values import raw_values_block
from confluxius.probe import EXIT_COMMUNICATION, probe_instance
from confluxius.transports.multicast import MulticastTransport
from confluxius.transports.resolver import FixedAddresses
from confluxius.transports.tcp import TcpTransport

__all__ = ["ProbePlatform", "SetupService", "ToolError"]

log = logging.getLogger(__name__)

TEST_SECONDS = 10.0  # how long a stream device may take for its first telegram
TEST_TOTAL_SECONDS = 60.0
PROBE_RESOURCE = "probe_resource"
PROBE_INSTANCE = "probe_device"
RESOURCE_KEYS = frozenset(
    {"kind", "device", "adapter", "baudrate", "bytesize", "parity", "stopbits"}
)
LOCAL_KINDS = frozenset({"serial", "serial_stream"})
NETWORK_KEYS = frozenset({"kind", "host", "port", "tls", "username", "password"})
# a tcp connection as typed in the wizard (with the key of the mode) and as it is stored
TCP_DRAFT_KEYS = frozenset({"kind", "host", "port", "mode", "id"})
TCP_RESOURCE_KEYS = frozenset({"kind", "host", "port", "adapter", "serial_bus", "id"})
PROBE_RESPONSE_SECONDS = 5.0
# what the throwaway configuration takes over of a running connection it borrows: the line and its
# limits, never a login (the borrowed session has logged in already)
LENT_KEYS = frozenset(
    {
        *RESOURCE_KEYS,
        *TCP_RESOURCE_KEYS,
        "response_timeout_seconds",
        "frame_gap_seconds",
        "max_requests",
        "contiguous_max_requests",
        "queue_timeout_seconds",
    }
)
# the broker of an export target, as the platform sets it up (no TLS yet)
BROKER_KEYS = frozenset({"kind", "host", "port", "username", "password"})
BROKER_KEEPALIVE = 30
LISTEN_SECONDS = 10.0
MAX_SENDERS = 50  # what one listening reports; more is `truncated`
MULTICAST_LISTEN_SECONDS = 5.0  # how long the wizard listens for meters on a multicast group
MAX_FILTER = 256
# the broker a device reads from: there is no wizard declaration to say it
_READER_BROKER = Attachment(kinds=("broker",), adapter="mqtt", default_port=1883)
# the server of an export target: the login is among the plugin's settings, there is no TLS
SERVER_KEYS = frozenset({"kind", "host", "port"})
# selected in the platform after the target exists, never typed into the wizard
PLATFORM_SETTINGS = frozenset({"include", "exclude"})
# what a plugin's `describe()` reports as `last_error`, by what the person setting up can do
PROBLEMS = {
    "auth_required": "auth_required",
    "solar_api_disabled": "solar_api_disabled",
    "auth_failed": "auth_failed",
    "response_timeout": "timeout",
    "queue_timeout": "timeout",
    "overdue": "timeout",
    "resource_unavailable": "unreachable",
    "connection_closed": "unreachable",
    "closed": "unreachable",
    "device_exception": "not_a_device",
    "frame_error": "not_a_device",
    "response_too_large": "not_a_device",
}
# what a data service (OpenWeatherMap, Forecast.Solar) tells through `describe()`; any other code is
# `service_unavailable` (no answer, an error status, an answer that is no forecast)
SERVICE_PROBLEMS = {
    "unauthorized": "unauthorized",
    "location_not_found": "location_not_found",
    "location_required": "location_required",
    "appid_required": "appid_required",
    "location_invalid": "location_invalid",
    "rate_limited": "rate_limited",
}
MAX_TEXT = 300


def _checks_target(cls: type) -> bool:
    """Whether an export plugin replaced the connection test of `ExportIntegration`."""
    own = getattr(cls.check_target, "__func__", None)
    return own is not ExportIntegration.check_target.__func__


def _entity_row(
    point: str, outcome: Mapping[str, Any], entity: Any, suggested_role: str | None
) -> dict[str, Any]:
    """One value of a test with what the profile (`entity`, if it describes it) and the plugin
    say about its unit and role."""
    return {
        "point": point,
        "value": outcome.get("value"),
        "quality": outcome.get("quality"),
        "unit": entity.unit if entity is not None else None,
        "entity_type": str(entity.entity_type) if entity is not None else None,
        "role_default": entity.role if entity is not None and entity.role != "none" else None,
        "role_suggested": suggested_role,
    }


def _published(body: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """The values an instance published itself in the probe (a service); malformed ones are
    left out."""
    published = body.get("published")
    if not isinstance(published, Mapping):
        return {}
    return {
        point: outcome
        for point, outcome in published.items()
        if isinstance(point, str) and isinstance(outcome, Mapping)
    }


def _registered(body: Mapping[str, Any]) -> dict[str, Any] | None:
    """Model and firmware a plugin without a profile told through its device record, in the
    shape of an identification without checks; None when it told neither."""
    told = body.get("registered")
    if not isinstance(told, Mapping):
        return None
    model, firmware = told.get("model"), told.get("firmware")
    if not (isinstance(model, str) and isinstance(firmware, str)) or not (model or firmware):
        return None
    return {
        "model": model,
        "firmware": firmware,
        "serial": "",
        "checks": [],
        "suggestions": [],
        "firmware_unchecked": [],
    }


def _every_of(netcheck: Callable[..., Awaitable[str]]) -> Callable[..., Awaitable[list[str]]]:
    """A check of one address as a check of every address (a check put in for tests)."""

    async def every(host: str, port: int, **options: Any) -> list[str]:
        return [await netcheck(host, port, **options)]

    return every


def _discovered_entities(body: Mapping[str, Any]) -> dict[str, EntityDescription]:
    """The descriptions the probe found in the discovery of a plugin without a profile; a
    malformed one is left out (its value is then called by its key)."""
    found: dict[str, EntityDescription] = {}
    for item in body.get("described") or ():
        try:
            entity = EntityDescription(
                point=item["point"],
                name=item["name"],
                entity_type=EntityType(item["entity_type"]),
                measurement_class=item["measurement_class"],
                unit=item["unit"],
                role=item["role"],
                name_params=item["name_params"],
            )
        except (KeyError, TypeError, ValueError):
            continue
        found[entity.point] = entity
    return found


def _named_row(
    row: dict[str, Any], entity: Any, translator: Translator, plugin: str, language: str
) -> dict[str, Any]:
    """A value of a test with its name and the texts of its codes in `language`; a point the
    profile does not describe is called by its key."""
    if entity is None:
        return {**row, "name_text": row["point"], "value_texts": {}}
    name = description_text(translator, plugin, entity.name, language, entity.name_params_map)
    texts = value_texts(translator, plugin, row["point"], language)
    return {**row, "name_text": name, "value_texts": texts}


def named_values(
    answer: dict[str, Any],
    profile: Any,
    translator: Translator,
    plugin: str,
    language: str,
    discovered: Mapping[str, EntityDescription] | None = None,
) -> dict[str, Any]:
    """A test answer whose values (and the rows of its profile check) carry their names and the
    texts of their codes in `language`, as the profile describes them; without a profile, as the
    plugin's discovery (`discovered`) did."""
    points = profile.points if profile is not None else {}
    found = discovered or {}

    def entity_of(point: str) -> Any:
        if profile is not None:
            return getattr(points.get(point), "entity", None)
        return found.get(point)

    def named(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            _named_row(row, entity_of(row["point"]), translator, plugin, language) for row in rows
        ]

    result = {**answer, "entities": named(answer["entities"])}
    check = answer.get("profile_check")
    if check is not None:
        result["profile_check"] = {**check, "points": named(check["points"])}
    return result


def _chosen_variant(profile: Any, name: str | None) -> Any:
    """The variant a test named; the only one of a profile that has one; else None."""
    if profile is None:
        return None
    if name:
        return profile.variants.get(name)
    return next(iter(profile.variants.values())) if len(profile.variants) == 1 else None


def _problem(body: Mapping[str, Any], candidate: Candidate) -> str:
    """Why a test failed, as the wizard tells it."""
    last = (body.get("device") or {}).get("last_error")
    if candidate.manifest.kind == PluginKind.SERVICE.value:
        # an internet service: the texts about an address, a port or a device do not fit
        return SERVICE_PROBLEMS.get(str(last), "service_unavailable")
    items = body.get("items") or []
    if last is None:
        # a plugin with a profile tells nothing itself: its read groups carry the error code
        last = next((item["error"] for item in items if item.get("error")), None)
    return PROBLEMS.get(str(last), "unreachable" if not items else "not_a_device")


def _resource_id(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_TEXT:
        raise ToolError("invalid_parameter")
    return value


def _refused_all(body: Mapping[str, Any]) -> bool:
    """Every group ran without a value, and the device refused registers (a request came back
    empty): no timeout, no device of this kind."""
    items = body.get("items") or []
    return bool(items) and any(
        request.get("result") == "empty" for item in items for request in item.get("requests") or []
    )


def _fits(candidate: Candidate, entry: Mapping[str, Any]) -> bool:
    """Whether a running device's connection suits the plugin: a tcp connection with the
    adapter and serial bus of one of its tcp ways, or a serial bus with its serial adapter."""
    wizard = getattr(candidate.plugin_class, "wizard", None)
    attachment = None if wizard is None else wizard.attachment
    if attachment is None:
        return False
    adapter = entry.get("adapter")
    if entry.get("kind") == "serial":
        return "serial" in attachment.kinds and adapter == attachment.adapter
    if entry.get("kind") != "tcp" or "tcp" not in attachment.kinds:
        return False
    serial_bus = entry.get("serial_bus")
    if serial_bus is None:  # the engine's rule: RTU frames mean a serial bus
        serial_bus = adapter == "modbus_rtu"
    return any(m.adapter == adapter and m.serial_bus == serial_bus for m in attachment.tcp_modes)


def _add_choices(draft: Mapping[str, Any], extras: dict[str, Any]) -> None:
    """Profile, variant and address of a wizard draft, checked, into the extras."""
    for key in ("profile", "variant"):
        if key in draft:
            if not isinstance(draft[key], str):
                raise ToolError("invalid_parameter")
            extras[key] = draft[key]
    if "address" in draft:
        address = draft["address"]
        if isinstance(address, bool) or not isinstance(address, str | int):
            raise ToolError("invalid_parameter")
        extras["connection"]["address"] = address


class ProbePlatform(PlatformServices):
    """The running platform with other directories: used for the throwaway probe."""

    def __init__(self, base: PlatformServices, config_dir: Path, data_dir: Path) -> None:
        self.name = base.name
        self._base = base
        self._config_dir = config_dir
        self._data_dir = data_dir

    @property
    def config_dir(self) -> Path:
        return self._config_dir

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    @property
    def backup_dir(self) -> Path:
        return self._data_dir.parent / f"{self._data_dir.name}-backups"

    @property
    def creates_backup_dir(self) -> bool:
        return False  # a probe backs nothing up

    def log_file(self) -> Path | None:
        return self._base.log_file()

    def install_stop_handler(self, loop, callback) -> None:
        return None

    def protect_secret_file(self, path: Path) -> None:
        self._base.protect_secret_file(path)

    def time_is_synchronized(self) -> bool | None:
        return self._base.time_is_synchronized()


class SetupService:
    def __init__(
        self,
        *,
        candidates: Callable[[], list[Candidate]],
        ports: Callable[[], Awaitable[list[dict[str, Any]]]],
        settings: Callable[[], Mapping[str, Any]],
        clock: Clock,
        platform: PlatformServices,
        translator: Translator,
        listening: Callable[[], bool] = lambda: False,
        prober: Callable[..., Awaitable[tuple[int, dict]]] = probe_instance,
        netcheck: Callable[..., Awaitable[str]] = check_target,
        own_ports: Callable[[], Collection[int]] = lambda: (),
        # the entries of the configured resources; the wizard lists the tcp ones to reuse them
        resources: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
        # adapter name, settings -> the protocol of a broker connection; None: no adapter
        broker: Callable[[str, BrokerSettings], BrokerProtocol] | None = None,
        # adapter name, checked address, port, typed host -> a connection of its own for one
        # test, closed on leaving; None: no such test
        server: Callable[[str, str, int, str], AbstractAsyncContextManager[Connection]]
        | None = None,
    ) -> None:
        # resource id -> the session of that open resource, which a test of a second device at
        # the same connection borrows; None: not open (or no such resource). Set by who runs
        # devices.
        self.lend: Callable[[str], Session | None] = lambda resource_id: None
        # the integration entries the platform runs with (every file); set by who runs devices
        self.configured: Callable[[], Iterable[Mapping[str, Any]]] = lambda: ()
        # instance id -> a new connection to the broker of a running device that reads
        # one: transport, protocol, whether it logs in. Set by who runs devices.
        self.dial_broker: Callable[[str], tuple[Transport, BrokerProtocol, bool] | None] = (
            lambda instance: None
        )
        self._broker = broker
        self._server = server
        # group, port, interface -> a receiver of its own for one listening; it only receives
        # and shares the port, so a running resource is not disturbed (tests set it)
        self._multicast: Callable[[str, int, str], DatagramTransport] = MulticastTransport
        self._candidates = candidates
        self._ports = ports
        self._settings = settings
        self._clock = clock
        self._platform = platform
        self._translator = translator
        self._listening = listening
        self._prober = prober
        self._netcheck = netcheck
        # a broker: every checked address, tried in turn; a check put in for tests stays the one
        self._netcheck_all = check_targets if netcheck is check_target else _every_of(netcheck)
        self._own_ports = own_ports
        # the addresses of this machine; None: the platform asks the system (tests set it)
        self._local_addresses: Callable[[], Collection[str]] | None = None
        self._resources = resources
        self._testing = False
        self._reported: set[str] = set()  # faulty declarations already logged

    @property
    def testing(self) -> bool:
        return self._testing

    def resources(self) -> list[dict[str, Any]]:
        """The tcp resources of the configuration, as far as the wizard compares them: a second
        device behind the same adapter uses the resource that is there. No login, nothing else."""
        if self._resources is None:
            return []
        return [
            {
                "id": entry["id"],
                "host": entry["host"],
                "port": entry.get("port") or default_port("tcp", False),
                "adapter": entry["adapter"],
                "serial_bus": is_serial_bus(entry),
            }
            for entry in self._resources()
            if entry.get("kind") == "tcp"
        ]

    def taken_addresses(self, resource_id: str) -> list[dict[str, str]]:
        """The addresses the devices at a connection use, with the id and title of each device:
        the wizard refuses a second device at one of them."""
        return taken(self.configured(), resource_id)

    def http_resources(self) -> list[dict[str, Any]]:
        """The http resources, as far as the wizard compares them: a second device of the same
        address (a second meter of one data logger) uses the resource that is there. No login."""
        if self._resources is None:
            return []
        return [
            {
                "id": entry["id"],
                "host": entry["host"],
                "port": entry.get("port") or default_port("http", bool(entry.get("tls"))),
                "adapter": entry["adapter"],
                "tls": bool(entry.get("tls")),
            }
            for entry in self._resources()
            if entry.get("kind") == "http"
        ]

    def multicast_resources(self) -> list[dict[str, Any]]:
        """The multicast resources, as far as the wizard compares them: a second meter on the
        same group and port uses the resource that is there."""
        if self._resources is None:
            return []
        return [
            {
                "id": entry["id"],
                "group": str(entry.get("group", "")),
                "port": int(entry.get("port") or 0),
                "interface": str(entry.get("interface", "")),
            }
            for entry in self._resources()
            if entry.get("kind") == "multicast"
        ]

    # --- the forms ---------------------------------------------------------------------------

    def plugins(self, language: str, kind: str = "") -> list[dict[str, Any]]:
        """The forms of the plugins the wizard offers: devices and services, or with
        `kind="export"` the export targets, which have a page of their own."""
        wanted = (
            (PluginKind.EXPORT.value,)
            if kind == PluginKind.EXPORT.value
            else (PluginKind.DEVICE.value, PluginKind.SERVICE.value)
        )
        found = []
        for candidate in self._candidates():
            manifest = candidate.manifest
            cls = candidate.plugin_class
            if (
                manifest is None
                or cls is None
                or not candidate.accepted
                or manifest.kind not in wanted
            ):
                continue
            wizard = self._offered(manifest.id, cls, len(candidate.profiles))
            if wizard is None:
                continue
            namespace = f"plugin.{manifest.id}"
            steps = self._form_steps(cls, namespace, language)
            found.append(
                {
                    "id": manifest.id,
                    "kind": manifest.kind,
                    "category": manifest.category,
                    "description": self._text(namespace, manifest.description_key, language),
                    "setup": self._setup(wizard, namespace, language),
                    "name": self._text(namespace, manifest.name_key, language),
                    "form": steps,
                    "suggested_roles": dict(getattr(cls, "suggested_roles", {})),
                    "profiles": [
                        self._profile_shown(profile, namespace, language)
                        for profile in candidate.profiles
                    ],
                }
            )
        return sorted(found, key=lambda item: item["id"])

    def _offered(self, plugin_id: str, cls: type, profile_count: int) -> Any:
        """The setup declaration of a plugin the wizard offers; None for one it does not offer
        (none declared, or one with problems, which are logged once)."""
        wizard = getattr(cls, "wizard", None)
        if wizard is None:
            return None  # not offered in the wizard
        problems = check_setup(wizard, getattr(cls, "form", None), cls.kind, profile_count)
        if not problems and "server" in wizard.attachment.kinds and not _checks_target(cls):
            problems = ["a server attachment needs check_target"]
        if not problems:
            return wizard
        if plugin_id not in self._reported:
            self._reported.add(plugin_id)
            log.warning(
                "plugin %s is not offered in the wizard: %s",
                plugin_id,
                "; ".join(problems),
            )
        return None

    def _form_steps(self, cls: type, namespace: str, language: str) -> list[dict[str, Any]]:
        """The steps of the plugin's own form with their texts and known fields."""
        schema = cls.settings_schema
        form = getattr(cls, "form", None)
        steps = []
        if form is not None:
            for step in form.steps:
                steps.append(
                    {
                        "key": step.key,
                        "title": self._text(namespace, step.title_key, language),
                        "fields": [
                            self._field(name, schema.fields[name], namespace, language)
                            for name in step.fields
                            if name in schema.fields
                        ],
                    }
                )
        return steps

    def _setup(self, wizard, namespace: str, language: str) -> dict[str, Any]:
        attachment = wizard.attachment
        group = attachment.multicast
        return {
            "attachment": {
                **(
                    {"multicast": {"group": group.group, "port": group.port}}
                    if group is not None
                    else {}
                ),
                "kinds": list(attachment.kinds),
                "adapter": attachment.adapter,
                "defaults": dict(attachment.defaults),
                "shared": attachment.shared,
                "default_port": attachment.default_port,
                "tls": attachment.tls,
                "auth": attachment.auth,
                "tcp_modes": [
                    {
                        "key": mode.key,
                        "adapter": mode.adapter,
                        "serial_bus": mode.serial_bus,
                        "label": self._text(namespace, mode.label_key, language),
                        "default_port": mode.default_port,
                    }
                    for mode in attachment.tcp_modes
                ],
                "presets": [
                    {
                        "key": preset.key,
                        "label": self._text(namespace, preset.label_key, language),
                        "host": preset.host,
                        "port": preset.port,
                        "tls": preset.tls,
                    }
                    for preset in attachment.presets
                ],
            },
            "steps": list(wizard.steps),
        }

    @staticmethod
    def _profile(profile) -> dict[str, Any]:
        return {
            "key": profile.key,
            "manufacturer": profile.manufacturer,
            "model": profile.model,
            "verification": profile.verification.value,
            # a device that produces solar power (an inverter) may be silent at night
            "produces_pv": any(
                point.entity is not None and point.entity.role == "pv_production"
                for point in profile.points.values()
            ),
            "variants": [
                {"name": name, "defaults": dict(variant.setup.defaults)}
                for name, variant in profile.variants.items()
            ],
        }

    def _profile_shown(self, profile, namespace: str, language: str) -> dict[str, Any]:
        """A profile as the wizard lists it: its data and the texts of the plugin for it
        (`profile.<key>.name|hint|group`). Without a name it is called by manufacturer and model;
        a missing hint or group is empty."""
        shown = self._profile(profile)

        def text(part: str) -> str:
            key = f"profile.{profile.key}.{part}"
            found = self._text(namespace, key, language)
            return "" if found == f"{namespace}.{key}" else found  # a missing text is its key

        shown["title"] = text("name") or f"{profile.manufacturer} {profile.model}"
        shown["hint"] = text("hint")
        shown["group"] = text("group")
        return shown

    def _text(self, namespace: str, key: str, language: str) -> str:
        if not key:
            return ""
        return self._translator.translate(f"{namespace}.{key}", language)

    def _field(self, name: str, spec: Field, namespace: str, language: str) -> dict[str, Any]:
        shown: dict[str, Any] = {
            "name": name,
            "kind": spec.kind,
            "required": spec.required,
            "default": spec.default,
            "minimum": spec.minimum,
            "maximum": spec.maximum,
            "choices": list(spec.choices),
            "choice_labels": {
                value: self._text(namespace, key, language)
                for value, key in spec.option_keys.items()
            },
            "label": self._text(namespace, spec.label_key, language),
            "help": self._text(namespace, spec.help_key, language),
            "secret": spec.secret,
            "visible_when": None if spec.visible_when is None else dict(spec.visible_when),
        }
        if spec.kind == "object":
            shown["fields"] = [
                self._field(n, f, namespace, language) for n, f in spec.fields.items()
            ]
        if spec.kind == "list" and spec.item is not None:
            shown["item"] = self._field("item", spec.item, namespace, language)
        return shown

    # --- the test ----------------------------------------------------------------------------

    def _net_options(self) -> dict[str, Any]:
        """What the address check needs to know about this platform itself."""
        options: dict[str, Any] = {"own_ports": set(self._own_ports())}
        if self._local_addresses is not None:
            options["local_addresses"] = self._local_addresses
        return options

    async def test(self, draft: Mapping[str, Any], language: str = "en") -> dict[str, Any]:
        with self._alone():
            return await self._test(draft, language)

    @contextmanager
    def _alone(self) -> Iterator[None]:
        """One connection test or listening at a time."""
        if self._testing or self._listening():
            raise ToolError("setup_busy")
        self._testing = True
        try:
            yield
        finally:
            self._testing = False

    # --- the broker a device reads from --------------------------------------------------

    async def broker_test(self, draft: Mapping[str, Any]) -> dict[str, Any]:
        """Log in at a typed broker and leave again."""
        if set(draft) != {"resource"}:
            raise ToolError("invalid_parameter")
        with self._alone():
            addresses, port, protocol, login = await self._broker_login(
                _READER_BROKER, draft["resource"]
            )
            problem = await check_broker(
                self._broker_transport(addresses, port),
                protocol,
                self._clock,
                PROBE_RESPONSE_SECONDS,
                had_credentials=login,
            )
        return {"ok": problem is None, "problem": problem}

    async def broker_topics(self, draft: Mapping[str, Any]) -> dict[str, Any]:
        """What arrives on a topic filter: at a typed broker, or at that of a device that
        runs. Nothing is published and nothing is kept."""
        if set(draft) not in ({"filter", "resource"}, {"filter", "id"}):
            raise ToolError("invalid_parameter")
        topic_filter = draft["filter"]
        if not isinstance(topic_filter, str) or not 0 < len(topic_filter) <= MAX_FILTER:
            raise ToolError("invalid_filter")
        with self._alone():
            if "id" in draft:
                heard = await self._heard_by(draft["id"], topic_filter)
            else:
                heard = await self._heard_at(draft["resource"], topic_filter)
        return {
            "ok": heard.problem is None,
            "problem": heard.problem,
            "topics": preview(heard.messages),
            "truncated": heard.truncated,
        }

    async def _heard_by(self, instance: object, topic_filter: str) -> Heard:
        try:
            dialed = self.dial_broker(instance) if isinstance(instance, str) else None
        except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
            log.error("broker listen: no connection: %s", type(error).__name__)
            raise ToolError("test_failed") from None
        if dialed is None:
            raise ToolError("not_found")
        return await self._listen(*dialed, topic_filter)

    async def _heard_at(self, resource: object, topic_filter: str) -> Heard:
        addresses, port, protocol, login = await self._broker_login(_READER_BROKER, resource)
        transport = self._broker_transport(addresses, port)
        return await self._listen(transport, protocol, login, topic_filter)

    async def _listen(
        self, transport: Transport, protocol: BrokerProtocol, login: bool, topic_filter: str
    ) -> Heard:
        if not protocol.valid_filter(topic_filter):
            raise ToolError("invalid_filter")
        return await listen_broker(
            transport,
            protocol,
            self._clock,
            topic_filter,
            LISTEN_SECONDS,
            had_credentials=login,
        )

    # --- the meters on a multicast group -----------------------------------------------------

    async def multicast_listen(self, draft: Mapping[str, Any]) -> dict[str, Any]:
        """Who sends on the multicast group of a plugin: each sender the plugin recognizes,
        once, with the device that already uses its address. Nothing is sent or kept."""
        wanted = draft.get("plugin")
        if set(draft) != {"plugin"} or not isinstance(wanted, str):
            raise ToolError("invalid_parameter")
        candidate = self._device_candidate(wanted)
        group, port, identify = self._multicast_of(candidate)
        with self._alone():
            interface = self._multicast_interface(group, port)
            heard, senders = await self._hear(group, port, interface, identify)
        taken_by = {item["address"]: item["title"] for item in self._multicast_taken(group, port)}
        items = [
            {
                "address": address,
                "label": sender.label,
                "summary": sender.summary,
                "taken_by": taken_by.get(address, ""),
            }
            for address, sender in sorted(senders.items())[:MAX_SENDERS]
        ]
        return {"items": items, "heard": heard, "truncated": len(senders) > MAX_SENDERS}

    def _device_candidate(self, plugin_id: str) -> Candidate:
        known = {c.manifest.id: c for c in self._candidates() if c.manifest and c.accepted}
        candidate = known.get(plugin_id)
        if candidate is None or candidate.manifest.kind not in (
            PluginKind.DEVICE.value,
            PluginKind.SERVICE.value,
        ):
            raise ToolError("unknown_plugin")
        return candidate

    @staticmethod
    def _multicast_of(candidate: Candidate) -> tuple[str, int, Callable[[bytes], Sender | None]]:
        """Group, port and `identify` of a plugin that sets up a multicast device."""
        wizard = getattr(candidate.plugin_class, "wizard", None)
        attachment = None if wizard is None else wizard.attachment
        if (
            attachment is None
            or attachment.multicast is None
            or "multicast" not in attachment.kinds
            or wizard.identify is None
        ):
            raise ToolError("invalid_parameter")
        return attachment.multicast.group, attachment.multicast.port, wizard.identify

    async def _hear(
        self,
        group: str,
        port: int,
        interface: str,
        identify: Callable[[bytes], Sender | None],
    ) -> tuple[int, dict[str, Sender]]:
        """Listen for MULTICAST_LISTEN_SECONDS; the number of datagrams and the senders (the
        latest of each address; one more than MAX_SENDERS at most, which says that there are
        more). The datagrams themselves are never logged."""
        transport = self._multicast(group, port, interface)
        try:
            await transport.open()
        except OSError as error:
            log.error("multicast listen: cannot open the socket: errno %s", error.errno)
            raise ToolError("test_failed") from None
        senders: dict[str, Sender] = {}
        heard = 0
        end = self._clock.monotonic() + MULTICAST_LISTEN_SECONDS
        try:
            while (left := end - self._clock.monotonic()) > 0:
                try:
                    datagram = await transport.receive(left)
                except OSError as error:
                    log.error("multicast listen: receiving failed: errno %s", error.errno)
                    raise ToolError("test_failed") from None
                if datagram is None:
                    continue
                heard += 1
                try:
                    sender = identify(datagram)
                except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
                    log.debug("multicast listen: identify failed: %s", type(error).__name__)
                    continue
                if sender is not None and (
                    sender.address in senders or len(senders) <= MAX_SENDERS
                ):
                    senders[sender.address] = sender
        finally:
            await transport.close(1.0)
        return heard, senders

    def _multicast_on(self, group: str, port: int) -> list[dict[str, Any]]:
        """The multicast resources on this group and port, whatever their interface."""
        return [e for e in self.multicast_resources() if (e["group"], e["port"]) == (group, port)]

    def _multicast_interface(self, group: str, port: int, existing: str | None = None) -> str:
        """The interface to listen on: that of the resource `existing`, else of the first one on
        the group (the one the wizard uses for a new device), else empty (the system's choice)."""
        found = self._multicast_on(group, port)
        chosen = [e for e in found if e["id"] == existing] or found
        return str(chosen[0]["interface"]) if chosen else ""

    def _multicast_taken(self, group: str, port: int) -> list[dict[str, str]]:
        """The devices at the resources that listen on this group and port, on any interface
        (and the one the wizard names by default)."""
        ids = {f"multicast_{port}"}
        ids.update(str(entry["id"]) for entry in self._multicast_on(group, port))
        found: dict[str, dict[str, str]] = {}
        for resource_id in sorted(ids):
            for item in taken(self.configured(), resource_id):
                found.setdefault(item["address"], item)
        return list(found.values())

    def _broker_transport(self, addresses: list[str], port: int) -> TcpTransport:
        """A connection to a broker that tries each checked address in turn, no other."""
        return TcpTransport(self._clock, addresses[0], port, resolver=FixedAddresses(addresses))

    async def _broker_login(
        self, attachment, resource: object
    ) -> tuple[list[str], int, BrokerProtocol, bool]:
        """The checked addresses of a typed broker, the protocol with its login, and whether
        there is one."""
        typed = self._typed_broker(resource)
        addresses, port = await self._checked_broker(attachment, typed)
        username = typed.get("username") or ""
        credentials = (
            Credentials(username, Secret(typed.get("password") or "")) if username else None
        )
        settings = BrokerSettings(generate_client_id(), BROKER_KEEPALIVE, credentials)
        try:
            if self._broker is None:
                raise LookupError("no broker adapter")
            protocol = self._broker(attachment.adapter, settings)
        except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
            log.error("broker test: no protocol: %s", type(error).__name__)
            raise ToolError("test_failed") from None
        return addresses, port, protocol, credentials is not None

    def confirm_profile(
        self,
        plugin: str,
        profile: str,
        variant: str,
        compared: Sequence[str],
        model: str,
        firmware: str,
    ) -> dict[str, object]:
        """The record that confirms an unverified profile at one device: the points the person
        compared with the display, with the content hash of the profile as it is now. The server
        sets hash and time, never the caller."""
        texts = (plugin, profile, variant, model, firmware)
        if not all(isinstance(text, str) and len(text) <= MAX_TEXT for text in texts):
            raise ToolError("invalid_parameter")
        if (
            not isinstance(compared, list | tuple)
            or not compared
            or not all(isinstance(point, str) for point in compared)
            or len(set(compared)) != len(compared)
        ):
            raise ToolError("invalid_parameter")
        known = {c.manifest.id: c for c in self._candidates() if c.manifest and c.accepted}
        candidate = known.get(plugin)
        if candidate is None:
            raise ToolError("unknown_plugin")
        chosen = next((p for p in candidate.profiles if p.key == profile), None)
        chosen_variant = None if chosen is None else chosen.variants.get(variant)
        if chosen is None or chosen_variant is None or not needs_confirmation(chosen):
            raise ToolError("invalid_parameter")
        measured = {
            name
            for name, point in chosen.points.items()
            if point.entity is not None
            and name in chosen_variant.points
            and name not in chosen_variant.unsupported
        }
        if not set(compared) <= measured:
            raise ToolError("invalid_parameter")
        record = record_for(
            chosen,
            chosen_variant,
            compared=compared,
            model=model,
            firmware=firmware,
            now=self._clock.utc_now(),
        )
        return record_entry(record)

    async def _test(self, draft: Mapping[str, Any], language: str) -> dict[str, Any]:
        wanted = draft.get("plugin")
        target = next(
            (
                c
                for c in self._candidates()
                if c.manifest and c.accepted and c.manifest.id == wanted
                if c.manifest.kind == PluginKind.EXPORT.value
            ),
            None,
        )
        if target is not None:
            return await self._test_export(target, draft)
        plugin, resource, settings, extras = self._parse(draft)
        known = {c.manifest.id: c for c in self._candidates() if c.manifest and c.accepted}
        candidate = known.get(plugin)
        if candidate is None or candidate.manifest.kind not in (
            PluginKind.DEVICE.value,
            PluginKind.SERVICE.value,
        ):
            raise ToolError("unknown_plugin")
        lent: dict[str, Session] = {}
        if self._is_multicast(extras.get("existing"), resource):
            resource = self._multicast_resource(candidate, extras.get("existing"))
        elif "existing" in extras:
            resource, session = self._existing_resource(candidate, extras["existing"])
            if session is None:  # the running device's connection is down: nothing to borrow
                return self._unreachable(candidate, extras.get("profile"), language)
            lent[PROBE_RESOURCE] = session
        elif "preset" in extras or resource.get("kind") == "http":
            resource = await self._network_resource(candidate, resource, extras)
        elif resource.get("kind") == "tcp":
            resource = await self._tcp_resource(candidate, resource)
        else:
            await self._check_port(resource["device"])
        resource = {**resource, "id": PROBE_RESOURCE}
        entry = {
            "id": PROBE_INSTANCE,
            "plugin": plugin,
            "settings": settings,
            "connection": {"resource": PROBE_RESOURCE, **extras["connection"]},
            **{k: v for k, v in extras.items() if k in ("profile", "variant")},
        }
        code, body = await self._probe(resource, entry, lent)
        answer = self._answer(code, body, candidate, extras.get("profile"), extras.get("variant"))
        named = self._named(
            answer, candidate, extras.get("profile"), language, _discovered_entities(body)
        )
        hints = self._hint_texts(candidate, answer.get("device"), language)
        return {**named, "hint_texts": hints} if hints else named

    def _hint_texts(self, candidate: Candidate, device: object, language: str) -> list[str]:
        """The notes a plugin's `describe()` names in `hints` (keys of its own texts), in
        `language`; a key without a text is left out."""
        found = device.get("hints") if isinstance(device, Mapping) else None
        if not isinstance(found, list) or candidate.manifest is None:
            return []
        texts = []
        for key in found:
            if isinstance(key, str):
                text = description_text(self._translator, candidate.manifest.id, key, language, {})
                if text and text != key:
                    texts.append(text)
        return texts

    async def _test_export(self, target: Candidate, draft: Mapping[str, Any]) -> dict[str, Any]:
        """The test of an export target: at a server of its own or at a broker."""
        wizard = getattr(target.plugin_class, "wizard", None)
        if wizard is not None and tuple(wizard.attachment.kinds) == ("server",):
            if not _checks_target(target.plugin_class):
                raise ToolError("invalid_parameter")
            return await self._test_server(target, draft)
        return await self._test_broker(target, draft)

    async def _check_port(self, device: str) -> None:
        """The serial port must be listed and not in use by a resource."""
        listed = {
            name: port for port in await self._ports() for name in (port["device"], port["path"])
        }
        port = listed.get(device)
        if port is None:
            raise ToolError("unknown_port")
        if str(port.get("busy") or "").startswith("resource:"):
            raise ToolError("port_busy")

    async def _probe(
        self, resource: dict, entry: dict, lent: Mapping[str, Session] | None = None
    ) -> tuple[int, dict]:
        """Probe the instance in a throwaway platform of its own; only a code leaves. A resource
        in `lent` is the borrowed session of a running device's connection."""
        directory = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="confluxius-test-"))
        try:
            config_dir, data_dir = directory / "config", directory / "data"
            config_dir.mkdir()
            data_dir.mkdir()
            config_file = config_dir / "confluxius.yaml"
            config_file.write_text(self._config_text(resource, entry), encoding="utf-8")
            platform = ProbePlatform(self._platform, config_dir, data_dir)
            try:
                code, body = await within(
                    self._clock,
                    self._prober(
                        platform,
                        config_file,
                        PROBE_INSTANCE,
                        clock=self._clock,
                        probe_seconds=TEST_SECONDS,
                        **({"lent": dict(lent)} if lent else {}),
                    ),
                    TEST_TOTAL_SECONDS,
                )
            except TimeoutError:
                raise ToolError("timeout") from None
            except ToolError:
                raise
            except Exception:  # noqa: BLE001 - the probe starts a whole platform; only a code leaves
                raise ToolError("test_failed") from None
        finally:
            await asyncio.to_thread(shutil.rmtree, directory, True)
        return code, body

    async def check_resource(self, plugin_id: str, resource: Mapping[str, Any]) -> None:
        """The address of a network resource that is about to be added: the same rules as for the
        test. A resource that is exactly a preset of the plugin needs no check (the plugin fixed
        it, the user did not type it); anything else must lie in the home network."""
        known = {c.manifest.id: c for c in self._candidates() if c.manifest and c.accepted}
        candidate = known.get(plugin_id)
        wizard = None if candidate is None else getattr(candidate.plugin_class, "wizard", None)
        if resource.get("kind") == "mqtt":
            typed = self._typed_broker({k: v for k, v in resource.items() if k != "id"})
            await self._checked_broker(self._added_broker(candidate), typed)
            return
        if wizard is not None and tuple(wizard.attachment.kinds) == ("server",):
            typed = self._typed_server({k: v for k, v in resource.items() if k != "id"})
            await self._checked_server(wizard.attachment, typed)
            return
        if resource.get("kind") == "tcp":
            await self._check_tcp_resource(candidate, resource)
            return
        if wizard is None or "network" not in wizard.attachment.kinds:
            raise ToolError("invalid_parameter")
        for chosen in wizard.attachment.presets:
            if (
                resource.get("host") == chosen.host
                and resource.get("port") == chosen.port
                and bool(resource.get("tls", False)) == chosen.tls
            ):
                return
        typed = self._typed_network({k: v for k, v in resource.items() if k != "adapter"})
        port = typed.get("port", wizard.attachment.default_port or 80)
        options = self._net_options()
        await self._netcheck(typed["host"], port, **options)

    # --- the broker of an export target ----------------------------------------------------

    @staticmethod
    def _broker_attachment(candidate: Candidate | None):
        wizard = None if candidate is None else getattr(candidate.plugin_class, "wizard", None)
        if wizard is None or tuple(wizard.attachment.kinds) != ("broker",):
            raise ToolError("invalid_parameter")
        return wizard.attachment

    def _added_broker(self, candidate: Candidate | None):
        """Who may bring a broker connection: an export target set up for one, and a device
        or service plugin that reads a broker."""
        manifest = None if candidate is None else candidate.manifest
        reads = manifest is not None and manifest.kind != PluginKind.EXPORT.value
        if reads and "mqtt" in manifest.adapters:
            return _READER_BROKER
        return self._broker_attachment(candidate)

    @staticmethod
    def _typed_broker(resource: object) -> dict[str, Any]:
        """The shape of a broker typed by the user; the address is checked by `netguard`."""
        if not isinstance(resource, Mapping) or set(resource) - BROKER_KEYS:
            raise ToolError("invalid_parameter")
        host, port = resource.get("host"), resource.get("port")
        if resource.get("kind") != "mqtt" or not isinstance(host, str):
            raise ToolError("invalid_parameter")
        if not host:
            raise ToolError("unsupported_host")
        if port is not None and (isinstance(port, bool) or not isinstance(port, int)):
            raise ToolError("invalid_parameter")
        for key in ("username", "password"):
            value = resource.get(key)
            if value is not None and (not isinstance(value, str) or len(value) > MAX_TEXT):
                raise ToolError("invalid_parameter")
        if resource.get("password") and not resource.get("username"):
            raise ToolError("invalid_parameter")
        return dict(resource)

    async def _checked_broker(self, attachment, typed: Mapping[str, Any]) -> tuple[list[str], int]:
        """Every checked address and the port of a typed broker; it may run on this machine.
        All of them: `localhost` often comes as ::1 first while the broker listens on IPv4."""
        port = typed.get("port")
        if port is None:
            port = attachment.default_port or 1883
        options = self._net_options()
        return await self._netcheck_all(typed["host"], port, allow_loopback=True, **options), port

    async def _test_broker(self, candidate: Candidate, draft: Mapping[str, Any]) -> dict[str, Any]:
        """Log in at the broker and leave again; nothing is published and nothing is kept."""
        if set(draft) != {"plugin", "resource"}:
            raise ToolError("invalid_parameter")
        attachment = self._broker_attachment(candidate)
        addresses, port, protocol, login = await self._broker_login(attachment, draft["resource"])
        problem = await check_broker(
            self._broker_transport(addresses, port),
            protocol,
            self._clock,
            PROBE_RESPONSE_SECONDS,
            had_credentials=login,
        )
        return {"ok": problem is None, "problem": problem}

    # --- the server of an export target ----------------------------------------------------

    @staticmethod
    def _typed_server(resource: object) -> dict[str, Any]:
        """The shape of a server typed by the user; the address is checked by `netguard`."""
        if not isinstance(resource, Mapping) or set(resource) - SERVER_KEYS:
            raise ToolError("invalid_parameter")
        host, port = resource.get("host"), resource.get("port")
        if resource.get("kind") != "http" or not isinstance(host, str):
            raise ToolError("invalid_parameter")
        if not host:
            raise ToolError("unsupported_host")
        if port is not None and (isinstance(port, bool) or not isinstance(port, int)):
            raise ToolError("invalid_parameter")
        return dict(resource)

    async def _checked_server(self, attachment, typed: Mapping[str, Any]) -> tuple[str, int]:
        """The one checked address and the port of a typed server."""
        port = typed.get("port")
        if port is None:
            port = attachment.default_port
        options = self._net_options()
        return await self._netcheck(typed["host"], port, **options), port

    async def _test_server(self, candidate: Candidate, draft: Mapping[str, Any]) -> dict[str, Any]:
        """Let the plugin ask the server whether it would take its values; nothing is written
        and nothing is kept."""
        if set(draft) != {"plugin", "resource", "settings"}:
            raise ToolError("invalid_parameter")
        cls = candidate.plugin_class
        typed = self._typed_server(draft["resource"])
        given = draft["settings"]
        if not isinstance(given, Mapping) or PLATFORM_SETTINGS & set(given):
            raise ToolError("invalid_parameter")
        schema = cls.settings_schema
        # what does not apply (the fields of the other version) is not used at all
        hidden = hidden_fields(schema, given)
        values, found = validate(schema, {k: v for k, v in given.items() if k not in hidden})
        if found:
            return {"ok": False, "problem": "invalid_settings", "issues": self._findings(found)}
        attachment = cls.wizard.attachment
        address, port = await self._checked_server(attachment, typed)
        if self._server is None:
            raise ToolError("setup_unavailable")

        async def ask() -> object:
            async with self._server(attachment.adapter, address, port, typed["host"]) as probe:
                try:
                    return await cls.check_target(values, probe)
                except ToolError:
                    # the plugin's own: its code would reach the answer, so it is a failure
                    log.error("server test: ToolError")
                    raise ToolError("test_failed") from None

        try:
            problem = await within(self._clock, ask(), TEST_TOTAL_SECONDS)
        except TimeoutError:
            raise ToolError("timeout") from None
        except ToolError:
            raise
        except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
            log.error("server test: %s", type(error).__name__)
            raise ToolError("test_failed") from None
        if problem is not None and not (isinstance(problem, str) and problem in TARGET_PROBLEMS):
            log.error("server test: the plugin returned no known problem")
            raise ToolError("test_failed")
        return {"ok": problem is None, "problem": problem}

    def _findings(self, found) -> list[dict[str, Any]]:
        """Findings at the settings in the shape the add of an instance reports them."""
        language = str(self._settings().get("language", "en"))
        shown = [
            issue_of(
                ConfigIssue("", ("integrations", 0, "settings", *i.path), None, i.code, i.params),
                language,
                self._translator,
            )
            for i in found
        ]
        return [
            {
                "path": list(i.path),
                "code": i.code,
                "params": dict(i.params),
                "message": i.message,
                "hint": i.hint,
            }
            for i in shown
        ]

    async def _network_resource(
        self, candidate: Candidate, resource: dict[str, Any], extras: dict[str, Any]
    ) -> dict[str, Any]:
        """The resource of a network device for the throwaway configuration. A typed address is
        checked and the probe connects to the one checked address; a preset of the plugin is not
        typed by the user and needs no check."""
        wizard = getattr(candidate.plugin_class, "wizard", None)
        attachment = None if wizard is None else wizard.attachment
        if attachment is None or "network" not in attachment.kinds:
            raise ToolError("invalid_parameter")
        base: dict[str, Any] = {
            "kind": "http",
            "adapter": attachment.adapter or "http",
            "response_timeout_seconds": PROBE_RESPONSE_SECONDS,
        }
        if "preset" in extras:
            chosen = next((p for p in attachment.presets if p.key == extras["preset"]), None)
            if chosen is None:
                raise ToolError("invalid_parameter")
            base["host"], base["tls"] = chosen.host, chosen.tls
            if chosen.port is not None:
                base["port"] = chosen.port
            return base
        port = resource.get("port", attachment.default_port or 80)
        options = self._net_options()
        address = await self._netcheck(resource["host"], port, **options)
        base["host"], base["port"] = address, port
        for key in ("username", "password"):
            if resource.get(key):
                base[key] = resource[key]
        return base

    def _parse(self, draft: Mapping[str, Any]):
        plugin = draft.get("plugin")
        resource = draft.get("resource")
        settings = draft.get("settings", {})
        preset = draft.get("preset")
        if (
            not isinstance(plugin, str)
            or not isinstance(settings, dict)
            or set(draft)
            - {"plugin", "resource", "settings", "profile", "variant", "address", "preset"}
            or (preset is not None and (resource is not None or not isinstance(preset, str)))
            or (preset is None and not isinstance(resource, dict))
        ):
            raise ToolError("invalid_parameter")
        extras: dict[str, Any] = {"connection": {}}
        if preset is not None:
            extras["preset"] = preset
            clean: dict[str, Any] = {}
        elif set(resource) == {"id"}:
            extras["existing"] = _resource_id(resource["id"])
            clean = {}
        elif resource.get("kind") == "http":
            clean = self._typed_network(resource)
        elif resource.get("kind") == "tcp":
            clean = self._typed_tcp(resource)
        elif resource.get("kind") == "multicast":
            clean = self._typed_multicast(resource)
        else:
            clean = self._typed_local(resource)
        _add_choices(draft, extras)
        return plugin, clean, settings, extras

    def _unreachable(
        self, candidate: Candidate, profile: str | None, language: str
    ) -> dict[str, Any]:
        """The answer of a test that could not ask the device at all."""
        answer = self._answer(EXIT_COMMUNICATION, {}, candidate, profile)
        return self._named(answer, candidate, profile, language)

    def _is_multicast(self, existing: str | None, resource: Mapping[str, Any]) -> bool:
        """Whether the draft names a multicast connection: typed, or an existing resource of
        that kind (nothing to borrow: the test listens on a socket of its own)."""
        if existing is None:
            return resource.get("kind") == "multicast"
        entries = self._resources() if self._resources is not None else []
        return any(e.get("id") == existing and e.get("kind") == "multicast" for e in entries)

    def _existing_resource(
        self, candidate: Candidate, resource_id: str
    ) -> tuple[dict[str, Any], Session | None]:
        """The configured resource `resource_id` for a test that borrows its connection: it must
        be a tcp or serial connection the plugin can use (adapter and serial bus of one of its
        ways), else `invalid_parameter`. Returns the entry for the throwaway configuration and
        the session to borrow, None while the resource is not open."""
        entries = self._resources() if self._resources is not None else []
        entry = next((e for e in entries if e.get("id") == resource_id), None)
        if entry is None or not _fits(candidate, entry):
            raise ToolError("invalid_parameter")
        kept = {key: value for key, value in entry.items() if key in LENT_KEYS}
        return kept, self.lend(resource_id)

    @staticmethod
    def _typed_endpoint(resource: Mapping[str, Any], allowed: frozenset[str]) -> None:
        """Host and port of a typed tcp resource; nothing the connection does not have."""
        if set(resource) - allowed:
            raise ToolError("invalid_parameter")
        host = resource.get("host")
        if not isinstance(host, str) or len(host) > MAX_TEXT:
            raise ToolError("invalid_parameter")
        if not host:
            raise ToolError("unsupported_host")
        port = resource.get("port")
        if port is not None and (
            isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535
        ):
            raise ToolError("invalid_parameter")

    @staticmethod
    def _typed_tcp(resource: Mapping[str, Any]) -> dict[str, Any]:
        """The shape of the tcp connection a person typed in the wizard: host, port and the key of
        the mode; the address itself is checked later by `netguard`."""
        SetupService._typed_endpoint(resource, TCP_DRAFT_KEYS)
        mode = resource.get("mode")
        if not isinstance(mode, str) or not mode:
            raise ToolError("invalid_parameter")
        return {k: v for k, v in resource.items() if k in TCP_DRAFT_KEYS and k != "id"}

    async def _checked_tcp(self, host: str, port: int | None, mode) -> tuple[str, int]:
        """The one checked address and the port (typed, else that of the mode, else 502)."""
        chosen = port if port is not None else (mode.default_port or 502)
        options = self._net_options()
        return await self._netcheck(host, chosen, **options), chosen

    @staticmethod
    def _tcp_attachment(candidate: Candidate | None) -> Any:
        wizard = None if candidate is None else getattr(candidate.plugin_class, "wizard", None)
        attachment = None if wizard is None else wizard.attachment
        if attachment is None or "tcp" not in attachment.kinds:
            raise ToolError("invalid_parameter")
        return attachment

    async def _tcp_resource(self, candidate: Candidate, resource: dict[str, Any]) -> dict[str, Any]:
        """The resource of a tcp device for the throwaway configuration: adapter and serial bus
        of the chosen mode, the address checked, and the probe connects to the checked address."""
        attachment = self._tcp_attachment(candidate)
        mode = next((m for m in attachment.tcp_modes if m.key == resource.get("mode")), None)
        if mode is None:
            raise ToolError("invalid_parameter")
        address, port = await self._checked_tcp(resource["host"], resource.get("port"), mode)
        return {
            "kind": "tcp",
            "adapter": mode.adapter,
            "serial_bus": mode.serial_bus,
            "host": address,
            "port": port,
            "response_timeout_seconds": PROBE_RESPONSE_SECONDS,
        }

    async def _check_tcp_resource(
        self, candidate: Candidate | None, resource: Mapping[str, Any]
    ) -> None:
        """A tcp resource that is about to be added: it must be what one mode of the plugin
        describes (adapter and serial bus), and its address must lie in the home network."""
        attachment = self._tcp_attachment(candidate)
        SetupService._typed_endpoint(resource, TCP_RESOURCE_KEYS)
        adapter, serial_bus = resource.get("adapter"), resource.get("serial_bus")
        if serial_bus is not None and not isinstance(serial_bus, bool):
            raise ToolError("invalid_parameter")
        if serial_bus is None:  # the engine's rule: RTU frames mean a serial bus
            serial_bus = adapter == "modbus_rtu"
        mode = next(
            (
                m
                for m in attachment.tcp_modes
                if m.adapter == adapter and m.serial_bus == serial_bus
            ),
            None,
        )
        if mode is None:
            raise ToolError("invalid_parameter")
        await self._checked_tcp(resource["host"], resource.get("port"), mode)

    @staticmethod
    def _typed_multicast(resource: Mapping[str, Any]) -> dict[str, Any]:
        """A multicast connection of the wizard names nothing: group and port are the plugin's."""
        if set(resource) - {"kind", "id"}:
            raise ToolError("invalid_parameter")
        return {"kind": "multicast"}

    def _multicast_resource(self, candidate: Candidate, existing: str | None) -> dict[str, Any]:
        """The resource of a multicast device for the throwaway configuration: the plugin's
        group and port on the interface of the resource that is there, on a socket of its own
        (the port is shared with a running resource)."""
        group, port, _ = self._multicast_of(candidate)
        interface = self._multicast_interface(group, port, existing)
        return {"kind": "multicast", "group": group, "port": port, "interface": interface}

    @staticmethod
    def _typed_local(resource: Mapping[str, Any]) -> dict[str, Any]:
        """The shape of a local (serial) resource chosen in the wizard."""
        device = resource.get("device")
        if (
            not isinstance(device, str)
            or not device
            or len(device) > MAX_TEXT
            or resource.get("kind") not in LOCAL_KINDS
            or set(resource) - RESOURCE_KEYS - {"id"}
        ):
            raise ToolError("invalid_parameter")
        return {k: v for k, v in resource.items() if k in RESOURCE_KEYS}

    @staticmethod
    def _typed_network(resource: Mapping[str, Any]) -> dict[str, Any]:
        """The shape of a network resource typed in the wizard; the address itself is checked later
        by `netguard`."""
        if set(resource) - NETWORK_KEYS - {"id"}:
            raise ToolError("invalid_parameter")
        host = resource.get("host")
        if not isinstance(host, str):
            raise ToolError("invalid_parameter")
        if not host:
            raise ToolError("unsupported_host")
        if resource.get("tls"):
            raise ToolError("invalid_parameter")  # a typed device over TLS is not supported yet
        port = resource.get("port")
        if port is not None and (isinstance(port, bool) or not isinstance(port, int)):
            raise ToolError("invalid_parameter")
        for key in ("username", "password"):
            value = resource.get(key)
            if value is not None and (not isinstance(value, str) or len(value) > MAX_TEXT):
                raise ToolError("invalid_parameter")
        return {k: v for k, v in resource.items() if k in NETWORK_KEYS and k != "tls"}

    def _config_text(self, resource: dict, entry: dict) -> str:
        current = self._settings()
        plugins = current.get("plugins", {})
        base = self._platform.config_dir
        paths = [
            str(path if Path(path).is_absolute() else base / path)
            for path in plugins.get("search_paths", [])
        ]
        content = {
            "language": current.get("language", "en"),
            "location": dict(current.get("location", {})),
            # the probe only reads: an unverified profile needs no confirmation to be tried
            "plugins": {"search_paths": paths, "allow_unverified_profiles": True},
            "resources": [resource],
            "integrations": [entry],
        }
        return json.dumps(content)  # JSON is YAML

    def _named(
        self,
        answer: dict[str, Any],
        candidate: Candidate,
        profile_key: str | None,
        language: str,
        discovered: Mapping[str, EntityDescription] | None = None,
    ) -> dict[str, Any]:
        profile = next((p for p in candidate.profiles if p.key == profile_key), None)
        plugin = candidate.manifest.id if candidate.manifest else ""
        return named_values(answer, profile, self._translator, plugin, language, discovered)

    def _answer(
        self,
        code: int,
        body: dict,
        candidate: Candidate,
        profile_key: str | None,
        variant_name: str | None = None,
    ) -> dict[str, Any]:
        suggested = dict(getattr(candidate.plugin_class, "suggested_roles", {}))
        profile = next((p for p in candidate.profiles if p.key == profile_key), None)
        described = {
            name: point.entity
            for name, point in (profile.points.items() if profile is not None else ())
            if point.entity is not None
        }
        if profile is None:
            described = _discovered_entities(body)
        entities = [
            _entity_row(point, outcome, described.get(point), suggested.get(point))
            for item in body.get("items", [])
            for point, outcome in item.get("points", {}).items()
        ]
        if not entities and code == 0:
            # a service reads no groups: its values are those it published after its fetch
            entities = [
                _entity_row(point, outcome, described.get(point), suggested.get(point))
                for point, outcome in _published(body).items()
            ]
        if code == 0 and not entities and _refused_all(body):
            # the device answered, but refused every register (each asked alone): what answers
            # at this address is not a device of this kind
            device = {**body.get("device", {}), "last_error": "device_exception"}
            code, body = EXIT_COMMUNICATION, {**body, "device": device}
        state = {0: "ok"}.get(code, "failed")
        # the device record tells model and firmware only of a device without a profile: with a
        # profile it may carry the profile's model, and a service names its interface there
        own_record = profile is None and candidate.manifest.kind != PluginKind.SERVICE.value
        answer: dict[str, Any] = {
            "ok": code == 0,
            "problem": None if code == 0 else _problem(body, candidate),
            "state": state,
            "exit_code": code,
            "device": body.get("device", {}),
            "identity": body.get("identity") or (_registered(body) if own_record else None),
            "entities": entities,
            "items": body.get("items", []),
        }
        variant = _chosen_variant(profile, variant_name)
        if profile is not None and variant is not None and needs_confirmation(profile):
            answer["profile_check"] = profile_check_block(profile, variant, body)
            block = raw_values_block(profile, variant, body.get("items", []))
            answer["raw_values"] = {"kind": "profile", "blocks": [block]}
        return answer
