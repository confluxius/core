"""Setup declaration: how the device wizard sets a plugin up (phase 10d).

A plugin says what kind of connection it needs and in which order the wizard asks; the core
provides the steps (choosing a port, typing an address, listening, testing, naming) so that no
plugin has to build them. The plugin declares it as the class attribute `wizard`.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from confluxius.plugin_api.forms import Form

if TYPE_CHECKING:  # contracts imports this module for the `Plugin.wizard` annotation
    from confluxius.plugin_api.contracts import PluginKind

# "broker" (since 0.20.0): an export target at a message broker of its own
# "server" (since 0.23.0): an export target at an HTTP server; the login is among its settings
# "tcp" (since 0.26.0): Modbus over the network, with the modes a plugin lists in `tcp_modes`
# "multicast" (since 0.33.0): datagrams of a fixed multicast group, received and never sent
# "bluetooth" (since 0.33.3): devices one after the other over a Bluetooth radio
ATTACHMENT_KINDS = (
    "none",
    "serial_stream",
    "serial",
    "network",
    "broker",
    "server",
    "tcp",
    "multicast",
    "bluetooth",
)
# what `ExportIntegration.check_target` may find (since 0.23.0); each has a text of its own
TARGET_PROBLEMS = (
    "unreachable",
    "auth_required",
    "auth_failed",
    "not_allowed",
    "unknown_target",
    "not_recognized",
)
TLS_MODES = ("off", "optional", "required")
# "profile" (since 0.25.0): the person chooses one of the profiles of the plugin; before "connection"
CORE_STEPS = ("profile", "connection", "detect", "address", "test", "name")
FORM_PREFIX = "form:"


@dataclass(frozen=True, slots=True)
class Preset:
    """A counterpart the plugin fixes itself (a service on the internet). The user only picks
    one from a list and never types a host."""

    key: str
    label_key: str
    host: str
    port: int | None = None
    tls: bool = False


@dataclass(frozen=True, slots=True)
class TcpMode:
    """One way a device is reached over the network (kind `tcp`): the adapter of the resource,
    whether it is a serial bus behind a network adapter (RTU frames over the connection), the
    translation key of its name and the port the mode usually has."""

    key: str
    adapter: str
    serial_bus: bool
    label_key: str
    default_port: int | None = None


# the two ways most Modbus devices are reached over the network (since 0.33.2); the plugin brings
# the texts `mode.modbus_tcp` and `mode.rtu_over_tcp` in its language files
MODBUS_TCP = TcpMode("modbus_tcp", "modbus_tcp", False, "mode.modbus_tcp", 502)
RTU_OVER_TCP = TcpMode("rtu_over_tcp", "modbus_rtu", True, "mode.rtu_over_tcp", 502)


@dataclass(frozen=True, slots=True)
class Multicast:
    """The fixed group and port of the kind `multicast` (an IPv4 address in 224.0.0.0/4)."""

    group: str
    port: int


@dataclass(frozen=True, slots=True)
class Heard:
    """A sender the wizard heard in a datagram: the address the device is set up with (for
    example a serial number), a short name and a one-line summary for the list."""

    address: str
    label: str
    summary: str


@dataclass(frozen=True, slots=True)
class Recognized:
    """A device the wizard found by its Bluetooth name: manufacturer and model for the list, and
    the name of the profile of the plugin that reads it."""

    label: str
    profile: str


@dataclass(frozen=True, slots=True)
class Attachment:
    """What the plugin connects to. With several `kinds` the wizard asks first which one."""

    kinds: tuple[str, ...] = ("none",)
    adapter: str = ""  # the protocol adapter of a `serial`, `network` or `bluetooth` connection
    defaults: Mapping[str, object] = field(default_factory=dict)  # line settings of a `serial` bus
    shared: bool = False  # several devices on the same bus
    default_port: int | None = None  # of a `network` connection
    tls: str = "off"
    auth: bool = False  # the device may ask for a user name and a password
    presets: tuple[Preset, ...] = ()
    tcp_modes: tuple[TcpMode, ...] = ()  # of the kind `tcp`; the wizard asks if there are several
    multicast: Multicast | None = None  # of the kind `multicast`: the group to listen to


@dataclass(frozen=True, slots=True)
class Setup:
    attachment: Attachment
    steps: tuple[str, ...]  # core steps, or `form:<key>` for a step of the plugin's own form
    # the step `detect` at a `multicast` attachment: names the sender of one datagram, or None
    identify: Callable[[bytes], Heard | None] | None = None
    # the step `detect` at a `bluetooth` attachment: the device behind a Bluetooth name, or None
    recognize: Callable[[str], Recognized | None] | None = None


def check_setup(
    setup: Setup, form: Form | None, kind: PluginKind, profile_count: int | None = None
) -> list[str]:
    """The problems of a declaration as English text; empty means it is valid.

    `profile_count` is the number of profiles the plugin brings; the step "profile" needs two.
    None: not checked."""
    attachment = setup.attachment
    kinds = attachment.kinds
    problems = _kind_problems(attachment)
    problems += _tcp_problems(attachment)
    problems += _multicast_problems(attachment)
    problems += _bluetooth_problems(attachment)
    if attachment.presets:
        problems += _preset_problems(attachment)
    step_problems, seen = _step_problems(setup.steps, form)
    problems += step_problems
    problems += _connection_problems(setup, seen)
    if "profile" in seen and profile_count is not None and profile_count < 2:
        problems.append("step 'profile' needs a plugin with at least two profiles")
    if "broker" in kinds:
        problems += _broker_problems(setup, form, kind)
    if "server" in kinds:
        problems += _server_problems(attachment, kind)
    return problems


def _kind_problems(attachment: Attachment) -> list[str]:
    """The kinds of the attachment and its tls mode."""
    problems: list[str] = []
    kinds = attachment.kinds
    if not kinds:
        problems.append("attachment has no kinds")
    if len(set(kinds)) != len(kinds):
        problems.append("attachment kinds are listed more than once")
    for item in kinds:
        if item not in ATTACHMENT_KINDS:
            problems.append(f"unknown attachment kind '{item}'")
    if attachment.tls not in TLS_MODES:
        problems.append(f"unknown tls mode '{attachment.tls}'")
    return problems


def _tcp_problems(attachment: Attachment) -> list[str]:
    """The modes of the kind `tcp`: at least one with it, none without it; unique keys, an
    adapter each and a valid port."""
    problems: list[str] = []
    modes = attachment.tcp_modes
    if "tcp" in attachment.kinds and not modes:
        problems.append("attachment kind 'tcp' needs at least one tcp mode")
    if modes and "tcp" not in attachment.kinds:
        problems.append("tcp modes need the attachment kind 'tcp'")
    if len({mode.key for mode in modes}) != len(modes):
        problems.append("tcp mode keys are not unique")
    for mode in modes:
        if not mode.adapter:
            problems.append(f"tcp mode '{mode.key}' has no adapter")
        elif mode.adapter == "modbus_rtu" and not mode.serial_bus:
            # the engine refuses RTU frames on a tcp resource whose serial bus is switched off
            problems.append(f"tcp mode '{mode.key}' uses modbus_rtu without a serial bus")
        if mode.default_port is not None and not 1 <= mode.default_port <= 65535:
            problems.append(f"tcp mode '{mode.key}' has an invalid port")
    return problems


def _multicast_problems(attachment: Attachment) -> list[str]:
    """The kind `multicast` stands alone and needs a group of 224.0.0.0/4 and a valid port;
    the group without the kind is a mistake."""
    problems: list[str] = []
    group = attachment.multicast
    if "multicast" not in attachment.kinds:
        if group is not None:
            problems.append("multicast needs the attachment kind 'multicast'")
        return problems
    if attachment.kinds != ("multicast",):
        problems.append("the attachment kind 'multicast' stands alone")
    if group is None:
        problems.append("attachment kind 'multicast' needs a multicast group and port")
        return problems
    try:
        address = ipaddress.IPv4Address(group.group)
    except ValueError:
        address = None
    if address is None or not address.is_multicast:
        problems.append(f"multicast group '{group.group}' is not an IPv4 multicast address")
    if not 1 <= group.port <= 65535:
        problems.append("multicast port is invalid")
    return problems


def _bluetooth_problems(attachment: Attachment) -> list[str]:
    """The kind `bluetooth` stands alone and needs an adapter."""
    problems: list[str] = []
    if "bluetooth" not in attachment.kinds:
        return problems
    if attachment.kinds != ("bluetooth",):
        problems.append("the attachment kind 'bluetooth' stands alone")
    if not attachment.adapter:
        problems.append("attachment kind 'bluetooth' needs an adapter")
    return problems


def _preset_problems(attachment: Attachment) -> list[str]:
    """The presets: only for a network connection, each with a unique key, a host and a
    valid port."""
    problems: list[str] = []
    if "network" not in attachment.kinds:
        problems.append("presets need the attachment kind 'network'")
    keys: set[str] = set()
    for preset in attachment.presets:
        if not preset.key:
            problems.append("a preset has an empty key")
        if not preset.host:
            problems.append(f"preset '{preset.key}' has no host")
        if preset.port is not None and not 1 <= preset.port <= 65535:
            problems.append(f"preset '{preset.key}' has an invalid port")
        if preset.key in keys:
            problems.append(f"preset key '{preset.key}' is not unique")
        keys.add(preset.key)
    return problems


def _step_problems(steps: tuple[str, ...], form: Form | None) -> tuple[list[str], set[str]]:
    """Each step once, a core step or one of the form; also returns the steps seen."""
    problems: list[str] = []
    form_keys = {step.key for step in form.steps} if form is not None else set()
    seen: set[str] = set()
    for step in steps:
        if step in seen:
            problems.append(f"step '{step}' appears more than once")
        seen.add(step)
        if step.startswith(FORM_PREFIX):
            if step[len(FORM_PREFIX) :] not in form_keys:
                problems.append(f"step '{step}' names no step of the plugin's form")
        elif step not in CORE_STEPS:
            problems.append(f"unknown step '{step}'")
    return problems, seen


def _connection_problems(setup: Setup, seen: set[str]) -> list[str]:
    """The core steps against the attachment kinds, and their order around `connection`."""
    problems: list[str] = []
    kinds = setup.attachment.kinds
    if "detect" in seen:
        problems += _detect_problems(setup)
    if "address" in seen and not (kinds and set(kinds) <= {"serial", "tcp"}):
        problems.append("step 'address' needs the attachment kind 'serial' or 'tcp'")

    only_none = kinds == ("none",)
    if only_none and "test" in seen:
        problems.append("step 'test' needs a connection to test")
    one_preset = len(setup.attachment.presets) == 1
    if "connection" not in seen and not only_none and not one_preset:
        problems.append("step 'connection' is missing")
    return problems + _order_problems(setup)


def _detect_problems(setup: Setup) -> list[str]:
    """The kinds the wizard can detect at, and what it needs from the plugin for it."""
    kinds = setup.attachment.kinds
    if kinds not in (("serial_stream",), ("multicast",), ("bluetooth",)):
        return [
            "step 'detect' needs the attachment kind 'serial_stream', 'multicast' or 'bluetooth'"
        ]
    if kinds == ("multicast",) and setup.identify is None:
        return ["step 'detect' at the attachment kind 'multicast' needs identify"]
    if kinds == ("bluetooth",) and setup.recognize is None:
        return ["step 'detect' at the attachment kind 'bluetooth' needs recognize"]
    return []


def _order_problems(setup: Setup) -> list[str]:
    """The order of the core steps around `connection`."""
    problems: list[str] = []
    order = [step for step in setup.steps if step in CORE_STEPS]
    if "connection" not in order:
        return problems
    if "profile" in order and order.index("profile") > order.index("connection"):
        problems.append("step 'profile' must come before step 'connection'")
    for after in ("detect", "address", "test", "name"):
        if after in order and order.index(after) < order.index("connection"):
            problems.append(f"step '{after}' must come after step 'connection'")
    return problems


def _server_problems(attachment: Attachment, kind: PluginKind) -> list[str]:
    """The platform sets up the connection of such a target itself, without TLS and without a
    login: it needs the adapter and the port."""
    from confluxius.plugin_api.contracts import PluginKind as Kind  # contracts imports this

    problems: list[str] = []
    if kind != Kind.EXPORT:
        problems.append("the attachment kind 'server' is for export plugins")
    if attachment.kinds != ("server",):
        problems.append("the attachment kind 'server' stands alone")
    if not attachment.adapter:
        problems.append("a server attachment needs an adapter")
    if attachment.default_port is None:
        problems.append("a server attachment needs a default port")
    if attachment.auth or attachment.tls != "off":
        problems.append("a server attachment has no tls and no login of the connection")
    if attachment.presets:
        problems.append("a server attachment has no presets")
    return problems


def _broker_problems(setup: Setup, form: Form | None, kind: PluginKind) -> list[str]:
    """The platform sets up the connection of such a target itself: it needs the adapter and
    the base topic, under which the status topic of the connection lies."""
    from confluxius.plugin_api.contracts import PluginKind as Kind  # contracts imports this

    attachment = setup.attachment
    problems: list[str] = []
    if kind != Kind.EXPORT:
        problems.append("the attachment kind 'broker' is for export plugins")
    if attachment.kinds != ("broker",):
        problems.append("the attachment kind 'broker' stands alone")
    if not attachment.adapter:
        problems.append("a broker attachment needs an adapter")
    if attachment.presets:
        problems.append("a broker attachment has no presets")
    if form is None or not any("base_topic" in step.fields for step in form.steps):
        problems.append("a broker attachment needs a form step with the field 'base_topic'")
    return problems
