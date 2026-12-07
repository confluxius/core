"""Series end to end (phase 9a): a service plugin publishes, the status API reads, the file stays."""

import shutil
import sys

from net import free_port, wait_until
from plugin_factory import make_plugin
from test_app import RecordingPlatform, run_app
from test_app_auth import seed_operator
from test_app_commands_api import Client

from confluxius.status import AppStatus

PLUGIN = """
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from confluxius.plugin_api import ServiceIntegration, SeriesPoint

VALUES = {values}


class Plugin(ServiceIntegration):
    async def setup(self, context):
        self.context = context

    async def run(self):
        start = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
        shift = 1 if self.context.instance_id.endswith("2") else 0
        for values in VALUES:
            points = [
                SeriesPoint(start + timedelta(hours=i), Decimal(v) + shift)
                for i, v in enumerate(values)
            ]
            await self.context.publish_series(
                "price", points, resolution=timedelta(hours=1), unit="ct/kWh"
            )
        await super().run()
"""


def forget_plugin_modules():
    for name in [n for n in sys.modules if n.endswith("price_service.plugin")]:
        del sys.modules[name]


def write_plugin(tmp_path, values):
    root = tmp_path / "plugins"
    directory = make_plugin(root, "price_service", "service")
    shutil.rmtree(directory / "__pycache__", ignore_errors=True)  # same size, same second: stale
    (directory / "plugin.py").write_text(PLUGIN.format(values=repr(values)), encoding="utf-8")
    return root


def configure(platform, root, instances, port):
    entries = "".join(f"  - {{id: {name}, plugin: price_service}}\n" for name in instances)
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{root.as_posix()}']}}\n"
        f"web: {{port: {port}}}\n"
        f"integrations:\n{entries}",
        encoding="utf-8",
    )


def test_a_service_publishes_two_versions_and_the_api_shows_both(tmp_path):
    forget_plugin_modules()
    platform = RecordingPlatform(tmp_path)
    seed_operator(platform)
    root = write_plugin(tmp_path, [["10", "11", "12"], ["10", "15", "12"]])
    port = free_port()
    configure(platform, root, ["awattar"], port)

    async def scenario(client, token):
        listed = (await client.call("GET", "/series", token)).json()
        latest = (await client.call("GET", "/series/awattar/price", token)).json()
        old = (await client.call("GET", "/series/awattar/price?version=1", token)).json()
        versions = (await client.call("GET", "/series/awattar/price/versions", token)).json()
        anonymous = await client.call("GET", "/series")
        return listed, latest, old, versions, anonymous.status_code

    out = {}

    async def during(app):
        await wait_until(
            lambda: app.series is not None and app.series.counters()["versions_written"] >= 2
        )
        await wait_until(lambda: app.web is not None and app.web.started)
        client = Client(port)
        try:
            token = await client.login()
            out["result"] = await scenario(client, token)
        finally:
            await client.close()
        out["health"] = AppStatus(app).health().series

    try:
        _app, code, _events, _logs = run_app(platform, during, start_web=True)
    finally:
        forget_plugin_modules()

    listed, latest, old, versions, anonymous = out["result"]
    assert code == 0 and anonymous == 401
    (item,) = listed["items"]
    assert (item["key"], item["version"], item["versions"], item["unit"]) == (
        "awattar/price",
        2,
        2,
        "ct/kWh",
    )
    assert item["point_count"] == 3 and item["resolution_seconds"] == 3600
    assert [p["value"] for p in latest["points"]] == ["10", "15", "12"]
    assert [p["value"] for p in old["points"]] == ["10", "11", "12"]
    assert [v["version"] for v in versions["items"]] == [2, 1]
    assert out["health"]["versions_written"] == 2 and out["health"]["unchanged"] == 0


def test_series_survive_a_restart_and_a_changed_publication_adds_version_two(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seed_operator(platform)
    first_values = [["10", "11", "12"]]
    seen = []

    def one_run(values, expected_versions):
        forget_plugin_modules()
        root = write_plugin(tmp_path, values)
        port = free_port()
        configure(platform, root, ["awattar"], port)
        out = {}

        async def during(app):
            await wait_until(
                lambda: (
                    app.series is not None
                    and sum(app.series.counters()[k] for k in ("versions_written", "unchanged"))
                    >= len(values)
                )
            )
            await wait_until(lambda: app.web is not None and app.web.started)
            client = Client(port)
            try:
                token = await client.login()
                out["latest"] = (await client.call("GET", "/series/awattar/price", token)).json()
                out["old"] = (
                    await client.call("GET", "/series/awattar/price?version=1", token)
                ).json()
            finally:
                await client.close()
            out["health"] = AppStatus(app).health().series

        try:
            _app, code, _events, _logs = run_app(platform, during, start_web=True)
        finally:
            forget_plugin_modules()
        assert code == 0
        seen.append(out)
        assert out["latest"]["version"] == expected_versions

    one_run(first_values, 1)  # the first start writes version 1
    one_run(first_values, 1)  # the same publication after a restart writes nothing
    one_run([["10", "15", "12"]], 2)  # a changed one is version 2

    assert (seen[0]["health"]["versions_written"], seen[0]["health"]["unchanged"]) == (1, 0)
    assert (seen[1]["health"]["versions_written"], seen[1]["health"]["unchanged"]) == (0, 1)
    assert (seen[2]["health"]["versions_written"], seen[2]["health"]["unchanged"]) == (1, 0)
    assert [p["value"] for p in seen[2]["old"]["points"]] == ["10", "11", "12"]  # still readable


def test_two_baugleiche_instances_keep_separate_series(tmp_path):
    forget_plugin_modules()
    platform = RecordingPlatform(tmp_path)
    seed_operator(platform)
    root = write_plugin(tmp_path, [["10", "11"]])
    port = free_port()
    configure(platform, root, ["sgi_1", "sgi_2"], port)
    out = {}

    async def during(app):
        await wait_until(
            lambda: app.series is not None and app.series.counters()["versions_written"] >= 2
        )
        await wait_until(lambda: app.web is not None and app.web.started)
        client = Client(port)
        try:
            token = await client.login()
            out["listed"] = (await client.call("GET", "/series", token)).json()
            out["one"] = (await client.call("GET", "/series/sgi_1/price", token)).json()
            out["two"] = (await client.call("GET", "/series/sgi_2/price", token)).json()
        finally:
            await client.close()

    try:
        _app, code, _events, _logs = run_app(platform, during, start_web=True)
    finally:
        forget_plugin_modules()

    assert code == 0
    assert [(i["key"], i["version"]) for i in out["listed"]["items"]] == [
        ("sgi_1/price", 1),
        ("sgi_2/price", 1),
    ]
    assert [p["value"] for p in out["one"]["points"]] == ["10", "11"]
    assert [p["value"] for p in out["two"]["points"]] == ["11", "12"]
