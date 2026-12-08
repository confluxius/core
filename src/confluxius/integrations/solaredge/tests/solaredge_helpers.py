"""The SolarEdge profiles for the tests; the work is in tests/profile_kit.py."""

from tests.profile_kit import ProfileKit, f32, roles, text, u16, u32, u64

kit = ProfileKit("solaredge")
profile, evaluate, report = kit.profile, kit.evaluate, kit.report

__all__ = ["evaluate", "f32", "profile", "report", "roles", "text", "u16", "u32", "u64"]
