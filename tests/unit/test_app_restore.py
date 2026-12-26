"""A confirmed restore is applied when the platform starts, before it reads anything."""

import asyncio
import shutil
import time

import httpx
import pytest
import test_backup
from net import free_port, wait_until
from test_app import RecordingPlatform, run_app
from test_restore import NOW, fill
from test_restore_pending import KEY, PASSWORD, with_a_user

from confluxius import app as app_module
from confluxius import platform_backup
from confluxius.storage.backup_package import create_package
from confluxius.storage.restore import KNOWN_SCHEMAS
from confluxius.storage.restore_pending import (
    PENDING_DIR,
    UPLOAD_NAME,
    Outcome,
    check_upload,
    confirm_pending,
    pending_dir,
)

dirs = test_backup.dirs


class Platform(RecordingPlatform):
    def extend_start_timeout(self, seconds):
        self.calls.append(("extend", seconds))


@pytest.fixture
def made(dirs):
    """A package with a configuration of its own name and a port of its own."""
    data, config, target = dirs
    port = free_port()
    (config / "confluxius.yaml").write_text(
        f"name: Sicherung\nweb: {{port: {port}}}\n", encoding="utf-8"
    )
    (config / "secrets.yaml").write_text("probe: geheim\n", encoding="utf-8")
    fill(data)
    with_a_user(data)
    return create_package(data, config, target, key=KEY, now=NOW, version="0.1.0").path, port


def staged(tmp_path, path, port):
    (tmp_path / "new").mkdir()
    platform = Platform(tmp_path / "new")
    (platform.config_dir / "confluxius.yaml").write_text(
        f"name: Neu\nweb: {{port: {port}}}\n", encoding="utf-8"
    )
    platform.data_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, pending_dir(platform.data_dir) / UPLOAD_NAME)
    check_upload(
        platform.data_dir,
        PASSWORD,
        program_version="0.1.0",
        known_schemas=KNOWN_SCHEMAS,
    )
    confirm_pending(platform.data_dir)
    return platform


def run(platform, port, scenario):
    out = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}/api/v1", timeout=15) as c:
            out["result"] = await scenario(app, c)

    _app, code, _events, logs = run_app(platform, during, start_web=True)
    assert code == 0
    return out["result"], [str(record) for record in logs]


def test_start_applies_before_the_configuration_is_read(tmp_path, made):
    path, port = made
    platform = staged(tmp_path, path, port)

    async def scenario(app, client):
        start = (await client.get("/ui/start")).json()
        login = await client.post("/auth/login", json={"name": "admin", "password": PASSWORD})
        return (app.settings["name"], start), login.status_code

    ((name, start), login), logs = run(platform, port, scenario)

    assert (name, start["setup_pending"], login) == ("Sicherung", False, 200)
    assert not (platform.data_dir / PENDING_DIR).exists()
    assert (platform.config_dir / "secrets.yaml").read_text(encoding="utf-8") == "probe: geheim\n"
    assert any("restore applied" in line for line in logs)
    assert platform.calls[0] == ("extend", 120.0)


def test_a_failed_apply_starts_as_before_and_shows_why(tmp_path, made):
    path, port = made
    platform = staged(tmp_path, path, port)
    (platform.data_dir / PENDING_DIR / "unpacked" / "secrets.yaml").write_text("x", "utf-8")

    async def scenario(app, client):
        return app.settings["name"], (await client.get("/ui/start")).json()

    (name, start), logs = run(platform, port, scenario)

    assert (name, start["setup_pending"]) == ("Neu", True)
    assert start["restore"] == {"confirmed": False, "failed": "checksum_mismatch", "applied": False}
    assert any("restore failed: checksum_mismatch" in line for line in logs)


def test_a_setup_by_hand_ends_what_was_uploaded(tmp_path):
    port = free_port()
    platform = Platform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        f"web: {{port: {port}}}\n", encoding="utf-8"
    )

    async def scenario(app, client):
        code = (platform.data_dir / "setup-code.txt").read_text(encoding="utf-8").strip()
        headers = {"X-Setup-Code": code}
        sent = await client.put("/restore/file", headers=headers, content=b"nothing useful")
        assert sent.status_code == 201, sent.text
        made = await client.post(
            "/auth/setup", json={"code": code, "name": "admin", "password": PASSWORD}
        )
        return made.status_code

    status, _ = run(platform, port, scenario)

    assert status == 201
    assert not (platform.data_dir / PENDING_DIR).exists()


def test_a_long_apply_asks_for_more_time(tmp_path, monkeypatch):
    platform = Platform(tmp_path)
    (platform.data_dir / PENDING_DIR).mkdir(parents=True)

    def slow(*args, **kwargs):
        time.sleep(0.3)
        return Outcome(True, "")

    monkeypatch.setattr(platform_backup, "apply_pending", slow)
    monkeypatch.setattr(platform_backup, "RESTORE_EXTEND_EVERY", 0.05)

    run_app(platform)

    assert platform.calls.count(("extend", 120.0)) >= 3
    assert platform.calls.index(("extend", 120.0)) < platform.calls.index("ready")


def test_a_start_without_a_pending_restore_asks_for_nothing(tmp_path):
    platform = Platform(tmp_path)

    run_app(platform)

    assert not any(isinstance(call, tuple) for call in platform.calls)


def test_the_configuration_file_in_use_is_the_one_applied_and_backed_up(tmp_path, monkeypatch):
    platform = Platform(tmp_path)
    mine = tmp_path / "elsewhere" / "anlage.yaml"
    platform.data_dir.mkdir(parents=True, exist_ok=True)
    pending_dir(platform.data_dir)
    seen = {}

    def apply(data_dir, config_dir, **kwargs):
        seen["apply"] = (config_dir, kwargs["config_name"])

    def service(**kwargs):
        seen["backup"] = (kwargs["config_dir"], kwargs["config_name"])
        raise StopIteration  # nothing more of the backup is needed here

    monkeypatch.setattr(platform_backup, "apply_pending", apply)
    monkeypatch.setattr(platform_backup, "BackupService", service)
    app = app_module.App(platform, config_file=mine, start_web=False)
    asyncio.run(app._apply_restore())
    with pytest.raises(StopIteration):
        app._build_backup()

    assert seen == {"apply": (mine.parent, "anlage.yaml"), "backup": (mine.parent, "anlage.yaml")}
