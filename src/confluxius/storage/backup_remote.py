"""The copy of each backup to another server over SFTP, with the OpenSSH of the system.

The login is a password or a key. The key is the device's own (ed25519, `ssh/id_ed25519` in the
data directory, readable for the account of the platform only); its public half is entered on the
server. OpenSSH asks for the password through a small script (SSH_ASKPASS) that prints it from the
environment of that one process: it is in no argument, no file and no log. The server is
known by the key it showed when it was checked and the operator confirmed it: any other key
stops the copy. Nothing of the user's own SSH setup is used (`-F /dev/null`, no agent, no
known_hosts of the account).

What is typed in reaches OpenSSH only in a shape that cannot become an option or a command:
host and user are checked against strict patterns and passed as `-o` values to a fixed alias;
the folder is free of quotes, backslashes and control characters and stands quoted in the batch
of sftp; the local file is named by its own name only, the process runs in its folder.

Every backup lies in a folder of its own device below the chosen folder, so that two devices
copying to the same place do not remove each other's files. Errors are told by kind only; the
text of OpenSSH may name the server and goes neither into the log nor to the page."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import logging
import os
import re
import shutil
import socket
import tempfile
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from confluxius.plugin_api import Secret
from confluxius.storage.backup_package import dated_names, outdated

log = logging.getLogger(__name__)

KEY_DIR = "ssh"
KEY_FILE = "id_ed25519"
ALIAS = "confluxius-backup"
PROBE = ".confluxius-probe"
PART = ".part"
MAX_FOLDER = 512
MAX_PASSWORD = 256
PASSWORD_ENV = "CONFLUXIUS_COPY_PASSWORD"  # the name of the variable
# It answers once per run. A server may offer two ways to type a password, and OpenSSH would send
# an empty answer for the second, which counts there as one more wrong password: the script ends
# the program that asks instead.
ASKPASS = f"""#!/bin/sh
if mkdir "$0.asked" 2>/dev/null; then
  printf '%s\\n' "${PASSWORD_ENV}"
else
  : > "$0.again"
  kill "$PPID"
  exit 1
fi
"""
SCAN_SECONDS = 20.0
TEST_SECONDS = 90.0
LIST_SECONDS = 180.0
COPY_SECONDS = 4 * 3600.0
# from the strongest: a server that shows several keys is known by the first of these
KEY_TYPES = (
    "ssh-ed25519",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "ssh-rsa",
)
_HOST = re.compile(
    r"(?!-)[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?|[0-9A-Fa-f]*:[0-9A-Fa-f:.]+"
)
_USER = re.compile(r"\w[\w.-]{0,63}", re.ASCII)
_KEY = re.compile(r"(ssh-ed25519|ecdsa-sha2-nistp(?:256|384|521)|ssh-rsa) ([A-Za-z0-9+/]+={0,3})")
MACHINE_ID = Path("/etc/machine-id")
_DEVICE = re.compile(r"[^A-Za-z0-9._-]+")

# what OpenSSH and sftp say, to the kind of error; the first that fits wins
_KINDS = (
    ("REMOTE HOST IDENTIFICATION HAS CHANGED", "copy_host_key_changed"),
    ("Host key verification failed", "copy_host_key_changed"),
    ("No matching host key type", "copy_host_key_changed"),
    ("Permission denied (", "copy_auth_failed"),  # (publickey,...)
    ("Too many authentication failures", "copy_auth_failed"),
    ("Could not resolve hostname", "copy_unreachable"),
    ("Name or service not known", "copy_unreachable"),
    ("Connection refused", "copy_unreachable"),
    ("Connection timed out", "copy_unreachable"),
    ("Operation timed out", "copy_unreachable"),
    ("No route to host", "copy_unreachable"),
    ("Network is unreachable", "copy_unreachable"),
    ("Connection closed", "copy_unreachable"),
    ("Connection reset", "copy_unreachable"),
    ("Broken pipe", "copy_unreachable"),
    ("Timeout, server", "copy_unreachable"),
    ("No space left", "copy_no_space"),
    ("Disk quota exceeded", "copy_no_space"),
    ("quota", "copy_no_space"),
    ("No such file", "copy_folder_missing"),
    ("Permission denied", "copy_folder_missing"),
    ("not a directory", "copy_folder_missing"),
)


class RemoteError(Exception):
    """A copy did not work; `code` is one of the kinds above, or `copy_failed`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class RemoteSettings:
    enabled: bool = False
    host: str = ""
    port: int = 22
    user: str = ""
    folder: str = ""
    host_key: str = ""  # "<type> <base64>", as confirmed
    auth: str = "key"  # or "password"
    password: str = field(default="", repr=False)

    @classmethod
    def from_settings(cls, raw: object) -> RemoteSettings:
        if not isinstance(raw, Mapping):
            return cls()
        return cls(
            enabled=bool(raw.get("enabled", False)),
            host=str(raw.get("host", "")).strip(),
            port=int(raw.get("port", 22)),
            user=str(raw.get("user", "")).strip(),
            folder=str(raw.get("folder", "")).strip(),
            host_key=str(raw.get("host_key", "")).strip(),
            auth=str(raw.get("auth", "key")),
            password=_clear(raw.get("password")),
        )

    @property
    def complete(self) -> bool:
        return bool(self.host and self.user and self.host_key)

    @property
    def login(self) -> tuple[str, int, str]:
        """Whom a password is for: it is never sent to another server or for another user."""
        return self.host, self.port, self.user

    @property
    def by_password(self) -> bool:
        return self.auth == "password"


def host_problem(host: str) -> str | None:
    return None if _HOST.fullmatch(host) else "backup_remote_host_invalid"


def user_problem(user: str) -> str | None:
    return None if _USER.fullmatch(user) else "backup_remote_user_invalid"


def folder_problem(folder: str) -> str | None:
    """sftp reads `*?[]` as patterns even in quotes, and a leading `-` as an option."""
    bad = (
        len(folder) > MAX_FOLDER
        or folder.startswith("-")
        or any(not c.isprintable() or c in '"\\*?[]' for c in folder)
    )
    return "backup_remote_folder_invalid" if bad else None


def password_problem(password: str) -> str | None:
    """A line break would end the answer to OpenSSH, no system takes control characters."""
    bad = len(password) > MAX_PASSWORD or not password.isprintable()
    return "backup_remote_password_invalid" if bad else None


def key_problem(host_key: str) -> str | None:
    if not host_key:
        return None
    match = _KEY.fullmatch(host_key)
    if match is None:
        return "backup_remote_host_key_invalid"
    try:
        base64.b64decode(match[2], validate=True)
    except ValueError:
        return "backup_remote_host_key_invalid"
    return None


def settings_problem(settings: RemoteSettings) -> tuple[str, str] | None:
    """(field, problem) of the first value in a wrong shape; None if all are fine. Empty
    host, user and key are fine while the copy is off."""
    checks = (
        ("host", settings.host, host_problem),
        ("user", settings.user, user_problem),
        ("folder", settings.folder, folder_problem),
        ("host_key", settings.host_key, key_problem),
        ("password", settings.password, password_problem),
    )
    for name, value, check in checks:
        if value or name == "folder":
            problem = check(value)
            if problem is not None:
                return name, problem
    if not 1 <= settings.port <= 65535:
        return "port", "backup_remote_port_invalid"
    if settings.enabled and not settings.complete:
        return "host_key" if settings.host and settings.user else "host", "backup_remote_incomplete"
    if settings.enabled and settings.by_password and not settings.password:
        return "password", "backup_remote_password_needed"
    return None


def fingerprint(host_key: str) -> str:
    """The SHA256 fingerprint as OpenSSH shows it: `SHA256:` and base64 without padding."""
    blob = base64.b64decode(host_key.split()[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def device_folder(machine_id: Path = MACHINE_ID) -> str:
    """The folder of this device below the chosen one: its name, safe for any server, and a
    short mark of the machine, so that two devices of the same name stay apart."""
    name = _DEVICE.sub("-", socket.gethostname()).strip("-.") or "device"
    try:
        mark = hashlib.sha256(machine_id.read_bytes().strip()).hexdigest()[:8]
    except OSError:
        return f"confluxius-{name[:40]}"
    return f"confluxius-{name[:40]}-{mark}"


def available() -> bool:
    """Whether the system has the programs."""
    return all(shutil.which(p) for p in ("sftp", "ssh-keyscan"))


def public_key(data_dir: Path) -> str:
    """The public key of the device, made on first use."""
    folder = data_dir / KEY_DIR
    private, public = folder / KEY_FILE, folder / f"{KEY_FILE}.pub"
    if not private.exists():
        _make_key(folder, private, public)
    return public.read_text(encoding="ascii").strip()


def _clear(password: object) -> str:
    """The text of a password; nothing for a reference that is not filled in."""
    if isinstance(password, Secret):
        return password.reveal()
    return password if isinstance(password, str) else ""


def _own_folder(folder: Path) -> None:
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(folder, 0o700)


def _make_key(folder: Path, private: Path, public: Path) -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    _own_folder(folder)
    key = Ed25519PrivateKey.generate()
    secret = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption(),
    )
    opened = key.public_key().public_bytes(
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
    )
    name = _DEVICE.sub("-", socket.gethostname()).strip("-.") or "device"
    part = private.with_name(private.name + PART)
    with contextlib.suppress(FileNotFoundError):
        part.unlink()
    handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "wb") as out:
        out.write(secret)
    public.write_text(f"{opened.decode('ascii')} confluxius@{name}\n", encoding="ascii")
    os.replace(part, private)
    log.info("a key for copying backups was made")


# --- running OpenSSH ---

Runner = Callable[
    [list[str], bytes, Path | None, Mapping[str, str] | None], Awaitable[tuple[int, bytes, bytes]]
]
TIMED_OUT = (-1, b"", b"Timeout, server")  # what a program that took too long is told as


async def run_process(
    args: list[str], given: bytes, cwd: Path | None, env: Mapping[str, str] | None = None
) -> tuple[int, bytes, bytes]:
    """(exit code, out, err) of a program, with `env` on top of the environment; cancelled (also by a timeout around it), the
    program is killed."""
    process = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        env=None if env is None else {**os.environ, **env},
        start_new_session=True,
    )
    try:
        out, err = await process.communicate(given)
    except asyncio.CancelledError:
        await _stop(process)
        raise
    return process.returncode or 0, out, err


async def _stop(process: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError):
        process.kill()
    with contextlib.suppress(Exception):
        async with asyncio.timeout(5):
            await process.wait()


def kind_of(err: bytes) -> str:
    text = err.decode("utf-8", "replace")
    for needle, kind in _KINDS:
        if needle in text:
            return kind
    return "copy_failed"


def _quoted(path: str) -> str:
    return f'"{path}"'


def _remote_folder(settings: RemoteSettings, device: str) -> str:
    folder = settings.folder.rstrip("/")
    if not folder:
        return device
    return f"{folder}/{device}" if folder != "/" else f"/{device}"


def _algorithms(key_type: str) -> str:
    return "rsa-sha2-512,rsa-sha2-256,ssh-rsa" if key_type == "ssh-rsa" else key_type


def _key_login(key: Path) -> list[str]:
    return [
        "-i",
        str(key),
        "-oIdentitiesOnly=yes",
        "-oBatchMode=yes",
        "-oPasswordAuthentication=no",
        "-oKbdInteractiveAuthentication=no",
    ]


# One try only (see also ASKPASS): a server may lock the account after a few wrong passwords.
# BatchMode stands before
# `-b`, which sets it to yes: OpenSSH keeps the first value it reads.
_PASSWORD_LOGIN = (
    "-oBatchMode=no",
    "-oPubkeyAuthentication=no",
    "-oPreferredAuthentications=password,keyboard-interactive",
    "-oNumberOfPasswordPrompts=1",
)


def _asked_again(run: str) -> bool:
    """Whether the server wanted a password a second time (see ASKPASS)."""
    return Path(run, "askpass.again").exists()


class RemoteCopy:
    def __init__(
        self,
        data_dir: Path,
        *,
        runner: Runner | None = None,
        device: Callable[[], str] = device_folder,
    ) -> None:
        self._data_dir = data_dir
        self._run = runner or run_process
        self._device = device

    @property
    def _key(self) -> Path:
        return self._data_dir / KEY_DIR / KEY_FILE

    def folder(self, settings: RemoteSettings) -> str:
        """Where the files go on the server."""
        return _remote_folder(settings, self._device())

    async def scan(self, host: str, port: int) -> str:
        """The key the server shows, "<type> <base64>", the strongest of those it has."""
        if host_problem(host) is not None:
            raise RemoteError("backup_remote_host_invalid")
        code, out, _ = await self._call(
            ["ssh-keyscan", "-T", "10", "-p", str(port), "-t", "ed25519,ecdsa,rsa", host],
            b"",
            None,
            SCAN_SECONDS,
        )
        found: dict[str, str] = {}
        for line in out.decode("ascii", "replace").splitlines():
            parts = line.split()
            if len(parts) == 3 and not line.startswith("#"):
                found.setdefault(parts[1], f"{parts[1]} {parts[2]}")
        for key_type in KEY_TYPES:
            if key_type in found and key_problem(found[key_type]) is None:
                return found[key_type]
        raise RemoteError("copy_unreachable" if code != 0 or not out else "copy_failed")

    async def _call(
        self,
        args: list[str],
        given: bytes,
        cwd: Path | None,
        seconds: float,
        env: Mapping[str, str] | None = None,
    ) -> tuple[int, bytes, bytes]:
        try:
            async with asyncio.timeout(seconds):
                return await self._run(args, given, cwd, env)
        except TimeoutError:
            return TIMED_OUT

    def _prepare(self, settings: RemoteSettings) -> Path:
        """The folder for the files of a run; with the key login, the key is there after it."""
        folder = self._data_dir / KEY_DIR
        if settings.by_password:
            _own_folder(folder)
        else:
            public_key(self._data_dir)
        return folder

    def _run_files(self, settings: RemoteSettings, folder: Path) -> dict[str, str] | None:
        """Into `folder` of one run: a known_hosts file that knows only the confirmed key and,
        for a password, the script OpenSSH asks; the environment the program needs."""
        (folder / "known_hosts").write_text(f"{ALIAS} {settings.host_key}\n", encoding="ascii")
        if not settings.by_password:
            return None
        script = folder / "askpass"
        script.write_text(ASKPASS, encoding="ascii")
        script.chmod(0o700)
        return {
            "SSH_ASKPASS": str(script),
            "SSH_ASKPASS_REQUIRE": "force",
            PASSWORD_ENV: settings.password,
        }

    async def _sftp(
        self, settings: RemoteSettings, batch: list[str], seconds: float, cwd: Path | None = None
    ) -> str:
        """Run a batch of sftp commands; its output. A line with a leading `-` may fail."""
        key_type = settings.host_key.split()[0]
        folder = await asyncio.to_thread(self._prepare, settings)
        with tempfile.TemporaryDirectory(prefix="run-", dir=folder) as run:
            env = await asyncio.to_thread(self._run_files, settings, Path(run))
            args = [
                "sftp",
                *(_PASSWORD_LOGIN if settings.by_password else ()),
                "-b",
                "-",
                "-F",
                "/dev/null",
                *(() if settings.by_password else _key_login(self._key)),
                *(
                    f"-o{option}"
                    for option in (
                        f"HostName={settings.host}",
                        f"Port={settings.port}",
                        f"User={settings.user}",
                        "IdentityAgent=none",
                        f"UserKnownHostsFile={run}/known_hosts",
                        "GlobalKnownHostsFile=/dev/null",
                        f"HostKeyAlias={ALIAS}",
                        f"HostKeyAlgorithms={_algorithms(key_type)}",
                        "StrictHostKeyChecking=yes",
                        "UpdateHostKeys=no",
                        "ConnectTimeout=15",
                        "ServerAliveInterval=15",
                        "ServerAliveCountMax=4",
                    )
                ),
                ALIAS,
            ]
            given = "".join(f"{line}\n" for line in batch).encode("utf-8")
            code, out, err = await self._call(args, given, cwd, seconds, env)
            again = _asked_again(run)
        if code != 0 and again:  # the password was refused
            raise RemoteError("copy_auth_failed")
        if code != 0:
            raise RemoteError(kind_of(err))
        return out.decode("utf-8", "replace")

    async def test(self, settings: RemoteSettings) -> None:
        """Log in, make the folder of the device, write a small file there and remove it."""
        folder = self.folder(settings)
        probe = f"{folder}/{PROBE}"
        own = await asyncio.to_thread(self._prepare, settings)
        with tempfile.TemporaryDirectory(dir=own) as work:
            await asyncio.to_thread(Path(work, PROBE).write_text, "confluxius\n", "ascii")
            await self._sftp(
                settings,
                [
                    f"-mkdir {_quoted(folder)}",
                    f"put {PROBE} {_quoted(probe)}",
                    f"rm {_quoted(probe)}",
                ],
                TEST_SECONDS,
                cwd=Path(work),
            )

    async def copy(
        self, settings: RemoteSettings, source: Path, keep: int, now: datetime | None = None
    ) -> list[str]:
        """Copy a backup file over, then remove the files there that the same rule of days
        as at home lets go; the names removed."""
        folder = self.folder(settings)
        final = f"{folder}/{source.name}"
        part = final + PART
        await self._sftp(
            settings,
            [
                f"-mkdir {_quoted(folder)}",
                f"-rm {_quoted(part)}",
                f"put {source.name} {_quoted(part)}",
                f"-rm {_quoted(final)}",
                f"rename {_quoted(part)} {_quoted(final)}",
            ],
            COPY_SECONDS,
            cwd=source.parent,
        )
        listed = await self._sftp(settings, [f"ls -1 {_quoted(folder)}"], LIST_SECONDS)
        names = [line.rsplit("/", 1)[-1].strip() for line in listed.splitlines()]
        names = [n for n in names if n and not n.startswith("sftp>")]
        gone = outdated(dated_names(names), keep, now=now, protect=source.name)
        stale = [n for n in names if n.endswith(PART) and n != source.name + PART]
        stale = [n for n in stale if dated_names([n.removesuffix(PART)])]
        if gone or stale:
            await self._sftp(
                settings, [f"-rm {_quoted(f'{folder}/{n}')}" for n in gone + stale], LIST_SECONDS
            )
        return gone
