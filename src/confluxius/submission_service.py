"""Capture for a missing device, as the web interface asks for it.

A draft holds the captures of one device in memory until the person has saved the file. It may
hold registers with a serial number, so only `preview` shows anything of it, built through
`submission.draft`. Nothing is written to a disk, to the configuration or to the database, and
nothing is sent anywhere. A password lives only as long as the capture that uses it. Capture,
connection test and listening exclude each other."""

from __future__ import annotations

import re
import secrets
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Any

from confluxius.core.clock import Clock, within
from confluxius.core.netguard import check_target
from confluxius.core.tool_errors import ToolError
from confluxius.listen import ListenError, SerialSettings
from confluxius.platform.ports import port_denied
from confluxius.plugin_api import Credentials, Secret
from confluxius.submission.anonymize_data import Span
from confluxius.submission.capture_http import MAX_ADDRESSES, capture_http, parse_url
from confluxius.submission.capture_modbus import ModbusReading, parse_span, read_modbus
from confluxius.submission.capture_pi import COMMANDS as PI_COMMANDS
from confluxius.submission.capture_pi import IDENTITY as PI_IDENTITY
from confluxius.submission.capture_pi import capture_pi
from confluxius.submission.capture_serial import capture_serial
from confluxius.submission.draft import Capture, Edit, build
from confluxius.submission.format import (
    CONNECTIONS,
    MAX_READINGS,
    MAX_SNAPSHOTS,
    READING_KINDS,
    SubmissionError,
    dumps,
    suggested_name,
)
from confluxius.submission.link import CaptureError, DirectLink
from confluxius.submission.text import clean_controls, remove_words, scrub
from confluxius.submission.view import view
from confluxius.transports.serial import SerialTransport
from confluxius.transports.tcp import TcpTransport

MAX_DRAFTS = 4
DRAFT_SECONDS = 7200.0  # since the draft was used last
CAPTURE_SECONDS = 180.0
MODBUS_SECONDS = 2.0  # per answer
PI_SECONDS = 3.0  # per answer of a device with a PI protocol
MAX_TEXT = 300
MAX_LONG_TEXT = 2000  # the note and addresses
MAX_RANGES = 20
MAX_WORDS = 20
_MAX_BAUDRATE = 4_000_000
_LISTEN_SECONDS = 60.0  # with the settings of the device given there is only one to listen with
# a word to blank out: no quote and no backslash, which would break a stored JSON answer
_WORD = re.compile(r"[\w .\-]{3,300}")
_SHORT_FACTS = ("manufacturer", "model", "firmware", "device_type", "document_title")
_LONG_FACTS = ("document_url", "note")

_Work = Callable[[], Awaitable[Any]]


@dataclass
class _Draft:
    connection: str
    captures: list[Capture]
    used: float


def _require(condition: object, code: str = "invalid_parameter") -> None:
    if not condition:
        raise ToolError(code)


def _object(value: object, required: Collection[str], optional: Collection[str] = ()) -> dict:
    _require(isinstance(value, dict))
    assert isinstance(value, dict)
    _require(set(required) <= set(value) <= {*required, *optional})
    return value


def _text(value: object, limit: int = MAX_TEXT, *, empty: bool = True) -> str:
    _require(isinstance(value, str) and len(value) <= limit)
    assert isinstance(value, str)
    _require(empty or value.strip())
    return value


def _number(value: object, lowest: int, highest: int) -> int:
    _require(type(value) is int)  # a bool is not a number here
    assert isinstance(value, int)
    _require(lowest <= value <= highest)
    return value


def _serial_settings(value: object) -> SerialSettings:
    """The settings of a device that is only listened to: all four, nothing else."""
    given = _object(value, ("baudrate", "bytesize", "parity", "stopbits"))
    _require(given["parity"] in ("N", "E", "O"))
    return SerialSettings(
        _number(given["baudrate"], 1, _MAX_BAUDRATE),
        _number(given["bytesize"], 7, 8),
        given["parity"],
        _number(given["stopbits"], 1, 2),
    )


def _suspect(result: object) -> bool:
    """Whether a serial capture hints at wrong line settings."""
    if not isinstance(result, tuple):
        return False
    return any("suspect" in entry for entry in result[0].get("captures", ()))


def _list(value: object, limit: int) -> list:
    _require(isinstance(value, list) and len(value) <= limit)
    assert isinstance(value, list)
    return value


def _flag(value: object) -> bool:
    _require(isinstance(value, bool))
    return bool(value)


def _spans(value: object) -> list[Span]:
    spans = []
    for entry in _list(value, MAX_RANGES):
        item = _object(entry, ("table", "start", "count"))
        start, count = item["start"], item["count"]
        _require(type(start) is int and type(count) is int, "invalid_range")
        try:
            spans.append(parse_span(f"{_text(item['table'])}:{start}:{count}"))
        except ValueError:
            raise ToolError("invalid_range") from None
    return spans


def _readings(value: object) -> tuple[tuple[str, str, str, str], ...]:
    readings = []
    for entry in _list(value, MAX_READINGS):
        item = _object(entry, ("name", "value", "unit", "kind"))
        _require(item["kind"] in READING_KINDS)
        name = _text(item["name"], empty=False)
        typed = _text(item["value"], empty=False)
        readings.append((name, typed, _text(item["unit"]), item["kind"]))
    return tuple(readings)


def _facts(value: object) -> dict[str, str]:
    given = _object(value, (), (*_SHORT_FACTS, *_LONG_FACTS))
    return {
        key: _text(text, MAX_LONG_TEXT if key in _LONG_FACTS else MAX_TEXT)
        for key, text in given.items()
    }


def _edits(value: object, captures: int) -> tuple[list[str], list[Edit]]:
    given = _object(value, (), ("words", "captures"))
    words = [_text(word) for word in _list(given.get("words", []), MAX_WORDS)]
    _require(all(_WORD.fullmatch(word) for word in words))
    edits = []
    for entry in _list(given.get("captures", []), captures):
        item = _object(entry, (), ("drop", "blank", "keep"))
        edits.append(
            Edit(
                drop=_flag(item.get("drop", False)),
                blank=tuple(_spans(item.get("blank", []))),
                keep=tuple(_spans(item.get("keep", []))),
            )
        )
    return words, edits


class SubmissionService:
    def __init__(
        self,
        ports: Callable[[], Awaitable[list[dict[str, Any]]]],
        clock: Clock,
        *,
        version: str,
        blocked: Callable[[], bool] = lambda: False,
        netcheck: Callable[..., Awaitable[str]] = check_target,
        own_ports: Callable[[], Collection[int]] = lambda: (),
        serial_capture: Callable[..., Awaitable[tuple]] = capture_serial,
        serial_transport: Callable[..., Any] = SerialTransport,
    ) -> None:
        self._ports = ports
        self._clock = clock
        self._version = version
        self._blocked = blocked  # the connection test or listening holds the ports
        self._netcheck = netcheck
        self._own_ports = own_ports
        self._serial_capture = serial_capture
        self._serial_transport = serial_transport
        self._drafts: dict[str, _Draft] = {}
        self._capturing = False

    @property
    def capturing(self) -> bool:
        return self._capturing

    # --- drafts ------------------------------------------------------------------------------

    def _expire(self) -> None:
        now = self._clock.monotonic()
        for key in [k for k, d in self._drafts.items() if now - d.used > DRAFT_SECONDS]:
            del self._drafts[key]

    def _draft(self, draft_id: str) -> _Draft:
        self._expire()
        draft = self._drafts.get(draft_id)
        if draft is None:
            raise ToolError("unknown_draft")
        draft.used = self._clock.monotonic()
        return draft

    def _store(self, draft: _Draft) -> str:
        self._expire()
        while len(self._drafts) >= MAX_DRAFTS:
            del self._drafts[min(self._drafts, key=lambda k: self._drafts[k].used)]
        draft_id = secrets.token_urlsafe(16)  # a draft holds raw registers
        self._drafts[draft_id] = draft
        return draft_id

    def discard(self, draft_id: str) -> None:
        self._drafts.pop(draft_id, None)

    def _build(
        self, facts: Mapping[str, str], connection: str, captures: list[Capture], **edits: Any
    ) -> dict[str, Any]:
        try:
            return build(
                facts,
                connection,
                captures,
                created=self._clock.utc_now().date().isoformat(),
                program_version=self._version,
                **edits,
            )
        except SubmissionError as error:
            renamed = {"invalid_file": "invalid_facts", "no_registers": "invalid_range"}
            code = renamed.get(error.code, error.code)
            raise ToolError(code) from None

    # --- the capture -------------------------------------------------------------------------

    async def capture(self, body: object) -> dict[str, Any]:
        given = _object(body, ("draft", "connection", "label", "readings", "params"))
        draft_id = None if given["draft"] is None else _text(given["draft"])
        connection = given["connection"]
        _require(connection in CONNECTIONS)
        label, readings = _text(given["label"]), _readings(given["readings"])
        work = self._work(connection, given["params"])
        if self._capturing or self._blocked():
            raise ToolError("setup_busy")
        self._capturing = True  # before the first await: no second job slips in
        try:
            before: list[Capture] = []
            if draft_id is not None:
                draft = self._draft(draft_id)
                _require(draft.connection == connection, "connection_differs")
                _require(len(draft.captures) < MAX_SNAPSHOTS, "too_many_snapshots")
                before = draft.captures
            result = await self._read(connection, work)
            taken_at = self._clock.utc_now().isoformat(timespec="seconds")
            captures = [*before, Capture(taken_at, label, readings, result)]
            # built once with names that cannot fail, to hold the limit of the file now
            doc = self._build({"manufacturer": "x", "model": "x"}, connection, captures)
            stored = _Draft(connection, captures, self._clock.monotonic())
            if draft_id is None:
                draft_id = self._store(stored)
            else:
                _require(draft_id in self._drafts, "unknown_draft")  # discarded meanwhile
                self._drafts[draft_id] = stored
        finally:
            self._capturing = False
        return {
            "draft": draft_id,
            "snapshots": len(captures),
            "state": doc["anonymization"]["state"],
            "replaced": doc["anonymization"]["replaced"],
            # mostly 0x00 or 0xFF: the line settings are probably wrong
            "suspect": _suspect(result),
        }

    async def check(self, body: object) -> dict[str, Any]:
        """Whether the device can be read with these settings, before the person types its
        values: the same read as a capture, kept nowhere. A device that is only listened to, or
        not known, is not asked."""
        given = _object(body, ("connection", "params"))
        connection = given["connection"]
        _require(connection in CONNECTIONS)
        work = self._work(connection, given["params"], probe=True)
        if connection in ("other", "serial_listen"):
            return {"ok": True}
        if self._capturing or self._blocked():
            raise ToolError("setup_busy")
        self._capturing = True  # before the first await: no second job slips in
        try:
            await self._read(connection, work)
        finally:
            self._capturing = False
        return {"ok": True}

    async def _read(self, connection: str, work: _Work) -> Any:
        try:
            return await within(self._clock, work(), CAPTURE_SECONDS)
        except TimeoutError:
            raise ToolError("timeout") from None
        except ListenError as error:
            code = "port_busy" if error.code == "port_configured" else error.code
            raise ToolError(code) from None
        except CaptureError as error:
            serial = connection == "modbus_rtu" and error.code == "unreachable"
            raise ToolError("resource_unavailable" if serial else error.code) from None

    def _work(self, connection: str, params: object, *, probe: bool = False) -> _Work:
        """The capture to run; the shape of `params` is checked here, before anything starts.
        `probe`: only what tells whether the device answers (the check before a capture)."""
        if connection == "other":
            _object(params, ())

            async def nothing() -> tuple:
                return {}, "checked", []

            return nothing
        if connection == "serial_listen":
            given = _object(params, ("device",), ("settings",))
            device = _text(given["device"], empty=False)
            fixed = _serial_settings(given["settings"]) if "settings" in given else None

            async def listen() -> tuple:
                await self._check_port(device)
                if fixed is None:  # a meter: the usual settings are tried one after the other
                    return await self._serial_capture(device, clock=self._clock)
                return await self._serial_capture(
                    device,
                    clock=self._clock,
                    settings=(fixed,),
                    seconds=_LISTEN_SECONDS,
                    timed=True,
                )

            return listen
        if connection == "http":
            return self._http(params)
        if connection == "pi_query":
            return self._pi(params, PI_IDENTITY if probe else PI_COMMANDS)
        return self._modbus(connection == "modbus_tcp", params)

    async def _check_port(self, device: str) -> None:
        """The port must be listed, no resource may use it, and this process may open it."""
        listed = {
            name: port for port in await self._ports() for name in (port["device"], port["path"])
        }
        port = listed.get(device)
        if port is None:
            raise ToolError("unknown_port")
        _require(not str(port.get("busy") or "").startswith("resource:"), "port_busy")
        _require(not port_denied(device), "port_denied")

    async def _checked(self, host: str, port: int) -> str:
        """The address to connect to: in the home network, never this platform itself."""
        return await self._netcheck(host, port, own_ports=set(self._own_ports()))

    def _modbus(self, tcp: bool, params: object) -> _Work:
        shared = ("unit", "ranges", "sunspec")
        settings: dict[str, Any] = {}
        host, port, device = "", 0, ""
        if tcp:
            given = _object(params, ("host", *shared), ("port",))
            host = _text(given["host"], empty=False).strip()
            port = _number(given.get("port", 502), 1, 65535)
        else:
            line = ("device", "baudrate", "bytesize", "parity", "stopbits")
            given = _object(params, (*line, *shared), ("sole_master",))
            device = _text(given["device"], empty=False)
            _require(given["parity"] in ("N", "E", "O"))
            settings = {
                "baudrate": _number(given["baudrate"], 1, _MAX_BAUDRATE),
                "bytesize": _number(given["bytesize"], 7, 8),
                "parity": given["parity"],
                "stopbits": _number(given["stopbits"], 1, 2),
            }
            _require(given.get("sole_master") is True, "sole_master_required")
        unit = _number(given["unit"], 1, 247)
        ranges, sunspec = _spans(given["ranges"]), _flag(given["sunspec"])
        _require(ranges or sunspec, "invalid_range")

        async def run() -> ModbusReading:
            if tcp:
                address = await self._checked(host, port)
                transport: Any = TcpTransport(self._clock, address, port)
            else:
                await self._check_port(device)
                transport = self._serial_transport(device, **settings)
            link = DirectLink(transport, address=str(unit), response_timeout=MODBUS_SECONDS)
            try:
                return await read_modbus(
                    link, tcp=tcp, ranges=ranges, sunspec=sunspec, clock=self._clock
                )
            finally:
                await link.close()

        return run

    def _pi(self, params: object, commands: Any) -> _Work:
        """A device with a PI protocol, at a serial port (8N1) or behind a network adapter that
        passes the serial line through."""
        _require(isinstance(params, dict))
        assert isinstance(params, dict)
        network = "host" in params
        given = _object(params, ("host", "port") if network else ("device", "baudrate"))
        if network:
            host = _text(given["host"], empty=False).strip()
            port = _number(given["port"], 1, 65535)
        else:
            device = _text(given["device"], empty=False)
            baudrate = _number(given["baudrate"], 1, _MAX_BAUDRATE)

        async def run() -> tuple:
            if network:
                address = await self._checked(host, port)
                transport: Any = TcpTransport(self._clock, address, port)
            else:
                await self._check_port(device)
                line = {"bytesize": 8, "parity": "N", "stopbits": 1}
                transport = self._serial_transport(device, baudrate=baudrate, **line)
            link = DirectLink(transport, response_timeout=PI_SECONDS)
            try:
                return await capture_pi(link, commands=commands)
            finally:
                await link.close()

        return run

    def _http(self, params: object) -> _Work:
        given = _object(params, ("urls",), ("username", "password"))
        urls = given["urls"]
        _require(isinstance(urls, list) and urls)
        _require(len(urls) <= MAX_ADDRESSES, "too_many_addresses")
        try:
            targets = [parse_url(_text(url, MAX_LONG_TEXT, empty=False)) for url in urls]
        except ValueError:
            raise ToolError("unsupported_host") from None
        username = _text(given.get("username", ""))
        password = _text(given.get("password", ""))
        _require(username or not password)
        credentials = Credentials(username, Secret(password)) if username else None

        async def run() -> tuple:
            return await capture_http(
                targets, clock=self._clock, credentials=credentials, check=self._checked
            )

        return run

    # --- the preview -------------------------------------------------------------------------

    def preview(self, body: object) -> dict[str, Any]:
        given = _object(body, ("draft", "facts", "edits"))
        draft = self._draft(_text(given["draft"]))
        facts = _facts(given["facts"])
        words, edits = _edits(given["edits"], len(draft.captures))
        doc = self._build(facts, draft.connection, draft.captures, edits=edits, words=words)
        captures = []
        for index, capture in enumerate(draft.captures):
            blocks = []
            if isinstance(capture.result, ModbusReading):
                blocks = [
                    {key: block[key] for key in ("table", "start", "count")}
                    for block in capture.result.blocks
                    if "registers" in block
                ]
            dropped = index < len(edits) and edits[index].drop
            label = remove_words(scrub(capture.label), words)
            captures.append({"label": label, "dropped": dropped, "blocks": blocks})
        return {
            "filename": suggested_name(doc),
            "text": dumps(doc).decode("utf-8"),
            "view": clean_controls(view(doc)),
            "state": doc["anonymization"]["state"],
            "replaced": doc["anonymization"]["replaced"],
            "has_readings": any(entry["readings"] for entry in doc["snapshots"]),
            "captures": captures,
        }
