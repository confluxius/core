"""The probe of a data service: a failure it knows is told by `describe()` or by the problem of
the instance, not lost as a silent timeout (10e-2a)."""

import asyncio
import json

from plugin_factory import make_plugin

from confluxius.core.clock import FakeClock
from confluxius.platform import GenericPlatform
from confluxius.probe import probe_instance

NEEDS_PLACE = """
from confluxius.plugin_api import PluginError, ServiceIntegration


class Plugin(ServiceIntegration):
    async def setup(self, context):
        raise PluginError("location_required")
"""

REFUSED = """
import asyncio
import json

from confluxius.plugin_api import Field, ServiceIntegration


class Plugin(ServiceIntegration):
    settings_schema = Field(kind="object", fields={})

    async def setup(self, context):
        self.context = context
        self.error = None

    async def run(self):
        await self.context.sleep(2)
        self.error = "unauthorized"  # found after the probe has looked the first time
        await asyncio.Event().wait()

    def describe(self):
        return {"last_error": getattr(self, "error", None)}
"""


def probe(tmp_path, plugin_id, source):
    plugins = tmp_path / "plugins"
    directory = make_plugin(plugins, plugin_id, "service")
    (directory / "plugin.py").write_text(source, encoding="utf-8")
    config = tmp_path / "confluxius.yaml"
    config.write_text(
        f"plugins: {{search_paths: ['{plugins.as_posix()}']}}\n"
        f"integrations:\n  - {{id: svc, plugin: {plugin_id}}}\n",
        encoding="utf-8",
    )
    clock = FakeClock()
    platform = GenericPlatform(tmp_path, tmp_path / "data")

    async def scenario():
        task = asyncio.create_task(
            probe_instance(platform, config, "svc", clock=clock, probe_seconds=5.0)
        )
        for _ in range(100):
            if task.done():
                break
            await clock.advance(0.5)
        return await asyncio.wait_for(task, 60)

    return asyncio.run(scenario())


def test_a_configuration_problem_of_the_instance_is_named_in_the_answer(tmp_path):
    code, body = probe(tmp_path, "svc_place", NEEDS_PLACE)

    assert code == 2
    assert body["device"] == {"last_error": "location_required"}


def test_the_error_the_service_found_while_waiting_is_in_the_answer(tmp_path):
    code, body = probe(tmp_path, "svc_refused", REFUSED)

    assert code == 2 and body["items"] == []
    assert body["device"]["last_error"] == "unauthorized"


def probe_owm(tmp_path, location):
    """The real OpenWeatherMap plugin against a closed local port: nothing leaves the machine."""
    config = tmp_path / "confluxius.yaml"
    config.write_text(
        json.dumps(
            {
                **({"location": location} if location else {}),
                "resources": [
                    {"id": "owm", "kind": "http", "host": "127.0.0.1", "port": 9, "adapter": "http"}
                ],
                "integrations": [
                    {
                        "id": "wetter",
                        "plugin": "openweathermap",
                        "settings": {"appid": "k3y-geheim", "location_id": ""},
                        "connection": {"resource": "owm"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    clock = FakeClock()
    platform = GenericPlatform(tmp_path, tmp_path / "data")

    async def scenario():
        task = asyncio.create_task(
            probe_instance(platform, config, "wetter", clock=clock, probe_seconds=5.0)
        )
        for _ in range(100):
            if task.done():
                break
            await clock.advance(0.5)
        return await asyncio.wait_for(task, 60)

    return asyncio.run(scenario())


def test_openweathermap_without_any_place_is_refused_with_its_code(tmp_path):
    code, body = probe_owm(tmp_path, None)

    assert code == 2
    assert body["device"] == {"last_error": "location_required"}
    assert "k3y-geheim" not in json.dumps(body)


def test_the_site_location_of_the_installation_is_enough(tmp_path):
    site = {"latitude": 51.2, "longitude": 6.8, "timezone": "Europe/Berlin"}
    _code, body = probe_owm(tmp_path, site)

    assert body["device"].get("last_error") != "location_required"  # it started and tried
    assert "k3y-geheim" not in json.dumps(body)


# --- the real plugin against a fake HTTP answer ---------------------------------------------------


def _forecast_document():
    from datetime import UTC, datetime

    first = int(datetime(2026, 11, 23, 12, 0, tzinfo=UTC).timestamp())
    return {
        "city": {"name": "Testort"},
        "list": [
            {
                "dt": first + i * 10800,
                "main": {"temp": 3.0, "humidity": 60},
                "clouds": {"all": 10},
                "wind": {"speed": 2.0},
                "pop": 0.2,
            }
            for i in range(40)
        ],
    }


def probe_owm_over_http(tmp_path, status):
    """Throwaway platform (its series store is thrown away too), the real plugin, a local
    server that answers."""
    import threading
    from datetime import UTC, datetime
    from http.server import BaseHTTPRequestHandler, HTTPServer

    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            document = _forecast_document() if status == 200 else {"cod": status}
            payload = json.dumps(document).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    config = tmp_path / "confluxius.yaml"
    config.write_text(
        json.dumps(
            {
                "resources": [
                    {
                        "id": "owm",
                        "kind": "http",
                        "host": "127.0.0.1",
                        "port": server.server_address[1],
                        "adapter": "http",
                    }
                ],
                "integrations": [
                    {
                        "id": "wetter",
                        "plugin": "openweathermap",
                        "settings": {"appid": "k3y-geheim", "location_id": "2950159"},
                        "connection": {"resource": "owm"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    clock = FakeClock(datetime(2026, 11, 23, 13, 20, tzinfo=UTC))
    platform = GenericPlatform(tmp_path, tmp_path / "data")

    async def scenario():
        task = asyncio.create_task(
            probe_instance(platform, config, "wetter", clock=clock, probe_seconds=10.0)
        )
        for _ in range(400):
            if task.done():
                break
            await asyncio.sleep(0.02)  # the real socket needs real time
            await clock.advance(0.25)
        return await asyncio.wait_for(task, 60)

    try:
        code, body = asyncio.run(scenario())
    finally:
        server.shutdown()
        server.server_close()
    assert hits and "k3y-geheim" in hits[0]  # one real request with the key
    assert "k3y-geheim" not in json.dumps(body)
    return code, body


def test_a_good_key_makes_the_probe_succeed(tmp_path):
    code, body = probe_owm_over_http(tmp_path, 200)

    assert code == 0
    assert body["device"]["fetched"] is True and body["device"]["place"] == "Testort"


def test_a_wrong_key_is_unauthorized(tmp_path):
    code, body = probe_owm_over_http(tmp_path, 401)

    assert code == 2 and body["device"]["last_error"] == "unauthorized"


def test_an_unknown_place_is_location_not_found(tmp_path):
    code, body = probe_owm_over_http(tmp_path, 404)

    assert code == 2 and body["device"]["last_error"] == "location_not_found"
