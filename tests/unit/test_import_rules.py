"""Dependency rules of the layered architecture, enforced on every test run."""

import ast
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "confluxius"

# package directory -> first-party prefixes it may import (besides the standard library)
RULES = {
    "core": ("confluxius.core", "confluxius.plugin_api"),
    "plugin_api": ("confluxius.plugin_api",),
    "storage": (
        "confluxius.storage",
        "confluxius.core",
        "confluxius.plugin_api",
        "cryptography",
        "packaging",  # the version a backup was made with
    ),
    "plugins": (
        "confluxius.plugins",
        "confluxius.core",
        "confluxius.plugin_api",
        "confluxius.config",
        "confluxius.i18n",
        "yaml",
        "packaging",
    ),
    "transports": (
        "confluxius.transports",
        "confluxius.core",
        "confluxius.plugin_api",
        "serial",
        "bleak",
    ),
    "simulator": (
        "confluxius.simulator",
        "confluxius.core",
        "confluxius.transports",
        "confluxius.plugin_api",
        "confluxius.integrations.modbus",
        "confluxius.integrations.http",
        "h11",
        "yaml",  # the --values file of the Modbus simulator
    ),
    "integrations": ("confluxius.plugin_api", "confluxius.integrations"),
    "submission": (
        "confluxius.submission",
        "confluxius.core",
        "confluxius.plugin_api",
        "confluxius.plugins",
        "confluxius.transports",
        "confluxius.platform",
        "confluxius.listen",
        "confluxius.integrations.modbus",
        "confluxius.integrations.meter",
        "confluxius.integrations.pi30",
        "confluxius.integrations.http",
    ),
    "web": (
        "confluxius.web",
        "confluxius.core",
        "confluxius.plugin_api",
        "confluxius.i18n",
        "starlette",
        "uvicorn",
        "cryptography",  # web/tls.py: the certificate of the server
        "psutil",  # web/tls.py: the addresses of the device
    ),
}
# subdirectory (relative to the package root) -> extra third-party prefixes it may import
EXTRA_RULES = {"integrations/http": ("h11",)}
# standard library modules that are forbidden nevertheless
FORBIDDEN = {
    "core": {"sqlite3"},
    "plugin_api": {"sqlite3"},
    "integrations": {"sqlite3"},
    "transports": {"sqlite3"},
    "simulator": {"sqlite3"},
    "web": {"sqlite3"},
}


def violations(
    package_dir: Path,
    allowed_prefixes: tuple[str, ...],
    forbidden: frozenset[str] | set[str] = frozenset(),
    skip_dirs: tuple[Path, ...] = (),
) -> list[str]:
    """Return one line per import that leaves the allowed set; files below `skip_dirs`
    are left out."""
    found = []
    for file in sorted(package_dir.rglob("*.py")):
        if any(skipped in file.parents for skipped in skip_dirs):
            continue
        if "tests" in file.relative_to(package_dir).parts[:-1]:
            continue  # the tests of a plugin sit in its folder `tests` and may import freely
        tree = ast.parse(file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = ["<relative import>"] if node.level else [node.module or ""]
            else:
                continue
            for name in names:
                if name.split(".")[0] in forbidden:
                    found.append(f"{file.name}:{node.lineno} imports {name}")
                    continue
                if name.split(".")[0] in sys.stdlib_module_names:
                    continue
                if any(name == p or name.startswith(p + ".") for p in allowed_prefixes):
                    continue
                found.append(f"{file.name}:{node.lineno} imports {name}")
    return found


@pytest.mark.parametrize("package", sorted(RULES))
def test_package_imports_only_what_it_may(package):
    package_dir = SRC / package
    if not package_dir.exists():
        pytest.skip(f"{package} does not exist yet")
    forbidden = FORBIDDEN.get(package, frozenset())
    extended = {
        SRC / sub: extra for sub, extra in EXTRA_RULES.items() if sub.split("/")[0] == package
    }
    found = violations(package_dir, RULES[package], forbidden, tuple(extended))
    for directory, extra in extended.items():
        found += violations(directory, RULES[package] + extra, forbidden)
    assert found == []


def test_rule_catches_third_party_and_relative_imports(tmp_path):
    (tmp_path / "bad.py").write_text(
        "import json\nimport yaml\nfrom confluxius.web import api\nfrom . import sibling\n",
        encoding="utf-8",
    )
    assert violations(tmp_path, ("confluxius.core",)) == [
        "bad.py:2 imports yaml",
        "bad.py:3 imports confluxius.web",
        "bad.py:4 imports <relative import>",
    ]


def test_no_relative_imports_anywhere():
    found = []
    for file in sorted(SRC.rglob("*.py")):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.level:
                found.append(f"{file.relative_to(SRC)}:{node.lineno}")
    assert found == []


def test_rule_catches_forbidden_standard_library_modules(tmp_path):
    (tmp_path / "bad.py").write_text("import sqlite3\nimport json\n", encoding="utf-8")
    assert violations(tmp_path, ("confluxius.core",), forbidden={"sqlite3"}) == [
        "bad.py:1 imports sqlite3"
    ]


WEB_ONLY = {"fastapi", "starlette", "uvicorn", "pydantic"}


def test_web_libraries_are_imported_only_in_web():
    found = []
    for file in sorted(SRC.rglob("*.py")):
        if (SRC / "web") in file.parents:
            continue
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            found += [
                f"{file.relative_to(SRC)}:{node.lineno}"
                for n in names
                if n.split(".")[0] in WEB_ONLY
            ]
    assert found == []


def test_pyserial_is_imported_only_by_transports():
    outside = [
        line
        for package in sorted(p for p in SRC.iterdir() if p.is_dir() and p.name != "transports")
        for line in violations(package, ("confluxius",), {"serial"})
        if "imports serial" in line
    ]
    assert outside == []


def test_rule_catches_another_bundled_plugin(tmp_path):
    (tmp_path / "bad.py").write_text(
        "from confluxius.integrations.other import x\nimport confluxius.integrations.mine.client\n",
        encoding="utf-8",
    )
    assert violations(tmp_path, ("confluxius.plugin_api", "confluxius.integrations.mine")) == [
        "bad.py:1 imports confluxius.integrations.other"
    ]


def test_bundled_plugins_import_only_themselves():
    integrations = SRC / "integrations"
    found = []
    for package in sorted(p for p in integrations.iterdir() if (p / "manifest.yaml").exists()):
        own = f"confluxius.integrations.{package.name}"
        extra = EXTRA_RULES.get(f"integrations/{package.name}", ())
        found += [
            f"{package.name}/{line}"
            for line in violations(package, ("confluxius.plugin_api", own, *extra))
        ]
    assert found == []


def test_h11_stays_forbidden_in_modbus_and_core():
    allowed = {SRC / "integrations" / "http", SRC / "simulator"}
    found = []
    for file in sorted(SRC.rglob("*.py")):
        if any(directory in file.parents for directory in allowed):
            continue
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            found += [
                f"{file.relative_to(SRC)}:{node.lineno}" for n in names if n.split(".")[0] == "h11"
            ]
    assert found == []


def test_mqtt_simulator_has_its_own_codec():
    """A mistake shared by client and counterpart would go unnoticed (plan 4c global rule)."""
    found = violations(SRC / "simulator", RULES["simulator"])
    mqtt = [
        node
        for node in ast.walk(ast.parse((SRC / "simulator" / "mqtt.py").read_text(encoding="utf-8")))
        if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    names = [a.name for n in mqtt if isinstance(n, ast.Import) for a in n.names]
    names += [n.module or "" for n in mqtt if isinstance(n, ast.ImportFrom)]
    assert found == [] and not [n for n in names if n.startswith("confluxius.integrations.mqtt")]


def test_the_tests_folder_of_a_plugin_is_left_out(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("import confluxius.core.bus\nimport pytest\n")
    (tmp_path / "plugin.py").write_text("import confluxius.core.bus\n")

    found = violations(tmp_path, ("confluxius.plugin_api",))

    assert found == ["plugin.py:1 imports confluxius.core.bus"]
