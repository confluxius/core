"""The setup routes of the status API (phase 10b), against a fake setup service."""

import asyncio

import pytest
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.core.tool_errors import ToolError
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app

PLUGINS = "/api/v1/setup/plugins"
TEST = "/api/v1/setup/test"


class FakeSetup:
    def __init__(self, error=None):
        self.error = error
        self.drafts = []
        self.languages = []
        self.languages = []
        self.kinds = []

    def plugins(self, language, kind=""):
        self.languages.append(language)
        self.kinds.append(kind)
        return [{"id": "meter", "name": "Meters", "form": [], "suggested_roles": {}}]

    async def broker_test(self, draft):
        return {"ok": True, "problem": None, "asked": await self.test(draft) and draft}

    async def broker_topics(self, draft):
        await self.test(draft)
        return {"ok": True, "problem": None, "topics": [], "truncated": False}

    async def multicast_listen(self, draft):
        await self.test(draft)
        return {"items": [], "heard": 0, "truncated": False}

    async def test(self, draft, language="en"):
        self.drafts.append(draft)
        self.languages.append(language)
        if self.error:
            raise self.error
        return {"ok": True, "state": "ok", "entities": []}


def call(setup, method, path, token=OPERATOR, body=None, language="de"):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(
        FakeProvider(), translator, auth=FakeGate(), setup=setup, language=lambda: language
    )
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, path, method=method, headers=headers, json=body))


BROKER_ROUTES = ["/api/v1/setup/broker/test", "/api/v1/setup/broker/listen"]


@pytest.mark.parametrize("path", BROKER_ROUTES)
def test_the_broker_routes_are_for_the_operator(path):
    setup = FakeSetup()
    assert call(setup, "POST", path, token=VIEWER, body={}).status_code == 403
    assert call(setup, "POST", path, token=None, body={}).status_code == 401
    assert setup.drafts == []
    assert call(setup, "POST", path, body={"filter": "#"}).status_code == 200
    assert setup.drafts == [{"filter": "#"}]


@pytest.mark.parametrize("path", BROKER_ROUTES)
def test_the_broker_routes_refuse_what_is_no_object(path):
    assert call(FakeSetup(), "POST", path, body=[1]).status_code == 422


@pytest.mark.parametrize(
    ("code", "status"), [("invalid_filter", 422), ("not_found", 404), ("setup_busy", 409)]
)
def test_a_refused_listening_has_its_status(code, status):
    setup = FakeSetup(error=ToolError(code))
    reply = call(setup, "POST", BROKER_ROUTES[1], body={})
    assert (reply.status_code, reply.json()["error"]["code"]) == (status, code)


MULTICAST_LISTEN = "/api/v1/setup/multicast/listen"


def test_the_multicast_listen_route_is_for_the_operator():
    setup = FakeSetup()
    body = {"plugin": "sma_energy_meter"}
    assert call(setup, "POST", MULTICAST_LISTEN, token=VIEWER, body=body).status_code == 403
    assert call(setup, "POST", MULTICAST_LISTEN, token=None, body=body).status_code == 401
    assert setup.drafts == []
    reply = call(setup, "POST", MULTICAST_LISTEN, body=body)
    assert (reply.status_code, reply.json()) == (200, {"items": [], "heard": 0, "truncated": False})
    assert setup.drafts == [body]
    assert call(setup, "POST", MULTICAST_LISTEN, body=[1]).status_code == 422


def test_a_refused_multicast_listening_has_its_status():
    reply = call(FakeSetup(error=ToolError("setup_busy")), "POST", MULTICAST_LISTEN, body={})
    assert (reply.status_code, reply.json()["error"]["code"]) == (409, "setup_busy")


def test_plugins_are_listed_in_the_platform_language():
    setup = FakeSetup()
    reply = call(setup, "GET", PLUGINS, token=VIEWER)
    assert reply.status_code == 200 and reply.json()["items"][0]["id"] == "meter"
    assert setup.languages == ["de"]


def test_the_exports_are_asked_for_by_their_kind():
    setup = FakeSetup()
    assert call(setup, "GET", PLUGINS, token=VIEWER).status_code == 200
    assert call(setup, "GET", PLUGINS + "?kind=export", token=VIEWER).status_code == 200
    assert setup.kinds == ["", "export"]
    reply = call(setup, "GET", PLUGINS + "?kind=foo", token=VIEWER)
    assert reply.status_code == 422
    assert reply.json()["error"]["params"]["name"] == "kind"
    assert setup.kinds == ["", "export"]


def test_rights_per_route():
    setup = FakeSetup()
    assert call(setup, "GET", PLUGINS, token=None).status_code == 401
    assert call(setup, "POST", TEST, token=None, body={}).status_code == 401
    assert call(setup, "POST", TEST, token=VIEWER, body={}).status_code == 403
    assert call(setup, "GET", PLUGINS, token=VIEWER).status_code == 200
    assert setup.drafts == []


def test_test_passes_the_draft_on():
    setup = FakeSetup()
    reply = call(setup, "POST", TEST, body={"plugin": "meter"})
    assert reply.status_code == 200 and reply.json()["ok"] is True
    assert setup.drafts == [{"plugin": "meter"}]
    assert setup.languages == ["de"]  # the values come back named in the language of the user


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("setup_busy", 409),
        ("port_busy", 409),
        ("unknown_port", 422),
        ("port_denied", 422),
        ("unknown_plugin", 422),
        ("invalid_parameter", 422),
        ("test_failed", 502),
        ("timeout", 504),
        ("setup_unavailable", 503),
    ],
)
def test_refusals_have_their_status(code, status):
    reply = call(FakeSetup(ToolError(code)), "POST", TEST, body={})
    assert reply.status_code == status
    assert reply.json()["error"]["code"] == code
    assert reply.json()["error"]["message"] != code  # translated


@pytest.mark.parametrize("body", [[], "x", 3, None])
def test_wrong_form_is_422(body):
    reply = call(FakeSetup(), "POST", TEST, body=body)
    assert reply.status_code == 422


def test_without_a_service_the_routes_are_503():
    assert call(None, "GET", PLUGINS, token=VIEWER).status_code == 503
    assert call(None, "POST", TEST, body={}).status_code == 503


CHECK = "/api/v1/setup/check"
CATALOG = "/api/v1/setup/catalog"


class FakeEditor:
    def __init__(self, error=None):
        self.error = error
        self.asked = []

    def catalog(self):
        return {"measurement_classes": [], "units": ["W"]}

    async def check(self, plugin, instance, settings, language):
        self.asked.append((plugin, instance, settings, language))
        if self.error:
            raise self.error
        return {"revision": 3, "uids": {}, "findings": [], "previews": {}}


def edit_call(editor, method, path, token=OPERATOR, body=None):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(
        FakeProvider(), translator, auth=FakeGate(), editor=editor, language=lambda: "de"
    )
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, path, method=method, headers=headers, json=body))


DRAFT = {"plugin": "computed", "id": "calc", "settings": {"values": []}}


def test_the_catalog_is_for_every_viewer():
    reply = edit_call(FakeEditor(), "GET", CATALOG, token=VIEWER)

    assert reply.status_code == 200 and reply.json()["units"] == ["W"]


def test_a_check_passes_the_draft_on_in_the_platform_language():
    editor = FakeEditor()

    reply = edit_call(editor, "POST", CHECK, body=DRAFT)

    assert reply.status_code == 200 and reply.json()["revision"] == 3
    assert editor.asked == [("computed", "calc", {"values": []}, "de")]


def test_a_check_needs_the_operator():
    editor = FakeEditor()

    assert edit_call(editor, "POST", CHECK, token=None, body=DRAFT).status_code == 401
    assert edit_call(editor, "POST", CHECK, token=VIEWER, body=DRAFT).status_code == 403
    assert editor.asked == []


@pytest.mark.parametrize(
    "body",
    [
        [],
        {},
        {**DRAFT, "more": 1},
        {**DRAFT, "id": ""},
        {**DRAFT, "id": "x" * 301},
        {**DRAFT, "id": 3},
        {**DRAFT, "plugin": None},
        {**DRAFT, "settings": []},
    ],
)
def test_a_check_of_another_form_is_422(body):
    editor = FakeEditor()

    reply = edit_call(editor, "POST", CHECK, body=body)

    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_parameter"
    assert editor.asked == []


@pytest.mark.parametrize(
    ("code", "status"),
    [("unknown_plugin", 422), ("from_yaml", 409), ("id_taken", 409), ("not_available", 503)],
)
def test_check_refusals_have_their_status(code, status):
    reply = edit_call(FakeEditor(ToolError(code)), "POST", CHECK, body=DRAFT)

    assert reply.status_code == status and reply.json()["error"]["code"] == code
    assert reply.json()["error"]["message"] != f"core.api.error.{code}"


def test_without_an_editor_the_routes_are_503():
    assert edit_call(None, "GET", CATALOG, token=VIEWER).status_code == 503
    assert edit_call(None, "POST", CHECK, body=DRAFT).status_code == 503
