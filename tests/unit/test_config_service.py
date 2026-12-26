"""The master data service: the sections `name`, `language` and `location` on top of the
configuration versions."""

from test_config_versions import scenario

from confluxius.config_service import MasterDataService
from confluxius.i18n import CORE_LOCALES, Translator

SETTINGS = {"name": "", "language": "en", "location": {"latitude": None, "longitude": None}}
GOOD = {
    "name": "Mein Haus",
    "language": "de",
    "location": {
        "latitude": 51.2,
        "longitude": 6.8,
        "elevation": 40,
        "timezone": "Europe/Berlin",
    },
}


def service_of(versions, *, yaml_sections=frozenset(), language="de", apply=None):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    return MasterDataService(
        versions,
        settings=lambda: {**SETTINGS, "language": language},
        yaml_sections=lambda: frozenset(yaml_sections),
        translator=translator,
        apply=apply or (lambda values: None),
    )


def test_read_reports_default_source_without_version(tmp_path):
    async def body(versions):
        data = await service_of(versions).read()
        assert data.revision is None
        assert {name: s.source for name, s in data.sections.items()} == {
            "name": "default",
            "language": "default",
            "location": "default",
            "device_order": "default",
        }
        assert all(s.editable for s in data.sections.values())

    scenario(tmp_path, body)


def test_read_marks_yaml_section_not_editable(tmp_path):
    async def body(versions):
        data = await service_of(versions, yaml_sections={"location"}).read()
        assert data.sections["location"].source == "yaml"
        assert data.sections["location"].editable is False
        assert data.sections["language"].editable is True

    scenario(tmp_path, body)


def test_write_saves_and_activates(tmp_path):
    async def body(versions):
        service = service_of(versions)
        result = await service.write(None, GOOD)
        assert (result.ok, result.code, result.revision) == (True, None, 1)
        assert result.restart_required is False  # the platform has taken it over
        data = await service.read()
        assert data.revision == 1
        assert data.sections["name"].value == "Mein Haus"
        assert data.sections["name"].source == "version"
        assert data.sections["location"].value["timezone"] == "Europe/Berlin"

    scenario(tmp_path, body)


def test_write_with_stale_revision_changes_nothing(tmp_path):
    async def body(versions):
        service = service_of(versions)
        assert (await service.write(None, GOOD)).ok
        stale = await service.write(None, {**GOOD, "name": "Anderes Haus"})
        assert (stale.ok, stale.code, stale.active) == (False, "stale_revision", 1)
        assert (await service.read()).sections["name"].value == "Mein Haus"
        assert [v.state for v in await versions.list()] == ["active"]

    scenario(tmp_path, body)


def test_write_to_yaml_owned_section_is_refused(tmp_path):
    async def body(versions):
        service = service_of(versions, yaml_sections={"language"})
        result = await service.write(None, GOOD)
        assert (result.ok, result.code) == (False, "section_owned_by_yaml")
        assert await versions.list() == []

    scenario(tmp_path, body)


def test_write_invalid_values_return_issues_in_platform_language(tmp_path):
    async def body(versions):
        service = service_of(versions)
        bad = {**GOOD, "location": {**GOOD["location"], "longitude": None, "timezone": "No/Where"}}
        result = await service.write(None, bad)
        assert (result.ok, result.code) == (False, "invalid")
        by_code = {issue.code: issue for issue in result.issues}
        assert set(by_code) == {"location_incomplete", "timezone_unknown"}
        assert by_code["timezone_unknown"].path == ("location", "timezone")
        assert by_code["timezone_unknown"].message == "Dieser Zeitzonenname ist unbekannt."
        assert await versions.list() == []  # the failed draft does not stay behind

    scenario(tmp_path, body)


def test_write_keeps_other_sections_of_the_version(tmp_path):
    async def body(versions):
        service = service_of(versions)
        saved = await versions.save_draft(
            {"integrations": [{"id": "b", "plugin": "y"}]}, None, origin="test"
        )
        assert (await versions.activate(saved.revision, None)).ok
        result = await service.write(1, GOOD)
        assert result.ok, result
        _, content = await versions.get(result.revision)
        assert content["integrations"] == [{"id": "b", "plugin": "y"}]
        assert content["language"] == "de"

    scenario(tmp_path, body)


def test_timezones_contains_europe_berlin_and_only_region_names(tmp_path):
    async def body(versions):
        names = service_of(versions).timezones()
        assert "Europe/Berlin" in names and "UTC" in names
        assert names == sorted(names)
        assert "Europe" not in names and not any(n.startswith("posix/") for n in names)

    scenario(tmp_path, body)


def test_saving_name_and_location_needs_no_restart(tmp_path):
    async def body(versions):
        taken = []
        result = await service_of(versions, apply=taken.append).write(None, GOOD)
        assert (result.ok, result.restart_required) == (True, False)
        assert taken == [GOOD]

    scenario(tmp_path, body)


def test_a_change_that_waited_keeps_waiting_and_so_does_one_that_could_not_be_taken_over(
    tmp_path, caplog
):
    def broken(values):
        raise RuntimeError("secret detail")

    async def body(versions):
        failed = await service_of(versions, apply=broken).write(None, GOOD)
        assert (failed.ok, failed.restart_required) == (True, True)
        later = await service_of(versions).write(failed.revision, {"name": "Neu"})
        assert (later.ok, later.restart_required) == (True, True)

    scenario(tmp_path, body)
    assert "master_data_not_applied" in caplog.text and "secret detail" not in caplog.text
