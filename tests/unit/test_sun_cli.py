import json

from confluxius.__main__ import main


def write(tmp_path, text):
    path = tmp_path / "confluxius.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_sun_cli_prints_times(tmp_path, capsys):
    path = write(
        tmp_path,
        "location: {latitude: 52.52, longitude: 13.405, timezone: Europe/Berlin}\n",
    )
    assert main(["--config", str(path), "--sun"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert set(body) == {"date", "timezone", "sunrise", "sunset", "polar"}
    assert body["timezone"] == "Europe/Berlin"
    assert body["polar"] is None
    # local time with offset: +01:00 or +02:00 in Berlin
    assert body["sunrise"][-6:] in ("+01:00", "+02:00")
    assert body["sunset"][-6:] in ("+01:00", "+02:00")


def test_sun_cli_without_location_exit_1(tmp_path, capsys):
    path = write(tmp_path, "language: en\n")
    assert main(["--config", str(path), "--sun"]) == 1
    assert "location" in capsys.readouterr().out.lower()


def test_sun_cli_for_apia_prints_a_morning_sunrise(tmp_path, capsys):
    path = write(
        tmp_path, "location: {latitude: -13.83, longitude: -171.76, timezone: Pacific/Apia}\n"
    )
    assert main(["--config", str(path), "--sun"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["sunrise"][:10] == body["date"]
    assert 5 <= int(body["sunrise"][11:13]) <= 8
    assert body["sunrise"].endswith("+13:00")


def test_sun_cli_incomplete_location_prints_the_translated_issue(tmp_path, capsys):
    path = write(tmp_path, "location: {timezone: Europe/Berlin}\n")
    assert main(["--config", str(path), "--sun"]) == 1
    assert "Latitude and longitude must be given together." in capsys.readouterr().out
