"""Protocol-neutral telegram data shared by the SML and D0 parsers."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class ObisValue:
    code: str  # "1-0:1.8.0*255" (form A-B:C.D.E*F)
    value: Decimal | str  # number = int * 10**scaler; text (octet string as hex) for identifiers
    unit: int | None  # DLMS unit code (30 Wh, 27 W, 35 V, 33 A, 44 Hz, 8 deg)
    scaler: int
    # D0: the number and unit as the meter wrote them; the value is in the base unit
    sent: str = field(default="", compare=False)


@dataclass(frozen=True, slots=True)
class Telegram:
    format: str  # "sml" or "d0"
    server_id: str  # SML: hex of the server id; D0: identification, else the ident line
    ident: str = ""  # D0: ident line without "/"; SML: empty
    values: tuple[ObisValue, ...] = ()
    real_id: bool = True  # False: D0 telegram without a meter number, server_id is the ident line
