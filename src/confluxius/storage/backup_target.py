"""Looking at the folder of the backups without hanging: a network drive whose server is off
can hold a single `stat` for a long time, and the checks run for every status of the platform.

Each check runs in a thread of its own and is waited for a bounded time; while one still
hangs, and for half a minute after one did not answer in time, the next call of the same check
does not wait at all and gets the answer for an unreachable folder. So a page that looks at a
dead network drive holds up the platform for a few seconds once, not at every look. Only the backup itself (in its worker thread) touches the folder for long.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

T = TypeVar("T")

WAIT_SECONDS = 2.0
QUIET_SECONDS = 30.0  # after a check that did not answer in time, the next ones do not wait
# file systems that reach a server: the backups there survive the loss of the device
NETWORK_TYPES = frozenset(
    {
        "cifs",
        "smb3",
        "smbfs",
        "nfs",
        "nfs4",
        "fuse.sshfs",
        "sshfs",
        "davfs",
        "fuse.davfs2",
        "afpfs",
        "ceph",
        "glusterfs",
        "fuse.glusterfs",
        "9p",
    }
)
MOUNTINFO = Path("/proc/self/mountinfo")

_busy: set[str] = set()
_quiet: dict[str, float] = {}  # name: until when its checks answer at once
_lock = threading.Lock()


def bounded(name: str, check: Callable[[], T], unreachable: T, wait: float = WAIT_SECONDS) -> T:
    """`check()` in a thread of its own, waited for `wait` seconds; `unreachable` when it takes
    longer, raises, or the same check of an earlier call still hangs."""
    with _lock:
        if name in _busy or time.monotonic() < _quiet.get(name, 0.0):
            return unreachable
        _busy.add(name)
    box: list[T] = []

    def work() -> None:
        try:
            box.append(check())
        except Exception:  # noqa: BLE001, S110 - a failing look is an unreachable folder
            pass
        finally:
            with _lock:
                _busy.discard(name)

    thread = threading.Thread(target=work, name=f"backup-look-{name}", daemon=True)
    thread.start()
    thread.join(wait)
    if thread.is_alive():
        with _lock:
            _quiet[name] = time.monotonic() + QUIET_SECONDS
        return unreachable
    with _lock:
        _quiet.pop(name, None)
    return box[0] if box else unreachable


def _unescape(field: str) -> str:
    """A path of mountinfo: blanks and the like stand as octal escapes."""
    out, i = [], 0
    while i < len(field):
        if field[i] == "\\" and i + 3 < len(field) and field[i + 1 : i + 4].isdigit():
            out.append(chr(int(field[i + 1 : i + 4], 8)))
            i += 4
        else:
            out.append(field[i])
            i += 1
    return "".join(out)


def mount_type(path: Path, mountinfo: Path = MOUNTINFO) -> str | None:
    """The file system type of the mount that holds `path`, None where it cannot be read
    (not Linux). Of several mounts on one point the last one counts: an automount shows as
    `autofs` under the mount it brings once it was used."""
    try:
        resolved = str(path.resolve())
        lines = mountinfo.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    best: tuple[int, str] | None = None
    for line in lines:
        left, sep, right = line.partition(" - ")
        fields, rest = left.split(), right.split()
        if not sep or len(fields) < 5 or not rest:
            continue
        point = _unescape(fields[4])
        inside = resolved == point or resolved.startswith(point.rstrip("/") + "/")
        if inside and (best is None or len(point) >= best[0]):
            best = (len(point), rest[0])
    return None if best is None else best[1]


def target_kind(target: Path, data_dir: Path, mountinfo: Path = MOUNTINFO) -> str:
    """network | other_device | same_device | unknown: where the backups lie compared with the
    data they save."""

    def look() -> str:
        # touch the folder first: an automount mounts now and shows its real type
        target_dev = target.stat().st_dev
        kind = mount_type(target, mountinfo)
        if kind in NETWORK_TYPES:
            return "network"
        return "same_device" if target_dev == data_dir.stat().st_dev else "other_device"

    return bounded(f"kind:{target}", look, "unknown")
