"""Three-stage validation of the platform configuration.

Stage 1 checks form and types against the schema. Stage 2 checks references
between objects, stage 3 plausibility. A stage runs only if the previous one found
nothing, so later checks can rely on well-formed data. Stages 2 and 3 are lists
of check functions that later phases fill.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from confluxius.config.loader import SecretRef, YamlProblem, load_yaml
from confluxius.config.merge import Origins, VersionDocument, from_json_secrets, merge
from confluxius.config.notifications import (
    NOTIFICATIONS_SCHEMA,
    SECRET_FIELDS,
    TELEGRAM_SECRET_FIELDS,
    chats_as_text,
    notification_checks,
)
from confluxius.config.notifications import (
    SECTION as NOTIFICATIONS,
)
from confluxius.core.automation_rules import parse_rules
from confluxius.core.catalog import default_catalog
from confluxius.core.display import check_display
from confluxius.core.endpoints import (
    BLUETOOTH_ADDRESS,
    default_port,
    hardware_key,
    is_serial_bus,
    multicast_key,
    serial_key,
    tcp_key,
)
from confluxius.core.export_selection import selection_problem
from confluxius.core.schedule import parse_schedules
from confluxius.core.timezones import zone
from confluxius.i18n import Translator
from confluxius.plugin_api.manifest import PLUGIN_ID
from confluxius.plugin_api.schema import Field, Issue, Secret, validate

if TYPE_CHECKING:
    from confluxius.plugin_api.profile import DeviceProfile

Check = Callable[[dict], list[Issue]]

# the fields of a secured network resource: http and mqtt
NETWORK_SECURITY = {"kind": ("http", "mqtt")}

_BLUETOOTH_RADIO = re.compile(r"hci\d{1,2}", re.ASCII)

RESOURCE_SCHEMA = Field(
    kind="object",
    fields={
        "id": Field(kind="string", required=True, pattern=PLUGIN_ID),
        "kind": Field(
            kind="choice",
            required=True,
            choices=("serial", "serial_stream", "tcp", "http", "mqtt", "multicast", "bluetooth"),
        ),
        "adapter": Field(kind="string", default=""),
        "device": Field(kind="string", default=""),
        "hardware_id": Field(kind="string", default=""),
        "baudrate": Field(kind="integer", minimum=50, maximum=4000000, default=9600),
        "bytesize": Field(kind="integer", minimum=7, maximum=8, default=8),
        "parity": Field(kind="choice", choices=("N", "E", "O"), default="N"),
        "stopbits": Field(kind="integer", minimum=1, maximum=2, default=1),
        "host": Field(kind="string", default=""),
        # None: the default port of the kind (see core.endpoints.default_port)
        "port": Field(kind="integer", minimum=1, maximum=65535, default=None),
        "connections": Field(kind="integer", minimum=1, maximum=16, default=1),
        # multicast: the group (IPv4, 224.0.0.0/4) and the local interface address to join on;
        # the port is the one above and has no default for this kind
        "group": Field(kind="string", default="", visible_when={"kind": "multicast"}),
        "interface": Field(kind="string", default="", visible_when={"kind": "multicast"}),
        # None: a serial bus if the adapter is modbus_rtu. Without visible_when, so that a value
        # on another kind gets its own code (serial_bus_only_tcp) and not not_applicable
        "serial_bus": Field(kind="boolean", default=None),
        "tls": Field(kind="boolean", default=False, visible_when=NETWORK_SECURITY),
        "tls_ca_file": Field(kind="string", default="", visible_when=NETWORK_SECURITY),
        "tls_fingerprint": Field(
            kind="string",
            default="",
            pattern=r"(?:(?:[0-9A-Fa-f]{2}:?){31}[0-9A-Fa-f]{2})?",
            visible_when=NETWORK_SECURITY,
        ),
        "username": Field(kind="string", default="", visible_when=NETWORK_SECURITY),
        "password": Field(kind="string", default="", secret=True, visible_when=NETWORK_SECURITY),
        "client_id": Field(
            kind="string",
            default="",
            pattern=r"[0-9A-Za-z_.-]{0,64}",
            visible_when={"kind": "mqtt"},
        ),
        "keepalive_seconds": Field(
            kind="integer", minimum=5, maximum=3600, default=60, visible_when={"kind": "mqtt"}
        ),
        # empty: no status topic; otherwise retained online/offline with a Last Will
        "status_topic": Field(
            kind="string", default="", pattern=r"[^+#\x00]{0,256}", visible_when={"kind": "mqtt"}
        ),
        "status_online": Field(
            kind="string", default="online", pattern=r".{1,64}", visible_when={"kind": "mqtt"}
        ),
        "status_offline": Field(
            kind="string", default="offline", pattern=r".{1,64}", visible_when={"kind": "mqtt"}
        ),
        # None: by kind (see transports.resource_spec)
        "response_timeout_seconds": Field(kind="number", minimum=0.01, maximum=60, default=None),
        # None: derived from the baudrate by the transport
        "frame_gap_seconds": Field(kind="number", minimum=0, maximum=10, default=None),
        "max_requests": Field(kind="integer", minimum=1, maximum=1000, default=8),
        "contiguous_max_requests": Field(kind="integer", minimum=1, maximum=10000, default=64),
        "queue_timeout_seconds": Field(kind="number", minimum=0.1, maximum=3600, default=30),
        "failures_before_block": Field(kind="integer", minimum=1, maximum=100, default=3),
        "device_retry_initial_seconds": Field(kind="number", minimum=1, maximum=3600, default=10),
        "device_retry_max_seconds": Field(kind="number", minimum=1, maximum=86400, default=None),
        "reopen_initial_seconds": Field(kind="number", minimum=0.1, maximum=3600, default=5),
        "reopen_max_seconds": Field(kind="number", minimum=1, maximum=86400, default=None),
        "absence_seconds": Field(kind="number", minimum=1, maximum=3600, default=30),
    },
)

_NAMES = Field(kind="list", item=Field(kind="string"), default=[])

HISTORY_RULE_SCHEMA = Field(
    kind="object",
    fields={
        "match": Field(
            kind="object",
            fields={
                "integrations": _NAMES,
                "devices": _NAMES,
                "entities": _NAMES,
                "measurement_classes": _NAMES,
            },
        ),
        "strategy": Field(
            kind="choice", choices=("every", "on_change", "interval", "never"), default=None
        ),
        "threshold": Field(kind="number", minimum=0, default=None),
        "min_interval_seconds": Field(kind="number", minimum=0, maximum=86400, default=None),
        "support_minutes": Field(kind="number", minimum=1, maximum=100000, default=None),
        "keep_days": Field(kind="integer", minimum=1, maximum=36500, default=None),
    },
)

HISTORY_SCHEMA = Field(
    kind="object",
    fields={
        "enabled": Field(kind="boolean", default=True),
        "bundle_seconds": Field(kind="number", minimum=1, maximum=600, default=30),
        "raw_days": Field(kind="integer", minimum=1, maximum=36500, default=7),
        "max_database_mb": Field(kind="integer", minimum=0, maximum=10_000_000, default=2048),
        "cleanup_time": Field(kind="string", pattern=r"([01]\d|2[0-3]):[0-5]\d", default="03:30"),
        "rules": Field(kind="list", default=[], item=HISTORY_RULE_SCHEMA),
    },
)

STATISTICS_SCHEMA = Field(
    kind="object",
    fields={
        "enabled": Field(kind="boolean", default=True),
        "flush_seconds": Field(kind="number", minimum=10, maximum=3600, default=300),
    },
)

CLOSINGS_SCHEMA = Field(
    kind="object",
    fields={
        "enabled": Field(kind="boolean", default=True),
        "wait_minutes": Field(kind="integer", minimum=0, maximum=1440, default=120),
        "lookback_days": Field(kind="integer", minimum=1, maximum=366, default=14),
    },
)

SERIES_SCHEMA = Field(
    kind="object",
    fields={
        "enabled": Field(kind="boolean", default=True),
        "keep_days": Field(kind="integer", minimum=1, maximum=3650, default=90),
    },
)

CONTROL_SCHEMA = Field(
    kind="object",
    fields={
        "enabled": Field(kind="boolean", default=True),
        # the write protection: off and nothing released unless the operator says otherwise
        "active": Field(kind="boolean", default=False),
        "devices": Field(
            kind="list", item=Field(kind="string", maximum=128), maximum=256, default=[]
        ),
        "dedup_seconds": Field(kind="integer", minimum=10, maximum=600, default=60),
        "device_min_interval_seconds": Field(kind="number", minimum=0, maximum=3600, default=2),
        "reconcile_seconds": Field(kind="number", minimum=10, maximum=86_400, default=300),
        "execute_timeout_seconds": Field(kind="number", minimum=1, maximum=300, default=30),
        "queue_limit": Field(kind="integer", minimum=1, maximum=256, default=16),
        "keep_days": Field(kind="integer", minimum=30, maximum=3650, default=365),
    },
)

BACKUP_SCHEMA = Field(
    kind="object",
    fields={
        "enabled": Field(kind="boolean", default=True),
        "target": Field(kind="string", default=""),  # empty: the standard folder
        "time": Field(kind="string", pattern=r"([01]\d|2[0-3]):[0-5]\d", default="03:30"),
        "keep": Field(kind="integer", minimum=1, maximum=365, default=7),
        "pages": Field(kind="integer", minimum=0, maximum=100000, default=0),
        "pause_ms": Field(kind="integer", minimum=0, maximum=5000, default=20),
        "include_secrets": Field(kind="boolean", default=False),
        # a copy of every backup on another server over SFTP (storage/backup_remote.py)
        "remote": Field(
            kind="object",
            fields={
                "enabled": Field(kind="boolean", default=False),
                "host": Field(kind="string", maximum=253, default=""),
                "port": Field(kind="integer", minimum=1, maximum=65535, default=22),
                "user": Field(kind="string", maximum=64, default=""),
                "folder": Field(kind="string", maximum=512, default=""),
                "host_key": Field(kind="string", maximum=4096, default=""),
                "auth": Field(kind="choice", choices=("key", "password"), default="key"),
                "password": Field(kind="string", secret=True, maximum=256, default=""),
            },
        ),
    },
)


log = logging.getLogger(__name__)


def device_language(env: Mapping[str, str] | None = None) -> str:
    """The language the device is set to (`de` or `en`); `en` where it is another or none.
    The platform starts with it until a person picks one in the master data."""
    env = os.environ if env is None else env
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = env.get(name, "")
        if value:
            return "de" if value.lower().startswith("de") else "en"
    return "en"


CORE_SCHEMA = Field(
    kind="object",
    fields={
        "language": Field(kind="choice", choices=("en", "de"), default=device_language()),
        "name": Field(kind="string", default="", pattern=r"[^\x00-\x1f\x7f]{0,80}"),
        # the kinds of devices (plugin names) in the order the device list shows them; the
        # kinds it does not name follow
        "device_order": Field(
            kind="list",
            item=Field(kind="string", pattern=r"[a-z][a-z0-9_]{0,63}"),
            maximum=256,
            default=[],
        ),
        "logging": Field(
            kind="object",
            fields={
                "level": Field(
                    kind="choice", choices=("DEBUG", "INFO", "WARNING", "ERROR"), default="INFO"
                ),
                "ring_buffer_size": Field(
                    kind="integer", minimum=100, maximum=100000, default=2000
                ),
            },
        ),
        "lifecycle": Field(
            kind="object",
            fields={
                "stop_timeout_seconds": Field(kind="number", minimum=1, maximum=300, default=20),
            },
        ),
        "state": Field(
            kind="object",
            fields={
                "stale_factor": Field(kind="number", minimum=1.5, maximum=100, default=3),
                "source_hold_seconds": Field(kind="number", minimum=0, maximum=3600, default=60),
            },
        ),
        "storage": Field(
            kind="object",
            fields={
                "state_save_minutes": Field(kind="integer", minimum=1, maximum=1440, default=15),
                "history": HISTORY_SCHEMA,
                "statistics": STATISTICS_SCHEMA,
                "closings": CLOSINGS_SCHEMA,
                "series": SERIES_SCHEMA,
                "backup": BACKUP_SCHEMA,
            },
        ),
        "control": CONTROL_SCHEMA,
        # the rules of the automations; the form is checked by core.automation_rules
        "automations": Field(kind="list", default=[], item=Field(kind="any")),
        "notifications": NOTIFICATIONS_SCHEMA,
        "watchdog": Field(
            kind="object",
            fields={
                "stall_seconds": Field(kind="number", minimum=2, maximum=600, default=30),
            },
        ),
        "scheduler": Field(
            kind="object",
            fields={
                "default_interval_seconds": Field(
                    kind="number", minimum=1, maximum=86400, default=30
                ),
                "restore_grace_seconds": Field(kind="number", minimum=1, maximum=3600, default=60),
                "time_sync_grace_seconds": Field(
                    kind="number", minimum=0, maximum=3600, default=300
                ),
            },
        ),
        "location": Field(
            kind="object",
            fields={
                "latitude": Field(kind="number", minimum=-90, maximum=90, default=None),
                "longitude": Field(kind="number", minimum=-180, maximum=180, default=None),
                "elevation": Field(kind="number", minimum=-500, maximum=9000, default=0),
                "timezone": Field(kind="string", default=None),
            },
        ),
        "updates": Field(
            kind="object",
            fields={
                "check": Field(kind="boolean", default=True),
                "repository": Field(
                    kind="string",
                    default="confluxius/core",
                    pattern=r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}",
                ),
            },
        ),
        "web": Field(
            kind="object",
            fields={
                "enabled": Field(kind="boolean", default=True),
                "host": Field(kind="string", default="127.0.0.1"),
                "port": Field(kind="integer", minimum=1024, maximum=65535, default=8470),
                "max_streams": Field(kind="integer", minimum=1, maximum=20, default=4),
                # the first setup (user, restore) may be done from the home network
                "setup_from_network": Field(kind="boolean", default=False),
                # HTTPS is on while the API listens on the network or has a pair of its own;
                # false turns it off (for an operator who has a proxy in front)
                "tls": Field(kind="boolean", default=True),
                "tls_cert": Field(kind="string", default=""),
                "tls_key": Field(kind="string", default=""),
                # names or addresses accepted in the Host header when listening on the network
                "allowed_hosts": Field(
                    kind="list", item=Field(kind="string", maximum=255), maximum=64, default=[]
                ),
            },
        ),
        "auth": Field(
            kind="object",
            fields={
                "session_hours": Field(kind="number", minimum=1, maximum=720, default=12),
            },
        ),
        "plugins": Field(
            kind="object",
            fields={
                "setup_timeout_seconds": Field(kind="number", minimum=1, maximum=600, default=30),
                "stop_timeout_seconds": Field(kind="number", minimum=1, maximum=120, default=10),
                "retry_initial_seconds": Field(kind="number", minimum=1, maximum=3600, default=5),
                "retry_max_seconds": Field(kind="number", minimum=1, maximum=86400, default=300),
                "retry_attempts": Field(kind="integer", minimum=1, maximum=100, default=5),
                "stable_seconds": Field(kind="number", minimum=1, maximum=86400, default=600),
                "allow_unverified_profiles": Field(kind="boolean", default=False),
                # development option: extra directories searched for plugins
                "search_paths": Field(kind="list", item=Field(kind="string"), default=[]),
            },
        ),
        "integrations": Field(
            kind="list",
            default=[],
            item=Field(
                kind="object",
                fields={
                    "id": Field(kind="string", required=True, pattern=PLUGIN_ID),
                    "plugin": Field(kind="string", required=True),
                    # the name the person gave the device; empty: the name the plugin reports
                    "title": Field(kind="string", default=""),
                    "enabled": Field(kind="boolean", default=True),
                    # a device profile and the variant (connection way) of this instance
                    "profile": Field(kind="string", default=""),
                    "variant": Field(kind="string", default=""),
                    "settings": Field(kind="any", default={}),
                    # read by core.schedule.parse_schedules in schedule_checks
                    "schedules": Field(kind="any", default=[]),
                    "entities": Field(kind="any", default={}),
                    "devices": Field(kind="any", default={}),
                    # what an export target gets (core.export_selection), checked in
                    # export_selection_checks; without it nothing is filtered
                    "export_selection": Field(kind="any", default=None),
                    # the confirmation of an unverified profile at this device (plugins.profile_check);
                    # its form is checked in profile_check_checks
                    "profile_check": Field(kind="any", default=None),
                    "availability": Field(
                        kind="object",
                        fields={
                            "offline_at_night": Field(kind="boolean", default=False),
                            "after_sunset_minutes": Field(
                                kind="number", minimum=-240, maximum=240, default=0
                            ),
                            "before_sunrise_minutes": Field(
                                kind="number", minimum=-240, maximum=240, default=0
                            ),
                            # 0: not asked at night; otherwise 60 to 3600 (schedule_checks)
                            "night_interval_seconds": Field(
                                kind="number", minimum=0, maximum=3600, default=300
                            ),
                        },
                    ),
                    "connection": Field(
                        kind="object",
                        fields={
                            "resource": Field(kind="string", default=""),
                            "address": Field(kind="any", default=""),
                            "response_timeout_seconds": Field(
                                kind="number", minimum=0.01, maximum=60, default=None
                            ),
                            # None: what the profile of the entry asks for, else no pause
                            "min_pause_seconds": Field(
                                kind="number", minimum=0, maximum=60, default=None
                            ),
                        },
                    ),
                },
            ),
        ),
        "resources": Field(kind="list", default=[], item=RESOURCE_SCHEMA),
    },
)


@dataclass(frozen=True, slots=True)
class ConfigIssue:
    file: str
    path: tuple[str | int, ...]
    line: int | None
    code: str
    params: Mapping[str, object] = field(default_factory=dict)

    @property
    def message_key(self) -> str:
        return f"core.config.error.{self.code}"

    @property
    def hint_key(self) -> str:
        return f"core.config.hint.{self.code}"

    def render(self, translator: Translator, language: str) -> str:
        where = self.file if self.line is None else f"{self.file}:{self.line}"
        if self.path:
            where += " [" + ".".join(str(part) for part in self.path) + "]"
        message = translator.translate(self.message_key, language, **self.params)
        hint = translator.translate(self.hint_key, language, **self.params)
        return f"{where} {message} {hint}"


@dataclass(slots=True)
class ConfigResult:
    config: dict | None
    issues: list[ConfigIssue]
    file: str = ""
    lines: Mapping[tuple, int] = field(default_factory=dict)
    # path prefixes of the merged data that come from a version: (source, path in the version)
    origins: Origins = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.issues

    def locate(self, issue: Issue) -> ConfigIssue:
        """Attach the line of the key, or of its nearest existing parent. A path inside
        a configuration version names the version and its path there, without a line."""
        for size in range(len(issue.path), 0, -1):
            origin = self.origins.get(issue.path[:size])
            if origin is not None:
                source, start = origin
                path = (*start, *issue.path[size:])
                return ConfigIssue(source, path, None, issue.code, issue.params)
        probe = issue.path
        while probe and probe not in self.lines:
            probe = probe[:-1]
        return ConfigIssue(self.file, issue.path, self.lines.get(probe), issue.code, issue.params)


def unique_integration_ids(config: dict) -> list[Issue]:
    """Stage 2: every integration needs its own id; the second mention is reported."""
    seen: set[str] = set()
    issues: list[Issue] = []
    for index, entry in enumerate(config.get("integrations", [])):
        if entry["id"] in seen:
            issues.append(Issue(("integrations", index, "id"), "duplicate_id"))
        seen.add(entry["id"])
    return issues


def export_selection_checks(config: dict) -> list[Issue]:
    """Stage 2: a selection must be one; a wrong one would otherwise send everything."""
    issues: list[Issue] = []
    for index, entry in enumerate(config.get("integrations", [])):
        reason = selection_problem(entry.get("export_selection"))
        if reason is not None:
            where = ("integrations", index, "export_selection")
            issues.append(Issue(where, "export_selection_invalid", {"reason": reason}))
    return issues


_PROFILE_CHECK_TEXTS = ("profile", "variant", "content_hash", "confirmed_at")


def _profile_check_ok(value: object) -> bool:
    """Exactly the form of a confirmation record; what it means the host decides."""
    if not isinstance(value, Mapping) or set(value) - {
        *_PROFILE_CHECK_TEXTS,
        "model",
        "firmware",
        "compared",
    }:
        return False
    if not all(isinstance(value.get(key), str) and value[key] for key in _PROFILE_CHECK_TEXTS):
        return False
    if not all(isinstance(value.get(key, ""), str) for key in ("model", "firmware")):
        return False
    compared = value.get("compared")
    return (
        isinstance(compared, list)
        and bool(compared)
        and all(isinstance(item, str) and item for item in compared)
    )


def profile_check_checks(config: dict) -> list[Issue]:
    """Stage 2: the confirmation of a profile must have the form of one."""
    return [
        Issue(("integrations", index, "profile_check"), "profile_check_invalid")
        for index, entry in enumerate(config.get("integrations", []))
        if entry.get("profile_check") is not None and not _profile_check_ok(entry["profile_check"])
    ]


def _empty_selections(raw: object) -> list[Issue]:
    """An `export_selection:` without content, for example with every line under it commented
    out. It must not count as no block, which sends everything; only the unchecked data can
    tell the two apart, the schema turns both into the default."""
    entries = raw.get("integrations") if isinstance(raw, Mapping) else None
    if not isinstance(entries, list):
        return []
    return [
        Issue(
            ("integrations", index, "export_selection"),
            "export_selection_invalid",
            {"reason": "empty"},
        )
        for index, entry in enumerate(entries)
        if isinstance(entry, Mapping)
        and "export_selection" in entry
        and entry["export_selection"] is None
    ]


def _ipv4(text: str) -> ipaddress.IPv4Address | None:
    try:
        return ipaddress.IPv4Address(text)
    except ValueError:
        return None


def _secret_text(value: object) -> str:
    return value.reveal() if isinstance(value, Secret) else str(value)


class _ResourceScan:
    """The resource checks of stage 2: what the entries seen so far have taken."""

    def __init__(self) -> None:
        self.issues: list[Issue] = []
        self.ids: set[str] = set()
        self.endpoints: set[str] = set()
        self.radios: set[str] = set()  # the Bluetooth radios, "" for the default one
        self.brokers: set[str] = set()  # several broker resources may use one broker
        self.broker_names: set[tuple[str, str, str]] = set()  # (endpoint, field, value)
        self.hardware: set[str] = set()

    def add(self, index: int, name: str, code: str, params: dict | None = None) -> None:
        self.issues.append(Issue(("resources", index, name), code, params or {}))

    def entry(self, index: int, entry: dict) -> None:
        kind = entry["kind"]
        if entry["id"] in self.ids:
            self.add(index, "id", "duplicate_id")
        self.ids.add(entry["id"])
        self._required_fields(index, entry, kind)
        self._serial_endpoint(index, entry, kind)
        if kind == "multicast":
            self._multicast_rules(index, entry)
        if kind == "bluetooth":
            self._bluetooth_rules(index, entry)
        self._bus_rules(index, entry, kind)
        self._credential_rules(index, entry, kind)
        if kind in ("tcp", "http", "mqtt"):
            self._host_rules(index, entry, kind)
        if entry["hardware_id"]:
            key = hardware_key(entry["hardware_id"])
            if key in self.hardware:
                self.add(index, "hardware_id", "duplicate_endpoint")
            self.hardware.add(key)

    def _required_fields(self, index: int, entry: dict, kind: str) -> None:
        if kind in ("serial", "serial_stream") and not entry["device"]:
            self.add(index, "device", "required_for_kind", {"kind": kind})
        if kind in ("tcp", "http", "mqtt") and not entry["host"]:
            self.add(index, "host", "required_for_kind", {"kind": kind})
        if kind == "multicast":
            for name in ("group", "port"):
                if not entry[name]:
                    self.add(index, name, "required_for_kind", {"kind": kind})
        if kind in ("serial", "tcp", "http", "mqtt", "bluetooth") and not entry["adapter"]:
            self.add(index, "adapter", "required_for_kind", {"kind": kind})

    def _serial_endpoint(self, index: int, entry: dict, kind: str) -> None:
        if kind in ("serial", "serial_stream") and entry["device"]:
            key = serial_key(entry["device"])
            if key in self.endpoints:
                self.add(index, "device", "duplicate_endpoint")
            self.endpoints.add(key)

    def _multicast_rules(self, index: int, entry: dict) -> None:
        for name in ("host", "device"):
            if entry[name]:
                self.add(index, name, "not_applicable")
        group = _ipv4(entry["group"])
        if entry["group"] and (group is None or not group.is_multicast):
            self.add(index, "group", "not_multicast_group")
        interface = _ipv4(entry["interface"])
        if entry["interface"] and (interface is None or interface.is_multicast):
            self.add(index, "interface", "not_ipv4_address")
        if group is not None and group.is_multicast and entry["port"]:
            key = multicast_key(entry["group"], entry["port"], entry["interface"])
            if key in self.endpoints:
                self.add(index, "group", "duplicate_endpoint")
            self.endpoints.add(key)

    def _bluetooth_rules(self, index: int, entry: dict) -> None:
        """One entry for each radio. Without `device` it is the first one that is switched on,
        which may be any: such an entry stands alone."""
        if entry["host"]:
            self.add(index, "host", "not_applicable")
        device = entry["device"]
        if device and not _BLUETOOTH_RADIO.fullmatch(device):
            self.add(index, "device", "not_bluetooth_radio")
            return
        if device in self.radios or (self.radios and (not device or "" in self.radios)):
            self.add(index, "device", "duplicate_endpoint")
        self.radios.add(device)

    def _bus_rules(self, index: int, entry: dict, kind: str) -> None:
        if entry["connections"] > 1 and (
            kind in ("serial", "serial_stream", "multicast", "bluetooth")
            or kind == "mqtt"
            or is_serial_bus(entry)
        ):
            self.add(index, "connections", "connections_not_allowed")
        if entry["serial_bus"] is not None and kind != "tcp":
            self.add(index, "serial_bus", "serial_bus_only_tcp")
        if kind == "tcp" and entry["serial_bus"] is False and entry["adapter"] == "modbus_rtu":
            self.add(index, "serial_bus", "serial_bus_required")

    def _credential_rules(self, index: int, entry: dict, kind: str) -> None:
        if kind not in ("http", "mqtt"):
            return
        if _secret_text(entry["password"]) and not _secret_text(entry["username"]):
            self.add(index, "password", "requires_username")
        if (entry["tls_ca_file"] or entry["tls_fingerprint"]) and not entry["tls"]:
            for name in ("tls_ca_file", "tls_fingerprint"):
                if entry[name]:
                    self.add(index, name, "requires_tls")
        elif entry["tls_ca_file"] and entry["tls_fingerprint"]:
            self.add(index, "tls_fingerprint", "tls_conflict")

    def _host_rules(self, index: int, entry: dict, kind: str) -> None:
        if "%" in entry["host"]:
            self.add(index, "host", "unsupported_host")
        if not entry["host"]:
            return
        port = entry["port"] or default_port(kind, entry.get("tls", False))
        key = tcp_key(entry["host"], port)
        if key in self.endpoints or (kind != "mqtt" and key in self.brokers):
            self.add(index, "host", "duplicate_endpoint")
        (self.brokers if kind == "mqtt" else self.endpoints).add(key)
        if kind == "mqtt":
            self._broker_names(index, entry, key)

    def _broker_names(self, index: int, entry: dict, key: str) -> None:
        # one broker takes one session per client id, and one status topic speaks for one
        for name, code in (
            ("client_id", "duplicate_client_id"),
            ("status_topic", "duplicate_status_topic"),
        ):
            value = entry.get(name) or ""
            if value and (key, name, value) in self.broker_names:
                self.add(index, name, code)
            self.broker_names.add((key, name, value))


def resource_checks(config: dict) -> list[Issue]:
    """Stage 2: resources need their kind's fields and must not share an endpoint."""
    scan = _ResourceScan()
    for index, entry in enumerate(config["resources"]):
        scan.entry(index, entry)
    return scan.issues


def status_topic_checks(config: dict) -> list[Issue]:
    """Stage 2: a broker resource with a status topic serves one integration only, because
    its Last Will and online status speak for that one."""
    with_status = {
        entry["id"]
        for entry in config["resources"]
        if entry["kind"] == "mqtt" and entry.get("status_topic")
    }
    issues: list[Issue] = []
    seen: set[str] = set()
    for index, entry in enumerate(config["integrations"]):
        resource = entry["connection"]["resource"]
        if resource not in with_status:
            continue
        if resource in seen:
            issues.append(
                Issue(
                    ("integrations", index, "connection", "resource"),
                    "status_topic_shared",
                    {"resource": resource},
                )
            )
        seen.add(resource)
    return issues


def _bad_address(address: object) -> bool:
    return isinstance(address, bool) or not (
        isinstance(address, str) or (isinstance(address, int) and address >= 0)
    )


def _wrong_address(address: object, bluetooth: bool) -> tuple[str, dict] | None:
    """Code and parameters of the problem of an address, None if it is fine."""
    if _bad_address(address):
        return "wrong_type", {"expected": "a number or text"}
    if bluetooth and not BLUETOOTH_ADDRESS.fullmatch(str(address)):
        return "not_bluetooth_address", {}
    return None


def _address_key(resource: str, address: object) -> tuple[str, str]:
    # a bus address written with leading zeros ("01") is the same address as 1
    text = str(address)
    # lstrip, not int(): int() refuses texts of more than 4300 digits
    numeric = text.isascii() and text.isdigit()
    if numeric:
        return (resource, text.lstrip("0") or "0")
    return (resource, text.upper() if BLUETOOTH_ADDRESS.fullmatch(text) else text)


def connection_checks(config: dict) -> list[Issue]:
    """Stage 2: a connection names a known resource and an address no one else uses there."""
    issues: list[Issue] = []
    known = {entry["id"] for entry in config["resources"]}
    # several integrations may share a broker: their addresses mean nothing to it
    shared = {entry["id"] for entry in config["resources"] if entry["kind"] == "mqtt"}
    radios = {entry["id"] for entry in config["resources"] if entry["kind"] == "bluetooth"}
    taken: set[tuple[str, str]] = set()
    for index, entry in enumerate(config["integrations"]):
        connection = entry["connection"]
        resource = connection["resource"]
        base = ("integrations", index, "connection")
        if resource and resource not in known:
            issues.append(Issue((*base, "resource"), "unknown_resource"))
        address = connection["address"]
        problem = _wrong_address(address, resource in radios)
        if problem is not None:
            issues.append(Issue((*base, "address"), *problem))
            continue
        if resource and resource not in shared:
            key = _address_key(resource, address)
            if key in taken:
                issues.append(Issue((*base, "address"), "duplicate_address"))
            taken.add(key)
    return issues


_ROLES = frozenset(default_catalog().roles.keys())  # "none" removes a role of the profile

# the keys of one entry under `outputs` of a device (core.outputs.OutputSetting)
_OUTPUT_FLAGS = ("allowed", "confirm", "withdrawn")
_OUTPUT_TEXTS = ("attached", "name")
_OUTPUT_NUMBERS = ("layout",)
_OUTPUT_NAME_LENGTH = 80


def _output_issues(raw: object, where: tuple) -> list[Issue]:
    """The form of the `outputs` of a device. Which outputs exist and what can be attached
    to them is not known here: an unknown `attached` only keeps its output locked, so that a
    typo does not stop the platform from starting its devices."""

    def invalid(path: tuple, reason: str) -> Issue:
        return Issue((*where, *path), "output_invalid", {"reason": reason})

    if not isinstance(raw, Mapping):
        return [invalid((), "not_a_mapping")]
    issues: list[Issue] = []
    for output, entry in raw.items():
        if not isinstance(entry, Mapping):
            issues.append(invalid((output,), "entry_not_a_mapping"))
            continue
        for key, value in entry.items():
            problem = _output_value_problem(key, value)
            if problem is not None:
                issues.append(invalid((output, key), problem))
    return issues


def _output_value_problem(key: object, value: object) -> str | None:
    """Why this key or value of an output entry is wrong, else None."""
    if key not in _OUTPUT_FLAGS + _OUTPUT_TEXTS + _OUTPUT_NUMBERS:
        return "unknown_key"
    if key in _OUTPUT_NUMBERS:
        # any other whole number is no finding: it only means no release
        return "not_an_integer" if isinstance(value, bool) or not isinstance(value, int) else None
    if key in _OUTPUT_FLAGS:
        return None if isinstance(value, bool) else "not_a_boolean"
    if not isinstance(value, str):
        return "not_text"
    if key == "name" and len(value) > _OUTPUT_NAME_LENGTH:
        return "too_long"
    return None


def _entity_schedules(
    raw: object, where: tuple, places: list[tuple[tuple, object]], issues: list[Issue]
) -> None:
    """The entity conditions under `where`: their schedules join `places`, their form
    problems `issues`."""
    if not isinstance(raw, Mapping):
        issues.append(Issue(where, "wrong_type", {"expected": "a mapping of points"}))
        return
    for point, item in raw.items():
        if not isinstance(item, Mapping) or not item or set(item) - {"schedules", "role"}:
            issues.append(Issue((*where, point), "condition_invalid"))
            continue
        role = item.get("role")
        if "role" in item and not (isinstance(role, str) and role in _ROLES):
            issues.append(Issue((*where, point, "role"), "role_unknown"))
        if "schedules" in item:
            places.append(((*where, point, "schedules"), item["schedules"]))


def _device_schedules(
    device: object, where: tuple, places: list[tuple[tuple, object]], issues: list[Issue]
) -> None:
    """One device entry: its schedules join `places`, its form problems `issues`."""
    if not isinstance(device, Mapping):
        issues.append(Issue(where, "wrong_type", {"expected": "a mapping"}))
        return
    for unknown in set(device) - {"schedules", "entities", "display", "outputs"}:
        issues.append(Issue((*where, unknown), "condition_invalid"))
    if "display" in device:
        raw = device["display"]
        # the points of a device are unknown here: check the shape only
        for reason in check_display(raw, raw if isinstance(raw, list | tuple) else ()):
            issues.append(Issue((*where, "display"), "display_invalid", {"reason": reason}))
    if "outputs" in device:
        issues += _output_issues(device["outputs"], (*where, "outputs"))
    if "schedules" in device:
        places.append(((*where, "schedules"), device["schedules"]))
    if "entities" in device:
        _entity_schedules(device["entities"], (*where, "entities"), places, issues)


def schedule_places(entry: Mapping, path: tuple) -> tuple[list[tuple[tuple, object]], list[Issue]]:
    """The places of an integration entry that hold schedules, as (path, raw schedules), and
    the issues of the form of `entities` and `devices`."""
    places: list[tuple[tuple, object]] = [((*path, "schedules"), entry.get("schedules", []))]
    issues: list[Issue] = []
    _entity_schedules(entry.get("entities", {}), (*path, "entities"), places, issues)
    devices = entry.get("devices", {})
    if not isinstance(devices, Mapping):
        issues.append(Issue((*path, "devices"), "wrong_type", {"expected": "a mapping of devices"}))
        return places, issues
    for key, device in devices.items():
        _device_schedules(device, (*path, "devices", key), places, issues)
    return places, issues


def _unknown_condition_plugins(raw: object, path: tuple, plugins: set[str]) -> list[Issue]:
    """The `when` conditions of valid schedules that name an entity of an unknown plugin."""
    issues: list[Issue] = []
    for number, schedule in enumerate(_raw_list(raw)):
        for position, condition in enumerate(schedule.get("when", [])):
            uid = condition.get("entity")
            if isinstance(uid, str) and uid.split(":", 1)[0] not in plugins:
                where = (*path, number, "when", position, "entity")
                issues.append(Issue(where, "entity_plugin_unknown"))
    return issues


def _integration_schedule_issues(entry: dict, index: int, plugins: set[str]) -> list[Issue]:
    issues: list[Issue] = []
    base = ("integrations", index)
    night = entry["availability"]["night_interval_seconds"]
    if 0 < night < 60:
        issues.append(
            Issue((*base, "availability", "night_interval_seconds"), "night_interval_invalid")
        )
    places, form = schedule_places(entry, base)
    issues += form
    for path, raw in places[1:]:  # an entity or a device: an empty list says nothing
        if isinstance(raw, list) and not raw:
            issues.append(Issue(path, "schedules_empty"))
    for path, raw in places:
        _, problems = parse_schedules(raw, path)
        issues += problems
        if not problems:
            issues += _unknown_condition_plugins(raw, path, plugins)
    return issues


def schedule_checks(config: dict) -> list[Issue]:
    """Stage 2: the schedules of all integrations, the plugins their entity conditions name,
    and the night interval."""
    issues: list[Issue] = []
    plugins = {entry["plugin"] for entry in config["integrations"]}
    for index, entry in enumerate(config["integrations"]):
        issues += _integration_schedule_issues(entry, index, plugins)
    return issues


def _raw_list(raw: object) -> list:
    return raw if isinstance(raw, list) else []


def automation_checks(config: dict) -> list[Issue]:
    """The automations: the form of every rule (what they point at is the engine's business)."""
    _, issues = parse_rules(config["automations"])
    return [Issue(("automations", *issue.path), issue.code, issue.params) for issue in issues]


def _schedule_location_issues(
    entry: dict, index: int, complete: bool, zone_name: object
) -> list[Issue]:
    """The schedules of an integration that need a location or time zone the config lacks."""
    issues: list[Issue] = []
    places, _ = schedule_places(entry, ("integrations", index))
    for path, raw in places:
        for number, schedule in enumerate(_raw_list(raw)):
            if not isinstance(schedule, Mapping):
                continue
            needs = _schedule_needs(schedule)
            if "location" in needs and not complete:
                issues.append(Issue((*path, number), "requires_location"))
            elif "timezone" in needs and zone_name is None:
                issues.append(Issue((*path, number), "requires_timezone"))
    return issues


def tls_checks(config: dict) -> list[Issue]:
    """Stage 2: a certificate comes with its key, and not with `tls: off`."""
    web = config["web"]
    issues: list[Issue] = []
    if bool(web["tls_cert"]) != bool(web["tls_key"]):
        issues.append(
            Issue(("web", "tls_key" if web["tls_cert"] else "tls_cert"), "tls_incomplete")
        )
    elif web["tls_cert"] and not web["tls"]:
        issues.append(Issue(("web", "tls"), "tls_off_with_certificate"))
    return issues


def location_checks(config: dict) -> list[Issue]:
    """Stage 2: the location is complete and its time zone exists; a device that is expected to
    be offline at night needs it."""
    issues: list[Issue] = []
    location = config["location"]
    latitude, longitude, name = location["latitude"], location["longitude"], location["timezone"]
    if (latitude is None) != (longitude is None):
        issues.append(Issue(("location",), "location_incomplete"))
    if name is not None:
        try:
            zone(name)
        except KeyError:
            issues.append(Issue(("location", "timezone"), "timezone_unknown"))
    complete = latitude is not None and longitude is not None and name is not None
    if not complete:
        for index, entry in enumerate(config["integrations"]):
            if entry["availability"]["offline_at_night"]:
                path = ("integrations", index, "availability", "offline_at_night")
                issues.append(Issue(path, "requires_location"))
    for index, entry in enumerate(config["integrations"]):
        issues += _schedule_location_issues(entry, index, complete, name)
    return issues


def _schedule_needs(schedule: Mapping) -> set[str]:
    """What a raw schedule needs from the location: the whole of it for the sun, the time
    zone for clock times."""
    conditions = [c for c in _raw_list(schedule.get("when")) if isinstance(c, Mapping)]
    if "sun" in schedule or any("sun" in c for c in conditions):
        return {"location"}
    if "at" in schedule or any("window" in c for c in conditions):
        return {"timezone"}
    return set()


def profile_checks(
    index: int,
    instance: Mapping,
    profiles: Mapping[str, DeviceProfile],
    resource_adapters: Mapping[str, str],
    readers_by_adapter: Mapping[str, str],
) -> list[Issue]:
    """Stage 2 for one integration entry, once plugins and adapters are known.

    `profiles` are the profiles of the entry's plugin by key, `resource_adapters` maps a
    resource id to its adapter name, `readers_by_adapter` an adapter name to the addressing
    its point reader serves (adapters without a reader are absent). Data only: this module
    imports nothing from the plugins. Paths start at `integrations`."""
    base = ("integrations", index)
    key = instance.get("profile", "")
    name = instance.get("variant", "")
    if not key:
        # a variant needs a profile to name it in
        return [Issue((*base, "profile"), "profile_unknown")] if name else []
    profile = profiles.get(key)
    if profile is None:
        return [Issue((*base, "profile"), "profile_unknown")]
    if not name:
        if len(profile.variants) > 1:
            return [Issue((*base, "variant"), "profile_without_variant")]
        variant = next(iter(profile.variants.values()), None)
    else:
        variant = profile.variants.get(name)
        if variant is None:
            return [Issue((*base, "variant"), "variant_unknown")]
    resource = instance.get("connection", {}).get("resource", "")
    # without a configured resource there is no adapter to ask
    if variant is not None and resource and resource in resource_adapters:
        adapter = resource_adapters[resource]
        if readers_by_adapter.get(adapter) != variant.addressing:
            return [Issue((*base, "variant"), "variant_needs_reader")]
    return []


CORE_CROSS_CHECKS: tuple[Check, ...] = (
    unique_integration_ids,
    resource_checks,
    connection_checks,
    status_topic_checks,
    location_checks,
    tls_checks,
    schedule_checks,
    export_selection_checks,
    profile_check_checks,
    automation_checks,
    notification_checks,
)


def default_settings() -> dict:
    settings, _ = validate(CORE_SCHEMA, {})
    return settings


def load_config(
    path: Path,
    secrets_path: Path | None = None,
    *,
    schema: Field = CORE_SCHEMA,
    cross_checks: Sequence[Check] = (),
    plausibility_checks: Sequence[Check] = (),
    version: VersionDocument | None = None,
) -> ConfigResult:
    """Load and check the configuration. With a version, the YAML file and the version
    are merged first (see confluxius.config.merge); issues name their source."""
    try:
        loaded = load_yaml(path)
    except YamlProblem as problem:
        return ConfigResult(None, [_from_problem(path, problem)])

    yaml_data = _without_language(path, schema, loaded.data)
    secrets, refused = _load_secrets(secrets_path)
    if refused is not None:
        return refused

    raw: object = yaml_data
    origins: Origins = {}
    if version is not None:
        content = _without_lost_password(from_json_secrets(version.content), secrets)
        converted = VersionDocument(version.revision, content)
        merged = merge(yaml_data, converted, loaded.lines)
        # clear text is reported whatever else the merge finds: a draft with other issues
        # is stored, and its secrets must never reach config.db
        merged.issues = [*merged.issues, *_clear_secrets(converted)]
        if merged.issues:
            return ConfigResult(None, merged.issues, path.name, loaded.lines, merged.origins)
        raw, origins = merged.data, merged.origins

    issues: list[Issue] = []
    data = _resolve_secrets(raw, (), secrets, issues)
    if not issues:
        data, issues = validate(schema, chats_as_text(data))
        issues += _empty_selections(raw)
    for checks in (cross_checks, plausibility_checks):
        if issues:
            break
        issues = [issue for check in checks for issue in check(data)]

    result = ConfigResult(data, [], path.name, loaded.lines, origins)
    if issues:
        result.config = None
        result.issues = [result.locate(issue) for issue in issues]
    return result


def _without_lost_password(content: object, secrets: Mapping) -> object:
    """A version whose password for the copy of the backups is not in the secrets file (after a
    restore of the data alone, for example), without it: the copy then stands still, but the
    platform runs. Any other missing secret stays an error."""
    storage = content.get("storage") if isinstance(content, Mapping) else None
    backup = storage.get("backup") if isinstance(storage, Mapping) else None
    remote = backup.get("remote") if isinstance(backup, Mapping) else None
    password = remote.get("password") if isinstance(remote, Mapping) else None
    if not isinstance(password, SecretRef) or password.name in secrets:
        return content
    log.warning("the password for the copy of the backups is missing in the secrets file")
    remote = {key: value for key, value in remote.items() if key != "password"}
    return {**content, "storage": {**storage, "backup": {**backup, "remote": remote}}}


def _without_language(path: Path, schema: Field, data: object) -> object:
    if schema is CORE_SCHEMA and isinstance(data, dict) and "language" in data:
        # the language lives in the master data (the database), never in the file
        log.warning("%s: `language` is ignored; set the language in the master data", path.name)
        return {key: value for key, value in data.items() if key != "language"}
    return data


def _load_secrets(secrets_path: Path | None) -> tuple[dict, ConfigResult | None]:
    """The secrets of the file next to the configuration, or the result that refuses them."""
    if secrets_path is None:
        return {}, None
    try:
        content = load_yaml(secrets_path, quote_problem=False).data
    except YamlProblem as problem:
        return {}, ConfigResult(None, [_from_problem(secrets_path, problem)])
    if isinstance(content, dict):
        return content, None
    if content is not None:
        issue = ConfigIssue(secrets_path.name, (), None, "secrets_not_mapping")
        return {}, ConfigResult(None, [issue])
    return {}, None


def _in_clear(entry: Mapping, names: Sequence[str]) -> list[str]:
    """The fields of `entry` that hold a value which is no reference."""
    return [
        name
        for name in names
        if entry.get(name) not in ("", None) and not isinstance(entry[name], SecretRef)
    ]


def _clear_issue(version: VersionDocument, path: tuple) -> ConfigIssue:
    from confluxius.config.merge import version_source

    source = version_source(version.revision)
    return ConfigIssue(source, path, None, "secret_in_clear", {"field": path[-1]})


def _clear_notification_secrets(version: VersionDocument) -> list[ConfigIssue]:
    content = version.content
    section = content.get(NOTIFICATIONS) if isinstance(content, Mapping) else None
    if not isinstance(section, Mapping):
        return []
    issues = []
    for block, names in (("ntfy", SECRET_FIELDS), ("telegram", TELEGRAM_SECRET_FIELDS)):
        target = section.get(block)
        if isinstance(target, Mapping):
            issues.extend(
                _clear_issue(version, (NOTIFICATIONS, block, name))
                for name in _in_clear(target, names)
            )
    return issues


def _clear_secrets(version: VersionDocument) -> list[ConfigIssue]:
    """A secret field of a resource or of the notifications in a version holds a reference,
    never clear text. Fields of plugin settings are checked by phase 10."""
    issues = _clear_notification_secrets(version)
    resources = version.content.get("resources") if isinstance(version.content, Mapping) else None
    if not isinstance(resources, list):
        return issues
    secret_fields = [name for name, spec in RESOURCE_SCHEMA.fields.items() if spec.secret]
    for index, entry in enumerate(resources):
        if isinstance(entry, Mapping):
            issues += [
                _clear_issue(version, ("resources", index, name))
                for name in _in_clear(entry, secret_fields)
            ]
    return issues


def _from_problem(path: Path, problem: YamlProblem) -> ConfigIssue:
    return ConfigIssue(path.name, (), problem.line, problem.code, problem.params)


def resolve_stored(raw: object, secrets_path: Path) -> object:
    """A part of a version with its references filled in ({} for nothing); None if a secret is
    missing or the secrets file cannot be read."""
    secrets, refused = _load_secrets(secrets_path)
    if refused is not None:
        return None
    issues: list[Issue] = []
    data = _resolve_secrets(from_json_secrets({} if raw is None else raw), (), secrets, issues)
    return None if issues else data


def _resolve_secrets(value: object, path: tuple, secrets: dict, issues: list[Issue]) -> object:
    if isinstance(value, SecretRef):
        if value.name not in secrets:
            issues.append(Issue(path, "unknown_secret", {"name": value.name}))
            return None
        return Secret(str(secrets[value.name]))
    if isinstance(value, dict):
        return {k: _resolve_secrets(v, (*path, k), secrets, issues) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_secrets(v, (*path, i), secrets, issues) for i, v in enumerate(value)]
    return value
