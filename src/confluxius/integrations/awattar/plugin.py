"""aWATTar: the electricity exchange price of the next hours as a series.

One request per round to `/v1/marketdata`; the hourly prices (Eur/MWh, net) become the series
`<instance>/price` in ct/kWh, plus the net surcharge of the user (which may be negative),
and on that sum the VAT the user entered."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from decimal import Decimal, InvalidOperation
from functools import cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from confluxius.plugin_api import (
    Attachment,
    CommunicationError,
    Discovery,
    EntityDescription,
    EntityType,
    Field,
    Form,
    FormStep,
    PluginContext,
    PluginError,
    Preset,
    Priority,
    SeriesPoint,
    ServiceIntegration,
    Setup,
)

PATH = "/v1/marketdata"
STEP = timedelta(hours=1)
UNIT = "ct/kWh"
SERIES = "price"
DEVICE_KEY = "prices"
POINTS = ("price_now", "price_next", "price_min", "price_max")
RETRY_SECONDS = 300.0  # the least pause after a failed round
RETRY_CAP = 900.0  # a failed round is asked again after the interval, at most this long
WINDOW = (13, 16)  # local hours in which the prices of the next day appear (about 14:00)
WINDOW_STEP = 1800.0
WINDOW_TRIES = 6  # extra tries per local day while the next day's prices are missing
MAX_ENTRIES = 200
MAX_PRICE = Decimal(10**6)  # Eur/MWh; the exchange limits are far below, keeps the text short
MAX_RETRY_AFTER = 3600
_STEP_MS = 3_600_000
_TEN = Decimal(10)
_HUNDRED = Decimal(100)


class BadResponse(Exception):
    """The answer is not a price list; the text is the error code."""


def _milliseconds(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value % _STEP_MS:
        return None
    return value


def _price(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None  # a string is no number here, whatever it looks like
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and abs(number) < MAX_PRICE else None


def _hour_of(entry: object, previous: int | None) -> tuple[int, datetime]:
    """The start of an entry in milliseconds and as a time; `invalid_response` unless it is
    one full hour in Eur/MWh after the `previous` start."""
    if not isinstance(entry, Mapping):
        raise BadResponse("invalid_response")
    start_ms = _milliseconds(entry.get("start_timestamp"))
    end_ms = _milliseconds(entry.get("end_timestamp"))
    if (
        start_ms is None
        or end_ms != start_ms + _STEP_MS
        or entry.get("unit") != "Eur/MWh"
        or (previous is not None and start_ms <= previous)
    ):
        raise BadResponse("invalid_response")
    try:
        return start_ms, datetime.fromtimestamp(start_ms / 1000, UTC)
    except (OverflowError, OSError, ValueError):
        raise BadResponse("invalid_response") from None


def parse_prices(
    document: object, surcharge: Decimal, vat_percent: Decimal = Decimal(0)
) -> list[SeriesPoint]:
    """The hourly prices of a market data document in ct/kWh plus `surcharge`, the sum raised
    by `vat_percent`, rising by start. An entry without a usable number is left out (no
    stand-in); an entry that is not exactly one full hour in Eur/MWh makes the document
    `invalid_response`; a document without any usable entry is `no_prices`."""
    data = document.get("data") if isinstance(document, Mapping) else None
    if not isinstance(data, list) or len(data) > MAX_ENTRIES:
        raise BadResponse("invalid_response")
    # no factor of one: a "0.0" would change how the number reads (31.076 -> 31.0760)
    factor = 1 + vat_percent / _HUNDRED if vat_percent else None
    points: list[SeriesPoint] = []
    previous = None
    for entry in data:
        previous, start = _hour_of(entry, previous)
        price = _price(entry.get("marketprice"))
        if price is not None:
            value = price / _TEN + surcharge
            points.append(SeriesPoint(start, value if factor is None else value * factor))
    if not points:
        raise BadResponse("no_prices")
    return points


@cache
def _zone() -> tzinfo:
    """The time zone of the exchange (Germany and Austria alike); without a zone database
    (a bare Windows) the winter time is used."""
    try:
        return ZoneInfo("Europe/Berlin")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=1))


def next_fetch_wait(
    *,
    now_utc: datetime,
    interval: float,
    failed: bool,
    complete: bool,
    retries_today: int,
    retry_after: float | None,
) -> tuple[float, bool]:
    """Seconds until the next fetch, and whether it counts as an extra try of the day.

    After a failure: a quarter of an hour (`RETRY_SECONDS` at least, and as long as the server
    asked with `Retry-After`). Else the interval, except: before the window the fetch is due at
    its start, and inside the window (13:00 to 16:00 local time) an answer that does not yet
    cover the next day is asked again every half hour, `WINDOW_TRIES` times a day."""
    if failed:
        wait = max(RETRY_SECONDS, min(interval, RETRY_CAP))
        return max(wait, retry_after or 0.0), False
    local = now_utc.astimezone(_zone())
    if WINDOW[0] <= local.hour < WINDOW[1]:
        if not complete and retries_today < WINDOW_TRIES:
            return WINDOW_STEP, True
        return interval, False
    if local.hour < WINDOW[0]:
        start = local.replace(hour=WINDOW[0], minute=0, second=0, microsecond=0)
        return max(1.0, min(interval, (start - local).total_seconds())), False
    return interval, False


def _retry_after(response: object) -> float | None:
    """The `Retry-After` seconds of an answer (a whole number from 1; more than an hour counts
    as an hour), else None."""
    text = getattr(response, "header", lambda _name: None)("retry-after")
    if not isinstance(text, str) or not text.isascii() or not text.isdigit():
        return None
    seconds = int(text)
    return float(min(seconds, MAX_RETRY_AFTER)) if seconds >= 1 else None


class Awattar(ServiceIntegration):
    wizard = Setup(
        Attachment(
            kinds=("network",),
            adapter="http",
            tls="required",
            presets=(
                Preset(
                    key="de",
                    label_key="preset.de",
                    host="api.awattar.de",
                    port=443,
                    tls=True,
                ),
                Preset(
                    key="at",
                    label_key="preset.at",
                    host="api.awattar.at",
                    port=443,
                    tls=True,
                ),
            ),
        ),
        ("connection", "form:main", "test", "name"),
    )
    form = Form(
        steps=(
            FormStep(
                key="main",
                title_key="form.main.title",
                fields=("surcharge_ct", "vat_percent", "interval_hours", "horizon_hours"),
            ),
        )
    )

    settings_schema = Field(
        kind="object",
        fields={
            "surcharge_ct": Field(
                kind="number",
                minimum=-100,
                maximum=100,
                default=0,
                label_key="settings.surcharge_ct.label",
                help_key="settings.surcharge_ct.help",
            ),
            "vat_percent": Field(
                kind="number",
                minimum=0,
                maximum=100,
                default=0,
                label_key="settings.vat_percent.label",
                help_key="settings.vat_percent.help",
            ),
            "interval_hours": Field(
                kind="number",
                minimum=1,
                maximum=24,
                default=6,
                label_key="settings.interval_hours.label",
                help_key="settings.interval_hours.help",
            ),
            "horizon_hours": Field(
                kind="number",
                minimum=3,
                maximum=48,
                default=24,
                label_key="settings.horizon_hours.label",
                help_key="settings.horizon_hours.help",
            ),
        },
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context
        settings = context.settings
        self.surcharge = Decimal(str(settings["surcharge_ct"]))
        self.vat_percent = Decimal(str(settings["vat_percent"]))
        self.interval = float(settings["interval_hours"]) * 3600.0
        self.horizon = timedelta(hours=float(settings["horizon_hours"]))
        self._last_error: str | None = None  # the code of the last failed round, for the wizard
        self._fetched_ok = False  # a request worked at least once (the wizard test looks at it)
        self._prices: list[SeriesPoint] = []  # the last good list
        self._retry_after: float | None = None  # seconds the server asked us to wait
        self._counters = {"requests": 0, "published": 0, "unchanged": 0, "errors": 0}
        self._reported: set[str] = set()
        self._fetched_at: float | None = None  # monotonic seconds of the last good fetch
        self._asked_end: datetime | None = None  # the end of the period the last fetch asked for
        # registered even if the first fetch fails: the device exists, its values wait
        context.register_device(
            Discovery(
                device_key=DEVICE_KEY,
                name="Strompreis",
                manufacturer="aWATTar",
                model="Marketdata v1",
                entities=tuple(
                    EntityDescription(
                        point=point,
                        name=f"awattar.point.{point}",
                        entity_type=EntityType.SENSOR,
                        measurement_class="price",
                        unit=UNIT,
                    )
                    for point in POINTS
                ),
                push_interval_seconds=STEP.total_seconds() + 600,
            )
        )

    def display_defaults(self, entities: Sequence[EntityDescription]) -> tuple[str, ...]:
        shown = {e.point for e in entities}
        return tuple(p for p in ("price_now", "price_next") if p in shown)

    def describe(self) -> Mapping[str, object]:
        return {
            "fetched": self._fetched_ok,
            "last_error": self._last_error,
            "prices": len(self._prices),
        }

    def counters(self) -> Mapping[str, int]:
        return dict(self._counters)

    async def run(self) -> None:
        """Fetch when due (see `next_fetch_wait`); at every full hour publish the values of
        "now" from the remembered list. A failure of `publish` ends the loop."""
        context = self.context
        due = context.monotonic()  # pauses and age run on the monotonic clock: a jump of the
        day: date | None = None  # wall clock (a Pi without RTC) must neither delay nor stale
        tries = 0
        while True:
            if context.monotonic() >= due:
                failed = await self._round()
                now = context.utc_now()
                today = now.astimezone(_zone()).date()
                if today != day:
                    day, tries = today, 0
                wait, counted = next_fetch_wait(
                    now_utc=now,
                    interval=self.interval,
                    failed=failed,
                    complete=self._complete(now),
                    retries_today=tries,
                    retry_after=self._retry_after,
                )
                tries += counted
                due = context.monotonic() + wait
            self._publish_now()
            now = context.utc_now()
            hour = now.replace(minute=0, second=0, microsecond=0) + STEP
            await context.sleep(min(due - context.monotonic(), (hour - now).total_seconds()))

    def _complete(self, now: datetime) -> bool:
        """The last good list reaches to the end asked for or to the end of the next day."""
        if not self._prices or self._asked_end is None:
            return False
        local = now.astimezone(_zone())
        day_after_next = datetime.combine(local.date() + timedelta(days=2), time(), _zone())
        return self._prices[-1].start + STEP >= min(self._asked_end, day_after_next)

    def _publish_now(self) -> None:
        """Now, the next hour, and the lowest and highest price of the hours still to come.
        Silent once the last good fetch is `2 x interval` old (a stale price is no news); an
        hour the list does not contain gets no value."""
        fetched = self._fetched_at
        if not self._prices or fetched is None:
            return
        if self.context.monotonic() - fetched >= 2 * self.interval:
            return
        now = self.context.utc_now()
        hour = now.replace(minute=0, second=0, microsecond=0)
        by_start = {p.start: p.value for p in self._prices}
        values = {
            "price_now": by_start.get(hour),
            "price_next": by_start.get(hour + STEP),
        }
        coming = [p.value for p in self._prices if p.start + STEP > now]
        if coming:
            values["price_min"], values["price_max"] = min(coming), max(coming)
        for point, value in values.items():
            if value is not None:
                self.context.publish(DEVICE_KEY, point, value, measured_at=now)

    async def _round(self) -> bool:
        """Fetch and publish once; True if something went wrong (the code is logged once)."""
        try:
            prices = await self._fetch()
            self._fetched_ok = True
            result = await self.context.publish_series(SERIES, prices, resolution=STEP, unit=UNIT)
            self._counters["published" if result.created else "unchanged"] += 1
            self._prices = prices
            self._fetched_at = self.context.monotonic()
        except (BadResponse, CommunicationError, PluginError) as error:
            code = error.args[0] if isinstance(error, BadResponse) else error.code
            self._last_error = code
            self._counters["errors"] += 1
            if code not in self._reported:
                self._reported.add(code)
                self.context.log.warning("awattar failed: %s", code)
            else:
                self.context.log.debug("awattar failed: %s", code)
            return True
        self._last_error = None
        self._retry_after = None
        self._reported.clear()  # a later failure is news again
        return False

    async def _fetch(self) -> list[SeriesPoint]:
        self._counters["requests"] += 1
        self._retry_after = None
        now = self.context.utc_now()
        start = now.replace(minute=0, second=0, microsecond=0)
        end = start + self.horizon
        self._asked_end = end
        query = {
            "start": str(int(start.timestamp()) * 1000),
            "end": str(int(end.timestamp()) * 1000),
        }
        async with self.context.connection().transaction(Priority.SCHEDULED) as http:
            response = await http.get(PATH, query=query)
        if response.status == 429:
            self._retry_after = _retry_after(response)
            raise BadResponse("rate_limited")
        if response.status != 200:
            raise BadResponse(f"status_{response.status}")
        try:
            document = response.json()
        except (ValueError, RecursionError):  # nested too deeply is not a price list either
            raise BadResponse("invalid_response") from None
        return parse_prices(document, self.surcharge, self.vat_percent)
