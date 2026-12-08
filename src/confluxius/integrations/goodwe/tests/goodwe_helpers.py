"""The GoodWe profiles for the tests; the work is in tests/profile_kit.py."""

from tests.profile_kit import ProfileKit, roles, text, u16, u32, u64, uncovered_registers

kit = ProfileKit("goodwe")
profile, evaluate = kit.profile, kit.evaluate

__all__ = ["evaluate", "profile", "roles", "text", "u16", "u32", "u64", "uncovered_registers"]
