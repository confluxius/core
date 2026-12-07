"""Saving and changing automations, and the routes that do it."""

import asyncio
from datetime import UTC, datetime

from test_integration_service import FakeHooks, content_of, scenario, service_of
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.automation_service import AutomationService
from confluxius.core.automation import RuleStatus
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.integration_service import ChangeResult
from confluxius.web.api import create_app

URL = "/api/v1/automations"


def rule(rule_id="abends", **over):
    base = {
        "id": rule_id,
        "name": rule_id,
        "trigger": [{"time": {"at": "22:00"}}],
        "action": [{"output": {"device": "shelly:abc", "output": "relay_0", "do": "off"}}],
    }
    base.update(over)
    return base


def status(rule_id, enabled=True):
    return RuleStatus(rule_id, enabled, datetime(2026, 11, 29, tzinfo=UTC), "ok", None, 2, ())


class Sections:
    """The section store as the integration service has it, in memory."""

    def __init__(self, revision=1, rules=None):
        self.revision = revision
        self.rules = list(rules or [])
        self.saved = []
        self.result = None  # a refusal to give instead of saving

    async def stored_section(self, name):
        assert name == "automations"
        return self.revision, list(self.rules)

    async def save_section(self, name, value, base_revision):
        assert name == "automations"
        if self.result is not None:
            return self.result
        if base_revision != self.revision:
            return ChangeResult(False, "stale_revision", active=self.revision)
        self.saved.append(value)
        self.rules = list(value)
        self.revision += 1
        return ChangeResult(True, None, None, self.revision, False)


def service_with(sections=None, owned=False, states=()):
    sections = sections or Sections()
    return sections, AutomationService(sections, lambda: list(states), lambda: owned, list)


def run(coro):
    return asyncio.run(coro)


def test_list_shows_rules_and_status():
    _sections, service = service_with(Sections(3, [rule("a"), rule("b")]), states=[status("a")])
    listing = run(service.listing())
    assert listing["revision"] == 3 and listing["from_yaml"] is False
    assert [item["rule"]["id"] for item in listing["items"]] == ["a", "b"]
    assert listing["items"][0]["status"]["fired"] == 2
    assert listing["items"][1]["status"] is None  # a rule the engine does not run


def test_put_creates_and_replaces():
    sections, service = service_with(Sections(1, [rule("a")]))
    assert run(service.put(rule("b"), 1)).ok
    assert [r["id"] for r in sections.rules] == ["a", "b"]
    assert run(service.put(rule("a", name="neu"), 2)).ok
    assert [(r["id"], r["name"]) for r in sections.rules] == [("a", "neu"), ("b", "b")]


def test_put_with_an_invalid_rule_is_refused_and_saves_nothing():
    sections, service = service_with()
    result = run(service.put(rule(trigger=[]), 1))
    assert (result.ok, result.code, result.field) == (False, "invalid_parameter", "0.trigger")
    assert sections.saved == []


def test_a_list_that_was_not_valid_before_does_not_block_a_good_change():
    _sections, service = service_with(Sections(1, [rule("a", trigger=[])]))
    result = run(service.put(rule("a"), 1))
    assert result.ok


def test_put_with_a_stale_revision_is_refused():
    _sections, service = service_with(Sections(5))
    result = run(service.put(rule(), 4))
    assert (result.ok, result.code, result.active) == (False, "stale_revision", 5)


def test_delete_and_unknown_rule():
    sections, service = service_with(Sections(1, [rule("a"), rule("b")]))
    assert run(service.delete("a", 1)).ok
    assert [r["id"] for r in sections.rules] == ["b"]
    assert run(service.delete("zzz", 2)).code == "not_found"


def test_set_enabled():
    sections, service = service_with(Sections(1, [rule("a")]))
    assert run(service.set_enabled("a", False, 1)).ok
    assert sections.rules[0]["enabled"] is False
    assert run(service.set_enabled("zzz", True, 2)).code == "not_found"


def test_a_section_in_the_file_cannot_be_changed():
    sections, service = service_with(Sections(1, [rule("a")]), owned=True)
    assert run(service.listing())["from_yaml"] is True
    for result in (
        run(service.put(rule("b"), 1)),
        run(service.delete("a", 1)),
        run(service.set_enabled("a", False, 1)),
    ):
        assert (result.ok, result.code) == (False, "section_owned_by_yaml")
    assert sections.saved == []


# -- the routes ---------------------------------------------------------------------------


class Api:
    def __init__(self, result=None):
        self.result = result or ChangeResult(True, None, None, 4, False)
        self.calls = []
        self.items = {"abends": {"rule": rule(), "status": None}}

    async def listing(self):
        return {"revision": 3, "from_yaml": False, "items": list(self.items.values())}

    async def put(self, rule_, base):
        self.calls.append(("put", rule_["id"], base))
        return self.result

    async def delete(self, rule_id, base):
        self.calls.append(("delete", rule_id, base))
        return self.result

    async def set_enabled(self, rule_id, enabled, base):
        self.calls.append(("enabled", rule_id, enabled, base))
        return self.result


def call(api, path="", method="GET", token=OPERATOR, body=None):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(FakeProvider(), translator, auth=FakeGate(), automations=api)
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, URL + path, method=method, headers=headers, json=body))


def test_the_routes_list_and_read_one():
    api = Api()
    assert call(api, token=VIEWER).json()["items"][0]["rule"]["id"] == "abends"
    assert call(api, "/abends", token=VIEWER).json()["rule"]["id"] == "abends"
    assert call(api, "/zzz", token=VIEWER).status_code == 404


def test_put_delete_and_patch_pass_the_base_revision():
    api = Api()
    assert call(api, "/abends", "PUT", body={"base_revision": 3, "rule": rule()}).status_code == 200
    assert call(api, "/abends", "DELETE", body={"base_revision": 3}).status_code == 200
    body = {"base_revision": 3, "enabled": False}
    assert call(api, "/abends", "PATCH", body=body).status_code == 200
    assert api.calls == [
        ("put", "abends", 3),
        ("delete", "abends", 3),
        ("enabled", "abends", False, 3),
    ]


def test_put_path_and_rule_id_must_match():
    api = Api()
    reply = call(api, "/anders", "PUT", body={"base_revision": 3, "rule": rule()})
    assert reply.status_code == 422 and api.calls == []


def test_a_viewer_can_read_but_not_change():
    api = Api()
    assert call(api, token=VIEWER).status_code == 200
    reply = call(api, "/abends", "PATCH", token=VIEWER, body={"base_revision": 3, "enabled": False})
    assert reply.status_code == 403
    assert call(api, "/abends", "DELETE", token=None, body={"base_revision": 3}).status_code == 401
    assert api.calls == []


def test_refusals_have_their_status():
    for code, status_code in (
        ("stale_revision", 409),
        ("section_owned_by_yaml", 409),
        ("not_found", 404),
        ("invalid", 422),
    ):
        api = Api(ChangeResult(False, code))
        body = {"base_revision": 3, "enabled": True}
        assert call(api, "/abends", "PATCH", body=body).status_code == status_code


def test_a_wrong_body_is_422():
    api = Api()
    assert call(api, "/abends", "PATCH", body={"enabled": True}).status_code == 422
    assert (
        call(api, "/abends", "PATCH", body={"base_revision": "x", "enabled": True}).status_code
        == 422
    )
    assert call(api, "/abends", "PUT", body={"base_revision": 3}).status_code == 422
    assert api.calls == []


# -- the section store of the integration service -----------------------------------------


def test_save_section_activates_and_the_content_keeps_the_rest(tmp_path):
    async def body(versions):
        service = service_of(versions, FakeHooks())
        first = await service.save_section("automations", [rule()], None)
        assert first.ok
        stored = await service.stored_section("automations")
        stale = await service.save_section("automations", [], None)
        again = await service.save_section("automations", [rule("b")], first.revision)
        return first, stored, stale, again, await content_of(versions, again.revision)

    first, stored, stale, again, content = scenario(tmp_path, body)
    assert stored == (first.revision, [rule()])
    assert (stale.ok, stale.code) == (False, "stale_revision")
    assert again.ok and content["automations"] == [rule("b")]


def test_save_section_refuses_an_invalid_section(tmp_path):
    async def body(versions):
        service = service_of(versions, FakeHooks())
        return await service.save_section("automations", [rule(trigger=[])], None)

    result = scenario(tmp_path, body)
    assert (result.ok, result.code) == (False, "invalid")
    assert result.issues


def test_the_listing_can_be_sent_as_json_with_a_time_of_the_last_firing():
    import json

    _sections, service = service_with(Sections(3, [rule("a")]), states=[status("a")])
    listing = run(service.listing())
    assert json.loads(json.dumps(listing))["items"][0]["status"]["last_fired"] == (
        "2026-11-29T00:00:00Z"
    )


def test_rules_from_the_file_are_listed_with_their_status():
    sections = Sections(1, [])
    service = AutomationService(sections, lambda: [status("a")], lambda: True, lambda: [rule("a")])
    listing = run(service.listing())
    assert listing["from_yaml"] is True
    assert [item["rule"]["id"] for item in listing["items"]] == ["a"]
    assert listing["items"][0]["status"]["fired"] == 2
