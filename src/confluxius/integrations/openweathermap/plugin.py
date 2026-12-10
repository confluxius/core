"""OpenWeatherMap: the 5-day forecast (3-hour steps) as series.

One request per round to `/data/2.5/forecast`; every quantity becomes a series
`<instance>/<name>` with the resolution of three hours. The API key is a secret setting and
never reaches a log, an error code or a series."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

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
    Secret,
    SeriesPoint,
    ServiceIntegration,
    Setup,
)

PATH = "/data/2.5/forecast"
DEVICE_KEY = "weather"
STEP = timedelta(hours=3)
RETRY_SECONDS = 300.0  # after a failed round; a shorter pause than the interval
MAX_RETRY_AFTER = 3600.0  # a longer `Retry-After` of the server counts as an hour
HUNDRED = Decimal(100)
MAX_VALUE = Decimal(10**6)  # no weather quantity comes near; keeps the stored text short
MAX_PLACE = 100

# series name -> (unit, where the value is, factor)
QUANTITIES: dict[str, tuple[str, tuple[str, ...], Decimal | None]] = {
    "temperature": ("°C", ("main", "temp"), None),
    "humidity": ("%", ("main", "humidity"), None),
    "clouds": ("%", ("clouds", "all"), None),
    "wind_speed": ("m/s", ("wind", "speed"), None),
    "precipitation_probability": ("%", ("pop",), HUNDRED),  # the API gives 0 to 1
}
# series name -> measurement class of the entity (only the temperature has a class of its own)
_CLASSES = {"temperature": "temperature"}


class BadResponse(Exception):
    """The answer is not a forecast document; the text is the error code."""


@dataclass(frozen=True, slots=True)
class Forecast:
    place: str
    series: dict[str, list[SeriesPoint]]


def _number(entry: Mapping[str, object], path: tuple[str, ...]) -> Decimal | None:
    value: object = entry
    for step in path:
        if not isinstance(value, Mapping) or step not in value:
            return None
        value = value[step]
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None  # a string is no number here, whatever it looks like
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and abs(number) < MAX_VALUE else None


def _plain(value: object) -> str:
    """A coordinate as plain decimal text (never `1e-05`)."""
    return format(Decimal(str(value)).normalize(), "f")


def _next_boundary(now: datetime) -> datetime:
    """The next full 3 hours UTC after `now`."""
    step = int(STEP.total_seconds())
    return datetime.fromtimestamp((int(now.timestamp()) // step + 1) * step, UTC)


def failure_pause(streak: int, interval: float, retry_after: float | None) -> float:
    """The pause after the `streak`-th failed round in a row: five minutes, doubled each time,
    never longer than the interval; at least as long as the server asked with `Retry-After`."""
    backoff = min(RETRY_SECONDS * 2 ** max(0, min(streak - 1, 16)), interval)
    return max(backoff, retry_after or 0.0)


def _retry_after(response: object) -> float | None:
    """The `Retry-After` seconds of an answer (a whole number from 1; more than an hour counts
    as an hour), else None. A date instead of seconds is not read."""
    text = getattr(response, "header", lambda _name: None)("retry-after")
    if not isinstance(text, str) or not text.isascii() or not text.isdigit():
        return None
    seconds = int(text)
    return float(min(seconds, MAX_RETRY_AFTER)) if seconds >= 1 else None


def _period_of(entry: object, previous: int) -> tuple[int, datetime]:
    """The start of an entry as a stamp and as a time; `invalid_response` unless it is on a
    3-hour boundary after the `previous` stamp."""
    stamp = entry.get("dt") if isinstance(entry, Mapping) else None
    if isinstance(stamp, bool) or not isinstance(stamp, int) or stamp % int(STEP.total_seconds()):
        raise BadResponse("invalid_response")
    if stamp <= previous:
        raise BadResponse("invalid_response")  # the times must rise strictly
    try:
        return stamp, datetime.fromtimestamp(stamp, UTC)
    except (OverflowError, OSError, ValueError):
        raise BadResponse("invalid_response") from None


def _add_values(series: dict[str, list[SeriesPoint]], entry: Mapping, start: datetime) -> None:
    """The values of one entry, each to its series; a missing one is left out."""
    for name, (_unit, path, factor) in QUANTITIES.items():
        value = _number(entry, path)
        if value is not None:
            series[name].append(
                SeriesPoint(start, (value * factor).normalize() if factor else value)
            )


def parse_forecast(document: object, now: datetime, horizon: timedelta) -> Forecast:
    """The points of a forecast document that are still current (a 3-hour period counts until
    it is over) and start before `now + horizon`. A point without a value is left out of that
    series; a document without any usable entry is `BadResponse`."""
    if not isinstance(document, Mapping) or not isinstance(document.get("list"), list):
        raise BadResponse("invalid_response")
    series: dict[str, list[SeriesPoint]] = {name: [] for name in QUANTITIES}
    seen = 0
    previous = 0
    for entry in document["list"]:
        previous, start = _period_of(entry, previous)
        if start + STEP <= now or start >= now + horizon:
            continue
        seen += 1
        _add_values(series, entry, start)
    if not seen:
        raise BadResponse("no_forecast_points")
    city = document.get("city")
    place = city.get("name", "") if isinstance(city, Mapping) else ""
    if not isinstance(place, str):
        place = ""
    return Forecast("".join(c for c in place if c.isprintable())[:MAX_PLACE], series)


class OpenWeatherMap(ServiceIntegration):
    # One fixed counterpart, so the wizard asks no connection question. The wizard's `test`
    # step is the core probe: it starts the instance in a throwaway platform and reads
    # `describe()` while the first fetch runs. `fetched` means the key and the place work,
    # `last_error` (`unauthorized`, `location_not_found`, ...) says why not.
    wizard = Setup(
        Attachment(
            kinds=("network",),
            adapter="http",
            tls="required",
            presets=(
                Preset(
                    key="openweathermap",
                    label_key="preset.openweathermap",
                    host="api.openweathermap.org",
                    port=443,
                    tls=True,
                ),
            ),
        ),
        ("form:main", "test", "name"),
    )
    form = Form(
        steps=(
            FormStep(
                key="main",
                title_key="form.main.title",
                fields=(
                    "appid",
                    "location_id",
                    "latitude",
                    "longitude",
                    "interval_hours",
                    "horizon_hours",
                ),
            ),
        )
    )

    settings_schema = Field(
        kind="object",
        fields={
            "location_id": Field(
                kind="string",
                default="",
                pattern=r"[0-9]{0,10}",
                label_key="settings.location_id.label",
                help_key="settings.location_id.help",
            ),
            "latitude": Field(
                kind="number",
                minimum=-90,
                maximum=90,
                label_key="settings.latitude.label",
                help_key="settings.latitude.help",
                visible_when={"location_id": ""},
            ),
            "longitude": Field(
                kind="number",
                minimum=-180,
                maximum=180,
                label_key="settings.longitude.label",
                help_key="settings.longitude.help",
                visible_when={"location_id": ""},
            ),
            "appid": Field(
                kind="string",
                required=True,
                secret=True,
                label_key="settings.appid.label",
                help_key="settings.appid.help",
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
                maximum=120,
                default=24,
                label_key="settings.horizon_hours.label",
                help_key="settings.horizon_hours.help",
            ),
        },
    )

    async def setup(self, context: PluginContext) -> None:
        self.context = context
        settings = context.settings
        key = settings["appid"]
        self.query: dict[str, str] = {
            "units": "metric",
            "appid": key.reveal() if isinstance(key, Secret) else str(key),
        }
        location = str(settings.get("location_id") or "")
        latitude, longitude = settings.get("latitude"), settings.get("longitude")
        if location:
            self.query["id"] = location
        elif latitude is not None and longitude is not None:
            self.query["lat"], self.query["lon"] = _plain(latitude), _plain(longitude)
        elif latitude is None and longitude is None and context.location is not None:
            site = context.location  # a half-set own place never falls back to the site
            self.query["lat"], self.query["lon"] = _plain(site.latitude), _plain(site.longitude)
        else:
            raise PluginError("location_required")
        if not self.query["appid"]:
            raise PluginError("appid_required")
        self.interval = float(settings["interval_hours"]) * 3600.0
        self.horizon = timedelta(hours=float(settings["horizon_hours"]))
        self.place = ""
        self._last_error: str | None = None  # the code of the last failed round, for the wizard
        self._fetched_ok = False  # a request worked at least once (the wizard test looks at it)
        self._forecast: Forecast | None = None  # the last good one, kept for the grid boundaries
        self._fetched_at: float | None = None  # monotonic seconds of the last good fetch
        self._counters = {"requests": 0, "published": 0, "unchanged": 0, "errors": 0}
        self._reported: set[str] = set()
        self._streak = 0  # failed rounds in a row
        self._retry_after: float | None = None  # seconds the server asked us to wait
        # registered even if the first fetch fails: the device exists, its values wait
        context.register_device(
            Discovery(
                device_key=DEVICE_KEY,
                name="Wetter",
                manufacturer="OpenWeatherMap",
                model="Forecast 2.5",
                entities=tuple(
                    EntityDescription(
                        point=name,
                        name=f"openweathermap.point.{name}",
                        entity_type=EntityType.SENSOR,
                        measurement_class=_CLASSES.get(name, "other"),
                        unit=unit,
                    )
                    for name, (unit, _path, _factor) in QUANTITIES.items()
                ),
                push_interval_seconds=STEP.total_seconds() + 600,
            )
        )

    def display_defaults(self, entities: Sequence[EntityDescription]) -> tuple[str, ...]:
        return ("temperature",) if any(e.point == "temperature" for e in entities) else ()

    def describe(self) -> Mapping[str, object]:
        return {
            "place": self.place,
            "last_error": self._last_error,
            "fetched": self._fetched_ok,
        }

    def counters(self) -> Mapping[str, int]:
        return dict(self._counters)

    async def run(self) -> None:
        """Fetch when due; between fetches publish the value of "now" at every 3-hour grid
        boundary from the remembered forecast. A failure of `publish` ends the loop."""
        context = self.context
        due = context.monotonic()  # the pauses and the age run on the monotonic clock: a jump of
        while True:  # the wall clock (a Pi without RTC) must neither delay nor stale the forecast
            if context.monotonic() >= due:
                failed = await self._round()
                pause = (
                    failure_pause(self._streak, self.interval, self._retry_after)
                    if failed
                    else self.interval
                )
                due = context.monotonic() + pause
            self._publish_now()
            boundary = _next_boundary(context.utc_now())  # the wall clock only picks the period
            wait = (boundary - context.utc_now()).total_seconds()
            await context.sleep(min(due - context.monotonic(), wait))

    def _publish_now(self) -> None:
        """The value of the 3-hour period that contains now, for each quantity that has one;
        else that of the next slot, if it starts within 3 hours (the real API lists the next
        slot first, never the running one). Silent once the last good fetch is `2 x interval` old (a stale forecast is no news)."""
        forecast, fetched = self._forecast, self._fetched_at
        now = self.context.utc_now()
        if forecast is None or fetched is None:
            return
        if self.context.monotonic() - fetched >= 2 * self.interval:
            return
        starts = {p.start for points in forecast.series.values() for p in points}
        running = [s for s in starts if s <= now < s + STEP]
        ahead = sorted(s for s in starts if now < s <= now + STEP)
        candidates = running or ahead
        if not candidates:
            return
        slot = candidates[0]
        # one slot for all quantities: a value missing in it stays unpublished
        for name, points in forecast.series.items():
            for point in points:
                if point.start == slot:
                    self.context.publish(DEVICE_KEY, name, point.value, measured_at=now)

    async def _round(self) -> bool:
        """Fetch and publish once; True if something went wrong (the code is logged once)."""
        try:
            forecast = await self._fetch()
            self._fetched_ok = True
            await self._publish(forecast)
            self._forecast, self._fetched_at = forecast, self.context.monotonic()
        except (BadResponse, CommunicationError, PluginError) as error:
            code = error.args[0] if isinstance(error, BadResponse) else error.code
            self._last_error = code
            self._streak += 1
            self._counters["errors"] += 1
            if code not in self._reported:
                self._reported.add(code)
                self.context.log.warning("openweathermap failed: %s", code)
            else:
                self.context.log.debug("openweathermap failed: %s", code)
            return True
        self._last_error = None
        self._streak = 0
        self._reported.clear()  # a later failure is news again
        return False

    async def _fetch(self) -> Forecast:
        self._counters["requests"] += 1
        self._retry_after = None
        async with self.context.connection().transaction(Priority.SCHEDULED) as http:
            response = await http.get(PATH, query=self.query)
        if response.status in (429, 503):
            self._retry_after = _retry_after(response)
        if response.status == 401:
            raise BadResponse("unauthorized")
        if response.status == 404:
            raise BadResponse("location_not_found")
        if response.status != 200:
            raise BadResponse(f"status_{response.status}")
        try:
            document = response.json()
        except (ValueError, RecursionError):  # nested too deeply is not a forecast either
            raise BadResponse("invalid_response") from None
        forecast = parse_forecast(document, self.context.utc_now(), self.horizon)
        self.place = forecast.place
        return forecast

    async def _publish(self, forecast: Forecast) -> None:
        for name, (unit, _path, _factor) in QUANTITIES.items():
            points = forecast.series[name]
            if not points:
                continue
            result = await self.context.publish_series(name, points, resolution=STEP, unit=unit)
            self._counters["published" if result.created else "unchanged"] += 1
