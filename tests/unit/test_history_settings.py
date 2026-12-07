from datetime import time
from decimal import Decimal

import pytest

from confluxius.config import default_settings, load_config
from confluxius.storage.history_settings import HistorySettings, Policy


def test_defaults_match_the_specification():
    settings = HistorySettings.from_settings(default_settings()["storage"]["history"])

    assert settings.enabled is True
    assert settings.bundle_seconds == 30
    assert settings.raw_days == 7
    assert settings.max_database_mb == 2048
    assert settings.cleanup_time == time(3, 30)
    assert settings.rules == ()


def test_a_rule_is_read_with_its_match_and_policy(tmp_path):
    path = tmp_path / "confluxius.yaml"
    path.write_text(
        "storage:\n"
        "  history:\n"
        "    cleanup_time: '04:15'\n"
        "    rules:\n"
        "      - match:\n"
        "          entities: ['sensor.sgi_*']\n"
        "          measurement_classes: [power]\n"
        "        strategy: on_change\n"
        "        threshold: 5\n"
        "        keep_days: 30\n"
        "      - match:\n"
        "          integrations: [meter1]\n"
        "        keep_days: 90\n",
        encoding="utf-8",
    )
    result = load_config(path)
    assert result.ok

    settings = HistorySettings.from_settings(result.config["storage"]["history"])

    assert settings.cleanup_time == time(4, 15)
    first, second = settings.rules
    assert first.match.patterns == ("sensor.sgi_*",)
    assert first.measurement_classes == frozenset({"power"})
    assert first.policy == Policy("on_change", Decimal(5), 10.0, 60.0)
    assert first.keep_days == 30
    assert second.match.integrations == frozenset({"meter1"})
    assert second.policy is None
    assert second.keep_days == 90


@pytest.mark.parametrize(
    ("text", "path"),
    [
        ("rules:\n      - strategy: sometimes\n", ("storage", "history", "rules", 0, "strategy")),
        ("bundle_seconds: 0\n", ("storage", "history", "bundle_seconds")),
        ("cleanup_time: '25:00'\n", ("storage", "history", "cleanup_time")),
    ],
)
def test_invalid_history_settings_are_reported(tmp_path, text, path):
    file = tmp_path / "confluxius.yaml"
    file.write_text("storage:\n  history:\n    " + text, encoding="utf-8")

    result = load_config(file)

    assert not result.ok
    assert path in [tuple(issue.path) for issue in result.issues]


def test_clock_times_without_quotes_stay_text(tmp_path):
    from confluxius.config.loader import load_yaml

    path = tmp_path / "t.yaml"
    path.write_text("a: 23:00\nb: 1:30:00\nc: 1380\nd: 03:30\ne: 1_000\nf: 1.5\n", encoding="utf-8")

    data = load_yaml(path).data

    assert data == {"a": "23:00", "b": "1:30:00", "c": 1380, "d": "03:30", "e": 1000, "f": 1.5}


def test_a_cleanup_time_without_quotes_is_accepted(tmp_path):
    path = tmp_path / "confluxius.yaml"
    path.write_text("storage:\n  history:\n    cleanup_time: 23:00\n", encoding="utf-8")

    result = load_config(path)

    assert result.ok
    settings = HistorySettings.from_settings(result.config["storage"]["history"])
    assert settings.cleanup_time == time(23, 0)


def test_thresholds_without_effect_are_found(tmp_path):
    from confluxius.storage.history_settings import ignored_thresholds

    path = tmp_path / "confluxius.yaml"
    path.write_text(
        "storage:\n  history:\n    rules:\n"
        "      - {strategy: on_change, threshold: 5}\n"
        "      - {strategy: every, threshold: 5}\n"
        "      - {threshold: 2, keep_days: 30}\n"
        "      - {strategy: interval}\n",
        encoding="utf-8",
    )
    result = load_config(path)
    assert result.ok

    assert ignored_thresholds(result.config["storage"]["history"]) == [1, 2]
