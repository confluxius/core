"""Identification of a device: reading the texts, firmware filter, checks and suggestions."""

from datetime import UTC, datetime
from decimal import Decimal

from confluxius.core.processing import Outcome
from confluxius.core.scheduler import LastRun
from confluxius.plugin_api import (
    Capability,
    DeviceProfile,
    Discovery,
    EntityDescription,
    EntityType,
    ProfileIdentify,
    ProfilePoint,
    ProfileVariant,
    ReadGroup,
    Verification,
    WritePoint,
)
from confluxius.plugin_api.vocabulary import Quality
from confluxius.plugins.identity import (
    UNKNOWN,
    Identity,
    firmware_excluded,
    identity_from_run,
    profile_checks,
    restrict_discovery,
    suggest_profiles,
)

DECODE = {"decode": {"type": "u16"}}


def entity(point):
    return EntityDescription(
        point=point,
        name=f"entity.{point}",
        entity_type=EntityType.SENSOR,
        measurement_class="power",
        unit="W",
    )


def point(name, *, entity_point=False, stages=None, start=None, end=None):
    return ProfilePoint(
        name=name,
        entity=entity(name) if entity_point else None,
        stages=stages or DECODE,
        firmware_from=start,
        firmware_to=end,
    )


def profile(points, *, key="p", identify=None, firmware=(None, None)):
    variant = ProfileVariant(
        name="v", transport="modbus", points={p.name: {"address": i} for i, p in enumerate(points)}
    )
    return DeviceProfile(
        key=key,
        manufacturer="m",
        model="m",
        firmware_from=firmware[0],
        firmware_to=firmware[1],
        verification=Verification.FIELD_TESTED,
        points={p.name: p for p in points},
        variants={"v": variant},
        test_cases=(),
        identify=identify,
    )


def test_excluded_points_out_of_range():
    p = profile([point("old", entity_point=True), point("new", entity_point=True, start="2.0")])
    assert firmware_excluded(p, (1, 5)) == {"new"}
    assert firmware_excluded(p, (2, 0)) == frozenset()


def test_unknown_firmware_excludes_ranged_points_only():
    p = profile(
        [
            point("plain", entity_point=True),
            point("from", entity_point=True, start="2.0"),
            point("to", entity_point=True, end="3.0"),
        ]
    )
    assert firmware_excluded(p, None) == {"from", "to"}


def test_exclusion_is_transitive():
    stages = {**DECODE, "combine": {"op": "pow10", "with": "scale"}}
    deeper = {**DECODE, "combine": {"op": "pow10", "with": "power"}}
    p = profile(
        [
            point("scale", start="2.0"),
            point("power", entity_point=True, stages=stages),
            point("shown", entity_point=True, stages=deeper),
            point("other", entity_point=True),
        ]
    )
    assert firmware_excluded(p, (1, 0)) == {"scale", "power", "shown"}


def test_identification_points_are_never_excluded():
    ident = ProfileIdentify(firmware_point="fw")
    p = profile([point("fw", start="2.0"), point("x", entity_point=True)], identify=ident)
    assert firmware_excluded(p, (1, 0)) == frozenset()


def test_restrict_discovery_removes_everywhere():
    discovery = Discovery(
        device_key="SN1",
        name="D",
        firmware="",
        entities=(entity("keep"), entity("gone")),
        read_groups=(
            ReadGroup(name="a", points=("keep", "gone", "helper")),
            ReadGroup(name="b", points=("gone",)),
        ),
        write_points=(
            WritePoint(point="keep", minimum=Decimal(0), maximum=Decimal(1)),
            WritePoint(point="gone", minimum=Decimal(0), maximum=Decimal(1)),
        ),
        capabilities=(Capability(key="k", point="keep"), Capability(key="g", point="gone")),
    )
    restricted = restrict_discovery(discovery, frozenset({"gone"}), UNKNOWN)
    assert [e.point for e in restricted.entities] == ["keep"]
    assert [(g.name, g.points) for g in restricted.read_groups] == [("a", ("keep", "helper"))]
    assert [w.point for w in restricted.write_points] == ["keep"]
    assert [c.key for c in restricted.capabilities] == ["k"]
    assert restricted.firmware == "" and restricted.model == ""


def test_restrict_keeps_registry_firmware():
    discovery = Discovery(device_key="SN1", name="D", entities=(entity("keep"),))
    restricted = restrict_discovery(
        discovery, frozenset(), Identity(None, "2.1", None, (2, 1), False)
    )
    assert restricted.firmware == "2.1"
    assert restricted.model == ""


def test_restrict_takes_the_model_from_the_identity():
    discovery = Discovery(device_key="SN1", name="D", model="from profile")
    restricted = restrict_discovery(
        discovery, frozenset(), Identity("EX-9", None, None, None, True)
    )
    assert restricted.model == "EX-9"


def test_checks_and_suggestions():
    a = profile(
        [point("m")],
        key="a_profile",
        identify=ProfileIdentify(model_point="m", model_pattern="A.*"),
    )
    b = profile(
        [point("m")],
        key="b_profile",
        identify=ProfileIdentify(model_point="m", model_pattern="B.*"),
    )
    identity = Identity("B7", None, None, None, True)
    assert profile_checks(a, identity) == ("model_mismatch",)
    assert profile_checks(b, identity) == ()
    assert suggest_profiles([a, b], identity) == ("b_profile",)


def test_model_text_over_64_characters_is_a_mismatch_without_matching():
    ident = ProfileIdentify(model_point="m", model_pattern=".*")
    p = profile([point("m")], identify=ident)
    assert profile_checks(p, Identity("x" * 65, None, None, None, True)) == ("model_mismatch",)
    assert profile_checks(p, Identity("x" * 64, None, None, None, True)) == ()


def test_unread_model_is_no_mismatch():
    ident = ProfileIdentify(model_point="m", model_pattern="A.*")
    p = profile([point("m")], identify=ident)
    assert profile_checks(p, UNKNOWN) == ()


def test_firmware_checks_follow_the_range_of_the_profile():
    p = profile([point("m")], firmware=("1.0", "2.0"))
    assert profile_checks(p, Identity(None, "3.0", None, (3, 0), True)) == (
        "firmware_out_of_range",
    )
    assert profile_checks(p, Identity(None, "1.5", None, (1, 5), True)) == ()
    assert profile_checks(p, Identity("x", None, None, None, True)) == ("firmware_unknown",)


def test_nothing_is_suggested_when_nothing_was_read():
    p = profile([point("m")], identify=ProfileIdentify(model_point="m"))
    assert suggest_profiles([p], UNKNOWN) == ()


def run(values):
    points = {
        name: (None, Outcome(value, quality, None, ())) for name, (value, quality) in values.items()
    }
    return LastRun(
        group="identify",
        started_at=datetime(2026, 1, 1, tzinfo=UTC),
        duration_seconds=0.1,
        error=None,
        points=points,
    )


IDENT = ProfileIdentify(
    model_point="model",
    firmware_point="fw",
    firmware_pattern=r"V(\d+)\.(\d+)",
    serial_point="serial",
)
IDENT_PROFILE = profile(
    [point("model"), point("fw"), point("serial")],
    identify=IDENT,
)


def test_identity_from_run_reads_valid_points():
    result = identity_from_run(
        IDENT_PROFILE,
        run(
            {
                "model": ("EX-1", Quality.VALID),
                "fw": ("V2.1", Quality.VALID),
                "serial": ("S1", Quality.VALID),
            }
        ),
    )
    assert result == Identity("EX-1", "V2.1", "S1", (2, 1), True)


def test_identity_from_run_ignores_invalid_and_missing_points():
    result = identity_from_run(
        IDENT_PROFILE, run({"model": (None, Quality.UNAVAILABLE), "fw": ("V1.0", Quality.VALID)})
    )
    assert result == Identity(None, "V1.0", None, (1, 0), True)
    assert identity_from_run(IDENT_PROFILE, run({})) == UNKNOWN


def test_identity_from_run_without_identify_is_unknown():
    assert identity_from_run(profile([point("a")]), run({"a": ("x", Quality.VALID)})) == UNKNOWN


def test_firmware_text_that_does_not_match_gives_no_numbers():
    result = identity_from_run(IDENT_PROFILE, run({"fw": ("unknown", Quality.VALID)}))
    assert result == Identity(None, "unknown", None, None, True)
