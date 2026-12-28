"""What the energy page shows of one local day, month or year."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from confluxius.core.balance import BalanceView
from confluxius.core.balance_hints import Hint


@dataclass(frozen=True, slots=True)
class EnergyView:
    span: str
    day: str  # the first local day of the view
    zone: str
    start: datetime
    until: datetime  # what is counted ends here: the last full hour, or the end of the view
    first_day: str | None  # the first local day with data
    view: BalanceView
    curve: dict[str, list[Decimal | None]] | None
    hints: list[Hint]
