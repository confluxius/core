"""Contract test kit for plugins: static and load-time checks a plugin author (and the
repository's own tests) can run on one plugin directory.

Findings are ordered by check: manifest, imports, exits, load, device run, translations,
platforms, form, profiles, variants. Within a check the order is deterministic (sorted
files, schema order, sorted keys). Details are English, name files, keys or points and
never contain a setting value.

Not checked here:
- Environment problems (`platform_unsupported`, `python_incompatible`, `adapter_missing`,
  `dependency_missing`, `dependency_conflict`): they describe the current machine, not the
  plugin. The `platforms` hint checks the declaration instead. Only `api_incompatible` is
  reported, as code `manifest`, because the plugin declares an API range the host cannot meet.

Profile test cases run through the processing chain (`test_case_failed`); the test cases of a
write point must also round trip through the reverse chain (`not_reversible`).
"""

from __future__ import annotations

import ast
import contextlib
import functools
import json
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from importlib.metadata import packages_distributions
from pathlib import Path
from typing import Any

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from confluxius.core.catalog import Catalog, default_catalog
from confluxius.core.display import MAX_DEFAULT, check_display
from confluxius.core.processing import StageFailure, evaluate_group, plain, reverse
from confluxius.core.scheduler import point_addresses, reader_options
from confluxius.i18n import Translator, missing_keys
from confluxius.plugin_api.contracts import Plugin, PluginKind, Value, WritePoint
from confluxius.plugin_api.forms import check_form
from confluxius.plugin_api.manifest import PLATFORMS, Manifest
from confluxius.plugin_api.profile import (
    DeviceProfile,
    ProfilePoint,
    ProfileTestCase,
    ProfileVariant,
)
from confluxius.plugin_api.reading import PointReader
from confluxius.plugin_api.schema import Field
from confluxius.plugin_api.setup import check_setup
from confluxius.plugin_api.vocabulary import Quality
from confluxius.plugins.compat import Environment, check_manifest
from confluxius.plugins.discovery import BUILTIN_ROOT, Candidate, find_plugins, load_plugins
from confluxius.plugins.manifest import read_manifest
from confluxius.plugins.profiles import load_profiles

_LOAD_CODES = ("entry_failed", "wrong_kind")
_MAX_TEXT = 64  # longest text value quoted in a finding
_PLUGIN_PACKAGE = "confluxius_plugins."


@dataclass(frozen=True, slots=True)
class Finding:
    severity: str  # "error" or "hint"
    code: str
    detail: str  # English, names files, keys or points; never setting values


def errors(findings: Iterable[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity == "error"]


def _manifest_findings(manifest: Manifest) -> list[Finding]:
    return [
        Finding("error", "manifest", _describe(problem.code, problem.params))
        for problem in check_manifest(manifest, Environment.current())
        if problem.code == "api_incompatible"
    ]


def _profile_load_findings(
    directory: Path, manifest: Manifest, catalog: Catalog
) -> tuple[list[DeviceProfile], list[Finding]]:
    """The profiles of a device plugin and a finding for each problem in them."""
    if manifest.kind is not PluginKind.DEVICE:
        return [], []
    profiles, problems = load_profiles(directory / "profiles", catalog, allow_unverified=True)
    findings = []
    for problem in problems:
        where = ".".join(str(part) for part in problem.path)
        place = problem.file if problem.line is None else f"{problem.file}:{problem.line}"
        findings.append(Finding("error", "profile", f"{place}: {where} {problem.code}"))
    return profiles, findings


def _form_findings(plugin_class: type[Plugin] | None, profile_count: int) -> list[Finding]:
    if plugin_class is None:
        return []
    findings = []
    if plugin_class.form is not None:
        for text in check_form(plugin_class.form, plugin_class.settings_schema):
            findings.append(Finding("error", "form", text))
    if plugin_class.wizard is not None:
        for text in check_setup(
            plugin_class.wizard, plugin_class.form, plugin_class.kind, profile_count
        ):
            findings.append(Finding("error", "setup", text))
    return findings


def check_plugin(directory: Path, *, catalog: Catalog | None = None) -> list[Finding]:
    """Run every check on one plugin directory."""
    catalog = catalog or default_catalog()
    result = read_manifest(directory)
    if result.manifest is None:
        return [Finding("error", "manifest", _describe(p.code, p.params)) for p in result.problems]
    manifest = result.manifest

    findings = _manifest_findings(manifest)
    findings += [
        Finding(
            "hint",
            "platforms_retired",
            f"manifest.yaml names {tag}, which is no longer supported; remove it",
        )
        for tag in result.retired
    ]
    findings += _import_findings(directory, manifest)
    findings += [Finding("error", "forbidden_exit", line) for line in exit_calls(directory)]
    plugin_class, load_findings = _load(directory, manifest, catalog)
    findings += load_findings

    if (
        plugin_class is not None
        and plugin_class.kind is PluginKind.DEVICE
        and plugin_class.run is not Plugin.run
        and not getattr(plugin_class, "learns_devices", False)
    ):
        findings.append(
            Finding("error", "device_runs_own_task", "a device integration must not override run")
        )

    profiles, profile_findings = _profile_load_findings(directory, manifest, catalog)
    findings += _translation_findings(directory, manifest, plugin_class, profiles)
    findings += _state_text_findings(directory, profiles)
    findings += _platform_findings(manifest)
    findings += _form_findings(plugin_class, len(profiles))
    findings += profile_findings
    findings += _display_findings(profiles, plugin_class)
    findings += _variant_findings(profiles)
    findings += _read_plan_findings(profiles)
    findings += _test_case_findings(profiles, plugin_class)
    return findings


def _describe(code: str, params: Mapping[str, object]) -> str:
    return code + "".join(f" {key}={value}" for key, value in sorted(params.items()))


# --- imports ---------------------------------------------------------------------------------


def _imported_names(node: ast.Import | ast.ImportFrom) -> list[str]:
    if isinstance(node, ast.ImportFrom):
        return [] if node.level else [node.module or ""]
    return [alias.name for alias in node.names]


def _import_allowed(
    name: str, allowed_prefixes: tuple[str, ...], allowed_top_level: frozenset[str]
) -> bool:
    top = name.split(".")[0]
    if top in sys.stdlib_module_names or top in allowed_top_level:
        return True
    return any(name == p or name.startswith(p + ".") for p in allowed_prefixes)


def _file_import_violations(
    relative: str,
    tree: ast.AST,
    allowed_prefixes: tuple[str, ...],
    allowed_top_level: frozenset[str],
) -> list[str]:
    nodes = sorted(
        (n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))),
        key=lambda n: (n.lineno, n.col_offset),
    )
    return [
        f"{relative}:{node.lineno} imports {name}"
        for node in nodes
        for name in _imported_names(node)
        if not _import_allowed(name, allowed_prefixes, allowed_top_level)
    ]


def _plugin_sources(directory: Path) -> list[Path]:
    """The .py files of a plugin, in a fixed order. The folder `tests` at the top of the plugin
    holds its own tests (pytest, the platform): it is not plugin code and is not checked."""
    files = [f for f in directory.rglob("*.py") if f.relative_to(directory).parts[0] != "tests"]
    return sorted(files, key=lambda f: f.relative_to(directory).as_posix())


def import_violations(
    directory: Path,
    allowed_prefixes: tuple[str, ...],
    allowed_top_level: frozenset[str] = frozenset(),
) -> list[str]:
    """One line per import in a .py file below `directory` that leaves the allowed set.

    A file that cannot be read or parsed gives the line "<file> cannot be parsed" (reported
    with code `forbidden_import`; the `load` check reports the failed import as well).

    Allowed: the standard library, relative imports, names equal to or below one of
    `allowed_prefixes` and names whose first part is in `allowed_top_level`."""
    found: list[str] = []
    for file in _plugin_sources(directory):
        relative = file.relative_to(directory).as_posix()
        try:
            tree = ast.parse(file.read_text(encoding="utf-8"), filename=relative)
        except (SyntaxError, ValueError, OSError, RecursionError):
            found.append(f"{relative} cannot be parsed")
            continue
        found += _file_import_violations(relative, tree, allowed_prefixes, allowed_top_level)
    return found


def _call_exit_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        if (func.value.id, func.attr) in (("sys", "exit"), ("os", "_exit")):
            return f"{func.value.id}.{func.attr}"
    elif isinstance(func, ast.Name) and func.id in ("exit", "quit"):
        return func.id
    return None


def _exit_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call):
        return _call_exit_name(node)
    if isinstance(node, ast.Raise) and node.exc is not None:
        target = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
        if isinstance(target, ast.Name) and target.id == "SystemExit":
            return "SystemExit"
    return None


def exit_calls(directory: Path) -> list[str]:
    """One line per call in a .py file below `directory` that would end the whole platform:
    `sys.exit`, `os._exit`, `exit`, `quit` and `raise SystemExit`.

    Only direct calls are found: aliases (`from sys import exit as stop`) are not, and an own
    function named `exit` or `quit` is reported too.

    A task a plugin starts itself cannot be fenced in at run time (SystemExit ends the event
    loop), so this is checked statically. Files that cannot be parsed give no line here; the
    import check reports them."""
    found: list[str] = []
    for file in _plugin_sources(directory):
        relative = file.relative_to(directory).as_posix()
        try:
            tree = ast.parse(file.read_text(encoding="utf-8"), filename=relative)
        except (SyntaxError, ValueError, OSError, RecursionError):
            continue
        hits = []
        for node in ast.walk(tree):
            name = _exit_name(node)
            if name is not None:
                hits.append((node.lineno, node.col_offset, name))
        found += [f"{relative}:{line} calls {name}" for line, _col, name in sorted(hits)]
    return found


def _required_modules(requires: Iterable[str]) -> frozenset[str]:
    """Top-level modules of the declared requirements.

    Installed distributions give their real modules (PyYAML provides `yaml`); a
    distribution that is not installed falls back to its lowercase name with "-" as "_"."""
    by_distribution: dict[str, set[str]] = {}
    for module, distributions in packages_distributions().items():
        for distribution in distributions:
            if not distribution:  # a half-written dist-info has no name
                continue
            by_distribution.setdefault(canonicalize_name(distribution), set()).add(module)
    modules: set[str] = set()
    for text in requires:
        name = Requirement(text).name
        installed = by_distribution.get(canonicalize_name(name))
        modules |= installed if installed else {name.lower().replace("-", "_")}
    return frozenset(modules)


def _import_findings(directory: Path, manifest: Manifest) -> list[Finding]:
    lines = import_violations(
        directory,
        (
            "confluxius.plugin_api",
            f"confluxius_plugins.{manifest.id}",
            # a bundled plugin imports its own subpackage by its installed name
            f"confluxius.integrations.{manifest.id}",
        ),
        _required_modules(manifest.requires),
    )
    return [Finding("error", "forbidden_import", line) for line in lines]


# --- load ------------------------------------------------------------------------------------


def _forget_modules(package: str) -> None:
    for key in [k for k in sys.modules if k == package or k.startswith(package + ".")]:
        del sys.modules[key]


def _load(
    directory: Path, manifest: Manifest, catalog: Catalog
) -> tuple[type[Plugin] | None, list[Finding]]:
    candidate = Candidate(directory, manifest, [], [])
    prefix = f"confluxius_plugins.{manifest.id}"
    _forget_modules(prefix)  # a plugin of this id from another directory may still be loaded
    try:
        load_plugins([candidate], Translator(), catalog, allow_unverified=True)
        plugin_class = candidate.plugin_class
        findings = [
            Finding("error", "load", _describe(p.code, p.params))
            for p in candidate.problems
            if p.code in _LOAD_CODES
        ]
    finally:
        _forget_modules(prefix)
    return plugin_class, findings


# --- translations ----------------------------------------------------------------------------


def _field_keys(field: Field) -> list[str]:
    keys = [key for key in (field.label_key, field.help_key) if key]
    keys += field.option_keys.values()
    for child in field.fields.values():
        keys += _field_keys(child)
    if field.item is not None:
        keys += _field_keys(field.item)
    return keys


def _wanted_keys(
    manifest: Manifest, plugin_class: type[Plugin] | None, profiles: list[DeviceProfile]
) -> list[str]:
    keys = [manifest.name_key, manifest.description_key]
    if plugin_class is not None:
        keys += _field_keys(plugin_class.settings_schema)
        if plugin_class.form is not None:
            keys += [step.title_key for step in plugin_class.form.steps if step.title_key]
    for profile in profiles:
        keys += [p.entity.name for p in profile.points.values() if p.entity is not None]
        for variant in profile.variants.values():
            keys += [*variant.setup.hints, *variant.setup.quirks]
    return list(dict.fromkeys(keys))


def _is_object(file: Path) -> bool:
    try:
        return isinstance(json.loads(file.read_text(encoding="utf-8")), dict)
    except (OSError, ValueError):
        return False


def _translation_findings(
    directory: Path,
    manifest: Manifest,
    plugin_class: type[Plugin] | None,
    profiles: list[DeviceProfile],
) -> list[Finding]:
    locales = directory / "locales"
    try:
        texts = json.loads((locales / "en.json").read_text(encoding="utf-8"))
        if not isinstance(texts, dict):
            raise TypeError("not an object")
        present = set(texts)
    except (OSError, ValueError, TypeError):
        return [Finding("error", "missing_translation", "locales/en.json is missing or unreadable")]
    findings = [
        Finding("error", "missing_translation", f"locales/en.json lacks {key}")
        for key in _wanted_keys(manifest, plugin_class, profiles)
        if key not in present
    ]
    unreadable = {f.stem for f in sorted(locales.glob("*.json")) if not _is_object(f)}
    try:
        others = missing_keys(locales)
    except (OSError, ValueError, TypeError):
        others = {}
    if "de" not in others and "de" not in unreadable:
        findings.append(Finding("hint", "missing_language", "locales/de.json is missing"))
    for language in sorted(unreadable - {"en"}):
        findings.append(
            Finding("hint", "incomplete_language", f"locales/{language}.json is unreadable")
        )
    for language, keys in others.items():
        if language in unreadable:
            continue
        findings += [
            Finding("hint", "incomplete_language", f"locales/{language}.json lacks {key}")
            for key in keys
        ]
    return findings


_MAX_STATES = 32  # a write point with more steps than this is a number, not a choice


def _state_codes(write: WritePoint) -> list[str]:
    """The codes a switch can take: the listed values, or every step from minimum to maximum
    when the step is 1 and there are at most 32 of them; empty for a free number."""
    if write.values:
        values = list(write.values)
    elif write.step == 1 and write.maximum - write.minimum < _MAX_STATES:
        values = [write.minimum + index for index in range(int(write.maximum - write.minimum) + 1)]
    else:
        return []
    return [format(value.normalize(), "f") for value in values]


def _locale_keys(file: Path) -> set[str] | None:
    """The keys of one language file; None when it is missing or unreadable (reported by
    `_translation_findings`)."""
    try:
        texts = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return set(texts) if isinstance(texts, dict) else None


def _state_text_findings(directory: Path, profiles: list[DeviceProfile]) -> list[Finding]:
    """A German and an English text for every state of a switch: `value.<point>.<code>` (or the
    plugin-wide `value.<code>`) in the language files of the plugin."""
    wanted = [
        (point.name, code)
        for profile in profiles
        for point in profile.points.values()
        if point.write is not None
        for code in _state_codes(point.write)
    ]
    wanted = list(dict.fromkeys(wanted))
    findings = []
    for language in ("en", "de"):
        present = _locale_keys(directory / "locales" / f"{language}.json")
        if present is None:
            continue
        findings += [
            Finding("error", "write_state_text_missing", f"locales/{language}.json lacks {key}")
            for name, code in wanted
            if (key := f"value.{name}.{code}") not in present and f"value.{code}" not in present
        ]
    return findings


# --- declaration, profiles -------------------------------------------------------------------


def _platform_findings(manifest: Manifest) -> list[Finding]:
    absent = [p for p in PLATFORMS if p not in manifest.platforms]
    if not absent:
        return []
    return [Finding("hint", "platforms", "manifest.yaml does not declare " + ", ".join(absent))]


def _display_findings(
    profiles: list[DeviceProfile], plugin_class: type[Plugin] | None
) -> list[Finding]:
    """`display_defaults` for the entities of each profile: known points only, at most 5."""
    if plugin_class is None:
        return []
    try:
        plugin = plugin_class()
    except Exception:  # noqa: BLE001  plugin code; its text is never kept
        return []
    findings: list[Finding] = []
    for profile in profiles:
        entities = [p.entity for p in profile.points.values() if p.entity is not None]
        try:
            tokens = tuple(plugin.display_defaults(entities))
        except Exception:  # noqa: BLE001  plugin code; its text is never kept
            findings.append(Finding("error", "display_defaults", f"{profile.key}.yaml: raised"))
            continue
        problems = check_display(list(tokens), {e.point for e in entities})
        if len(tokens) > MAX_DEFAULT:
            problems.append(f"more than {MAX_DEFAULT} entries")
        problems = [p for p in problems if p != "too_many"]
        for problem in dict.fromkeys(problems):
            findings.append(Finding("error", "display_defaults", f"{profile.key}.yaml: {problem}"))
    return findings


def _variant_findings(profiles: list[DeviceProfile]) -> list[Finding]:
    findings = []
    for profile in profiles:
        for name in sorted(profile.variants):
            variant = profile.variants[name]
            for point in sorted(profile.entity_points()):
                if point not in variant.points and point not in variant.unsupported:
                    findings.append(
                        Finding(
                            "error",
                            "variant_missing_entity",
                            f"{profile.key}.yaml: variant {name} lacks {point}",
                        )
                    )
    return findings


# --- read plans ------------------------------------------------------------------------------

_READ_PLAN_CODES = frozenset({"read_together_too_far"})


def _readers_by_adapter(candidates: list) -> dict[str, PointReader]:
    """The point reader of every adapter the loaded protocol plugins provide."""
    by_adapter: dict[str, PointReader] = {}
    for candidate in candidates:
        if candidate.manifest is None or candidate.plugin_class is None:
            continue
        with contextlib.suppress(Exception):  # a broken bundled adapter has no reader here
            adapter = candidate.plugin_class()
            for name in candidate.manifest.provides_adapters:
                reader = adapter.reader(name)
                if reader is not None:
                    by_adapter[name] = reader
    return by_adapter


def _readers_by_addressing(readers: list[PointReader]) -> dict[str, PointReader]:
    """The reader of each addressing that exactly one distinct reader has (two adapters may
    share one reader instance, as modbus_rtu and modbus_tcp do)."""
    by_addressing: dict[str, PointReader] = {}
    ambiguous: set[str] = set()
    for reader in readers:
        if by_addressing.setdefault(reader.addressing, reader) is not reader:
            ambiguous.add(reader.addressing)
    return {key: reader for key, reader in by_addressing.items() if key not in ambiguous}


@functools.cache
def _bundled_readers() -> tuple[dict[str, PointReader], dict[str, PointReader]]:
    """Point readers of the bundled protocol plugins, by adapter name and by addressing (only
    the addressings that exactly one reader has), loaded the way the app loads them (the kit
    must not import `integrations`). Modules the load adds to `sys.modules` are dropped
    again, like those of the plugin under test."""
    before = set(sys.modules)
    candidates = [
        c
        for c in find_plugins([BUILTIN_ROOT])
        if c.manifest is not None and c.manifest.kind is PluginKind.PROTOCOL
    ]
    load_plugins(candidates, Translator(), default_catalog(), allow_unverified=True)
    try:
        by_adapter = _readers_by_adapter(candidates)
    finally:
        added = [k for k in sys.modules if k not in before and k.startswith(_PLUGIN_PACKAGE)]
        for key in added:
            del sys.modules[key]
    return by_adapter, _readers_by_addressing(list(by_adapter.values()))


def _reader_of(variant: ProfileVariant) -> PointReader | None:
    """The reader of the adapter the variant names (its transport) when that has the variant's
    addressing, else the bundled reader of the addressing when exactly one has it (a transport
    such as `modbus` is no adapter name); with several there is no way to tell, no planning."""
    by_adapter, by_addressing = _bundled_readers()
    reader = by_adapter.get(variant.transport)
    if reader is not None and reader.addressing == variant.addressing:
        return reader
    return by_addressing.get(variant.addressing)


def _plan_finding(profile: DeviceProfile, name: str, reader: PointReader) -> Finding | None:
    variant = profile.variants[name]
    names = sorted((set(variant.points) - variant.unsupported) & set(profile.points))
    try:
        reader.plan(point_addresses(profile, variant, names), reader_options(variant))
    except Exception as error:  # noqa: BLE001 - only known codes are quoted
        code = str(error) if isinstance(error, ValueError) else ""
        code = code if code in _READ_PLAN_CODES else "read_plan_failed"
        return Finding("error", code, f"{profile.key}.yaml: variant {name}")
    return None


def _read_plan_findings(profiles: list[DeviceProfile]) -> list[Finding]:
    """Plan every variant that has a reader for its addressing with all its readable points:
    a set that plans with all points plans with any subset."""
    findings = []
    for profile in profiles:
        for name in sorted(profile.variants):
            reader = _reader_of(profile.variants[name])
            if reader is None:
                continue
            finding = _plan_finding(profile, name, reader)
            if finding is not None:
                findings.append(finding)
    return findings


# --- test cases ------------------------------------------------------------------------------


def _actual_text(value: Value, quality: Quality, reason: str | None, point: ProfilePoint) -> str:
    if quality is Quality.IMPLAUSIBLE:
        return f"implausible:{reason}"
    if quality is Quality.UNAVAILABLE:
        return f"unavailable:{reason}"
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        digits = "digits" in point.stages.get("normalize", {})
        return str(value if digits else plain(value))
    return str(value)[:_MAX_TEXT]  # a text comes from the device or plugin


def _postprocess_of(plugin_class: type[Plugin] | None):
    """`postprocess` of an instance created without `setup()`, or None."""
    if plugin_class is None:
        return None
    try:
        return plugin_class().postprocess
    except Exception:  # noqa: BLE001  plugin code; its text is never kept
        return None


def _evaluated(
    profile: DeviceProfile, variant: str, raw: Mapping, point: str, postprocess: Any
) -> tuple[Any, str]:
    """The outcome of one point of a test case, and the text a test case expects of it."""
    outcome = evaluate_group(
        profile, profile.variants[variant], raw, last_valid={}, postprocess=postprocess
    ).get(point)
    if outcome is None:
        return None, "no_outcome"
    described = profile.points[point]
    return outcome, _actual_text(outcome.value, outcome.quality, outcome.reason, described)


def case_text(profile: DeviceProfile, variant: str, raw: Mapping, point: str) -> str:
    """What a test case with this raw data expects, for a profile without `postprocess`."""
    return _evaluated(profile, variant, raw, point, None)[1]


def _case_finding(
    profile: DeviceProfile, index: int, case: ProfileTestCase, postprocess: Any
) -> Finding | None:
    """The finding for a test case that fails or does not round trip, else None."""
    where = f"{profile.key}.yaml: test case {index} ({case.point})"
    outcome, actual = _evaluated(profile, case.variant, case.raw, case.point, postprocess)
    point = profile.points[case.point]
    if actual != case.expected:
        return Finding(
            "error", "test_case_failed", f"{where} expected {case.expected} got {actual}"
        )
    if (
        point.write is not None
        and outcome is not None
        and outcome.quality is Quality.VALID
        and not _round_trips(profile, case.variant, point, outcome.value, case.raw)
    ):
        return Finding("error", "not_reversible", f"{where} does not round trip")
    return None


def _test_case_findings(
    profiles: list[DeviceProfile], plugin_class: type[Plugin] | None
) -> list[Finding]:
    findings: list[Finding] = []
    for profile in profiles:
        postprocess = (
            _postprocess_of(plugin_class)
            if any(p.stages.get("postprocess") for p in profile.points.values())
            else None
        )
        for index, case in enumerate(profile.test_cases):
            finding = _case_finding(profile, index, case, postprocess)
            if finding is not None:
                findings.append(finding)
    return findings


def _round_trips(
    profile: DeviceProfile, variant: str, point: ProfilePoint, value: Value, raw: Mapping
) -> bool:
    if not isinstance(value, Decimal) or isinstance(value, bool):
        return False
    unit = point.entity.unit if point.entity is not None else None
    try:
        back = reverse(
            value, point.stages, profile.variants[variant].addressing, profile.defaults, unit
        )
    except StageFailure:
        return False
    return back == raw[point.name]
