"""Command line: python -m confluxius.simulator {tcp,http,pty,mqtt,meter,schueco} ..."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
from collections.abc import Sequence

from confluxius.core.transport import byte_seconds
from confluxius.simulator.slave import Faults, ModbusSlave, Tables, Values, load_values


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m confluxius.simulator")
    sub = parser.add_subparsers(dest="mode", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--units", default="1", help="comma separated unit numbers")
    common.add_argument("--registers", type=int, default=100, help="holding registers 0..N-1")
    common.add_argument("--delay", type=float, default=0.0, help="seconds before every answer")
    common.add_argument(
        "--values",
        default=None,
        metavar="FILE",
        help="YAML file {holding|input|coil|discrete: {address: value}} that overrides --registers;"
        " with {units: {unit: tables}} each unit has its own values and --units is ignored",
    )
    tcp = sub.add_parser("tcp", parents=[common], help="Modbus TCP, or RTU over TCP with --rtu")
    tcp.add_argument("--host", default="127.0.0.1")
    tcp.add_argument("--port", type=int, default=5020)
    tcp.add_argument("--rtu", action="store_true")
    tcp.add_argument("--baud", type=int, default=None, help="wire timing for --rtu")
    pty = sub.add_parser("pty", parents=[common], help="RTU on a pseudo terminal (Linux)")
    pty.add_argument("--baud", type=int, default=9600)
    http = sub.add_parser("http", help="HTTP/1.1 device with optional login and TLS")
    http.add_argument("--host", default="127.0.0.1")
    http.add_argument("--port", type=int, default=8080)
    http.add_argument("--auth", choices=("none", "basic", "digest"), default="none")
    http.add_argument("--user", default="admin")
    http.add_argument("--password", default="secret")
    http.add_argument("--close-after", type=int, default=0, help="answers per connection")
    http.add_argument("--delay", type=float, default=0.0, help="seconds before every answer")
    http.add_argument(
        "--routes",
        default=None,
        metavar="FILE",
        help="YAML file {/path: file.json} (relative to the YAML), served on GET",
    )
    http.add_argument("--tls-cert", default=None)
    http.add_argument("--tls-key", default=None)
    mqtt = sub.add_parser("mqtt", help="MQTT 3.1.1 broker with optional login and TLS")
    mqtt.add_argument("--host", default="127.0.0.1")
    mqtt.add_argument("--port", type=int, default=1883)
    mqtt.add_argument("--user", default=None)
    mqtt.add_argument("--password", default=None)
    mqtt.add_argument("--refuse", type=int, default=0, help="CONNACK return code to answer with")
    mqtt.add_argument("--silent", action="store_true", help="say nothing after CONNACK")
    mqtt.add_argument(
        "--tick", action="append", default=[], metavar="TOPIC:SECONDS", help="publish a counter"
    )
    mqtt.add_argument("--tls-cert", default=None)
    mqtt.add_argument("--tls-key", default=None)
    meter = sub.add_parser("meter", help="meter telegrams on pseudo terminals (Linux)")
    meter.add_argument("--pty", action="store_true", required=True)
    meter.add_argument(
        "--telegrams",
        action="append",
        required=True,
        metavar="FILE",
        help="one pseudo terminal per file, cycling through its telegrams",
    )
    meter.add_argument("--interval", type=float, default=1.0, help="seconds between telegrams")
    meter.add_argument("--format", choices=("sml", "d0"), default=None)
    meter.add_argument(
        "--chunk-bytes",
        type=int,
        default=0,
        help="write each telegram in pieces of N bytes at the wire rate (0 = whole telegram)",
    )
    meter.add_argument("--baud", type=int, default=9600, help="wire rate for --chunk-bytes")
    schueco = sub.add_parser("schueco", help="Schüco RS485 bus over TCP or a pseudo terminal")
    schueco.add_argument("--answers", required=True, metavar="FILE", help="answers per address")
    where = schueco.add_mutually_exclusive_group(required=True)
    where.add_argument("--tcp", action="store_true", help="like an RS485 network adapter")
    where.add_argument("--pty", action="store_true", help="a serial port (Linux)")
    schueco.add_argument("--host", default="127.0.0.1")
    schueco.add_argument("--port", type=int, default=5021)
    schueco.add_argument("--baud", type=int, default=9600, help="wire timing")
    schueco.add_argument("--silent", default="", help="comma separated silent addresses")
    schueco.add_argument("--corrupt", choices=("checksum", "truncated", "address"), default=None)
    schueco.add_argument("--corrupt-every", type=int, default=10, help="every n-th answer")
    schueco.add_argument("--delay", type=float, default=0.115, help="seconds before an answer")
    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    return _parser().parse_args(argv)


def _slaves(args: argparse.Namespace) -> list[ModbusSlave]:
    try:
        values = load_values(args.values) if args.values else Values({}, {})
    except (OSError, ValueError, TypeError) as error:
        raise SystemExit(f"--values: {error}") from None
    units = values.units or {int(unit): values.tables for unit in args.units.split(",")}
    return [_slave(unit, tables, args) for unit, tables in units.items()]


def _slave(unit: int, tables: Tables, args: argparse.Namespace) -> ModbusSlave:
    registers = {address: address for address in range(min(args.registers, 65536))}
    registers.update(tables.get("holding", {}))
    return ModbusSlave(
        unit,
        holding=registers,
        inputs=tables.get("input"),
        coils=tables.get("coil"),
        discrete=tables.get("discrete"),
        faults=Faults(delay=args.delay),
    )


async def _run_tcp(args: argparse.Namespace) -> None:
    from confluxius.simulator.tcp import serve_tcp

    per_byte = byte_seconds(args.baud, 8, "N", 1) if args.baud else 0.0
    server = await serve_tcp(
        _slaves(args), args.host, args.port, rtu=args.rtu, seconds_per_byte=per_byte
    )
    host, port = server.sockets[0].getsockname()[:2]
    print(json.dumps({"host": host, "port": port, "rtu": args.rtu}), flush=True)
    async with server:
        await server.serve_forever()


async def _run_http(args: argparse.Namespace) -> None:
    import ssl

    from confluxius.simulator.http import HttpDevice

    context = None
    if args.tls_cert or args.tls_key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(args.tls_cert, args.tls_key)
    from confluxius.simulator.http import load_routes

    try:
        routes = load_routes(args.routes) if args.routes else {}
    except (OSError, ValueError, TypeError) as error:
        raise SystemExit(f"--routes: {error}") from None
    device = HttpDevice(
        routes=routes,
        auth=args.auth,
        username=args.user,
        password=args.password,
        close_after=args.close_after,
        delay=args.delay,
    )
    server = await device.serve(args.host, args.port, ssl=context)
    host, port = server.sockets[0].getsockname()[:2]
    print(json.dumps({"host": host, "port": port, "tls": context is not None}), flush=True)
    async with server:
        await server.serve_forever()


async def _run_mqtt(args: argparse.Namespace) -> None:
    import ssl

    from confluxius.simulator.mqtt import MqttBroker

    context = None
    if args.tls_cert or args.tls_key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(args.tls_cert, args.tls_key)
    broker = MqttBroker(
        username=args.user,
        password=args.password,
        refuse=args.refuse,
        silent=args.silent,
        tick=args.ticks,
    )
    port = await broker.start(args.host, args.port, ssl=context)
    host = broker.address[0]
    print(json.dumps({"host": host, "port": port, "tls": context is not None}), flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await broker.close()


def _run_pty(args: argparse.Namespace) -> int:
    if sys.platform == "win32":
        print("the pty mode needs a POSIX system", file=sys.stderr)
        return 2
    from confluxius.simulator.pty import serve_pty

    path, stop = serve_pty(_slaves(args), baudrate=args.baud)
    print(json.dumps({"path": path}), flush=True)
    try:
        threading.Event().wait()
    finally:
        stop.set()
    return 0


def _run_meter(args: argparse.Namespace) -> int:
    if sys.platform == "win32":
        print("the meter mode needs a POSIX system", file=sys.stderr)
        return 2
    from confluxius.simulator.meter import rising_telegrams, serve_meter_ptys

    if args.interval <= 0:
        raise SystemExit("--interval must be positive")
    sources = []
    for name in args.telegrams:
        try:
            with open(name, "rb") as handle:
                sources.append(rising_telegrams(handle.read(), args.format))
        except (OSError, ValueError):
            raise SystemExit(f"--telegrams: cannot use {name}") from None
    if args.chunk_bytes < 0:
        raise SystemExit("--chunk-bytes must not be negative")
    if args.baud <= 0:
        raise SystemExit("--baud must be positive")
    paths, stop = serve_meter_ptys(
        sources,
        args.interval,
        chunk_bytes=args.chunk_bytes,
        byte_seconds=byte_seconds(args.baud, 8, "N", 1),
    )
    print(json.dumps({"ports": paths}), flush=True)
    try:
        threading.Event().wait()
    finally:
        stop.set()
    return 0


def _schueco_bus(args: argparse.Namespace):
    from confluxius.simulator.schueco import SchuecoBus, SchuecoFaults, load_answers

    try:
        answers = load_answers(args.answers)
    except (OSError, ValueError) as error:
        raise SystemExit(f"--answers: {error}") from None
    try:
        silent = {int(item) for item in args.silent.split(",") if item.strip()}
    except ValueError:
        raise SystemExit("--silent needs comma separated addresses") from None
    if args.corrupt_every < 0 or args.delay < 0 or args.baud <= 0:
        raise SystemExit("--corrupt-every and --delay must not be negative, --baud positive")
    faults = SchuecoFaults(
        silent=silent,
        corrupt=args.corrupt,
        corrupt_every=args.corrupt_every if args.corrupt else 0,
        delay=args.delay,
    )
    return SchuecoBus(answers, faults)


async def _run_schueco_tcp(args: argparse.Namespace) -> None:
    from confluxius.simulator.schueco import serve_schueco_tcp

    bus = _schueco_bus(args)
    server = await serve_schueco_tcp(
        bus, args.host, args.port, seconds_per_byte=byte_seconds(args.baud, 8, "N", 1)
    )
    host, port = server.sockets[0].getsockname()[:2]
    print(json.dumps({"host": host, "port": port}), flush=True)
    async with server:
        await server.serve_forever()


def _run_schueco(args: argparse.Namespace) -> int:
    if args.tcp:
        asyncio.run(_run_schueco_tcp(args))
        return 0
    if sys.platform == "win32":
        print("the pty mode needs a POSIX system", file=sys.stderr)
        return 2
    from confluxius.simulator.pty import serve_pty

    bus = _schueco_bus(args)
    path, stop = serve_pty((), baudrate=args.baud, serve=bus.serve)
    print(json.dumps({"path": path}), flush=True)
    try:
        threading.Event().wait()
    finally:
        stop.set()
    return 0


def _parse_ticks(parser: argparse.ArgumentParser, items: Sequence[str]) -> list[tuple[str, float]]:
    ticks: list[tuple[str, float]] = []
    for item in items:
        topic, _, seconds = item.rpartition(":")
        try:
            ticks.append((topic, float(seconds)))
        except ValueError:
            parser.error(f"--tick needs TOPIC:SECONDS, got {item!r}")
        if not topic:
            parser.error(f"--tick needs TOPIC:SECONDS, got {item!r}")
    return ticks


def _run_mode(args: argparse.Namespace) -> int:
    if args.mode == "tcp":
        asyncio.run(_run_tcp(args))
        return 0
    if args.mode == "http":
        asyncio.run(_run_http(args))
        return 0
    if args.mode == "mqtt":
        asyncio.run(_run_mqtt(args))
        return 0
    if args.mode == "pty":
        return _run_pty(args)
    if args.mode == "meter":
        return _run_meter(args)
    if args.mode == "schueco":
        return _run_schueco(args)
    print(f"unknown mode: {args.mode}", file=sys.stderr)
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.mode == "mqtt":
        args.ticks = _parse_ticks(parser, args.tick)
    try:
        return _run_mode(args)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
