"""The probe of a plugin that learns its devices waits for the jobs it hands over (API 0.8)."""

import asyncio
import shutil
import textwrap
from pathlib import Path

import confluxius.probe as probe_module
from confluxius.core.clock import FakeClock
from confluxius.core.scheduler import LastRun
from confluxius.platform import GenericPlatform
from confluxius.probe import probe_instance

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "plugins"

PLUGIN = textwrap.dedent(
    """
    import asyncio
    from dataclasses import replace
    from confluxius.plugin_api import (
        DeviceIntegration, Field, ReadGroup, discovery_from_profile,
    )

    class Learner(DeviceIntegration):
        learns_devices = True
        settings_schema = Field(kind="object", fields={})

        async def setup(self, context):
            self.context = context

        async def discover(self):
            raise AssertionError

        async def run(self):
            await self.context.sleep(0.5)
            profile = self.context.profiles[0]
            variant = next(iter(profile.variants))
            found = discovery_from_profile(
                profile, profile.variants[variant], device_key="SN1"
            )
            found = replace(
                found, read_groups=(ReadGroup(name="main", points=("ac_power",)),)
            )
            self.context.use_profile(found, profile, variant)
            await asyncio.Event().wait()
    """
)


def write_setup(tmp_path):
    plugins = tmp_path / "plugins"
    shutil.copytree(
        EXAMPLES / "example_device",
        plugins / "learner",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    manifest = plugins / "learner" / "manifest.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("example_device", "learner"), encoding="utf-8"
    )
    (plugins / "learner" / "plugin.py").write_text(
        PLUGIN.replace(
            "class Learner(DeviceIntegration)", "class ExampleDevice(DeviceIntegration)"
        ),
        encoding="utf-8",
    )
    config = tmp_path / "confluxius.yaml"
    config.write_text(
        f"plugins: {{search_paths: ['{plugins.as_posix()}']}}\n"
        "resources:\n"
        "  - {id: sim, kind: tcp, host: 127.0.0.1, port: 9, adapter: modbus_tcp}\n"
        "integrations:\n"
        "  - {id: inv, plugin: learner, profile: ex_1000, variant: modbus,"
        " connection: {resource: sim, address: 1}}\n",
        encoding="utf-8",
    )
    return config


def test_probe_waits_for_learned_jobs(tmp_path, monkeypatch):
    config = write_setup(tmp_path)
    ran = []

    async def fake_run_once(job, *, priority, clock):
        ran.append(job.group.name)
        return LastRun(
            group=job.group.name,
            started_at=clock.utc_now(),
            duration_seconds=0.0,
            error=None,
            points={},
        )

    monkeypatch.setattr(probe_module, "run_once", fake_run_once)
    clock = FakeClock()
    platform = GenericPlatform(tmp_path, tmp_path / "data")

    async def scenario():
        task = asyncio.create_task(
            probe_instance(platform, config, "inv", clock=clock, probe_seconds=5.0)
        )
        for _ in range(100):
            if task.done():
                break
            await clock.advance(0.5)
        return await asyncio.wait_for(task, 60)

    code, body = asyncio.run(scenario())
    assert code == 0
    assert ran == ["main"]
    assert len(body["items"]) == 1
