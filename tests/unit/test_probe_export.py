"""The probe of an exporter: it reads nothing, so reaching `running` is the result."""

import asyncio

from plugin_factory import make_plugin

from confluxius.core.clock import FakeClock
from confluxius.platform import GenericPlatform
from confluxius.probe import probe_instance

BROKEN = """
from confluxius.plugin_api import ExportIntegration


class Plugin(ExportIntegration):
    async def setup(self, context):
        raise ConnectionError("no broker")
"""


def probe(tmp_path, plugin_id, source=None):
    plugins = tmp_path / "plugins"
    directory = make_plugin(plugins, plugin_id, "export")
    if source is not None:
        (directory / "plugin.py").write_text(source, encoding="utf-8")
    config = tmp_path / "confluxius.yaml"
    config.write_text(
        f"plugins: {{search_paths: ['{plugins.as_posix()}']}}\n"
        f"integrations:\n  - {{id: out, plugin: {plugin_id}}}\n",
        encoding="utf-8",
    )
    clock = FakeClock()
    platform = GenericPlatform(tmp_path, tmp_path / "data")

    async def scenario():
        task = asyncio.create_task(
            probe_instance(platform, config, "out", clock=clock, probe_seconds=5.0)
        )
        for _ in range(100):
            if task.done():
                break
            await clock.advance(0.5)
        return await asyncio.wait_for(task, 60)

    return asyncio.run(scenario())


def test_a_running_exporter_is_a_successful_probe(tmp_path):
    code, body = probe(tmp_path, "exp_ok")

    assert code == 0
    assert body["export"] is True
    assert body["items"] == []


def test_an_exporter_that_does_not_start_still_fails(tmp_path):
    code, body = probe(tmp_path, "exp_broken", BROKEN)  # own id: modules are cached by id

    assert code == 2
    assert "export" not in body


def test_probe_counts_postprocess_failures_like_the_scheduler():
    from datetime import UTC, datetime

    from confluxius.core.processing import Outcome
    from confluxius.core.scheduler import LastRun
    from confluxius.plugin_api.vocabulary import Quality
    from confluxius.probe import _stats

    failed = Outcome(value=None, quality=Quality.UNAVAILABLE, reason="postprocess_failed", steps=())
    run = LastRun(
        group="main",
        started_at=datetime(2026, 11, 22, tzinfo=UTC),
        duration_seconds=0.1,
        error=None,
        points={"a": (None, failed)},
    )
    assert _stats(run).postprocess_errors == 1
