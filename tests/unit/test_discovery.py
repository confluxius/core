import logging
import sys

import pytest
from plugin_factory import make_plugin
from test_compat import env
from test_profiles import EXAMPLE

from confluxius.core.catalog import default_catalog
from confluxius.i18n import Translator
from confluxius.plugin_api import DeviceIntegration, ServiceIntegration
from confluxius.plugins.discovery import BUILTIN_ROOT, check_plugins, find_plugins, load_plugins
from confluxius.plugins.problems import PluginProblem


@pytest.fixture(autouse=True)
def forget_plugin_modules():
    yield
    for key in [k for k in sys.modules if k.startswith("confluxius_plugins")]:
        del sys.modules[key]


def load(root, *, translator=None, allow_unverified=False, **env_changes):
    translator = translator or Translator()
    candidates = find_plugins([root])
    check_plugins(candidates, env(**env_changes))
    load_plugins(candidates, translator, default_catalog(), allow_unverified=allow_unverified)
    return candidates


def test_finds_checks_and_loads_a_plugin(tmp_path):
    translator = Translator()
    make_plugin(tmp_path, "alpha")
    candidates = load(tmp_path, translator=translator)
    assert [c.manifest.id for c in candidates if c.accepted] == ["alpha"]
    assert issubclass(candidates[0].plugin_class, ServiceIntegration)
    assert translator.translate("plugin.alpha.name", "en") == "Alpha"


def test_candidates_are_sorted_by_id_and_ignore_other_directories(tmp_path):
    make_plugin(tmp_path, "zeta")
    make_plugin(tmp_path, "alpha")
    (tmp_path / "not_a_plugin").mkdir()
    assert [c.manifest.id for c in find_plugins([tmp_path])] == ["alpha", "zeta"]
    assert find_plugins([tmp_path / "missing"]) == []


def test_unreadable_manifest_is_reported(tmp_path):
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "manifest.yaml").write_text("[unclosed\n", encoding="utf-8")
    candidates = find_plugins([tmp_path])
    assert candidates[0].manifest is None
    assert [p.code for p in candidates[0].problems] == ["manifest_unreadable"]
    assert not candidates[0].accepted


def test_duplicate_id_in_second_root_is_rejected(tmp_path):
    make_plugin(tmp_path / "a", "alpha")
    make_plugin(tmp_path / "b", "alpha")
    candidates = find_plugins([tmp_path / "a", tmp_path / "b"])
    assert [p.code for c in candidates for p in c.problems] == ["duplicate_plugin"]
    assert candidates[1].directory.parent.name == "b"


def test_adapter_provided_by_protocol_plugin(tmp_path):
    make_plugin(
        tmp_path, "loop", kind="protocol", manifest_changes={"provides_adapters": ["loopback"]}
    )
    make_plugin(tmp_path, "dev", kind="device", manifest_changes={"adapters": ["loopback"]})
    candidates = find_plugins([tmp_path])
    check_plugins(candidates, env(adapters=frozenset()))
    assert all(not c.problems for c in candidates)


def test_adapter_of_rejected_protocol_plugin_is_not_offered(tmp_path):
    make_plugin(
        tmp_path,
        "loop",
        kind="protocol",
        manifest_changes={"provides_adapters": ["loopback"], "api": ">=9"},
    )
    make_plugin(tmp_path, "dev", kind="device", manifest_changes={"adapters": ["loopback"]})
    candidates = find_plugins([tmp_path])
    check_plugins(candidates, env(adapters=frozenset()))
    assert [(c.manifest.id, [p.code for p in c.problems]) for c in candidates] == [
        ("dev", ["adapter_missing"]),
        ("loop", ["api_incompatible"]),
    ]


def test_cpu_warning_does_not_reject(tmp_path):
    make_plugin(tmp_path, "heavy", manifest_changes={"cpu_intensive": True})
    candidates = load(tmp_path, platform="linux-armv7")
    assert candidates[0].accepted
    assert [p.code for p in candidates[0].warnings] == ["cpu_intensive"]
    assert candidates[0].problems == []


def test_import_error_is_entry_failed_without_message(tmp_path, caplog):
    make_plugin(tmp_path, "broken", body="raise RuntimeError('token=hunter2')\n")
    with caplog.at_level(logging.DEBUG):
        candidates = load(tmp_path)
    assert [(p.code, p.params) for p in candidates[0].problems] == [
        ("entry_failed", {"error": "RuntimeError"})
    ]
    assert "RuntimeError" in caplog.text
    assert "hunter2" not in caplog.text
    assert "confluxius_plugins.broken" not in sys.modules
    assert not candidates[0].accepted


def test_missing_class_is_entry_failed(tmp_path):
    make_plugin(tmp_path, "nocls", manifest_changes={"entry": "plugin:Missing"})
    candidates = load(tmp_path)
    assert [(p.code, p.params) for p in candidates[0].problems] == [
        ("entry_failed", {"error": "AttributeError"})
    ]


def test_class_of_wrong_kind_is_rejected(tmp_path):
    make_plugin(tmp_path, "odd", kind="export", class_kind="service")
    candidates = load(tmp_path)
    assert [(p.code, p.params) for p in candidates[0].problems] == [
        ("wrong_kind", {"declared": "export", "found": "service"})
    ]
    assert candidates[0].plugin_class is None
    assert "confluxius_plugins.odd" not in sys.modules


def test_class_without_plugin_base_is_found_none(tmp_path):
    make_plugin(tmp_path, "plain")
    (tmp_path / "plain" / "plugin.py").write_text("class Plugin:\n    pass\n", encoding="utf-8")
    candidates = load(tmp_path)
    assert [(p.code, p.params) for p in candidates[0].problems] == [
        ("wrong_kind", {"declared": "service", "found": "none"})
    ]


def test_rejected_manifest_is_never_imported(tmp_path):
    make_plugin(
        tmp_path, "future", body="raise SystemExit('imported')\n", manifest_changes={"api": ">=9"}
    )
    candidates = load(tmp_path)
    assert [p.code for p in candidates[0].problems] == ["api_incompatible"]
    assert "confluxius_plugins.future" not in sys.modules


def test_plugin_can_import_its_own_modules(tmp_path):
    make_plugin(tmp_path, "multi", body="from confluxius_plugins.multi import helper\n")
    (tmp_path / "multi" / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    assert load(tmp_path)[0].accepted


def test_device_plugin_loads_profiles(tmp_path):
    make_plugin(tmp_path, "dev", kind="device")
    profiles = tmp_path / "dev" / "profiles"
    profiles.mkdir()
    (profiles / "ex_1000.yaml").write_text(EXAMPLE, encoding="utf-8")
    candidates = load(tmp_path)
    assert candidates[0].accepted
    assert issubclass(candidates[0].plugin_class, DeviceIntegration)
    assert [p.key for p in candidates[0].profiles] == ["ex_1000"]


def test_invalid_profile_is_a_warning_and_is_logged_without_values(tmp_path, caplog):
    make_plugin(tmp_path, "dev", kind="device")
    profiles = tmp_path / "dev" / "profiles"
    profiles.mkdir()
    (profiles / "good.yaml").write_text(EXAMPLE, encoding="utf-8")
    (profiles / "bad.yaml").write_text("points: [unclosed hunter2\n", encoding="utf-8")
    with caplog.at_level(logging.DEBUG):
        candidates = load(tmp_path)
    candidate = candidates[0]
    assert candidate.accepted
    assert [p.key for p in candidate.profiles] == ["good"]
    assert candidate.warnings == [PluginProblem("dev", "profile_invalid", {"file": "bad.yaml"})]
    assert "bad.yaml" in caplog.text
    assert "hunter2" not in caplog.text


def test_non_device_plugin_ignores_profiles(tmp_path):
    make_plugin(tmp_path, "svc")
    (tmp_path / "svc" / "profiles").mkdir()
    (tmp_path / "svc" / "profiles" / "x.yaml").write_text(EXAMPLE, encoding="utf-8")
    assert load(tmp_path)[0].profiles == []


def test_builtin_root_points_at_integrations():
    assert BUILTIN_ROOT.name == "integrations"
    assert BUILTIN_ROOT.parent.name == "confluxius"


def test_sys_exit_at_import_is_entry_failed(tmp_path):
    make_plugin(tmp_path, "quitter", body="import sys\nsys.exit(3)\n")
    candidates = load(tmp_path)
    assert [(p.code, p.params) for p in candidates[0].problems] == [
        ("entry_failed", {"error": "SystemExit"})
    ]
    assert "confluxius_plugins.quitter" not in sys.modules


def test_class_whose_kind_check_raises_does_not_abort_loading(tmp_path):
    body = (
        "class Meta(type):\n"
        "    def __subclasscheck__(cls, other):\n"
        "        raise RuntimeError('boom')\n\n\n"
        "class Evil(metaclass=Meta):\n    pass\n\n\n"
    )
    make_plugin(tmp_path, "evil", body=body)
    (tmp_path / "evil" / "plugin.py").write_text(
        (tmp_path / "evil" / "plugin.py").read_text(encoding="utf-8") + "\n\nPlugin = Evil\n",
        encoding="utf-8",
    )
    make_plugin(tmp_path, "fine")
    found = {c.manifest.id: c for c in load(tmp_path)}
    assert found["fine"].accepted
    assert not found["evil"].accepted


def test_failing_text_loading_rejects_only_that_plugin(tmp_path):
    make_plugin(tmp_path, "good")
    make_plugin(tmp_path, "bad")

    class Exploding(Translator):
        def load_namespace(self, namespace, directory):
            if namespace == "plugin.bad":
                raise RuntimeError("secret=hunter2")
            super().load_namespace(namespace, directory)

    found = {c.manifest.id: c for c in load(tmp_path, translator=Exploding())}
    assert found["good"].accepted
    assert [(p.code, p.params) for p in found["bad"].problems] == [
        ("entry_failed", {"error": "RuntimeError"})
    ]


def test_deeply_nested_profile_is_a_profile_warning(tmp_path):
    make_plugin(tmp_path, "dev", kind="device")
    profiles = tmp_path / "dev" / "profiles"
    profiles.mkdir()
    (profiles / "deep.yaml").write_text(
        "points: " + "[" * 5000 + "]" * 5000 + "\n", encoding="utf-8"
    )
    candidate = load(tmp_path)[0]
    assert candidate.accepted
    assert candidate.warnings == [PluginProblem("dev", "profile_invalid", {"file": "deep.yaml"})]
