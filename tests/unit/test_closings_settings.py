from confluxius.config import default_settings, load_config
from confluxius.storage.closings_settings import ClosingsSettings


def test_defaults_match_the_design():
    settings = ClosingsSettings.from_settings(default_settings()["storage"]["closings"])

    assert (settings.enabled, settings.wait_minutes, settings.lookback_days) == (True, 120, 14)


def test_values_from_the_file_are_read(tmp_path):
    path = tmp_path / "confluxius.yaml"
    path.write_text(
        "storage:\n  closings:\n    enabled: false\n    wait_minutes: 30\n    lookback_days: 3\n",
        encoding="utf-8",
    )
    result = load_config(path)
    assert result.ok

    settings = ClosingsSettings.from_settings(result.config["storage"]["closings"])

    assert (settings.enabled, settings.wait_minutes, settings.lookback_days) == (False, 30, 3)


def test_out_of_range_values_are_reported(tmp_path):
    path = tmp_path / "confluxius.yaml"
    path.write_text(
        "storage:\n  closings:\n    wait_minutes: 1441\n    lookback_days: 0\n", encoding="utf-8"
    )

    result = load_config(path)

    paths = [tuple(issue.path) for issue in result.issues]
    assert not result.ok
    assert ("storage", "closings", "wait_minutes") in paths
    assert ("storage", "closings", "lookback_days") in paths
