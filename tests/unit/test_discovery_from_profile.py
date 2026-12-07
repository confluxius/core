from test_readplan import ex_profile  # noqa: F401 - fixture

from confluxius.plugin_api import ReadGroup, discovery_from_profile


def test_discovery_from_profile(ex_profile):  # noqa: F811
    discovery = discovery_from_profile(ex_profile, ex_profile.variants["modbus"], device_key="sn1")
    assert discovery.device_key == "sn1"
    assert discovery.name == "Example EX-1000"
    assert {e.point for e in discovery.entities} == {"ac_power", "charge_limit"}
    assert discovery.read_groups == (
        ReadGroup(name="main", points=("ac_power", "charge_limit"), interval_seconds=10.0),
    )
    assert [w.point for w in discovery.write_points] == ["charge_limit"]


def test_discovery_skips_unsupported_points_in_the_group(ex_profile):  # noqa: F811
    discovery = discovery_from_profile(
        ex_profile,
        ex_profile.variants["http"],
        device_key="sn1",
        name="Roof",
        interval_seconds=5,
    )
    assert discovery.name == "Roof"
    assert discovery.read_groups == (
        ReadGroup(name="main", points=("ac_power",), interval_seconds=5),
    )
