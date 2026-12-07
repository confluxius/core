import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from test_app import RecordingPlatform, run_app

from confluxius.config import default_settings, load_config
from confluxius.plugin_api.series import SeriesPoint
from confluxius.status import AppStatus
from confluxius.storage.series_settings import SeriesSettings
from confluxius.web.serialize import health_json

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)


def test_series_service_runs_and_creates_series_db(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seen = {}

    async def during(app):
        seen["service"] = app.series
        result = await app.series.publish(
            "a/price",
            [SeriesPoint(NOW, Decimal("1.5"))],
            resolution=timedelta(minutes=15),
            unit="ct",
        )
        seen["result"] = result
        seen["read"] = await app.series.read("a/price")

    _app, code, _events, _logs = run_app(platform, during)

    assert code == 0 and seen["service"] is not None
    assert (seen["result"].version, seen["result"].created) == (1, True)
    assert seen["read"].points[0].value == Decimal("1.5")
    assert (platform.data_dir / "series.db").exists()


def test_series_can_be_switched_off(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "storage: {series: {enabled: false}}\n", encoding="utf-8"
    )
    seen = {}

    async def during(app):
        seen["service"] = app.series
        seen["health"] = AppStatus(app).health().series

    _app, code, _events, _logs = run_app(platform, during)

    assert code == 0 and seen["service"] is None and seen["health"] is None
    assert not (platform.data_dir / "series.db").exists()


def test_an_unopenable_series_file_leaves_the_platform_running(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    (platform.data_dir / "series.db").mkdir(parents=True)
    seen = {}

    async def during(app):
        seen["service"] = app.series
        seen["health"] = AppStatus(app).health().series

    with caplog.at_level(logging.WARNING, logger="confluxius.app"):
        _app, code, _events, _logs = run_app(platform, during)

    assert code == 0 and seen["service"] is None
    assert seen["health"] == {"available": False}  # not null: that means switched off
    assert (platform.data_dir / "series.db").is_dir()  # left as it was
    assert any("cannot open series" in r.getMessage() for r in caplog.records)


def test_health_has_a_series_block(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seen = {}

    async def during(app):
        await app.series.publish(
            "a/price", [SeriesPoint(NOW, Decimal(1))], resolution=timedelta(minutes=15), unit=""
        )
        await app.series.publish(
            "a/price", [SeriesPoint(NOW, Decimal(1))], resolution=timedelta(minutes=15), unit=""
        )
        health = AppStatus(app).health()
        seen["block"] = health.series
        seen["json"] = health_json(health, app.translator)["series"]

    _app, code, _events, _logs = run_app(platform, during)

    assert code == 0
    assert seen["block"] == seen["json"]
    assert seen["json"]["available"] is True and seen["json"]["keys"] == 1
    assert seen["json"]["versions_written"] == 1 and seen["json"]["unchanged"] == 1
    assert seen["json"]["last_cleanup"] is None


def test_defaults_and_values_of_the_series_settings(tmp_path):
    assert SeriesSettings.from_settings(default_settings()["storage"]["series"]) == SeriesSettings(
        True, 90
    )
    path = tmp_path / "confluxius.yaml"
    path.write_text("storage:\n  series:\n    keep_days: 7\n", encoding="utf-8")
    result = load_config(path)
    assert result.ok
    assert SeriesSettings.from_settings(result.config["storage"]["series"]).keep_days == 7


@pytest.mark.parametrize("days", [0, 3651])
def test_keep_days_is_validated(tmp_path, days):
    path = tmp_path / "confluxius.yaml"
    path.write_text(f"storage:\n  series:\n    keep_days: {days}\n", encoding="utf-8")

    result = load_config(path)

    assert not result.ok
    assert ("storage", "series", "keep_days") in [tuple(i.path) for i in result.issues]
