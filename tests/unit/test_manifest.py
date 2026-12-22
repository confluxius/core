from confluxius.plugin_api.contracts import PluginKind
from confluxius.plugin_api.vocabulary import EntityType
from confluxius.plugins.manifest import read_manifest
from confluxius.plugins.problems import PluginProblem

VALID = """\
id: example_service
version: 1.0.0
kind: service
entry: plugin:ExampleService
api: ">=0.33,<0.34"
python: ">=3.11"
platforms: [linux-armv7, linux-aarch64, linux-x86_64]
requires: []
entity_types: [sensor]
"""


def write(tmp_path, text):
    (tmp_path / "manifest.yaml").write_text(text, encoding="utf-8")
    return tmp_path


def fields(result):
    return {(p.code, p.params.get("field")) for p in result.problems}


def test_reads_valid_manifest(tmp_path):
    result = read_manifest(write(tmp_path, VALID))
    assert result.problems == ()
    assert result.manifest.kind is PluginKind.SERVICE
    assert result.manifest.platforms[0] == "linux-armv7"
    assert result.manifest.entity_types == (EntityType.SENSOR,)
    assert result.manifest.requires == ()


def test_missing_required_field_and_bad_platform(tmp_path):
    text = VALID.replace("entry: plugin:ExampleService\n", "").replace("linux-x86_64", "amiga")
    result = read_manifest(write(tmp_path, text))
    assert result.manifest is None
    assert fields(result) == {
        ("manifest_invalid", "entry"),
        ("manifest_invalid", "platforms.2"),
    }
    assert {p.plugin for p in result.problems} == {tmp_path.name}


def test_bad_id_entry_and_specifier(tmp_path):
    text = (
        VALID.replace("id: example_service", "id: Example-Service")
        .replace("plugin:ExampleService", "plugin")
        .replace('">=0.33,<0.34"', '"about 0.2"')
    )
    assert fields(read_manifest(write(tmp_path, text))) == {
        ("manifest_invalid", "id"),
        ("manifest_invalid", "entry"),
        ("manifest_invalid", "api"),
    }


def test_bad_python_specifier_and_requirement(tmp_path):
    text = VALID.replace('">=3.11"', '"newer"').replace("requires: []", 'requires: ["not a req!"]')
    result = read_manifest(write(tmp_path, text))
    assert fields(result) == {
        ("manifest_invalid", "python"),
        ("manifest_invalid", "requires.0"),
    }
    assert "not a req" not in repr(result.problems)


def test_version_must_be_pep440(tmp_path):
    text = VALID.replace("version: 1.0.0", "version: one")
    result = read_manifest(write(tmp_path, text))
    assert result.manifest is None
    assert result.problems == (
        PluginProblem(
            tmp_path.name, "manifest_invalid", {"field": "version", "issue": "invalid_version"}
        ),
    )


def test_empty_platforms(tmp_path):
    text = VALID.replace(
        "platforms: [linux-armv7, linux-aarch64, linux-x86_64]",
        "platforms: []",
    )
    result = read_manifest(write(tmp_path, text))
    assert [(p.params["field"], p.params["issue"]) for p in result.problems] == [
        ("platforms", "empty")
    ]


def test_bad_kind_and_entity_type(tmp_path):
    text = VALID.replace("kind: service", "kind: gadget").replace("[sensor]", "[toaster]")
    assert fields(read_manifest(write(tmp_path, text))) == {
        ("manifest_invalid", "kind"),
        ("manifest_invalid", "entity_types.0"),
    }


def test_unreadable_manifest(tmp_path):
    result = read_manifest(write(tmp_path, "id: [unclosed\n"))
    assert [p.code for p in result.problems] == ["manifest_unreadable"]
    assert result.problems[0].params == {}
    assert result.manifest is None


def test_missing_or_non_mapping_manifest_is_unreadable(tmp_path):
    assert [p.code for p in read_manifest(tmp_path).problems] == ["manifest_unreadable"]
    result = read_manifest(write(tmp_path, "- a\n- b\n"))
    assert [p.code for p in result.problems] == ["manifest_unreadable"]


def test_reading_runs_no_plugin_code(tmp_path):
    write(tmp_path, VALID)
    (tmp_path / "__init__.py").write_text("raise SystemExit('imported')\n", encoding="utf-8")
    assert read_manifest(tmp_path).manifest is not None


def test_reads_history_is_only_for_export_plugins(tmp_path):
    declared = VALID + "reads_history: true\n"
    refused = read_manifest(write(tmp_path, declared))
    assert [(p.params["field"], p.params["issue"]) for p in refused.problems] == [
        ("reads_history", "only_for_export")
    ]
    allowed = read_manifest(write(tmp_path, declared.replace("kind: service", "kind: export")))
    assert allowed.problems == ()
    assert allowed.manifest.reads_history is True


def test_retired_platforms_are_dropped_with_a_warning(tmp_path, caplog):
    text = VALID.replace(
        "platforms: [linux-armv7, linux-aarch64, linux-x86_64]",
        "platforms: [linux-x86_64, windows-x86, windows-x86_64]",
    )
    caplog.set_level("WARNING", logger="confluxius.plugins.manifest")
    result = read_manifest(write(tmp_path, text))
    assert result.problems == ()
    assert result.manifest.platforms == ("linux-x86_64",)
    assert "windows-x86" in caplog.text and tmp_path.name in caplog.text


def test_only_retired_platforms_load_but_name_no_platform(tmp_path):
    text = VALID.replace(
        "platforms: [linux-armv7, linux-aarch64, linux-x86_64]", "platforms: [windows-x86_64]"
    )
    result = read_manifest(write(tmp_path, text))
    assert result.problems == ()
    assert result.manifest.platforms == ()


def test_only_retired_platforms_are_unsupported_on_every_system(tmp_path):
    from confluxius.plugins.compat import Environment, check_manifest

    text = VALID.replace(
        "platforms: [linux-armv7, linux-aarch64, linux-x86_64]", "platforms: [windows-x86_64]"
    )
    manifest = read_manifest(write(tmp_path, text)).manifest
    found = [
        p
        for p in check_manifest(manifest, Environment.current())
        if p.code == "platform_unsupported"
    ]
    assert len(found) == 1
    assert found[0].params["supported"] == "—"


def test_the_result_names_the_retired_platforms(tmp_path):
    text = VALID.replace(
        "platforms: [linux-armv7, linux-aarch64, linux-x86_64]",
        "platforms: [linux-x86_64, windows-x86, windows-x86_64]",
    )
    assert read_manifest(write(tmp_path, text)).retired == ("windows-x86", "windows-x86_64")
    assert read_manifest(write(tmp_path, VALID)).retired == ()
