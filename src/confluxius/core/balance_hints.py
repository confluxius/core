"""What has to be said about the numbers of an energy view: what is missing, what cannot be
true, and what is only roughly known. Codes with values, the texts are the interface's."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from confluxius.core.balance import (
    REQUIRED,
    Assignment,
    BalancePeriod,
    BalanceView,
    Quantity,
)

ZERO = Decimal(0)
BASE_TOLERANCE = Decimal("0.1")  # two instruments never agree exactly
COARSE_SHARE = Decimal("0.1")  # a tolerance of this share of an amount makes its rates rough
IMPLAUSIBLE = frozenset({"export_exceeds", "negative_house"})


@dataclass(frozen=True, slots=True)
class Hint:
    code: str
    params: dict[str, str] = field(default_factory=dict)


def _text(value: Decimal) -> str:
    return f"{value.normalize():f}"


def hints_of(view: BalanceView, assignment: Assignment, *, located: bool) -> list[Hint]:
    """The hints of a view, the most important first."""
    without = [q for q in REQUIRED if q in assignment.missing or q in view.gone]
    found = [Hint("missing_role", {"quantity": q}) for q in without]
    total = view.total
    if total is None:
        return found
    found += [
        Hint("not_measured_then", {"quantity": q})
        for q in REQUIRED
        if q not in without and total.values[q].status == "not_assigned"
    ]
    if view.compared:
        found += _doubts(view)
    return [*found, *_gaps(total, located=located)]


def plausible(hints: Sequence[Hint]) -> bool:
    """False if own use and autarky must not be shown."""
    return not any(hint.code in IMPLAUSIBLE for hint in hints)


def _doubts(view: BalanceView) -> list[Hint]:
    """More fed in than there was, a consumption below zero, meters too coarse for the amount."""
    sums = view.compared
    coarse = sum(s.whole_kwh and s.source.quantity in sums for s in view.shares)
    tolerance = coarse + BASE_TOLERANCE
    available = sums["pv_production"] + sums.get("battery_discharge", ZERO)
    house = sums["house_consumption"]
    found: list[Hint] = []
    if sums["grid_export"] - available > tolerance:
        params = {
            "export": _text(sums["grid_export"]),
            "available": _text(available),
            "tolerance": _text(tolerance),
        }
        found.append(Hint("export_exceeds", params))
    elif house < -tolerance:
        params = {"house": _text(house), "tolerance": _text(tolerance)}
        found.append(Hint("negative_house", params))
    amounts = [v for v in (sums["pv_production"], house) if v > 0]
    if any(coarse >= COARSE_SHARE * v for v in amounts) and coarse:
        found.append(Hint("coarse_meter"))
    return found


def _gaps(total: BalancePeriod, *, located: bool) -> list[Hint]:
    """Hours without values. Without a place the nights of an inverter look like gaps, so the
    production, and a consumption calculated from it, only leads to a hint about the place."""
    production = total.values["pv_production"]
    others = [v for q, v in total.values.items() if q != "pv_production" and v.origin == "measured"]
    counted = [production, *others] if located else others
    found: list[Hint] = []
    if not located and production.missing_hours:
        found.append(Hint("location_missing"))
    missing = max(v.missing_hours for v in counted)
    if missing:
        found.append(Hint("missing_hours", {"hours": str(missing)}))
    late = max(_late(v) for v in counted)
    if late:
        found.append(Hint("catch_up", {"hours": str(late)}))
    return found


def _late(quantity: Quantity) -> int:
    return len(quantity.catch_up_hours)
