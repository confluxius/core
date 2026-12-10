"""The built-in plugins declare how the wizard sets them up (phase 10d)."""

import json
from pathlib import Path

import pytest

from confluxius.integrations.meter.plugin import MeterIntegration
from confluxius.integrations.schueco_inverter.plugin import SchuecoInverter
from confluxius.integrations.shelly.plugin import ShellyIntegration
from confluxius.integrations.tasmota.plugin import TasmotaIntegration
from confluxius.plugin_api import check_setup

ROOT = Path(__file__).resolve().parents[2] / "src" / "confluxius" / "integrations"
PLUGINS = {
    "meter": MeterIntegration,
    "schueco_inverter": SchuecoInverter,
    "shelly": ShellyIntegration,
    "tasmota": TasmotaIntegration,
}


@pytest.mark.parametrize("name", sorted(PLUGINS))
def test_the_declaration_is_valid(name):
    cls = PLUGINS[name]
    assert cls.wizard is not None
    assert check_setup(cls.wizard, cls.form, cls.kind) == []


def test_the_meter_listens_at_a_reading_head():
    wizard = MeterIntegration.wizard
    assert wizard.attachment.kinds == ("serial_stream",)
    assert wizard.steps == ("connection", "detect", "name")


def test_the_inverter_shares_a_bus():
    wizard = SchuecoInverter.wizard
    assert wizard.attachment.kinds == ("serial", "tcp")
    assert wizard.attachment.adapter == "schueco"
    assert wizard.attachment.shared is True
    assert wizard.steps == ("connection", "address", "test", "name")


def test_shelly_is_a_network_device_that_may_ask_for_a_password():
    wizard = ShellyIntegration.wizard
    attachment = wizard.attachment
    assert attachment.kinds == ("network",)
    assert (attachment.adapter, attachment.default_port) == ("http", 80)
    assert (attachment.tls, attachment.auth) == ("optional", True)
    assert wizard.steps == ("connection", "form:main", "test", "name")


def test_tasmota_is_a_network_device_that_may_ask_for_a_password():
    wizard = TasmotaIntegration.wizard
    attachment = wizard.attachment
    assert attachment.kinds == ("network",)
    assert (attachment.adapter, attachment.default_port) == ("http", 80)
    assert (attachment.tls, attachment.auth) == ("optional", True)
    assert wizard.steps == ("connection", "form:main", "test", "name")


@pytest.mark.parametrize("name", sorted(PLUGINS))
@pytest.mark.parametrize("language", ["de", "en"])
def test_the_texts_exist_in_both_languages(name, language):
    texts = json.loads((ROOT / name / "locales" / f"{language}.json").read_text(encoding="utf-8"))
    assert texts["name"] and texts["description"]
    if name in ("shelly", "tasmota"):
        assert texts["form.main.title"]
