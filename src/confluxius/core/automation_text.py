"""The placeholders in the text of a message of an automation.

`{regel}` is the name of the rule, `{zeit}` and `{datum}` the local time of the firing, and the
id of an entity in braces, such as `{sensor.pv_power}`, its value now. Nothing else is touched:
the text is never a format string, so braces of other kinds (a JSON payload) stay as they are
and no placeholder can reach into the program."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

from confluxius.plugin_api.export import export_number

PLACEHOLDER = re.compile(r"\{([a-z0-9_]+(?:\.[a-z0-9_]+)?)\}")
MISSING = "–"  # a value that is not there, in a message to a person
DECIMALS = 3  # of a number for a person; below 1 as many significant digits


def fill(
    template: str,
    *,
    rule: str,
    now: datetime,
    value: Callable[[str], str | None],
    missing: str = MISSING,
) -> str:
    """The text with its placeholders replaced. `value` gives the text of an entity's value,
    None while it has none; an unknown word in braces stays as it is."""

    def one(match: re.Match[str]) -> str:
        name = match[1]
        if name == "regel":
            return rule
        if name == "zeit":
            return now.strftime("%H:%M")
        if name == "datum":
            return now.strftime("%d.%m.%Y")
        if "." not in name:
            return match[0]
        found = value(name)
        return missing if found is None else found

    return PLACEHOLDER.sub(one, template)


def shown(value: object, unit: str) -> str:
    """A value for a person: a number rounded, without exponent and trailing zeros, with its
    unit."""
    text = _short(value) if isinstance(value, Decimal) else str(value)
    return f"{text} {unit}".strip()


def _short(number: Decimal) -> str:
    if number == 0:
        return "0"  # also for -0
    decimals = max(DECIMALS, DECIMALS - 1 - number.adjusted())
    text = f"{number:.{decimals}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def plain(value: object) -> str:
    """A value for a machine: a number as the exports write it, without exponent."""
    return format(export_number(value), "f") if isinstance(value, Decimal) else str(value)
