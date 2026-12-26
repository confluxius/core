"""The setup service: plugin forms and the connection test on a throwaway configuration."""

import asyncio
import contextlib
import json
import logging
from pathlib import Path

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.platform import GenericPlatform
from confluxius.plugins.compat import Environment
from confluxius.plugins.discovery import BUILTIN_ROOT, check_plugins, find_plugins, load_plugins
from confluxius.setup_service import SetupService, ToolError, named_values

PORTS = [
    {"device": "/dev/ttyUSB0", "path": "/dev/serial/by-id/ir", "busy": None},
    {"device": "/dev/ttyUSB1", "path": "/dev/serial/by-id/bus", "busy": "resource:bus"},
]
SETTINGS = {
    "language": "de",
    "location": {"latitude": 51.2, "longitude": 6.8, "timezone": "Europe/Berlin"},
    "plugins": {"search_paths": ["plugins"]},
}


def draft(**changes):
    base = {
        "plugin": "meter",
        "resource": {"kind": "serial_stream", "device": "/dev/ttyUSB0", "baudrate": 9600},
        "settings": {},
    }
    return {**base, **changes}


@pytest.fixture(scope="module")
def loaded():
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    candidates = find_plugins([BUILTIN_ROOT])
    check_plugins(candidates, Environment.current())
    load_plugins(candidates, translator, default_catalog(), allow_unverified=False)
    return candidates, translator


class Prober:
    def __init__(self, code=0, body=None, error=None, gate=None):
        self.code = code
        self.body = body if body is not None else {"items": [], "device": {}}
        self.error = error
        self.gate = gate
        self.seen = []

    async def __call__(self, platform, config_file, instance, *, clock, probe_seconds):
        self.seen.append(
            {
                "config": json.loads(Path(config_file).read_text(encoding="utf-8")),
                "config_dir": platform.config_dir,
                "data_dir": platform.data_dir,
                "data_empty": not any(platform.data_dir.iterdir()),
                "instance": instance,
            }
        )
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        return self.code, self.body


def service_of(loaded, tmp_path, prober, *, listening=lambda: False, local_addresses=None, **extra):
    candidates, translator = loaded
    (tmp_path / "config").mkdir(exist_ok=True)

    async def ports():
        return PORTS

    service = SetupService(
        candidates=lambda: candidates,
        ports=ports,
        settings=lambda: SETTINGS,
        clock=FakeClock(),
        platform=GenericPlatform(tmp_path / "config", tmp_path / "data"),
        translator=translator,
        listening=listening,
        prober=prober,
        **extra,
    )
    service._addresses.local_addresses = (
        local_addresses  # what the machine answers to, for the own-port check
    )
    return service


def test_plugins_lists_device_plugins_with_translated_form(loaded, tmp_path):
    items = service_of(loaded, tmp_path, Prober()).plugins("de")
    meter = next(item for item in items if item["id"] == "meter")
    assert meter["name"]
    assert meter["suggested_roles"]["obis_1_0_1_8_0_255"] == "grid_import"
    step = meter["form"][0]
    assert step["title"] and step["title"] != "form.meter.title"
    names = {f["name"]: f for f in step["fields"]}
    assert names["format"]["choices"] == ["auto", "sml", "d0"]
    assert names["format"]["label"] and names["format"]["label"] == "Telegrammformat"
    assert all(item["id"] != "modbus_tcp" for item in items)  # no protocol plugins


def test_test_runs_a_throwaway_probe_and_deletes_its_directory(loaded, tmp_path):
    prober = Prober()
    service = service_of(loaded, tmp_path, prober)
    answer = asyncio.run(service.test(draft(address=1)))
    assert answer["ok"] is True and answer["state"] == "ok"
    seen = prober.seen[0]
    config = seen["config"]
    assert config["resources"][0]["device"] == "/dev/ttyUSB0"
    assert config["resources"][0]["id"] == config["integrations"][0]["connection"]["resource"]
    assert config["integrations"][0]["connection"]["address"] == 1
    assert config["language"] == "de" and config["location"]["timezone"] == "Europe/Berlin"
    assert config["plugins"]["search_paths"] == [str(tmp_path / "config" / "plugins")]
    assert not seen["config_dir"].exists()  # deleted afterwards
    assert not service.testing


def test_test_does_not_touch_the_data_dir_of_the_platform(loaded, tmp_path):
    prober = Prober()
    asyncio.run(service_of(loaded, tmp_path, prober).test(draft()))
    seen = prober.seen[0]
    assert seen["data_empty"] is True
    assert seen["data_dir"] != tmp_path / "data"
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize("device", ["../..", "COM3", "/etc/passwd", "/dev/ttyUSB9"])
def test_device_must_be_a_listed_port(loaded, tmp_path, device):
    prober = Prober()
    body = draft(resource={"kind": "serial_stream", "device": device})
    with pytest.raises(ToolError) as raised:
        asyncio.run(service_of(loaded, tmp_path, prober).test(body))
    assert raised.value.code == "unknown_port" and prober.seen == []


def test_port_of_a_running_resource_is_refused(loaded, tmp_path):
    prober = Prober()
    body = draft(resource={"kind": "serial_stream", "device": "/dev/ttyUSB1"})
    with pytest.raises(ToolError) as raised:
        asyncio.run(service_of(loaded, tmp_path, prober).test(body))
    assert raised.value.code == "port_busy" and prober.seen == []


def test_a_port_without_permission_is_told_before_the_test(loaded, tmp_path, monkeypatch):
    monkeypatch.setattr("confluxius.setup_service.port_denied", lambda device: True)
    prober = Prober()
    with pytest.raises(ToolError) as raised:
        asyncio.run(service_of(loaded, tmp_path, prober).test(draft()))
    assert raised.value.code == "port_denied" and prober.seen == []


@pytest.mark.parametrize(
    "body",
    [
        draft(plugin=3),
        draft(settings=[]),
        draft(resource={"kind": "tcp", "device": "/dev/ttyUSB0"}),
        draft(resource={"kind": "serial_stream", "device": "/dev/ttyUSB0", "host": "x"}),
        draft(extra=1),
        draft(address=True),
    ],
)
def test_malformed_draft_is_invalid(loaded, tmp_path, body):
    with pytest.raises(ToolError) as raised:
        asyncio.run(service_of(loaded, tmp_path, Prober()).test(body))
    assert raised.value.code == "invalid_parameter"


def test_unknown_plugin_is_refused(loaded, tmp_path):
    with pytest.raises(ToolError) as raised:
        asyncio.run(service_of(loaded, tmp_path, Prober()).test(draft(plugin="nope")))
    assert raised.value.code == "unknown_plugin"


def test_second_run_is_setup_busy(loaded, tmp_path):
    async def scenario():
        gate = asyncio.Event()
        service = service_of(loaded, tmp_path, Prober(gate=gate))
        first = asyncio.create_task(service.test(draft()))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert service.testing
        with pytest.raises(ToolError) as raised:
            await service.test(draft())
        assert raised.value.code == "setup_busy"
        gate.set()
        assert (await first)["ok"] is True
        assert (await service.test(draft()))["ok"] is True  # free again

    asyncio.run(scenario())


def test_a_running_listen_blocks_the_test(loaded, tmp_path):
    service = service_of(loaded, tmp_path, Prober(), listening=lambda: True)
    with pytest.raises(ToolError) as raised:
        asyncio.run(service.test(draft()))
    assert raised.value.code == "setup_busy"


def test_test_reports_failure_in_plain_codes(loaded, tmp_path):
    body = {"items": [], "device": {}}
    answer = asyncio.run(service_of(loaded, tmp_path, Prober(code=3, body=body)).test(draft()))
    assert answer["ok"] is False and answer["state"] == "failed" and answer["exit_code"] == 3
    with pytest.raises(ToolError) as raised:
        asyncio.run(service_of(loaded, tmp_path, Prober(error=RuntimeError("x"))).test(draft()))
    assert raised.value.code == "test_failed"


def test_entities_carry_value_and_suggested_role(loaded, tmp_path):
    body = {
        "items": [
            {
                "points": {
                    "obis_1_0_1_8_0_255": {"value": "123.4", "quality": "valid"},
                    "obis_1_0_16_7_0_255": {"value": "5", "quality": "valid"},
                }
            }
        ],
        "device": {},
        "identity": {"model": "m"},
    }
    answer = asyncio.run(service_of(loaded, tmp_path, Prober(body=body)).test(draft()))
    by_point = {e["point"]: e for e in answer["entities"]}
    assert by_point["obis_1_0_1_8_0_255"]["role_suggested"] == "grid_import"
    assert by_point["obis_1_0_16_7_0_255"]["role_suggested"] is None
    assert by_point["obis_1_0_1_8_0_255"]["value"] == "123.4"
    assert answer["identity"] == {"model": "m"}


def test_plugins_list_the_profiles_with_their_variants(loaded, tmp_path):
    items = service_of(loaded, tmp_path, Prober()).plugins("de")
    schueco = next(item for item in items if item["id"] == "schueco_inverter")
    (profile,) = schueco["profiles"]
    assert profile["key"] == "sgi_3502" and profile["manufacturer"] == "Sch\u00fcco"
    variants = {v["name"]: v["defaults"] for v in profile["variants"]}
    assert variants["serial"] == {"baudrate": 9600, "bytesize": 8, "parity": "N", "stopbits": 1}


def test_entities_carry_the_default_role_and_unit_of_the_profile(loaded, tmp_path):
    body = {
        "items": [
            {
                "points": {
                    "ac_power": {"value": "776", "quality": "valid"},
                    "status": {"value": "mpp", "quality": "valid"},
                }
            }
        ],
        "device": {},
    }
    prober = Prober(body=body)
    answer = asyncio.run(
        service_of(loaded, tmp_path, prober).test(
            draft(
                plugin="schueco_inverter",
                resource={"kind": "serial", "device": "/dev/ttyUSB0", "adapter": "schueco"},
                profile="sgi_3502",
                variant="serial",
                address=1,
            )
        )
    )
    by_point = {e["point"]: e for e in answer["entities"]}
    assert by_point["ac_power"]["role_default"] == "pv_production"
    assert by_point["ac_power"]["unit"] == "W"
    assert by_point["status"]["role_default"] is None
    config = prober.seen[0]["config"]
    assert config["integrations"][0]["profile"] == "sgi_3502"
    assert config["integrations"][0]["variant"] == "serial"
    assert config["resources"][0]["adapter"] == "schueco"


def test_entities_of_a_test_carry_their_names_and_value_texts(loaded, tmp_path):
    body = {
        "items": [
            {
                "points": {
                    "ac_power": {"value": "776", "quality": "valid"},
                    "status": {"value": "mpp_search", "quality": "valid"},
                    "unknown_point": {"value": "1", "quality": "valid"},
                }
            }
        ],
        "device": {},
    }
    answer = asyncio.run(
        service_of(loaded, tmp_path, Prober(body=body)).test(
            draft(
                plugin="schueco_inverter",
                resource={"kind": "serial", "device": "/dev/ttyUSB0", "adapter": "schueco"},
                profile="sgi_3502",
                variant="serial",
                address=1,
            ),
            "de",
        )
    )
    by_point = {e["point"]: e for e in answer["entities"]}
    assert by_point["ac_power"]["name_text"] == "AC-Leistung"
    assert by_point["ac_power"]["entity_type"] == "sensor"
    assert by_point["status"]["name_text"] == "Status"
    assert by_point["status"]["value_texts"]["mpp_search"] == "MPP-Suche"
    # a point the profile does not describe keeps its key as its name, without texts
    assert by_point["unknown_point"]["name_text"] == "unknown_point"
    assert by_point["unknown_point"]["value_texts"] == {}
    assert by_point["unknown_point"]["entity_type"] is None


def _with_wizard(loaded, plugin_id, wizard):
    """The candidates, with the plugin class of `plugin_id` replaced by a subclass."""
    import dataclasses

    candidates, translator = loaded
    changed = []
    for candidate in candidates:
        if candidate.manifest is not None and candidate.manifest.id == plugin_id:
            cls = type("Changed", (candidate.plugin_class,), {"wizard": wizard})
            candidate = dataclasses.replace(candidate, plugin_class=cls)
        changed.append(candidate)
    return changed, translator


def test_plugins_name_their_kind_description_and_setup(loaded, tmp_path):
    items = {i["id"]: i for i in service_of(loaded, tmp_path, Prober()).plugins("de")}
    meter = items["meter"]
    assert meter["kind"] == "device" and meter["description"]
    assert meter["setup"] == {
        "attachment": {
            "kinds": ["serial_stream"],
            "adapter": "",
            "defaults": {},
            "shared": False,
            "default_port": None,
            "tls": "off",
            "auth": False,
            "tcp_modes": [],
            "presets": [],
        },
        "steps": ["connection", "detect", "name"],
    }
    assert items["shelly"]["setup"]["attachment"]["kinds"] == ["network"]
    assert items["shelly"]["setup"]["steps"] == ["connection", "form:main", "test", "name"]
    assert items["schueco_inverter"]["setup"]["attachment"]["shared"] is True


def test_plugins_without_a_declaration_are_not_listed(loaded, tmp_path):
    items = {i["id"] for i in service_of(loaded, tmp_path, Prober()).plugins("de")}
    assert "homeassistant_mqtt" not in items


def test_a_service_with_a_declaration_is_listed_with_translated_presets(loaded, tmp_path):
    from confluxius.plugin_api import Attachment, Preset, Setup

    wizard = Setup(
        Attachment(
            kinds=("network",),
            presets=(
                Preset("de", "preset.de", "api.example.de", tls=True),
                Preset("ch", "preset.ch", "api.example.ch", tls=True),
            ),
        ),
        ("connection", "name"),
    )
    candidates, _ = _with_wizard(loaded, "openweathermap", wizard)
    texts = tmp_path / "locales"
    texts.mkdir()
    (texts / "de.json").write_text(json.dumps({"preset.de": "Deutschland"}), encoding="utf-8")
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    translator.load_namespace("plugin.openweathermap", texts)
    service = service_of((candidates, translator), tmp_path, Prober())
    item = next(i for i in service.plugins("de") if i["id"] == "openweathermap")
    assert item["kind"] == "service"
    presets = item["setup"]["attachment"]["presets"]
    assert [p["key"] for p in presets] == ["de", "ch"]
    assert (presets[0]["host"], presets[0]["port"], presets[0]["tls"]) == (
        "api.example.de",
        None,
        True,
    )
    assert presets[0]["label"] == "Deutschland"


def test_a_faulty_declaration_hides_the_plugin_and_is_logged_once(loaded, tmp_path, caplog):
    from confluxius.plugin_api import Attachment, Setup

    bad = Setup(Attachment(kinds=("usb",)), ("connection",))
    service = service_of(_with_wizard(loaded, "meter", bad), tmp_path, Prober())
    with caplog.at_level("WARNING"):
        assert "meter" not in {i["id"] for i in service.plugins("de")}
        service.plugins("de")
    messages = [r.getMessage() for r in caplog.records if "meter" in r.getMessage()]
    assert len(messages) == 1 and "usb" in messages[0]


# --- the network connection (phase 10d) ------------------------------------------------------


def shelly_draft(**changes):
    base = {
        "plugin": "shelly",
        "resource": {
            "kind": "http",
            "host": "192.168.1.30",
            "username": "admin",
            "password": "geheim",
        },
        "settings": {"interval_seconds": 10},
    }
    return {**base, **changes}


def run(coro):
    return asyncio.run(coro)


def refused(service, draft):
    with pytest.raises(ToolError) as caught:
        run(service.test(draft))
    return caught.value.code


@pytest.mark.parametrize(
    ("host", "code"),
    [
        ("127.0.0.1", "address_not_allowed"),
        ("localhost", "address_not_allowed"),
        ("8.8.8.8", "address_not_allowed"),
        ("::1", "address_not_allowed"),
        ("fe80::1%eth0", "unsupported_host"),
        ("", "unsupported_host"),
    ],
)
def test_a_typed_address_outside_the_home_network_is_refused(loaded, tmp_path, host, code):
    prober = Prober()
    service = service_of(loaded, tmp_path, prober)
    draft = shelly_draft(resource={"kind": "http", "host": host})
    assert refused(service, draft) == code
    assert prober.seen == []  # nothing was started


def test_a_name_that_resolves_to_loopback_is_refused(loaded, tmp_path):
    from confluxius.core.netguard import check_target

    async def resolver(host, port):
        return ["192.168.1.30", "127.0.0.1"]

    async def netcheck(host, port, **options):
        return await check_target(host, port, resolver=resolver, **options)

    service = service_of(loaded, tmp_path, Prober(), netcheck=netcheck)
    assert refused(service, shelly_draft(resource={"kind": "http", "host": "shelly.lan"})) == (
        "address_not_allowed"
    )


def test_the_own_port_of_the_platform_is_refused(loaded, tmp_path):
    service = service_of(
        loaded,
        tmp_path,
        Prober(),
        own_ports=lambda: {8470},
        local_addresses=lambda: {"192.168.1.5"},
    )
    draft = shelly_draft(resource={"kind": "http", "host": "192.168.1.5", "port": 8470})
    assert refused(service, draft) == "own_port"


def test_the_probe_connects_to_the_checked_address_and_the_password_stays_inside(
    loaded, tmp_path, caplog
):
    from confluxius.core.netguard import check_target

    async def resolver(host, port):
        return ["192.168.1.30"]

    async def netcheck(host, port, **options):
        return await check_target(host, port, resolver=resolver, **options)

    prober = Prober(body={"items": [], "device": {"model": "Plus 1PM"}})
    service = service_of(loaded, tmp_path, prober, netcheck=netcheck)
    draft = shelly_draft(
        resource={"kind": "http", "host": "shelly.lan", "password": "geheim", "username": "admin"}
    )
    with caplog.at_level("DEBUG"):
        answer = run(service.test(draft))
    resource = prober.seen[0]["config"]["resources"][0]
    assert (resource["kind"], resource["host"], resource["adapter"]) == (
        "http",
        "192.168.1.30",
        "http",
    )
    assert resource["password"] == "geheim"  # only in the throwaway configuration
    assert "geheim" not in json.dumps(answer) and "geheim" not in caplog.text
    assert not any(tmp_path.glob("**/confluxius-test-*"))
    assert answer["device"] == {"model": "Plus 1PM"}


def test_a_network_resource_needs_a_plugin_that_declares_network(loaded, tmp_path):
    service = service_of(loaded, tmp_path, Prober())
    draft = shelly_draft(plugin="meter")
    assert refused(service, draft) == "invalid_parameter"


@pytest.mark.parametrize(
    "resource",
    [
        {"kind": "http", "host": "192.168.1.30", "tls": True},
        {"kind": "http", "host": "192.168.1.30", "port": 0},
        {"kind": "http", "host": "192.168.1.30", "port": "80"},
        {"kind": "http", "host": 5},
        {"kind": "http", "host": "192.168.1.30", "password": 5},
        {"kind": "http", "host": "192.168.1.30", "extra": 1},
        {"kind": "http"},
    ],
)
def test_a_malformed_network_resource_is_invalid(loaded, tmp_path, resource):
    service = service_of(loaded, tmp_path, Prober())
    code = refused(service, shelly_draft(resource=resource))
    assert code in ("invalid_parameter", "unsupported_host")


@pytest.mark.parametrize(
    ("last_error", "problem"),
    [
        ("auth_required", "auth_required"),
        ("auth_failed", "auth_failed"),
        ("response_timeout", "timeout"),
        ("resource_unavailable", "unreachable"),
        ("frame_error", "not_a_device"),
        ("device_exception", "not_a_device"),
    ],
)
def test_a_failed_test_names_the_problem(loaded, tmp_path, last_error, problem):
    prober = Prober(code=2, body={"items": [], "device": {"last_error": last_error}})
    answer = run(service_of(loaded, tmp_path, prober, netcheck=_private).test(shelly_draft()))
    assert (answer["ok"], answer["problem"]) == (False, problem)


async def _private(host, port, **options):
    return "192.168.1.30"


def test_a_good_test_has_no_problem(loaded, tmp_path):
    answer = run(service_of(loaded, tmp_path, Prober(), netcheck=_private).test(shelly_draft()))
    assert (answer["ok"], answer["problem"]) == (True, None)


def _with_presets(loaded):
    from confluxius.plugin_api import Attachment, Preset, Setup

    wizard = Setup(
        Attachment(
            kinds=("network",),
            adapter="http",
            presets=(
                Preset("de", "p.de", "api.example.de", tls=True),
                Preset("ch", "p.ch", "api.example.ch", port=8443, tls=True),
            ),
        ),
        ("connection", "name"),
    )
    return _with_wizard(loaded, "openweathermap", wizard)


def test_a_preset_replaces_the_typed_address_and_skips_the_check(loaded, tmp_path):
    prober = Prober()
    service = service_of(_with_presets(loaded), tmp_path, prober)
    run(service.test({"plugin": "openweathermap", "preset": "ch", "settings": {}}))
    resource = prober.seen[0]["config"]["resources"][0]
    assert (resource["host"], resource["port"], resource["tls"]) == ("api.example.ch", 8443, True)


@pytest.mark.parametrize(
    "extra",
    [{"preset": "nope"}, {"preset": "de", "resource": {"kind": "http", "host": "192.168.1.30"}}],
)
def test_a_preset_is_known_and_excludes_a_typed_host(loaded, tmp_path, extra):
    service = service_of(_with_presets(loaded), tmp_path, Prober())
    draft = {"plugin": "openweathermap", "settings": {}, **extra}
    assert refused(service, draft) == "invalid_parameter"


# --- the address of a resource that is added (phase 10d) -------------------------------------


def test_check_resource_takes_the_broker_of_an_mqtt_device(loaded, tmp_path):
    service = service_of(loaded, tmp_path, Prober())
    resource = {"id": "wp_broker", "kind": "mqtt", "host": "192.168.1.30"}
    run(service.check_resource("mqtt_device", resource))


@pytest.mark.parametrize(
    ("plugin", "host", "code"),
    [("mqtt_device", "8.8.8.8", "address_not_allowed"), ("shelly", "192.168.1.30", None)],
)
def test_check_resource_refuses_a_broker_outside_the_rules(loaded, tmp_path, plugin, host, code):
    service = service_of(loaded, tmp_path, Prober())
    with pytest.raises(ToolError) as refusal:
        run(service.check_resource(plugin, {"id": "x", "kind": "mqtt", "host": host}))
    assert code is None or refusal.value.code == code


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_a_broker_on_this_machine_is_allowed_and_a_device_there_is_not(loaded, tmp_path, host):
    service = service_of(loaded, tmp_path, Prober())
    run(service.check_resource("mqtt_device", {"id": "b", "kind": "mqtt", "host": host}))
    device = {"id": "x_net", "kind": "http", "adapter": "http", "host": host, "port": 80}
    with pytest.raises(ToolError) as refusal:
        run(service.check_resource("shelly", device))
    assert refusal.value.code == "address_not_allowed"


def test_check_resource_lets_a_home_network_address_through(loaded, tmp_path):
    service = service_of(loaded, tmp_path, Prober())
    run(
        service.check_resource(
            "shelly",
            {
                "id": "x_net",
                "kind": "http",
                "adapter": "http",
                "host": "192.168.1.30",
                "port": 80,
                "password": "p",
            },
        )
    )


@pytest.mark.parametrize("host", ["127.0.0.1", "8.8.8.8", "localhost", "fe80::1%eth0"])
def test_check_resource_refuses_what_the_test_refuses(loaded, tmp_path, host):
    service = service_of(loaded, tmp_path, Prober())
    with pytest.raises(ToolError):
        run(service.check_resource("shelly", {"kind": "http", "host": host}))


def test_check_resource_refuses_the_own_port(loaded, tmp_path):
    service = service_of(
        loaded,
        tmp_path,
        Prober(),
        own_ports=lambda: {8470},
        local_addresses=lambda: {"192.168.1.5"},
    )
    with pytest.raises(ToolError) as caught:
        run(service.check_resource("shelly", {"kind": "http", "host": "192.168.1.5", "port": 8470}))
    assert caught.value.code == "own_port"


def test_check_resource_lets_exactly_a_preset_through_without_a_check(loaded, tmp_path):
    service = service_of(_with_presets(loaded), tmp_path, Prober())
    good = {"kind": "http", "host": "api.example.ch", "port": 8443, "tls": True}
    run(service.check_resource("openweathermap", good))
    for changed in ({"host": "api.example.evil"}, {"port": 9}, {"tls": False}):
        with pytest.raises(ToolError):
            run(service.check_resource("openweathermap", {**good, **changed}))


def test_check_resource_needs_a_plugin_that_declares_network(loaded, tmp_path):
    service = service_of(loaded, tmp_path, Prober())
    for plugin in ("meter", "gibt_es_nicht"):
        with pytest.raises(ToolError):
            run(service.check_resource(plugin, {"kind": "http", "host": "192.168.1.30"}))


# --- OpenWeatherMap in the wizard (10e-2a) ---------------------------------------------------


def owm_draft(**settings):
    return {
        "plugin": "openweathermap",
        "preset": "openweathermap",
        "settings": {"appid": "geheim", "location_id": "2950159", **settings},
    }


def test_openweathermap_is_offered_as_a_service_with_one_preset(loaded, tmp_path):
    items = {i["id"]: i for i in service_of(loaded, tmp_path, Prober()).plugins("de")}
    owm = items["openweathermap"]
    assert owm["kind"] == "service"
    assert owm["setup"]["steps"] == ["form:main", "test", "name"]
    (preset,) = owm["setup"]["attachment"]["presets"]
    assert (preset["host"], preset["port"], preset["tls"]) == ("api.openweathermap.org", 443, True)
    assert preset["label"] == "OpenWeatherMap (api.openweathermap.org)"
    fields = {f["name"]: f for f in owm["form"][0]["fields"]}
    assert fields["appid"]["secret"] is True and fields["appid"]["label"]
    assert owm["form"][0]["title"] == "Wettervorhersage"


def test_the_test_runs_the_service_against_the_preset_with_the_site_location(loaded, tmp_path):
    prober = Prober(code=0, body={"items": [], "device": {"place": "Berlin"}})
    answer = run(service_of(loaded, tmp_path, prober).test(owm_draft()))
    assert (answer["ok"], answer["problem"]) == (True, None)
    config = prober.seen[0]["config"]
    resource = config["resources"][0]
    assert (resource["host"], resource["port"], resource["tls"]) == (
        "api.openweathermap.org",
        443,
        True,
    )
    assert config["location"]["latitude"] == 51.2  # the plugin sees the site of the installation
    assert "connection" in config["integrations"][0]


@pytest.mark.parametrize(
    ("last_error", "problem"),
    [
        ("unauthorized", "unauthorized"),
        ("location_not_found", "location_not_found"),
        ("location_required", "location_required"),
        ("appid_required", "appid_required"),
        ("location_invalid", "location_invalid"),
        ("rate_limited", "rate_limited"),
        ("status_503", "service_unavailable"),
        ("invalid_response", "service_unavailable"),
        ("series_unavailable", "service_unavailable"),
        ("resource_unavailable", "service_unavailable"),
    ],
)
def test_a_refusal_of_the_service_is_a_problem_with_its_own_code(
    loaded, tmp_path, last_error, problem
):
    body = {"items": [], "device": {"place": "", "last_error": last_error}}
    answer = run(service_of(loaded, tmp_path, Prober(code=2, body=body)).test(owm_draft()))
    assert answer["ok"] is False and answer["problem"] == problem
    assert "geheim" not in json.dumps(answer)  # the key never comes back


@pytest.mark.parametrize("language", ["de", "en"])
def test_every_problem_of_a_service_has_a_text(language):
    from pathlib import Path

    from confluxius.setup_service import SERVICE_PROBLEMS

    root = Path(__file__).resolve().parents[2]
    texts = json.loads((root / "ui" / "src" / "locales" / f"{language}.json").read_text("utf-8"))
    problems = {*SERVICE_PROBLEMS.values(), "service_unavailable"}
    assert {p for p in problems if not texts.get(f"wizard.test.problem.{p}")} == set()
    assert "OpenWeatherMap" not in texts["wizard.test.problem.unauthorized"]  # several services


def test_the_exports_are_listed_apart(loaded, tmp_path):
    service = service_of(loaded, tmp_path, Prober())
    exports = {item["id"]: item for item in service.plugins("de", "export")}
    assert set(exports) == {"homeassistant_mqtt", "influxdb_export", "mqtt_export"}
    assert not set(exports) & {item["id"] for item in service.plugins("de")}
    shown = {
        plugin: {step["key"]: [f["name"] for f in step["fields"]] for step in item["form"]}
        for plugin, item in exports.items()
    }
    assert shown["mqtt_export"] == {
        "target": ["base_topic"],
        "advanced": ["payload", "retain", "qos"],
    }
    assert shown["homeassistant_mqtt"] == {
        "target": ["base_topic"],
        "advanced": ["discovery_prefix", "birth_topic", "node_id", "retain", "qos"],
    }
    attachment = exports["mqtt_export"]["setup"]["attachment"]
    assert (attachment["kinds"], attachment["default_port"], attachment["auth"]) == (
        ["broker"],
        1883,
        True,
    )


def test_a_server_target_without_its_own_check_is_not_offered(loaded, tmp_path, monkeypatch):
    service = service_of(loaded, tmp_path, Prober())
    influx = next(
        c.plugin_class
        for c in service._candidates()
        if c.manifest is not None and c.manifest.id == "influxdb_export"
    )
    monkeypatch.delattr(influx, "check_target")
    offered = {item["id"] for item in service.plugins("de", "export")}
    assert offered == {"homeassistant_mqtt", "mqtt_export"}


@pytest.mark.parametrize("language", ["de", "en"])
def test_every_text_of_an_export_form_exists(loaded, tmp_path, language):
    for item in service_of(loaded, tmp_path, Prober()).plugins(language, "export"):
        for step in item["form"]:
            texts = [step["title"]]
            texts += [f["label"] for f in step["fields"]]
            # a list that explains its entries needs no help text below it
            for f in step["fields"]:
                texts += list(f["choice_labels"].values()) or [f["help"]]
            assert all(t and not t.startswith("plugin.") for t in texts), (item["id"], texts)


# --- the broker of an export target (phase "exports") ------------------------------------------


async def passthrough(host, port, **_options):
    return host


def broker_service(loaded, tmp_path, **extra):
    from confluxius.integrations.mqtt.protocol import MqttProtocol

    return service_of(
        loaded,
        tmp_path,
        Prober(),
        broker=lambda _adapter, settings: MqttProtocol(settings),
        **extra,
    )


def broker_draft(port, **resource):
    base = {"kind": "mqtt", "host": "127.0.0.1", "port": port}
    return {"plugin": "mqtt_export", "resource": {**base, **resource}}


def at_broker(loaded, tmp_path, make_draft, **options):
    from confluxius.simulator.mqtt import MqttBroker

    async def scenario():
        broker = MqttBroker(**options)
        port = await broker.start("127.0.0.1", 0)
        try:
            service = broker_service(loaded, tmp_path, netcheck=passthrough)
            answer = await service.test(make_draft(port))
            await asyncio.sleep(0.05)
            return answer, broker, service
        finally:
            await broker.close()

    return asyncio.run(scenario())


def test_a_broker_is_tested_without_publishing(loaded, tmp_path):
    answer, broker, service = at_broker(loaded, tmp_path, broker_draft)
    assert answer == {"ok": True, "problem": None}
    assert broker.stats["publishes_in"] == 0 and broker.retained == {}
    assert service.testing is False


def test_a_wrong_password_names_the_problem_and_leaks_nothing(loaded, tmp_path, caplog):
    caplog.set_level("DEBUG")
    secret = "hunter2-geheim"
    answer, _broker, _service = at_broker(
        loaded,
        tmp_path,
        lambda port: broker_draft(port, username="u", password=secret),
        username="u",
        password="richtig",
    )
    assert answer == {"ok": False, "problem": "auth_failed"}
    assert secret not in caplog.text and secret not in str(answer)


def test_the_connection_goes_to_the_checked_address(loaded, tmp_path):
    from confluxius.simulator.mqtt import MqttBroker

    async def scenario():
        broker = MqttBroker()
        port = await broker.start("127.0.0.1", 0)

        async def resolved(host, port, **_options):
            assert host == "broker.lan"
            return "127.0.0.1"

        try:
            service = broker_service(loaded, tmp_path, netcheck=resolved)
            return await service.test(broker_draft(port, host="broker.lan"))
        finally:
            await broker.close()

    assert asyncio.run(scenario()) == {"ok": True, "problem": None}


def test_the_port_defaults_to_that_of_the_declaration(loaded, tmp_path):
    from confluxius.core.tool_errors import ToolError as Refused

    seen = []

    async def spy(host, port, **_options):
        seen.append((host, port))
        raise Refused("unreachable")

    service = broker_service(loaded, tmp_path, netcheck=spy)
    draft_ = {"plugin": "mqtt_export", "resource": {"kind": "mqtt", "host": "192.168.1.20"}}
    with pytest.raises(ToolError):
        asyncio.run(service.test(draft_))
    assert seen == [("192.168.1.20", 1883)]


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
def test_a_broker_on_this_machine_is_allowed_but_not_at_the_port_of_the_platform(
    loaded, tmp_path, host
):
    service = broker_service(
        loaded, tmp_path, own_ports=lambda: {8470}, local_addresses=lambda: {"127.0.0.1", "::1"}
    )
    asyncio.run(service.check_resource("mqtt_export", {"id": "b", "kind": "mqtt", "host": host}))
    resource = {"id": "b", "kind": "mqtt", "host": host, "port": 8470}
    with pytest.raises(ToolError) as refused:
        asyncio.run(service.check_resource("mqtt_export", resource))
    assert refused.value.code == "own_port"


def test_a_broker_on_the_lan_address_of_this_machine_is_allowed(loaded, tmp_path):
    service = broker_service(
        loaded, tmp_path, own_ports=lambda: {8470}, local_addresses=lambda: {"192.168.1.5"}
    )
    resource = {"id": "b", "kind": "mqtt", "host": "192.168.1.5", "port": 1883}
    asyncio.run(service.check_resource("mqtt_export", resource))
    with pytest.raises(ToolError) as refused:
        asyncio.run(service.check_resource("mqtt_export", {**resource, "port": 8470}))
    assert refused.value.code == "own_port"


@pytest.mark.parametrize(
    "changes",
    [
        {"resource": {"tls": True}},
        {"resource": {"status_topic": "a/status"}},
        {"resource": {"client_id": "me"}},
        {"resource": {"adapter": "mqtt"}},
        {"resource": {"password": "ohne-benutzer"}},
        {"resource": {"kind": "http"}},
        {"resource": {"host": 5}},
        {"resource": {"port": True}},
        {"resource": {"username": 5}},
        {"settings": {}},
        {"preset": "x"},
        {"address": 1},
    ],
)
def test_other_keys_are_refused(loaded, tmp_path, changes):
    body = broker_draft(1883, host="192.168.1.20")
    body["resource"].update(changes.get("resource", {}))
    body.update({k: v for k, v in changes.items() if k != "resource"})
    service = broker_service(loaded, tmp_path, netcheck=passthrough)
    with pytest.raises(ToolError) as refused:
        asyncio.run(service.test(body))
    assert refused.value.code == "invalid_parameter"


def test_a_device_plugin_gets_no_broker(loaded, tmp_path):
    service = broker_service(loaded, tmp_path, netcheck=passthrough)
    resource = {"id": "b", "kind": "mqtt", "host": "192.168.1.20"}
    with pytest.raises(ToolError) as refused:
        asyncio.run(service.check_resource("shelly", resource))
    assert refused.value.code == "invalid_parameter"
    with pytest.raises(ToolError):
        asyncio.run(service.test({"plugin": "shelly", "resource": {"kind": "mqtt", "host": "x"}}))


def test_an_export_gets_no_serial_test(loaded, tmp_path):
    service = broker_service(loaded, tmp_path, netcheck=passthrough)
    with pytest.raises(ToolError) as refused:
        asyncio.run(service.test(draft(plugin="mqtt_export")))
    assert refused.value.code == "invalid_parameter"
    with pytest.raises(ToolError):
        asyncio.run(
            service.check_resource(
                "mqtt_export", {"id": "b", "kind": "http", "host": "192.168.1.20"}
            )
        )


def test_a_broker_test_shares_the_lock_of_the_device_test(loaded, tmp_path):
    service = broker_service(loaded, tmp_path, listening=lambda: True, netcheck=passthrough)
    with pytest.raises(ToolError) as refused:
        asyncio.run(service.test(broker_draft(1883)))
    assert refused.value.code == "setup_busy"


@pytest.mark.parametrize(
    "plugin, field, expected",
    [
        (
            "mqtt_export",
            "payload",
            {
                "value": "value: nur der Wert",
                "json": "json: Wert mit Einheit, Zeitpunkt und Qualität",
            },
        ),
        (
            "mqtt_export",
            "qos",
            {"0": "0: ohne Bestätigung", "1": "1: Der Broker bestätigt jede Nachricht"},
        ),
        (
            "homeassistant_mqtt",
            "qos",
            {"0": "0: ohne Bestätigung", "1": "1: Der Broker bestätigt jede Nachricht"},
        ),
    ],
)
def test_the_lists_of_the_export_forms_explain_their_entries(
    loaded, tmp_path, plugin, field, expected
):
    items = service_of(loaded, tmp_path, Prober()).plugins("de", "export")
    fields = {
        f["name"]: f
        for item in items
        if item["id"] == plugin
        for step in item["form"]
        for f in step["fields"]
    }
    assert fields[field]["choice_labels"] == expected
    assert fields[field]["help"] == ""  # what the help said now stands in the list
    english = service_of(loaded, tmp_path, Prober()).plugins("en", "export")
    shown = next(
        f
        for item in english
        if item["id"] == plugin
        for step in item["form"]
        for f in step["fields"]
        if f["name"] == field
    )
    assert set(shown["choice_labels"]) == set(expected)
    assert not any(
        text.startswith(("settings.", "plugin.")) for text in shown["choice_labels"].values()
    )


def test_a_field_without_such_texts_has_none(loaded, tmp_path):
    meter = next(
        i for i in service_of(loaded, tmp_path, Prober()).plugins("de") if i["id"] == "meter"
    )
    assert {f["name"]: f for f in meter["form"][0]["fields"]}["format"]["choice_labels"] == {}


# --- a server target (InfluxDB) -----------------------------------------------------------------

V1 = {"version": 1, "database": "db", "username": "u", "password": "hunter2-geheim"}
V2 = {"version": 2, "org": "o", "bucket": "b", "token": "t0ken-geheim=="}


def server_draft(settings=V1, **resource):
    given = {"kind": "http", "host": "192.168.1.20", **resource}
    return {"plugin": "influxdb_export", "resource": given, "settings": dict(settings)}


class ProbedServer:
    """What the platform opens for one test: records the arguments and whether it was closed."""

    def __init__(self, reply=None):
        from influx_fakes import FakeInflux, answer

        self.influx = FakeInflux()
        good = answer(204, headers=[("x-influxdb-version", "x")])
        self.influx.answer = lambda _lines: good if reply is None else reply
        self.opened, self.open = [], 0

    @contextlib.asynccontextmanager
    async def __call__(self, adapter, address, port, host):
        self.opened.append((adapter, address, port, host))
        self.open += 1
        try:
            yield self.influx
        finally:
            self.open -= 1


async def resolved(host, port, **_options):
    return "192.168.1.99"


def server_service(loaded, tmp_path, server, **extra):
    extra.setdefault("netcheck", resolved)
    return service_of(loaded, tmp_path, Prober(), server=server, **extra)


def influx_class(service):
    return next(
        c.plugin_class
        for c in service._candidates()
        if c.manifest is not None and c.manifest.id == "influxdb_export"
    )


def test_the_check_gets_a_connection_to_the_checked_address_only(loaded, tmp_path):
    server = ProbedServer()
    service = server_service(loaded, tmp_path, server)

    result = run(service.test(server_draft(host="influx.lan")))

    assert result == {"ok": True, "problem": None}
    assert server.opened == [("http", "192.168.1.99", 8086, "influx.lan")]
    assert server.open == 0 and server.influx.bodies == [b""]


def test_the_problem_of_the_plugin_is_passed_on(loaded, tmp_path):
    from influx_fakes import answer

    refusal = answer(403, b"{}", [("x-influxdb-version", "x")])
    service = server_service(loaded, tmp_path, ProbedServer(refusal))

    result = run(service.test(server_draft(V2, port=9999)))

    assert result == {"ok": False, "problem": "not_allowed"}


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "8.8.8.8", "::1"])
def test_a_loopback_or_public_address_is_refused_before_anything_is_sent(loaded, tmp_path, host):
    server = ProbedServer()
    service = service_of(loaded, tmp_path, Prober(), server=server)

    assert refused(service, server_draft(host=host)) == "address_not_allowed"
    assert server.opened == []


@pytest.mark.parametrize(
    "extra",
    [{"username": "u"}, {"password": "p"}, {"tls": True}, {"adapter": "http"}, {"id": "x"}],
)
def test_access_data_on_the_resource_is_refused(loaded, tmp_path, extra):
    server = ProbedServer()
    service = server_service(loaded, tmp_path, server)

    assert refused(service, server_draft(**extra)) == "invalid_parameter"
    assert server.opened == []


@pytest.mark.parametrize(
    "change",
    [
        {"resource": {"kind": "mqtt", "host": "192.168.1.20"}},
        {"resource": {"kind": "http", "host": "192.168.1.20", "port": "8086"}},
        {"settings": {**V1, "include": {"entities": ["*"]}}},
        {"settings": {**V1, "exclude": {}}},
        {"settings": None},
        {"profile": "x"},
    ],
)
def test_another_shape_of_a_server_test_is_refused(loaded, tmp_path, change):
    server = ProbedServer()
    service = server_service(loaded, tmp_path, server)

    assert refused(service, {**server_draft(), **change}) == "invalid_parameter"
    assert server.opened == []


@pytest.mark.parametrize(
    ("settings", "field", "code"),
    [
        ({"version": 1}, "database", "required"),
        ({**V2, "token": "t0ken-geheim== "}, "token", "pattern_mismatch"),
        ({**V2, "version": "2"}, "version", "wrong_type"),
    ],
)
def test_incomplete_settings_are_named_at_their_field_without_a_request(
    loaded, tmp_path, settings, field, code
):
    server = ProbedServer()
    service = server_service(loaded, tmp_path, server)

    result = run(service.test(server_draft(settings)))

    assert (result["ok"], result["problem"]) == (False, "invalid_settings")
    found = {tuple(issue["path"][-2:]): issue for issue in result["issues"]}
    issue = found[("settings", field)]
    assert issue["code"] == code, issue
    assert issue["message"] and issue["hint"]
    assert "t0ken-geheim" not in json.dumps(result)
    assert server.opened == []


def test_fields_of_the_other_version_do_not_reach_the_check(loaded, tmp_path, monkeypatch):
    from confluxius.plugin_api import Secret

    server = ProbedServer()
    service = server_service(loaded, tmp_path, server)
    seen = []

    async def check(cls, settings, connection):
        seen.append(dict(settings))

    monkeypatch.setattr(influx_class(service), "check_target", classmethod(check))
    mixed = {**V2, "database": "db", "username": "u", "password": "hunter2-geheim"}

    assert run(service.test(server_draft(mixed)))["ok"] is True
    assert not set(seen[0]) & {"database", "username", "password", "retention_policy"}
    assert isinstance(seen[0]["token"], Secret)
    assert seen[0]["token"].reveal() == V2["token"]


@pytest.mark.parametrize("outcome", ["raises", "unknown word", "wrong type"])
def test_a_crashing_or_odd_check_is_test_failed_and_logs_only_its_type(
    loaded, tmp_path, monkeypatch, caplog, outcome
):
    server = ProbedServer()
    service = server_service(loaded, tmp_path, server)

    async def check(cls, settings, connection):
        if outcome == "raises":
            raise RuntimeError(settings["password"].reveal())
        return "hunter2-geheim" if outcome == "unknown word" else ["hunter2-geheim"]

    monkeypatch.setattr(influx_class(service), "check_target", classmethod(check))

    assert refused(service, server_draft()) == "test_failed"
    assert "hunter2" not in caplog.text
    assert server.open == 0 and not service.testing


def test_a_tool_error_of_the_plugin_is_a_failed_test(loaded, tmp_path, monkeypatch, caplog):
    server = ProbedServer()
    service = server_service(loaded, tmp_path, server)

    async def check(cls, settings, connection):
        raise ToolError("hunter2-geheim")

    monkeypatch.setattr(influx_class(service), "check_target", classmethod(check))

    assert refused(service, server_draft()) == "test_failed"
    assert "hunter2" not in caplog.text and "server test: ToolError" in caplog.text
    assert server.open == 0 and not service.testing


@pytest.mark.parametrize("code", ["setup_unavailable", "invalid_parameter"])
def test_a_refusal_of_the_platform_keeps_its_code(loaded, tmp_path, code):
    @contextlib.asynccontextmanager
    async def refusing(adapter, address, port, host):
        raise ToolError(code)
        yield  # pragma: no cover

    service = server_service(loaded, tmp_path, refusing)

    assert refused(service, server_draft()) == code


def test_a_hanging_check_ends_in_timeout_and_the_connection_is_closed(
    loaded, tmp_path, monkeypatch
):
    server = ProbedServer()
    service = server_service(loaded, tmp_path, server)

    async def check(cls, settings, connection):
        await asyncio.Event().wait()

    monkeypatch.setattr(influx_class(service), "check_target", classmethod(check))

    async def scenario():
        waiting = asyncio.create_task(service.test(server_draft()))
        for _ in range(20):
            await asyncio.sleep(0)
        assert server.open == 1
        with pytest.raises(ToolError) as second:  # one test at a time
            await service.test(server_draft())
        assert second.value.code == "setup_busy"
        await service._clock.advance(61)
        with pytest.raises(ToolError) as caught:
            await asyncio.wait_for(waiting, 5)
        return caught.value.code

    assert run(scenario()) == "timeout"
    assert server.open == 0 and not service.testing


def test_without_the_adapter_there_is_no_server_test(loaded, tmp_path):
    service = server_service(loaded, tmp_path, None)

    assert refused(service, server_draft()) == "setup_unavailable"


def test_neither_password_nor_token_is_in_log_or_answer(loaded, tmp_path, caplog):
    from influx_fakes import answer

    caplog.set_level(logging.DEBUG)
    leak = answer(401, b'{"error":"hunter2-geheim t0ken-geheim=="}', [("x-influxdb-version", "x")])
    for settings in (V1, V2):
        service = server_service(loaded, tmp_path, ProbedServer(leak))
        result = run(service.test(server_draft(settings)))
        assert result == {"ok": False, "problem": "auth_failed"}
        assert "geheim" not in json.dumps(result)
    assert "geheim" not in caplog.text


def test_the_address_of_a_server_target_is_checked_before_it_is_added(loaded, tmp_path):
    asked = []

    async def netcheck(host, port, **_options):
        asked.append((host, port))
        return "192.168.1.99"

    service = service_of(loaded, tmp_path, Prober(), netcheck=netcheck)
    good = {"id": "influx_server", "kind": "http", "host": "influx.lan"}

    run(service.check_resource("influxdb_export", good))

    assert asked == [("influx.lan", 8086)]
    for extra in ({"username": "u"}, {"tls": True}, {"adapter": "http"}, {"kind": "mqtt"}):
        with pytest.raises(ToolError):
            run(service.check_resource("influxdb_export", {**good, **extra}))


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "8.8.8.8"])
def test_a_server_target_at_a_loopback_or_public_address_is_not_added(loaded, tmp_path, host):
    service = service_of(loaded, tmp_path, Prober())
    resource = {"id": "influx_server", "kind": "http", "host": host}

    with pytest.raises(ToolError) as caught:
        run(service.check_resource("influxdb_export", resource))

    assert caught.value.code == "address_not_allowed"


def test_the_rows_of_a_profile_check_carry_names_and_value_texts(loaded):
    candidates, translator = loaded
    schueco = next(c for c in candidates if c.manifest and c.manifest.id == "schueco_inverter")
    (profile,) = schueco.profiles
    answer = {
        "entities": [],
        "profile_check": {
            "points": [{"point": "status", "raw": "3", "value": "mpp_search", "unit": None}]
        },
    }
    named = named_values(answer, profile, translator, "schueco_inverter", "de")
    (row,) = named["profile_check"]["points"]
    assert row["name_text"] == "Status"
    assert row["value_texts"]["mpp_search"] == "MPP-Suche"
    assert row["raw"] == "3"  # the raw value stays as the device sent it


def test_a_broker_name_is_tried_at_each_of_its_addresses(loaded, tmp_path, monkeypatch):
    """`localhost` often resolves to ::1 first; a broker that listens on IPv4 only is still found
    (the test went to the first address only and reported `unreachable`)."""
    import functools

    import confluxius.setup_addresses as setup_module
    from confluxius.core.netguard import check_targets
    from confluxius.simulator.mqtt import MqttBroker

    async def both(_host, _port):
        return ["::1", "127.0.0.1"]

    async def scenario():
        broker = MqttBroker()
        port = await broker.start("127.0.0.1", 0)
        try:
            # the platform's own check, with a lookup that gives ::1 before 127.0.0.1
            monkeypatch.setattr(
                setup_module, "check_targets", functools.partial(check_targets, resolver=both)
            )
            service = broker_service(loaded, tmp_path)
            return await service.test(broker_draft(port, host="broker.example"))
        finally:
            await broker.close()

    assert asyncio.run(scenario()) == {"ok": True, "problem": None}
