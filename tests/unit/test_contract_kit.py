import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml
from plugin_factory import make_plugin
from test_profiles import EXAMPLE

from confluxius.core.catalog import default_catalog
from confluxius.i18n import Translator
from confluxius.plugins import contract
from confluxius.plugins.contract import (
    Finding,
    check_plugin,
    errors,
    exit_calls,
    import_violations,
)
from confluxius.plugins.discovery import find_plugins, load_plugins

DEVICE_LOCALES = {
    "name": "Dev",
    "description": "Device",
    "entity.ac_power": "AC power",
    "entity.charge_limit": "Charge limit",
}


def make_device(tmp_path, profile=EXAMPLE, body=""):
    directory = make_plugin(tmp_path, "dev", "device", body=body, locales=DEVICE_LOCALES)
    (directory / "profiles").mkdir()
    (directory / "profiles" / "ex_1000.yaml").write_text(profile, encoding="utf-8")
    return directory


def add_to_class(directory, text):
    """Append `text` (class body, indented) to the Plugin class at the end of plugin.py."""
    source = (directory / "plugin.py").read_text(encoding="utf-8")
    (directory / "plugin.py").write_text(source + text, encoding="utf-8")


def summary(findings):
    return [(f.code, f.detail) for f in findings]


def test_clean_plugin_has_no_errors(tmp_path):
    assert errors(check_plugin(make_plugin(tmp_path, "alpha"))) == []


def test_errors_filters_by_severity():
    findings = [Finding("hint", "a", "x"), Finding("error", "b", "y")]
    assert errors(findings) == [findings[1]]


def test_forbidden_import(tmp_path):
    directory = make_plugin(tmp_path, "alpha", body="import confluxius.core.registry\n")
    assert summary(errors(check_plugin(directory))) == [
        ("forbidden_import", "plugin.py:1 imports confluxius.core.registry")
    ]


def test_bare_confluxius_import_and_undeclared_yaml_are_forbidden(tmp_path):
    directory = make_plugin(tmp_path, "alpha", body="import confluxius\nimport yaml\n")
    assert summary(errors(check_plugin(directory))) == [
        ("forbidden_import", "plugin.py:1 imports confluxius"),
        ("forbidden_import", "plugin.py:2 imports yaml"),
    ]


def test_declared_requirement_may_be_imported(tmp_path):
    directory = make_plugin(
        tmp_path, "alpha", body="import yaml\n", manifest_changes={"requires": ["PyYAML>=6"]}
    )
    assert errors(check_plugin(directory)) == []


def test_requirement_not_installed_falls_back_to_lowercase_name(tmp_path):
    directory = make_plugin(
        tmp_path,
        "alpha",
        body="try:\n    import not_installed_dist\nexcept ImportError:\n    pass\n",
        manifest_changes={"requires": ["Not-Installed-Dist"]},
    )
    assert [f.code for f in errors(check_plugin(directory))] == []


def test_missing_english_key_is_error_missing_german_is_hint(tmp_path):
    directory = make_plugin(tmp_path, "alpha", locales={"name": "Alpha"})
    findings = check_plugin(directory)
    assert [(f.severity, f.code) for f in findings] == [
        ("error", "missing_translation"),
        ("hint", "missing_language"),
    ]
    assert findings[0].detail == "locales/en.json lacks description"


def test_incomplete_language_is_hint(tmp_path):
    directory = make_plugin(tmp_path, "alpha")
    (directory / "locales" / "de.json").write_text('{"name": "Alpha"}', encoding="utf-8")
    assert [(f.severity, f.code, f.detail) for f in check_plugin(directory)] == [
        ("hint", "incomplete_language", "locales/de.json lacks description")
    ]


def test_fewer_platforms_is_hint(tmp_path):
    directory = make_plugin(
        tmp_path, "alpha", manifest_changes={"platforms": ["linux-x86_64", "linux-aarch64"]}
    )
    findings = check_plugin(directory)
    assert [(f.severity, f.code) for f in findings] == [
        ("hint", "missing_language"),
        ("hint", "platforms"),
    ]


def test_retired_platforms_are_a_hint(tmp_path):
    directory = make_plugin(
        tmp_path,
        "alpha",
        manifest_changes={
            "platforms": ["linux-armv7", "linux-aarch64", "linux-x86_64", "windows-x86"]
        },
    )
    findings = [(f.severity, f.code, f.detail) for f in check_plugin(directory)]
    assert (
        "hint",
        "platforms_retired",
        "manifest.yaml names windows-x86, which is no longer supported; remove it",
    ) in findings


def test_manifest_problem_is_reported_and_stops(tmp_path):
    directory = make_plugin(tmp_path, "alpha")
    (directory / "manifest.yaml").write_text("id: alpha\n", encoding="utf-8")
    found = check_plugin(directory)
    assert found
    assert {f.code for f in found} == {"manifest"}


def test_incompatible_api_is_manifest_error(tmp_path):
    directory = make_plugin(tmp_path, "alpha", manifest_changes={"api": ">=9"})
    assert [f.code for f in errors(check_plugin(directory))] == ["manifest"]


def test_wrong_kind_is_load_error(tmp_path):
    directory = make_plugin(tmp_path, "alpha", "service", class_kind="export")
    found = errors(check_plugin(directory))
    assert [f.code for f in found] == ["load"]
    assert found[0].detail.startswith("wrong_kind")


def test_entry_failure_is_load_error_without_exception_text(tmp_path):
    directory = make_plugin(tmp_path, "alpha", body="raise RuntimeError('secret-text')\n")
    found = errors(check_plugin(directory))
    assert [f.code for f in found] == ["load"]
    assert "secret-text" not in found[0].detail
    assert "RuntimeError" in found[0].detail


def test_check_leaves_no_modules_behind(tmp_path):
    directory = make_plugin(tmp_path, "alpha")
    check_plugin(directory)
    check_plugin(directory)
    assert not [k for k in sys.modules if k.startswith("confluxius_plugins.alpha")]


def test_check_reads_the_given_directory_although_the_id_is_already_loaded(tmp_path):
    (tmp_path / "old").mkdir()
    (tmp_path / "new").mkdir()
    loaded = find_plugins([make_plugin(tmp_path / "old", "alpha").parent])
    load_plugins(loaded, Translator(), default_catalog(), allow_unverified=True)
    assert "confluxius_plugins.alpha.plugin" in sys.modules
    broken = make_plugin(tmp_path / "new", "alpha", body="raise RuntimeError\n")
    assert [f.code for f in errors(check_plugin(broken))] == ["load"]


def test_settings_labels_are_checked_recursively(tmp_path):
    body = (
        "from confluxius.plugin_api import Field\n"
        "SCHEMA = Field(kind='object', fields={'a': Field(kind='list', label_key='f.a', "
        "item=Field(kind='object', fields={'b': Field(kind='string', help_key='f.b')}))})\n"
    )
    directory = make_plugin(tmp_path, "alpha", body=body)
    add_to_class(directory, "    settings_schema = SCHEMA\n")
    assert summary(errors(check_plugin(directory))) == [
        ("missing_translation", "locales/en.json lacks f.a"),
        ("missing_translation", "locales/en.json lacks f.b"),
    ]


def test_the_texts_of_the_entries_are_checked(tmp_path):
    body = (
        "from confluxius.plugin_api import Field\n"
        "SCHEMA = Field(kind='object', fields={'a': Field(kind='choice', choices=('x',), "
        "option_keys={'x': 'f.x'})})\n"
    )
    directory = make_plugin(tmp_path, "alpha", body=body)
    add_to_class(directory, "    settings_schema = SCHEMA\n")
    assert summary(errors(check_plugin(directory))) == [
        ("missing_translation", "locales/en.json lacks f.x")
    ]


def test_form_problem_is_error(tmp_path):
    body = (
        "from confluxius.plugin_api import Field\n"
        "from confluxius.plugin_api.forms import Form, FormStep\n"
        "SCHEMA = Field(kind='object', fields={'a': Field(kind='string')})\n"
        "FORM = Form(steps=(FormStep(key='s', title_key='t', fields=()),))\n"
    )
    directory = make_plugin(
        tmp_path, "alpha", body=body, locales={"name": "A", "description": "D", "t": "T"}
    )
    add_to_class(directory, "    settings_schema = SCHEMA\n    form = FORM\n")
    assert summary(errors(check_plugin(directory))) == [("form", "field 'a' appears in no step")]


def test_form_step_title_is_checked(tmp_path):
    body = (
        "from confluxius.plugin_api.forms import Form, FormStep\n"
        "FORM = Form(steps=(FormStep(key='s', title_key='t', fields=()),))\n"
    )
    directory = make_plugin(tmp_path, "alpha", body=body)
    add_to_class(directory, "    form = FORM\n")
    assert summary(errors(check_plugin(directory))) == [
        ("missing_translation", "locales/en.json lacks t")
    ]


def test_device_profile_complete_has_no_errors(tmp_path):
    assert errors(check_plugin(make_device(tmp_path))) == []


def test_missing_entity_translation_from_profile(tmp_path):
    directory = make_device(tmp_path)
    (directory / "locales" / "en.json").write_text(
        '{"name": "Dev", "description": "D", "entity.ac_power": "x"}', encoding="utf-8"
    )
    assert summary(errors(check_plugin(directory))) == [
        ("missing_translation", "locales/en.json lacks entity.charge_limit")
    ]


def test_device_must_not_run_own_task(tmp_path):
    directory = make_device(tmp_path, body="import asyncio\n")
    add_to_class(directory, "\n    async def run(self):\n        await asyncio.sleep(1)\n")
    assert summary(errors(check_plugin(directory))) == [
        ("device_runs_own_task", "a device integration must not override run")
    ]


def test_device_that_learns_devices_may_run_own_task(tmp_path):
    directory = make_device(tmp_path, body="import asyncio\n")
    add_to_class(
        directory,
        "\n    learns_devices = True\n\n    async def run(self):\n        await asyncio.sleep(1)\n",
    )
    assert "device_runs_own_task" not in [f.code for f in check_plugin(directory)]


def test_invalid_profile_is_error(tmp_path):
    profile = EXAMPLE.replace("verification: field_tested", "verification: nope")
    found = errors(check_plugin(make_device(tmp_path, profile=profile)))
    assert [f.code for f in found] == ["profile"]
    assert found[0].detail.startswith("ex_1000.yaml:4: verification ")


def test_unverified_profile_is_still_checked(tmp_path):
    profile = EXAMPLE.replace("field_tested ", "unverified   ")
    assert errors(check_plugin(make_device(tmp_path, profile=profile))) == []


def test_variant_without_entity_must_declare_it_unsupported(tmp_path):
    profile = EXAMPLE.replace("    unsupported: [charge_limit]\n", "")
    directory = make_device(tmp_path, profile=profile)
    assert summary(errors(check_plugin(directory))) == [
        ("variant_missing_entity", "ex_1000.yaml: variant http lacks charge_limit")
    ]


def test_read_together_that_cannot_be_planned_is_a_finding(tmp_path):
    profile = EXAMPLE.replace(
        "    no_read_together: [[charge_limit, ac_power]]\n",
        "    read_together: [[charge_limit, ac_power]]\n",
    )
    directory = make_device(tmp_path, profile=profile)
    assert summary(errors(check_plugin(directory))) == [
        ("read_together_too_far", "ex_1000.yaml: variant modbus")
    ]


def test_read_together_of_a_variant_whose_reader_ignores_it_is_fine(tmp_path):
    profile = EXAMPLE.replace(
        "    unsupported: [charge_limit]\n",
        "    unsupported: [charge_limit]\n    read_together: [[ac_power, power_scale]]\n",
    )
    assert (
        errors(check_plugin(make_device(tmp_path, profile=profile))) == []
    )  # http: the path reader ignores it


def test_syntax_error_is_a_finding_not_a_crash(tmp_path):
    directory = make_plugin(tmp_path, "alpha")
    (directory / "helper.py").write_bytes(b"def broken(:\n")
    (directory / "binary.py").write_bytes(b"\xff\xfe\x00")
    found = errors(check_plugin(directory))
    assert summary(found)[:2] == [
        ("forbidden_import", "binary.py cannot be parsed"),
        ("forbidden_import", "helper.py cannot be parsed"),
    ]


def test_syntax_error_in_entry_also_fails_load(tmp_path):
    directory = make_plugin(tmp_path, "alpha")
    (directory / "plugin.py").write_text("class Plugin(:\n", encoding="utf-8")
    assert [f.code for f in errors(check_plugin(directory))] == ["forbidden_import", "load"]


def test_malformed_other_language_file_is_hint(tmp_path):
    directory = make_plugin(tmp_path, "alpha")
    (directory / "locales" / "de.json").write_text("{not json", encoding="utf-8")
    (directory / "locales" / "fr.json").write_bytes(b"\xff\xfe")
    assert [(f.severity, f.code, f.detail) for f in check_plugin(directory)] == [
        ("hint", "incomplete_language", "locales/de.json is unreadable"),
        ("hint", "incomplete_language", "locales/fr.json is unreadable"),
    ]


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("from requests import get\n", "m.py:1 imports requests"),
        ("import json, requests.adapters\n", "m.py:1 imports requests.adapters"),
        ("from . import sibling\n", None),
        ("from confluxius.core import bus\n", "m.py:1 imports confluxius.core"),
    ],
)
def test_import_forms(tmp_path, source, found):
    (tmp_path / "m.py").write_text(source, encoding="utf-8")
    assert import_violations(tmp_path, ("confluxius.plugin_api",)) == ([found] if found else [])


def test_deep_nesting_is_reported_not_raised(tmp_path, monkeypatch):
    (tmp_path / "deep.py").write_text("x = 1\n", encoding="utf-8")

    def too_deep(*args, **kwargs):
        raise RecursionError

    monkeypatch.setattr(contract.ast, "parse", too_deep)
    assert import_violations(tmp_path, ("confluxius.plugin_api",)) == ["deep.py cannot be parsed"]
    assert exit_calls(tmp_path) == []


def test_exit_calls_are_reported(tmp_path):
    (tmp_path / "p.py").write_text(
        "import os, sys\nsys.exit(1)\nos._exit(2)\nexit()\nquit()\nraise SystemExit\n"
        "raise SystemExit(3)\nsys.path.append('x')\n",
        encoding="utf-8",
    )
    (tmp_path / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    assert exit_calls(tmp_path) == [
        "p.py:2 calls sys.exit",
        "p.py:3 calls os._exit",
        "p.py:4 calls exit",
        "p.py:5 calls quit",
        "p.py:6 calls SystemExit",
        "p.py:7 calls SystemExit",
    ]


def test_exit_call_is_a_kit_error(tmp_path):
    body = """import sys


def stop_now():
    sys.exit(1)
"""
    directory = make_plugin(tmp_path, "alpha", body=body)
    assert summary(errors(check_plugin(directory))) == [
        ("forbidden_exit", "plugin.py:5 calls sys.exit")
    ]


def test_en_json_list_is_unreadable(tmp_path):
    directory = make_plugin(tmp_path, "alpha")
    (directory / "locales" / "en.json").write_text(json.dumps(["name"]), encoding="utf-8")
    assert summary(errors(check_plugin(directory))) == [
        ("missing_translation", "locales/en.json is missing or unreadable")
    ]


def forbidden_imports(directory):
    return summary(f for f in errors(check_plugin(directory)) if f.code == "forbidden_import")


def test_a_plugin_may_import_its_own_integrations_subpackage(tmp_path):
    directory = make_plugin(tmp_path, "alpha", body="import confluxius.integrations.alpha.client\n")
    assert forbidden_imports(directory) == []


def test_other_integrations_subpackages_stay_forbidden(tmp_path):
    body = (
        "import confluxius.integrations.beta.client\n"
        "import confluxius.integrations.alphabet\n"
        "import confluxius.integrations\n"
    )
    directory = make_plugin(tmp_path, "alpha", body=body)
    assert forbidden_imports(directory) == [
        ("forbidden_import", "plugin.py:1 imports confluxius.integrations.beta.client"),
        ("forbidden_import", "plugin.py:2 imports confluxius.integrations.alphabet"),
        ("forbidden_import", "plugin.py:3 imports confluxius.integrations"),
    ]


EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "plugins"


def copy_example(tmp_path, name):
    target = tmp_path / name
    shutil.copytree(EXAMPLES / name, target, ignore=shutil.ignore_patterns("__pycache__"))
    return target


def edit_profile(plugin, file, change):
    path = plugin / "profiles" / file
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_example_device_test_cases_pass():
    plugin = EXAMPLES / "example_device"
    profile = yaml.safe_load((plugin / "profiles" / "ex_1000.yaml").read_text(encoding="utf-8"))
    assert len(profile["test_cases"]) >= 2
    findings = check_plugin(plugin)
    assert [f.code for f in findings if f.code in ("test_case_failed", "not_reversible")] == []


def add_case(data, point, raw, expected, variant="modbus"):
    data["test_cases"].append(
        {"variant": variant, "point": point, "raw": raw, "expected": expected}
    )


def case_details(plugin):
    return [f.detail for f in check_plugin(plugin) if f.code == "test_case_failed"]


def test_scaled_write_point_round_trips(tmp_path):
    plugin = copy_example(tmp_path, "example_device")

    def scaled(data):
        data["points"]["charge_limit"]["stages"]["scale"] = {"factor": 10}
        data["test_cases"][1]["expected"] = "500"
        add_case(data, "charge_limit", {"charge_limit": [15]}, "150")

    edit_profile(plugin, "ex_1000.yaml", scaled)
    findings = check_plugin(plugin)
    assert not [f for f in findings if f.code in ("test_case_failed", "not_reversible")]


def test_missing_helper_raw_is_no_outcome(tmp_path):
    plugin = copy_example(tmp_path, "example_device")
    edit_profile(
        plugin,
        "ex_1000.yaml",
        lambda data: data["test_cases"][0].update(raw={"ac_power": [500]}, expected="5000"),
    )
    assert case_details(plugin) == [
        "ex_1000.yaml: test case 0 (ac_power) expected 5000 got no_outcome"
    ]


def test_invalid_marker_is_unavailable(tmp_path):
    plugin = copy_example(tmp_path, "example_device")
    edit_profile(
        plugin,
        "ex_1000.yaml",
        lambda data: data["test_cases"][0].update(raw={"ac_power": [32768], "power_scale": [1]}),
    )
    assert case_details(plugin) == [
        "ex_1000.yaml: test case 0 (ac_power) expected 5000 got unavailable:no_value"
    ]


def postprocess_plugin(tmp_path, class_text):
    plugin = copy_example(tmp_path, "example_device")
    source = (plugin / "plugin.py").read_text(encoding="utf-8")
    (plugin / "plugin.py").write_text(source + class_text, encoding="utf-8")

    def derived(data):
        data["points"]["derived"] = {
            "helper": True,
            "stages": {"decode": {"type": "u16"}, "postprocess": True},
        }
        data["variants"]["modbus"]["points"]["derived"] = {"address": 40200}
        data["variants"]["http"]["points"]["derived"] = {"path": "data.derived"}
        add_case(data, "derived", {"derived": [1]}, "1")

    edit_profile(plugin, "ex_1000.yaml", derived)
    return plugin


@pytest.mark.parametrize(
    "class_text",
    [
        "\n    def postprocess(self, point, values):\n        raise RuntimeError('secret-text')\n",
        "\n    def __init__(self):\n        raise RuntimeError('secret-text')\n",
    ],
)
def test_failing_plugin_gives_postprocess_failed_without_text(tmp_path, class_text):
    findings = check_plugin(postprocess_plugin(tmp_path, class_text))
    failed = [f for f in findings if f.code == "test_case_failed"]
    assert [f.detail for f in failed] == [
        "ex_1000.yaml: test case 2 (derived) expected 1 got implausible:postprocess_failed"
    ]
    assert not any("secret-text" in f.detail for f in findings)


def test_text_actual_is_truncated(tmp_path):
    plugin = copy_example(tmp_path, "example_device")

    def text(data):
        data["points"]["ac_power"]["stages"] = {
            "decode": {"type": "u16"},
            "map": {"values": {"1": "x" * 100}},
        }
        add_case(data, "ac_power", {"ac_power": [1]}, "y")

    edit_profile(plugin, "ex_1000.yaml", text)
    assert case_details(plugin)[-1] == (
        "ex_1000.yaml: test case 2 (ac_power) expected y got " + "x" * 64
    )


def test_failing_test_case_is_reported(tmp_path):
    plugin = copy_example(tmp_path, "example_device")
    edit_profile(plugin, "ex_1000.yaml", lambda data: data["test_cases"][0].update(expected="4999"))
    findings = check_plugin(plugin)
    failed = [f for f in findings if f.code == "test_case_failed"]
    assert len(failed) == 1
    assert "expected 4999 got 5000" in failed[0].detail


def test_write_point_must_not_round(tmp_path):
    # a rounding stage has no exact inverse, so the profile of a write point may not use it
    plugin = copy_example(tmp_path, "example_device")

    def lossy(data):
        stages = data["points"]["charge_limit"]["stages"]
        stages["scale"] = {"divisor": 10}
        stages["normalize"] = {"digits": 0}

    edit_profile(plugin, "ex_1000.yaml", lossy)
    findings = check_plugin(plugin)
    assert any(f.code == "profile" and "write_not_reversible" in f.detail for f in findings)


def test_missing_hint_translation(tmp_path):
    plugin = copy_example(tmp_path, "example_device")
    edit_profile(
        plugin,
        "ex_1000.yaml",
        lambda data: data["variants"]["modbus"].update(
            setup={"hints": ["profile.hint.enable_modbus"]}
        ),
    )
    findings = check_plugin(plugin)
    assert any(
        f.code == "missing_translation" and "lacks profile.hint.enable_modbus" in f.detail
        for f in findings
    )


def test_display_defaults_naming_a_known_point_pass(tmp_path):
    directory = make_device(tmp_path)
    add_to_class(
        directory,
        "    def display_defaults(self, entities):\n        return ('ac_power', 'sum:power')\n",
    )
    assert errors(check_plugin(directory)) == []


def test_display_defaults_with_an_unknown_point_is_error(tmp_path):
    directory = make_device(tmp_path)
    add_to_class(
        directory,
        "    def display_defaults(self, entities):\n        return ('ac_power', 'gone')\n",
    )
    assert summary(errors(check_plugin(directory))) == [
        ("display_defaults", "ex_1000.yaml: unknown_point")
    ]


def test_display_defaults_with_more_than_five_entries_is_error(tmp_path):
    directory = make_device(tmp_path)
    add_to_class(
        directory,
        "    def display_defaults(self, entities):\n"
        "        return ('ac_power', 'charge_limit', 'sum:power', 'a', 'b', 'c')\n",
    )
    found = summary(errors(check_plugin(directory)))
    assert ("display_defaults", "ex_1000.yaml: more than 5 entries") in found


def test_a_tests_folder_inside_the_plugin_is_not_checked(tmp_path):
    # the tests of a plugin may sit next to it and use pytest and the platform freely
    directory = make_plugin(tmp_path, "alpha")
    (directory / "tests").mkdir()
    (directory / "tests" / "test_alpha.py").write_text(
        "import pytest\nimport confluxius.core.registry\nimport sys\n\nsys.exit(1)\n",
        encoding="utf-8",
    )

    assert errors(check_plugin(directory)) == []
    assert import_violations(directory, ("confluxius.plugin_api",)) == []
    assert exit_calls(directory) == []


def test_a_folder_that_only_ends_in_tests_is_still_checked(tmp_path):
    directory = make_plugin(tmp_path, "alpha")
    (directory / "mytests").mkdir()
    (directory / "mytests" / "extra.py").write_text(
        "import confluxius.core.registry\n", encoding="utf-8"
    )

    assert import_violations(directory, ("confluxius.plugin_api",)) != []


WIZARD = (
    "\n    wizard = Setup(Attachment(kinds=('serial',), adapter='modbus_rtu'),"
    " ('profile', 'connection', 'address', 'test', 'name'))\n"
)


def make_wizard_device(tmp_path, profiles):
    directory = make_device(tmp_path, body="from confluxius.plugin_api import Attachment, Setup\n")
    for key in profiles[1:]:
        text = EXAMPLE.replace("model: EX-1000", f"model: {key}")
        (directory / "profiles" / f"{key}.yaml").write_text(text, encoding="utf-8")
    add_to_class(directory, WIZARD)
    return directory


def test_the_profile_step_needs_two_profiles_in_the_directory(tmp_path):
    found = check_plugin(make_wizard_device(tmp_path, ["ex_1000"]))
    assert ("setup", "step 'profile' needs a plugin with at least two profiles") in summary(found)


def test_the_profile_step_is_accepted_with_two_profiles(tmp_path):
    found = check_plugin(make_wizard_device(tmp_path, ["ex_1000", "ex_2000"]))
    assert [f for f in found if f.code == "setup"] == []


def field_variant(transport, command):
    return EXAMPLE.replace(
        "    transport: http\n    addressing: path\n    options: {request: /status}\n"
        "    points:\n      ac_power: {path: data.ac.power}\n      power_scale: {path: data.ac.scale}\n",
        f"    transport: {transport}\n    addressing: field\n    points:\n"
        f"      ac_power: {{command: {command}, field: 0}}\n"
        f"      power_scale: {{command: {command}, field: 1}}\n",
    )


def test_field_profile_is_planned_by_the_reader_of_its_own_adapter(tmp_path):
    # the Schueco reader would accept the single character "P", the pi30 reader must not
    bad = make_device(tmp_path / "a", profile=field_variant("pi30", "P"))
    assert summary(errors(check_plugin(bad))) == [
        ("read_plan_failed", "ex_1000.yaml: variant http")
    ]
    good = make_device(tmp_path / "b", profile=field_variant("pi30", "QPIGS"))
    assert errors(check_plugin(good)) == []
    schueco = make_device(tmp_path / "c", profile=field_variant("schueco", "P"))
    assert errors(check_plugin(schueco)) == []


def test_field_profile_of_an_unknown_adapter_is_not_planned_by_a_guessed_reader(tmp_path):
    # two bundled readers (schueco, pi30) have the addressing "field": none may be picked for a
    # third-party adapter, whose commands "P" would fail the pi30 rule
    other = make_device(tmp_path, profile=field_variant("thirdparty", "P"))
    assert [f for f in check_plugin(other) if f.code == "read_plan_failed"] == []
