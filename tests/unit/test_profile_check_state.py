"""The state of the profile check of an instance: what the host knows and what the list of
integrations tells."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_host_scheduling import PROFILE, Device, FakeScheduler, build, run_host
from test_web_access import VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.plugin_api import Verification
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.identity import Identity, IdentityReport
from confluxius.plugins.instances import HostSettings
from confluxius.plugins.profile_check import ProfileCheckRecord, profile_content_hash
from confluxius.web.api import create_app
from confluxius.web.provider import IntegrationInfo

UNVERIFIED = replace(PROFILE, verification=Verification.UNVERIFIED)
VARIANT = UNVERIFIED.variants["modbus"]


def record(**changes):
    base = {
        "profile": "ex_1000",
        "variant": "modbus",
        "content_hash": profile_content_hash(UNVERIFIED, VARIANT),
        "model": "EX",
        "firmware": "A",
        "confirmed_at": "2026-12-01T12:00:00Z",
        "compared": ("ac_power",),
    }
    return ProfileCheckRecord(**{**base, **changes})


def state_of(**given):
    host, _ = build(Device, FakeScheduler(), **given)
    return host, host.facts.profile_check_state("inst")


def test_a_verified_profile_needs_no_check():
    assert state_of()[1] == "not_required"


def test_an_unverified_profile_without_a_record_is_unconfirmed():
    assert state_of(profile_obj=UNVERIFIED)[1] == "unconfirmed"


def test_an_unverified_profile_with_its_record_is_confirmed():
    assert state_of(profile_obj=UNVERIFIED, profile_check=record())[1] == "confirmed"


def test_a_record_of_a_changed_profile_is_unconfirmed():
    assert state_of(profile_obj=UNVERIFIED, profile_check=record(content_hash="0" * 64))[1] == (
        "unconfirmed"
    )


def test_the_expert_switch_counts_as_confirmed():
    settings = HostSettings(default_interval=12.0, skip_confirmation=True)
    assert state_of(profile_obj=UNVERIFIED, settings=settings)[1] == "confirmed"


def test_a_changed_firmware_is_reported_and_the_same_firmware_is_not():
    host, _ = state_of(profile_obj=UNVERIFIED, profile_check=record(firmware="A"))
    inst = host._instances["inst"]
    inst.identity = SimpleNamespace(
        report=IdentityReport(identity=Identity("EX", "B", None, (2,), True))
    )
    assert host.facts.profile_check_state("inst") == "firmware_changed"
    inst.identity = SimpleNamespace(
        report=IdentityReport(identity=Identity("EX", "A", None, (1,), True))
    )
    assert host.facts.profile_check_state("inst") == "confirmed"


def test_an_unknown_instance_needs_no_check():
    host, _ = state_of()
    assert host.facts.profile_check_state("nothing") == "not_required"


def listing(**changes):
    info = IntegrationInfo(
        id="inst",
        plugin="dev",
        state="running",
        attempts=0,
        next_retry_in=None,
        problem=None,
        issues=(),
        **changes,
    )
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(FakeProvider(integration_infos=[info]), translator, auth=FakeGate())
    headers = {"Authorization": f"Bearer {VIEWER}"}
    reply = asyncio.run(request(app, "/api/v1/integrations", headers=headers))
    return reply.json()["items"][0]


@pytest.mark.parametrize("state", ["not_required", "confirmed", "firmware_changed", "unconfirmed"])
def test_the_listing_reports_the_state_of_the_check(state):
    assert listing(profile_check_state=state)["profile_check_state"] == state


def test_the_listing_defaults_to_not_required():
    assert listing()["profile_check_state"] == "not_required"


def test_run_host_still_works_with_the_new_arguments():
    host, _ = build(Device, FakeScheduler(), profile_obj=UNVERIFIED, profile_check=record())
    assert run_host(host, host._clock).value == "running"


def test_the_host_hands_out_the_record_of_an_instance():
    host, _ = state_of(profile_obj=UNVERIFIED, profile_check=record())
    assert host.facts.profile_check_record("inst") == {
        "profile": "ex_1000",
        "variant": "modbus",
        "content_hash": profile_content_hash(UNVERIFIED, VARIANT),
        "model": "EX",
        "firmware": "A",
        "confirmed_at": "2026-12-01T12:00:00Z",
        "compared": ["ac_power"],
    }


def test_the_host_has_no_record_for_an_unconfirmed_or_unknown_instance():
    host, _ = state_of(profile_obj=UNVERIFIED)
    assert host.facts.profile_check_record("inst") is None
    assert host.facts.profile_check_record("nothing") is None


def test_the_listing_carries_the_record_or_none():
    entry = {"profile": "ex_1000", "compared": ["ac_power"]}
    assert listing(profile_check=entry)["profile_check"] == entry
    assert listing()["profile_check"] is None


def test_the_host_names_the_profile_in_use_without_a_confirmation():
    host, _ = state_of(profile_obj=UNVERIFIED)
    inst = host._instances["inst"]
    inst.identity = SimpleNamespace(
        report=IdentityReport(Identity("EX-1000", "B", None, None, True))
    )
    assert host.facts.profile_in_use("inst") == {
        "profile": "ex_1000",
        "variant": "modbus",
        "content_hash": profile_content_hash(UNVERIFIED, VARIANT),
        "model": "EX-1000",
        "firmware": "B",
    }


def test_the_profile_in_use_has_empty_model_and_firmware_before_the_device_answered():
    host, _ = state_of(profile_obj=UNVERIFIED)
    assert host.facts.profile_in_use("inst")["model"] == ""
    assert host.facts.profile_in_use("inst")["firmware"] == ""


def test_no_profile_in_use_for_an_unknown_instance():
    host, _ = state_of(profile_obj=UNVERIFIED)
    assert host.facts.profile_in_use("nothing") is None


def test_the_listing_carries_the_profile_in_use():
    used = {
        "profile": "ex_1000",
        "variant": "modbus",
        "content_hash": "h",
        "model": "",
        "firmware": "",
    }
    assert listing(profile_in_use=used)["profile_in_use"] == used
    assert listing()["profile_in_use"] is None


def test_the_host_names_the_kind_of_feedback():
    host, _ = state_of(profile_obj=UNVERIFIED)
    assert host.facts.feedback_kind("inst") == "profile"
    assert host.facts.feedback_kind("nothing") is None
    host, _ = state_of()  # a verified profile: nothing to check, but it may still go wrong
    assert host.facts.feedback_kind("inst") == "profile"


def test_the_listing_carries_the_kind_of_feedback():
    assert listing(feedback="profile")["feedback"] == "profile"
    assert listing()["feedback"] is None


# --- the report of a plugin that receives its values ---------------------------------------------


class Reporting(Device):
    calls = 0
    fails = False

    def feedback_message(self):
        type(self).calls += 1
        if self.fails:
            raise RuntimeError("secret text")
        return {"format": "sml"}


class Failing(Reporting):
    fails = True


def while_running(cls, directory, ask, **given):
    host, clock = build(cls, FakeScheduler(), **given)
    host._instances["inst"].candidate.directory = directory

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        answer = ask(host)
        await host.stop(clock.monotonic() + 5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return answer

    return asyncio.run(scenario())


def ask_both(host):
    return host.facts.feedback_kind("inst"), host.facts.feedback_message("inst")


def test_a_built_in_plugin_with_the_method_reports_a_message():
    assert while_running(Reporting, BUILTIN_ROOT / "meter", ask_both) == (
        "message",
        {"format": "sml", "plugin_version": "1.0.0"},
    )


def test_a_foreign_plugin_is_never_asked(tmp_path, monkeypatch):
    monkeypatch.setattr(Reporting, "calls", 0)
    assert while_running(Reporting, tmp_path / "meter", ask_both) == ("profile", None)
    assert Reporting.calls == 0


def test_a_profile_check_goes_before_a_message():
    kind = while_running(
        Reporting,
        BUILTIN_ROOT / "meter",
        lambda host: host.facts.feedback_kind("inst"),
        profile_obj=UNVERIFIED,
    )
    assert kind == "profile"


def test_a_failing_report_answers_nothing_and_logs_only_the_type(caplog):
    answer = while_running(Failing, BUILTIN_ROOT / "meter", ask_both)
    assert answer == ("message", None)
    assert "RuntimeError" in caplog.text and "secret text" not in caplog.text


def test_a_stopped_or_unknown_instance_reports_nothing():
    host, _ = build(Reporting, FakeScheduler())
    host._instances["inst"].candidate.directory = BUILTIN_ROOT / "meter"
    assert host.facts.feedback_message("inst") is None
    assert host.facts.feedback_message("nothing") is None
