from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from confluxius.core.catalog import default_catalog
from confluxius.core.outputs import resolve_outputs
from confluxius.core.processing.chain import evaluate_group
from confluxius.core.scheduler import point_addresses
from confluxius.integrations.http.reading import PathReader
from confluxius.integrations.shelly.catalog import Built, build, parse_info
from confluxius.plugin_api import (
    EntityType,
    OutputAction,
    OutputKind,
    Quality,
    Verification,
    WritePoint,
)

ROOT = Path(__file__).resolve().parents[5]
FIXTURES = ROOT / "tests" / "fixtures" / "shelly"
LOCALES = ROOT / "src" / "confluxius" / "integrations" / "shelly" / "locales"


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _built(prefix: str, third: str, interval: float = 10.0) -> Built:
    shelly = _load(f"{prefix}_shelly")
    info = parse_info(shelly, _load(f"{prefix}_{third}"))
    return build(info, _load(f"{prefix}_status"), interval)


def _points(built: Built) -> set[str]:
    """The points that carry a value; the buttons are looked at apart."""
    return {e.point for e in built.discovery.entities if e.entity_type is not EntityType.BUTTON}


def test_gen2_plus1pm_entities() -> None:
    built = _built("gen2_plus1pm", "config")
    assert _points(built) == {
        "switch_0",
        "switch_0_power",
        "switch_0_voltage",
        "switch_0_current",
        "switch_0_energy",
        "switch_0_temperature",
    }  # the button input reports no state (null), so it has no entity
    switch = next(e for e in built.discovery.entities if e.point == "switch_0")
    assert switch.entity_type is EntityType.SWITCH
    assert [w.point for w in built.discovery.write_points] == ["switch_0", "switch_0_pulse"]
    variant = built.profile.variants["http"]
    assert variant.addressing == "path"
    assert variant.options["request"] == "/rpc/Shelly.GetStatus"
    assert variant.points["switch_0_energy"] == {"path": "switch:0.aenergy.total"}
    assert built.unknown == ()
    (group,) = built.discovery.read_groups
    assert group.name == "status" and group.interval_seconds == 10.0
    assert set(group.points) == _points(built)


def test_gen1_roller_mode() -> None:
    built = _built("gen1_25roller", "settings")
    assert _points(built) == {
        "roller_0_position",
        "roller_0_state",
        "roller_0_power",
        "power_0",
        "power_1",
        "energy_0",
        "energy_1",
        "input_0",
        "input_1",
        "temperature",
        "voltage",
        "overtemperature",
    }
    assert built.profile.variants["http"].options["request"] == "/status"
    position = next(e for e in built.discovery.entities if e.point == "roller_0_position")
    assert position.entity_type is EntityType.NUMBER
    write = next(w for w in built.discovery.write_points if w.point == "roller_0_position")
    assert (write.minimum, write.maximum) == (0, 100)


def test_gen1_energy_watt_minutes_to_wh() -> None:
    built = _built("gen1_25roller", "settings")
    variant = built.profile.variants["http"]
    outcomes = evaluate_group(built.profile, variant, {"energy_0": 4017}, last_valid={})
    assert outcomes["energy_0"].quality is Quality.VALID
    assert outcomes["energy_0"].value == Decimal("66.95")


def test_gen1_without_meters_has_no_power_entity() -> None:
    built = _built("gen1_shsw1", "settings")
    assert _points(built) == {"relay_0", "input_0"}


def test_gen1_plug_s() -> None:
    built = _built("gen1_plugs", "settings")
    assert _points(built) == {"relay_0", "power_0", "energy_0", "temperature", "overtemperature"}


def test_unknown_gen2_component_listed() -> None:
    shelly = _load("gen2_plus1pm_shelly")
    info = parse_info(shelly, _load("gen2_plus1pm_config"))
    status = {**_load("gen2_plus1pm_status"), "thermostat:0": {"id": 0}}
    built = build(info, status, 10.0)
    assert built.unknown == ("thermostat:0",)
    assert not any("thermostat" in point for point in _points(built))


def test_device_key_is_mac() -> None:
    assert _built("gen2_plus1pm", "config").discovery.device_key == "AABBCCDDEEFF"
    assert _built("gen1_plugs", "settings").discovery.device_key == "AABBCCDDEEFF"


def test_parse_info_fields() -> None:
    info = parse_info(_load("gen1_25roller_shelly"), _load("gen1_25roller_settings"))
    assert (info.gen, info.model, info.auth, info.num_meters) == (1, "SHSW-25", False, 2)
    info2 = parse_info(_load("gen2_plus1pm_shelly"), _load("gen2_plus1pm_config"))
    assert (info2.gen, info2.model, info2.firmware, info2.auth) == (
        2,
        "SNSW-001P16EU",
        "1.3.3",
        False,
    )
    assert info2.num_meters is None


def test_entities_pass_the_catalog_and_have_translations() -> None:
    catalog = default_catalog()
    texts = {
        lang: json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
        for lang in ("de", "en")
    }
    for prefix, third in (
        ("gen2_plus1pm", "config"),
        ("gen1_25roller", "settings"),
        ("gen1_plugs", "settings"),
        ("gen1_shsw1", "settings"),
    ):
        for entity in _built(prefix, third).discovery.entities:
            catalog.check(entity)
            for table in texts.values():
                assert entity.name in table


def test_every_real_value_decodes() -> None:
    for prefix, third in (
        ("gen2_plus1pm", "config"),
        ("gen1_25roller", "settings"),
        ("gen1_plugs", "settings"),
    ):
        built = _built(prefix, third)
        variant = built.profile.variants["http"]
        status = _load(f"{prefix}_status")
        raws = {}
        for point, address in variant.points.items():
            node: Any = status
            for part in address["path"].split("."):
                node = node[int(part)] if isinstance(node, list) else node[part]
            raws[point] = node
        outcomes = evaluate_group(built.profile, variant, raws, last_valid={})
        bad = {p: o.reason for p, o in outcomes.items() if o.quality is not Quality.VALID}
        # a gen2 input of type button has no state (null)
        assert set(bad) <= {"input_0"}, bad


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("*.json")), ids=lambda p: p.name)
def test_fixtures_anonymous(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert "D48AFC" not in text.upper()
    assert "192.168." not in text
    assert "iot.shelly.cloud" not in text


def _gen2(status: dict[str, Any]) -> Built:
    info = parse_info(_load("gen2_plus1pm_shelly"), _load("gen2_plus1pm_config"))
    return build(info, status, 10.0)


def test_null_or_missing_field_has_no_entity() -> None:
    status = {
        "switch:0": {"id": 0, "output": True, "apower": None, "voltage": 230.0},
        "input:0": {"id": 0, "state": True},
        "input:1": {"id": 1, "state": None},
        "input:100": {"id": 100, "percent": 5.0},
    }
    assert _points(_gen2(status)) == {"switch_0", "switch_0_voltage", "input_0"}
    gen1 = {"relays": [{"ison": None}], "temperature": None, "overtemperature": False}
    built = build(parse_info({"type": "SHSW-1", "mac": "AABBCCDDEEFF"}, {}), gen1, 10.0)
    assert _points(built) == {"overtemperature"}


def test_channel_names_carry_the_channel() -> None:
    status = {"switch:0": {"output": True}, "switch:1": {"output": False}}
    switches = {e.point: e for e in _gen2(status).discovery.entities}
    assert switches["switch_0"].name == switches["switch_1"].name == "shelly.point.switch"
    assert switches["switch_0"].name_params_map == {"channel": "1"}
    assert switches["switch_1"].name_params_map == {"channel": "2"}
    single = _built("gen1_plugs", "settings")
    by_point = {e.point: e for e in single.discovery.entities}
    assert by_point["temperature"].name_params_map == {}
    assert by_point["relay_0"].name_params_map == {"channel": "1"}


def test_three_phase_meter() -> None:
    status = {
        "em:0": {
            "a_act_power": 10.5,
            "b_act_power": 20.0,
            "c_act_power": None,
            "total_act_power": 30.5,
            "a_voltage": 230.1,
            "a_current": 0.5,
            "total_current": 1.5,
        },
        "emdata:0": {"a_total_act_energy": 1000.0, "total_act": 3000.0},
    }
    built = _gen2(status)
    assert _points(built) == {
        "em_0_a_power",
        "em_0_b_power",
        "em_0_total_power",
        "em_0_a_voltage",
        "em_0_a_current",
        "em_0_total_current",
        "em_0_a_energy",
        "em_0_total_energy",
    }
    entities = {e.point: e for e in built.discovery.entities}
    assert entities["em_0_a_energy"].unit == "Wh"
    assert entities["em_0_b_power"].name_params_map["phase"] == "L2"
    assert built.profile.variants["http"].points["em_0_total_energy"] == {
        "path": "emdata:0.total_act"
    }
    assert built.unknown == ()


def test_ignored_components_are_not_unknown() -> None:
    status = {
        "eth": {"ip": None},
        "ui": {},
        "script:1": {"id": 1},
        "devicepower:0": {"battery": {"V": 3.0}},
        "thermostat:0": {},
        "temperature:0": {},
    }
    assert _gen2(status).unknown == ("thermostat:0", "temperature:0")


@pytest.mark.parametrize(
    ("prefix", "third"),
    [
        ("gen1_25roller", "settings"),
        ("gen1_plugs", "settings"),
        ("gen1_shsw1", "settings"),
        ("gen2_plus1pm", "config"),
        ("gen1_dimmer", "settings"),
        ("gen2_light", "config"),
    ],
)
def test_every_fixture_profile_is_planned(prefix: str, third: str) -> None:
    built = _built(prefix, third)
    variant = built.profile.variants["http"]
    (group,) = built.discovery.read_groups
    addresses = point_addresses(built.profile, variant, group.points)
    assert {a.point for a in addresses} == set(group.points)  # nothing is left out
    assert all(a.width == 1 for a in addresses)
    requests = PathReader().plan(addresses, dict(variant.options))
    assert {p for r in requests for p in r.points} == set(group.points)


def _write(built: Built, point: str):
    return built.profile.write_points()[point]


def test_profile_is_device_reported() -> None:
    for prefix, third in (("gen1_shsw1", "settings"), ("gen2_plus1pm", "config")):
        assert _built(prefix, third).profile.verification is Verification.DEVICE_REPORTED


def test_switch_and_roller_write_points_carry_confirm_time_and_tolerance() -> None:
    relay = _write(_built("gen1_shsw1", "settings"), "relay_0")
    assert (relay.confirm_seconds, relay.tolerance) == (10, 0)
    roller = _write(_built("gen1_25roller", "settings"), "roller_0_position")
    assert (roller.confirm_seconds, roller.tolerance) == (120, 2)


def test_write_points_have_their_own_minimum_interval() -> None:
    """The default of 60 s would lock a plug for a minute after each switching."""
    assert _write(_built("gen1_shsw1", "settings"), "relay_0").min_interval_seconds == 2
    assert (
        _write(_built("gen1_25roller", "settings"), "roller_0_position").min_interval_seconds == 10
    )
    dimmer = _built("gen1_dimmer", "settings")
    assert _write(dimmer, "light_0").min_interval_seconds == 2
    assert _write(dimmer, "light_0_brightness").min_interval_seconds == 2


def test_gen1_dimmer_has_light_and_brightness_points() -> None:
    built = _built("gen1_dimmer", "settings")
    assert {"light_0", "light_0_brightness"} <= _points(built)
    light = _write(built, "light_0")
    assert (light.minimum, light.maximum, light.confirm_seconds, light.tolerance) == (0, 1, 10, 0)
    brightness = _write(built, "light_0_brightness")
    assert (brightness.minimum, brightness.maximum) == (1, 100)
    assert (brightness.confirm_seconds, brightness.tolerance) == (10, 2)
    entities = {e.point: e for e in built.discovery.entities}
    assert entities["light_0"].entity_type is EntityType.SWITCH
    assert entities["light_0_brightness"].entity_type is EntityType.NUMBER


def test_gen1_rgbw2_has_no_light_points() -> None:
    shelly = {**_load("gen1_dimmer_shelly"), "type": "SHRGBW2"}
    info = parse_info(shelly, _load("gen1_dimmer_settings"))
    built = build(info, _load("gen1_dimmer_status"), 10.0)  # `/white/N`, not `/light/N`
    assert not any("light" in point for point in _points(built))
    assert built.profile.write_points() == {}


def test_gen2_light_has_points_and_is_no_longer_unknown() -> None:
    built = _built("gen2_light", "config")
    assert built.unknown == ()
    assert {"light_0", "light_0_brightness"} <= _points(built)
    assert _write(built, "light_0_brightness").maximum == 100


@pytest.mark.parametrize(
    ("gen", "status"),
    [
        (1, {"rollers": [{"state": "stop", "power": 0.0}]}),
        (2, {"cover:0": {"id": 0, "state": "stopped"}}),
    ],
)
def test_roller_without_current_pos_has_no_write_point(gen: int, status: dict[str, Any]) -> None:
    if gen == 1:
        info = parse_info(_load("gen1_25roller_shelly"), _load("gen1_25roller_settings"))
    else:
        info = parse_info(_load("gen2_plus1pm_shelly"), _load("gen2_plus1pm_config"))
    built = build(info, status, 10.0)  # not calibrated: no position to read or to write
    assert not any("position" in point for point in built.profile.write_points())
    assert not any("position" in w.point for w in built.discovery.write_points)


def test_discovery_write_points_match_profile_write_points() -> None:
    for prefix, third in (
        ("gen1_25roller", "settings"),
        ("gen1_dimmer", "settings"),
        ("gen2_light", "config"),
        ("gen2_plus1pm", "config"),
    ):
        built = _built(prefix, third)
        assert {w.point: w for w in built.discovery.write_points} == built.profile.write_points()


@pytest.mark.parametrize(
    ("gen", "status", "writable"),
    [
        (1, {"rollers": [{"current_pos": 50, "positioning": True}]}, True),
        (1, {"rollers": [{"current_pos": 50, "positioning": False}]}, False),
        (1, {"rollers": [{"current_pos": 50}]}, True),  # an older firmware does not say
        (2, {"cover:0": {"id": 0, "current_pos": 50, "pos_control": True}}, True),
        (2, {"cover:0": {"id": 0, "current_pos": 50, "pos_control": False}}, False),
    ],
)
def test_an_uncalibrated_roller_is_read_but_not_written(
    gen: int, status: dict[str, Any], writable: bool
) -> None:
    if gen == 1:
        info = parse_info(_load("gen1_25roller_shelly"), _load("gen1_25roller_settings"))
    else:
        info = parse_info(_load("gen2_plus1pm_shelly"), _load("gen2_plus1pm_config"))
    built = build(info, status, 10.0)
    assert any("position" in point for point in _points(built))
    assert any("position" in point for point in built.profile.write_points()) is writable


# --- outputs, pulse and roller buttons (plan 1b, task 3) ---------------------------------------


def _resolved(built: Built) -> tuple[dict[str, WritePoint], list[str]]:
    types = {e.point: e.entity_type for e in built.discovery.entities}
    return resolve_outputs({w.point: w for w in built.discovery.write_points}, types)


def _gen2_built(status: dict[str, Any]) -> Built:
    info = parse_info(_load("gen2_plus1pm_shelly"), _load("gen2_plus1pm_config"))
    return build(info, status, 10.0)


def _gen1_roller_built(roller: dict[str, Any]) -> Built:
    info = parse_info(_load("gen1_25roller_shelly"), _load("gen1_25roller_settings"))
    return build(info, {"rollers": [roller]}, 10.0)


def _shape(write: WritePoint) -> tuple[Any, ...]:
    return (
        write.output,
        write.kind,
        write.action,
        (write.minimum, write.maximum),
        (write.step, write.tolerance),
        (write.confirm_seconds, write.min_interval_seconds),
    )


def test_a_relay_and_its_pulse_are_one_switch_output() -> None:
    built = _built("gen1_shsw1", "settings")
    usable, findings = _resolved(built)
    assert findings == []
    assert _shape(usable["relay_0"]) == (
        "relay_0",
        OutputKind.SWITCH,
        OutputAction.STATE,
        (0, 1),
        (1, 0),
        (10, 2),
    )
    assert _shape(usable["relay_0_pulse"]) == (
        "relay_0",
        OutputKind.SWITCH,
        OutputAction.PULSE,
        (1, 1),
        (1, 0),
        (10, 5),
    )
    types = {e.point: e.entity_type for e in built.discovery.entities}
    assert types["relay_0_pulse"] is EntityType.BUTTON


def test_a_gen2_switch_and_its_pulse_are_one_switch_output() -> None:
    built = _built("gen2_plus1pm", "config")
    usable, findings = _resolved(built)
    assert findings == []
    assert (usable["switch_0"].output, usable["switch_0"].action) == (
        "switch_0",
        OutputAction.STATE,
    )
    assert _shape(usable["switch_0_pulse"]) == (
        "switch_0",
        OutputKind.SWITCH,
        OutputAction.PULSE,
        (1, 1),
        (1, 0),
        (10, 5),
    )


@pytest.mark.parametrize(
    ("prefix", "third"), [("gen1_dimmer", "settings"), ("gen2_light", "config")]
)
def test_a_light_is_one_output_with_state_and_level(prefix: str, third: str) -> None:
    usable, findings = _resolved(_built(prefix, third))
    assert findings == []
    assert _shape(usable["light_0"]) == (
        "light_0",
        OutputKind.LIGHT,
        OutputAction.STATE,
        (0, 1),
        (1, 0),
        (10, 2),
    )
    assert _shape(usable["light_0_brightness"]) == (
        "light_0",
        OutputKind.LIGHT,
        OutputAction.LEVEL,
        (1, 100),
        (1, 2),
        (10, 2),
    )


_CALIBRATED_COVER = {"cover:0": {"id": 0, "current_pos": 50, "pos_control": True, "state": "open"}}


@pytest.mark.parametrize(
    ("built", "name"),
    [
        (_gen1_roller_built({"current_pos": 50, "positioning": True, "state": "stop"}), "roller"),
        (_gen2_built(_CALIBRATED_COVER), "cover"),
    ],
)
def test_a_calibrated_roller_has_its_position_and_three_buttons(built: Built, name: str) -> None:
    usable, findings = _resolved(built)
    assert findings == []
    assert {w.output for w in usable.values()} == {f"{name}_0"}
    assert {w.kind for w in usable.values()} == {OutputKind.ROLLER}
    assert {w.action: w.point for w in usable.values()} == {
        OutputAction.POSITION: f"{name}_0_position",
        OutputAction.UP: f"{name}_0_open",
        OutputAction.DOWN: f"{name}_0_close",
        OutputAction.STOP: f"{name}_0_stop",
    }
    position = usable[f"{name}_0_position"]
    assert (position.minimum, position.maximum, position.tolerance) == (0, 100, 2)
    assert (position.confirm_seconds, position.min_interval_seconds) == (120, 10)
    intervals = {w.action: w.min_interval_seconds for w in usable.values()}
    assert intervals == {
        OutputAction.POSITION: 10,
        OutputAction.UP: 10,
        OutputAction.DOWN: 10,
        OutputAction.STOP: 0,
    }
    for action in (OutputAction.UP, OutputAction.DOWN, OutputAction.STOP):
        button = next(w for w in usable.values() if w.action is action)
        assert (button.minimum, button.maximum, button.confirm_seconds) == (1, 1, 10)
        assert (button.step, button.tolerance) == (1, 0)


@pytest.mark.parametrize(
    ("built", "name"),
    [
        (_gen1_roller_built({"positioning": False, "current_pos": 50, "state": "stop"}), "roller"),
        (_gen2_built({"cover:0": {"id": 0, "state": "stopped"}}), "cover"),  # no current_pos
        (
            _gen2_built(
                {"cover:0": {"id": 0, "current_pos": 50, "pos_control": False, "state": "open"}}
            ),
            "cover",
        ),
    ],
)
def test_an_uncalibrated_roller_has_only_the_buttons(built: Built, name: str) -> None:
    usable, findings = _resolved(built)
    assert findings == []
    assert set(usable) == {f"{name}_0_open", f"{name}_0_close", f"{name}_0_stop"}
    assert f"{name}_0_position" not in {w.point for w in built.discovery.write_points}


def test_a_roller_mode_device_has_no_pulse() -> None:
    built = _built("gen1_25roller", "settings")
    assert not any(w.point.endswith("_pulse") for w in built.discovery.write_points)
    assert not any(e.point.endswith("_pulse") for e in built.discovery.entities)
    assert any(w.point == "roller_0_stop" for w in built.discovery.write_points)


def test_buttons_are_neither_read_nor_addressed() -> None:
    for prefix, third in (
        ("gen1_shsw1", "settings"),
        ("gen1_25roller", "settings"),
        ("gen2_plus1pm", "config"),
    ):
        built = _built(prefix, third)
        buttons = {e.point for e in built.discovery.entities if e.entity_type is EntityType.BUTTON}
        assert buttons
        (group,) = built.discovery.read_groups
        assert not buttons & set(group.points)
        assert not buttons & set(built.profile.variants["http"].points)
        assert {w.point for w in built.discovery.write_points} >= buttons
        for name in buttons:
            assert built.profile.points[name].stages == {}


def test_every_entity_type_is_named_in_the_manifest() -> None:
    manifest = yaml.safe_load((LOCALES.parent / "manifest.yaml").read_text(encoding="utf-8"))
    named = set(manifest["entity_types"])
    for path in sorted(FIXTURES.glob("*_shelly.json")):
        prefix = path.name.removesuffix("_shelly.json")
        third = "config" if prefix.startswith("gen2") else "settings"
        for entity in _built(prefix, third).discovery.entities:
            assert entity.entity_type.value in named, (prefix, entity.point)


def test_the_new_button_names_exist_in_both_languages() -> None:
    for lang in ("de", "en"):
        table = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
        for art in (
            "relay_pulse",
            "switch_pulse",
            "roller_open",
            "roller_close",
            "roller_stop",
            "cover_open",
            "cover_close",
            "cover_stop",
        ):
            assert f"shelly.point.{art}" in table


def _named_in_both_languages(built: Built) -> None:
    catalog = default_catalog()
    for lang in ("de", "en"):
        table = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
        for entity in built.discovery.entities:
            catalog.check(entity)
            assert entity.name in table


def test_three_phase_meter_has_the_returned_energy() -> None:
    status = {
        "em:0": {"total_act_power": -500.0},
        "emdata:0": {
            "a_total_act_energy": 1000.0,
            "a_total_act_ret_energy": 400.0,
            "total_act": 3000.0,
            "total_act_ret": 1200.0,
        },
    }
    built = _gen2(status)
    assert {"em_0_a_returned_energy", "em_0_total_returned_energy"} <= _points(built)
    entities = {e.point: e for e in built.discovery.entities}
    returned = entities["em_0_total_returned_energy"]
    assert (returned.unit, returned.value_behavior) == ("Wh", "total_increasing")
    assert returned.name == "shelly.point.em_returned_energy"
    assert built.profile.variants["http"].points["em_0_total_returned_energy"] == {
        "path": "emdata:0.total_act_ret"
    }
    _named_in_both_languages(built)


def test_single_phase_meter_has_its_energies_from_em1data() -> None:
    status = {
        "em1:0": {"act_power": 100.0, "voltage": 230.0, "current": 0.5},
        "em1data:0": {"total_act_energy": 5000.0, "total_act_ret_energy": 700.0},
    }
    built = _gen2(status)
    assert {"em1_0_energy", "em1_0_returned_energy"} <= _points(built)
    assert built.profile.variants["http"].points["em1_0_returned_energy"] == {
        "path": "em1data:0.total_act_ret_energy"
    }
    assert built.unknown == ()
    _named_in_both_languages(built)


def test_a_measuring_component_has_the_returned_energy() -> None:
    status = {"pm1:0": {"apower": -80.0, "aenergy": {"total": 10.0}, "ret_aenergy": {"total": 4.5}}}
    built = _gen2(status)
    assert _points(built) == {"pm1_0_power", "pm1_0_energy", "pm1_0_returned_energy"}
    variant = built.profile.variants["http"]
    assert variant.points["pm1_0_returned_energy"] == {"path": "pm1:0.ret_aenergy.total"}
    outcomes = evaluate_group(built.profile, variant, {"pm1_0_returned_energy": 4.5}, last_valid={})
    assert outcomes["pm1_0_returned_energy"].value == Decimal("4.5")
    _named_in_both_languages(built)


def test_gen1_energy_meter_has_its_meters_in_wh() -> None:
    gen1 = {
        "relays": [{"ison": False}],
        "emeters": [
            {
                "power": -1200.5,
                "voltage": 231.2,
                "current": 5.2,
                "total": 1000.5,
                "total_returned": 300.0,
            },
            {"power": 10.0, "voltage": 230.0, "current": 0.1, "total": 20.0, "total_returned": 0.0},
        ],
    }
    built = build(parse_info({"type": "SHEM-3", "mac": "AABBCCDDEEFF"}, {}), gen1, 10.0)
    points = _points(built)
    assert {
        "emeter_0_power",
        "emeter_0_energy",
        "emeter_0_returned_energy",
        "emeter_1_voltage",
    } <= points
    variant = built.profile.variants["http"]
    assert variant.points["emeter_0_returned_energy"] == {"path": "emeters.0.total_returned"}
    outcomes = evaluate_group(built.profile, variant, {"emeter_0_energy": 1000.5}, last_valid={})
    assert outcomes["emeter_0_energy"].value == Decimal("1000.5")  # Wh already, no divisor
    _named_in_both_languages(built)
