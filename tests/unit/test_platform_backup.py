"""The backup of the platform as one piece: built, checked and closed together."""

import asyncio
import logging

from test_app import RecordingPlatform

from confluxius.config import default_settings
from confluxius.core.clock import FakeClock
from confluxius.i18n import Translator
from confluxius.platform_backup import PlatformBackup, apply_confirmed_restore


def build(tmp_path, **section):
    tmp_path.mkdir(exist_ok=True)
    platform = RecordingPlatform(tmp_path)
    platform.data_dir.mkdir()
    settings = default_settings()
    settings["storage"]["backup"].update(section)
    return PlatformBackup(
        platform,
        FakeClock(),
        platform.config_dir / "anlage.yaml",
        lambda: settings,
        zone=lambda: None,
        notifications=lambda: None,
        translator=Translator(),
    )


def test_a_backup_that_was_written_is_handed_to_the_copy(tmp_path):
    backup, handed = build(tmp_path), []

    async def after(path, now):
        handed.append((path, now))

    backup.copier.after_backup = after
    asyncio.run(backup.service._after(tmp_path / "x.cfxbackup", None))
    assert handed == [(tmp_path / "x.cfxbackup", None)]


def test_an_unusable_target_is_a_warning_only_while_the_schedule_is_on(tmp_path, caplog):
    missing = str(tmp_path / "usb-stick")
    with caplog.at_level(logging.WARNING):
        build(tmp_path / "off", enabled=False, target=missing).check_target()
        assert caplog.records == []
        build(tmp_path / "on", enabled=True, target=missing).check_target()
    assert [r.getMessage() for r in caplog.records] == [
        "backup target unusable: target_missing; no backups are made"
    ]


def test_without_a_confirmed_restore_nothing_is_applied(tmp_path):
    platform = RecordingPlatform(tmp_path)
    config_file = platform.config_dir / "anlage.yaml"
    assert asyncio.run(apply_confirmed_restore(platform, config_file, FakeClock())) is None
