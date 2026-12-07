"""Firmware versions as number sequences: reading, comparing and range checks."""

import re

MAX_TEXT_LENGTH = 64
MAX_GROUPS = 8
MAX_DIGITS = 9

_DIGIT_GROUP = re.compile(r"\d+", re.ASCII)


def firmware_numbers(text: str, pattern: str | None = None) -> tuple[int, ...] | None:
    """Read a firmware text as a sequence of numbers, or None if it is unreadable.

    Without a pattern every group of ASCII digits counts, in order. With a pattern the
    first match is searched and all its groups must consist of digits only. An invalid
    pattern raises ValueError; the profile loader checks patterns beforehand.
    """
    if len(text) > MAX_TEXT_LENGTH:
        return None
    if pattern is None:
        groups = _DIGIT_GROUP.findall(text)
    else:
        try:
            compiled = re.compile(pattern, re.ASCII)
        except re.error as error:
            raise ValueError("invalid firmware pattern") from error
        found = compiled.search(text)
        if found is None:
            return None
        groups = list(found.groups())
        if any(group is None or _DIGIT_GROUP.fullmatch(group) is None for group in groups):
            return None
    if not groups or len(groups) > MAX_GROUPS:
        return None
    if any(len(group) > MAX_DIGITS for group in groups):
        return None
    return tuple(int(group) for group in groups)


def compare_firmware(a: tuple[int, ...], b: tuple[int, ...]) -> int:
    """Compare two number sequences; the shorter one is padded with zeros."""
    length = max(len(a), len(b))
    padded_a = a + (0,) * (length - len(a))
    padded_b = b + (0,) * (length - len(b))
    return (padded_a > padded_b) - (padded_a < padded_b)


def firmware_in_range(
    numbers: tuple[int, ...] | None, start: str | None, end: str | None
) -> bool | None:
    """Check start <= numbers <= end (inclusive, open if a bound is missing).

    None if a bound is set and either the firmware or that bound is unreadable.
    """
    if start is None and end is None:
        return True
    if numbers is None:
        return None
    lower = None if start is None else firmware_numbers(start)
    upper = None if end is None else firmware_numbers(end)
    if (start is not None and lower is None) or (end is not None and upper is None):
        return None
    if lower is not None and compare_firmware(numbers, lower) < 0:
        return False
    return not (upper is not None and compare_firmware(numbers, upper) > 0)
