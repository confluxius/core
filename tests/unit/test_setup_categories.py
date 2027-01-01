"""The section of the first step of the wizard a plugin belongs to (manifest `category`)."""

from test_setup_profile_texts import forms_of

from confluxius.plugins.manifest import read_manifest

SECTIONS = {
    "inverter": {
        "bluetooth_battery",
        "daly_bms",
        "fronius",
        "goodwe",
        "growatt",
        "huawei",
        "kostal",
        "mppsolar",
        "schueco_inverter",
        "sma",
        "solaredge",
        "sungrow",
        "victron",
    },
    "meter": {"carlo_gavazzi", "eastron", "emlog", "meter", "peacefair", "sma_energy_meter"},
    "switch": {"shelly", "tasmota"},
    "service": {"awattar", "forecast_solar", "openweathermap"},
}
MANIFEST = """\
id: sample
version: 0.1.0
kind: device
entry: plugin:Sample
api: ">=0.33,<0.34"
platforms: [linux-aarch64]
"""


def test_every_offered_plugin_names_its_section(tmp_path):
    forms, _ = forms_of(tmp_path, texts=False)
    found = {item["id"]: item["category"] for item in forms.plugins("de")}
    found.pop("example_device", None)
    expected = {plugin: section for section, plugins in SECTIONS.items() for plugin in plugins}
    assert found == expected


def test_the_category_is_optional_and_from_a_fixed_list(tmp_path):
    (tmp_path / "manifest.yaml").write_text(MANIFEST, encoding="utf-8")
    assert read_manifest(tmp_path).manifest.category == ""
    (tmp_path / "manifest.yaml").write_text(MANIFEST + "category: toaster\n", encoding="utf-8")
    result = read_manifest(tmp_path)
    assert result.manifest is None
    assert result.problems[0].params["field"] == "category"
