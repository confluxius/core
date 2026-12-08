from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.plugin_api.contracts import PluginKind
from confluxius.plugin_api.manifest import PLATFORMS, Manifest
from confluxius.plugins.compat import Environment, check_manifest
from confluxius.plugins.problems import PROBLEM_CODES


def manifest(**changes):
    base = {
        "id": "example",
        "version": "1.0.0",
        "kind": PluginKind.SERVICE,
        "entry": "plugin:X",
        "api": ">=0.30,<0.31",
        "platforms": PLATFORMS,
    }
    return Manifest(**{**base, **changes})


def env(**changes):
    base = {
        "platform": "linux-aarch64",
        "python": "3.13.1",
        "api": "0.30.0",
        "adapters": frozenset({"modbus"}),
        "installed": {"pyyaml": "6.0.3"}.get,
    }
    return Environment(**{**base, **changes})


def make_translator():
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    return translator


def rendered(problems):
    translator = make_translator()
    return [p.render(translator, "en") for p in problems]


def test_accepts_matching_manifest():
    assert check_manifest(manifest(), env()) == []


def test_rejects_api_range():
    assert rendered(check_manifest(manifest(api=">=1.0,<2"), env())) == [
        (
            "example: Requires plugin API >=1.0,<2, this platform offers 0.30.0. "
            "Install a plugin version made for this platform version."
        )
    ]


def test_rejects_python():
    problems = check_manifest(manifest(python=">=3.14"), env())
    assert [(p.code, p.params) for p in problems] == [
        ("python_incompatible", {"required": ">=3.14", "available": "3.13.1"})
    ]


def test_rejects_platform():
    problems = check_manifest(manifest(platforms=("windows-x86_64",)), env())
    assert rendered(problems) == [
        (
            "example: Does not support this system (linux-aarch64); supported: windows-x86_64. "
            "Use a plugin that declares this system."
        )
    ]


def test_rejects_missing_adapter():
    problems = check_manifest(manifest(adapters=("mqtt",)), env())
    assert [(p.code, p.params) for p in problems] == [("adapter_missing", {"adapter": "mqtt"})]


def test_rejects_missing_and_conflicting_dependency():
    problems = check_manifest(manifest(requires=("httpx>=0.27", "PyYAML>=7")), env())
    assert [(p.code, p.params) for p in problems] == [
        ("dependency_missing", {"requirement": "httpx>=0.27"}),
        ("dependency_conflict", {"requirement": "PyYAML>=7", "installed": "6.0.3"}),
    ]


def test_accepts_satisfied_dependency_under_canonical_name():
    assert check_manifest(manifest(requires=("PyYAML>=6",)), env()) == []


def test_skips_requirement_whose_marker_does_not_apply():
    assert check_manifest(manifest(requires=('oldpkg>=1; python_version < "3"',)), env()) == []


def test_invalid_installed_version_is_a_conflict():
    e = env(installed=lambda name: "not a version")
    problems = check_manifest(manifest(requires=("dep>=1",)), e)
    assert [(p.code, p.params["installed"]) for p in problems] == [
        ("dependency_conflict", "not a version")
    ]


def test_markers_use_the_checked_environment():
    e = env(platform="windows-x86_64", python="3.12.1", installed=lambda name: None)
    m = manifest(
        requires=('winonly; sys_platform == "win32"', 'pionly; platform_machine == "armv7l"')
    )
    assert [p.params["requirement"] for p in check_manifest(m, e)] == [
        'winonly; sys_platform == "win32"'
    ]


def test_marker_environment_values():
    e = env(platform="linux-armv7", python="3.11.9")
    assert e.marker_environment() == {
        "python_version": "3.11",
        "python_full_version": "3.11.9",
        "sys_platform": "linux",
        "platform_system": "Linux",
        "platform_machine": "armv7l",
        "os_name": "posix",
    }
    assert env(platform="windows-x86_64").marker_environment()["os_name"] == "nt"


def test_reports_all_problems_not_only_the_first():
    problems = check_manifest(manifest(api=">=1", python=">=3.14", adapters=("mqtt",)), env())
    assert [p.code for p in problems] == [
        "api_incompatible",
        "python_incompatible",
        "adapter_missing",
    ]


def test_cpu_intensive_is_a_warning_on_armv7_only():
    assert [
        p.code for p in check_manifest(manifest(cpu_intensive=True), env(platform="linux-armv7"))
    ] == ["cpu_intensive"]
    assert check_manifest(manifest(cpu_intensive=True), env()) == []


def test_current_environment_accepts_this_interpreter():
    current = Environment.current(adapters=frozenset({"modbus"}))
    assert current.platform in PLATFORMS
    assert current.installed("pyyaml") is not None
    assert current.installed("no-such-distribution-xyz") is None


def test_every_problem_code_has_english_and_german_text():
    translator = make_translator()
    for code in PROBLEM_CODES:
        for language in ("en", "de"):
            for kind in ("error", "hint"):
                key = f"core.plugin.{kind}.{code}"
                assert translator.translate(key, language) != key
