"""POST /api/v1/integrations against a fake integration service."""

import asyncio
from dataclasses import replace

import pytest
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.config_service import Issue
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.integration_service import AddResult
from confluxius.version_changes import ChangeResult
from confluxius.web.api import create_app
from confluxius.web.provider import IntegrationInfo

URL = "/api/v1/integrations"
GOOD = {
    "base_revision": None,
    "integration": {
        "id": "netz",
        "plugin": "meter",
        "settings": {"format": "sml"},
        "connection": {"resource": "ir"},
    },
    "resource": {"id": "ir", "kind": "serial_stream", "device": "/dev/ttyUSB0"},
}


class FakeAdd:
    def __init__(self, result=None):
        self.result = result or AddResult(True, None, "running", 3, False)
        self.calls = []

    async def add(self, base, integration, resource):
        self.calls.append((base, integration, resource))
        return self.result


def call(service, body=GOOD, token=OPERATOR):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(FakeProvider(), translator, auth=FakeGate(), integration_api=service)
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, URL, method="POST", headers=headers, json=body))


def test_created_is_201_with_state_and_revision():
    service = FakeAdd()
    reply = call(service)
    assert reply.status_code == 201
    assert reply.json() == {
        "ok": True,
        "state": "running",
        "revision": 3,
        "restart_required": False,
    }
    base, integration, resource = service.calls[0]
    assert base is None and integration["id"] == "netz" and resource["device"] == "/dev/ttyUSB0"


def test_rights():
    service = FakeAdd()
    assert call(service, token=None).status_code == 401
    assert call(service, token=VIEWER).status_code == 403
    assert service.calls == []


@pytest.mark.parametrize(
    ("result", "status", "code"),
    [
        (AddResult(False, "stale_revision", active=4), 409, "stale_revision"),
        (AddResult(False, "id_taken"), 409, "id_taken"),
        (AddResult(False, "resource_busy"), 409, "resource_busy"),
        (AddResult(False, "invalid"), 422, "invalid"),
        (AddResult(False, "start_failed", rolled_back=True), 502, "start_failed"),
        (AddResult(False, "resource_unavailable", rolled_back=True), 502, "resource_unavailable"),
        (AddResult(False, "not_available"), 503, "not_available"),
    ],
)
def test_failures_have_their_status(result, status, code):
    reply = call(FakeAdd(result))
    assert reply.status_code == status
    assert reply.json()["error"]["code"] == code
    assert reply.json()["error"]["message"] != code


def test_stale_revision_names_the_active_one():
    reply = call(FakeAdd(AddResult(False, "stale_revision", active=4)))
    assert reply.json()["error"]["params"] == {"active": 4}


def test_rollback_names_the_cause_and_says_so():
    reply = call(FakeAdd(AddResult(False, "start_failed", rolled_back=True)))
    assert reply.json()["error"]["params"]["cause"] == "start_failed"
    assert reply.json()["rolled_back"] is True


def test_invalid_carries_the_issues():
    issue = Issue(("integrations", 0, "id"), "duplicate_id", {}, "msg", "hint")
    reply = call(FakeAdd(AddResult(False, "invalid", issues=(issue,))))
    assert reply.json()["issues"] == [
        {
            "path": ["integrations", 0, "id"],
            "code": "duplicate_id",
            "params": {},
            "message": "msg",
            "hint": "hint",
        }
    ]


@pytest.mark.parametrize(
    "body",
    [
        [],
        None,
        {},
        {**GOOD, "extra": 1},
        {**GOOD, "base_revision": -1},
        {**GOOD, "base_revision": True},
        {**GOOD, "integration": "x"},
        {**GOOD, "integration": {**GOOD["integration"], "id": ""}},
        {**GOOD, "integration": {**GOOD["integration"], "plugin": 3}},
        {**GOOD, "integration": {**GOOD["integration"], "settings": []}},
        {**GOOD, "integration": {**GOOD["integration"], "connection": {}}},
        {**GOOD, "integration": {**GOOD["integration"], "unknown": 1}},
        {**GOOD, "resource": {"id": "ir", "kind": "serial_stream"}},
        {**GOOD, "resource": {**GOOD["resource"], "host": "x"}},
    ],
)
def test_wrong_form_is_422_and_calls_nothing(body):
    service = FakeAdd()
    reply = call(service, body=body)
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_parameter"
    assert service.calls == []


def test_resource_is_optional():
    service = FakeAdd()
    body = {k: v for k, v in GOOD.items() if k != "resource"}
    assert call(service, body=body).status_code == 201
    assert service.calls[0][2] is None


def test_without_a_service_it_is_503():
    assert call(None).status_code == 503


def test_response_never_contains_secrets():
    secret = "hunter2-geheim"
    body = {**GOOD, "integration": {**GOOD["integration"], "settings": {"password": secret}}}
    for result in (
        AddResult(True, None, "running", 3, False),
        AddResult(False, "invalid"),
        AddResult(False, "start_failed", rolled_back=True),
    ):
        assert secret not in call(FakeAdd(result), body=body).text


# --- remove and change --------------------------------------------------------------------------

ONE = f"{URL}/netz"


class FakeChange(FakeAdd):
    def __init__(self, result=None, editable=("netz",)):
        super().__init__()
        self.change = result or ChangeResult(True, None, "running", 4, False)
        self.editable = set(editable)

    async def remove(self, base, integration_id):
        self.calls.append(("remove", base, integration_id))
        return self.change

    async def update(self, base, integration_id, changes):
        self.calls.append(("update", base, integration_id, changes))
        return self.change

    async def editable_ids(self):
        return set(self.editable)


def send(service, method, body, token=OPERATOR, url=ONE):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(FakeProvider(), translator, auth=FakeGate(), integration_api=service)
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, url, method=method, headers=headers, json=body))


def test_delete_removes_with_the_base_revision():
    service = FakeChange()
    reply = send(service, "DELETE", {"base_revision": 3})
    assert reply.status_code == 200
    assert reply.json() == {
        "ok": True,
        "state": "running",
        "revision": 4,
        "restart_required": False,
    }
    assert service.calls == [("remove", 3, "netz")]


def test_patch_changes_with_the_base_revision():
    service = FakeChange()
    reply = send(service, "PATCH", {"base_revision": 3, "changes": {"address": "2"}})
    assert reply.status_code == 200
    assert service.calls == [("update", 3, "netz", {"address": "2"})]


def test_remove_and_change_need_the_operator():
    service = FakeChange()
    for method, body in (
        ("DELETE", {"base_revision": 1}),
        ("PATCH", {"base_revision": 1, "changes": {}}),
    ):
        assert send(service, method, body, token=None).status_code == 401
        assert send(service, method, body, token=VIEWER).status_code == 403
    assert service.calls == []


@pytest.mark.parametrize(
    ("result", "status", "code"),
    [
        (ChangeResult(False, "not_found"), 404, "not_found"),
        (ChangeResult(False, "from_yaml"), 409, "from_yaml"),
        (ChangeResult(False, "stale_revision", active=5), 409, "stale_revision"),
        (ChangeResult(False, "invalid"), 422, "invalid"),
        (ChangeResult(False, "not_changeable", field="plugin"), 422, "not_changeable"),
        (ChangeResult(False, "stop_failed", rolled_back=True), 502, "stop_failed"),
        (ChangeResult(False, "start_failed", rolled_back=True), 502, "start_failed"),
    ],
)
def test_remove_and_change_failures_have_their_status(result, status, code):
    for method, body in (
        ("DELETE", {"base_revision": 1}),
        ("PATCH", {"base_revision": 1, "changes": {"address": "2"}}),
    ):
        reply = send(FakeChange(result), method, body)
        assert reply.status_code == status
        assert reply.json()["error"]["code"] == code
        assert reply.json()["error"]["message"] != code
        assert reply.json()["rolled_back"] is bool(result.rolled_back)


def test_not_changeable_names_the_field():
    reply = send(
        FakeChange(ChangeResult(False, "not_changeable", field="plugin")),
        "PATCH",
        {"base_revision": 1, "changes": {"plugin": "x"}},
    )
    assert reply.json()["error"]["params"]["field"] == "plugin"


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        {"base_revision": -1},
        {"base_revision": True},
        {"base_revision": 1, "extra": 1},
    ],
)
def test_wrong_delete_form_is_422(body):
    service = FakeChange()
    assert send(service, "DELETE", body).status_code == 422
    assert service.calls == []


@pytest.mark.parametrize(
    "body",
    [
        None,
        {"base_revision": 1},
        {"base_revision": 1, "changes": []},
        {"base_revision": 1, "changes": {}},
        {"changes": {"address": "2"}, "base_revision": "x"},
    ],
)
def test_wrong_patch_form_is_422(body):
    service = FakeChange()
    assert send(service, "PATCH", body).status_code == 422
    assert service.calls == []


def info(name):
    return IntegrationInfo(
        id=name,
        plugin="meter",
        state="running",
        attempts=0,
        next_retry_in=None,
        problem=None,
        issues=(),
    )


def test_the_list_says_which_devices_the_user_can_change():
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    provider = FakeProvider(integration_infos=[info("netz"), info("aus_yaml")])
    app = create_app(provider, translator, auth=FakeGate(), integration_api=FakeChange())
    reply = asyncio.run(request(app, URL, headers={"Authorization": f"Bearer {VIEWER}"}))
    assert {i["id"]: i["editable"] for i in reply.json()["items"]} == {
        "netz": True,
        "aus_yaml": False,
    }


def test_get_one_gives_the_details_and_404_when_unknown():
    service = FakeChange()

    async def details(integration_id):
        return (
            None
            if integration_id == "nope"
            else {"id": integration_id, "plugin": "meter", "address": "3", "entities": {}}
        )

    service.details = details
    ok = send(service, "GET", None, token=VIEWER)
    assert ok.status_code == 200 and ok.json()["address"] == "3"
    missing = send(service, "GET", None, token=VIEWER, url=f"{URL}/nope")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"
    assert send(service, "GET", None, token=None).status_code == 401


# --- network devices and devices without a connection (phase 10d) -----------------------------

NETWORK = {
    "base_revision": None,
    "integration": {"id": "plug", "plugin": "shelly", "connection": {"resource": "plug_net"}},
    "resource": {
        "id": "plug_net",
        "kind": "http",
        "adapter": "http",
        "host": "192.168.1.30",
        "port": 80,
        "username": "admin",
        "password": "geheim",
    },
}


class Guard:
    def __init__(self, refuse=None):
        self.refuse = refuse
        self.calls = []

    async def __call__(self, plugin, resource):
        from confluxius.core.tool_errors import ToolError

        self.calls.append((plugin, dict(resource)))
        if self.refuse:
            raise ToolError(self.refuse)


def call_guarded(service, guard, body):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)

    class Setup:
        check_resource = staticmethod(guard)

        def plugins(self, language):
            return []

    app = create_app(
        FakeProvider(), translator, auth=FakeGate(), integration_api=service, setup=Setup()
    )
    headers = {"Authorization": f"Bearer {OPERATOR}"}
    return asyncio.run(request(app, URL, method="POST", headers=headers, json=body))


def test_a_network_resource_is_accepted_and_checked_before_it_is_added():
    service, guard = FakeAdd(), Guard()
    reply = call_guarded(service, guard, NETWORK)
    assert reply.status_code == 201
    assert guard.calls == [("shelly", NETWORK["resource"])]
    assert service.calls[0][2]["password"] == "geheim"


def test_an_address_outside_the_home_network_is_refused_and_nothing_is_added():
    service, guard = FakeAdd(), Guard(refuse="address_not_allowed")
    reply = call_guarded(service, guard, NETWORK)
    assert reply.status_code == 422
    assert reply.json()["error"]["code"] == "address_not_allowed"
    assert service.calls == []


TCP = {
    "base_revision": None,
    "integration": {
        "id": "dach",
        "plugin": "modbus_geraet",
        "connection": {"resource": "bus", "address": 1},
    },
    "resource": {
        "id": "bus",
        "kind": "tcp",
        "adapter": "modbus_tcp",
        "host": "192.168.1.5",
        "port": 502,
    },
}


def test_a_tcp_resource_is_checked_before_it_is_added():
    service, guard = FakeAdd(), Guard()
    assert call_guarded(service, guard, TCP).status_code == 201
    assert guard.calls == [("modbus_geraet", TCP["resource"])]
    assert service.calls[0][2]["host"] == "192.168.1.5"


def test_a_tcp_address_outside_the_home_network_is_refused_and_nothing_is_added():
    service, guard = FakeAdd(), Guard(refuse="address_not_allowed")
    reply = call_guarded(service, guard, TCP)
    assert reply.status_code == 422
    assert reply.json()["error"]["code"] == "address_not_allowed"
    assert service.calls == []


def test_a_serial_resource_is_not_sent_through_the_address_check():
    service, guard = FakeAdd(), Guard(refuse="address_not_allowed")
    assert call_guarded(service, guard, GOOD).status_code == 201
    assert guard.calls == []


@pytest.mark.parametrize(
    "changes",
    [
        {"extra": 1},
        {"host": ""},
        {"host": 5},
        {"port": "80"},
        {"port": True},
        {"password": 5},
        {"tls": "yes"},
        {"device": "/dev/ttyUSB0"},  # a network resource has no device
    ],
)
def test_a_malformed_network_resource_is_invalid(changes):
    body = {**NETWORK, "resource": {**NETWORK["resource"], **changes}}
    reply = call_guarded(FakeAdd(), Guard(), body)
    assert reply.status_code == 422
    assert reply.json()["error"]["code"] == "invalid_parameter"


def test_a_device_without_a_connection_is_accepted():
    body = {"base_revision": None, "integration": {"id": "wetter", "plugin": "openweathermap"}}
    service = FakeAdd()
    assert call(service, body).status_code == 201
    assert service.calls[0][2] is None and "connection" not in service.calls[0][1]


def test_a_serial_resource_still_needs_a_device():
    body = {**GOOD, "resource": {"id": "ir", "kind": "serial_stream"}}
    assert call(FakeAdd(), body).status_code == 422


def test_an_integration_may_carry_a_title():
    body = {**GOOD, "integration": {**GOOD["integration"], "title": "Wärmepumpe"}}
    service = FakeAdd()
    assert call(service, body).status_code == 201
    assert service.calls[0][1]["title"] == "Wärmepumpe"


@pytest.mark.parametrize("title", ["x" * 81, 5, ["a"]])
def test_a_title_too_long_or_not_text_is_invalid(title):
    body = {**GOOD, "integration": {**GOOD["integration"], "title": title}}
    assert call(FakeAdd(), body).status_code == 422


def test_the_list_says_why_a_computed_value_has_no_result():
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    broken = replace(
        info("calc"), plugin="computed", value_problems=(("both", "cycle"), ("x", "failed"))
    )
    provider = FakeProvider(integration_infos=[info("netz"), broken])
    app = create_app(provider, translator, auth=FakeGate(), language=lambda: "de")

    reply = asyncio.run(request(app, URL, headers={"Authorization": f"Bearer {VIEWER}"}))

    found = {i["id"]: i["value_problems"] for i in reply.json()["items"]}
    assert found["netz"] == []
    assert found["calc"][0] == {
        "point": "both",
        "code": "cycle",
        "message": translator.translate("core.computed.reason.cycle", "de"),
    }
    assert found["calc"][0]["message"] != "core.computed.reason.cycle"


@pytest.mark.parametrize(
    "code",
    [
        "not_text",
        "not_json",
        "field_missing",
        "not_a_number",
        "too_large",
        "unknown_entry",
        "subscription_refused",
    ],
)
@pytest.mark.parametrize("language", ["de", "en"])
def test_the_list_says_why_a_value_of_an_mqtt_device_has_none(code, language):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    broken = replace(info("wp"), plugin="mqtt_device", value_problems=(("a", code),))
    provider = FakeProvider(integration_infos=[broken])
    app = create_app(provider, translator, auth=FakeGate(), language=lambda: language)

    reply = asyncio.run(request(app, URL, headers={"Authorization": f"Bearer {VIEWER}"}))

    (found,) = reply.json()["items"][0]["value_problems"]
    assert found["message"] == translator.translate(f"core.mqtt_device.reason.{code}", language)
    assert not found["message"].startswith("core.")


# --- an export target and its broker ------------------------------------------------------------

BROKER = {
    "base_revision": 2,
    "integration": {
        "id": "keller",
        "plugin": "mqtt_export",
        "connection": {"resource": "keller_broker"},
        "export_selection": {"new_devices": False, "devices": {"meter:A1": ["power"]}},
    },
    "resource": {
        "id": "keller_broker",
        "kind": "mqtt",
        "host": "192.168.1.20",
        "port": 1883,
        "username": "u",
        "password": "geheim",
    },
}


def test_a_broker_address_is_guarded_before_adding():
    service, guard = FakeAdd(), Guard()
    reply = call_guarded(service, guard, BROKER)
    assert reply.status_code == 201
    assert guard.calls == [("mqtt_export", BROKER["resource"])]
    assert service.calls[0][1]["export_selection"] == BROKER["integration"]["export_selection"]
    assert service.calls[0][2] == BROKER["resource"]
    refusing = FakeAdd()
    reply = call_guarded(refusing, Guard(refuse="address_not_allowed"), BROKER)
    assert reply.status_code == 422 and refusing.calls == []


def test_without_a_guard_no_broker_is_added():
    service = FakeAdd()
    reply = call(service, body=BROKER)
    assert reply.status_code == 503 and service.calls == []


@pytest.mark.parametrize(
    "changes",
    [
        {"adapter": "mqtt"},
        {"tls": False},
        {"status_topic": "a/status"},
        {"client_id": "me"},
        {"host": ""},
        {"port": "1883"},
        {"password": 5},
    ],
)
def test_a_broker_resource_of_another_form_is_422(changes):
    service = FakeAdd()
    body = {**BROKER, "resource": {**BROKER["resource"], **changes}}
    reply = call_guarded(service, Guard(), body)
    assert reply.status_code == 422 and service.calls == []
    assert reply.json()["error"]["params"]["name"].startswith("resource")


@pytest.mark.parametrize("selection", [None, "all", {"devices": {}}, {"new_devices": "no"}])
def test_a_selection_of_another_form_is_422(selection):
    service = FakeAdd()
    integration = {**BROKER["integration"], "export_selection": selection}
    reply = call_guarded(service, Guard(), {**BROKER, "integration": integration})
    assert reply.status_code == 422 and service.calls == []
    assert reply.json()["error"]["params"]["name"] == "integration.export_selection"


def test_a_value_the_service_refuses_names_the_field():
    result = AddResult(False, "invalid_parameter", field="integration.export_selection")
    reply = call_guarded(FakeAdd(result), Guard(), BROKER)
    assert reply.status_code == 422
    assert reply.json()["error"]["params"]["name"] == "integration.export_selection"
