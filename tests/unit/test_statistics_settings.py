from confluxius.config import default_settings, load_config
from confluxius.storage.statistics_settings import StatisticsSettings


def test_defaults_match_the_specification():
    settings = StatisticsSettings.from_settings(default_settings()["storage"]["statistics"])

    assert settings.enabled is True
    assert settings.flush_seconds == 300


def test_values_from_the_file_are_read(tmp_path):
    path = tmp_path / "confluxius.yaml"
    path.write_text(
        "storage:\n  statistics:\n    enabled: false\n    flush_seconds: 60\n", encoding="utf-8"
    )
    result = load_config(path)
    assert result.ok

    settings = StatisticsSettings.from_settings(result.config["storage"]["statistics"])

    assert settings.enabled is False
    assert settings.flush_seconds == 60


def test_a_flush_interval_below_ten_seconds_is_reported(tmp_path):
    path = tmp_path / "confluxius.yaml"
    path.write_text("storage:\n  statistics:\n    flush_seconds: 5\n", encoding="utf-8")

    result = load_config(path)

    assert not result.ok
    assert ("storage", "statistics", "flush_seconds") in [
        tuple(issue.path) for issue in result.issues
    ]
