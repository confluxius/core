"""Command line entry point: python -m confluxius"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import math
import os
import sqlite3
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import confluxius
from confluxius import __version__
from confluxius.app import App
from confluxius.auth import cli_add_operator, cli_reset
from confluxius.backup_keeper import BackupKeeper
from confluxius.config import CORE_CROSS_CHECKS, ConfigIssue, load_config
from confluxius.config.versions import ActiveSource, active_version
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import SystemClock
from confluxius.core.credentials import AuthError
from confluxius.core.sun import sun_times
from confluxius.core.timezones import use_bundled_timezones, zone
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.listen import ListenError, listen
from confluxius.logsetup import configure_logging, reset_logging
from confluxius.platform import PlatformServices, detect_platform
from confluxius.platform.ports import list_system_ports
from confluxius.plugins.device_profiles import check_files, problem_of
from confluxius.probe import (
    DEFAULT_PROBE_SECONDS,
    EXIT_COMMUNICATION,
    EXIT_CONFIG,
    EXIT_OK,
    probe_instance,
)
from confluxius.storage.backup import CONFIG_FILE, BackupError
from confluxius.storage.backup_key import DeviceKey, KeyFileError, load_device_key
from confluxius.storage.backup_package import create_package, restore_package
from confluxius.storage.database import SchemaTooNew
from confluxius.storage.restore import KNOWN_SCHEMAS, RestoreResult, restore_backup
from confluxius.submission.cli import capture_command

_SECRETS_FILE = "secrets.yaml"


def _terminal_language() -> str:
    """The language of the terminal (LC_ALL, LC_MESSAGES, LANG), for lines meant for people;
    English when none is set. JSON and keywords stay as they are."""
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(name, "")
        if value and value not in ("C", "POSIX"):
            return value.split(".")[0].split("_")[0].lower()
    return "en"


def _restore_note() -> str:
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    return "note: " + translator.translate("core.cli.restore_note", _terminal_language())


_CONFIG_HELP = "configuration file"
_CONFIG_NAME = "confluxius.yaml"


def _positive_seconds(text: str) -> float:
    """argparse type: a finite number greater than zero."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a number") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("must be a finite number greater than 0")
    return value


def _probe(platform: PlatformServices, config_file: Path, instance: str, seconds: float) -> int:
    """Logs go to stderr, stdout carries only the JSON (D23)."""
    configure_logging(level="INFO", ring_buffer_size=1, log_file=None)
    try:
        code, body = asyncio.run(
            probe_instance(platform, config_file, instance, probe_seconds=seconds)
        )
    finally:
        reset_logging()
    print(json.dumps(body, indent=2, ensure_ascii=False))
    return code


def _version_line(source: ActiveSource) -> str | None:
    """The first line of --check-config: which configuration version is checked."""
    if source.document is None:
        if source.source == "lost":
            return "configuration versions are unreadable and there is no backup"
        return None
    where = "active" if source.source == "database" else "from backup"
    return f"version {source.document.revision} {where}"


def _configured_devices(
    config_file: Path, data_dir: Path, *, required: bool
) -> dict[str, str] | None:
    """Serial devices of the configuration's resources (device -> resource id). `required` is
    False for the default file, which may be absent; None if the configuration is invalid (the
    issues are logged)."""
    configured: dict[str, str] = {}
    if not required and not config_file.exists():
        return configured  # the default file is optional here
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    result = load_config(
        config_file,
        config_file.parent / _SECRETS_FILE,
        cross_checks=CORE_CROSS_CHECKS,
        version=active_version(data_dir).document,
    )
    if not result.ok:
        configure_logging(level="INFO", ring_buffer_size=1, log_file=None)
        try:
            for issue in result.issues:
                logging.getLogger(__name__).error(
                    "configuration: %s", issue.render(translator, "en")
                )
        finally:
            reset_logging()
        return None
    for entry in result.config["resources"]:
        if entry["kind"] in ("serial", "serial_stream"):
            configured[entry["device"]] = entry["id"]
    return configured


def _list_ports(config_file: Path, data_dir: Path, *, required: bool) -> int:
    """Print the serial ports as JSON; with a configuration, mark the ports its resources use."""
    configured = _configured_devices(config_file, data_dir, required=required)
    if configured is None:
        return 1
    ports = [asdict(port) for port in list_system_ports(configured)]
    print(json.dumps({"ports": ports}, indent=2, ensure_ascii=False))
    return 0


def _listen(
    config_file: Path, data_dir: Path, device: str, seconds: float, *, required: bool
) -> int:
    """Listen passively on a port and print what was found as JSON (stdout carries only the
    JSON). Exit codes as for --probe: 0 found, 1 configuration problem, 2 nothing found or the
    port cannot be opened."""
    configured = _configured_devices(config_file, data_dir, required=required)
    if configured is None:
        return 1
    try:
        body = asyncio.run(
            listen(device, seconds=seconds, clock=SystemClock(), configured=configured)
        )
    except ListenError as error:
        print(json.dumps({"device": device, "error": error.code}, indent=2))
        return EXIT_CONFIG if error.code == "port_configured" else EXIT_COMMUNICATION
    print(json.dumps(body, indent=2, ensure_ascii=False))
    return EXIT_OK if body["found"] is not None else EXIT_COMMUNICATION


def _sun(config_file: Path, data_dir: Path) -> int:
    """Print today's sunrise and sunset at the configured location, in local time, as JSON.
    Exit 1 with the text of the issue if the configuration is invalid or has no location."""
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    result = load_config(
        config_file,
        config_file.parent / _SECRETS_FILE,
        cross_checks=CORE_CROSS_CHECKS,
        version=active_version(data_dir).document,
    )
    if not result.ok:
        for issue in result.issues:
            print(issue.render(translator, "en"))
        return 1
    location = result.config["location"]
    if None in (location["latitude"], location["longitude"], location["timezone"]):
        issue = ConfigIssue(config_file.name, ("location",), None, "location_incomplete")
        print(issue.render(translator, "en"))
        return 1
    tz = zone(location["timezone"])
    today = datetime.now(tz).date()
    times = sun_times(
        today, location["latitude"], location["longitude"], location["elevation"], tz=tz
    )

    def local(moment):
        return None if moment is None else moment.astimezone(tz).isoformat(timespec="seconds")

    body = {
        "date": today.isoformat(),
        "timezone": location["timezone"],
        "sunrise": local(times.sunrise),
        "sunset": local(times.sunset),
        "polar": times.polar,
    }
    print(json.dumps(body, indent=2))
    return 0


def _non_negative_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number") from None
    if value < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return value


def _own_key(data_dir: Path) -> DeviceKey | None:
    try:
        return load_device_key(data_dir)
    except KeyFileError:
        return None  # the password opens the file all the same


def _config_name(args: argparse.Namespace) -> str:
    return args.config.name if args.config is not None else CONFIG_FILE


def _restore(
    args: argparse.Namespace, data_dir: Path, config_dir: Path, now: datetime
) -> RestoreResult:
    """Restore a backup file, or a directory as `backup` wrote it before."""
    config_name = _config_name(args)
    if not args.source.is_file():
        return restore_backup(
            args.source,
            data_dir,
            config_dir,
            now=now,
            known_schemas=KNOWN_SCHEMAS,
            with_config=args.with_config,
            config_name=config_name,
        )

    def run(password: str | None) -> RestoreResult:
        return restore_package(
            args.source,
            data_dir,
            config_dir,
            device=_own_key(data_dir),
            password=password,
            now=now,
            known_schemas=KNOWN_SCHEMAS,
            with_config=args.with_config,
            config_name=config_name,
        )

    if args.password_stdin:
        return run(sys.stdin.readline().rstrip("\r\n"))
    try:
        return run(None)
    except BackupError as error:
        if str(error) != "password_needed":
            raise
    return run(getpass.getpass("password of the backup: "))


def _storage_command(argv: list[str]) -> int:
    """`backup TARGET` and `restore SOURCE`: JSON on stdout, `error: <keyword> ...` on stderr."""
    parser = argparse.ArgumentParser(prog=f"confluxius {argv[0]}")
    parser.add_argument("--config", type=Path, help=_CONFIG_HELP)
    if argv[0] == "backup":
        parser.add_argument("target", type=Path, help="directory that receives the backup file")
        parser.add_argument(
            "--include-secrets", action="store_true", help="no effect: the secrets are always in"
        )
        parser.add_argument(
            "--pages",
            type=_non_negative_int,
            default=0,
            help="pages per step; 0 (default) copies in one step",
        )
        parser.add_argument("--pause-ms", type=_non_negative_int, default=20)
    else:
        parser.add_argument("source", type=Path, help="a backup file (or an old directory)")
        parser.add_argument(
            "--password-stdin",
            action="store_true",
            help="read the password of the backup from the first input line",
        )
        parser.add_argument(
            "--with-config",
            action="store_true",
            help="also restore confluxius.yaml and secrets.yaml",
        )
    args = parser.parse_args(argv[1:])
    platform = detect_platform()
    config_dir = args.config.parent if args.config is not None else platform.config_dir
    now = datetime.now(UTC)
    try:
        if argv[0] == "backup":
            key = load_device_key(platform.data_dir)
            if key is None:
                print("error: no_key (sign in once as the first operator)", file=sys.stderr)
                return 1
            result = create_package(
                platform.data_dir,
                config_dir,
                args.target,
                key=key,
                now=now,
                version=confluxius.__version__,
                pages=args.pages,
                pause_ms=args.pause_ms,
                create_target=True,
                config_name=_config_name(args),
            )
            body: dict[str, object] = {
                "path": str(result.path),
                "size": result.size,
                "damaged": result.damaged,
                "seconds": result.seconds,
            }
            if result.damaged:  # a partial backup is written; the exit code says it is not whole
                print(json.dumps(body, indent=2, ensure_ascii=False))
                print(f"error: source_damaged {', '.join(result.damaged)}", file=sys.stderr)
                return 1
        else:
            done = _restore(args, platform.data_dir, config_dir, now)
            body = {
                "restored": done.restored,
                "configuration": done.configuration,
                "moved_to": None if done.moved_to is None else str(done.moved_to),
            }
    except KeyFileError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except BackupError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(body, indent=2, ensure_ascii=False))
    if argv[0] == "restore":
        print(_restore_note(), file=sys.stderr)
    return 0


def _auth_command(argv: list[str]) -> int:
    """`auth setup` adds an operator, `auth reset` writes a new one-time setup code."""
    parser = argparse.ArgumentParser(prog="confluxius auth")
    sub = parser.add_subparsers(dest="action", required=True)
    setup = sub.add_parser("setup", help="add an operator (the first one or a replacement)")
    setup.add_argument("--name", help="user name (asked for when missing)")
    setup.add_argument(
        "--password-stdin", action="store_true", help="read the password from the first input line"
    )
    sub.add_parser("reset", help="write a new one-time setup code while no user exists")
    args = parser.parse_args(argv[1:])
    data_dir = detect_platform().data_dir
    try:
        if args.action == "reset":
            path = asyncio.run(cli_reset(data_dir))
            if path is None:
                print(
                    "error: users_exist (add an operator with: confluxius auth setup)",
                    file=sys.stderr,
                )
                return 1
            print(json.dumps({"setup_code_file": str(path)}, ensure_ascii=False))
            return 0
        name = args.name or input("user name: ").strip()
        if args.password_stdin:
            password = sys.stdin.readline().rstrip("\r\n")
        else:
            password = getpass.getpass("password: ")
            if getpass.getpass("password again: ") != password:
                print("error: passwords_differ", file=sys.stderr)
                return 1
        keeper = BackupKeeper(data_dir, SystemClock())
        first = asyncio.run(cli_add_operator(data_dir, name, password, keeper.password_seen))
    except AuthError as error:
        print(f"error: {error.code}", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, SchemaTooNew) as error:
        print(f"error: auth_unavailable ({type(error).__name__})", file=sys.stderr)
        return 1
    print(json.dumps({"name": name, "role": "operator", "first_user": first}))
    print("A running platform needs a restart to use the new user.", file=sys.stderr)
    return 0


def _check_config(data_dir: Path, config_file: Path) -> int:
    """Print the active version and the issues of the configuration; 0 if it is valid."""
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    source = active_version(data_dir)
    line = _version_line(source)
    if line is not None:
        print(line)
    result = load_config(config_file, config_file.parent / _SECRETS_FILE, version=source.document)
    for issue in result.issues:
        print(issue.render(translator, "en"))
    entries = [] if result.config is None else result.config["integrations"]
    variants = {entry["id"]: entry["variant"] for entry in entries if entry["profile"]}
    broken = check_files(config_file.parent, default_catalog(), variants)
    for found in broken:
        problem = problem_of("core", found)
        print(translator.translate(problem.message_key, "en", **problem.params))
    return 0 if result.ok and not broken else 1


def _capture_command(argv: list[str]) -> int:
    """`capture …`: collect what is needed to support an unknown device."""
    platform = detect_platform()

    def configured(config: Path | None) -> dict[str, str] | None:
        config_file = config or platform.config_dir / _CONFIG_NAME
        return _configured_devices(config_file, platform.data_dir, required=config is not None)

    return capture_command(argv, configured_devices=configured, program_version=__version__)


def _tls_command(argv: list[str]) -> int:
    """`tls`: the certificate the status API speaks HTTPS with, the one named by `web.tls_cert`
    or else the one the platform made (read only)."""
    from datetime import UTC, datetime

    from confluxius.web.tls import CERT_FILE, KEY_FILE, TlsError, load_certificate

    parser = argparse.ArgumentParser(
        prog="confluxius tls", description="show the certificate of the web server"
    )
    parser.add_argument("--config", type=Path, help=_CONFIG_HELP)
    args = parser.parse_args(argv)
    config_file = args.config or detect_platform().config_dir / _CONFIG_NAME
    cert, key = config_file.parent / "tls" / CERT_FILE, config_file.parent / "tls" / KEY_FILE
    try:
        loaded = load_config(config_file)
    except OSError:
        loaded = None
    web = loaded.config["web"] if loaded is not None and loaded.config is not None else {}
    if web.get("tls_cert") and web.get("tls_key"):
        cert, key = config_file.parent / web["tls_cert"], config_file.parent / web["tls_key"]
    try:
        found = load_certificate(cert, key, datetime.now(UTC))
    except TlsError as error:
        print(f"error: no_certificate ({error.code})", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "certificate": str(found.cert),
                "names": list(found.names),
                "not_after": found.not_after.isoformat(),
                "sha256": found.fingerprint,
            },
            ensure_ascii=False,
        )
    )
    return 0


def _update_command(argv: list[str]) -> int:
    """`update`: fetch, verify and install a release (see confluxius.updater)."""
    from confluxius.updater import update_command

    return update_command(argv, __version__)


def main(argv: list[str] | None = None) -> int:
    use_bundled_timezones()
    arguments = sys.argv[1:] if argv is None else argv
    commands = {
        "auth": lambda: _auth_command(arguments),
        "backup": lambda: _storage_command(arguments),
        "restore": lambda: _storage_command(arguments),
        "capture": lambda: _capture_command(arguments[1:]),
        "tls": lambda: _tls_command(arguments[1:]),
        "update": lambda: _update_command(arguments[1:]),
    }
    if arguments and arguments[0] in commands:
        return commands[arguments[0]]()
    parser = argparse.ArgumentParser(prog="confluxius")
    parser.add_argument(
        "--version",
        action="version",
        version=f"confluxius {__version__}",
        help="print the version and exit",
    )
    parser.add_argument("--config", type=Path, help=_CONFIG_HELP)
    parser.add_argument(
        "--check-config", action="store_true", help="validate the configuration and exit"
    )
    parser.add_argument(
        "--probe",
        metavar="INSTANCE",
        help="read one instance once as a connection test, print the result as JSON, store nothing",
    )
    parser.add_argument(
        "--probe-seconds",
        type=_positive_seconds,
        default=DEFAULT_PROBE_SECONDS,
        help="how long --probe waits for the first telegram of a meter (default 10)",
    )
    parser.add_argument(
        "--list-ports",
        action="store_true",
        help="list the serial ports with stable names and busy state as JSON and exit",
    )
    parser.add_argument(
        "--listen",
        metavar="DEVICE",
        help="listen passively on a serial port with the usual settings, print what was found "
        "as JSON and exit; nothing is ever written to the port",
    )
    parser.add_argument(
        "--listen-seconds",
        type=float,
        default=4.0,
        help="how long to listen with each setting (default 4)",
    )
    parser.add_argument(
        "--sun",
        action="store_true",
        help="print today's sunrise and sunset at the configured location as JSON and exit",
    )
    args = parser.parse_args(argv)
    platform = detect_platform()
    config_file = args.config or platform.config_dir / _CONFIG_NAME

    if args.sun:
        return _sun(config_file, platform.data_dir)

    if args.list_ports:
        return _list_ports(config_file, platform.data_dir, required=args.config is not None)

    if args.listen is not None:
        return _listen(
            config_file,
            platform.data_dir,
            args.listen,
            args.listen_seconds,
            required=args.config is not None,
        )

    if args.check_config:
        return _check_config(platform.data_dir, config_file)

    if args.probe is not None:
        return _probe(platform, config_file, args.probe, args.probe_seconds)

    return asyncio.run(App(platform, config_file=config_file).run())


if __name__ == "__main__":
    sys.exit(main())
