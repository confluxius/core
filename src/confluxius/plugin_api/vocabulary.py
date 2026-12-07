"""Shared entity vocabulary: the types every plugin and the core agree on."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

NONE = "none"


class EntityType(StrEnum):
    SENSOR = "sensor"
    NUMBER = "number"
    SWITCH = "switch"
    SELECT = "select"
    BUTTON = "button"
    TEXT = "text"


class Quality(StrEnum):
    VALID = "valid"
    STALE = "stale"
    IMPLAUSIBLE = "implausible"
    UNAVAILABLE = "unavailable"


class Flag(StrEnum):
    TIME_UNCERTAIN = "time_uncertain"
    PENDING = "pending"
    RESTORED = "restored"
    SUBSTITUTED = "substituted"  # computed with a replacement, or with an input left out


@dataclass(frozen=True, slots=True, kw_only=True)
class EntityDescription:
    point: str
    name: str
    entity_type: EntityType
    measurement_class: str
    unit: str | None
    value_behavior: str = "measurement"
    sign_convention: str = NONE
    role: str = NONE
    source_rank: int = 1  # 1 is the best; must be >= 1
    # values for placeholders of the name text, e.g. {"channel": "2"}; a mapping is accepted and
    # stored as sorted pairs, so that the description stays hashable
    name_params: tuple[tuple[str, str], ...] | Mapping[str, str] = ()

    def __post_init__(self) -> None:
        pairs = (
            self.name_params.items() if isinstance(self.name_params, Mapping) else self.name_params
        )
        object.__setattr__(self, "name_params", tuple(sorted((str(k), str(v)) for k, v in pairs)))

    @property
    def name_params_map(self) -> dict[str, str]:
        return dict(self.name_params)
