"""Evaluation of the condition of an automation with three values (Automationen 2a).

`True` and `False` are what they say, `None` is "unknown" (a value is missing or of the wrong
kind, or the sun cannot be computed without a location). `all` is false as soon as one item is
false, `any` is true as soon as one item is true, `not` keeps unknown; otherwise unknown
stays unknown.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Protocol

from confluxius.core.automation_rules import (
    All,
    AnyOf,
    Not,
    Scalar,
    SunIs,
    TimeBetween,
    ValueCond,
)


class EvalContext(Protocol):
    def value(self, entity_id: str) -> Scalar | None:
        """The current value of an entity, or None if there is none."""

    def local_now(self) -> datetime:
        """The time in the local time zone."""

    def is_night(self) -> bool | None:
        """Whether it is night now; None without a location."""


def compare(
    value: Scalar | None, above: Decimal | None, below: Decimal | None, equals: Scalar | None
) -> bool | None:
    """One threshold against one value; also used for the value triggers."""
    if value is None:
        return None
    if equals is not None:
        if type(value) is not type(equals):
            return None  # a number against a text (or back) is unknown, not "no"
        return value == equals
    if not isinstance(value, Decimal):
        return None
    if above is not None:
        return value > above
    return below is not None and value < below


def _between(node: TimeBetween, now: datetime) -> bool:
    moment = now.time().replace(second=0, microsecond=0)
    if node.start == node.end:
        return True
    if node.start < node.end:
        return node.start <= moment < node.end
    return moment >= node.start or moment < node.end


def evaluate(node: object | None, ctx: EvalContext) -> bool | None:
    """The truth of a condition; no condition is true."""
    if node is None:
        return True
    if isinstance(node, ValueCond):
        return compare(ctx.value(node.entity), node.above, node.below, node.equals)
    if isinstance(node, TimeBetween):
        return _between(node, ctx.local_now())
    if isinstance(node, SunIs):
        night = ctx.is_night()
        return None if night is None else night == node.night
    if isinstance(node, Not):
        inner = evaluate(node.item, ctx)
        return None if inner is None else not inner
    if isinstance(node, (All, AnyOf)):
        return _combined(node, ctx)
    return None


def _combined(node: All | AnyOf, ctx: EvalContext) -> bool | None:
    """All or any of the items; an unknown item leaves the result unknown unless another
    item settles it."""
    decisive = isinstance(node, AnyOf)  # the value that settles the result at once
    unknown = False
    for item in node.items:
        result = evaluate(item, ctx)
        if result is None:
            unknown = True
        elif result is decisive:
            return decisive
    return None if unknown else not decisive
