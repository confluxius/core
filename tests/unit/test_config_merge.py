import json
from pathlib import Path

from confluxius.config import CORE_CROSS_CHECKS, load_config
from confluxius.config.loader import SecretRef
from confluxius.config.merge import (
    VersionDocument,
    from_json_secrets,
    owned_sections,
    version_source,
)
from confluxius.plugin_api import Secret

LOCALES = Path(__file__).parents[2] / "src" / "confluxius" / "i18n" / "locales"
NEW_CODES = (
    "id_in_yaml_and_version",
    "section_owned_by_yaml",
    "version_not_mapping",
    "secret_in_clear",
)


def write(tmp_path, text, name="confluxius.yaml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def load(path, version=None, secrets=None):
    return load_config(path, secrets, cross_checks=CORE_CROSS_CHECKS, version=version)


def doc(content, revision=7):
    return VersionDocument(revision, content)


def test_version_source():
    assert version_source(7) == "version 7"


def test_without_version_nothing_changes(tmp_path):
    path = write(tmp_path, "integrations:\n  - {id: a, plugin: x}\n")
    plain = load_config(path, cross_checks=CORE_CROSS_CHECKS)
    explicit = load(path, None)
    assert plain.config == explicit.config
    assert plain.issues == explicit.issues


def test_integrations_are_joined_by_id(tmp_path):
    path = write(tmp_path, "integrations:\n  - {id: a, plugin: x}\n")
    result = load(path, doc({"integrations": [{"id": "b", "plugin": "y"}]}))
    assert result.ok, result.issues
    assert [e["id"] for e in result.config["integrations"]] == ["a", "b"]


def _res(rid, device="/dev/ttyUSB0"):
    return {"id": rid, "kind": "serial", "device": device, "adapter": "schueco"}


def test_resources_are_joined_by_id(tmp_path):
    path = write(
        tmp_path, "resources:\n  - {id: a, kind: serial, device: /dev/ttyUSB0, adapter: schueco}\n"
    )
    result = load(path, doc({"resources": [_res("b", "/dev/ttyUSB1")]}))
    assert result.ok, result.issues
    assert [e["id"] for e in result.config["resources"]] == ["a", "b"]


def test_resource_id_in_yaml_and_version_is_an_issue(tmp_path):
    text = "language: en\nresources:\n  - {id: a, kind: serial, device: /dev/ttyUSB0}\n"
    result = load(write(tmp_path, text), doc({"resources": [_res("a", "/dev/ttyUSB1")]}))
    assert [(i.code, i.path) for i in result.issues] == [
        ("id_in_yaml_and_version", ("resources", 0, "id"))
    ]
    assert result.issues[0].params["line"] == 3


def test_resources_only_in_version_are_taken(tmp_path):
    path = write(tmp_path, "integrations: []\n")
    result = load(path, doc({"resources": [_res("b")]}))
    assert result.ok, result.issues
    assert [e["id"] for e in result.config["resources"]] == ["b"]


def test_null_resources_in_yaml_join_the_version(tmp_path):
    result = load(write(tmp_path, "resources:\n"), doc({"resources": [_res("b")]}))
    assert result.ok, result.issues
    assert [e["id"] for e in result.config["resources"]] == ["b"]


def test_issue_in_a_joined_version_resource_names_version_and_path(tmp_path):
    path = write(tmp_path, "resources:\n  - {id: a, kind: serial, device: /dev/ttyUSB0}\n")
    bad = {
        "id": "b",
        "kind": "serial",
        "device": "/dev/ttyUSB1",
        "adapter": "schueco",
        "baudrate": "schnell",
    }
    issue = load(path, doc({"resources": [bad]})).issues[0]
    assert (issue.file, issue.path, issue.line) == ("version 7", ("resources", 0, "baudrate"), None)


def test_same_id_in_both_sources(tmp_path):
    path = write(tmp_path, "language: en\nintegrations:\n  - {id: a, plugin: x}\n")
    result = load(path, doc({"integrations": [{"id": "a", "plugin": "y"}]}))
    assert len(result.issues) == 1
    issue = result.issues[0]
    assert issue.code == "id_in_yaml_and_version"
    assert (issue.file, issue.path, issue.line) == ("version 7", ("integrations", 0, "id"), None)
    assert issue.params["line"] == 3


def test_section_owned_by_yaml(tmp_path):
    location = {"latitude": 50.0, "longitude": 8.0, "timezone": "Europe/Berlin"}
    for text in (
        "location:\n  latitude: 50.0\n  longitude: 8.0\n  timezone: Europe/Berlin\n",
        "location: {}\n",
    ):
        result = load(write(tmp_path, text), doc({"location": location}))
        assert [(i.code, i.file, i.path) for i in result.issues] == [
            ("section_owned_by_yaml", "version 7", ("location",))
        ]
        assert result.issues[0].params["section"] == "location"


def test_storage_is_joined_by_its_parts(tmp_path):
    # the pace of the history in the file must not lock the page of the backups
    path = write(tmp_path, "storage:\n  history: {bundle_seconds: 300}\n")
    result = load(path, doc({"storage": {"backup": {"keep": 3}}}))
    assert result.ok, result.issues
    storage = result.config["storage"]
    assert (storage["history"]["bundle_seconds"], storage["backup"]["keep"]) == (300, 3)


def test_a_part_of_storage_in_both_sources_is_an_issue(tmp_path):
    path = write(tmp_path, "storage:\n  backup: {keep: 5}\n")
    result = load(path, doc({"storage": {"backup": {"keep": 3}}}))
    assert [(i.code, i.file, i.path) for i in result.issues] == [
        ("section_owned_by_yaml", "version 7", ("storage", "backup"))
    ]
    assert result.issues[0].params["section"] == "storage.backup"


def test_an_empty_storage_section_still_belongs_to_the_file(tmp_path):
    result = load(write(tmp_path, "storage:\n"), doc({"storage": {"backup": {"keep": 3}}}))
    assert [i.path for i in result.issues] == [("storage",)]


def test_an_issue_in_a_joined_part_of_storage_names_the_version(tmp_path):
    path = write(tmp_path, "storage:\n  history: {bundle_seconds: 300}\n")
    issue = load(path, doc({"storage": {"backup": {"keep": 0}}})).issues[0]
    assert (issue.file, issue.path, issue.line) == (
        "version 7",
        ("storage", "backup", "keep"),
        None,
    )


def test_what_the_file_owns():
    assert owned_sections({"web": {}, "storage": {"history": {}}}) == {"web", "storage.history"}
    assert owned_sections({"storage": None}) == {"storage"}
    assert owned_sections(["no mapping"]) == frozenset()


def test_default_section_is_not_owned(tmp_path):
    path = write(tmp_path, "integrations: []\n")
    location = {"latitude": 50.0, "longitude": 8.0, "timezone": "Europe/Berlin"}
    result = load(path, doc({"location": location}))
    assert result.ok, result.issues
    assert result.config["location"]["latitude"] == 50.0


def test_issue_inside_version_names_version_and_path(tmp_path):
    path = write(tmp_path, "integrations:\n  - {id: a, plugin: x}\n")
    result = load(path, doc({"integrations": [{"id": "b", "plugin": "y", "enabled": "ja"}]}))
    assert len(result.issues) == 1
    issue = result.issues[0]
    assert (issue.file, issue.path, issue.line) == (
        "version 7",
        ("integrations", 0, "enabled"),
        None,
    )

    bad_yaml = write(tmp_path, "integrations:\n  - {id: a, plugin: x, enabled: ja}\n")
    issue = load(bad_yaml, doc({"integrations": [{"id": "b", "plugin": "y"}]})).issues[0]
    assert (issue.file, issue.path, issue.line) == (
        "confluxius.yaml",
        ("integrations", 0, "enabled"),
        2,
    )


def _http(password):
    return {
        "resources": [
            {
                "id": "plug",
                "kind": "http",
                "adapter": "http",
                "host": "192.0.2.1",
                "username": "admin",
                "password": password,
            }
        ]
    }


def test_secret_reference_in_version(tmp_path):
    path = write(tmp_path, "integrations: []\n")
    secrets = write(tmp_path, "plug: geheim\n", "secrets.yaml")
    result = load(path, doc(_http({"$secret": "plug"})), secrets)
    assert result.ok, result.issues
    password = result.config["resources"][0]["password"]
    assert isinstance(password, Secret)
    assert password.reveal() == "geheim"

    result = load(path, doc(_http({"$secret": "other"})), secrets)
    assert [(i.code, i.file) for i in result.issues] == [("unknown_secret", "version 7")]
    assert result.issues[0].path == ("resources", 0, "password")


def test_clear_text_at_a_secret_field(tmp_path):
    path = write(tmp_path, "integrations: []\n")
    result = load(path, doc(_http("geheim")))
    assert [(i.code, i.file, i.path) for i in result.issues] == [
        ("secret_in_clear", "version 7", ("resources", 0, "password"))
    ]
    assert result.issues[0].params["field"] == "password"


def test_version_must_be_a_mapping(tmp_path):
    path = write(tmp_path, "integrations: []\n")
    result = load(path, doc([]))
    assert [(i.code, i.file) for i in result.issues] == [("version_not_mapping", "version 7")]


def test_from_json_secrets_converts_only_the_exact_form():
    value = {"a": {"$secret": "x"}, "b": [{"$secret": "y"}], "c": {"$secret": "z", "more": 1}}
    converted = from_json_secrets(value)
    assert converted["a"] == SecretRef("x")
    assert converted["b"] == [SecretRef("y")]
    assert converted["c"] == {"$secret": "z", "more": 1}


def test_every_new_code_has_texts():
    for language in ("en", "de"):
        texts = json.loads((LOCALES / f"{language}.json").read_text(encoding="utf-8"))
        for code in NEW_CODES:
            assert f"config.error.{code}" in texts, (language, code)
            assert f"config.hint.{code}" in texts, (language, code)


def test_null_integrations_in_yaml_join_the_version(tmp_path):
    path = write(tmp_path, "integrations:\n")
    result = load(path, doc({"integrations": [{"id": "b", "plugin": "y"}]}))
    assert result.ok, result.issues
    assert [e["id"] for e in result.config["integrations"]] == ["b"]


def test_id_that_is_not_text_does_not_raise(tmp_path):
    path = write(tmp_path, "integrations:\n  - {id: a, plugin: x}\n")
    result = load(path, doc({"integrations": [{"id": ["a"], "plugin": "y"}]}))
    assert not result.ok


def test_clear_secret_is_reported_with_other_merge_issues(tmp_path):
    path = write(tmp_path, "location: {}\nintegrations: []\n")
    content = {
        "location": {"latitude": 50.0, "longitude": 8.0, "timezone": "Europe/Berlin"},
        "resources": [
            {
                "id": "plug",
                "kind": "http",
                "adapter": "http",
                "host": "192.0.2.1",
                "username": "admin",
                "password": "geheim",
            }
        ],
    }
    result = load(path, doc(content))
    assert {i.code for i in result.issues} == {"section_owned_by_yaml", "secret_in_clear"}


def test_the_language_of_the_version_wins_over_the_yaml_file(tmp_path):
    result = load(write(tmp_path, "language: en\n"), doc({"language": "de"}))
    assert result.ok, result.issues
    assert result.config["language"] == "de"


def test_another_section_in_both_is_still_an_issue(tmp_path):
    result = load(write(tmp_path, "name: a\n"), doc({"name": "b"}))
    assert [i.code for i in result.issues] == ["section_owned_by_yaml"]
