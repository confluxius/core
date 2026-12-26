"""The programs of the status API are loaded before devices and brokers are connected: loading
them holds up the event loop, on a Raspberry Pi 2 for more than a second."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_app import RecordingPlatform, free_port, run_app, web_config

from confluxius import platform_web

START = """
import asyncio, json, sys
from pathlib import Path

root = Path(sys.argv[1])
from confluxius.app import App
from confluxius.platform.generic import GenericPlatform

class Quiet(GenericPlatform):
    def install_stop_handler(self, loop, callback):
        pass

before = []

class Watched(App):
    async def _start_plugin_groups(self, *args):
        before.extend(sys.modules)
        await super()._start_plugin_groups(*args)

async def main():
    app = Watched(Quiet(root / "config", root / "data"))
    running = asyncio.ensure_future(app.run())
    async with asyncio.timeout(60):
        while app.web is None or not app.web.started:
            assert not running.done()
            await asyncio.sleep(0.02)
    late = sorted(set(sys.modules) - set(before))
    app.request_stop()
    await running
    print(json.dumps({"counted": len(before), "late": late}))

asyncio.run(main())
"""


@pytest.mark.parametrize(
    "place", ["host: 127.0.0.1", "host: 0.0.0.0, setup_from_network: true"], ids=["local", "https"]
)
def test_the_web_start_loads_nothing_once_the_plugins_run(tmp_path: Path, place: str):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "confluxius.yaml").write_text(
        f"web: {{{place}, port: {free_port()}}}\n", encoding="utf-8"
    )
    # a process of its own: here other tests have loaded everything long ago
    done = subprocess.run(
        [sys.executable, "-c", START, str(tmp_path)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr[-2000:]
    found = json.loads(done.stdout.splitlines()[-1])
    assert found["counted"] > 0  # the plugin host was started
    # a small part of Python itself, loaded with the first thread (the metrics file)
    assert set(found["late"]) <= {"concurrent.futures.thread"}


def test_a_program_that_cannot_be_loaded_does_not_stop_the_platform(tmp_path, monkeypatch):
    asked = []

    def broken(name):
        asked.append(name)
        raise ImportError("no such file /secret/place")

    monkeypatch.setattr(platform_web, "import_module", broken)
    platform = RecordingPlatform(tmp_path)
    web_config(platform, free_port())
    _app, code, _, records = run_app(platform, start_web=True)
    assert code == 0
    assert asked == list(platform_web.WEB_MODULES)
    assert "/secret/place" not in str(records)


def test_a_status_api_that_is_switched_off_loads_nothing(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(platform_web, "import_module", asked.append)
    platform = RecordingPlatform(tmp_path)
    web_config(platform, free_port(), "  enabled: false\n")
    _app, code, _, _ = run_app(platform, start_web=True)
    assert code == 0
    assert asked == []
