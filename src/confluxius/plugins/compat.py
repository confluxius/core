"""Check a plugin manifest against the running environment."""

from __future__ import annotations

import importlib.metadata
import platform
from collections.abc import Callable
from dataclasses import dataclass

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion

from confluxius.plugin_api import API_VERSION
from confluxius.plugin_api.manifest import Manifest
from confluxius.plugins.platform_tag import platform_tag
from confluxius.plugins.problems import PluginProblem

_CPU_WEAK_PLATFORM = "linux-armv7"

# platform tag -> (sys_platform, platform_system, platform_machine) of PEP 508 markers
_MARKERS = {
    "linux-armv7": ("linux", "Linux", "armv7l"),
    "linux-aarch64": ("linux", "Linux", "aarch64"),
    "linux-x86_64": ("linux", "Linux", "x86_64"),
    "windows-x86": ("win32", "Windows", "x86"),
    "windows-x86_64": ("win32", "Windows", "AMD64"),
}


def _installed_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


@dataclass(frozen=True, slots=True, kw_only=True)
class Environment:
    platform: str
    python: str  # "3.11.9"
    api: str  # API_VERSION
    adapters: frozenset[str]  # adapters offered by accepted protocol plugins
    installed: Callable[[str], str | None]  # distribution name -> version or None

    @classmethod
    def current(cls, adapters: frozenset[str] = frozenset()) -> Environment:
        return cls(
            platform=platform_tag(),
            python=platform.python_version(),
            api=API_VERSION,
            adapters=adapters,
            installed=_installed_version,
        )

    def marker_environment(self) -> dict[str, str]:
        """The PEP 508 marker values of the checked environment (not of this interpreter)."""
        sys_platform, system, machine = _MARKERS.get(self.platform, ("", "", ""))
        return {
            "python_version": ".".join(self.python.split(".")[:2]),
            "python_full_version": self.python,
            "sys_platform": sys_platform,
            "platform_system": system,
            "platform_machine": machine,
            "os_name": "nt" if sys_platform == "win32" else "posix",
        }


def _dependency_problem(text: str, env: Environment) -> tuple[str, dict[str, object]] | None:
    """The code and parameters of what is wrong with one requirement here, else None."""
    requirement = Requirement(text)
    if requirement.marker is not None and not requirement.marker.evaluate(env.marker_environment()):
        return None
    installed = env.installed(canonicalize_name(requirement.name))
    if installed is None:
        return "dependency_missing", {"requirement": text}
    try:
        satisfied = requirement.specifier.contains(installed, prereleases=True)
    except InvalidVersion:
        satisfied = False
    if not satisfied:
        return "dependency_conflict", {"requirement": text, "installed": installed}
    return None


def check_manifest(manifest: Manifest, env: Environment) -> list[PluginProblem]:
    """Return every reason the plugin cannot run here (and the CPU warning on weak hardware)."""
    problems: list[PluginProblem] = []

    def add(code: str, **params: object) -> None:
        problems.append(PluginProblem(manifest.id, code, params))

    if not SpecifierSet(manifest.api).contains(env.api, prereleases=True):
        add("api_incompatible", required=manifest.api, available=env.api)
    if not SpecifierSet(manifest.python).contains(env.python, prereleases=True):
        add("python_incompatible", required=manifest.python, available=env.python)
    if env.platform not in manifest.platforms:
        add(
            "platform_unsupported",
            platform=env.platform,
            supported=", ".join(manifest.platforms),
        )
    for adapter in manifest.adapters:
        if adapter not in env.adapters:
            add("adapter_missing", adapter=adapter)
    for text in manifest.requires:
        problem = _dependency_problem(text, env)
        if problem is not None:
            add(problem[0], **problem[1])
    if manifest.cpu_intensive and env.platform == _CPU_WEAK_PLATFORM:
        add("cpu_intensive", platform=env.platform)
    return problems
