"""`confluxius update`: fetch a release from GitHub, verify it and run its install.sh.

This runs as root on the device and loads code from the network, so the order is strict:
download both files into a fresh work folder, verify the SHA-256 sum, only then unpack (every
member is checked here) and only then run install.sh. Nothing on the system changes before the
verification has passed.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

from confluxius import __version__
from confluxius.update_check import is_newer, parse_version

DEFAULT_REPOSITORY = "confluxius/core"
EXIT_NEWER = 10
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
MAX_UNPACKED_BYTES = 1024 * 1024 * 1024
MAX_RELEASE_JSON = 1024 * 1024
MAX_MEMBERS = 5000
TIMEOUT_SECONDS = 30.0
DEADLINE_SECONDS = 900.0
CHUNK = 65536
# GitHub redirects the assets of a release to the second pair
ALLOWED_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
_SUM_LINE = re.compile(r"([0-9A-Fa-f]{64}) [ *](.+)")
_DRIVE = re.compile(r"[A-Za-z]:")

MESSAGES = {
    "checksum_mismatch": "Die Prüfsumme des Archivs stimmt nicht überein. Es wurde nichts verändert.",
    "checksum_missing": "Für das Archiv fehlt die Prüfsumme in SHA256SUMS. Es wurde nichts verändert.",
    "archive_unsafe": "Das Archiv enthält unzulässige Dateien. Es wurde nichts verändert.",
    "older_than_installed": "Die gewünschte Version ist älter als die installierte. Sie wird nicht "
    "eingespielt; ältere Stände liegen als Sicherung unter /var/backups/confluxius-update.",
    "archive_mismatch": "Der Inhalt des Archivs passt nicht zur Version der Veröffentlichung. "
    "Es wurde nichts verändert.",
    "no_release": "Es wurde keine passende Version gefunden.",
    "not_root": "Das Update braucht Administratorrechte: sudo confluxius-update",
    "locked": "Es läuft schon ein Update. Läuft keines, löschen Sie die Sperrdatei.",
    "download_failed": "Der Download ist fehlgeschlagen.",
}


class UpdateError(Exception):
    """A step of the update failed; `code` is stable, the message is for the user."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        text = MESSAGES.get(code, code)
        super().__init__(f"{text} {detail}".strip())


Download = Callable[[str, Path], None]
RunInstall = Callable[[Path], int]


def check_url(url: str) -> None:
    """Only HTTPS to the hosts GitHub serves releases from, nothing else."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise UpdateError("download_failed", "Die Adresse ist ungültig.") from None
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or host not in ALLOWED_HOSTS
        or parts.username is not None
        or port not in (None, 443)
    ):
        raise UpdateError("download_failed", "Die Adresse ist nicht zulässig.")


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is followed only to an allowed https host."""

    def redirect_request(self, req: Any, fp: Any, code: Any, msg: Any, headers: Any, newurl: Any):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


JSON_ACCEPT = "application/vnd.github+json"
BINARY_ACCEPT = "application/octet-stream"


def download_file(url: str, dest: Path, accept: str | None = None) -> None:
    """Stream `url` into `dest` (timeout, size cap, redirects only to allowed hosts).

    `accept` is the Accept header; by default the GitHub JSON type for the API host (it refuses
    anything else with 415) and the binary type for the assets."""
    check_url(url)
    if accept is None:
        accept = (
            JSON_ACCEPT
            if (urlsplit(url).hostname or "").lower() == "api.github.com"
            else BINARY_ACCEPT
        )
    opener = urllib.request.build_opener(_CheckedRedirect)
    request = urllib.request.Request(
        url, headers={"User-Agent": f"confluxius/{__version__}", "Accept": accept}
    )
    deadline = time.monotonic() + DEADLINE_SECONDS
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            check_url(response.geturl())
            if response.status != 200:
                raise UpdateError("download_failed", f"(HTTP {response.status})")
            if int(response.headers.get("Content-Length") or 0) > MAX_DOWNLOAD_BYTES:
                raise UpdateError("download_failed", "Die Datei ist zu groß.")
            size = 0
            with dest.open("wb") as out:
                while chunk := response.read(CHUNK):
                    size += len(chunk)
                    if size > MAX_DOWNLOAD_BYTES or time.monotonic() > deadline:
                        raise UpdateError(
                            "download_failed", "Die Datei ist zu groß oder zu langsam."
                        )
                    out.write(chunk)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise UpdateError("no_release") from None
        raise UpdateError("download_failed", f"(HTTP {error.code})") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise UpdateError("download_failed") from None


def verify_sha256(archive: Path, sums_text: str, name: str) -> None:
    """The archive's SHA-256 must equal every line of `sums_text` that names `name`."""
    wanted = []
    for line in sums_text.splitlines():
        found = _SUM_LINE.fullmatch(line.strip())
        if found is not None and found.group(2) == name:
            wanted.append(found.group(1).lower())
    if not wanted:
        raise UpdateError("checksum_missing")
    digest = hashlib.sha256()
    with archive.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    actual = digest.hexdigest()
    if not all(hmac.compare_digest(actual, each) for each in wanted):
        raise UpdateError("checksum_mismatch")


def _unsafe_name(name: str) -> bool:
    flat = name.replace("\\", "/")
    parts = PurePosixPath(flat).parts
    return (
        not flat
        or "\0" in flat
        or flat.startswith("/")
        or _DRIVE.match(flat) is not None
        or ".." in parts
    )


def _check_members(members: list[tarfile.TarInfo], root: Path) -> None:
    """No absolute names, no `..`, no links, devices or other special files, a size limit."""
    if len(members) > MAX_MEMBERS or sum(m.size for m in members) > MAX_UNPACKED_BYTES:
        raise UpdateError("archive_unsafe", "(zu groß)")
    for member in members:
        if _unsafe_name(member.name) or not (member.isreg() or member.isdir()):
            raise UpdateError("archive_unsafe", f"({member.name[:80]!r})")
        path = (root / member.name.replace("\\", "/")).resolve()
        if path != root and root not in path.parents:
            raise UpdateError("archive_unsafe", f"({member.name[:80]!r})")


def _unpack(tar: tarfile.TarFile, member: tarfile.TarInfo, root: Path) -> None:
    path = root / member.name
    if member.isdir():
        path.mkdir(parents=True, exist_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    source = tar.extractfile(member)
    if source is None:
        raise UpdateError("archive_unsafe", f"({member.name[:80]!r})")
    with source, path.open("wb") as out:
        shutil.copyfileobj(source, out)
    path.chmod(member.mode & 0o755 | 0o600)


def safe_extract(archive: Path, target: Path) -> Path:
    """Unpack regular files and folders only; return the folder that holds install.sh.

    Every member is checked before the first one is written (`tarfile` filters are not in
    every 3.11).
    """
    root = target.resolve()
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            _check_members(members, root)
            for member in members:
                _unpack(tar, member, root)
    except (tarfile.TarError, EOFError, OSError, UnicodeError):
        raise UpdateError("archive_unsafe", "(nicht lesbar)") from None
    found = [p for p in (root, *sorted(root.iterdir())) if (p / "install.sh").is_file()]
    if not found:
        raise UpdateError("archive_unsafe", "(install.sh fehlt)")
    return found[0]


def _check_content(unpacked: Path, folder: Path, version: str) -> None:
    """The archive must hold what its release says: one folder confluxius-<version> with the
    wheel of that version (a mislabelled release must not pass the downgrade check)."""
    top = sorted(p.name for p in unpacked.iterdir())
    wheels = [p.name for p in folder.glob(f"confluxius-{version}-*.whl")]
    # `folder` comes resolved from safe_extract; `unpacked` may name the same place otherwise
    if folder.parent != unpacked.resolve() or top != [f"confluxius-{version}"] or len(wheels) != 1:
        raise UpdateError("archive_mismatch", f"(erwartet confluxius-{version})")


def _release_json(path: Path) -> dict[str, Any]:
    try:
        if path.stat().st_size > MAX_RELEASE_JSON:
            raise ValueError
        answer = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise UpdateError("no_release") from None
    if not isinstance(answer, dict):
        raise UpdateError("no_release")
    return answer


def _asset_url(release: dict[str, Any], name: str) -> str:
    assets = release.get("assets")
    for asset in assets if isinstance(assets, list) else []:
        if isinstance(asset, dict) and asset.get("name") == name:
            url = asset.get("browser_download_url")
            if isinstance(url, str):
                check_url(url)
                return url
    raise UpdateError("no_release", f"({name} fehlt)")


def _acquire(lock_path: Path) -> None:
    try:
        handle = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise UpdateError("locked", f"({lock_path})") from None
    except OSError:
        raise UpdateError("download_failed", f"(Sperrdatei {lock_path})") from None
    with os.fdopen(handle, "w") as lock:
        lock.write(str(os.getpid()))


def run_update(
    repository: str,
    current: str,
    version: str | None,
    check_only: bool,
    *,
    download: Download,
    run_install: RunInstall,
    lock_path: Path,
) -> int:
    """0: done or already current; 10: with `check_only`, a newer version exists; 1: the
    installation failed (install.sh has put the old state back). Other failures raise UpdateError."""
    if not _REPOSITORY.fullmatch(repository):
        raise UpdateError("no_release", "(Repository ungültig)")
    print(f"Quelle: github.com/{repository}")
    if version is not None:
        version = version.strip().lstrip("vV")
        if parse_version(version) is None:
            raise UpdateError("no_release", "(Version ungültig)")
        url = f"https://api.github.com/repos/{repository}/releases/tags/v{version}"
    else:
        url = f"https://api.github.com/repos/{repository}/releases/latest"
    if not check_only:
        _acquire(lock_path)
    work: Path | None = None
    try:
        work = Path(tempfile.mkdtemp(prefix="confluxius-update-"))
        return _update(current, url, check_only, download, run_install, work)
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
        if not check_only:
            lock_path.unlink(missing_ok=True)


def _update(
    current: str,
    url: str,
    check_only: bool,
    download: Download,
    run_install: RunInstall,
    work: Path,
) -> int:
    check_url(url)
    download(url, work / "release.json")
    release = _release_json(work / "release.json")
    tag = release.get("tag_name")
    latest = tag.strip().lstrip("vV") if isinstance(tag, str) else ""
    if parse_version(latest) is None:
        raise UpdateError("no_release", "(Version unlesbar)")
    newer = is_newer(latest, current)
    if check_only:
        if newer:
            print(f"Es gibt eine neuere Version: {latest} (installiert: {current}).")
            print("Einspielen mit: sudo confluxius-update")
            return EXIT_NEWER
        print(f"Sie haben bereits die neueste Version ({current}).")
        return 0
    if is_newer(current, latest):
        raise UpdateError("older_than_installed", f"({latest} < {current})")
    if not newer:
        print(f"Sie haben bereits die neueste Version ({current}).")
        return 0

    name = f"confluxius-{latest}-linux.tar.gz"
    archive_url, sums_url = _asset_url(release, name), _asset_url(release, "SHA256SUMS")
    print(f"Lade Version {latest} (installiert: {current}) ...")
    archive, sums = work / name, work / "SHA256SUMS"
    download(archive_url, archive)
    download(sums_url, sums)
    verify_sha256(archive, sums.read_text(encoding="utf-8", errors="replace"), name)
    print("Die Prüfsumme stimmt. Entpacke ...")
    unpacked = work / "unpacked"
    unpacked.mkdir()
    folder = safe_extract(archive, unpacked)
    _check_content(unpacked, folder, latest)
    print("Starte die Installation ...")
    if run_install(folder) != 0:
        print("Die Installation ist fehlgeschlagen; siehe die Meldungen oben.")
        return 1
    print(f"Version {latest} ist installiert.")
    return 0


def default_lock_path() -> Path:
    # /run is root-only; where it is missing or not writable (tests, other systems) use the temp dir
    base = Path("/run")
    if not (base.is_dir() and os.access(base, os.W_OK)):
        base = Path(tempfile.gettempdir())
    return base / "confluxius-update.lock"


def run_install_sh(folder: Path) -> int:
    shell = "/bin/bash" if Path("/bin/bash").exists() else "bash"
    return subprocess.run([shell, str(folder / "install.sh")], cwd=folder, check=False).returncode


def update_command(arguments: list[str], current: str) -> int:
    """The `update` subcommand: parse, check the rights, run, print errors in German.

    The repository is `--repository` or the built-in default, never the configuration: the
    service can change that, and this runs as root."""
    import argparse
    import io
    import sys

    parser = argparse.ArgumentParser(prog="confluxius update", description="update confluxius")
    parser.add_argument("--check", action="store_true", help="only look for a newer version")
    parser.add_argument("--version", help="install this version instead of the newest")
    parser.add_argument("--repository", metavar="OWNER/NAME", help="where the releases are")
    args = parser.parse_args(arguments)
    # into a pipe or a log Python writes late: install.sh and the errors would overtake us
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)
    geteuid = getattr(os, "geteuid", None)
    try:
        if not args.check and (geteuid is None or geteuid() != 0):
            raise UpdateError("not_root")
        repository = args.repository or DEFAULT_REPOSITORY
        return run_update(
            repository,
            current,
            args.version,
            args.check,
            download=download_file,
            run_install=run_install_sh,
            lock_path=default_lock_path(),
        )
    except UpdateError as error:
        print(f"Fehler: {error} [{error.code}]", file=sys.stderr)
        return 1
