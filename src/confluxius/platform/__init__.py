"""Selection of the platform implementation."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

from confluxius.platform.base import PlatformServices
from confluxius.platform.generic import GenericPlatform

__all__ = ["GenericPlatform", "PlatformServices", "detect_platform"]


def detect_platform(env: Mapping[str, str] = os.environ) -> PlatformServices:
    """Linux under systemd gets the service platform, everything else the generic one."""
    if sys.platform == "linux" and env.get("NOTIFY_SOCKET"):
        from confluxius.platform.linux import LinuxPlatform

        return LinuxPlatform(env)
    return GenericPlatform.from_env(env)
