"""The probe reads one instance once as a connection test and stores nothing (D23)."""

import asyncio
import json
import os
import queue
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import confluxius.probe as probe_module
from confluxius.platform import GenericPlatform
from confluxius.probe import probe_instance

ROOT = Path(__file__).resolve().parents[2]
SOURCE = str(ROOT / "src")
VALUES = "holding: {30775: 500, 30776: 1, 40100: 1000}\n"


def child_env(root):
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(filter(None, [SOURCE, os.environ.get("PYTHONPATH")])),
        "CONFLUXIUS_CONFIG_DIR": str(root / "config"),
        "CONFLUXIUS_DATA_DIR": str(root / "data"),
    }
    env.pop("NOTIFY_SOCKET", None)
    return env


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def write_config(root, port, *, timeout=1.0, extra=""):
    config = root / "config"
    config.mkdir(exist_ok=True)
    plugins = (ROOT / "examples" / "plugins").as_posix()
    file = config / "confluxius.yaml"
    file.write_text(
        f"plugins: {{search_paths: ['{plugins}']}}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        f" response_timeout_seconds: {timeout}}}\n"
        "integrations:\n"
        "  - {id: inv, plugin: example_device, settings: {serial: sn1},"
        f" profile: ex_1000, variant: modbus, connection: {{resource: sim, address: 1}}{extra}}}\n"
        "  - {id: spare, plugin: example_device, enabled: false, settings: {serial: sn2},"
        " profile: ex_1000, variant: modbus, connection: {resource: sim, address: 2}}\n",
        encoding="utf-8",
    )
    return file


@pytest.fixture
def simulator(tmp_path):
    """A Modbus TCP simulator child process holding the values of the example profile."""
    values = tmp_path / "values.yaml"
    values.write_text(VALUES, encoding="utf-8")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "confluxius.simulator",
            "tcp",
            "--port",
            "0",
            "--values",
            str(values),
        ],
        stdout=subprocess.PIPE,
        text=True,
        env=child_env(tmp_path),
    )
    lines = queue.Queue()
    threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    try:
        yield json.loads(lines.get(timeout=20))["port"]
    finally:
        process.kill()
        process.communicate(timeout=10)


def run_cli(root, *args, timeout=60):
    return subprocess.run(
        [sys.executable, "-m", "confluxius", *args],
        check=False,
        capture_output=True,
        text=True,
        env=child_env(root),
        timeout=timeout,
    )


def assert_nothing_stored(root):
    data = root / "data"
    assert not data.exists() or list(data.iterdir()) == []
    for name in ("confluxius.db", "metrics.json", "watchdog.json"):
        assert not (data / name).exists()


def test_probe_reads_once_and_prints_diagnostics(tmp_path, simulator):
    config = write_config(tmp_path, simulator)
    result = run_cli(tmp_path, "--config", str(config), "--probe", "inv")
    assert result.returncode == 0, result.stderr
    body = json.loads(result.stdout)  # stdout is only the JSON
    assert body["instance"] == "inv"
    (item,) = body["items"]
    assert item["group"] == "main" and item["error"] is None
    point = item["points"]["ac_power"]
    assert point["value"] == "5000"
    assert point["quality"] == "valid"
    assert item["stats"]["runs"] == 1 and item["stats"]["errors"] == 0
    assert "plugin instance inv" in result.stderr  # logs go to stderr


def test_probe_stores_nothing(tmp_path, simulator):
    config = write_config(tmp_path, simulator)
    assert run_cli(tmp_path, "--config", str(config), "--probe", "inv").returncode == 0
    assert_nothing_stored(tmp_path)


def test_probe_unreachable_device_exits_2(tmp_path):
    config = write_config(tmp_path, free_port())
    result = run_cli(tmp_path, "--config", str(config), "--probe", "inv")
    assert result.returncode == 2, result.stderr
    assert json.loads(result.stdout)["items"][0]["error"] == "resource_unavailable"
    assert_nothing_stored(tmp_path)


def test_probe_silent_device_ends_by_the_response_timeout(tmp_path):
    async def scenario():
        async def silent(reader, writer):
            await reader.read()  # takes requests, never answers; ends at EOF
            writer.close()

        server = await asyncio.start_server(silent, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        config = write_config(tmp_path, port, timeout=0.5)
        platform = GenericPlatform(config.parent, tmp_path / "data")
        try:
            return await asyncio.wait_for(probe_instance(platform, config, "inv"), 60)
        finally:
            server.close()
            await server.wait_closed()

    code, body = asyncio.run(scenario())
    assert code == 2
    assert body["items"][0]["error"] == "response_timeout"


def test_probe_unknown_instance_exits_1(tmp_path, simulator):
    config = write_config(tmp_path, simulator)
    result = run_cli(tmp_path, "--config", str(config), "--probe", "nope")
    assert result.returncode == 1
    assert json.loads(result.stdout) == {"instance": "nope", "items": []}


def test_probe_disabled_instance_exits_1(tmp_path, simulator):
    config = write_config(tmp_path, simulator)
    assert run_cli(tmp_path, "--config", str(config), "--probe", "spare").returncode == 1


def test_probe_configuration_error_exits_1(tmp_path):
    config = write_config(tmp_path, free_port())
    config.write_text(config.read_text(encoding="utf-8") + "scheduler: {bogus: 1}\n", "utf-8")
    result = run_cli(tmp_path, "--config", str(config), "--probe", "inv")
    assert result.returncode == 1
    assert json.loads(result.stdout)["items"] == []


def test_probe_profile_finding_exits_1(tmp_path):
    config = write_config(tmp_path, free_port())
    text = config.read_text(encoding="utf-8").replace("variant: modbus", "variant: nope", 1)
    config.write_text(text, encoding="utf-8")
    result = run_cli(tmp_path, "--config", str(config), "--probe", "inv")
    assert result.returncode == 1, result.stderr
    assert_nothing_stored(tmp_path)


def test_probe_releases_the_resource_when_the_read_raises(tmp_path, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(probe_module, "run_once", boom)

    async def scenario():
        closed = asyncio.Event()
        connected = asyncio.Event()

        async def handler(reader, writer):
            connected.set()
            await reader.read()  # returns at EOF: the probe closed its side
            closed.set()
            writer.close()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        config = write_config(tmp_path, port)
        platform = GenericPlatform(config.parent, tmp_path / "data")
        try:
            with pytest.raises(RuntimeError):
                await probe_instance(platform, config, "inv")
            await asyncio.wait_for(connected.wait(), 5)  # the resource was open
            await asyncio.wait_for(closed.wait(), 5)  # and is closed again
            await asyncio.sleep(0)
            names = [task.get_name() for task in asyncio.all_tasks()]
            assert not [n for n in names if n.startswith(("probe", "plugin"))]  # nothing runs on
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
