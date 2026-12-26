"""The configuration routes of the status API (phase 10a), against a fake service."""

import asyncio
from dataclasses import dataclass, field

import pytest
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.config_service import Issue, MasterData, Section, WriteResult
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app

MASTER = "/api/v1/config/master"
VALUES = {
    "name": "Mein Haus",
    "language": "de",
    "location": {"latitude": 51.2, "longitude": 6.8, "timezone": "Europe/Berlin"},
}


@dataclass
class FakeService:
    result: WriteResult = field(default_factory=lambda: WriteResult(True, None, 3, True))
    written: list = field(default_factory=list)

    async def read(self):
        return MasterData(
            2,
            False,
            {
                "name": Section("Mein Haus", "version", True),
                "language": Section("de", "yaml", False),
                "location": Section({"latitude": None}, "default", True),
            },
        )

    async def write(self, base, values):
        self.written.append((base, values))
        return self.result

    def timezones(self):
        return ["Europe/Berlin", "UTC"]


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


def call(translator, service, method, path, *, token=OPERATOR, json=None):
    app = create_app(FakeProvider(), translator, auth=FakeGate(), config=service)
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, path, method=method, headers=headers, json=json))


def test_read_returns_sections_with_source_and_editable(translator):
    reply = call(translator, FakeService(), "GET", MASTER, token=VIEWER)
    assert reply.status_code == 200
    assert reply.json() == {
        "revision": 2,
        "restart_required": False,
        "sections": {
            "name": {"value": "Mein Haus", "source": "version", "editable": True},
            "language": {"value": "de", "source": "yaml", "editable": False},
            "location": {"value": {"latitude": None}, "source": "default", "editable": True},
        },
    }


def test_timezones_are_listed_for_a_viewer(translator):
    reply = call(translator, FakeService(), "GET", "/api/v1/config/timezones", token=VIEWER)
    assert reply.json() == {"items": ["Europe/Berlin", "UTC"]}


def test_write_needs_the_operator_role_and_a_login(translator):
    body = {"base_revision": 2, "values": VALUES}
    service = FakeService()
    assert call(translator, service, "PUT", MASTER, token=VIEWER, json=body).status_code == 403
    assert call(translator, service, "PUT", MASTER, token=None, json=body).status_code == 401
    assert service.written == []


def test_write_passes_a_complete_location_to_the_service(translator):
    service = FakeService()
    reply = call(translator, service, "PUT", MASTER, json={"base_revision": 2, "values": VALUES})
    assert reply.status_code == 200
    assert reply.json() == {"ok": True, "revision": 3, "restart_required": True}
    base, values = service.written[0]
    assert base == 2
    assert values["location"] == {
        "latitude": 51.2,
        "longitude": 6.8,
        "elevation": 0,
        "timezone": "Europe/Berlin",
    }


@pytest.mark.parametrize("order", [["shelly", "meter"], []])
def test_the_order_of_the_device_list_alone_is_a_change(translator, order):
    service = FakeService()
    body = {"base_revision": 2, "values": {"device_order": order}}
    assert call(translator, service, "PUT", MASTER, json=body).status_code == 200
    assert service.written == [(2, {"device_order": order})]


def test_stale_write_is_409_with_the_active_revision(translator):
    service = FakeService(WriteResult(False, "stale_revision", None, False, active=5))
    reply = call(translator, service, "PUT", MASTER, json={"base_revision": 2, "values": VALUES})
    assert reply.status_code == 409
    error = reply.json()["error"]
    assert (error["code"], error["params"]) == ("stale_revision", {"active": 5})
    assert "5" in error["message"]


def test_yaml_owned_section_is_409(translator):
    service = FakeService(WriteResult(False, "section_owned_by_yaml"))
    reply = call(translator, service, "PUT", MASTER, json={"base_revision": 2, "values": VALUES})
    assert (reply.status_code, reply.json()["error"]["code"]) == (409, "section_owned_by_yaml")


def test_invalid_write_lists_the_issues(translator):
    issue = Issue(("location", "timezone"), "timezone_unknown", {}, "Text", "Hinweis")
    service = FakeService(WriteResult(False, "invalid", issues=(issue,)))
    reply = call(translator, service, "PUT", MASTER, json={"base_revision": 2, "values": VALUES})
    assert reply.status_code == 422
    assert reply.json()["issues"] == [
        {
            "path": ["location", "timezone"],
            "code": "timezone_unknown",
            "params": {},
            "message": "Text",
            "hint": "Hinweis",
        }
    ]


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {"values": VALUES, "extra": 1},
        {"base_revision": "2", "values": VALUES},
        {"base_revision": True, "values": VALUES},
        {"base_revision": -1, "values": VALUES},
        {"base_revision": 2},
        {"base_revision": 2, "values": {}},
        {"base_revision": 2, "values": {"unknown": 1}},
        {"base_revision": 2, "values": {"name": 5}},
        {"base_revision": 2, "values": {"name": "x" * 81}},
        {"base_revision": 2, "values": {"language": "fr"}},
        {"base_revision": 2, "values": {"location": []}},
        {"base_revision": 2, "values": {"location": {"latitude": "51"}}},
        {"base_revision": 2, "values": {"location": {"latitude": True}}},
        {"base_revision": 2, "values": {"location": {"other": 1}}},
        {"base_revision": 2, "values": {"location": {"timezone": 3}}},
        {"base_revision": 2, "values": {"device_order": "meter"}},
        {"base_revision": 2, "values": {"device_order": ["meter", 1]}},
        {"base_revision": 2, "values": {"device_order": ["meter", "meter"]}},
        {"base_revision": 2, "values": {"device_order": [["meter"]]}},
        {"base_revision": 2, "values": {"device_order": [""]}},
        {"base_revision": 2, "values": {"device_order": ["Meter"]}},
        {"base_revision": 2, "values": {"device_order": ["meter\n"]}},
        {"base_revision": 2, "values": {"device_order": [f"kind{n}" for n in range(257)]}},
    ],
)
def test_malformed_bodies_are_422_and_never_reach_the_service(translator, body):
    service = FakeService()
    reply = call(translator, service, "PUT", MASTER, json=body)
    assert (reply.status_code, reply.json()["error"]["code"]) == (422, "invalid_parameter")
    assert service.written == []


def test_without_a_service_the_routes_answer_503(translator):
    for method, path in (("GET", MASTER), ("GET", "/api/v1/config/timezones")):
        reply = call(translator, None, method, path)
        assert (reply.status_code, reply.json()["error"]["code"]) == (503, "config_unavailable")


def test_unparsable_body_is_422(translator):
    app = create_app(FakeProvider(), translator, auth=FakeGate(), config=FakeService())
    reply = asyncio.run(
        request(app, MASTER, method="PUT", headers={"Authorization": f"Bearer {OPERATOR}"})
    )
    assert reply.status_code == 422
