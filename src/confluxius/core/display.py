"""Which values the row of a device in the device list shows.

A display entry (token) is the name of a point of the device or `sum:power`, the sum of the
power of all entities of the device with unit W or kW (in W). The list comes from the user's choice in the
configuration, else from the plugin's `display_defaults`, else from the basic rule.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from confluxius.plugin_api.vocabulary import EntityDescription

SUM_POWER = "sum:power"
MAX_DEFAULT = 5
MAX_CHOSEN = 12

_POWER_UNITS = frozenset({"W", "kW"})
_ENERGY_UNITS = frozenset({"Wh", "kWh"})


@dataclass(frozen=True, slots=True)
class EffectiveDisplay:
    tokens: tuple[str, ...]
    source: str  # "config" or "plugin" (the basic rule counts as "plugin")
    available: tuple[str, ...]
    # what the row shows without a choice of the user (plugin defaults, else the basic rule)
    defaults: tuple[str, ...] = ()


def _first_with_unit(entities: Sequence[EntityDescription], units: frozenset[str]) -> str | None:
    for entity in entities:
        if entity.unit in units:
            return entity.point
    return None


def basic_display(entities: Sequence[EntityDescription]) -> tuple[str, ...]:
    """The point of the first power entity, else of the first energy entity, else nothing."""
    point = _first_with_unit(entities, _POWER_UNITS) or _first_with_unit(entities, _ENERGY_UNITS)
    return (point,) if point is not None else ()


def check_display(tokens: object, points: Collection[str]) -> list[str]:
    """Problem codes of a stored display list: not_a_list, too_many, not_text, duplicate,
    unknown_point. `sum:power` is always known. An empty list is valid."""
    if not isinstance(tokens, list | tuple):
        return ["not_a_list"]
    problems: list[str] = []
    if len(tokens) > MAX_CHOSEN:
        problems.append("too_many")
    seen: set[str] = set()
    for token in tokens:
        if not isinstance(token, str) or not token:
            problems.append("not_text")
        elif token in seen:
            problems.append("duplicate")
        else:
            seen.add(token)
            if token != SUM_POWER and token not in points:
                problems.append("unknown_point")
    return problems


def _available(entities: Sequence[EntityDescription]) -> tuple[str, ...]:
    points = tuple(entity.point for entity in entities)
    powers = sum(1 for entity in entities if entity.unit in _POWER_UNITS)
    return points + (SUM_POWER,) if powers >= 2 else points


def effective_display(
    entities: Sequence[EntityDescription],
    defaults: Sequence[str],
    chosen: Sequence[str] | None,
) -> EffectiveDisplay:
    """The user's choice (even an empty one) wins; else the plugin's defaults; else the basic
    rule. Entries the device does not offer (any more) are skipped. `defaults` of the result is
    what applies without a choice, so that a page can show it before the choice is dropped."""
    available = _available(entities)
    known = set(available)
    default = tuple(t for t in defaults if t in known) or basic_display(entities)
    if chosen is not None:
        chosen_known = tuple(t for t in chosen if t in known)
        return EffectiveDisplay(chosen_known, "config", available, default)
    return EffectiveDisplay(default, "plugin", available, default)
