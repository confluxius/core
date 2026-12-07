import os
import socket
import stat
import sys
from pathlib import Path

import pytest

from confluxius.platform import GenericPlatform, detect_platform

linux_only = pytest.mark.skipif(sys.platform != "linux", reason="needs Linux")


def make_generic(tmp_path):
    return GenericPlatform(tmp_path / "config", tmp_path / "data")


def make_linux(tmp_path):
    from confluxius.platform.linux import LinuxPlatform

    env = {
        "CONFLUXIUS_CONFIG_DIR": str(tmp_path / "config"),
        "CONFLUXIUS_DATA_DIR": str(tmp_path / "data"),
    }
    return LinuxPlatform(env, timesync_dir=tmp_path / "timesync")


FACTORIES = [make_generic, pytest.param(make_linux, marks=linux_only)]


@pytest.mark.parametrize("factory", FACTORIES)
def test_contract_every_platform_behaves_the_same_way(factory, tmp_path):
    platform = factory(tmp_path)
    assert platform.config_dir == tmp_path / "config"
    assert platform.data_dir == tmp_path / "data"
    assert platform.log_file() is None or isinstance(platform.log_file(), Path)
    assert platform.time_is_synchronized() in (True, False, None)
    # Without a service manager the notifications must be harmless.
    platform.notify_ready()
    platform.notify_alive()
    platform.notify_stopping()


@pytest.mark.parametrize("factory", FACTORIES)
@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_contract_secret_file_becomes_owner_only(factory, tmp_path):
    secret = tmp_path / "secrets.yaml"
    secret.write_text("token: x\n", encoding="utf-8")
    os.chmod(secret, 0o644)
    factory(tmp_path).protect_secret_file(secret)
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600


def test_generic_platform_takes_directories_from_the_environment(tmp_path):
    env = {"CONFLUXIUS_CONFIG_DIR": str(tmp_path / "c"), "CONFLUXIUS_DATA_DIR": str(tmp_path / "d")}
    platform = GenericPlatform.from_env(env)
    assert (platform.config_dir, platform.data_dir) == (tmp_path / "c", tmp_path / "d")


def test_detect_platform_without_service_manager_is_generic():
    assert detect_platform({}).name == "generic"


@linux_only
def test_detect_platform_under_systemd_is_linux():
    assert detect_platform({"NOTIFY_SOCKET": "/run/x"}).name == "linux"


@linux_only
def test_linux_sends_service_notifications_to_the_notify_socket(tmp_path):
    from confluxius.platform.linux import LinuxPlatform

    address = str(tmp_path / "notify.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
        receiver.bind(address)
        receiver.settimeout(1)
        platform = LinuxPlatform({"NOTIFY_SOCKET": address})
        platform.notify_ready()
        platform.notify_alive()
        platform.notify_stopping()
        received = [receiver.recv(64) for _ in range(3)]
    assert received == [b"READY=1", b"WATCHDOG=1", b"STOPPING=1"]


@linux_only
def test_linux_reads_time_synchronization_from_timesyncd(tmp_path):
    platform = make_linux(tmp_path)
    assert platform.time_is_synchronized() is None
    (tmp_path / "timesync").mkdir()
    assert platform.time_is_synchronized() is False
    (tmp_path / "timesync" / "synchronized").touch()
    assert platform.time_is_synchronized() is True


def test_empty_notify_socket_selects_the_generic_platform():
    assert isinstance(detect_platform({"NOTIFY_SOCKET": ""}), GenericPlatform)


def test_linux_platform_resolves_relative_directories(tmp_path, monkeypatch):
    from confluxius.platform.linux import LinuxPlatform

    monkeypatch.chdir(tmp_path)
    platform = LinuxPlatform({"CONFLUXIUS_CONFIG_DIR": "cfg", "CONFLUXIUS_DATA_DIR": "dat"})
    assert platform.config_dir == (tmp_path / "cfg").resolve()
    assert platform.data_dir == (tmp_path / "dat").resolve()


def test_linux_backs_up_below_var_backups_and_never_creates_the_folder(tmp_path):
    from confluxius.platform.linux import LinuxPlatform

    standard = LinuxPlatform({})
    chosen = LinuxPlatform({"CONFLUXIUS_BACKUP_DIR": str(tmp_path / "copies")})

    assert standard.backup_dir == Path("/var/backups/confluxius").resolve()
    assert chosen.backup_dir == (tmp_path / "copies").resolve()
    assert not standard.creates_backup_dir and not chosen.creates_backup_dir


def test_the_generic_platform_backs_up_beside_the_data_directory(tmp_path):
    standard = GenericPlatform(tmp_path / "config", tmp_path / "data")
    chosen = GenericPlatform.from_env({"CONFLUXIUS_BACKUP_DIR": str(tmp_path / "copies")})

    assert standard.backup_dir == tmp_path / "data-backups"
    assert chosen.backup_dir == (tmp_path / "copies").resolve()
    assert standard.creates_backup_dir and chosen.creates_backup_dir


@linux_only
def test_linux_asks_systemd_for_a_longer_start(tmp_path):
    from confluxius.platform.linux import LinuxPlatform

    address = str(tmp_path / "notify.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
        receiver.bind(address)
        receiver.settimeout(1)
        LinuxPlatform({"NOTIFY_SOCKET": address}).extend_start_timeout(120)
        assert receiver.recv(64) == b"EXTEND_TIMEOUT_USEC=120000000"
