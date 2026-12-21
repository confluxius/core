"""The list of the tcp resources for the wizard: what a second device at the same adapter
reuses. Only tcp, and only what the wizard needs to compare."""

import asyncio
import tempfile
from pathlib import Path

import pytest
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.core.clock import FakeClock
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.platform import GenericPlatform
from confluxius.setup_service import SetupService
from confluxius.web.api import create_app

BUS = {
    "id": "bus",
    "kind": "tcp",
    "host": "192.168.1.5",
    "port": 8899,
    "adapter": "modbus_rtu",
    "serial_bus": None,
    "username": "",
    "password": "geheim",
    "response_timeout_seconds": 1.0,
}
DONGLE = {"id": "dongle", "kind": "tcp", "host": "192.168.1.6", "adapter": "modbus_tcp"}
OTHERS = [
    {"id": "port", "kind": "serial", "device": "COM3", "adapter": "modbus_rtu"},
    {"id": "shelly", "kind": "http", "host": "192.168.1.7", "adapter": "http", "password": "x"},
    {"id": "broker", "kind": "mqtt", "host": "192.168.1.8", "adapter": "mqtt"},
]


def service_of(tmp_path, resources=None):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    (tmp_path / "config").mkdir()

    async def ports():
        return []

    return SetupService(
        candidates=list,
        ports=ports,
        settings=lambda: {"language": "de", "plugins": {"search_paths": []}},
        clock=FakeClock(),
        platform=GenericPlatform(tmp_path / "config", tmp_path / "data"),
        translator=translator,
        resources=resources,
    )


def test_only_tcp_resources_are_listed(tmp_path):
    service = service_of(tmp_path, lambda: [*OTHERS, BUS, DONGLE])
    assert [item["id"] for item in service.resources()] == ["bus", "dongle"]


def test_the_listed_fields_are_exactly_these(tmp_path):
    (item, _) = service_of(tmp_path, lambda: [BUS, DONGLE]).resources()
    assert item == {
        "id": "bus",
        "host": "192.168.1.5",
        "port": 8899,
        "adapter": "modbus_rtu",
        "serial_bus": True,
    }
    assert "geheim" not in str(item)


def test_the_default_port_and_the_serial_bus_rule(tmp_path):
    bus, dongle = service_of(tmp_path, lambda: [BUS, DONGLE]).resources()
    assert (dongle["port"], dongle["serial_bus"]) == (502, False)
    explicit = {**DONGLE, "adapter": "modbus_rtu", "serial_bus": False}
    (tmp_path / "x").mkdir()
    (only,) = service_of(tmp_path / "x", lambda: [explicit]).resources()
    assert only["serial_bus"] is False
    assert bus["serial_bus"] is True  # modbus_rtu without the entry: RTU frames mean a bus


def test_without_a_function_the_list_is_empty(tmp_path):
    assert service_of(tmp_path).resources() == []


def test_the_function_is_asked_each_time(tmp_path):
    current = [BUS]
    service = service_of(tmp_path, lambda: current)
    assert len(service.resources()) == 1
    current.append(DONGLE)
    assert len(service.resources()) == 2


# --- the route ----------------------------------------------------------------------------------

URL = "/api/v1/setup/resources"


class FakeSetup:
    def plugins(self, language, kind=""):
        return []

    async def test(self, draft, language="en"):
        return {}

    def resources(self):
        return [
            {"id": "bus", "host": "h", "port": 502, "adapter": "modbus_tcp", "serial_bus": False}
        ]

    def taken_addresses(self, resource_id):
        return [{"address": "225", "id": "shunt", "title": resource_id}]


def call(token, url=URL):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(
        FakeProvider(), translator, auth=FakeGate(), setup=FakeSetup(), language=lambda: "de"
    )
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, url, method="GET", headers=headers))


@pytest.mark.parametrize("token,status", [(None, 401), (VIEWER, 403), (OPERATOR, 200)])
def test_the_route_needs_an_operator(token, status):
    assert call(token).status_code == status


def test_the_route_answers_with_the_items():
    assert call(OPERATOR).json() == {"items": FakeSetup().resources()}


# --- the http resources: a second meter of the same data logger uses the resource that is there --


def test_only_http_resources_are_listed_without_any_secret(tmp_path):
    secret = {
        "id": "logger",
        "kind": "http",
        "host": "192.168.1.7",
        "adapter": "http",
        "password": "x",
        "username": "u",
    }
    service = service_of(tmp_path, lambda: [*OTHERS[:1], secret, BUS, DONGLE])
    assert service.http_resources() == [
        {"id": "logger", "host": "192.168.1.7", "port": 80, "adapter": "http", "tls": False}
    ]


def test_the_default_port_of_an_http_resource_follows_tls(tmp_path):
    secure = {"id": "s", "kind": "http", "host": "h", "adapter": "http", "tls": True}
    (item,) = service_of(tmp_path, lambda: [secure]).http_resources()
    assert (item["port"], item["tls"]) == (443, True)


def test_no_resources_given_no_http_resources(tmp_path):
    assert service_of(tmp_path).http_resources() == []


def test_the_route_lists_the_http_resources_with_kind_http():
    class WithHttp(FakeSetup):
        def http_resources(self):
            return [{"id": "logger", "host": "h", "port": 80, "adapter": "http", "tls": False}]

    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(
        FakeProvider(), translator, auth=FakeGate(), setup=WithHttp(), language=lambda: "de"
    )
    headers = {"Authorization": f"Bearer {OPERATOR}"}
    answer = asyncio.run(request(app, URL + "?kind=http", method="GET", headers=headers))
    assert answer.json() == {"items": WithHttp().http_resources()}
    assert call(OPERATOR).json() == {"items": FakeSetup().resources()}  # without kind: still tcp


# --- the taken addresses: a second device at one connection needs an address of its own ----------


def test_the_route_gives_the_taken_addresses_of_a_connection():
    answer = call(OPERATOR, f"{URL}?taken=gx").json()
    assert answer == {"items": [{"address": "225", "id": "shunt", "title": "gx"}]}


def test_the_taken_addresses_of_every_kind_of_connection_with_the_device_named(tmp_path):
    service = service_of(tmp_path)
    service.configured = lambda: [
        {
            "id": "shunt",
            "title": "Batteriewächter",
            "connection": {"resource": "gx", "address": 225},
        },
        {"id": "mppt", "connection": {"resource": "gx", "address": "226"}},
        {"id": "sgi", "connection": {"resource": "port", "address": 1}},
        {"id": "meter", "connection": {"resource": "gx", "address": ""}},  # none
        {"id": "twice", "connection": {"resource": "gx", "address": " 225 "}},  # the first holds it
        {"id": "loose"},
    ]
    assert service.taken_addresses("gx") == [
        {"address": "225", "id": "shunt", "title": "Batteriewächter"},
        {"address": "226", "id": "mppt", "title": "mppt"},
    ]
    assert service.taken_addresses("port") == [{"address": "1", "id": "sgi", "title": "sgi"}]
    assert service.taken_addresses("nowhere") == []


# --- the multicast resources: a second meter on the same group and port uses the one that is there --


def test_only_multicast_resources_are_listed():
    mc = {"id": "multicast_9522", "kind": "multicast", "group": "239.12.255.254", "port": 9522}
    service = service_of(Path(tempfile.mkdtemp()), lambda: [BUS, mc])
    assert service.multicast_resources() == [
        {"id": "multicast_9522", "group": "239.12.255.254", "port": 9522, "interface": ""}
    ]


def test_the_route_lists_the_multicast_resources_with_kind_multicast():
    class WithMulticast(FakeSetup):
        def multicast_resources(self):
            return [{"id": "m", "group": "239.12.255.254", "port": 9522, "interface": ""}]

    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(
        FakeProvider(), translator, auth=FakeGate(), setup=WithMulticast(), language=lambda: "de"
    )
    headers = {"Authorization": f"Bearer {OPERATOR}"}
    answer = asyncio.run(request(app, URL + "?kind=multicast", method="GET", headers=headers))
    assert answer.json() == {"items": WithMulticast().multicast_resources()}
