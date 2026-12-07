"""The master data service as the application builds it: real versions, real YAML file."""

from test_app import RecordingPlatform, run_app

VALUES = {"name": "Mein Haus", "language": "de"}


def test_the_app_saves_master_data_as_a_version_that_applies_at_once(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seen = {}

    async def during(app):
        service = app._master_data()
        seen["before"] = await service.read()
        seen["result"] = await service.write(None, VALUES)
        seen["after"] = await service.read()
        seen["health"] = app.config_versions.restart_required

    _app, code, _events, _logs = run_app(platform, during)

    assert code == 0
    assert seen["before"].sections["name"].source == "default"
    assert (seen["result"].ok, seen["result"].restart_required) == (True, False)
    assert seen["after"].sections["name"].value == "Mein Haus"
    assert seen["after"].sections["language"].source == "version"
    assert seen["health"] is False


def test_a_section_in_the_yaml_file_cannot_be_changed(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("name: Haus\n", encoding="utf-8")
    seen = {}

    async def during(app):
        service = app._master_data()
        seen["read"] = await service.read()
        seen["write"] = await service.write(None, {"name": "x"})

    run_app(platform, during)

    assert seen["read"].sections["name"].source == "yaml"
    assert seen["read"].sections["name"].editable is False
    assert (seen["write"].ok, seen["write"].code) == (False, "section_owned_by_yaml")


def test_the_language_of_the_yaml_file_is_only_a_starting_value(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("language: en\n", encoding="utf-8")
    seen = {}

    async def during(app):
        service = app._master_data()
        seen["read"] = await service.read()
        seen["write"] = await service.write(None, VALUES)
        seen["after"] = await service.read()

    run_app(platform, during)

    assert seen["read"].sections["language"].editable is True
    assert seen["write"].ok
    assert seen["after"].sections["language"].value == "de"


def test_a_new_language_applies_at_once_and_asks_for_no_restart(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seen = {}

    async def during(app):
        service = app._master_data()
        seen["old"] = app.settings["language"]
        seen["result"] = await service.write(
            None, {"language": "de" if seen["old"] == "en" else "en"}
        )
        seen["now"] = app.settings["language"]
        seen["after"] = await service.read()
        seen["health"] = app.config_versions.restart_required

    run_app(platform, during)

    assert seen["result"].ok
    assert seen["now"] != seen["old"]
    assert (seen["result"].restart_required, seen["after"].restart_required) == (False, False)
    assert seen["health"] is False


def test_the_dialog_sends_every_field_and_an_unchanged_name_needs_no_restart(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seen = {}

    async def during(app):
        service = app._master_data()
        settings = app.settings
        other = "de" if settings["language"] == "en" else "en"
        values = {
            "name": settings["name"],
            "language": other,
            "location": dict(settings["location"]),
        }
        seen["result"] = await service.write(None, values)
        seen["health"] = app.config_versions.restart_required

    run_app(platform, during)

    assert seen["result"].ok, seen["result"]
    assert seen["result"].restart_required is False
    assert seen["health"] is False
