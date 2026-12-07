import pytest

from confluxius.config import default_settings, load_config
from confluxius.storage.commands_settings import CommandsSettings


def load(tmp_path, text):
    path = tmp_path / "confluxius.yaml"
    path.write_text(text, encoding="utf-8")
    return load_config(path)


def test_defaults_match_the_design():
    settings = CommandsSettings.from_settings(default_settings()["control"])

    assert settings == CommandsSettings(
        enabled=True,
        dedup_seconds=60,
        device_min_interval_seconds=2,
        execute_timeout_seconds=30,
        queue_limit=16,
        keep_days=365,
        active=False,
        devices=frozenset(),
        reconcile_seconds=300,
    )


def test_values_from_the_file_are_read(tmp_path):
    result = load(
        tmp_path,
        "control:\n  enabled: false\n  dedup_seconds: 10\n  device_min_interval_seconds: 0\n"
        "  execute_timeout_seconds: 300\n  queue_limit: 256\n  keep_days: 30\n",
    )
    assert result.ok

    settings = CommandsSettings.from_settings(result.config["control"])

    assert (settings.enabled, settings.dedup_seconds, settings.keep_days) == (False, 10, 30)
    assert settings.queue_limit == 256


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("dedup_seconds", 9),
        ("dedup_seconds", 601),
        ("device_min_interval_seconds", -1),
        ("device_min_interval_seconds", 3601),
        ("execute_timeout_seconds", 0.5),
        ("execute_timeout_seconds", 301),
        ("queue_limit", 0),
        ("queue_limit", 257),
        ("keep_days", 29),
        ("keep_days", 3651),
        ("reconcile_seconds", 9),
        ("reconcile_seconds", 86_401),
    ],
)
def test_out_of_range_values_are_reported(tmp_path, key, value):
    result = load(tmp_path, f"control:\n  {key}: {value}\n")

    assert not result.ok
    assert ("control", key) in [tuple(issue.path) for issue in result.issues]


def test_dedup_seconds_boundaries_are_valid(tmp_path):
    assert load(tmp_path, "control:\n  dedup_seconds: 10\n").ok
    assert load(tmp_path, "control:\n  dedup_seconds: 600\n").ok


def test_control_active_and_devices_are_read(tmp_path):
    result = load(tmp_path, "control:\n  active: true\n  devices: [shelly:abc, shelly:def]\n")
    assert result.ok

    settings = CommandsSettings.from_settings(result.config["control"])

    assert settings.active is True
    assert settings.devices == frozenset({"shelly:abc", "shelly:def"})


def test_control_active_must_be_a_boolean(tmp_path):
    result = load(tmp_path, "control:\n  active: 1\n")

    assert not result.ok
    assert ("control", "active") in [tuple(issue.path) for issue in result.issues]


def test_control_devices_are_limited_in_number_and_length(tmp_path):
    many = ", ".join(f"d{n}" for n in range(257))
    too_many = load(tmp_path, f"control:\n  devices: [{many}]\n")
    long_text = load(tmp_path, f"control:\n  devices: ['{'x' * 129}']\n")
    edge = load(tmp_path, f"control:\n  devices: ['{'x' * 128}']\n")

    assert ("control", "devices") in [tuple(i.path) for i in too_many.issues]
    assert ("control", "devices", 0) in [tuple(i.path) for i in long_text.issues]
    assert edge.ok
    assert load(tmp_path, "control:\n  devices: [a, b, c]\n").ok


def test_an_unknown_control_key_is_still_rejected(tmp_path):
    result = load(tmp_path, "control:\n  enable_all: true\n")

    assert not result.ok
    assert ("control", "enable_all") in [tuple(issue.path) for issue in result.issues]


def test_reconcile_seconds_boundaries_are_valid(tmp_path):
    assert load(tmp_path, "control:" + chr(10) + "  reconcile_seconds: 10" + chr(10)).ok
    assert load(tmp_path, "control:" + chr(10) + "  reconcile_seconds: 86400" + chr(10)).ok
