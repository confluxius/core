"""Setting up batteries over Bluetooth: the search, the test before saving, and what may be saved."""

import asyncio
import json
import logging

import pytest
from test_integration_connections import Platform
from test_setup_service import SETTINGS
from test_web_setup import OPERATOR, VIEWER, FakeSetup, call

from confluxius import setup_bluetooth
from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import SystemClock
from confluxius.core.endpoints import link_facts
from confluxius.core.radio import RADIO_PROBLEMS
from confluxius.core.resources import ResourceManager
from confluxius.core.tool_errors import ToolError
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.integration_connections import ConnectionRefused, IntegrationConnections
from confluxius.platform.generic import GenericPlatform
from confluxius.plugin_api import Priority
from confluxius.plugins.compat import Environment
from confluxius.plugins.discovery import BUILTIN_ROOT, check_plugins, find_plugins, load_plugins
from confluxius.setup_service import SetupService
from confluxius.transports import resource_spec
from confluxius.transports.memory_radio import MemoryDevice, MemoryRadio
from confluxius.web.setup_routes import _Bad, parse_add

A, B, TV, PHONE = (f"AA:BB:CC:DD:EE:0{n}" for n in range(1, 5))
SEARCH = "/api/v1/setup/bluetooth/search"
PROFILE = "power_queen_p24100bnn160"
STORED = {"id": "bluetooth", "kind": "bluetooth", "adapter": "ble_bms", "device": ""}
DRAFT = {
    "plugin": "bluetooth_battery",
    "resource": {"kind": "bluetooth"},
    "settings": {},
    "profile": PROFILE,
    "variant": "bluetooth",
    "address": A,
}
RECORDED = bytes.fromhex(
    "000065019355aa0094650000de660000dc0cdb0cdc0cdc0cdc0cdc0cdb0cdc0c"
    "00000000000000000000000000000000000000000d000d000e00000000005e0e"
    "9828000000000000000000000000000000000000000000000000230067000000"
    "e90000009d5c000033"
)


def battery(name="P-24100BNN160-A1B2", **kwargs):
    return MemoryDevice(name, lambda _characteristic, _data: [RECORDED], **kwargs)


def radio_with(devices):
    radio = MemoryRadio(SystemClock(), devices)
    radio.connect_time = 0.01
    return radio


@pytest.fixture(scope="module")
def loaded():
    """The bundled plugins as the platform loads them, the unverified profiles included."""
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    candidates = find_plugins([BUILTIN_ROOT])
    check_plugins(candidates, Environment.current())
    load_plugins(candidates, translator, default_catalog(), allow_unverified=True)
    return candidates, translator


@pytest.fixture(autouse=True)
def short(monkeypatch):
    monkeypatch.setattr(setup_bluetooth, "SEARCH_SECONDS", 0.05)


def service_with(loaded, tmp_path, radio, monkeypatch, *, resources=(), configured=()):
    candidates, translator = loaded
    (tmp_path / "config").mkdir(exist_ok=True)
    asked = []

    def factory(device):
        asked.append(device)
        return radio

    monkeypatch.setattr("confluxius.transports.BluetoothTransport", factory)

    async def ports():
        return []

    service = SetupService(
        candidates=lambda: candidates,
        ports=ports,
        settings=lambda: SETTINGS,
        clock=SystemClock(),
        platform=GenericPlatform(tmp_path / "config", tmp_path / "data"),
        translator=translator,
        resources=lambda: list(resources),
    )
    service.bluetooth.radio = factory
    service.configured = lambda: list(configured)
    service.asked = asked
    return service


def search(service, draft=None):
    return asyncio.run(service.bluetooth_search(draft or {"plugin": "bluetooth_battery"}))


def test_search_lists_known_batteries_only(loaded, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    radio = radio_with(
        {
            A: battery(rssi=-81),
            B: battery("HY24314B-C3D4", rssi=-65),
            TV: MemoryDevice("Fernseher"),
            PHONE: MemoryDevice(""),
        }
    )
    connection = {"resource": "bluetooth", "address": A.lower()}
    configured = [{"id": "akku", "title": "Akku links", "connection": connection}]
    service = service_with(
        loaded, tmp_path, radio, monkeypatch, resources=[STORED], configured=configured
    )
    assert search(service) == {
        "items": [
            {
                "address": B,
                "name": "HY24314B-C3D4",
                "label": "Hysincere HY24314B",
                "profile": "hysincere_hy24314b",
                "signal": "good",
                "taken_by": "",
            },
            {
                "address": A,
                "name": "P-24100BNN160-A1B2",
                "label": "Power Queen P-24100BNN160",
                "profile": PROFILE,
                "signal": "weak",
                "taken_by": "Akku links",
            },
        ],
        "others": 2,
    }
    for private in (A, B, TV, "Fernseher", "A1B2"):
        assert private not in caplog.text


@pytest.mark.parametrize(
    ("rssi", "word"), [(-65, "good"), (-66, "fair"), (-80, "fair"), (-81, "weak")]
)
def test_signal(rssi, word):
    assert setup_bluetooth.signal(rssi) == word


def test_the_list_ends_at_fifty(loaded, tmp_path, monkeypatch):
    many = {f"AA:BB:CC:DD:EE:{n:02X}": battery(rssi=-n) for n in range(60)}
    answer = search(service_with(loaded, tmp_path, radio_with(many), monkeypatch))
    assert len(answer["items"]) == 50 and answer["items"][0]["address"].endswith(":00")


def test_the_search_uses_the_radio_of_the_configuration(loaded, tmp_path, monkeypatch):
    resources = [{**STORED, "device": "hci1"}]
    service = service_with(loaded, tmp_path, radio_with({}), monkeypatch, resources=resources)
    assert search(service) == {"items": [], "others": 0}
    assert service.asked == ["hci1"]


@pytest.mark.parametrize("problem", RADIO_PROBLEMS)
def test_search_names_the_problem(loaded, tmp_path, monkeypatch, problem):
    radio = radio_with({A: battery()})
    radio.problem = problem
    service = service_with(loaded, tmp_path, radio, monkeypatch)
    with pytest.raises(ToolError) as caught:
        search(service)
    assert caught.value.code == problem
    reply = call(FakeBluetooth(error=ToolError(problem)), "POST", SEARCH, body={})
    assert (reply.status_code, reply.json()["error"]["code"]) == (503, problem)
    assert reply.json()["error"]["message"] != problem


@pytest.mark.parametrize(
    ("draft", "code"),
    [
        ({"plugin": "nope"}, "unknown_plugin"),
        ({"plugin": "eastron"}, "invalid_parameter"),
        ({"plugin": 7}, "invalid_parameter"),
        ({"plugin": "bluetooth_battery", "x": 1}, "invalid_parameter"),
    ],
)
def test_a_wrong_search_is_refused(loaded, tmp_path, monkeypatch, draft, code):
    service = service_with(loaded, tmp_path, radio_with({}), monkeypatch)
    with pytest.raises(ToolError) as caught:
        search(service, draft)
    assert caught.value.code == code


class Running:
    """The radio resource of a running platform, for a test that borrows its session."""

    def __init__(self, radio):
        self.manager = ResourceManager(SystemClock(), EventBus())
        self.manager.register(resource_spec({**CHECKED}), radio)

    async def __aenter__(self):
        await self.manager.open_all()
        self.run = asyncio.create_task(self.manager.run())
        return self

    async def __aexit__(self, *_):
        self.run.cancel()
        await asyncio.gather(self.run, return_exceptions=True)


def _checked():
    from confluxius.config.validation import RESOURCE_SCHEMA
    from confluxius.plugin_api.schema import validate

    return validate(RESOURCE_SCHEMA, STORED)[0]


CHECKED = _checked()


async def read(session, address):
    async with session.transaction(address, Priority.SCHEDULED, max_wait=30) as link:
        await link.subscribe("ffe1")
        await link.write("ffe1", b"x", response=False)
        return await link.receive_some()


def test_search_while_batteries_are_read(loaded, tmp_path, monkeypatch):
    radio = radio_with({A: battery(), B: battery()})
    service = service_with(loaded, tmp_path, radio, monkeypatch, resources=[STORED])

    async def body():
        async with Running(radio) as running:
            session = running.manager.session("bluetooth")
            return await asyncio.gather(
                read(session, A),
                service.bluetooth_search({"plugin": "bluetooth_battery"}),
                read(session, B),
            )

    first, found, second = asyncio.run(body())
    assert first == second == RECORDED and len(found["items"]) == 2


def values_of(answer):
    return {item["point"]: item["value"] for item in answer["entities"]}


def test_the_test_reads_the_battery(loaded, tmp_path, monkeypatch):
    radio = radio_with({A: battery(), B: battery()})
    service = service_with(loaded, tmp_path, radio, monkeypatch)
    answer = asyncio.run(service.test(DRAFT, "de"))
    assert answer["ok"] is True, answer
    assert float(values_of(answer)["soc"]) == 35
    assert radio.connected == set()

    async def second():
        async with Running(radio) as running:
            service._resources = lambda: [STORED]
            service.lend = lambda rid: running.manager.session(rid) if rid == "bluetooth" else None
            draft = {**DRAFT, "resource": {"id": "bluetooth"}, "address": B}
            return await service.test(draft, "de")

    opened = len(service.asked)
    answer = asyncio.run(second())
    assert answer["ok"] is True and float(values_of(answer)["voltage"]) == 26.334
    assert len(service.asked) == opened  # the running radio was borrowed, no other one opened


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"present": False}, "device_not_found"),
        ({"refuses": True}, "connect_failed"),
        ({"answer": lambda _c, _d: ()}, "timeout"),
        ({"answer": lambda _c, _d: [bytes(105)]}, "not_a_device"),
    ],
)
def test_failed_tests_say_why(loaded, tmp_path, monkeypatch, change, problem):
    monkeypatch.setattr("confluxius.core.bluetooth.TRANSACTION_SECONDS", 0.4)
    monkeypatch.setattr("confluxius.core.bluetooth.ANSWER_SECONDS", 0.2)
    device = battery()
    for name, value in change.items():
        setattr(device, name, value)
    service = service_with(loaded, tmp_path, radio_with({A: device}), monkeypatch)
    answer = asyncio.run(service.test(DRAFT, "de"))
    assert (answer["ok"], answer["problem"]) == (False, problem)


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("problem", RADIO_PROBLEMS)
def test_a_test_without_a_radio_names_the_reason(loaded, tmp_path, monkeypatch, existing, problem):
    radio = radio_with({A: battery()})
    radio.problem = problem
    service = service_with(loaded, tmp_path, radio, monkeypatch, resources=[STORED])
    draft = {**DRAFT, "resource": {"id": "bluetooth"}} if existing else DRAFT
    answer = asyncio.run(service.test(draft, "de"))  # `lend` has nothing: the radio is down
    assert (answer["ok"], answer["problem"]) == (False, problem)


@pytest.mark.parametrize(
    "change",
    [
        {"plugin": "eastron", "profile": "sdm120", "variant": "modbus"},
        {"resource": {"kind": "bluetooth", "adapter": "x"}},
        {"resource": {"kind": "bluetooth", "device": 7}},
        {"resource": {"kind": "bluetooth", "device": "/dev/ttyUSB0"}},
        {"address": "AA:BB"},
        {"address": 7},
    ],
)
def test_a_wrong_test_is_refused(loaded, tmp_path, monkeypatch, change):
    service = service_with(loaded, tmp_path, radio_with({A: battery()}), monkeypatch)
    with pytest.raises(ToolError) as caught:
        asyncio.run(service.test({**DRAFT, **change}, "de"))
    assert caught.value.code == "invalid_parameter"


def connections():
    return IntegrationConnections(Platform(), lambda plugin: None, lambda plugin: None)


def entry(plugin="bluetooth_battery", resource="bluetooth"):
    return {"id": "akku", "plugin": plugin, "connection": {"resource": resource, "address": A}}


def test_the_resource_is_the_plugins():
    typed = {"id": "bluetooth", "kind": "bluetooth"}
    assert connections().check(entry(), typed)[1] == {**typed, "adapter": "ble_bms"}
    typed["device"] = "hci1"
    assert connections().check(entry(), typed)[1] == {**typed, "adapter": "ble_bms"}
    for integration, resource in [
        (entry(), {**typed, "adapter": "ble_bms"}),
        (entry("eastron"), typed),
        (entry(resource="other"), typed),
    ]:
        with pytest.raises(ConnectionRefused):
            connections().check(integration, resource)


def test_a_second_battery_uses_the_resource_that_is_there():
    fits = connections().fits_existing
    assert fits({"resources": [STORED]}, entry())
    assert not fits({"resources": [{**STORED, "adapter": "other"}]}, entry())
    assert not fits({"resources": [STORED]}, entry("eastron"))


@pytest.mark.parametrize(
    ("change", "ok"),
    [
        ({}, True),
        ({"device": "hci0"}, True),
        ({"device": 7}, False),
        ({"id": ""}, False),
        ({"adapter": "ble_bms"}, False),
        ({"host": "x"}, False),
    ],
)
def test_the_shape_of_the_resource(change, ok):
    resource = {"id": "bluetooth", "kind": "bluetooth", **change}
    body = {"integration": entry(), "resource": resource}
    if ok:
        assert parse_add(body)[2] == resource
        return
    with pytest.raises(_Bad):
        parse_add(body)


class FakeBluetooth(FakeSetup):
    async def bluetooth_search(self, draft):
        await self.test(draft)
        return {"items": [], "others": 3}

    def bluetooth_resources(self):
        return [{"id": "bluetooth", "device": ""}]


def test_the_search_route_is_for_the_operator():
    setup = FakeBluetooth()
    body = {"plugin": "bluetooth_battery"}
    assert call(setup, "POST", SEARCH, token=VIEWER, body=body).status_code == 403
    assert call(setup, "POST", SEARCH, token=None, body=body).status_code == 401
    assert setup.drafts == []
    assert call(setup, "POST", SEARCH, body=body).json() == {"items": [], "others": 3}


def test_the_radios_are_listed(loaded, tmp_path, monkeypatch):
    serial = {"id": "bus", "kind": "serial", "device": "/dev/ttyUSB0"}
    service = service_with(loaded, tmp_path, None, monkeypatch, resources=[serial, STORED])
    assert service.bluetooth_resources() == [{"id": "bluetooth", "device": ""}]
    reply = call(FakeBluetooth(), "GET", "/api/v1/setup/resources?kind=bluetooth", token=OPERATOR)
    assert reply.json() == {"items": [{"id": "bluetooth", "device": ""}]}


def test_no_address_leaves_the_home(loaded, tmp_path, monkeypatch):
    assert link_facts(CHECKED, A) == {"adapter": "ble_bms"}
    service = service_with(loaded, tmp_path, radio_with({A: battery()}), monkeypatch)
    # raw values are only asked for with an unverified profile, as the next battery will have
    monkeypatch.setattr("confluxius.setup_service.needs_confirmation", lambda _profile: True)
    answer = asyncio.run(service.test(DRAFT, "de"))
    text = json.dumps(answer, default=str)
    assert answer["raw_values"]["blocks"] and A not in text and "A1B2" not in text


def test_the_form_names_the_kind(loaded, tmp_path, monkeypatch):
    service = service_with(loaded, tmp_path, None, monkeypatch)
    item = next(i for i in service.plugins("de") if i["id"] == "bluetooth_battery")
    assert item["setup"]["attachment"]["kinds"] == ["bluetooth"]
    assert [p["key"] for p in item["profiles"]] == ["hysincere_hy24314b", PROFILE]
