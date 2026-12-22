"""POST /api/v1/system/restart and `restart_available` of the UI start point (phase 10c)."""

import asyncio

import pytest
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app

URL = "/api/v1/system/restart"


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


def make(translator, *, available, calls):
    return create_app(
        FakeProvider(),
        translator,
        auth=FakeGate(),
        restart=lambda: calls.append("restart"),
        restart_available=lambda: available,
    )


def post(app, token=OPERATOR):
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, URL, method="POST", headers=headers))


def test_restart_answers_first_and_then_asks_the_platform_to_stop(translator):
    calls = []
    reply = post(make(translator, available=True, calls=calls))
    assert reply.status_code == 202 and reply.json() == {"restarting": True}
    assert calls == ["restart"]


def test_without_a_service_the_restart_is_refused_and_nothing_stops(translator):
    calls = []
    reply = post(make(translator, available=False, calls=calls))
    assert reply.status_code == 409
    assert reply.json()["error"]["code"] == "restart_not_supported"
    assert reply.json()["error"]["message"] != "restart_not_supported"
    assert calls == []


def test_only_the_operator_may_restart(translator):
    calls = []
    app = make(translator, available=True, calls=calls)
    assert post(app, token=None).status_code == 401
    assert post(app, token=VIEWER).status_code == 403
    assert calls == []


def test_the_ui_start_point_says_whether_a_restart_button_makes_sense(translator):
    for available in (True, False):
        app = make(translator, available=available, calls=[])
        body = asyncio.run(request(app, "/api/v1/ui/start")).json()
        assert body["restart_available"] is available


def test_without_a_restart_control_it_is_not_available(translator):
    app = create_app(FakeProvider(), translator, auth=FakeGate())
    assert asyncio.run(request(app, "/api/v1/ui/start")).json()["restart_available"] is False
    assert post(app).status_code == 409


def test_a_platform_under_systemd_counts_as_a_service(monkeypatch):
    from confluxius.app import running_as_service

    monkeypatch.delenv("INVOCATION_ID", raising=False)
    assert running_as_service() is False
    monkeypatch.setenv("INVOCATION_ID", "0123456789abcdef")
    assert running_as_service() is True


def test_the_stop_is_asked_for_in_the_event_loop_thread(translator):
    # asyncio.Event.set is not thread safe: a sync callback of a background task would run in a
    # worker thread and not wake the loop
    import threading

    seen = []
    app = create_app(
        FakeProvider(),
        translator,
        auth=FakeGate(),
        restart=lambda: seen.append(threading.get_ident()),
        restart_available=lambda: True,
    )
    assert post(app).status_code == 202
    assert seen == [threading.get_ident()]


def test_a_container_counts_as_a_service(monkeypatch):
    from confluxius.app import running_as_service

    monkeypatch.delenv("INVOCATION_ID", raising=False)
    monkeypatch.setenv("CONFLUXIUS_CONTAINER", "1")
    assert running_as_service() is True


def test_only_the_value_1_means_container():
    from confluxius.app import running_in_container

    assert running_in_container({"CONFLUXIUS_CONTAINER": "1"}) is True
    assert running_in_container({"CONFLUXIUS_CONTAINER": "0"}) is False
    assert running_in_container({"CONFLUXIUS_CONTAINER": "yes"}) is False
    assert running_in_container({}) is False


def test_the_kind_of_installation():
    from confluxius.app import install_kind

    assert install_kind({"CONFLUXIUS_CONTAINER": "1", "INVOCATION_ID": "x"}) == "container"
    assert install_kind({"INVOCATION_ID": "x"}) == "service"
    assert install_kind({}) == "other"


def test_the_ui_start_point_names_the_kind_of_installation(translator):
    app = create_app(FakeProvider(), translator, auth=FakeGate(), install_kind=lambda: "container")
    assert asyncio.run(request(app, "/api/v1/ui/start")).json()["install_kind"] == "container"
    app = create_app(FakeProvider(), translator, auth=FakeGate())
    assert asyncio.run(request(app, "/api/v1/ui/start")).json()["install_kind"] == "other"
