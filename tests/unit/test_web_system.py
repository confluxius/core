"""The system routes of the status API (phase 8c-2), against a fake tool service."""

import asyncio
import json
from pathlib import Path

import pytest
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.system_tools import ToolError
from confluxius.web.api import create_app

PORTS = "/api/v1/system/ports"
LISTEN = "/api/v1/system/listen"
SYSTEM = "/api/v1/system"


class FakeTools:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    async def ports(self):
        return [{"device": "/dev/ttyUSB0", "busy": None}]

    async def listen(self, device, seconds):
        self.calls.append((device, seconds))
        if self.error:
            raise self.error
        return {"device": device, "found": None, "tried": []}


class FakeMetrics:
    def __init__(self, **values):
        self.values = {"cpu_percent": 12.5, "temperature_c": 47.2, "uptime_seconds": 5.0} | values

    async def read(self):
        return self.values


def call(tools, method, path, token=OPERATOR, body=None, gate=None, metrics=None, geocoder=None):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(
        FakeProvider(),
        translator,
        auth=gate if gate is not None else FakeGate(),
        system=tools,
        metrics=metrics,
        geocoder=geocoder,
    )
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, path, method=method, headers=headers, json=body))


def test_ports_lists_the_ports():
    reply = call(FakeTools(), "GET", PORTS)
    assert reply.status_code == 200
    assert reply.json() == {"ports": [{"device": "/dev/ttyUSB0", "busy": None}]}


def test_listen_returns_the_result_and_passes_seconds():
    tools = FakeTools()
    reply = call(tools, "POST", LISTEN, body={"device": "/dev/ttyUSB0", "seconds": 5})
    assert reply.status_code == 200 and reply.json()["device"] == "/dev/ttyUSB0"
    assert tools.calls == [("/dev/ttyUSB0", 5)]
    call(tools, "POST", LISTEN, body={"device": "/dev/ttyUSB0"})
    assert tools.calls[-1] == ("/dev/ttyUSB0", None)


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("port_configured", 409),
        ("listen_busy", 409),
        ("unknown_port", 422),
        ("port_denied", 422),
        ("invalid_parameter", 422),
        ("resource_unavailable", 503),
        ("timeout", 504),
    ],
)
def test_tool_errors_map_to_statuses(code, status):
    reply = call(FakeTools(ToolError(code)), "POST", LISTEN, body={"device": "d"})
    assert reply.status_code == status and reply.json()["error"]["code"] == code


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"device": ""},
        {"device": 5},
        {"device": "d", "seconds": "x"},
        {"device": "d", "seconds": True},
        [1],
        "text",
    ],
)
def test_malformed_listen_bodies(body):
    tools = FakeTools()
    reply = call(tools, "POST", LISTEN, body=body)
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_parameter"
    assert tools.calls == []


def test_without_service_both_are_503():
    assert call(None, "GET", PORTS).json()["error"]["code"] == "tools_unavailable"
    assert call(None, "POST", LISTEN, body={"device": "d"}).status_code == 503


@pytest.mark.parametrize(("method", "path"), [("GET", PORTS), ("POST", LISTEN)])
def test_only_an_operator_gets_through(method, path):
    tools = FakeTools()
    body = {"device": "d"}
    assert call(tools, method, path, None, body).status_code == 401
    assert call(tools, method, path, "cx_bogus", body).status_code == 401
    assert call(tools, method, path, VIEWER, body).status_code == 403
    assert tools.calls == []
    assert call(tools, method, path, OPERATOR, body).status_code == 200


def test_without_users_the_tools_are_unauthorized():
    tools = FakeTools()
    open_gate = FakeGate(enforcing=False)
    reply = call(tools, "GET", PORTS, None, gate=open_gate)
    assert reply.status_code == 401 and reply.json()["error"]["code"] == "unauthorized"
    reply = call(tools, "POST", LISTEN, None, {"device": "d"}, gate=open_gate)
    assert reply.status_code == 401 and tools.calls == []


def test_tool_error_texts_exist_in_both_languages():
    for language in ("de", "en"):
        data = json.loads((Path(CORE_LOCALES) / f"{language}.json").read_text(encoding="utf-8"))
        for code in (
            "port_configured",
            "listen_busy",
            "unknown_port",
            "resource_unavailable",
            "timeout",
            "tools_unavailable",
        ):
            assert f"api.error.{code}" in data, (language, code)


def test_deeply_nested_body_is_invalid_parameter_not_500():
    import httpx

    async def go():
        transport = httpx.ASGITransport(
            app=create_app(FakeProvider(), Translator(), auth=FakeGate(), system=FakeTools()),
            client=("127.0.0.1", 50000),
        )
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8470") as c:
            return await c.post(
                LISTEN,
                content="[" * 100000,
                headers={"Host": "127.0.0.1:8470", "Authorization": f"Bearer {OPERATOR}"},
            )

    reply = asyncio.run(go())
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_parameter"


def test_listen_busy_has_its_own_code_and_text():
    reply = call(FakeTools(ToolError("listen_busy")), "POST", LISTEN, body={"device": "d"})
    assert reply.status_code == 409 and reply.json()["error"]["code"] == "listen_busy"
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    assert "listen" in translator.translate("core.api.error.listen_busy", "x").lower()


def duplicate_keys(text):
    seen, duplicates = set(), []

    def hook(pairs):
        for key, _ in pairs:
            if key in seen:
                duplicates.append(key)
            seen.add(key)
        return dict(pairs)

    json.loads(text, object_pairs_hook=hook)
    return duplicates


def test_locale_files_have_no_duplicate_keys():
    for language in ("de", "en"):
        text = (Path(CORE_LOCALES) / f"{language}.json").read_text(encoding="utf-8")
        assert duplicate_keys(text) == [], language


def test_system_returns_the_reading_for_a_viewer():
    metrics = FakeMetrics()
    reply = call(None, "GET", SYSTEM, VIEWER, metrics=metrics)
    assert reply.status_code == 200
    assert reply.json() == metrics.values


def test_system_returns_null_values_as_json_null():
    reply = call(None, "GET", SYSTEM, VIEWER, metrics=FakeMetrics(temperature_c=None))
    assert reply.status_code == 200
    assert reply.json()["temperature_c"] is None
    assert reply.json()["cpu_percent"] == 12.5


def test_system_needs_a_login():
    assert call(None, "GET", SYSTEM, None, metrics=FakeMetrics()).status_code == 401
    assert call(None, "GET", SYSTEM, "cx_bogus", metrics=FakeMetrics()).status_code == 401
    reply = call(None, "GET", SYSTEM, None, metrics=FakeMetrics(), gate=FakeGate(enforcing=False))
    assert reply.status_code == 401


def test_system_without_the_service_is_503():
    reply = call(None, "GET", SYSTEM, VIEWER, metrics=None)
    assert reply.status_code == 503 and reply.json()["error"]["code"] == "tools_unavailable"


GEOCODE = "/api/v1/system/geocode"
PLACES = [
    {"name": "Köln, Nordrhein-Westfalen, Deutschland", "latitude": 50.9384, "longitude": 6.96}
]


class FakeGeocoder:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    async def search(self, query, language):
        self.calls.append((query, language))
        if self.error:
            raise self.error
        return PLACES


def test_geocode_returns_the_items():
    geocoder = FakeGeocoder()
    reply = call(None, "POST", GEOCODE, body={"query": "Köln", "language": "de"}, geocoder=geocoder)
    assert reply.status_code == 200
    assert reply.json() == {"items": PLACES}
    assert geocoder.calls == [("Köln", "de")]


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("geocode_unreachable", 503),
        ("geocode_no_results", 404),
        ("geocode_rate_limited", 429),
        ("invalid_parameter", 422),
    ],
)
def test_geocode_maps_the_errors(code, status):
    reply = call(
        None,
        "POST",
        GEOCODE,
        body={"query": "Köln", "language": "de"},
        geocoder=FakeGeocoder(ToolError(code)),
    )
    assert reply.status_code == status and reply.json()["error"]["code"] == code


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"query": "Köln"},
        {"language": "de"},
        {"query": 5, "language": "de"},
        {"query": "K", "language": 1},
        [1],
        "x",
    ],
)
def test_geocode_needs_a_body_with_text_and_language(body):
    geocoder = FakeGeocoder()
    reply = call(None, "POST", GEOCODE, body=body, geocoder=geocoder)
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_parameter"
    assert geocoder.calls == []


def test_geocode_is_for_operators():
    geocoder = FakeGeocoder()
    body = {"query": "Köln", "language": "de"}
    assert call(None, "POST", GEOCODE, None, body, geocoder=geocoder).status_code == 401
    assert call(None, "POST", GEOCODE, "cx_bogus", body, geocoder=geocoder).status_code == 401
    assert call(None, "POST", GEOCODE, VIEWER, body, geocoder=geocoder).status_code == 403
    assert geocoder.calls == []
    assert call(None, "POST", GEOCODE, OPERATOR, body, geocoder=geocoder).status_code == 200


def test_geocode_without_a_service_is_unavailable():
    reply = call(None, "POST", GEOCODE, body={"query": "Köln", "language": "de"})
    assert reply.status_code == 503 and reply.json()["error"]["code"] == "tools_unavailable"


def test_geocode_error_texts_exist_in_both_languages():
    for language in ("de", "en"):
        data = json.loads((Path(CORE_LOCALES) / f"{language}.json").read_text(encoding="utf-8"))
        for code in ("geocode_unreachable", "geocode_no_results", "geocode_rate_limited"):
            assert f"api.error.{code}" in data, (language, code)
