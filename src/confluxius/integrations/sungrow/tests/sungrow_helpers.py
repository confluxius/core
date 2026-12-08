"""The Sungrow profile for the tests; the work is in tests/profile_kit.py."""

from tests.profile_kit import ProfileKit, roles, text, u16, u32, uncovered_registers

kit = ProfileKit("sungrow")
profile, evaluate, report = kit.profile, kit.evaluate, kit.report

__all__ = ["evaluate", "profile", "report", "roles", "text", "u16", "u32", "uncovered_registers"]
