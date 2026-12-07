import dataclasses
from decimal import Decimal

import pytest

from confluxius.core.processing import evaluate_group, references
from confluxius.plugin_api import (
    DeviceProfile,
    EntityDescription,
    EntityType,
    ProfilePoint,
    ProfileVariant,
    Quality,
    Verification,
)


def helper(stages):
    return ProfilePoint(name="", entity=None, stages=stages)


def sensor(stages, unit=None):
    entity = EntityDescription(
        point="", name="x", entity_type=EntityType.SENSOR, measurement_class="power", unit=unit
    )
    return ProfilePoint(name="", entity=entity, stages=stages)


def make_profile(points, addresses, addressing="register", defaults=None):
    named = {n: dataclasses.replace(p, name=n) for n, p in points.items()}
    variant = ProfileVariant(name="v", transport="modbus", points=addresses, addressing=addressing)
    profile = DeviceProfile(
        key="p",
        manufacturer="m",
        model="m",
        firmware_from=None,
        firmware_to=None,
        verification=Verification.UNVERIFIED,
        points=named,
        variants={"v": variant},
        test_cases=(),
        defaults=defaults or {},
    )
    return profile, variant


def scaled_profile(helper_stages=None):
    return make_profile(
        points={
            "power_scale": helper(helper_stages or {"decode": {"type": "s16"}}),
            "ac_power": sensor(
                {
                    "decode": {"type": "s16"},
                    "invalid": [-32768],
                    "combine": {"op": "pow10", "with": "power_scale"},
                    "plausible": {"min": 0, "max": 12000},
                }
            ),
        },
        addresses={"power_scale": {"address": 2}, "ac_power": {"address": 1}},
    )


def test_references():
    stages = {"combine": {"op": "mul", "with": "p"}, "formula": {"expr": "a + b * 2"}}
    assert references(stages) == {"p", "a", "b"}
    assert references({"decode": {"type": "u16"}}) == frozenset()
    assert references({"formula": {"expr": "a +"}}) == frozenset()  # the loader reports it


def test_combine_pow10_with_helper():
    profile, variant = scaled_profile()
    out = evaluate_group(profile, variant, {"ac_power": (500,), "power_scale": (1,)}, last_valid={})
    assert out["ac_power"].value == Decimal(5000)
    assert str(out["ac_power"].value) == "5000"
    assert out["ac_power"].quality is Quality.VALID
    assert out["ac_power"].reason is None
    assert [s.stage for s in out["ac_power"].steps] == ["decode", "invalid", "combine", "plausible"]
    assert out["power_scale"].value == Decimal(1)


def test_invalid_helper_makes_dependent_implausible_and_keeps_last_valid():
    profile, variant = scaled_profile({"decode": {"type": "s16"}, "invalid": [-1]})
    out = evaluate_group(
        profile,
        variant,
        {"ac_power": (500,), "power_scale": (0xFFFF,)},
        last_valid={"ac_power": Decimal(4000)},
    )
    assert out["ac_power"].quality is Quality.IMPLAUSIBLE
    assert out["ac_power"].reason == "helper_invalid"
    assert out["ac_power"].value == Decimal(4000)


def test_missing_helper_omits_the_dependent_point():
    profile, variant = scaled_profile()
    out = evaluate_group(profile, variant, {"ac_power": (500,)}, last_valid={})
    assert "ac_power" not in out


def test_placeholder_means_unavailable_without_value():
    profile, variant = scaled_profile()
    out = evaluate_group(
        profile, variant, {"ac_power": (0x8000,), "power_scale": (1,)}, last_valid={}
    )
    assert out["ac_power"].quality is Quality.UNAVAILABLE
    assert out["ac_power"].value is None
    assert out["ac_power"].reason == "no_value"


def test_undecodable_and_out_of_range_keep_last_valid():
    profile, variant = scaled_profile()
    out = evaluate_group(
        profile,
        variant,
        {"ac_power": (30000,), "power_scale": (1,)},
        last_valid={"ac_power": Decimal(7)},
    )
    assert out["ac_power"].reason == "out_of_range"
    assert out["ac_power"].value == Decimal(7)
    out = evaluate_group(profile, variant, {"ac_power": (1, 2), "power_scale": (1,)}, last_valid={})
    assert out["ac_power"].reason == "undecodable"
    assert out["ac_power"].value is None
    assert out["ac_power"].quality is Quality.IMPLAUSIBLE


def ratio_profile():
    return make_profile(
        points={
            "a": sensor({"decode": {"type": "u16"}}),
            "b": helper({"decode": {"type": "u16"}}),
            "ratio": sensor({"decode": {"type": "u16"}, "formula": {"expr": "a / b"}}),
        },
        addresses={"a": {"address": 1}, "b": {"address": 2}, "ratio": {"address": 3}},
    )


def test_formula_division_by_zero_touches_only_its_point():
    profile, variant = ratio_profile()
    out = evaluate_group(profile, variant, {"a": (1,), "b": (0,), "ratio": (0,)}, last_valid={})
    assert out["ratio"].quality is Quality.IMPLAUSIBLE
    assert out["ratio"].reason == "formula_failed"
    assert out["a"].quality is Quality.VALID
    out = evaluate_group(profile, variant, {"a": (1,), "b": (4,), "ratio": (0,)}, last_valid={})
    assert out["ratio"].value == Decimal("0.25")
    assert [s.stage for s in out["ratio"].steps] == ["decode", "formula"]


def test_formula_with_invalid_name_is_helper_invalid():
    profile, variant = make_profile(
        points={
            "a": helper({"decode": {"type": "u16"}, "invalid": [0]}),
            "r": sensor({"decode": {"type": "u16"}, "formula": {"expr": "a * 2"}}),
        },
        addresses={"a": {"address": 1}, "r": {"address": 2}},
    )
    out = evaluate_group(profile, variant, {"a": (0,), "r": (1,)}, last_valid={})
    assert out["r"].reason == "helper_invalid"
    assert out["a"].quality is Quality.UNAVAILABLE


def postprocess_profile():
    return make_profile(
        points={
            "other": sensor({"decode": {"type": "u16"}, "scale": {"divisor": 10}}),
            "derived": sensor({"decode": {"type": "u16"}, "postprocess": True}),
            "mode": sensor(
                {
                    "decode": {"type": "u16"},
                    "map": {"values": {0: "idle", 1: "run"}},
                    "plausible": {"min": 0, "max": 1},
                }
            ),
        },
        addresses={"other": {"address": 1}, "derived": {"address": 2}, "mode": {"address": 3}},
    )


def test_postprocess_failure_is_contained():
    def broken(point, values):
        raise RuntimeError("secret detail")

    profile, variant = postprocess_profile()
    out = evaluate_group(
        profile, variant, {"derived": (3,), "other": (1,)}, last_valid={}, postprocess=broken
    )
    assert out["derived"].quality is Quality.IMPLAUSIBLE
    assert out["derived"].reason == "postprocess_failed"
    assert "secret" not in repr(out["derived"])
    assert out["other"].quality is Quality.VALID


def test_postprocess_wrong_return_type_is_a_failure():
    profile, variant = postprocess_profile()
    for bad in (3.5, 3):
        out = evaluate_group(
            profile, variant, {"derived": (3,)}, last_valid={}, postprocess=lambda p, v, b=bad: b
        )
        assert out["derived"].reason == "postprocess_failed"
    out = evaluate_group(profile, variant, {"derived": (3,)}, last_valid={})  # no hook given
    assert out["derived"].reason == "postprocess_failed"


def test_postprocess_long_text_fails():
    profile, variant = postprocess_profile()
    long = evaluate_group(
        profile, variant, {"derived": (3,)}, last_valid={}, postprocess=lambda p, v: "x" * 257
    )
    assert long["derived"].reason == "postprocess_failed"
    ok = evaluate_group(
        profile, variant, {"derived": (3,)}, last_valid={}, postprocess=lambda p, v: "x" * 256
    )
    assert ok["derived"].value == "x" * 256


def test_postprocess_gets_processed_values_of_the_group():
    seen = {}

    def keep(point, values):
        seen.update(values)
        assert point == "derived"
        return values["other"] * 2

    profile, variant = postprocess_profile()
    out = evaluate_group(
        profile, variant, {"other": (25,), "derived": (0,)}, last_valid={}, postprocess=keep
    )
    assert seen["other"] == Decimal("2.5")
    assert out["derived"].value == Decimal(5)
    assert [s.stage for s in out["derived"].steps] == ["decode", "postprocess"]


def test_map_then_plausible_on_text_is_skipped_for_non_numbers():
    profile, variant = postprocess_profile()
    out = evaluate_group(profile, variant, {"mode": (1,)}, last_valid={})
    assert out["mode"].value == "run"
    assert out["mode"].quality is Quality.VALID
    out = evaluate_group(profile, variant, {"mode": (7,)}, last_valid={})
    assert out["mode"].reason == "unmapped"


def test_normalize_unit_and_plain_at_the_end():
    profile, variant = make_profile(
        points={
            "p": sensor(
                {
                    "decode": {"type": "u16"},
                    "scale": {"divisor": 1000},
                    "normalize": {"from_unit": "kW"},
                },
                unit="W",
            ),
            "q": sensor({"decode": {"type": "u16"}, "scale": {"divisor": 10}}),
        },
        addresses={"p": {"address": 1}, "q": {"address": 2}},
    )
    out = evaluate_group(profile, variant, {"p": (5,), "q": (50,)}, last_valid={})
    assert out["p"].value == Decimal(5)
    assert str(out["p"].value) == "5"
    assert str(out["q"].value) == "5"  # plain without a normalize stage


def test_reference_cycle_ends_without_outcomes():
    profile, variant = make_profile(
        points={
            "x": sensor({"decode": {"type": "u16"}, "formula": {"expr": "y"}}),
            "y": sensor({"decode": {"type": "u16"}, "formula": {"expr": "x"}}),
        },
        addresses={"x": {"address": 1}, "y": {"address": 2}},
    )
    out = evaluate_group(profile, variant, {"x": (1,), "y": (1,), "zzz": (1,)}, last_valid={})
    assert out == {}


def test_postprocess_none_is_unavailable_without_value():
    profile, variant = postprocess_profile()
    out = evaluate_group(
        profile, variant, {"derived": (3,)}, last_valid={}, postprocess=lambda p, v: None
    )
    assert out["derived"].quality is Quality.UNAVAILABLE
    assert out["derived"].value is None
    assert out["derived"].reason == "no_value"
    assert [s.stage for s in out["derived"].steps] == ["decode", "postprocess"]


@pytest.mark.parametrize(
    ("returned", "reason", "expected"),
    [
        (Decimal("NaN"), "postprocess_failed", None),
        (Decimal("sNaN"), "postprocess_failed", None),
        (Decimal("Infinity"), "postprocess_failed", None),
        (Decimal("-Infinity"), "postprocess_failed", None),
        (Decimal("1E+400000000"), "postprocess_failed", None),
        (Decimal("1E-40"), None, Decimal(0)),
    ],
)
def test_postprocess_decimal_bounds(returned, reason, expected):
    profile, variant = postprocess_profile()
    out = evaluate_group(
        profile, variant, {"derived": (3,)}, last_valid={}, postprocess=lambda p, v: returned
    )
    assert out["derived"].reason == reason
    if reason is None:
        assert out["derived"].quality is Quality.VALID
        assert out["derived"].value == expected
    else:
        assert out["derived"].quality is Quality.IMPLAUSIBLE


def helper_profile(helper_stages):
    return make_profile(
        points={
            "h": helper(helper_stages),
            "via_combine": sensor(
                {"decode": {"type": "u16"}, "combine": {"op": "mul", "with": "h"}}
            ),
            "via_formula": sensor({"decode": {"type": "u16"}, "formula": {"expr": "h + 1"}}),
        },
        addresses={
            "h": {"address": 1},
            "via_combine": {"address": 2},
            "via_formula": {"address": 3},
        },
    )


def test_helper_that_ends_implausible_makes_dependents_helper_invalid():
    for stages, raw in (
        ({"decode": {"type": "u16"}, "plausible": {"max": 10}}, 99),
        ({"decode": {"type": "u16"}, "map": {"values": {0: "a"}}}, 5),
    ):
        profile, variant = helper_profile(stages)
        out = evaluate_group(
            profile,
            variant,
            {"h": (raw,), "via_combine": (2,), "via_formula": (2,)},
            last_valid={"via_combine": Decimal(8), "via_formula": Decimal(9)},
        )
        assert out["h"].quality is Quality.IMPLAUSIBLE
        for name, last in (("via_combine", 8), ("via_formula", 9)):
            assert out[name].quality is Quality.IMPLAUSIBLE
            assert out[name].reason == "helper_invalid"
            assert out[name].value == Decimal(last)


def test_valid_helper_still_gives_its_d10_value_to_dependents():
    profile, variant = helper_profile({"decode": {"type": "u16"}, "normalize": {"digits": 1}})
    out = evaluate_group(
        profile, variant, {"h": (4,), "via_combine": (2,), "via_formula": (2,)}, last_valid={}
    )
    assert out["via_combine"].value == Decimal(8)
    assert out["via_formula"].value == Decimal(5)


def test_postprocess_does_not_see_implausible_points():
    seen = {}

    def keep(point, values):
        seen.update(values)
        return Decimal(1)

    profile, variant = make_profile(
        points={
            "bad": sensor({"decode": {"type": "u16"}, "plausible": {"max": 10}}),
            "good": sensor({"decode": {"type": "u16"}}),
            "derived": sensor({"decode": {"type": "u16"}, "postprocess": True}),
        },
        addresses={"bad": {"address": 1}, "good": {"address": 2}, "derived": {"address": 3}},
    )
    raws = {"bad": (99,), "good": (1,), "derived": (0,)}
    evaluate_group(profile, variant, raws, last_valid={}, postprocess=keep)
    assert set(seen) == {"good"}


def test_point_referencing_a_postprocess_point_is_omitted():
    profile, variant = make_profile(
        points={
            "derived": sensor({"decode": {"type": "u16"}, "postprocess": True}),
            "user": sensor({"decode": {"type": "u16"}, "formula": {"expr": "derived"}}),
        },
        addresses={"derived": {"address": 1}, "user": {"address": 2}},
    )
    out = evaluate_group(
        profile,
        variant,
        {"derived": (1,), "user": (1,)},
        last_valid={},
        postprocess=lambda p, v: Decimal(1),
    )
    assert set(out) == {"derived"}


def test_chain_and_diamond_references_evaluate_in_order():
    profile, variant = make_profile(
        points={
            "d": sensor({"decode": {"type": "u16"}, "formula": {"expr": "b + c"}}),
            "b": helper({"decode": {"type": "u16"}, "formula": {"expr": "a * 2"}}),
            "c": helper({"decode": {"type": "u16"}, "formula": {"expr": "a * 3"}}),
            "a": helper({"decode": {"type": "u16"}}),
            "x": sensor({"decode": {"type": "u16"}, "formula": {"expr": "d + 1"}}),
        },
        addresses={n: {"address": i} for i, n in enumerate("dbcax")},
    )
    raws = {n: (1,) for n in "dbcax"}
    raws["a"] = (10,)
    out = evaluate_group(profile, variant, raws, last_valid={})
    assert out["d"].value == Decimal(50)
    assert out["x"].value == Decimal(51)
