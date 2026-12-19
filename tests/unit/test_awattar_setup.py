"""aWATTar in the wizard: country, form, test and creation (9b-2, task 3)."""

import asyncio
import json
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from test_awattar import document
from test_setup_service import Prober, loaded, run, service_of  # noqa: F401

import confluxius.integrations.awattar as package
from confluxius.core.clock import FakeClock
from confluxius.i18n import Translator
from confluxius.integration_service import IntegrationService
from confluxius.integrations.awattar.plugin import Awattar
from confluxius.platform import GenericPlatform
from confluxius.plugin_api import PluginKind, check_setup
from confluxius.probe import probe_instance


def draft(preset="de", **settings):
    return {"plugin": "awattar", "preset": preset, "settings": settings}


def test_the_declaration_passes_the_testkit_and_has_two_presets():
    assert check_setup(Awattar.wizard, Awattar.form, PluginKind.SERVICE) == []
    presets = {p.key: (p.host, p.port, p.tls) for p in Awattar.wizard.attachment.presets}
    assert presets == {
        "de": ("api.awattar.de", 443, True),
        "at": ("api.awattar.at", 443, True),
    }
    assert Awattar.wizard.steps == ("connection", "form:main", "test", "name")
    assert set(Awattar.form.steps[0].fields) <= set(Awattar.settings_schema.fields)


def test_the_texts_of_the_wizard_exist_in_both_languages():
    for lang in ("de", "en"):
        texts = json.loads(
            (Path(package.__file__).parent / "locales" / f"{lang}.json").read_text("utf-8")
        )
        for key in (
            "preset.de",
            "preset.at",
            "form.main.title",
            "settings.surcharge_ct.label",
            "settings.surcharge_ct.help",
            "settings.vat_percent.label",
            "settings.vat_percent.help",
            "settings.interval_hours.label",
            "settings.interval_hours.help",
            "settings.horizon_hours.label",
            "settings.horizon_hours.help",
            "awattar.point.price_now",
            "awattar.point.price_next",
            "awattar.point.price_min",
            "awattar.point.price_max",
        ):
            assert texts.get(key), (lang, key)


def test_awattar_is_offered_as_a_service_with_two_countries(loaded, tmp_path):  # noqa: F811
    items = {i["id"]: i for i in service_of(loaded, tmp_path, Prober()).plugins("de")}
    plugin = items["awattar"]

    assert plugin["kind"] == "service"
    assert plugin["setup"]["steps"] == ["connection", "form:main", "test", "name"]
    presets = {p["key"]: p for p in plugin["setup"]["attachment"]["presets"]}
    assert presets["de"]["label"] == "Deutschland (api.awattar.de)"
    assert presets["at"]["label"] == "Österreich (api.awattar.at)"
    fields = {f["name"]: f for f in plugin["form"][0]["fields"]}
    assert [f["name"] for f in plugin["form"][0]["fields"]] == [
        "surcharge_ct",
        "vat_percent",
        "interval_hours",
        "horizon_hours",
    ]
    assert fields["surcharge_ct"]["label"] == "Aufschlag netto (ct/kWh)"
    assert fields["vat_percent"]["label"] == "Mehrwertsteuer (%)"
    assert "Mehrwertsteuer" in fields["surcharge_ct"]["help"]
    assert plugin["form"][0]["title"] == "Strompreise"


@pytest.mark.parametrize(("preset", "host"), [("de", "api.awattar.de"), ("at", "api.awattar.at")])
def test_the_test_runs_against_the_host_of_the_country(loaded, tmp_path, preset, host):  # noqa: F811
    prober = Prober(code=0, body={"items": [], "device": {"fetched": True}})
    answer = run(service_of(loaded, tmp_path, prober).test(draft(preset, surcharge_ct=-1.5)))

    assert (answer["ok"], answer["problem"]) == (True, None)
    config = prober.seen[0]["config"]
    resource = config["resources"][0]
    assert (resource["host"], resource["port"], resource["tls"]) == (host, 443, True)
    assert config["integrations"][0]["settings"]["surcharge_ct"] == -1.5


@pytest.mark.parametrize("last_error", ["no_prices", "invalid_response", "status_503"])
def test_a_refusal_of_the_service_is_service_unavailable(loaded, tmp_path, last_error):  # noqa: F811
    body = {"items": [], "device": {"fetched": False, "last_error": last_error}}
    answer = run(service_of(loaded, tmp_path, Prober(code=2, body=body)).test(draft()))

    assert answer["ok"] is False and answer["problem"] == "service_unavailable"


def test_a_rate_limit_has_its_own_problem(loaded, tmp_path):  # noqa: F811
    body = {"items": [], "device": {"fetched": False, "last_error": "rate_limited"}}
    answer = run(service_of(loaded, tmp_path, Prober(code=2, body=body)).test(draft()))

    assert answer["ok"] is False and answer["problem"] == "rate_limited"


def test_a_surcharge_outside_the_limits_is_refused_when_it_is_changed(tmp_path):
    from test_integration_service import FakeHooks, scenario

    async def body(versions):
        service = IntegrationService(
            versions,
            hooks=FakeHooks(),
            settings=lambda: {"language": "en"},
            translator=Translator(),
            settings_schema=lambda plugin: Awattar.settings_schema if plugin == "awattar" else None,
        )
        resource = {
            "id": "strom",
            "kind": "http",
            "host": "api.awattar.de",
            "port": 443,
            "tls": True,
            "adapter": "http",
        }
        entry = {"id": "strom", "plugin": "awattar", "connection": {"resource": "strom"}}
        added = await service.add(None, entry, resource)
        assert added.ok, added.code
        for value in (100.5, -101, "x"):
            result = await service.update(
                added.revision, "strom", {"settings": {"surcharge_ct": value}}
            )
            assert not result.ok, value
        negative = await service.update(added.revision, "strom", {"settings": {"surcharge_ct": -3}})
        assert negative.ok, negative.code  # a negative surcharge is fine
        for value in (-1, 100.5, "x"):
            result = await service.update(
                negative.revision, "strom", {"settings": {"vat_percent": value}}
            )
            assert not result.ok, value
        taxed = await service.update(negative.revision, "strom", {"settings": {"vat_percent": 19}})
        assert taxed.ok, taxed.code

    scenario(tmp_path, body)


# --- creating it ----------------------------------------------------------------------------


def test_adding_it_with_a_country_creates_resource_and_instance(tmp_path):
    from test_integration_service import FakeHooks, content_of, scenario

    async def body(versions):
        service = IntegrationService(
            versions,
            hooks=FakeHooks(),
            settings=lambda: {"language": "en"},
            translator=Translator(),
        )
        resource = {
            "id": "strom",
            "kind": "http",
            "host": "api.awattar.at",
            "port": 443,
            "tls": True,
            "adapter": "http",
        }
        integration = {
            "id": "strom",
            "plugin": "awattar",
            "connection": {"resource": "strom"},
            "settings": {"surcharge_ct": -2.5},
        }
        result = await service.add(None, integration, resource)
        assert result.ok, result.code
        stored = await content_of(versions, result.revision)
        assert stored["resources"][0]["host"] == "api.awattar.at"
        assert stored["integrations"][0]["settings"] == {"surcharge_ct": -2.5}

    scenario(tmp_path, body)


# --- the real plugin against a fake HTTP answer ---------------------------------------------


def probe_over_http(tmp_path, status, headers=()):
    """Throwaway platform (its series store is thrown away too), the real plugin, a local
    server that answers."""
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            payload = json.dumps(document() if status == 200 else {}).encode()
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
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
                        "id": "strom",
                        "kind": "http",
                        "host": "127.0.0.1",
                        "port": server.server_address[1],
                        "adapter": "http",
                    }
                ],
                "integrations": [
                    {
                        "id": "strom",
                        "plugin": "awattar",
                        "settings": {"surcharge_ct": 1},
                        "connection": {"resource": "strom"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    clock = FakeClock(datetime(2026, 11, 24, 13, 20, tzinfo=UTC))
    platform = GenericPlatform(tmp_path, tmp_path / "data")

    async def scenario():
        task = asyncio.create_task(
            probe_instance(platform, config, "strom", clock=clock, probe_seconds=10.0)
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
    assert hits and hits[0].startswith("/v1/marketdata?start=")
    return code, body


def test_a_good_answer_makes_the_probe_succeed(tmp_path):
    code, body = probe_over_http(tmp_path, 200)

    assert code == 0
    assert body["device"]["fetched"] is True


def test_a_rate_limit_answer_is_told_by_the_probe(tmp_path):
    code, body = probe_over_http(tmp_path, 429, [("Retry-After", "60")])

    assert code == 2 and body["device"]["last_error"] == "rate_limited"


def test_the_probe_hands_over_the_values_the_service_published(tmp_path):
    """A service publishes its values after its first fetch: the probe gives them back, with
    their descriptions, so the wizard can show them as it does for a device."""
    code, body = probe_over_http(tmp_path, 200)

    assert code == 0
    assert not list((tmp_path / "data").glob("series*"))  # the series went to a throwaway store
    published = body["published"]
    assert set(published) >= {"price_now", "price_min", "price_max"}
    assert published["price_now"]["quality"] == "valid"
    assert published["price_now"]["value"] is not None
    described = {d["point"]: d for d in body["described"]}
    assert described["price_now"]["name"] == "awattar.point.price_now"


def test_the_test_shows_the_published_values_with_names_and_units(loaded, tmp_path):  # noqa: F811
    body = {
        "items": [],
        "device": {"fetched": True},
        "published": {"price_now": {"value": "27.5", "quality": "valid"}},
        "registered": {"model": "Marketdata v1", "firmware": ""},
        "described": [
            {
                "point": "price_now",
                "name": "awattar.point.price_now",
                "name_params": {},
                "entity_type": "sensor",
                "measurement_class": "price",
                "unit": "ct/kWh",
                "role": "none",
            }
        ],
    }
    service = service_of(loaded, tmp_path, Prober(code=0, body=body))
    answer = run(service.test(draft(), "de"))

    assert answer["ok"] is True
    (row,) = answer["entities"]
    assert (row["point"], row["value"], row["unit"]) == ("price_now", "27.5", "ct/kWh")
    assert row["name_text"] != "price_now"
    assert answer["identity"] is None  # the "model" of a service names its interface: not shown
