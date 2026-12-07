from datetime import time
from pathlib import Path

from confluxius.config import CORE_CROSS_CHECKS, default_settings, load_config
from confluxius.storage.backup_settings import BackupSettings


def load(tmp_path, text):
    path = tmp_path / "confluxius.yaml"
    path.write_text(text, encoding="utf-8")
    return load_config(path, cross_checks=CORE_CROSS_CHECKS)


def test_defaults_are_on_at_half_past_three_keeping_seven():
    settings = BackupSettings.from_settings(default_settings()["storage"]["backup"])

    assert settings == BackupSettings(
        enabled=True,
        target=None,
        at=time(3, 30),
        keep=7,
        pages=0,
        pause_ms=20,
    )


def test_values_from_the_file_are_read(tmp_path):
    result = load(
        tmp_path,
        "storage:\n  backup:\n    enabled: true\n    target: /mnt/usb/confluxius\n"
        '    time: "01:15"\n    keep: 3\n    pages: 500\n    pause_ms: 0\n'
        "    include_secrets: true\n",
    )
    assert result.ok

    settings = BackupSettings.from_settings(result.config["storage"]["backup"])

    assert settings.enabled and settings.target == Path("/mnt/usb/confluxius")
    assert (settings.at, settings.keep, settings.pages, settings.pause_ms) == (
        time(1, 15),
        3,
        500,
        0,
    )


def test_bounds_are_reported(tmp_path):
    result = load(
        tmp_path,
        'storage:\n  backup:\n    keep: 0\n    time: "25:00"\n    pages: -1\n    pause_ms: 5001\n',
    )

    paths = {tuple(issue.path) for issue in result.issues}
    assert not result.ok
    assert {("storage", "backup", n) for n in ("keep", "time", "pages", "pause_ms")} <= paths


def test_enabled_without_a_target_is_fine(tmp_path):
    assert load(tmp_path, "storage:\n  backup:\n    enabled: true\n").ok


def test_disabled_without_a_target_is_fine(tmp_path):
    assert load(tmp_path, "storage:\n  backup:\n    keep: 3\n").ok
