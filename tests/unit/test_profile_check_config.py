import pytest

from confluxius.config import CORE_CROSS_CHECKS, load_config
from confluxius.web.setup_routes import INTEGRATION_KEYS, _Bad, parse_add

RECORD = {
    "profile": "ex_1000",
    "variant": "modbus",
    "content_hash": "ab" * 32,
    "model": "EX",
    "firmware": "1.2",
    "confirmed_at": "2026-12-01T12:00:00Z",
    "compared": ["ac_power"],
}


def config_with(tmp_path, record_text):
    path = tmp_path / "confluxius.yaml"
    path.write_text(
        f"integrations:\n  - id: dev\n    plugin: example_device\n{record_text}",
        encoding="utf-8",
    )
    return load_config(path, cross_checks=CORE_CROSS_CHECKS)


GOOD = (
    "    profile_check:\n"
    "      profile: ex_1000\n"
    "      variant: modbus\n"
    "      content_hash: abab\n"
    "      model: EX\n"
    "      firmware: '1.2'\n"
    "      confirmed_at: '2026-12-01T12:00:00Z'\n"
    "      compared: [ac_power]\n"
)


def test_profile_check_field_is_accepted_and_kept(tmp_path):
    result = config_with(tmp_path, GOOD)
    assert result.ok, result.issues
    assert result.config["integrations"][0]["profile_check"]["compared"] == ["ac_power"]


def test_entry_without_profile_check_has_none(tmp_path):
    result = config_with(tmp_path, "")
    assert result.ok, result.issues
    assert result.config["integrations"][0]["profile_check"] is None


@pytest.mark.parametrize(
    "bad",
    [
        GOOD.replace("compared: [ac_power]", "compared: []"),
        GOOD.replace("      variant: modbus\n", ""),
        GOOD.replace("compared: [ac_power]", "compared: ac_power"),
        "    profile_check: yes\n",
    ],
)
def test_profile_check_with_wrong_shape_reports_profile_check_invalid(tmp_path, bad):
    result = config_with(tmp_path, bad)
    codes = [(issue.path, issue.code) for issue in result.issues]
    assert (("integrations", 0, "profile_check"), "profile_check_invalid") in codes


def test_parse_add_accepts_profile_check_dict():
    body = {"integration": {"id": "dev", "plugin": "example_device", "profile_check": RECORD}}
    _, integration, _ = parse_add(body)
    assert integration["profile_check"] == RECORD
    assert "profile_check" in INTEGRATION_KEYS


@pytest.mark.parametrize("value", ["text", 5, ["a"], None])
def test_parse_add_rejects_other_types_of_profile_check(value):
    body = {"integration": {"id": "dev", "plugin": "example_device", "profile_check": value}}
    with pytest.raises(_Bad):
        parse_add(body)
