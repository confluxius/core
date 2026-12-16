"""The `write:` block of a profile point: address, states, readback, interval and persistence."""

from __future__ import annotations

from decimal import Decimal

from confluxius.core.catalog import default_catalog
from confluxius.plugin_api.contracts import WritePoint
from confluxius.plugins import profiles
from confluxius.plugins.profiles import load_profile


def profile_text(
    write="{minimum: 0, maximum: 10, min_interval_seconds: 60}",
    stages="{decode: {type: u16}}",
    addr="{address: 100}",
    unit="W",
    verification="field_tested",
    readback_unit="W",
):
    return f"""\
manufacturer: Example
model: W
verification: {verification}
points:
  p:
    entity: {{name: entity.p, entity_type: number, measurement_class: power, unit: "{unit}"}}
    stages: {stages}
    write: {write}
  r:
    entity: {{name: entity.r, entity_type: sensor, measurement_class: power, unit: "{readback_unit}"}}
    stages: {{decode: {{type: u16}}}}
variants:
  v:
    transport: modbus
    addressing: register
    points:
      p: {addr}
      r: {{address: 200}}
"""


def load(tmp_path, text, allow=False):
    path = tmp_path / "w.yaml"
    path.write_text(text, encoding="utf-8")
    return load_profile(path, default_catalog(), allow_unverified=allow)


def codes(tmp_path, text, allow=False):
    return [p.code for p in load(tmp_path, text, allow)[1]]


def test_write_address_defaults_to_holding_read_address(tmp_path):
    profile, problems = load(tmp_path, profile_text())
    assert problems == []
    assert profile.points["p"].write_spec.address is None


def test_write_address_is_read(tmp_path):
    text = profile_text(
        write="{minimum: 0, maximum: 10, min_interval_seconds: 60, address: {address: 300}}",
        addr="{address: 100, table: input}",
    )
    profile, problems = load(tmp_path, text)
    assert problems == []
    assert profile.points["p"].write_spec.address["address"] == 300


def test_input_register_needs_write_address(tmp_path):
    assert codes(tmp_path, profile_text(addr="{address: 100, table: input}")) == [
        "write_address_missing"
    ]


def test_write_address_must_be_holding_or_coil(tmp_path):
    text = profile_text(
        write="{minimum: 0, maximum: 10, min_interval_seconds: 60,"
        " address: {address: 300, table: input}}"
    )
    assert codes(tmp_path, text) == ["write_address_missing"]


def test_interval_is_required(tmp_path):
    assert codes(tmp_path, profile_text(write="{minimum: 0, maximum: 10}")) == [
        "write_interval_missing"
    ]


def test_persistent_needs_300_seconds(tmp_path):
    short = profile_text(
        write="{minimum: 0, maximum: 10, min_interval_seconds: 60, persistent: true}"
    )
    assert codes(tmp_path, short) == ["write_interval_too_short"]
    ok = profile_text(
        write="{minimum: 0, maximum: 10, min_interval_seconds: 300, persistent: true}"
    )
    profile, problems = load(tmp_path, ok)
    assert problems == [] and profile.points["p"].write_spec.persistent is True


def test_normalize_is_not_reversible(tmp_path):
    text = profile_text(stages="{decode: {type: u16}, normalize: {from_unit: W}}")
    assert codes(tmp_path, text) == ["write_not_reversible"]


def test_limits_must_be_representable(tmp_path):
    step = profile_text(write="{minimum: 0, maximum: 10, step: 0.5, min_interval_seconds: 60}")
    assert codes(tmp_path, step) == ["write_not_representable"]
    negative = profile_text(write="{minimum: -1, maximum: 10, min_interval_seconds: 60}")
    assert codes(tmp_path, negative) == ["write_not_representable"]


def test_values_inside_limits(tmp_path):
    text = profile_text(
        write="{minimum: 0, maximum: 3, values: [0, 1, 5], min_interval_seconds: 60}"
    )
    assert codes(tmp_path, text) == ["write_values_outside"]


def test_values_must_lie_on_the_step_grid(tmp_path):
    text = profile_text(
        write="{minimum: 0, maximum: 10, step: 2, values: [0, 3], min_interval_seconds: 60}"
    )
    assert codes(tmp_path, text) == ["write_values_outside"]


def test_values_are_kept(tmp_path):
    text = profile_text(
        write="{minimum: 0, maximum: 3, values: [0, 1, 3], min_interval_seconds: 60}"
    )
    profile, problems = load(tmp_path, text)
    assert problems == []
    assert [int(v) for v in profile.points["p"].write.values] == [0, 1, 3]


def test_readback_unit_must_match(tmp_path):
    write = "{minimum: 0, maximum: 10, min_interval_seconds: 60, readback: r}"
    assert codes(tmp_path, profile_text(write=write, unit="kW")) == ["readback_unit_mismatch"]
    profile, problems = load(tmp_path, profile_text(write=write))
    assert problems == [] and profile.points["p"].write_spec.readback == "r"


def test_readback_must_name_a_point(tmp_path):
    write = "{minimum: 0, maximum: 10, min_interval_seconds: 60, readback: nothing}"
    assert codes(tmp_path, profile_text(write=write)) == ["unknown_point"]


def test_unverified_drops_write_spec_too(tmp_path):
    profile, problems = load(tmp_path, profile_text(verification="unverified"), allow=True)
    assert problems == []
    assert profile.points["p"].write is None and profile.points["p"].write_spec is None


def test_an_unknown_stage_refuses_writing(tmp_path):
    out = profiles._Collector("w.yaml")
    write = WritePoint(point="p", minimum=Decimal(0), maximum=Decimal(10))
    stages = {"decode": {"type": "u16"}, "rotate": {"by": 1}}
    profiles._check_point_rules("p", stages, None, write, out)
    assert [p.code for p in out.problems] == ["write_not_reversible"]


def test_tolerance_must_be_below_the_step(tmp_path):
    base = "{minimum: 0, maximum: 10, step: 2, min_interval_seconds: 60, tolerance: %s}"
    assert codes(tmp_path, profile_text(write=base % 2)) == ["write_tolerance_too_large"]
    assert codes(tmp_path, profile_text(write=base % "1.5")) == []


def test_tolerance_must_be_below_the_gap_between_values(tmp_path):
    base = "{minimum: 0, maximum: 10, values: [0, 3, 10], min_interval_seconds: 60, tolerance: %s}"
    assert codes(tmp_path, profile_text(write=base % 3)) == ["write_tolerance_too_large"]
    assert codes(tmp_path, profile_text(write=base % 2)) == []
    single = "{minimum: 0, maximum: 10, values: [5], min_interval_seconds: 60, tolerance: 9}"
    assert codes(tmp_path, profile_text(write=single)) == []
