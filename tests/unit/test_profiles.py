from decimal import Decimal

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.plugins.profiles import load_profile, load_profiles

EXAMPLE = """\
manufacturer: Example
model: EX-1000
firmware: {from: "1.0", to: null}
verification: field_tested          # verified_document | field_tested | unverified
defaults: {byte_order: big, word_order: big}
points:
  power_scale:
    helper: true
    stages: {decode: {type: s16}}
  ac_power:
    entity: {name: entity.ac_power, entity_type: sensor, measurement_class: power, unit: W,
             role: pv_production}
    stages:
      decode: {type: s16}
      invalid: [-32768]
      combine: {op: pow10, with: power_scale}
      plausible: {min: 0, max: 12000}
      normalize: {from_unit: W}
  charge_limit:
    entity: {name: entity.charge_limit, entity_type: number, measurement_class: power, unit: W}
    stages: {decode: {type: u16}}
    write: {minimum: 0, maximum: 5000, step: 100, confirm_seconds: 30, tolerance: 50,
            min_interval_seconds: 60}
variants:
  modbus:
    transport: modbus
    addressing: register
    points:
      ac_power: {address: 30775}
      power_scale: {address: 30776}
      charge_limit: {address: 40100}
    no_read_together: [[charge_limit, ac_power]]
  http:
    transport: http
    addressing: path
    options: {request: /status}
    points:
      ac_power: {path: data.ac.power}
      power_scale: {path: data.ac.scale}
    unsupported: [charge_limit]
test_cases:
  - {variant: modbus, point: ac_power, raw: {ac_power: [500], power_scale: [1]}, expected: "5000"}
"""


def load(tmp_path, text, allow=False):
    path = tmp_path / "ex_1000.yaml"
    path.write_text(text, encoding="utf-8")
    return load_profile(path, default_catalog(), allow_unverified=allow)


def test_loads_example_profile(tmp_path):
    profile, problems = load(tmp_path, EXAMPLE)
    assert problems == []
    assert profile.key == "ex_1000"
    assert profile.entity_points() == {"ac_power", "charge_limit"}
    assert profile.points["power_scale"].entity is None
    assert profile.write_points()["charge_limit"].maximum == Decimal(5000)
    assert profile.variants["http"].unsupported == {"charge_limit"}


def test_unverified_profile_is_never_writable(tmp_path):
    text = EXAMPLE.replace("verification: field_tested", "verification: unverified")
    profile, problems = load(tmp_path, text)
    assert profile is None and [p.code for p in problems] == ["unverified_not_allowed"]
    profile, problems = load(tmp_path, text, allow=True)
    assert problems == [] and profile.writable is False and profile.write_points() == {}
    assert all(point.write is None for point in profile.points.values())
    # the write limits of an unverified profile are still validated
    broken = text.replace("maximum: 5000", "maximum: -1")
    _, problems = load(tmp_path, broken, allow=True)
    assert [p.code for p in problems] == ["write_invalid"]


def test_unknown_point_references(tmp_path):
    text = EXAMPLE.replace("with: power_scale", "with: missing_scale")
    _, problems = load(tmp_path, text)
    assert [(p.code, p.path) for p in problems] == [
        ("unknown_point", ("points", "ac_power", "stages", "combine", "with"))
    ]


def test_point_must_be_entity_or_helper(tmp_path):
    text = EXAMPLE.replace("    helper: true\n", "")
    _, problems = load(tmp_path, text)
    assert [(p.code, p.path) for p in problems] == [("entity_or_helper", ("points", "power_scale"))]


def test_entity_description_is_checked_against_catalog(tmp_path):
    text = EXAMPLE.replace("unit: W,\n             role", "unit: kWh,\n             role")
    _, problems = load(tmp_path, text)
    assert [(p.code, p.params) for p in problems] == [
        ("entity_invalid", {"reason": "unit_not_allowed"})
    ]


def test_unknown_stage_and_type(tmp_path):
    text = EXAMPLE.replace("invalid: [-32768]", "magic: [1]").replace("{type: u16}", "{type: u17}")
    codes = sorted(p.code for p in load(tmp_path, text)[1])
    assert codes == ["unknown_stage", "unknown_type"]


def test_test_case_must_match_variant_addresses(tmp_path):
    text = EXAMPLE.replace("variant: modbus, point: ac_power", "variant: http, point: ac_power")
    _, problems = load(tmp_path, text)
    assert [p.code for p in problems] == ["test_case_invalid"]  # http does not address power_scale


def test_broken_yaml_is_a_problem_not_an_exception(tmp_path):
    _, problems = load(tmp_path, "points: [unclosed\n")
    assert [p.code for p in problems] == ["yaml_syntax"]
    assert problems[0].path == () and problems[0].params == {}


def test_a_control_character_is_a_problem_not_an_exception(tmp_path):
    _, problems = load(tmp_path, "manufacturer: x\nmodel: a\x07\n")
    assert [(p.code, p.line) for p in problems] == [("yaml_syntax", 2)]


def test_yaml_syntax_error_has_line(tmp_path):
    _, problems = load(tmp_path, "manufacturer: x\nmodel: [unclosed\n")
    # PyYAML reports the unclosed flow sequence at the end of the input (line 3)
    assert problems[0].line is not None
    assert problems[0].line == 3


def test_schema_problem_has_line(tmp_path):
    text = EXAMPLE.replace("model: EX-1000", "model: [a]")
    _, problems = load(tmp_path, text)
    assert [(p.code, p.path, p.line) for p in problems] == [("wrong_type", ("model",), 2)]


def test_problem_without_own_line_uses_nearest_parent(tmp_path):
    text = EXAMPLE.replace("unsupported: [charge_limit]", "unsupported: [nothing]")
    _, problems = load(tmp_path, text)
    line = text.splitlines().index("    unsupported: [nothing]") + 1
    assert problems[0].line == line


def test_unknown_unsupported_point_path(tmp_path):
    text = EXAMPLE.replace("unsupported: [charge_limit]", "unsupported: [nope]")
    _, problems = load(tmp_path, text)
    assert [p.path for p in problems] == [("variants", "http", "unsupported", "nope")]


def test_helper_cannot_be_written(tmp_path):
    text = EXAMPLE.replace(
        "    stages: {decode: {type: s16}}\n  ac_power",
        "    stages: {decode: {type: s16}}\n"
        "    write: {minimum: 0, maximum: 1, min_interval_seconds: 60}\n  ac_power",
    )
    _, problems = load(tmp_path, text)
    assert [(p.code, p.path) for p in problems] == [
        ("helper_not_writable", ("points", "power_scale", "write"))
    ]


def test_invalid_write_limits(tmp_path):
    text = EXAMPLE.replace("minimum: 0, maximum: 5000", "minimum: 9000, maximum: 5000")
    _, problems = load(tmp_path, text)
    assert [(p.code, p.path) for p in problems] == [
        ("write_invalid", ("points", "charge_limit", "write"))
    ]


def test_unknown_point_in_variant_lists(tmp_path):
    text = EXAMPLE.replace("unsupported: [charge_limit]", "unsupported: [nothing]")
    _, problems = load(tmp_path, text)
    assert [(p.code, p.path) for p in problems] == [
        ("unknown_point", ("variants", "http", "unsupported", "nothing"))
    ]


def test_loaded_profile_is_read_only(tmp_path):
    profile, _ = load(tmp_path, EXAMPLE)
    with pytest.raises(TypeError):
        profile.points["ac_power"].stages["decode"]["type"] = "u16"
    with pytest.raises(TypeError):
        profile.variants["http"].points["ac_power"]["field"] = "x"


def test_load_profiles_reads_directory(tmp_path):
    (tmp_path / "a.yaml").write_text(EXAMPLE, encoding="utf-8")
    (tmp_path / "b.yaml").write_text("points: [unclosed\n", encoding="utf-8")
    profiles, problems = load_profiles(tmp_path, default_catalog(), allow_unverified=False)
    assert [p.key for p in profiles] == ["a"]
    assert [(p.file, p.code) for p in problems] == [("b.yaml", "yaml_syntax")]


def test_deeply_nested_file_is_a_problem_not_a_crash(tmp_path):
    text = "points: " + "[" * 5000 + "]" * 5000 + "\n"
    profile, problems = load(tmp_path, text)
    assert profile is None
    assert [p.code for p in problems] == ["too_deeply_nested"]


# ---- plan 5a, task 4: addressing, stages, references, setup, test-case raw data ----


def mini(
    addressing="register",
    addr="{address: 1}",
    stages="{decode: {type: u16}}",
    unit="W",
    extra_points="",
    variant_extra="",
    cases="",
    top="",
    point_extra="",
):
    return f"""\
manufacturer: Example
model: M
verification: field_tested
{top}points:
  p:
    entity: {{name: entity.p, entity_type: sensor, measurement_class: power, unit: {unit}}}
    stages: {stages}
{point_extra}{extra_points}variants:
  v:
    transport: modbus
    addressing: {addressing}
    points:
      p: {addr}
{variant_extra}{cases}"""


def first(tmp_path, text):
    profile, problems = load(tmp_path, text)
    assert problems, "expected a problem"
    return profile, problems[0]


def test_variant_needs_addressing(tmp_path):
    text = mini().replace("    addressing: register\n", "")
    _, p = first(tmp_path, text)
    assert (p.code, p.path) == ("required", ("variants", "v", "addressing"))


def test_unknown_addressing(tmp_path):
    _, p = first(tmp_path, mini(addressing="mqtt"))
    assert (p.code, p.path) == ("unknown_addressing", ("variants", "v", "addressing"))


def test_register_address_out_of_range(tmp_path):
    _, p = first(tmp_path, mini(addr="{address: 70000}"))
    assert (p.code, p.path) == ("too_large", ("variants", "v", "points", "p", "address"))


def test_register_length_only_for_strings(tmp_path):
    _, p = first(tmp_path, mini(addr="{address: 1, length: 2}"))
    assert (p.code, p.path, p.params["reason"]) == (
        "address_invalid",
        ("variants", "v", "points", "p"),
        "length_only_for_string",
    )


def test_string_needs_length(tmp_path):
    _, p = first(tmp_path, mini(stages="{decode: {type: string}}"))
    assert (p.code, p.params["reason"]) == ("address_invalid", "length_required")


def test_coil_needs_bool(tmp_path):
    _, p = first(tmp_path, mini(addr="{address: 1, table: coil}"))
    assert (p.code, p.path) == ("type_not_addressable", ("variants", "v", "points", "p"))


def test_field_address(tmp_path):
    _, p = first(tmp_path, mini(addressing="field", addr="{command: QPIGS}"))
    assert (p.code, p.path) == ("required", ("variants", "v", "points", "p", "field"))


def test_field_char_must_not_be_negative(tmp_path):
    _, p = first(tmp_path, mini(addressing="field", addr="{command: QPIGS, field: 1, char: -1}"))
    assert (p.code, p.path) == ("too_small", ("variants", "v", "points", "p", "char"))


def test_field_char_is_accepted(tmp_path):
    profile, problems = load(
        tmp_path, mini(addressing="field", addr="{command: QPIGS, field: 1, char: 3}")
    )
    assert not problems
    assert profile.variants["v"].points["p"]["char"] == 3


def test_offset_address(tmp_path):
    text = mini(addressing="offset", addr='{command: "42", offset: -1}')
    _, p = first(tmp_path, text)
    assert (p.code, p.path) == ("too_small", ("variants", "v", "points", "p", "offset"))


def test_path_address(tmp_path):
    _, p = first(tmp_path, mini(addressing="path", addr='{path: "a..b"}'))
    assert (p.code, p.params["reason"]) == ("address_invalid", "empty_segment")


def test_stage_schema_is_checked(tmp_path):
    _, p = first(tmp_path, mini(stages="{decode: {type: u16}, scale: {divisor: x}}"))
    assert (p.code, p.path) == ("wrong_type", ("points", "p", "stages", "scale", "divisor"))


def test_malformed_stage_specs_are_rejected(tmp_path):
    for stages, code in (
        ("{decode: {type: u16}, combine: {with: h}}", "required"),
        ("{decode: {type: u16}, combine: {op: add}}", "required"),
        ("{decode: {type: u16}, formula: 5}", "wrong_type"),
        ("{decode: {type: u16}, formula: {}}", "required"),
        ("{decode: {type: u16}, scale: 3}", "wrong_type"),
        ("{decode: {type: u16}, map: {values: [1]}}", "stage_invalid"),
        ("{decode: {type: u16}, postprocess: 3}", "stage_invalid"),
    ):
        profile, problems = load(tmp_path, mini(stages=stages))
        assert profile is None and problems[0].code == code, stages
        assert problems[0].path[:3] == ("points", "p", "stages")


def test_map_float_key_rejected(tmp_path):
    profile, p = first(tmp_path, mini(stages="{decode: {type: u16}, map: {values: {1.5: a}}}"))
    assert profile is None
    assert p.code == "map_key_not_integer"


def test_reference_cycle(tmp_path):
    extra = (
        "  a:\n    helper: true\n"
        "    stages: {decode: {type: u16}, combine: {op: add, with: b}}\n"
        "  b:\n    helper: true\n"
        "    stages: {decode: {type: u16}, combine: {op: add, with: a}}\n"
    )
    _, p = first(tmp_path, mini(extra_points=extra))
    assert (p.code, p.path) == ("reference_cycle", ("points", "a", "stages"))


def test_formula_syntax(tmp_path):
    _, p = first(tmp_path, mini(stages="{decode: {type: u16}, formula: {expr: 'a +'}}"))
    assert (p.code, p.params["position"]) == ("formula_invalid", 3)


def test_formula_unknown_name(tmp_path):
    _, p = first(tmp_path, mini(stages="{decode: {type: u16}, formula: {expr: 'x * 2'}}"))
    assert (p.code, p.path) == ("unknown_point", ("points", "p", "stages", "formula", "expr"))


def test_postprocess_exclusive(tmp_path):
    stages = "{decode: {type: u16}, postprocess: true, scale: {divisor: 10}}"
    _, p = first(tmp_path, mini(stages=stages))
    assert p.code == "postprocess_exclusive"


def test_reference_to_postprocess_is_rejected(tmp_path):
    extra = "  h:\n    helper: true\n    stages: {decode: {type: u16}, postprocess: true}\n"
    stages = "{decode: {type: u16}, combine: {op: add, with: h}}"
    _, p = first(tmp_path, mini(stages=stages, extra_points=extra))
    assert (p.code, p.path) == ("reference_to_postprocess", ("points", "p", "stages"))
    stages = "{decode: {type: u16}, formula: {expr: 'h * 2'}}"
    _, p = first(tmp_path, mini(stages=stages, extra_points=extra))
    assert p.code == "reference_to_postprocess"


def test_write_not_reversible(tmp_path):
    point = "    write: {minimum: 0, maximum: 10, min_interval_seconds: 60}\n"
    stages = "{decode: {type: u16}, formula: {expr: 'p * 2'}}"
    _, p = first(tmp_path, mini(stages=stages, point_extra=point))
    assert p.code == "write_not_reversible"


def test_unit_conversion_unknown(tmp_path):
    _, p = first(tmp_path, mini(stages="{decode: {type: u16}, normalize: {from_unit: V}}"))
    assert p.code == "unit_conversion_unknown"


def test_known_unit_conversion_loads(tmp_path):
    stages = "{decode: {type: u16}, normalize: {from_unit: kW}}"
    profile, problems = load(tmp_path, mini(stages=stages))
    assert problems == [] and profile is not None


def test_helper_not_addressed(tmp_path):
    extra = "  h:\n    helper: true\n    stages: {decode: {type: u16}}\n"
    stages = "{decode: {type: u16}, combine: {op: add, with: h}}"
    _, p = first(tmp_path, mini(stages=stages, extra_points=extra))
    assert (p.code, p.path) == ("helper_not_addressed", ("variants", "v", "points", "p"))
    # an unsupported point is not addressed, so it needs no helper
    text = mini(stages=stages, extra_points=extra, variant_extra="    unsupported: [p]\n")
    assert "p: {address: 1}" in text
    _, problems = load(tmp_path, text)
    assert problems == []


def test_setup_defaults_checked(tmp_path):
    extra = "    setup: {defaults: {parity: X}}\n"
    _, p = first(tmp_path, mini(variant_extra=extra))
    assert (p.code, p.path) == ("not_in_choices", ("variants", "v", "setup", "defaults", "parity"))


def test_setup_is_loaded(tmp_path):
    extra = (
        "    setup:\n      hints: [hint.a]\n      quirks: [quirk.b]\n"
        "      defaults: {baudrate: 19200, address: 3}\n"
        "    options: {max_gap: 4}\n"
    )
    profile, problems = load(tmp_path, mini(variant_extra=extra))
    assert problems == []
    variant = profile.variants["v"]
    assert variant.setup.hints == ("hint.a",) and variant.setup.quirks == ("quirk.b",)
    assert dict(variant.setup.defaults) == {"baudrate": 19200, "address": 3}
    assert dict(variant.options) == {"max_gap": 4}


def test_a_variant_may_name_its_pause(tmp_path):
    extra = "    setup: {min_pause_seconds: 0.85}\n"
    profile, problems = load(tmp_path, mini(variant_extra=extra))
    assert problems == []
    assert profile.variants["v"].setup.min_pause_seconds == 0.85


def test_a_variant_without_a_pause_has_none(tmp_path):
    profile, problems = load(tmp_path, mini())
    assert problems == [] and profile.variants["v"].setup.min_pause_seconds is None


@pytest.mark.parametrize("value", ["-1", "61", '"x"', "true"])
def test_the_pause_must_be_a_number_between_0_and_60(tmp_path, value):
    extra = f"    setup: {{min_pause_seconds: {value}}}\n"
    _, problem = first(tmp_path, mini(variant_extra=extra))
    assert problem.path == ("variants", "v", "setup", "min_pause_seconds")


def test_setup_address_default_types(tmp_path):
    for value, ok in (
        ("65535", True),
        ("abc", True),
        ("65536", False),
        ("''", False),
        ("[1]", False),
    ):
        extra = f"    setup: {{defaults: {{address: {value}}}}}\n"
        _, problems = load(tmp_path, mini(variant_extra=extra))
        assert (problems == []) is ok, value


def test_unknown_option_key(tmp_path):
    _, p = first(tmp_path, mini(variant_extra="    options: {speed: 1}\n"))
    assert (p.code, p.path) == ("unknown_key", ("variants", "v", "options", "speed"))
    _, p = first(tmp_path, mini(variant_extra="    options: {max_gap: 126}\n"))
    assert p.code == "too_large"
    _, p = first(tmp_path, mini(variant_extra="    options: {separator: ''}\n"))
    assert p.code == "pattern_mismatch"


def test_profile_defaults_are_loaded(tmp_path):
    profile, problems = load(tmp_path, mini(top="defaults: {word_order: little}\n"))
    assert problems == [] and profile.defaults["word_order"] == "little"
    _, p = first(tmp_path, mini(top="defaults: {word_order: middle}\n"))
    assert (p.code, p.path) == ("not_in_choices", ("defaults", "word_order"))


def test_test_case_raw_must_fit_width(tmp_path):
    cases = "test_cases:\n  - {variant: v, point: p, raw: {p: [1]}, expected: '1'}\n"
    _, p = first(tmp_path, mini(stages="{decode: {type: u32}}", cases=cases))
    assert (p.code, p.params["reason"]) == ("test_case_invalid", "raw_width")


def test_test_case_raw_types_and_conversion(tmp_path):
    def case(raw, addressing="register", addr="{address: 1}", stages="{decode: {type: u16}}"):
        cases = f"test_cases:\n  - {{variant: v, point: p, raw: {{p: {raw}}}, expected: '1'}}\n"
        return load(tmp_path, mini(addressing, addr, stages, cases=cases))

    off = "{command: '1', offset: 0}"
    _, problems = case("[70000]")
    assert (problems[0].code, problems[0].params["reason"]) == ("test_case_invalid", "raw_range")
    _, problems = case("'x'")
    assert problems[0].params["reason"] == "raw_type"
    # offset: hex text becomes bytes
    profile, problems = case("'0A1B'", "offset", off)
    assert problems == [] and profile.test_cases[0].raw["p"] == b"\x0a\x1b"
    _, problems = case("'0A1'", "offset", off)
    assert problems[0].params["reason"] == "raw_hex"
    _, problems = case("'0A1B2C'", "offset", off)
    assert problems[0].params["reason"] == "raw_width"
    # field: text; path: scalar
    profile, problems = case("'12'", "field", "{command: Q, field: 1}")
    assert problems == [] and profile.test_cases[0].raw["p"] == "12"
    _, problems = case("[1]", "field", "{command: Q, field: 1}")
    assert problems[0].params["reason"] == "raw_type"
    profile, problems = case("2.5", "path", "{path: a.b}")
    assert problems == [] and profile.test_cases[0].raw["p"] == Decimal("2.5")
    _, problems = case("[1]", "path", "{path: a.b}")
    assert problems[0].params["reason"] == "raw_type"
    # coil: booleans
    coil = "{address: 1, table: coil}"
    profile, problems = case("[true]", addr=coil, stages="{decode: {type: bool}}")
    assert problems == [] and profile.test_cases[0].raw["p"] == (True,)
    _, problems = case("[1]", addr=coil, stages="{decode: {type: bool}}")
    assert problems[0].params["reason"] == "raw_type"


def test_example_profile_still_loads():
    from pathlib import Path

    path = Path("examples/plugins/example_device/profiles/ex_1000.yaml")
    profile, problems = load_profile(path, default_catalog(), allow_unverified=False)
    assert problems == []
    assert profile.variants["modbus"].addressing == "register"
    assert dict(profile.variants["modbus"].options) == {}
    assert profile.variants["http"].addressing == "path"


def test_request_of_path_points_and_options_is_checked(tmp_path):
    text = EXAMPLE.replace("{path: data.ac.power}", "{path: data.ac.power, request: /rpc/status}")
    profile, problems = load(tmp_path, text)
    assert problems == []
    assert profile.variants["http"].options == {"request": "/status"}
    for bad in ("status", "/" + "a" * 256, r'"/a\x00"', r'"/\u00e4"'):
        _, problems = load(tmp_path, text.replace("request: /rpc/status", f"request: {bad}"))
        assert [p.code for p in problems] == ["pattern_mismatch"]


def test_register_point_beyond_the_last_register(tmp_path):
    _, p = first(tmp_path, mini(addr="{address: 65535}", stages="{decode: {type: u32}}"))
    assert (p.code, p.path, p.params["reason"]) == (
        "address_invalid",
        ("variants", "v", "points", "p"),
        "beyond_last_register",
    )
    _, problems = load(tmp_path, mini(addr="{address: 65535}"))
    assert problems == []
    _, p = first(
        tmp_path, mini(addr="{address: 65534, length: 4}", stages="{decode: {type: string}}")
    )
    assert p.params["reason"] == "beyond_last_register"


BYTES = """manufacturer: Example
model: EX-2000
verification: unverified
points:
  cycles:
    entity: {name: entity.cycles, entity_type: sensor, measurement_class: other}
    stages: {decode: {type: u8}}
variants:
  uart:
    transport: uart
    addressing: ADDRESSING
    points:
      cycles: ADDRESS
"""


def test_a_byte_type_is_valid_at_an_offset(tmp_path):
    text = BYTES.replace("ADDRESSING", "offset").replace("ADDRESS", "{command: '93', offset: 3}")
    profile, problems = load(tmp_path, text, allow=True)
    assert problems == [] and profile.points["cycles"].stages["decode"]["type"] == "u8"


def test_a_byte_type_is_refused_at_a_register(tmp_path):
    text = BYTES.replace("ADDRESSING", "register").replace("ADDRESS", "{address: 3}")
    profile, problems = load(tmp_path, text, allow=True)
    assert profile is None
    assert [(p.code, p.params.get("reason")) for p in problems] == [
        ("address_invalid", "byte_type_needs_offset")
    ]
