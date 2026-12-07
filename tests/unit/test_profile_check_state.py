"""The state of the profile check of an instance: what the host knows and what the list of
integrations tells."""

import asyncio
from dataclasses import replace

import pytest
from test_host_scheduling import PROFILE, Device, FakeScheduler, build, run_host
from test_web_access import VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.plugin_api import Verification
from confluxius.plugins.host import HostSettings
from confluxius.plugins.identity import Identity, IdentityReport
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
    return host, host.profile_check_state("inst")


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
    inst.identity_report = IdentityReport(identity=Identity("EX", "B", None, (2,), True))
    assert host.profile_check_state("inst") == "firmware_changed"
    inst.identity_report = IdentityReport(identity=Identity("EX", "A", None, (1,), True))
    assert host.profile_check_state("inst") == "confirmed"


def test_an_unknown_instance_needs_no_check():
    host, _ = state_of()
    assert host.profile_check_state("nothing") == "not_required"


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
    assert host.profile_check_record("inst") == {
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
    assert host.profile_check_record("inst") is None
    assert host.profile_check_record("nothing") is None


def test_the_listing_carries_the_record_or_none():
    entry = {"profile": "ex_1000", "compared": ["ac_power"]}
    assert listing(profile_check=entry)["profile_check"] == entry
    assert listing()["profile_check"] is None
