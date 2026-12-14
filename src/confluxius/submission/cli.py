"""`confluxius capture …`: writes or extends a submission file, or shows one.

Exit codes: 0 written (or shown), 1 wrong call or configuration, 2 nothing could be read.
Nothing is written to the configuration or the database, and nothing is sent anywhere."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import math
import os
import re
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

from confluxius.core.clock import SystemClock
from confluxius.core.netguard import check_target
from confluxius.core.tool_errors import ToolError
from confluxius.listen import ListenError, configured_user
from confluxius.plugin_api import Credentials, Secret
from confluxius.submission.anonymize_data import Span
from confluxius.submission.capture_http import capture_http, parse_url
from confluxius.submission.capture_modbus import SUNSPEC_LEAST, capture_modbus, parse_span
from confluxius.submission.capture_serial import capture_serial
from confluxius.submission.format import (
    MAX_FILE_BYTES,
    MAX_READINGS,
    MAX_REGISTERS,
    MAX_SNAPSHOTS,
    READING_KINDS,
    SubmissionError,
    add_snapshot,
    dumps,
    loads,
    new_submission,
    snapshot,
    suggested_name,
)
from confluxius.submission.link import CaptureError, DirectLink
from confluxius.submission.text import clean_controls
from confluxius.submission.view import view
from confluxius.transports.serial import SerialTransport
from confluxius.transports.tcp import TcpTransport

EXIT_OK, EXIT_USAGE, EXIT_NOTHING = 0, 1, 2
RESPONSE_SECONDS = 2.0
_MODBUS_PORT = 502
_SERIAL_FORMAT = re.compile(r"([78])([NEO])([12])")
_KIND_OF_UNIT = {"kwh": "counter", "wh": "counter", "mwh": "counter", "w": "power", "kw": "power"}
_CONNECTIONS = {
    "serial": "serial_listen",
    "modbus-tcp": "modbus_tcp",
    "modbus-rtu": "modbus_rtu",
    "http": "http",
    "other": "other",
}
_MESSAGES = {
    "unreachable": "the device cannot be reached",
    "no_answer": "no answer from the device (check address, unit id, settings and cabling)",
    "all_rejected": "the device rejected every request (check tables, addresses and paths)",
    "no_sunspec": "the device answers but has no SunSpec map: give a register range from its manual",
    "login_refused": "the device refused the login (check user name and password)",
    "document_not_public": "a document address must be public, not one of your home network",
    "too_many_registers": "at most 2000 registers per capture",
    "too_many_addresses": "at most 5 addresses per capture",
    "invalid_file": "this is not a valid submission file, or a value is not allowed",
    "too_many_snapshots": "the file already holds 3 snapshots",
    "file_too_large": "the file would grow beyond 2 MB",
    "connection_differs": "the file was made with another kind of connection",
    "port_configured": "a configured device uses this port",
    "resource_unavailable": "the port cannot be opened",
    "address_not_allowed": "only addresses in the home network are allowed",
    "unsupported_host": "this host name or port is not supported",
    "invalid_request": "this request cannot be sent: check the address for unusual characters",
}

ConfiguredDevices = Callable[[Path | None], "dict[str, str] | None"]

_SPAN = "TABLE:START:COUNT"


class _Usage(Exception):
    """A call that cannot be carried out; the text says why."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"error: {message}\n")


def _parser() -> _Parser:
    common = _Parser(add_help=False)
    common.add_argument("--manufacturer", help="needed for a new file")
    common.add_argument("--model", help="needed for a new file")
    common.add_argument("--firmware", default="")
    common.add_argument("--device-type", default="", help="for example meter or inverter")
    common.add_argument(
        "--document",
        action="append",
        default=[],
        metavar="TITLE=URL",
        help="manual or register list",
    )
    common.add_argument("--note", default="")
    common.add_argument("--label", default="", help="what was going on, for example 'kettle on'")
    common.add_argument(
        "--reading",
        action="append",
        default=[],
        metavar="NAME=VALUE[:UNIT[:KIND]]",
        help="what the display or app showed right now; KIND: counter, power or other",
    )
    common.add_argument("--add", type=Path, metavar="FILE", help="add a snapshot to this file")
    common.add_argument("--out", type=Path, metavar="FILE", help="file to write")
    common.add_argument("--config", type=Path, help="configuration file of a running setup")

    modbus = _Parser(add_help=False)
    modbus.add_argument("--unit", type=int, required=True, help="unit id, 1 to 247")
    modbus.add_argument(
        "--range",
        action="append",
        default=[],
        metavar=_SPAN,
        dest="ranges",
        help="registers from the manual; TABLE: holding or input",
    )
    modbus.add_argument("--sunspec", action="store_true", help="also read the SunSpec models")
    modbus.add_argument("--blank", action="append", default=[], metavar=_SPAN)
    modbus.add_argument("--keep-register", action="append", default=[], metavar=_SPAN)

    parser = _Parser(
        prog="confluxius capture", description="Collect what is needed to support a device."
    )
    kinds = parser.add_subparsers(dest="kind", required=True, parser_class=_Parser)
    serial = kinds.add_parser("serial", parents=[common], help="listen on a serial port (meter)")
    serial.add_argument("device")
    serial.add_argument(
        "--seconds", type=float, default=10.0, help="per setting, at most 60 in all"
    )
    tcp = kinds.add_parser("modbus-tcp", parents=[common, modbus], help="read over Modbus TCP")
    tcp.add_argument("host", metavar="HOST[:PORT]")
    rtu = kinds.add_parser("modbus-rtu", parents=[common, modbus], help="read over RS485")
    rtu.add_argument("device")
    rtu.add_argument("--baud", type=int, required=True)
    rtu.add_argument("--format", default="8N1", help="data bits, parity, stop bits (default 8N1)")
    rtu.add_argument("--sole-master", action="store_true", help="no other master is on the bus")
    http = kinds.add_parser("http", parents=[common], help="GET addresses of a device")
    http.add_argument("urls", nargs="+", metavar="URL")
    http.add_argument("--user", help="user name; the password is asked for")
    http.add_argument("--password-stdin", action="store_true")
    kinds.add_parser("other", parents=[common], help="only the facts, nothing is read")
    show = kinds.add_parser("show", help="print the content of a file")
    show.add_argument("file", type=Path)
    return parser


def _print(text: str, *, error: bool = False) -> None:
    """Also on a console that cannot print every character of the file."""
    stream = sys.stderr if error else sys.stdout
    encoding = stream.encoding or "utf-8"
    text = clean_controls(text).encode(encoding, "replace").decode(encoding)
    print(text, file=stream)


def _reading(text: str) -> tuple[str, str, str, str]:
    name, separator, rest = text.partition("=")
    value, _, rest = rest.partition(":")
    unit, _, kind = rest.partition(":")
    kind = kind or _KIND_OF_UNIT.get(unit.lower(), "other")
    if not separator or not name.strip() or not value.strip() or kind not in READING_KINDS:
        raise _Usage(f"not a reading (NAME=VALUE[:UNIT[:KIND]]): {text}")
    return name.strip(), value.strip(), unit, kind


def _document(text: str) -> tuple[str, str]:
    title, separator, url = text.partition("=")
    if not separator or not title or "://" in title:
        raise _Usage(f"not a document (TITLE=URL): {text}")
    return title, url


def _read_file(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_FILE_BYTES + 1)
    except OSError:
        raise _Usage(f"cannot read {path}") from None
    return loads(data)


def _extended(args: argparse.Namespace, connection: str) -> tuple[dict, Path]:
    doc = _read_file(args.add)
    if doc["device"]["connection"] != connection:
        raise SubmissionError("connection_differs")
    if len(doc["snapshots"]) >= MAX_SNAPSHOTS:
        raise SubmissionError("too_many_snapshots")
    facts = ("manufacturer", "model", "firmware", "device_type", "document", "note")
    ignored = [f"--{name.replace('_', '-')}" for name in facts if getattr(args, name)]
    if ignored:
        _print(f"Note: the file keeps its facts; ignored with --add: {', '.join(ignored)}")
    return doc, args.out or args.add


def _started(
    args: argparse.Namespace, connection: str, version: str, today: str
) -> tuple[dict, Path]:
    if not args.manufacturer or not args.model:
        raise _Usage("--manufacturer and --model are needed for a new file")
    doc = new_submission(
        manufacturer=args.manufacturer,
        model=args.model,
        connection=connection,
        created=today,
        program_version=version,
        firmware=args.firmware,
        device_type=args.device_type,
        documents=[_document(text) for text in args.document],
        note=args.note,
    )
    return doc, args.out or Path(suggested_name(doc))


def _target(args: argparse.Namespace, version: str, today: str) -> tuple[dict, Path]:
    """The document to extend and the path to write, checked before anything is read."""
    connection = _CONNECTIONS[args.kind]
    if args.add is not None:
        doc, out = _extended(args, connection)
    else:
        doc, out = _started(args, connection, version, today)
    if out.exists() and (args.add is None or not out.samefile(args.add)):
        raise _Usage(f"{out} exists already; use --add to extend it or choose another --out")
    return doc, out


def _spans(texts: list[str]) -> list:
    try:
        return [parse_span(text) for text in texts]
    except ValueError:
        raise _Usage("a range is holding:START:COUNT or input:START:COUNT") from None


def _host_and_port(text: str) -> tuple[str, int]:
    if text.startswith("["):  # [IPv6]:port
        host, _, rest = text[1:].partition("]")
        port = rest.removeprefix(":")
    elif text.count(":") == 1:
        host, _, port = text.partition(":")
    else:
        host, port = text, ""
    if port and not port.isdigit():
        raise _Usage(f"not a port: {port}")
    return host, int(port) if port else _MODBUS_PORT


def _warn_sunspec_room(ranges: list[Span]) -> None:
    """Say so before the capture when the typed ranges leave the SunSpec search too little."""
    left = MAX_REGISTERS - sum(span.count for span in ranges)
    if 0 <= left < SUNSPEC_LEAST:
        _print(
            f"Warning: the ranges leave {left} of {MAX_REGISTERS} registers for the SunSpec "
            "search, too few to find it; make the ranges smaller if SunSpec is wanted."
        )


async def _modbus(args: argparse.Namespace, configured: ConfiguredDevices) -> tuple:
    ranges, blank, keep = _spans(args.ranges), _spans(args.blank), _spans(args.keep_register)
    if not ranges and not args.sunspec:
        raise _Usage("name registers with --range, or use --sunspec")
    if not 1 <= args.unit <= 247:
        raise _Usage("the unit id is 1 to 247")
    if args.sunspec:
        _warn_sunspec_room(ranges)
    clock = SystemClock()
    tcp = args.kind == "modbus-tcp"
    if tcp:
        host, port = _host_and_port(args.host)
        address = await check_target(host, port, allow_loopback=True)
        transport: Any = TcpTransport(clock, address, port)
        _print("Note: some devices allow only one connection at a time.")
    else:
        if not args.sole_master:
            raise _Usage("make sure no other master is on the RS485 bus, then add --sole-master")
        match = _SERIAL_FORMAT.fullmatch(args.format.upper())
        if match is None or args.baud <= 0:
            raise _Usage("give --baud and --format, for example 9600 and 8N1")
        devices = configured(args.config)
        if devices is None:
            raise _Usage("the configuration is invalid")
        if configured_user(args.device, devices) is not None:
            raise ListenError("port_configured")
        transport = SerialTransport(
            args.device,
            baudrate=args.baud,
            bytesize=int(match.group(1)),
            parity=match.group(2),
            stopbits=int(match.group(3)),
        )
    link = DirectLink(transport, address=str(args.unit), response_timeout=RESPONSE_SECONDS)
    try:
        return await capture_modbus(
            link,
            tcp=tcp,
            ranges=ranges,
            sunspec=args.sunspec,
            clock=clock,
            blank=blank,
            keep=keep,
        )
    finally:
        await link.close()


async def _serial(args: argparse.Namespace, configured: ConfiguredDevices) -> tuple:
    devices = configured(args.config)
    if devices is None:
        raise _Usage("the configuration is invalid")
    if math.isnan(args.seconds) or args.seconds <= 0:
        raise _Usage("--seconds must be positive")
    _print("Listening only, nothing is sent. This takes up to a minute.")
    return await capture_serial(
        args.device, clock=SystemClock(), seconds=args.seconds, configured=devices
    )


async def _http(args: argparse.Namespace) -> tuple:
    try:
        targets = [parse_url(url) for url in args.urls]
    except ValueError as error:
        raise _Usage(str(error)) from None
    credentials = None
    if args.user:
        password = (
            sys.stdin.readline().rstrip("\r\n")
            if args.password_stdin
            else getpass.getpass("password of the device: ")
        )
        credentials = Credentials(args.user, Secret(password))
    _print("Note: a plain request can switch some devices; enter only addresses that read.")
    _print("Note: some devices allow only one connection at a time.")
    return await capture_http(targets, clock=SystemClock(), credentials=credentials)


async def _capture(args: argparse.Namespace, configured: ConfiguredDevices) -> tuple:
    if args.kind == "serial":
        return await _serial(args, configured)
    if args.kind == "http":
        return await _http(args)
    if args.kind == "other":
        return {}, "checked", []
    return await _modbus(args, configured)


def _write(path: Path, data: bytes, *, replace: bool) -> None:
    """Through a temporary file: a file is written as a whole or not at all. Without `replace`
    the name is claimed first, so a file made while the device was read stays."""
    if not replace:
        try:
            path.open("xb").close()
        except FileExistsError:
            raise _Usage(f"{path} appeared during the capture; nothing was overwritten") from None
    try:
        _replace(path, data)
    except OSError:
        if not replace:
            path.unlink(missing_ok=True)
        raise


def _replace(path: Path, data: bytes) -> None:
    handle, name = tempfile.mkstemp(dir=path.parent, suffix=".part")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        os.replace(name, path)
    except OSError:
        Path(name).unlink(missing_ok=True)
        raise


def _run(args: argparse.Namespace, configured: ConfiguredDevices, version: str) -> int:
    if args.kind == "show":
        _print(view(_read_file(args.file)))
        return EXIT_OK
    clock = SystemClock()
    readings = [_reading(text) for text in args.reading]
    if len(readings) > MAX_READINGS:
        raise _Usage(f"at most {MAX_READINGS} readings per capture")
    doc, out = _target(args, version, clock.utc_now().date().isoformat())
    replace = out.exists()  # `_target` allows that only for the file of --add
    data, state, replaced = asyncio.run(_capture(args, configured))
    taken = snapshot(
        taken_at=clock.utc_now().isoformat(timespec="seconds"),
        label=args.label,
        readings=readings,
        data=data,
        state=state,
        replaced=replaced,
    )
    doc = add_snapshot(doc, taken)
    _write(out, dumps(doc), replace=replace)
    _print(view(doc))
    _print(f"\nWritten: {out}")
    if not readings:
        _print("Warning: without a reading from the display the data is hard to interpret.")
    if doc["anonymization"]["state"] == "unchecked":
        _print("Warning: this file may contain a serial number; do not post it publicly.")
    _print("Read it through, then send it to profile@confluxius.com.")
    return EXIT_OK


def capture_command(
    argv: list[str], *, configured_devices: ConfiguredDevices, program_version: str
) -> int:
    args = _parser().parse_args(argv)
    try:
        return _run(args, configured_devices, program_version)
    except _Usage as error:
        _print(f"error: {error}", error=True)
        return EXIT_USAGE
    except (CaptureError, ListenError, ToolError, SubmissionError) as error:
        _print(f"error: {_MESSAGES.get(error.code, error.code)}", error=True)
        nothing = isinstance(error, CaptureError) and not error.code.startswith("too_many")
        nothing = nothing or error.code in ("unreachable", "resource_unavailable")
        return EXIT_NOTHING if nothing else EXIT_USAGE
    except OSError:
        _print("error: the file cannot be written", error=True)
        return EXIT_USAGE
    except KeyboardInterrupt:
        _print("stopped, nothing written", error=True)
        return EXIT_NOTHING
