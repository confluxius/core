"""The meter plugin reads an optical reading head on a serial port (USB). A reading head with WLAN
is another kind of device: the short text of the tile names USB, the admin guide says that WLAN
heads are not read."""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LOCALES = ROOT / "src" / "confluxius" / "integrations" / "meter" / "locales"
DOC = ROOT / "docs" / "admin" / "geraet-einrichten.md"


@pytest.mark.parametrize("language", ["de", "en"])
def test_the_description_says_usb(language):
    texts = json.loads((LOCALES / f"{language}.json").read_text(encoding="utf-8"))
    assert "USB" in texts["description"]


def test_the_admin_guide_says_the_meter_needs_a_usb_reading_head_and_not_a_wlan_one():
    text = DOC.read_text(encoding="utf-8")
    start = text.index("## Stromzähler")
    section = text[start : text.index("\n## ", start + 5)]
    assert "USB" in section
    assert "WLAN" in section
    assert "Tasmota" in section  # the WLAN heads run it: the guide names the other way


def test_the_admin_guide_does_not_promise_that_the_tasmota_plugin_reads_meter_values():
    """The Tasmota plugin reads temperature, humidity and pressure; the meter values of a reading
    head (consumption, feed-in, power) are not among them."""
    text = DOC.read_text(encoding="utf-8")
    start = text.index("## Stromzähler")
    section = text[start : text.index(chr(10) + "## ", start + 5)]
    assert "lässt sich über das Plugin Tasmota einrichten" not in section
    assert "noch nicht" in section  # the guide says it is not supported yet
