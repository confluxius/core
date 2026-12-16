from datetime import UTC, datetime

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.plugins.profile_check import (
    CODE_UNCONFIRMED,
    PROFILE_PROBLEMS,
    ProfileCheckRecord,
    check_state,
    confirmation_problem,
    needs_confirmation,
    parse_record,
    profile_check_block,
    profile_content_hash,
    record_entry,
    record_for,
    verdict_for_point,
)
from confluxius.plugins.profiles import load_profile

BASE = """\
# a comment that must not matter
manufacturer: Example
model: EX-1000
firmware: {{from: "1.0", to: null}}
verification: {verification}
defaults: {{byte_order: big, word_order: big}}
points:
  power_scale:
    helper: true
    stages: {{decode: {{type: s16}}}}
  ac_power:
    entity: {{name: entity.ac_power, entity_type: sensor, measurement_class: power, unit: W,
             role: pv_production}}
    stages:
      decode: {{type: s16}}
      invalid: [-32768]
      combine: {{op: pow10, with: power_scale}}
      plausible: {{min: 0, max: {maximum}}}
      normalize: {{from_unit: W}}
  charge_limit:
    entity: {{name: entity.charge_limit, entity_type: number, measurement_class: power, unit: W}}
    stages: {{decode: {{type: u16}}}}
    write: {{minimum: 0, maximum: {write_max}, step: 100, confirm_seconds: 30, tolerance: 50,
            min_interval_seconds: 60}}
variants:
  modbus:
    transport: modbus
    addressing: register
    points:
      ac_power: {{address: {address}}}
      power_scale: {{address: 30776}}
      charge_limit: {{address: 40100}}
    no_read_together: [[charge_limit, ac_power]]
test_cases:
  - {{variant: modbus, point: ac_power, raw: {{ac_power: [500], power_scale: [1]}}, expected: "{expected}"}}
"""


def make(
    tmp_path,
    *,
    verification="unverified",
    maximum=12000,
    write_max=5000,
    address=30775,
    expected="5000",
    text=None,
):
    path = tmp_path / "ex_1000.yaml"
    path.write_text(
        text
        if text is not None
        else BASE.format(
            verification=verification,
            maximum=maximum,
            write_max=write_max,
            address=address,
            expected=expected,
        ),
        encoding="utf-8",
    )
    profile, problems = load_profile(path, default_catalog(), allow_unverified=True)
    assert problems == []
    return profile, profile.variants["modbus"]


NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def record(prof, var, /, **over):
    base = record_for(prof, var, compared=["ac_power"], model="EX", firmware="1.2", now=NOW)
    return ProfileCheckRecord(**{**{f: getattr(base, f) for f in base.__slots__}, **over})


def test_hash_ignores_comments_key_order_texts_and_test_cases(tmp_path):
    profile, variant = make(tmp_path)
    reordered = """\
model: Other name
manufacturer: Somebody
verification: unverified
firmware: {from: "1.0", to: null}
defaults: {word_order: big, byte_order: big}
variants:
  modbus:
    no_read_together: [[charge_limit, ac_power]]
    addressing: register
    transport: modbus
    points:
      charge_limit: {address: 40100}
      power_scale: {address: 30776}
      ac_power: {address: 30775}
points:
  charge_limit:
    write: {minimum: 0, maximum: 5000, step: 100, confirm_seconds: 30, tolerance: 50,
            min_interval_seconds: 60}
    stages: {decode: {type: u16}}
    entity: {name: entity.charge_limit, entity_type: number, measurement_class: power, unit: W}
  ac_power:
    stages:
      normalize: {from_unit: W}
      plausible: {max: 12000, min: 0}
      combine: {with: power_scale, op: pow10}
      invalid: [-32768]
      decode: {type: s16}
    entity: {name: entity.ac_power, entity_type: sensor, measurement_class: power, unit: W,
             role: pv_production}
  power_scale:
    stages: {decode: {type: s16}}
    helper: true
"""
    other, other_variant = make(tmp_path, text=reordered)
    assert profile_content_hash(profile, variant) == profile_content_hash(other, other_variant)


def test_hash_ignores_test_cases(tmp_path):
    profile, variant = make(tmp_path)
    other, other_variant = make(tmp_path, expected="5000.0")
    assert profile_content_hash(profile, variant) == profile_content_hash(other, other_variant)


def test_hash_ignores_write_limits_and_entity_texts(tmp_path):
    profile, variant = make(tmp_path)
    other, other_variant = make(tmp_path, write_max=4000)
    assert profile_content_hash(profile, variant) == profile_content_hash(other, other_variant)


@pytest.mark.parametrize(
    "change",
    [
        {"address": 30777},  # an address
        {"maximum": 9000},  # a stage of a point
    ],
)
def test_hash_changes_with_address_and_stage(tmp_path, change):
    profile, variant = make(tmp_path)
    other, other_variant = make(tmp_path, **change)
    assert profile_content_hash(profile, variant) != profile_content_hash(other, other_variant)


def test_hash_changes_with_block_list_and_defaults(tmp_path):
    profile, variant = make(tmp_path)
    text = BASE.format(
        verification="unverified", maximum=12000, write_max=5000, address=30775, expected="5000"
    )
    for old, new in (
        (
            "no_read_together: [[charge_limit, ac_power]]",
            "read_together: [[ac_power, power_scale]]",
        ),
        ("word_order: big", "word_order: little"),
    ):
        other, other_variant = make(tmp_path, text=text.replace(old, new))
        assert profile_content_hash(profile, variant) != profile_content_hash(
            other, other_variant
        ), old


def test_unverified_without_record_is_unconfirmed(tmp_path):
    profile, variant = make(tmp_path)
    assert needs_confirmation(profile) is True
    assert confirmation_problem(profile, variant, None, skip=False) == CODE_UNCONFIRMED
    assert check_state(profile, variant, None, skip=False, firmware=None) == "unconfirmed"


def test_matching_record_is_confirmed(tmp_path):
    profile, variant = make(tmp_path)
    rec = record(profile, variant)
    assert confirmation_problem(profile, variant, rec, skip=False) is None
    assert check_state(profile, variant, rec, skip=False, firmware="1.2") == "confirmed"


@pytest.mark.parametrize("field", ["profile", "variant", "content_hash"])
def test_record_for_another_profile_variant_or_hash_is_unconfirmed(tmp_path, field):
    profile, variant = make(tmp_path)
    forged = record(profile, variant, **{field: "other"})
    assert confirmation_problem(profile, variant, forged, skip=False) == CODE_UNCONFIRMED


def test_changed_profile_invalidates_the_record(tmp_path):
    profile, variant = make(tmp_path)
    rec = record(profile, variant)
    changed, changed_variant = make(tmp_path, address=30777)
    assert confirmation_problem(changed, changed_variant, rec, skip=False) == CODE_UNCONFIRMED


def test_skip_lifts_the_duty_only(tmp_path):
    profile, variant = make(tmp_path)
    assert confirmation_problem(profile, variant, None, skip=True) is None
    assert needs_confirmation(profile) is True
    assert profile.write_points() == {}


def test_verified_profile_never_needs_confirmation(tmp_path):
    profile, variant = make(tmp_path, verification="field_tested")
    assert needs_confirmation(profile) is False
    assert confirmation_problem(profile, variant, None, skip=False) is None
    assert check_state(profile, variant, None, skip=False, firmware=None) == "not_required"


def test_firmware_change_keeps_confirmation_but_reports_it(tmp_path):
    profile, variant = make(tmp_path)
    rec = record(profile, variant, firmware="A")
    assert confirmation_problem(profile, variant, rec, skip=False) is None
    assert check_state(profile, variant, rec, skip=False, firmware="B") == "firmware_changed"
    assert check_state(profile, variant, rec, skip=False, firmware="A") == "confirmed"
    assert check_state(profile, variant, rec, skip=False, firmware=None) == "confirmed"
    unknown = record(profile, variant, firmware="")
    assert check_state(profile, variant, unknown, skip=False, firmware="B") == "confirmed"


def test_skip_state_is_confirmed_without_record(tmp_path):
    profile, variant = make(tmp_path)
    assert check_state(profile, variant, None, skip=True, firmware=None) == "confirmed"


def test_record_entry_round_trips_through_parse_record(tmp_path):
    profile, variant = make(tmp_path)
    rec = record(profile, variant)
    entry = record_entry(rec)
    assert entry["compared"] == ["ac_power"]
    assert entry["confirmed_at"] == "2026-12-01T12:00:00Z"
    assert parse_record(entry) == rec


@pytest.mark.parametrize(
    "mutate",
    [
        lambda e: e.pop("content_hash"),
        lambda e: e.update(profile=5),
        lambda e: e.update(compared=[]),
        lambda e: e.update(compared="ac_power"),
        lambda e: e.update(compared=[1]),
        lambda e: e.update(confirmed_at=None),
    ],
)
def test_parse_record_rejects_wrong_shapes(tmp_path, mutate):
    profile, variant = make(tmp_path)
    entry = dict(record_entry(record(profile, variant)))
    mutate(entry)
    assert parse_record(entry) is None


def test_parse_record_rejects_non_mappings():
    assert parse_record(None) is None
    assert parse_record("x") is None
    assert parse_record([]) is None


# --- the verdicts of the check at the device ---------------------------------------------------


def point_outcome(value="5000", quality="valid", reason=None, decode="500"):
    steps = [{"stage": "decode", "value_type": "decimal", "value": decode}]
    return {
        "raw": [int(decode)],
        "steps": steps,
        "value": value,
        "value_type": "decimal",
        "quality": quality,
        "reason": reason,
    }


def body_of(points, error=None, device=None):
    return {
        "items": [{"group": "main", "error": error, "points": points}],
        "device": device or {},
    }


def test_verdict_for_each_outcome_kind():
    assert verdict_for_point(point_outcome()) == "plausible"
    assert verdict_for_point(point_outcome(None, "implausible", "out_of_range")) == "out_of_range"
    assert verdict_for_point(point_outcome(None, "implausible", "step_too_large")) == "out_of_range"
    assert verdict_for_point(point_outcome(None, "unavailable", "no_value")) == "invalid_value"
    assert verdict_for_point(point_outcome(None, "implausible", "arithmetic")) == "error"


def test_the_block_lists_the_points_with_an_entity_and_marks_comparable_ones(tmp_path):
    profile, variant = make(tmp_path)
    block = profile_check_block(
        profile,
        variant,
        body_of(
            {
                "power_scale": point_outcome("1", decode="1"),  # a helper: not listed
                "ac_power": point_outcome(),
                "charge_limit": point_outcome("0", decode="0"),
            }
        ),
    )
    assert block["required"] is True and block["problem"] is None
    assert block["profile"] == "ex_1000" and block["variant"] == "modbus"
    assert block["content_hash"] == profile_content_hash(profile, variant)
    rows = {row["point"]: row for row in block["points"]}
    assert set(rows) == {"ac_power", "charge_limit"}
    assert rows["ac_power"] == {
        "point": "ac_power",
        "raw": "500",
        "value": "5000",
        "unit": "W",
        "verdict": "plausible",
        "comparable": True,
    }
    assert rows["charge_limit"]["comparable"] is False  # zero compares with nothing


def test_an_out_of_range_value_is_shown_but_not_comparable(tmp_path):
    profile, variant = make(tmp_path)
    outcome = point_outcome(None, "implausible", "out_of_range", decode="20000")
    outcome["steps"].append({"stage": "combine", "value_type": "decimal", "value": "200000"})
    (row,) = [
        r
        for r in profile_check_block(profile, variant, body_of({"ac_power": outcome}))["points"]
        if r["point"] == "ac_power"
    ]
    assert (row["value"], row["verdict"], row["comparable"]) == ("200000", "out_of_range", False)


def test_an_invalid_marker_has_no_value_and_a_missing_point_is_not_read(tmp_path):
    profile, variant = make(tmp_path)
    block = profile_check_block(
        profile,
        variant,
        body_of({"ac_power": point_outcome(None, "unavailable", "no_value", decode="-32768")}),
    )
    rows = {row["point"]: row for row in block["points"]}
    assert rows["ac_power"]["value"] is None and rows["ac_power"]["verdict"] == "invalid_value"
    assert rows["charge_limit"]["verdict"] == "not_read"
    assert rows["charge_limit"]["raw"] is None and rows["charge_limit"]["comparable"] is False


def test_no_answer_and_rejected_addresses_are_named_as_the_problem(tmp_path):
    profile, variant = make(tmp_path)
    silent = profile_check_block(
        profile, variant, {"items": [{"error": "response_timeout", "points": {}}], "device": {}}
    )
    assert silent["problem"] == "no_answer"
    assert all(r["verdict"] == "not_read" and not r["comparable"] for r in silent["points"])
    nothing = profile_check_block(profile, variant, body_of({}))
    assert nothing["problem"] == "address_rejected"
    assert PROFILE_PROBLEMS["device_exception"] == "address_rejected"
    partly = profile_check_block(profile, variant, body_of({"ac_power": point_outcome()}))
    assert partly["problem"] is None


def test_one_failed_group_does_not_block_when_a_point_was_read(tmp_path):
    profile, variant = make(tmp_path)
    body = {
        "items": [
            {"error": "response_timeout", "points": {}},
            {"error": None, "points": {"ac_power": point_outcome()}},
        ],
        "device": {"last_error": "device_exception"},
    }
    block = profile_check_block(profile, variant, body)
    assert block["problem"] is None
    rows = {row["point"]: row for row in block["points"]}
    assert rows["ac_power"]["comparable"] is True and rows["charge_limit"]["verdict"] == "not_read"


def test_a_point_the_probe_did_not_ask_for_is_not_listed_as_not_read(tmp_path):
    # a plugin that reports fewer points than its profile has (the cells of a pack)
    profile, variant = make(tmp_path)
    body = body_of({"ac_power": point_outcome()})
    body["read_points"] = ["ac_power"]
    shown = [row["point"] for row in profile_check_block(profile, variant, body)["points"]]
    assert shown == ["ac_power"]


def test_a_requested_point_that_gave_nothing_is_still_listed_as_not_read(tmp_path):
    profile, variant = make(tmp_path)
    body = body_of({"ac_power": point_outcome()})
    body["read_points"] = ["ac_power", "charge_limit"]
    rows = {row["point"]: row for row in profile_check_block(profile, variant, body)["points"]}
    assert rows["charge_limit"]["verdict"] == "not_read"
