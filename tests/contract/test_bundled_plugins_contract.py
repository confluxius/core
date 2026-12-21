# tests/contract/test_bundled_plugins_contract.py
import yaml

from confluxius.plugins.contract import check_plugin
from confluxius.plugins.discovery import BUILTIN_ROOT


def test_bundled_modbus_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "modbus")
    assert [f for f in findings if f.severity == "error"] == []


def test_bundled_http_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "http")
    assert [f for f in findings if f.severity == "error"] == []


def test_bundled_mqtt_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "mqtt")
    assert [f for f in findings if f.severity == "error"] == []


def test_bundled_schueco_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "schueco")
    assert [f for f in findings if f.severity == "error"] == []


def test_bundled_schueco_inverter_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "schueco_inverter")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_meter_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "meter")
    assert [f for f in findings if f.severity == "error"] == []


def test_bundled_tasmota_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "tasmota")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_growatt_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "growatt")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_eastron_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "eastron")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_sma_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "sma")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_kostal_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "kostal")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_fronius_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "fronius")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_goodwe_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "goodwe")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_sungrow_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "sungrow")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_huawei_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "huawei")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_solaredge_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "solaredge")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_peacefair_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "peacefair")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_carlo_gavazzi_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "carlo_gavazzi")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_victron_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "victron")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_daly_plugins_pass_the_contract_kit():
    for plugin in ("daly", "daly_bms"):
        findings = check_plugin(BUILTIN_ROOT / plugin)
        assert [f for f in findings if f.severity != "info"] == [], plugin


def test_bundled_emlog_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "emlog")
    assert [f for f in findings if f.severity != "info"] == []


def test_bundled_pi30_plugins_pass_the_contract_kit():
    for plugin in ("pi30", "mppsolar"):
        findings = check_plugin(BUILTIN_ROOT / plugin)
        assert [f for f in findings if f.severity != "info"] == [], plugin


# A Victron GX gives its solar chargers and battery monitors their unit IDs itself (since Venus
# 2.60): there is no factory setting, the hint of the profile says where the GX shows the number.
NO_FACTORY_ADDRESS = {"victron/solarcharger.yaml:modbus", "victron/battery.yaml:modbus"}


def test_every_bundled_modbus_profile_suggests_the_factory_address():
    # The wizard fills the bus address (unit id) in from the profile; without one a person with
    # one device on USB must look up a number that is nearly always the factory setting.
    missing = [
        f"{path.parent.parent.name}/{path.name}:{name}"
        for path in sorted(BUILTIN_ROOT.glob("*/profiles/*.yaml"))
        for name, variant in (
            yaml.safe_load(path.read_text(encoding="utf-8")).get("variants") or {}
        ).items()
        if variant.get("transport") == "modbus"
        and "address" not in ((variant.get("setup") or {}).get("defaults") or {})
    ]
    assert sorted(set(missing) - NO_FACTORY_ADDRESS) == []
    # an exemption that no longer applies must go, or it would hide a later regression
    assert sorted(NO_FACTORY_ADDRESS - set(missing)) == []


def test_bundled_sma_energy_meter_plugin_passes_the_contract_kit():
    findings = check_plugin(BUILTIN_ROOT / "sma_energy_meter")
    assert [f for f in findings if f.severity == "error"] == []
