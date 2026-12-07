"""The command routes of the status API (phase 8c-2), against a fake command core."""

import asyncio
from dataclasses import dataclass, field
from decimal import Decimal

import pytest
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.core.commands import (
    Caller,
    CommandEventRecord,
    CommandRecord,
    CommandsUnavailable,
    Origin,
    Submission,
)
from confluxius.core.commands import CommandState as S
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app

BASE = "/api/v1/commands"


def record(command_id=1, state=S.CONFIRMED, **over):
    values = {
        "id": command_id,
        "key": None,
        "entity_id": "number.dimmer",
        "setpoint": Decimal("42.5"),
        "origin": Origin.USER,
        "state": state,
        "reason": None,
        "readback": Decimal("42.5"),
        "duplicates": 0,
        "created_at": "2026-11-23T12:00:00.000000Z",
        "actor": 2,
    }
    values.update(over)
    return CommandRecord(**values)


@dataclass
class FakeApi:
    available: bool = True
    submission: Submission = field(default_factory=lambda: Submission(5, S.QUEUED))
    waited: list = field(default_factory=list)
    submitted: list = field(default_factory=list)
    final: CommandRecord | None = None
    wait_times_out: bool = False
    records: dict = field(default_factory=lambda: {1: record()})
    listed_with: list = field(default_factory=list)

    async def submit(self, *, entity_id, setpoint, origin, key=None, caller=None):
        self.submitted.append((entity_id, setpoint, origin, key, caller))
        return self.submission

    async def get(self, command_id):
        if command_id not in self.records:
            raise KeyError(command_id)
        return self.records[command_id]

    async def wait(self, command_id, timeout):
        self.waited.append((command_id, timeout))
        if self.wait_times_out:
            raise TimeoutError
        return self.final or record(command_id)

    async def list_commands(self, *, limit, state=None, entity_id=None):
        self.listed_with.append((limit, state, entity_id))
        return list(self.records.values())[:limit]

    async def events(self, command_id):
        if command_id not in self.records:
            raise KeyError(command_id)
        return [
            CommandEventRecord("2026-11-23T12:00:00.000000Z", S.REQUESTED, None),
            CommandEventRecord("2026-11-23T12:00:01.000000Z", S.CONFIRMED, None),
        ]


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


def app_of(translator, api, gate=None):
    return create_app(
        FakeProvider(), translator, auth=gate if gate is not None else FakeGate(), commands=api
    )


def call(app, method, path, token=OPERATOR, json=None):
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, path, method=method, headers=headers, json=json))


def post(app, body, token=OPERATOR, query=""):
    return call(app, "POST", BASE + query, token, json=body)


def test_post_accepts_and_returns_the_submission(translator):
    api = FakeApi(submission=Submission(5, S.QUEUED))
    reply = post(
        app_of(translator, api), {"entity_id": "number.dimmer", "setpoint": "42.5", "key": "k"}
    )
    assert reply.status_code == 202
    assert reply.json() == {
        "id": 5,
        "state": "queued",
        "duplicate_of": None,
        "reason": None,
        "retry_after": None,
    }
    entity, setpoint, origin, key, caller = api.submitted[0]
    assert (entity, setpoint, origin, key) == ("number.dimmer", Decimal("42.5"), Origin.USER, "k")
    assert caller == Caller(2, caller.role) and caller.role.value == "operator"
    assert api.waited == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("0.1", "0.1"), ("1e2", "1E+2"), ("-0", "-0"), ("42", "42"), ('"7.50"', "7.50")],
)
def test_setpoint_is_read_as_text_not_float(translator, raw, expected):
    api = FakeApi()
    body = '{"entity_id": "number.dimmer", "setpoint": ' + raw + "}"
    reply = _raw_post(app_of(translator, api), body)
    assert reply.status_code == 202
    assert str(api.submitted[0][1]) == expected


def _raw_post(app, body):
    import httpx

    async def go():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8470") as c:
            return await c.post(
                BASE,
                content=body,
                headers={
                    "Host": "127.0.0.1:8470",
                    "Authorization": f"Bearer {OPERATOR}",
                    "Content-Type": "application/json",
                },
            )

    return asyncio.run(go())


@pytest.mark.parametrize(
    "setpoint",
    [
        "NaN",
        "Infinity",
        "-Infinity",
        "1e999",
        "true",
        "false",
        "null",
        "[1]",
        '{"a": 1}',
        '"abc"',
        '""',
    ],
)
def test_bad_setpoints_are_invalid_parameter(translator, setpoint):
    api = FakeApi()
    reply = _raw_post(
        app_of(translator, api), '{"entity_id": "number.dimmer", "setpoint": ' + setpoint + "}"
    )
    assert reply.status_code == 422
    assert reply.json()["error"]["code"] == "invalid_parameter"
    assert api.submitted == []


def test_very_long_setpoint_and_key_are_refused(translator):
    api = FakeApi()
    app = app_of(translator, api)
    assert post(app, {"entity_id": "number.dimmer", "setpoint": "1" * 41}).status_code == 422
    assert (
        post(app, {"entity_id": "number.dimmer", "setpoint": "1", "key": "k" * 129}).status_code
        == 422
    )
    assert api.submitted == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"setpoint": "1"},
        {"entity_id": "number.dimmer"},
        {"entity_id": 5, "setpoint": "1"},
        {"entity_id": "", "setpoint": "1"},
        {"entity_id": "number.dimmer", "setpoint": "1", "key": 5},
        [1, 2],
        "text",
    ],
)
def test_malformed_bodies_are_invalid_parameter(translator, body):
    api = FakeApi()
    reply = post(app_of(translator, api), body)
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_parameter"
    assert api.submitted == []


def test_body_that_is_not_json_is_invalid_parameter(translator):
    reply = _raw_post(app_of(translator, FakeApi()), "{not json")
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_parameter"


@pytest.mark.parametrize(
    ("reason", "status"),
    [
        ("control_off", 422),
        ("output_not_released", 422),
        ("on_not_allowed", 422),
        ("point_not_writable", 422),
        ("role_forbidden", 422),
        ("conflict", 422),
        ("queue_full", 422),
        ("out_of_range", 422),
        ("commands_unavailable", 503),
    ],
)
def test_rejection_is_422_with_the_core_reason(translator, reason, status):
    api = FakeApi(submission=Submission(8, S.REJECTED, reason=reason))
    reply = post(app_of(translator, api), {"entity_id": "number.dimmer", "setpoint": "1"})
    assert reply.status_code == status
    body = reply.json()
    assert body["error"]["code"] == reason
    assert body["command"]["id"] == 8 and body["command"]["reason"] == reason


def test_too_soon_carries_retry_after(translator):
    api = FakeApi(submission=Submission(8, S.REJECTED, reason="too_soon", retry_after=12.2))
    reply = post(app_of(translator, api), {"entity_id": "number.dimmer", "setpoint": "1"})
    assert reply.status_code == 422
    assert reply.headers["retry-after"] == "13"
    assert reply.json()["command"]["retry_after"] == 12.2


def test_duplicate_is_accepted_with_duplicate_of(translator):
    api = FakeApi(submission=Submission(3, S.QUEUED, duplicate_of=3))
    reply = post(
        app_of(translator, api), {"entity_id": "number.dimmer", "setpoint": "1", "key": "k"}
    )
    assert reply.status_code == 202 and reply.json()["duplicate_of"] == 3


def test_wait_returns_the_end_state(translator):
    api = FakeApi(final=record(5, S.CONFIRMED))
    reply = post(
        app_of(translator, api), {"entity_id": "number.dimmer", "setpoint": "1"}, query="?wait=2"
    )
    assert reply.status_code == 202
    assert reply.json()["state"] == "confirmed"
    assert api.waited == [(5, 2.0)]


def test_wait_timeout_keeps_202_with_the_current_state(translator):
    api = FakeApi(wait_times_out=True, records={5: record(5, S.SENT)})
    reply = post(
        app_of(translator, api), {"entity_id": "number.dimmer", "setpoint": "1"}, query="?wait=1"
    )
    assert reply.status_code == 202 and reply.json()["state"] == "sent"


def test_wait_is_not_used_for_a_rejection(translator):
    api = FakeApi(submission=Submission(8, S.REJECTED, reason="control_off"))
    post(app_of(translator, api), {"entity_id": "number.dimmer", "setpoint": "1"}, query="?wait=5")
    assert api.waited == []


@pytest.mark.parametrize("wait", ["abc", "-1", "0", "31", "nan", "inf", ""])
def test_invalid_wait_is_422_and_nothing_is_submitted(translator, wait):
    api = FakeApi()
    reply = post(
        app_of(translator, api),
        {"entity_id": "number.dimmer", "setpoint": "1"},
        query=f"?wait={wait}",
    )
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_parameter"
    assert api.submitted == []


def test_wait_upper_limit_is_accepted(translator):
    api = FakeApi()
    reply = post(
        app_of(translator, api), {"entity_id": "number.dimmer", "setpoint": "1"}, query="?wait=30"
    )
    assert reply.status_code == 202 and api.waited == [(5, 30.0)]


def test_without_users_post_is_unauthorized(translator):
    api = FakeApi()
    app = app_of(translator, api, FakeGate(enforcing=False))
    reply = post(app, {"entity_id": "number.dimmer", "setpoint": "1"}, token=None)
    assert reply.status_code == 401 and reply.json()["error"]["code"] == "unauthorized"
    assert api.submitted == []


def test_unavailable_core_is_503(translator):
    for api in (None, FakeApi(available=False)):
        app = app_of(translator, api)
        for method, path in (
            ("POST", BASE),
            ("GET", BASE),
            ("GET", BASE + "/1"),
            ("GET", BASE + "/1/events"),
        ):
            reply = call(app, method, path, json={"entity_id": "a", "setpoint": "1"})
            assert reply.status_code == 503, (method, path)
            assert reply.json()["error"]["code"] == "commands_unavailable"


def test_viewer_may_read_but_not_post(translator):
    api = FakeApi()
    app = app_of(translator, api)
    assert (
        post(app, {"entity_id": "number.dimmer", "setpoint": "1"}, token=VIEWER).status_code == 403
    )
    assert api.submitted == []
    for path in (BASE, BASE + "/1", BASE + "/1/events"):
        assert call(app, "GET", path, VIEWER).status_code == 200
        assert call(app, "GET", path, None).status_code == 401
        assert call(app, "GET", path, "cx_bogus").status_code == 401


def test_get_one_command(translator):
    reply = call(app_of(translator, FakeApi()), "GET", BASE + "/1", VIEWER)
    assert reply.json() == {
        "id": 1,
        "key": None,
        "entity_id": "number.dimmer",
        "setpoint": "42.5",
        "origin": "user",
        "actor": 2,
        "state": "confirmed",
        "reason": None,
        "readback": "42.5",
        "duplicates": 0,
        "created_at": "2026-11-23T12:00:00.000000Z",
    }


def test_unknown_and_malformed_ids(translator):
    app = app_of(translator, FakeApi())
    assert call(app, "GET", BASE + "/99", VIEWER).status_code == 404
    assert call(app, "GET", BASE + "/99/events", VIEWER).status_code == 404
    for bad in ("abc", "-1", "1.5"):
        reply = call(app, "GET", BASE + "/" + bad, VIEWER)
        assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_parameter"


def test_events_of_a_command(translator):
    reply = call(app_of(translator, FakeApi()), "GET", BASE + "/1/events", VIEWER)
    assert reply.json() == {
        "items": [
            {"at": "2026-11-23T12:00:00.000000Z", "state": "requested", "reason": None},
            {"at": "2026-11-23T12:00:01.000000Z", "state": "confirmed", "reason": None},
        ]
    }


def test_list_defaults_filters_and_cap(translator):
    api = FakeApi()
    app = app_of(translator, api)
    assert call(app, "GET", BASE, VIEWER).json()["items"][0]["id"] == 1
    call(app, "GET", BASE + "?limit=9999&state=rejected&entity_id=number.dimmer", VIEWER)
    assert api.listed_with == [(50, None, None), (500, S.REJECTED, "number.dimmer")]


@pytest.mark.parametrize(
    "query", ["?limit=0", "?limit=-3", "?limit=abc", "?state=nope", "?limit=1.5"]
)
def test_invalid_list_parameters(translator, query):
    api = FakeApi()
    reply = call(app_of(translator, api), "GET", BASE + query, VIEWER)
    assert reply.status_code == 422 and reply.json()["error"]["code"] == "invalid_parameter"
    assert api.listed_with == []


def test_every_core_reason_has_german_and_english_text():
    import json
    from pathlib import Path

    reasons = [
        "control_off",
        "output_not_released",
        "on_not_allowed",
        "point_not_writable",
        "role_forbidden",
        "invalid_setpoint",
        "out_of_range",
        "bad_step",
        "unknown_entity",
        "conflict",
        "too_soon",
        "queue_full",
        "commands_unavailable",
    ]
    for language in ("de", "en"):
        data = json.loads((Path(CORE_LOCALES) / f"{language}.json").read_text(encoding="utf-8"))
        for reason in reasons:
            assert f"api.error.{reason}" in data, (language, reason)


def test_unknown_entity_message_names_the_entity(translator):
    api = FakeApi(submission=Submission(8, S.REJECTED, reason="unknown_entity"))
    reply = post(app_of(translator, api), {"entity_id": "number.nope", "setpoint": "1"})
    assert reply.status_code == 422
    assert "number.nope" in reply.json()["error"]["message"]
    assert "{entity_id}" not in reply.json()["error"]["message"]


class BrokenApi(FakeApi):
    """The command log fails at run time (a read error of the database)."""

    async def get(self, command_id):
        raise CommandsUnavailable

    async def list_commands(self, **kwargs):
        raise CommandsUnavailable

    async def events(self, command_id):
        raise CommandsUnavailable


def test_read_errors_of_the_log_are_503_not_500(translator):
    app = app_of(translator, BrokenApi())
    for path in (BASE, BASE + "/1", BASE + "/1/events"):
        reply = call(app, "GET", path, VIEWER)
        assert reply.status_code == 503, path
        assert reply.json()["error"]["code"] == "commands_unavailable"


def test_a_failing_wait_still_answers_202_so_a_client_does_not_send_twice(translator):
    class WaitFails(BrokenApi):
        async def wait(self, command_id, timeout):
            raise CommandsUnavailable

    api = WaitFails(submission=Submission(5, S.SENT))
    reply = post(
        app_of(translator, api), {"entity_id": "number.dimmer", "setpoint": "1"}, query="?wait=1"
    )
    assert reply.status_code == 202 and reply.json()["id"] == 5
    assert len(api.submitted) == 1


@pytest.mark.parametrize("size", [19, 25, 5000])
def test_huge_ids_are_not_found_and_huge_limits_are_capped(translator, size):
    api = FakeApi()
    app = app_of(translator, api)
    assert call(app, "GET", BASE + "/" + "9" * size, VIEWER).status_code == 404
    assert call(app, "GET", BASE + "/" + "9" * size + "/events", VIEWER).status_code == 404
    assert call(app, "GET", BASE + "?limit=" + "9" * size, VIEWER).status_code == 200
    assert api.listed_with[-1][0] == 500
