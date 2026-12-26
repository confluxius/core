"""The confirmation record of a profile check: issued by the setup service, carried by the route and
by a change of an integration."""

import asyncio
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.tool_errors import ToolError
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.integration_service import CHANGEABLE, _apply_plain_changes
from confluxius.platform import GenericPlatform
from confluxius.plugins.compat import Environment
from confluxius.plugins.discovery import BUILTIN_ROOT, check_plugins, find_plugins, load_plugins
from confluxius.plugins.profile_check import parse_record, profile_content_hash
from confluxius.setup_forms import SetupForms
from confluxius.setup_service import SetupService
from confluxius.web.api import create_app
from confluxius.web.setup_routes import _Bad, parse_change

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "plugins"
URL = "/api/v1/setup/profile-check"
BODY = {
    "plugin": "example_device",
    "profile": "ex_1000",
    "variant": "modbus",
    "compared": ["ac_power"],
    "model": "EX-1000",
    "firmware": "1.2",
}


def service_of(tmp_path, verification="unverified"):
    root = tmp_path / "plugins"
    shutil.copytree(EXAMPLES / "example_device", root / "example_device")
    profile = root / "example_device" / "profiles" / "ex_1000.yaml"
    profile.write_text(
        profile.read_text(encoding="utf-8").replace(
            "verification: field_tested", f"verification: {verification}"
        ),
        encoding="utf-8",
    )
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    candidates = find_plugins([BUILTIN_ROOT, root])
    check_plugins(candidates, Environment.current())
    load_plugins(candidates, translator, default_catalog(), allow_unverified=True)
    (tmp_path / "config").mkdir()
    clock = FakeClock()

    async def ports():
        return []

    service = SetupService(
        candidates=lambda: candidates,
        ports=ports,
        settings=lambda: {"language": "de", "plugins": {"search_paths": []}},
        clock=clock,
        platform=GenericPlatform(tmp_path / "config", tmp_path / "data"),
        translator=translator,
    )
    return service, candidates


def confirm(service, **changes):
    args = {**BODY, **changes}
    return service.confirm_profile(
        args["plugin"],
        args["profile"],
        args["variant"],
        args["compared"],
        args["model"],
        args["firmware"],
    )


def test_confirm_returns_the_record_with_the_current_hash(tmp_path):
    service, candidates = service_of(tmp_path)
    entry = confirm(service)
    record = parse_record(entry)
    assert record is not None
    candidate = next(c for c in candidates if c.manifest.id == "example_device")
    profile = next(p for p in candidate.profiles if p.key == "ex_1000")
    assert record.content_hash == profile_content_hash(profile, profile.variants["modbus"])
    assert (record.profile, record.variant) == ("ex_1000", "modbus")
    assert (record.model, record.firmware, record.compared) == ("EX-1000", "1.2", ("ac_power",))
    assert datetime.strptime(record.confirmed_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


@pytest.mark.parametrize(
    "changes",
    [
        {"compared": []},  # nothing compared
        {"compared": ["nonsense"]},  # no such point
        {"compared": ["power_scale"]},  # a helper has no entity
        {"compared": ["ac_power", "ac_power"]},  # twice
        {"compared": "ac_power"},
        {"compared": [5]},
        {"profile": "nothing"},
        {"variant": "nothing"},
        {"model": 5},
        {"firmware": None},
    ],
)
def test_confirm_refuses_what_is_not_a_comparison(tmp_path, changes):
    service, _ = service_of(tmp_path)
    with pytest.raises(ToolError) as refused:
        confirm(service, **changes)
    assert refused.value.code == "invalid_parameter"


def test_confirm_refuses_an_unknown_plugin(tmp_path):
    service, _ = service_of(tmp_path)
    with pytest.raises(ToolError) as refused:
        confirm(service, plugin="nothing")
    assert refused.value.code == "unknown_plugin"


def test_confirm_refuses_a_profile_that_needs_no_confirmation(tmp_path):
    service, _ = service_of(tmp_path, verification="field_tested")
    with pytest.raises(ToolError) as refused:
        confirm(service)
    assert refused.value.code == "invalid_parameter"


# --- the route -----------------------------------------------------------------------------------


class FakeSetup:
    def __init__(self):
        self.calls = []

    def plugins(self, language, kind=""):
        return []

    async def test(self, draft, language="en"):
        return {}

    def confirm_profile(self, *args):
        self.calls.append(args)
        return {"profile": args[1]}


def call(setup, token=OPERATOR, body=None):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(
        FakeProvider(), translator, auth=FakeGate(), setup=setup, language=lambda: "de"
    )
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, URL, method="POST", headers=headers, json=body))


def test_the_route_passes_the_choice_on_and_wraps_the_record():
    setup = FakeSetup()
    reply = call(setup, body=BODY)
    assert reply.status_code == 200 and reply.json() == {"profile_check": {"profile": "ex_1000"}}
    assert setup.calls == [("example_device", "ex_1000", "modbus", ["ac_power"], "EX-1000", "1.2")]


def test_the_route_needs_an_operator():
    setup = FakeSetup()
    assert call(setup, token=None, body=BODY).status_code == 401
    assert call(setup, token=VIEWER, body=BODY).status_code == 403
    assert setup.calls == []


@pytest.mark.parametrize(
    "body",
    [
        [],
        {**BODY, "extra": 1},
        {**BODY, "compared": "ac_power"},
        {**BODY, "model": 5},
        {k: v for k, v in BODY.items() if k != "variant"},
    ],
)
def test_the_route_refuses_a_body_of_another_shape(body):
    setup = FakeSetup()
    assert call(setup, body=body).status_code == 422
    assert setup.calls == []


def test_the_route_maps_a_refusal_of_the_service():
    class Refusing(FakeSetup):
        def confirm_profile(self, *args):
            raise ToolError("unknown_plugin")

    assert call(Refusing(), body=BODY).status_code == 422


# --- a change of an integration -------------------------------------------------------------------

RECORD = {
    "profile": "ex_1000",
    "variant": "modbus",
    "content_hash": "ab" * 32,
    "model": "",
    "firmware": "",
    "confirmed_at": "2026-12-01T12:00:00Z",
    "compared": ["ac_power"],
}


def test_the_confirmation_of_an_existing_device_can_be_changed():
    assert "profile_check" in CHANGEABLE
    base, changes = parse_change({"base_revision": 1, "changes": {"profile_check": RECORD}})
    assert (base, changes) == (1, {"profile_check": RECORD})
    changed = {"id": "dev"}
    _apply_plain_changes({"id": "dev"}, changes, changed)
    assert changed["profile_check"] == RECORD


@pytest.mark.parametrize("value", ["text", None, ["a"], 5])
def test_a_change_with_another_form_of_profile_check_is_refused(value):
    with pytest.raises(_Bad):
        parse_change({"base_revision": 1, "changes": {"profile_check": value}})


def test_the_listing_of_a_profile_names_its_verification(tmp_path):
    _, candidates = service_of(tmp_path)
    candidate = next(c for c in candidates if c.manifest.id == "example_device")
    listed = SetupForms._profile(candidate.profiles[0])
    assert (listed["key"], listed["verification"]) == ("ex_1000", "unverified")


# --- the raw values of the connection test --------------------------------------------------------


def _tested(tmp_path, verification):
    service, candidates = service_of(tmp_path, verification)
    candidate = next(c for c in candidates if c.manifest.id == "example_device")
    body = {"items": [], "device": {}}
    return service._answer(0, body, candidate, "ex_1000", "modbus")


def test_raw_values_come_with_the_profile_check(tmp_path):
    answer = _tested(tmp_path, "unverified")
    assert answer["raw_values"]["kind"] == "profile"
    (block,) = answer["raw_values"]["blocks"]
    assert (block["profile"], block["variant"]) == ("ex_1000", "modbus")


def test_no_raw_values_for_a_verified_profile(tmp_path):
    answer = _tested(tmp_path, "field_tested")
    assert "profile_check" not in answer and "raw_values" not in answer
