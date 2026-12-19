"""Forecast.Solar: the PV forecast of up to four planes, summed, as a series and four values.

One request per plane and round to `api.forecast.solar` (the public API answers one plane per
call); only when every plane answered is the sum published (a half sum would look like a dull
day). The hours become the series `<instance>/power` in W, today and tomorrow. An own API key
of a paid account is optional; it stands in the path, so no path ever reaches a log, an error
code or `describe()`."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from confluxius.integrations.forecast_solar.estimate import (
    BadResponse,
    Estimate,
    combine,
    compass_to_api,
    day_energy,
    hour_value,
    parse_estimate,
    remaining_today,
    series_points,
)
from confluxius.plugin_api import (
    Attachment,
    CommunicationError,
    Discovery,
    EntityDescription,
    EntityType,
    Field,
    Form,
    FormStep,
    HttpResponse,
    PluginContext,
    PluginError,
    Preset,
    Priority,
    Secret,
    ServiceIntegration,
    Setup,
)

HOST = "api.forecast.solar"
DEVICE_KEY = "forecast"
PLANES = 4
POINTS = ("power_now", "energy_today", "energy_today_remaining", "energy_tomorrow")
_UNITS = {"power_now": "W"}  # the others are kWh
_CLASSES = {"power_now": "power"}  # the others are energy
SERIES = "power"
STEP = timedelta(hours=1)
RETRY_SECONDS = 300.0  # the first pause after a failed round
RATE_LIMIT_DEFAULT = 3600.0  # after a 429 without a readable time: wait the hour
RATE_LIMIT_MIN = 900.0
RATE_LIMIT_MAX = 7200.0
MAX_RETRY_AFTER = 3600.0
JITTER_MAX = 900.0  # the service asks for a random delay of 0 to 900 s
_KWH = Decimal("0.001")


@dataclass(frozen=True, slots=True)
class Plane:
    declination: int  # 0 flat ... 90 upright
    azimuth: int  # as Forecast.Solar counts: -90 east, 0 south, 90 west
    kwp: Decimal


def _plain(value: object) -> str:
    """A number as plain decimal text (never `1e-05`, no trailing zeros)."""
    return format(Decimal(str(value)).normalize(), "f")


def estimate_path(latitude: Decimal, longitude: Decimal, plane: Plane, key: str) -> str:
    tail = "/".join(
        (
            "estimate",
            _plain(latitude),
            _plain(longitude),
            str(plane.declination),
            str(plane.azimuth),
            _plain(plane.kwp),
        )
    )
    return f"/{key}/{tail}" if key else f"/{tail}"


def failure_pause(streak: int, interval: float, floor: float | None) -> float:
    """The pause after the `streak`-th failed round in a row: five minutes, doubled each time,
    never longer than the interval; at least `floor` (what the answer asked for)."""
    backoff = min(RETRY_SECONDS * 2 ** max(0, min(streak - 1, 16)), interval)
    return max(backoff, floor or 0.0)


def next_round_wait(now: datetime, base: float, jitter: float) -> float:
    """Seconds to the next round: `base + jitter`, a minute later if that lands in minute :00,
    :15, :30 or :45 (the service asks to stay off them)."""
    wait = base + jitter
    if (now + timedelta(seconds=wait)).minute % 15 == 0:
        wait += 60.0
    return wait


def _next_hour(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(minute=0, second=0, microsecond=0) + STEP


def _kwh(wh: Decimal | None) -> Decimal | None:
    return None if wh is None else (wh / 1000).quantize(_KWH).normalize()


def _moment(text: object) -> datetime | None:
    """An ISO time with offset, else None (a time without offset is not read)."""
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _body_retry_at(response: HttpResponse) -> object:
    try:
        body = response.json()
    except (ValueError, RecursionError):
        return None
    message = body.get("message") if isinstance(body, Mapping) else None
    limit = message.get("ratelimit") if isinstance(message, Mapping) else None
    return limit.get("retry-at") if isinstance(limit, Mapping) else None


def retry_at_pause(response: HttpResponse, now: datetime) -> float:
    """Seconds until the time a 429 names (header `X-Ratelimit-Retry-At`, else the body, else
    `Retry-After`), within 15 minutes and 2 hours; an hour when nothing can be read."""
    moment = _moment(response.header("x-ratelimit-retry-at")) or _moment(_body_retry_at(response))
    if moment is not None:
        seconds = (moment - now).total_seconds()
    else:
        seconds = _retry_after(response) or RATE_LIMIT_DEFAULT
    return min(max(seconds, RATE_LIMIT_MIN), RATE_LIMIT_MAX)


def _retry_after(response: HttpResponse) -> float | None:
    """The `Retry-After` seconds of an answer (a whole number from 1, at most an hour)."""
    text = response.header("retry-after")
    if not isinstance(text, str) or not text.isascii() or not text.isdigit():
        return None
    seconds = int(text)
    return float(min(seconds, MAX_RETRY_AFTER)) if seconds >= 1 else None


def _entity(name: str, prefix: str = "", plane: int | None = None) -> EntityDescription:
    """One value of the device: of the sum, or with `plane` of one plane (`plane<n>_<name>`,
    one text with the plane number as placeholder)."""
    return EntityDescription(
        point=f"{prefix}{name}",
        name=f"forecast_solar.point.{'plane_' if plane else ''}{name}",
        entity_type=EntityType.SENSOR,
        measurement_class=_CLASSES.get(name, "energy"),
        unit=_UNITS.get(name, "kWh"),
        name_params={"plane": str(plane)} if plane else {},
    )


def _entities(planes: int) -> tuple[EntityDescription, ...]:
    """The four values of the sum, then, with two planes or more, the four of each plane."""
    entities = [_entity(name) for name in POINTS]
    if planes > 1:
        for number in range(1, planes + 1):
            entities += [_entity(name, f"plane{number}_", number) for name in POINTS]
    return tuple(entities)


def _values(estimate: Estimate, now: datetime) -> dict[str, Decimal | None]:
    """The four values of now of one estimate (the sum or one plane), by point name."""
    today = day_energy(estimate, now, 0)
    remaining = None if today is None else _kwh(remaining_today(estimate, now))
    return {
        "power_now": hour_value(estimate, now),
        "energy_today": _kwh(today),
        "energy_today_remaining": remaining,
        "energy_tomorrow": _kwh(day_energy(estimate, now, 1)),
    }


def _plane_fields(number: int) -> dict[str, Field]:
    prefix = f"plane{number}"
    shown = None if number == 1 else {prefix: True}
    fields: dict[str, Field] = {}
    if number > 1:
        fields[prefix] = Field(
            kind="boolean",
            default=False,
            label_key=f"settings.{prefix}.label",
            help_key="settings.plane.help",
            visible_when=None if number == 2 else {f"plane{number - 1}": True},
        )
    fields[f"{prefix}_declination"] = Field(
        kind="integer",
        minimum=0,
        maximum=90,
        default=30,
        label_key=f"settings.{prefix}_declination.label",
        help_key="settings.declination.help",
        visible_when=shown,
    )
    fields[f"{prefix}_azimuth"] = Field(
        kind="integer",
        minimum=0,
        maximum=359,
        default=180,
        label_key=f"settings.{prefix}_azimuth.label",
        help_key="settings.azimuth.help",
        visible_when=shown,
    )
    fields[f"{prefix}_kwp"] = Field(
        kind="number",
        required=True,
        minimum=0.01,
        maximum=10000,
        label_key=f"settings.{prefix}_kwp.label",
        help_key="settings.kwp.help",
        visible_when=shown,
    )
    return fields


def _schema_fields() -> dict[str, Field]:
    fields: dict[str, Field] = {
        "latitude": Field(
            kind="number",
            minimum=-90,
            maximum=90,
            label_key="settings.latitude.label",
            help_key="settings.latitude.help",
        ),
        "longitude": Field(
            kind="number",
            minimum=-180,
            maximum=180,
            label_key="settings.longitude.label",
            help_key="settings.longitude.help",
        ),
    }
    for number in range(1, PLANES + 1):
        fields |= _plane_fields(number)
    fields["api_key"] = Field(
        kind="string",
        default="",
        secret=True,
        label_key="settings.api_key.label",
        help_key="settings.api_key.help",
    )
    fields["interval_hours"] = Field(
        kind="integer",
        minimum=1,
        maximum=24,
        default=1,
        label_key="settings.interval_hours.label",
        help_key="settings.interval_hours.help",
    )
    return fields


_FIELDS = _schema_fields()


def planes_of(settings: Mapping[str, object]) -> tuple[Plane, ...]:
    """The planes in order: plane 1, then each ticked one up to the first unticked."""
    planes = []
    for number in range(1, PLANES + 1):
        prefix = f"plane{number}"
        if number > 1 and settings.get(prefix) is not True:
            break
        planes.append(
            Plane(
                int(settings[f"{prefix}_declination"]),
                compass_to_api(int(settings[f"{prefix}_azimuth"])),
                Decimal(str(settings[f"{prefix}_kwp"])),
            )
        )
    return tuple(planes)


def _place(context: PluginContext) -> tuple[Decimal, Decimal]:
    """Own coordinates, else the site; half a place counts as none (no fallback)."""
    latitude, longitude = context.settings.get("latitude"), context.settings.get("longitude")
    if latitude is not None and longitude is not None:
        return Decimal(str(latitude)), Decimal(str(longitude))
    if latitude is None and longitude is None and context.location is not None:
        site = context.location
        return Decimal(str(site.latitude)), Decimal(str(site.longitude))
    raise PluginError("location_required")


class ForecastSolar(ServiceIntegration):
    # One fixed counterpart, so the wizard asks no connection question. Its `test` step starts
    # the instance and reads `describe()` while the first round runs: one request per plane.
    wizard = Setup(
        Attachment(
            kinds=("network",),
            adapter="http",
            tls="required",
            presets=(
                Preset(
                    key="forecast_solar",
                    label_key="preset.forecast_solar",
                    host=HOST,
                    port=443,
                    tls=True,
                ),
            ),
        ),
        ("form:main", "test", "name"),
    )
    form = Form(steps=(FormStep(key="main", title_key="form.main.title", fields=tuple(_FIELDS)),))
    settings_schema = Field(kind="object", fields=_FIELDS)

    async def setup(self, context: PluginContext) -> None:
        self.context = context
        settings = context.settings
        latitude, longitude = _place(context)
        key = settings.get("api_key") or ""
        key = key.reveal() if isinstance(key, Secret) else str(key)
        self.planes = planes_of(settings)
        self.paths = tuple(estimate_path(latitude, longitude, p, key) for p in self.planes)
        self.interval = float(settings["interval_hours"]) * 3600.0
        self.place = ""
        self._last_error: str | None = None
        self._fetched_ok = False
        self._counters = {"requests": 0, "published": 0, "unchanged": 0, "errors": 0}
        self._estimate: Estimate | None = None  # the last whole forecast
        self._plane_estimates: list[Estimate] = []  # its planes, in order
        self._fetched_at: float | None = None  # monotonic seconds of the last good round
        self._reported: set[str] = set()
        self._streak = 0  # failed rounds in a row
        self._pause_floor: float | None = None  # the least pause the last failure asked for
        self._jitter: Callable[[], float] = lambda: random.uniform(0.0, JITTER_MAX)
        context.register_device(
            Discovery(
                device_key=DEVICE_KEY,
                name="PV-Prognose",
                manufacturer="Forecast.Solar",
                model="",  # a service, no device: no model (it showed "Forecast.Solar estimate")
                entities=_entities(len(self.planes)),
                push_interval_seconds=self.interval + 900,
            )
        )

    def display_defaults(self, entities: Sequence[EntityDescription]) -> tuple[str, ...]:
        return ("power_now",) if any(e.point == "power_now" for e in entities) else ()

    def describe(self) -> Mapping[str, object]:
        return {"place": self.place, "last_error": self._last_error, "fetched": self._fetched_ok}

    def counters(self) -> Mapping[str, int]:
        return dict(self._counters)

    async def run(self) -> None:
        """A round at once, then every interval (plus the random delay); between rounds the
        values of the running hour at every full hour. A failure of `publish` ends the loop."""
        context = self.context
        due = context.monotonic()  # pauses run on the monotonic clock, the wall clock only
        while True:  # picks the hour (a Pi without RTC may jump)
            if context.monotonic() >= due:
                due = context.monotonic() + self._pause_after(await self._round())
            self._publish_now()
            now = context.utc_now()
            wait = (_next_hour(now) - now).total_seconds()
            await context.sleep(min(due - context.monotonic(), wait))

    def _pause_after(self, failed: bool) -> float:
        if failed:
            base, jitter = failure_pause(self._streak, self.interval, self._pause_floor), 0.0
        else:
            base, jitter = self.interval, self._jitter()
        return next_round_wait(self.context.utc_now(), base, jitter)

    def _publish_now(self) -> None:
        """The four values of now from the last whole forecast, of the sum and, with two planes
        or more, of each plane; nothing once it is `2 x interval` old (a stale forecast is no
        news). A value the forecast lacks stays unpublished."""
        estimate, fetched = self._estimate, self._fetched_at
        if estimate is None or fetched is None:
            return
        if self.context.monotonic() - fetched >= 2 * self.interval:
            return
        now = self.context.utc_now()
        parts = [("", estimate)]
        if len(self._plane_estimates) > 1:
            parts += [(f"plane{n}_", e) for n, e in enumerate(self._plane_estimates, start=1)]
        for prefix, part in parts:
            for point, value in _values(part, now).items():
                if value is not None:
                    self.context.publish(DEVICE_KEY, f"{prefix}{point}", value, measured_at=now)

    async def _round(self) -> bool:
        """Ask every plane in turn and publish the sum; True if the round failed (then nothing
        is published and the last whole forecast stays). The code is logged once per kind."""
        self._pause_floor = None
        try:
            estimates = [await self._fetch(path) for path in self.paths]
            estimate = combine(estimates)
            await self._publish(estimate)
        except (BadResponse, CommunicationError, PluginError) as error:
            self._failed(error.args[0] if isinstance(error, BadResponse) else error.code)
            return True
        self._estimate, self._fetched_at = estimate, self.context.monotonic()
        self._plane_estimates = estimates
        self.place = estimate.place
        self._last_error = None
        self._streak = 0
        self._reported.clear()  # a later failure is news again
        return False

    def _failed(self, code: str) -> None:
        self._last_error = code
        self._streak += 1
        self._counters["errors"] += 1
        if code in self._reported:
            self.context.log.debug("forecast_solar failed: %s", code)
        else:
            self._reported.add(code)
            self.context.log.warning("forecast_solar failed: %s", code)

    async def _fetch(self, path: str) -> Estimate:
        """One plane; the path carries the key and is never logged."""
        self._counters["requests"] += 1
        async with self.context.connection().transaction(Priority.SCHEDULED) as http:
            response = await http.get(path)
        status = response.status
        if status == 429:
            self._pause_floor = retry_at_pause(response, self.context.utc_now())
            raise BadResponse("rate_limited")
        if status in (400, 401, 403):
            self._pause_floor = self.interval  # waiting does not mend a place or a key
            raise BadResponse("location_invalid" if status == 400 else "unauthorized")
        if status != 200:
            self._pause_floor = _retry_after(response)
            raise BadResponse(f"status_{status}")
        try:
            document = response.json()
        except (ValueError, RecursionError):
            raise BadResponse("invalid_response") from None
        self._fetched_ok = True
        return parse_estimate(document)

    async def _publish(self, estimate: Estimate) -> None:
        result = await self.context.publish_series(
            SERIES, series_points(estimate), resolution=STEP, unit="W"
        )
        self._counters["published" if result.created else "unchanged"] += 1
