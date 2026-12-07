"""The profile files of the devices go into every backup and come back with it."""

import os

import pytest
import test_backup
from test_backup_package import bring_back, fresh, make
from test_restore import fill, make_backup, restore

from confluxius.storage import restore as storage_restore
from confluxius.storage.backup import BackupError
from confluxius.storage.restore import allowed_name

dirs = test_backup.dirs
NAMES = ("device-keller.yaml", "device-old.yaml.removed-20261204T120000Z")


def with_files(dirs, tag="saved"):
    folder = dirs[1] / "device-profiles"
    folder.mkdir()
    for name in NAMES:
        (folder / name).write_text(f"{tag} {name}\n", encoding="utf-8")
    (folder / "half.yaml.part").write_text("half", encoding="utf-8")
    return folder


def contents(config):
    folder = config / "device-profiles"
    return (
        {p.name: p.read_text(encoding="utf-8") for p in folder.iterdir()} if folder.is_dir() else {}
    )


def saved():
    return {name: f"saved {name}\n" for name in NAMES}


def occupied(tmp_path):
    config = tmp_path / "restored" / "config"
    (config / "device-profiles").mkdir(parents=True)
    (config / "device-profiles" / "device-now.yaml").write_text("now\n", encoding="utf-8")
    return config


def test_the_backup_holds_the_files(dirs):
    with_files(dirs)
    result = make_backup(dirs)
    assert {f.name for f in result.files} >= {f"device-profiles/{name}" for name in NAMES}
    assert not (result.path / "device-profiles" / "half.yaml.part").exists()


@pytest.mark.parametrize("with_config", [False, True])
def test_a_restore_brings_the_files_back_and_puts_the_present_ones_aside(
    dirs, tmp_path, with_config
):
    with_files(dirs)
    result = make_backup(dirs)
    occupied(tmp_path)

    _, config, done = restore(result.path, tmp_path, with_config=with_config)

    assert contents(config) == saved()
    assert (done.moved_to / "device-profiles" / "device-now.yaml").read_text() == "now\n"
    assert not list(config.glob("*restore-part*"))


def test_a_backup_without_files_leaves_the_present_ones(dirs, tmp_path):
    result = make_backup(dirs)
    occupied(tmp_path)
    _, config, _ = restore(result.path, tmp_path)
    assert contents(config) == {"device-now.yaml": "now\n"}


def test_a_restore_that_fails_halfway_puts_the_present_files_back(dirs, tmp_path, monkeypatch):
    with_files(dirs)
    result = make_backup(dirs)
    config = occupied(tmp_path)
    real = os.replace

    def failing(source, target):
        if str(target).endswith("device-old.yaml.removed-20261204T120000Z") and (
            "restore-part" in str(source)
        ):
            raise OSError(28, "full")
        return real(source, target)

    monkeypatch.setattr(storage_restore.os, "replace", failing)
    with pytest.raises(BackupError):
        restore(result.path, tmp_path)
    assert contents(config) == {"device-now.yaml": "now\n"}
    assert not list(config.glob("*restore-part*"))


@pytest.mark.parametrize(
    ("name", "allowed"),
    [
        ("device-profiles/device-a.yaml", True),
        ("device-profiles/device-a.yaml.removed-20261204T120000Z", True),
        ("device-profiles/sub/a.yaml", False),
        ("device-profiles/..", False),
        ("device-profiles", False),
        ("elsewhere/a.yaml", False),
        ("device-profiles/c:a", False),
    ],
)
def test_only_flat_files_are_placed(name, allowed):
    assert allowed_name(name) is allowed


def test_the_encrypted_package_brings_the_files_back(dirs, tmp_path):
    with_files(dirs)
    fill(dirs[0])
    made = make(dirs)
    data, config = fresh(tmp_path)
    bring_back(made.path, data, config)
    assert contents(config) == saved()
