"""Configuration: YAML loading and three-stage validation."""

from confluxius.config.merge import VersionDocument
from confluxius.config.validation import (
    CORE_CROSS_CHECKS,
    CORE_SCHEMA,
    ConfigIssue,
    ConfigResult,
    default_settings,
    load_config,
    profile_checks,
)
from confluxius.config.versions import ConfigVersions, VersionInfo, VersionResult

__all__ = [
    "CORE_CROSS_CHECKS",
    "CORE_SCHEMA",
    "ConfigIssue",
    "ConfigResult",
    "ConfigVersions",
    "VersionDocument",
    "VersionInfo",
    "VersionResult",
    "default_settings",
    "load_config",
    "profile_checks",
]
