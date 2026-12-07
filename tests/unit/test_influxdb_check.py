"""The connection test of the InfluxDB export: an empty write, and what its answer means."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from influx_fakes import FakeContext, FakeInflux, answer, numbers, rows, run_plugin, settings

from confluxius.integrations.influxdb_export.plugin import InfluxdbExport
from confluxius.plugin_api import (
    TARGET_PROBLEMS,
    CommunicationError,
    PluginKind,
    Priority,
    check_setup,
)
from confluxius.plugin_api.forms import check_form
from confluxius.plugin_api.history import HistoryBacklog

FIXTURES = Path(__file__).parent.parent / "fixtures" / "influxdb"
V2 = {"version": 2, "database": None, "org": "o", "bucket": "b", "token": "t"}
# the headers by which both recorded versions show that an InfluxDB answered
INFLUX = [("x-influxdb-version", "x")]

EXPECTED = {
    1: {
        "empty_ok": None,
        "empty_wrong_login": "auth_failed",
        "empty_no_login": "auth_required",
        "empty_no_write_right": "not_allowed",
        "empty_foreign_path": "not_recognized",
        "empty_unknown_database": "unknown_target",
        "empty_unknown_retention_policy": "unknown_target",
        "empty_other_version": "auth_failed",
    },
    2: {
        "empty_ok": None,
        "empty_wrong_login": "auth_failed",
        "empty_no_login": "auth_failed",  # version 2 always sends a token
        "empty_no_write_right": "not_allowed",
        "empty_other_bucket_token": "not_allowed",
        "empty_foreign_path": "not_recognized",
        "empty_unknown_bucket": "unknown_target",
        "empty_unknown_org": "unknown_target",
        "empty_other_version": "auth_failed",
    },
}


def recorded_empty():
    for version in (1, 2):
        document = json.loads((FIXTURES / f"v{version}.json").read_text("utf-8"))
        for case in document["cases"]:
            if case["case"].startswith("empty_"):
                yield version, case


RECORDED = list(recorded_empty())


def typed(version, case=""):
    """The settings with which the recorded request of `case` would be made."""
    if version == 2:
        return settings(**V2)
    if case == "empty_no_login":
        return settings()
    return settings(username="u", password="hunter2")


def check(given, response):
    influx = FakeInflux()
    influx.answer = lambda _lines: response
    return asyncio.run(InfluxdbExport.check_target(given, influx)), influx


def test_the_influx_setup_and_form_are_valid():
    assert check_setup(InfluxdbExport.wizard, InfluxdbExport.form, PluginKind.EXPORT) == []
    assert check_form(InfluxdbExport.form, InfluxdbExport.settings_schema) == []
    attachment = InfluxdbExport.wizard.attachment
    assert (attachment.kinds, attachment.adapter) == (("server",), "http")
    assert (attachment.default_port, attachment.auth) == (8086, False)
    assert [step.key for step in InfluxdbExport.form.steps] == ["target", "advanced"]


@pytest.mark.parametrize("version", [1, 2])
def test_the_check_writes_nothing_but_an_empty_body(version):
    found, influx = check(typed(version), answer(204, headers=INFLUX))

    assert found is None
    assert influx.bodies == [b""]
    assert influx.priorities == [Priority.MANUAL]
    ((method, path, query, headers),) = influx.requests
    assert method == "POST"
    assert path == ("/write" if version == 1 else "/api/v2/write")
    assert any(name == "Authorization" for name, _ in headers)
    assert "hunter2" not in json.dumps(query)


@pytest.mark.parametrize(
    ("version", "case"), RECORDED, ids=[f"v{v}-{c['case']}" for v, c in RECORDED]
)
def test_a_recorded_answer_to_the_check(version, case):
    headers = [(name, "x") for name in case["marker"]]
    response = answer(case["status"], case["body"].encode(), headers)

    found, _influx = check(typed(version, case["case"]), response)

    assert found == EXPECTED[version][case["case"]]
    assert found is None or found in TARGET_PROBLEMS


@pytest.mark.parametrize(
    "code", ["response_timeout", "queue_timeout", "resource_unavailable", "connection_closed"]
)
def test_the_check_calls_a_closed_or_silent_server_unreachable(code):
    found, _ = check(typed(1), CommunicationError(code))
    assert found == "unreachable"


@pytest.mark.parametrize("code", ["frame_error", "response_too_large"])
def test_an_answer_that_is_not_http_is_not_recognized(code):
    found, _ = check(typed(1), CommunicationError(code))
    assert found == "not_recognized"


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("status", [200, 302, 400, 413, 429, 500, 503])
def test_the_check_calls_any_other_answer_not_recognized(version, status):
    found, _ = check(typed(version), answer(status, b"<html></html>", INFLUX))
    assert found == "not_recognized"


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("status", [204, 401, 403, 404])
def test_a_foreign_answer_without_a_marker_is_not_recognized(version, status):
    body = b'{"error":"not found","message":"not found"}'
    found, _ = check(typed(version), answer(status, body, [("server", "nginx")]))
    assert found == "not_recognized"


def test_no_login_and_401_is_auth_required_else_auth_failed():
    refused = answer(401, b'{"error":"authorization failed"}', INFLUX)
    assert check(settings(), refused)[0] == "auth_required"
    assert check(typed(1), refused)[0] == "auth_failed"
    assert check(typed(2), refused)[0] == "auth_failed"


# --- what the target page shows -----------------------------------------------------------------


def watched(context, until):
    """Run the plugin and collect what it describes whenever it pauses."""
    seen, holder = [], {}
    original = InfluxdbExport.setup

    async def setup(self, ctx):
        holder["plugin"] = self
        await original(self, ctx)

    context.on_sleep = lambda: seen.append(holder["plugin"].describe())
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(InfluxdbExport, "setup", setup)
        run_plugin(context, lambda: until(seen))
    return seen


@pytest.mark.parametrize("trouble", ["response_timeout", "connection_closed", "login_in_resource"])
def test_the_backlog_shows_at_the_first_failure(trouble):
    context = FakeContext(rows(5))
    if trouble == "login_in_resource":
        context.influx.has_credentials = True
    else:
        context.influx.answer = lambda _lines: CommunicationError(trouble)

    async def no_backlog_look():
        return HistoryBacklog(None, None)

    context.feed.backlog = no_backlog_look  # only the failed attempt may tell the backlog
    first = datetime.fromtimestamp(context.feed.items[0].ts_ms / 1000, UTC).isoformat()

    seen = watched(context, lambda found: len(found) >= 1)

    assert seen[0]["backlog_since"] == first


def test_while_narrowing_the_state_is_rejected():
    context = FakeContext(rows(40))

    def respond(lines):
        if 23 in numbers(b"\n".join(lines)):
            return answer(400, b'{"error":"unable to parse \'x"}')
        return answer(204)

    context.influx.answer = respond

    seen = watched(context, lambda found: len(found) >= 1)

    assert (seen[0]["state"], seen[0]["cause"]) == ("rejected", "unparsable")
