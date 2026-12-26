"""Who the device of one run is: read at the start, asked again while the instance runs."""

import asyncio
from types import SimpleNamespace

import pytest
from test_host_identity import profile  # noqa: F401 - the fixture

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry
from confluxius.plugin_api import PluginError, discovery_from_profile
from confluxius.plugin_api.vocabulary import Quality
from confluxius.plugins import device_identity
from confluxius.plugins.device_identity import DeviceIdentity, identity_job


class Case:
    def __init__(self, profile, monkeypatch, *answers, stored="", job=True):  # noqa: F811
        self.clock = FakeClock()
        self.answers = list(answers)  # firmware texts or errors, the last one stays
        self.reads = 0
        self.registered = []
        self.planned = []
        self.plans = True
        self.offline = False
        registry = Registry(default_catalog())
        uid = registry.add_device("dev", "SN1", name="X", firmware=stored).uid
        variant = profile.variants["modbus"]
        monkeypatch.setattr(device_identity, "run_once", self.run)
        self.identity = DeviceIdentity(
            "inst",
            discovery_from_profile(profile, variant, device_key="SN1", interval_seconds=10),
            profile,
            [profile],
            SimpleNamespace(
                offline_expected=lambda: self.offline,
                group=SimpleNamespace(points=("model_text", "firmware_text")),
            )
            if job
            else None,
            clock=self.clock,
            registry=registry,
            device_uid=uid,
            read_budget=5.0,
        )

    async def run(self, job, *, priority, clock):
        self.reads += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        value = SimpleNamespace(quality=Quality.VALID, value=answer)
        points = {} if answer is None else {"firmware_text": (None, value)}
        return SimpleNamespace(error="timeout" if answer is None else None, points=points)

    def register(self, discovery):
        self.registered.append(points_of(discovery))

    def renew(self, discovery):
        self.planned.append(points_of(discovery))
        return self.plans

    async def watch(self, *seconds):
        await self.identity.read_first()
        self.identity.watch(self.register, self.renew)
        for wait in seconds:
            await self.clock.advance(wait)


def points_of(discovery):
    return [entity.point for entity in discovery.entities]


ALL = ["ac_power", "battery_power"]


@pytest.mark.parametrize(
    ("answer", "stored", "firmware", "points"),
    [
        ("2.1", "", "2.1", ALL),
        ("1.5", "2.0", "1.5", ALL[:1]),  # what the device says counts, not the registry
        (None, "2.0", "2.0", ALL),
        (ValueError("x"), "2.0", "2.0", ALL),
        (None, "", None, ALL[:1]),
    ],
)
def test_the_first_read_leaves_out_what_the_firmware_does_not_have(
    profile,  # noqa: F811
    monkeypatch,
    answer,
    stored,
    firmware,
    points,
):
    case = Case(profile, monkeypatch, answer, stored=stored)
    assert points_of(asyncio.run(case.identity.read_first())) == points
    assert case.identity.report.identity.firmware == firmware


def test_without_a_job_the_registry_speaks_and_nothing_is_asked_again(profile, monkeypatch):  # noqa: F811
    async def scenario():
        case = Case(profile, monkeypatch, "2.1", stored="2.0", job=False)
        await case.watch(100_000)
        await case.identity.cancel()  # there is no task: nothing to end
        return case

    case = asyncio.run(scenario())
    assert case.reads == 0 and case.identity.report.identity.firmware == "2.0"


def test_a_new_firmware_renews_the_plan_before_the_device_is_registered(profile, monkeypatch):  # noqa: F811
    async def scenario():
        case = Case(profile, monkeypatch, "1.5", "2.1")
        await case.watch(86_400)
        await case.identity.cancel()
        await case.clock.advance(200_000)
        return case

    case = asyncio.run(scenario())
    assert (case.planned, case.registered, case.reads) == ([ALL], [ALL], 2)


def test_a_plan_that_fails_changes_nothing_and_is_tried_again(profile, monkeypatch):  # noqa: F811
    async def scenario():
        case = Case(profile, monkeypatch, "1.5", "2.1")
        case.plans = False
        await case.watch(86_400, 600)
        await case.identity.cancel()
        return case

    case = asyncio.run(scenario())
    assert (len(case.planned), case.registered) == (2, [])
    assert case.identity.report.identity.firmware == "1.5"


def test_it_waits_while_the_device_is_expected_to_be_silent(profile, monkeypatch):  # noqa: F811
    async def scenario():
        case = Case(profile, monkeypatch, None, "1.5")
        case.offline = True
        await case.watch(30, 60, 60)
        held = case.reads
        case.offline = False
        await case.clock.advance(60)
        await case.identity.cancel()
        return held, case.reads

    assert asyncio.run(scenario()) == (1, 2)


def test_it_ends_silently_when_the_context_is_closed(profile, monkeypatch, caplog):  # noqa: F811
    async def scenario():
        case = Case(profile, monkeypatch, "1.5", PluginError("closed"))
        await case.watch(86_400, 86_400, 86_400)
        return case.reads

    assert asyncio.run(scenario()) == 2 and "identification" not in caplog.text


def test_a_job_that_cannot_be_planned_is_no_reason_to_fail(profile, caplog):  # noqa: F811
    def broken(group):
        raise ValueError("secret text")

    assert identity_job("inst", profile, profile.variants["modbus"], broken) is None
    assert "not planned: ValueError" in caplog.text and "secret" not in caplog.text
