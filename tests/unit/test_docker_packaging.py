"""The files of the Docker image: start script, Compose template, Dockerfile.

The start script runs here as an ordinary user; its root part (chown, setpriv) is checked by the
smoke test of the built image in the CI (tools/docker_smoke.sh)."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DOCKER = ROOT / "packaging" / "docker"
ENTRYPOINT = DOCKER / "entrypoint.sh"
BASH = shutil.which("bash")

linux_user = pytest.mark.skipif(
    BASH is None or sys.platform != "linux" or os.geteuid() == 0,
    reason="needs bash on Linux, run as an ordinary user",
)

START_CONFIG = {"web": {"host": "0.0.0.0", "setup_from_network": True}}


class Rig:
    def __init__(self, tmp_path: Path):
        self.config = tmp_path / "config"
        self.data = tmp_path / "data"
        self.backups = tmp_path / "backups"
        for folder in (self.config, self.data, self.backups):
            folder.mkdir()
        self.devices = tmp_path / "dev"
        self.devices.mkdir()
        program = tmp_path / "program"
        program.write_text('#!/bin/bash\necho "started as $(id -u):$*"\n', encoding="utf-8")
        program.chmod(0o755)
        self.env = {
            **os.environ,
            "CONFLUXIUS_CONFIG_DIR": str(self.config),
            "CONFLUXIUS_DATA_DIR": str(self.data),
            "CONFLUXIUS_BACKUP_DIR": str(self.backups),
            "CONFLUXIUS_DEVICES_GLOB": f"{self.devices}/ttyUSB* {self.devices}/ttyACM*",
            "CONFLUXIUS_EXEC": f"{program} --flag",
        }

    def run(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [BASH, str(ENTRYPOINT)], env=self.env, capture_output=True, text=True, check=False
        )

    def device_groups(self) -> str:
        return self.call("device_groups").stdout

    def call(self, function: str) -> subprocess.CompletedProcess[str]:
        script = f'CONFLUXIUS_ENTRYPOINT_LIB=1 . "{ENTRYPOINT}"; {function}'
        return subprocess.run(
            [BASH, "-c", script], env=self.env, capture_output=True, text=True, check=False
        )


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


@linux_user
def test_entrypoint_writes_the_start_config(rig):
    done = rig.run()
    assert done.returncode == 0, done.stderr
    config = rig.config / "confluxius.yaml"
    assert yaml.safe_load(config.read_text(encoding="utf-8")) == START_CONFIG


@linux_user
def test_entrypoint_keeps_an_existing_config(rig):
    config = rig.config / "confluxius.yaml"
    config.write_bytes(b"web:\n  port: 9000\n# mine\n")
    assert rig.run().returncode == 0
    assert config.read_bytes() == b"web:\n  port: 9000\n# mine\n"


@linux_user
def test_entrypoint_names_the_folder_it_cannot_write(rig):
    rig.data.chmod(0o500)
    try:
        done = rig.run()
    finally:
        rig.data.chmod(0o700)
    assert done.returncode != 0
    assert str(rig.data) in done.stderr
    assert f"UID {os.getuid()}" in done.stderr
    assert "started as" not in done.stdout


@linux_user
def test_entrypoint_without_root_starts_directly(rig):
    done = rig.run()
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().splitlines()[-1] == f"started as {os.getuid()}:--flag"


@linux_user
def test_entrypoint_groups_follow_the_devices(rig):
    assert rig.device_groups() == ""
    for name in ("ttyUSB0", "ttyUSB1", "ttyACM0"):
        (rig.devices / name).write_text("", encoding="utf-8")
        (rig.devices / name).chmod(0o660)  # a serial device: its group may read and write
    # all three files have the group of this user: it is named once
    assert rig.device_groups() == str(os.getgid())


def test_compose_template():
    service = yaml.safe_load((DOCKER / "compose.yaml").read_text(encoding="utf-8"))["services"][
        "confluxius"
    ]
    assert service["image"] == "ghcr.io/confluxius/core:latest"
    assert service["restart"] == "unless-stopped"
    assert service["network_mode"] == "host"
    assert "user" not in service
    targets = {volume.split(":")[1] for volume in service["volumes"]}
    assert targets == {"/config", "/data", "/backups"}


def test_dockerfile_basics():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^FROM python:3\.13-slim@sha256:[0-9a-f]{64}$", text, re.MULTILINE)
    assert "CONFLUXIUS_CONTAINER=1" in text
    assert "HEALTHCHECK" in text
    assert "EXPOSE 8470" in text
    assert "org.opencontainers.image.source=https://github.com/confluxius/core" in text
    assert "\nUSER " not in text  # the start script leaves root, not the image


def test_the_image_brings_setpriv_and_the_ssh_client():
    # setpriv for the start script; ssh, sftp and ssh-keyscan for the SFTP copy of the backups
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    assert "openssh-client" in text
    assert "command -v setpriv" in text


def test_the_build_context_holds_only_what_the_image_needs():
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert ignored[0] == "*"
    assert {"!dist/*.whl", "!packaging/linux/requirements.txt", "!packaging/docker/"} <= set(
        ignored
    )


@linux_user
def test_a_device_without_group_rights_is_named(rig):
    device = rig.devices / "ttyUSB0"
    device.write_text("", encoding="utf-8")
    device.chmod(0o600)
    done = rig.call("device_groups")
    assert done.returncode == 0
    assert str(device) in done.stderr
    assert "Gruppe" in done.stderr


@linux_user
def test_an_unwritable_config_folder_ends_with_a_message(rig):
    rig.config.chmod(0o500)
    try:
        done = rig.call("write_start_config")
    finally:
        rig.config.chmod(0o700)
    assert done.returncode != 0
    assert str(rig.config) in done.stderr
    assert "UID" in done.stderr


def test_the_smoke_test_asks_docker_top_for_the_pid_column():
    # dockerd refuses `docker top` output without a PID column
    text = (ROOT / "tools" / "docker_smoke.sh").read_text(encoding="utf-8")
    assert "docker top" in text
    assert "-eo pid,uid,args" in text
