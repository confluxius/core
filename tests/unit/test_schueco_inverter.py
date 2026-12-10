import asyncio
import re
from decimal import Decimal
from types import SimpleNamespace

from confluxius.core.catalog import default_catalog
from confluxius.core.processing import evaluate_group
from confluxius.core.scheduler import point_addresses, reader_options
from confluxius.integrations.schueco.reading import SchuecoReader
from confluxius.integrations.schueco_inverter.plugin import SchuecoInverter
from confluxius.plugin_api import Quality
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profiles import load_profiles

DAYTIME = "   4 387.5  2.08   808 232.5  3.34   776  27    127"  # payload of a real answer

ENTITY_POINTS = {
    "status_code",
    "status",
    "dc_voltage",
    "dc_current",
    "dc_power",
    "ac_voltage",
    "ac_current",
    "ac_power",
    "temperature",
    "energy_today",
}


def sgi():
    profiles, problems = load_profiles(
        BUILTIN_ROOT / "schueco_inverter" / "profiles", default_catalog(), allow_unverified=False
    )
    assert problems == []
    return profiles


def test_profile_loads_without_findings():
    profiles = sgi()
    assert [(p.key, p.manufacturer, p.model) for p in profiles] == [
        ("sgi_3502", "Schüco", "SGI 3502")
    ]


def test_profile_points_and_identify():
    profile = sgi()[0]
    entities = {name for name, point in profile.points.items() if point.entity is not None}
    assert entities == ENTITY_POINTS
    assert profile.points["model"].entity is None
    assert profile.identify.model_point == "model"
    assert re.fullmatch(profile.identify.model_pattern, "SG3502")
    assert not re.fullmatch(profile.identify.model_pattern, "SG5002")
    assert set(profile.variants) == {"serial", "tcp"}


def test_profile_runs_through_the_real_planning():
    profile = sgi()[0]
    for name, variant in profile.variants.items():
        addresses = point_addresses(profile, variant, profile.points)
        requests = SchuecoReader().plan(addresses, reader_options(variant))
        assert sorted(r.key for r in requests) == ["command:0", "command:9"], name
        assert {p for r in requests for p in r.points} == ENTITY_POINTS | {"model"}, name


def test_a_real_answer_through_the_chain():
    profile = sgi()[0]
    variant = profile.variants["serial"]
    fields = DAYTIME.split()
    raws = {
        name: fields[variant.points[name]["field"]]
        for name in ENTITY_POINTS
        if variant.points[name]["command"] == "0"
    }
    outcomes = evaluate_group(profile, variant, raws, last_valid={})
    assert {n: o.quality for n, o in outcomes.items()} == {n: Quality.VALID for n in ENTITY_POINTS}
    assert outcomes["status"].value == "mpp_search"
    assert outcomes["status_code"].value == Decimal(4)
    assert outcomes["ac_power"].value == Decimal(776)
    assert outcomes["dc_current"].value == Decimal("2.08")
    assert outcomes["energy_today"].value == Decimal(127)


def test_energy_today_accepts_drop_after_startup_answer():
    profile = sgi()[0]
    variant = profile.variants["serial"]
    last = {}
    seen = []
    for raw in ("3111", "0", "5"):
        outcome = evaluate_group(profile, variant, {"energy_today": raw}, last_valid=last)[
            "energy_today"
        ]
        seen.append((outcome.value, outcome.quality))
        if outcome.quality is Quality.VALID:
            last = {"energy_today": outcome.value}
    assert seen == [
        (Decimal(3111), Quality.VALID),
        (Decimal(0), Quality.VALID),
        (Decimal(5), Quality.VALID),
    ]


def discovered(instance_id, profile, variant):
    plugin = SchuecoInverter()
    context = SimpleNamespace(
        instance_id=instance_id,
        settings={"interval_seconds": 5},
        profile=profile,
        variant=variant,
    )
    asyncio.run(plugin.setup(context))
    return asyncio.run(plugin.discover())


def test_discover_uses_instance_id_as_device_key():
    profile = sgi()[0]
    discovery = discovered("sgi_a", profile, profile.variants["tcp"])
    assert discovery.device_key == "sgi_a"
    assert {e.point for e in discovery.entities} == ENTITY_POINTS
    assert [g.interval_seconds for g in discovery.read_groups] == [5]


def test_discover_without_profile_reads_nothing():
    discovery = discovered("sgi_b", None, None)
    assert discovery.device_key == "sgi_b"
    assert discovery.read_groups == ()


def test_the_wizard_offers_the_bus_directly_and_behind_a_network_adapter():
    attachment = SchuecoInverter.wizard.attachment
    assert attachment.adapter == "schueco" and tuple(attachment.kinds) == ("serial", "tcp")
    (mode,) = attachment.tcp_modes
    assert (mode.adapter, mode.serial_bus) == ("schueco", True)
