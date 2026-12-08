"""The Kostal profiles for the tests; the work is in tests/profile_kit.py."""

from confluxius.plugins.discovery import BUILTIN_ROOT
from tests.profile_kit import ProfileKit, f32, roles, text, u16, u32, u64, uncovered_registers

kit = ProfileKit("kostal")
PLUGIN = BUILTIN_ROOT / "kostal"
profile, all_profiles, evaluate, report = kit.profile, kit.all_profiles, kit.evaluate, kit.report

__all__ = [
    "PLUGIN", "all_profiles", "evaluate", "f32", "profile", "report", "roles",
    "text", "u16", "u32", "u64", "uncovered_registers",
]  # fmt: skip
