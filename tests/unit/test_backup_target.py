import threading
import time
from pathlib import PurePosixPath

from confluxius.storage import backup_target
from confluxius.storage.backup_target import bounded, mount_type, target_kind

MOUNTS = """\
22 1 179:2 / / rw,noatime shared:1 - ext4 /dev/root rw
40 22 0:38 / /mnt/nas rw,relatime shared:20 - autofs systemd-1 rw,fd=50
41 40 0:52 / /mnt/nas rw,relatime shared:21 - cifs //fritz.box/FRITZ.NAS rw,vers=3.0
50 22 8:1 / /media/usb\\040stick rw,relatime shared:30 - vfat /dev/sda1 rw
"""


class _Fake(type(PurePosixPath())):
    """A path that resolves to itself (it need not exist)."""

    def resolve(self):
        return self


def _fake(path):
    return _Fake(path)


def _info(tmp_path, text=MOUNTS):
    path = tmp_path / "mountinfo"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_longest_mount_point_counts_and_the_last_mount_on_it(tmp_path):
    info = _info(tmp_path)
    assert mount_type(_fake("/mnt/nas/confluxius/pi4"), info) == "cifs"  # the automount was used
    assert mount_type(_fake("/var/backups/confluxius"), info) == "ext4"
    assert mount_type(_fake("/mnt/nasa"), info) == "ext4"  # not inside /mnt/nas
    assert mount_type(_fake("/media/usb stick/b"), info) == "vfat"  # a blank stands escaped


def test_without_mountinfo_the_type_is_unknown(tmp_path):
    assert mount_type(tmp_path, tmp_path / "missing") is None


def test_a_network_drive_is_named_as_such(tmp_path):
    target = tmp_path / "nas"
    target.mkdir()
    info = _info(
        tmp_path, f"1 0 0:1 / / rw - ext4 /dev/root rw\n2 1 0:2 / {target} rw - nfs4 server:/x rw\n"
    )
    assert target_kind(target, tmp_path, info) == "network"


def test_a_folder_on_the_same_disk_is_named_so(tmp_path):
    target = tmp_path / "backups"
    target.mkdir()
    info = _info(tmp_path, "1 0 0:1 / / rw - ext4 /dev/root rw\n")
    assert target_kind(target, tmp_path, info) == "same_device"


def test_a_missing_folder_is_unknown(tmp_path):
    assert target_kind(tmp_path / "gone", tmp_path, _info(tmp_path)) == "unknown"


def test_a_hanging_look_is_waited_for_a_bounded_time_and_not_twice(monkeypatch):
    monkeypatch.setattr(backup_target, "QUIET_SECONDS", 0.3)
    release = threading.Event()
    started = time.monotonic()
    assert bounded("hang", lambda: release.wait(10), "unreachable", wait=0.2) == "unreachable"
    assert time.monotonic() - started < 2
    # the first one still hangs: the second call does not wait at all
    started = time.monotonic()
    assert bounded("hang", lambda: True, "unreachable", wait=5) == "unreachable"
    assert time.monotonic() - started < 0.1
    release.set()
    # the first has ended, but the quiet time after it is not over yet
    assert bounded("hang", lambda: "fine", "unreachable", wait=1) == "unreachable"
    time.sleep(0.35)
    assert bounded("hang", lambda: "fine", "unreachable", wait=1) == "fine"


def test_after_a_timeout_the_next_looks_answer_at_once(monkeypatch):
    monkeypatch.setattr(backup_target, "QUIET_SECONDS", 30.0)
    release = threading.Event()
    assert bounded("dead", lambda: release.wait(10), "gone", wait=0.1) == "gone"
    release.set()
    time.sleep(0.05)  # the hanging look has ended by now
    started = time.monotonic()
    calls = []
    for _ in range(5):
        assert bounded("dead", lambda: calls.append(1), "gone", wait=2) == "gone"
    assert calls == [] and time.monotonic() - started < 0.1
    assert bounded("other", lambda: "fine", "gone") == "fine"  # each check counts alone


def test_a_failing_look_is_unreachable():
    def fail():
        raise OSError("gone")

    assert bounded("fail", fail, "unreachable") == "unreachable"
