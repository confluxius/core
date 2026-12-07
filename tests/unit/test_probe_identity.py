"""The probe reports what the host read of the identification, and its suggestions."""

import asyncio
import shutil
import textwrap
from pathlib import Path

import confluxius.plugins.host as host_module
import confluxius.probe as probe_module
from confluxius.core.clock import FakeClock
from confluxius.core.processing import Outcome
from confluxius.core.scheduler import LastRun
from confluxius.platform import GenericPlatform
from confluxius.plugin_api.vocabulary import Quality
from confluxius.probe import probe_instance

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "plugins"

PLUGIN = textwrap.dedent(
    """
    from confluxius.plugin_api import DeviceIntegration, Field, discovery_from_profile

    class ExampleDevice(DeviceIntegration):
        settings_schema = Field(kind="object", fields={})

        async def setup(self, context):
            self.context = context

        async def discover(self):
            return discovery_from_profile(
                self.context.profile, self.context.variant, device_key="SN1"
            )
    """
)

PROFILE = textwrap.dedent(
    r"""
    manufacturer: Example
    model: EX-1000
    verification: field_tested
    identify:
      model: {point: model_text, pattern: "EX-1000.*"}
      firmware: {point: firmware_text, pattern: "(\\d+)\\.(\\d+)"}
      serial: {point: serial_text}
    points:
      model_text: {helper: true, stages: {decode: {type: string}}}
      firmware_text: {helper: true, stages: {decode: {type: string}}}
      serial_text: {helper: true, stages: {decode: {type: string}}}
      ac_power:
        entity: {name: entity.ac_power, entity_type: sensor, measurement_class: power, unit: W,
                 role: pv_production}
        stages: {decode: {type: s16}}
    variants:
      modbus:
        transport: modbus
        addressing: register
        points:
          model_text: {address: 100, length: 8}
          firmware_text: {address: 110, length: 4}
          serial_text: {address: 120, length: 8}
          ac_power: {address: 200}
    """
)


def write_setup(tmp_path):
    plugins = tmp_path / "plugins"
    shutil.copytree(
        EXAMPLES / "example_device", plugins / "dev", ignore=shutil.ignore_patterns("__pycache__")
    )
    manifest = plugins / "dev" / "manifest.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("example_device", "dev"), encoding="utf-8"
    )
    (plugins / "dev" / "plugin.py").write_text(PLUGIN, encoding="utf-8")
    (plugins / "dev" / "profiles" / "ex_1000.yaml").write_text(PROFILE, encoding="utf-8")
    config = tmp_path / "confluxius.yaml"
    config.write_text(
        f"plugins: {{search_paths: ['{plugins.as_posix()}']}}\n"
        "resources:\n"
        "  - {id: sim, kind: tcp, host: 127.0.0.1, port: 9, adapter: modbus_tcp}\n"
        "integrations:\n"
        "  - {id: inv, plugin: dev, profile: ex_1000, variant: modbus,"
        " connection: {resource: sim, address: 1}}\n",
        encoding="utf-8",
    )
    return config


def test_probe_reports_identity_and_suggestion(tmp_path, monkeypatch):
    config = write_setup(tmp_path)
    ran = []

    async def fake_run_once(job, *, priority, clock):
        ran.append(job.group.name)
        values = {}
        if job.group.name == "identify":
            values = {
                "model_text": "EX-9999",  # not what the profile expects
                "firmware_text": "V1.5",
                "serial_text": "S-77",
            }
        return LastRun(
            group=job.group.name,
            started_at=clock.utc_now(),
            duration_seconds=0.0,
            error=None,
            points={k: (None, Outcome(v, Quality.VALID, None, ())) for k, v in values.items()},
        )

    monkeypatch.setattr(host_module, "run_once", fake_run_once)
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
    assert code == 0  # a mismatch is a hint, not a failure
    assert body["identity"] == {
        "model": "EX-9999",
        "firmware": "V1.5",
        "serial": "S-77",
        "checks": ["model_mismatch"],
        "suggestions": [],
        "firmware_unchecked": [],
    }
    assert ran.count("identify") == 1
    assert [item["group"] for item in body["items"]] == ["main"]
