"""The API of the export targets against a fake integration service."""

import asyncio

import pytest
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.integration_service import ChangeResult
from confluxius.web.api import create_app

LIST = "/api/v1/exports"
SAVE = "/api/v1/exports/selection"
PATCH = "/api/v1/integrations/netz"
ITEM = {
    "id": "ziel",
    "plugin": "mqtt_export",
    "title": "Keller",
    "editable": True,
    "selection": {"new_devices": True, "devices": {"meter:A1": ["power"]}},
    "file_filter": False,
}
TARGETS = {"ziel": {"new_devices": False, "devices": {"meter:A1": "all", "meter:B2": ["p"]}}}


class FakeExports:
    def __init__(self, result=None):
        self.result = result or ChangeResult(True, None, revision=5)
        self.calls = []

    async def exports(self):
        return 4, [dict(ITEM)]

    async def set_exports(self, base, targets):
        self.calls.append(("set", base, targets))
        return self.result

    async def update(self, base, integration_id, changes):
        self.calls.append(("update", base, integration_id, changes))
        return self.result

    async def editable_ids(self):
        return set()


def call(service, url, method="GET", body=None, token=OPERATOR):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(FakeProvider(), translator, auth=FakeGate(), integration_api=service)
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    extra = {} if body is None else {"json": body}
    return asyncio.run(request(app, url, method=method, headers=headers, **extra))


def save(service, targets=TARGETS, **options):
    return call(service, SAVE, "PUT", {"base_revision": 4, "targets": targets}, **options)


def change(service, targets):
    body = {"base_revision": 4, "changes": {"exports": targets}}
    return call(service, PATCH, "PATCH", body)


def test_the_targets_are_listed_with_the_active_revision():
    reply = call(FakeExports(), LIST, token=VIEWER)
    assert reply.status_code == 200
    assert reply.json() == {"revision": 4, "items": [ITEM]}


def test_the_selection_of_several_targets_is_saved():
    service = FakeExports()
    reply = save(service)
    assert reply.status_code == 200
    assert reply.json() == {"ok": True, "revision": 5, "restart_required": False}
    assert service.calls == [("set", 4, TARGETS)]


def test_a_device_change_takes_its_exports_along():
    service = FakeExports()
    assert change(service, TARGETS).status_code == 200
    assert service.calls == [("update", 4, "netz", {"exports": TARGETS})]


@pytest.mark.parametrize(
    "targets",
    [
        "ziel",
        {},
        {"": {"new_devices": True}},
        {"ziel": "all"},
        {"ziel": {}},
        {"ziel": {"switch": True}},
        {"ziel": {"new_devices": "yes"}},
        {"ziel": {"devices": {}}},
        {"ziel": {"devices": {"meter:A1": "All"}}},
        {"ziel": {"devices": {"meter:A1": ["p", "p"]}}},
        {"ziel": {"new_devices": True, "devices": None}},
    ],
)
def test_a_wrong_shape_never_reaches_the_service(targets):
    service = FakeExports()
    for reply, name in (
        (save(service, targets), "targets"),
        (change(service, targets), "changes.exports"),
    ):
        assert reply.status_code == 422
        assert reply.json()["error"]["code"] == "invalid_parameter"
        assert reply.json()["error"]["params"]["name"] == name
    assert service.calls == []


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {"targets": TARGETS},
        {"base_revision": 4},
        {"base_revision": 4, "targets": TARGETS, "x": 1},
    ],
)
def test_a_wrong_body_is_refused(body):
    service = FakeExports()
    reply = call(service, SAVE, "PUT", body if body is not None else "text")
    assert reply.status_code == 422 and service.calls == []


@pytest.mark.parametrize(
    ("result", "status"),
    [
        (ChangeResult(False, "stale_revision", active=6), 409),
        (ChangeResult(False, "from_yaml"), 409),
        (ChangeResult(False, "not_found"), 404),
        (ChangeResult(False, "invalid"), 422),
        (ChangeResult(False, "invalid_parameter", field="targets.ziel"), 422),
    ],
)
def test_refusals_have_their_status(result, status):
    reply = save(FakeExports(result))
    assert (reply.status_code, reply.json()["error"]["code"]) == (status, result.code)


def test_rights():
    service = FakeExports()
    assert call(service, LIST, token=None).status_code == 401
    assert save(service, token=None).status_code == 401
    assert save(service, token=VIEWER).status_code == 403
    assert service.calls == []


def test_without_a_service_the_api_says_so():
    for reply in (call(None, LIST), save(None)):
        assert reply.status_code == 503
        assert reply.json()["error"]["code"] == "config_unavailable"
