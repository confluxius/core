from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.processing.chain import evaluate_group
from confluxius.integrations.meter.catalog import (
    build_profile,
    point_name,
    properties,
    raws,
)
from confluxius.integrations.meter.sml import SmlFramer, parse_sml
from confluxius.integrations.meter.telegram import ObisValue, Telegram
from confluxius.plugin_api import Quality

ROOT = Path(__file__).resolve().parents[5]
FIXTURES = ROOT / "tests" / "fixtures" / "meter"
LOCALES = ROOT / "src" / "confluxius" / "integrations" / "meter" / "locales"


def _telegram(name: str) -> Telegram:
    frame = SmlFramer().feed((FIXTURES / name).read_bytes())[0]
    return parse_sml(frame)


def _names(*codes: str) -> set[str]:
    return {point_name(f"1-0:{code}*255") for code in codes}


def test_point_name() -> None:
    assert point_name("1-0:16.7.0*255") == "obis_1_0_16_7_0_255"
    assert point_name("16.7.0") == "obis_1_0_16_7_0_255"


def test_basic_profile() -> None:
    telegram = _telegram("sml_basic.bin")
    profile = build_profile(telegram)
    assert set(profile.points) == {"obis_1_0_1_8_0_255", "obis_1_0_2_8_0_255"}
    assert set(profile.variants["stream"].points) == set(profile.points)
    assert profile.manufacturer == ""
    assert properties(telegram).coarse_counters is True


def test_full_profile() -> None:
    telegram = _telegram("sml_full.bin")
    profile = build_profile(telegram)
    assert set(profile.points) == _names(
        "1.8.0", "2.8.0", "16.7.0", "36.7.0", "56.7.0", "76.7.0",
        "32.7.0", "52.7.0", "72.7.0", "31.7.0", "51.7.0", "71.7.0",
        "14.7.0", "81.7.1", "81.7.2", "81.7.4", "81.7.15", "81.7.26",
    )  # fmt: skip
    props = properties(telegram)
    assert props.coarse_counters is False
    assert props.firmware == "5"
    assert "1-0:96.50.1*1" in props.unknown
    assert "1-0:96.1.0*255" in props.known


def test_flag_lookup() -> None:
    server_id = "0a01" + b"LGZ".hex() + "0000000000"
    telegram = Telegram(format="sml", server_id=server_id)
    assert build_profile(telegram).manufacturer == "Landis+Gyr"
    assert properties(telegram).manufacturer == "Landis+Gyr"


def test_unit_mismatch_is_unknown() -> None:
    value = ObisValue("1-0:16.7.0*255", Decimal(5), 30, 0)
    telegram = Telegram(format="sml", server_id="", values=(value,))
    assert properties(telegram).unknown == ("1-0:16.7.0*255",)
    assert not build_profile(telegram).points
    assert raws(telegram) == {}


def test_evaluate_chain() -> None:
    telegram = _telegram("sml_full.bin")
    profile = build_profile(telegram)
    values = raws(telegram)
    outcomes = evaluate_group(profile, profile.variants["stream"], values, last_valid={})
    assert set(outcomes) == set(profile.points)
    assert all(o.quality is Quality.VALID for o in outcomes.values())


def test_counter_backwards_implausible() -> None:
    telegram = _telegram("sml_basic.bin")
    profile = build_profile(telegram)
    point = "obis_1_0_1_8_0_255"
    outcomes = evaluate_group(
        profile,
        profile.variants["stream"],
        raws(telegram),
        last_valid={point: Decimal(9999999999)},
    )
    assert outcomes[point].quality is Quality.IMPLAUSIBLE
    assert outcomes[point].reason == "decreasing"


def test_entities_pass_catalog() -> None:
    catalog = default_catalog()
    profile = build_profile(_telegram("sml_full.bin"))
    for point in profile.points.values():
        assert point.entity is not None
        catalog.check(point.entity)


def test_translations_cover_every_entity_name() -> None:
    texts = {
        lang: json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
        for lang in ("de", "en")
    }
    profile = build_profile(_telegram("sml_full.bin"))
    for point in profile.points.values():
        for text in texts.values():
            assert point.entity.name in text


@pytest.mark.parametrize("code", ["1.8.1", "2.8.4", "21.7.0", "41.7.0", "61.7.0"])
def test_other_catalog_codes_have_translations(code: str) -> None:
    key = "meter.obis." + code.replace(".", "_")
    for lang in ("de", "en"):
        assert key in json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))


def test_momentary_power_is_positive_import_and_without_role() -> None:
    profile = build_profile(_telegram("sml_full.bin"))
    power = profile.points["obis_1_0_16_7_0_255"].entity
    assert (power.sign_convention, power.role) == ("positive_import", "none")
    assert profile.points["obis_1_0_1_8_0_255"].entity.sign_convention == "none"


def test_a_directed_role_fits_the_signed_momentary_power() -> None:
    from dataclasses import replace

    catalog = default_catalog()
    power = build_profile(_telegram("sml_full.bin")).points["obis_1_0_16_7_0_255"].entity
    for role in ("house_consumption", "pv_production", "grid_import", "grid_power"):
        catalog.check(replace(power, role=role))
    with pytest.raises(Exception, match="sign_convention_mismatch"):
        catalog.check(replace(power, role="battery_power"))
