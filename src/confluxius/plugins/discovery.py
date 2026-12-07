"""Find plugin directories, check them against the environment and import accepted ones.

Rejected plugins are never imported. Accepted ones are imported by path as the package
`confluxius_plugins.<id>`, so the plugin directory needs no entry on `sys.path`."""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import logging
import sys
import traceback
import types
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from confluxius.core.catalog import Catalog
from confluxius.i18n import Translator
from confluxius.plugin_api.contracts import (
    DeviceIntegration,
    ExportIntegration,
    Plugin,
    PluginKind,
    ProtocolAdapter,
    ServiceIntegration,
)
from confluxius.plugin_api.manifest import Manifest
from confluxius.plugin_api.profile import DeviceProfile
from confluxius.plugins.compat import Environment, check_manifest
from confluxius.plugins.manifest import read_manifest
from confluxius.plugins.problems import PluginProblem
from confluxius.plugins.profiles import load_profiles

log = logging.getLogger(__name__)

BUILTIN_ROOT = Path(__file__).resolve().parents[1] / "integrations"

_PACKAGE = "confluxius_plugins"
_BASE_CLASSES: dict[PluginKind, type[Plugin]] = {
    PluginKind.PROTOCOL: ProtocolAdapter,
    PluginKind.DEVICE: DeviceIntegration,
    PluginKind.SERVICE: ServiceIntegration,
    PluginKind.EXPORT: ExportIntegration,
}


@dataclass(slots=True)
class Candidate:
    directory: Path
    manifest: Manifest | None
    problems: list[PluginProblem]  # rejections
    warnings: list[PluginProblem]  # e.g. cpu_intensive
    plugin_class: type[Plugin] | None = None
    profiles: list[DeviceProfile] = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return self.manifest is not None and not self.problems and self.plugin_class is not None


def find_plugins(roots: Sequence[Path]) -> list[Candidate]:
    """Every direct subdirectory with a manifest.yaml, sorted by id.

    A plugin id found again in a later root is rejected as `duplicate_plugin`."""
    candidates: list[Candidate] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for directory in sorted(root.iterdir()):
            if not (directory / "manifest.yaml").is_file():
                continue
            result = read_manifest(directory)
            candidate = Candidate(directory, result.manifest, list(result.problems), [])
            if result.manifest is not None:
                if result.manifest.id in seen:
                    candidate.problems.append(PluginProblem(result.manifest.id, "duplicate_plugin"))
                seen.add(result.manifest.id)
            candidates.append(candidate)
    return sorted(candidates, key=_sort_key)  # stable: earlier roots stay first


def _sort_key(candidate: Candidate) -> str:
    return candidate.manifest.id if candidate.manifest else candidate.directory.name


def check_plugins(candidates: list[Candidate], env: Environment) -> None:
    """Check manifests. Protocol plugins go first; the adapters they provide count for the rest."""
    pending = [c for c in candidates if c.manifest is not None and not c.problems]
    protocols = [c for c in pending if c.manifest.kind is PluginKind.PROTOCOL]
    others = [c for c in pending if c.manifest.kind is not PluginKind.PROTOCOL]
    for candidate in protocols:
        _check(candidate, env)
    provided = {
        adapter for c in protocols if not c.problems for adapter in c.manifest.provides_adapters
    }
    extended = dataclasses.replace(env, adapters=env.adapters | provided)
    for candidate in others:
        _check(candidate, extended)


def _check(candidate: Candidate, env: Environment) -> None:
    for problem in check_manifest(candidate.manifest, env):
        target = candidate.warnings if problem.code == "cpu_intensive" else candidate.problems
        target.append(problem)


def load_plugins(
    candidates: list[Candidate],
    translator: Translator,
    catalog: Catalog,
    *,
    allow_unverified: bool,
) -> None:
    """Import every candidate that passed the checks; load its texts and device profiles."""
    for candidate in candidates:
        manifest = candidate.manifest
        if manifest is None or candidate.problems:
            continue
        plugin_class = _import(candidate, manifest)
        if plugin_class is None:
            continue
        candidate.plugin_class = plugin_class
        try:
            translator.load_namespace(f"plugin.{manifest.id}", candidate.directory / "locales")
            if manifest.kind is PluginKind.DEVICE:
                _load_profiles(candidate, manifest, catalog, allow_unverified)
        except Exception as error:  # noqa: BLE001 - one broken plugin must not stop the others
            log.error("plugin %s: cannot load its files: %s", manifest.id, type(error).__name__)
            candidate.plugin_class = None
            candidate.problems.append(
                PluginProblem(manifest.id, "entry_failed", {"error": type(error).__name__})
            )


def _import(candidate: Candidate, manifest: Manifest) -> type[Plugin] | None:
    name = f"{_PACKAGE}.{manifest.id}"
    module_name, class_name = manifest.entry.split(":")
    try:
        cls = _import_class(candidate.directory, name, module_name, class_name)
    except (Exception, SystemExit) as error:  # noqa: BLE001 - plugin code may raise anything
        _forget(name)
        # Only the type and the stack frames: the message may contain secrets, and the source
        # lines of the frames are left out as well.
        frames = "".join(
            f"  {frame.filename}:{frame.lineno} in {frame.name}\n"
            for frame in traceback.extract_tb(error.__traceback__)
        )
        log.error("plugin %s failed to import: %s\n%s", manifest.id, type(error).__name__, frames)
        candidate.problems.append(
            PluginProblem(manifest.id, "entry_failed", {"error": type(error).__name__})
        )
        return None
    try:
        right_kind = isinstance(cls, type) and issubclass(cls, _BASE_CLASSES[manifest.kind])
        found = None if right_kind else getattr(cls, "kind", None)
    except Exception:  # noqa: BLE001 - a metaclass or descriptor of plugin code may raise
        right_kind, found = False, None
    if not right_kind:
        _forget(name)
        candidate.problems.append(
            PluginProblem(
                manifest.id,
                "wrong_kind",
                {
                    "declared": manifest.kind.value,
                    "found": found.value if isinstance(found, PluginKind) else "none",
                },
            )
        )
        return None
    return cls


def _import_class(directory: Path, name: str, module_name: str, class_name: str) -> type:
    if _PACKAGE not in sys.modules:
        namespace = types.ModuleType(_PACKAGE)
        namespace.__path__ = []  # a namespace package without a location
        sys.modules[_PACKAGE] = namespace
    spec = importlib.util.spec_from_file_location(
        name, directory / "__init__.py", submodule_search_locations=[str(directory)]
    )
    if spec is None or spec.loader is None:
        raise ImportError(name)
    package = importlib.util.module_from_spec(spec)
    sys.modules[name] = package
    spec.loader.exec_module(package)
    module = importlib.import_module(f"{name}.{module_name}")
    return getattr(module, class_name)


def _forget(name: str) -> None:
    for key in [k for k in sys.modules if k == name or k.startswith(f"{name}.")]:
        del sys.modules[key]


def _load_profiles(
    candidate: Candidate, manifest: Manifest, catalog: Catalog, allow_unverified: bool
) -> None:
    profiles, problems = load_profiles(
        candidate.directory / "profiles", catalog, allow_unverified=allow_unverified
    )
    candidate.profiles = profiles
    reported: set[str] = set()
    for problem in problems:
        path = ".".join(str(part) for part in problem.path)
        log.warning(
            "plugin %s: profile %s invalid at %s: %s", manifest.id, problem.file, path, problem.code
        )
        if problem.file not in reported:
            reported.add(problem.file)
            candidate.warnings.append(
                PluginProblem(manifest.id, "profile_invalid", {"file": problem.file})
            )
