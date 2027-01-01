"""JSON form of states, entities, problems and errors. Pure functions, no web library.

Measured values are never JSON numbers: a Decimal becomes its exact string.
Messages are always the English fallback; clients translate from code and params.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from math import isfinite

from confluxius.core.balance import QUANTITIES, BalancePeriod, NowBalance, Quantity, SourceShare
from confluxius.core.balance_hints import plausible
from confluxius.core.closings import StoredClosing
from confluxius.core.display import EffectiveDisplay
from confluxius.core.energy import EnergyView
from confluxius.core.history import HistoryRead
from confluxius.core.power_curve import SLOT_MS
from confluxius.core.processing import Outcome
from confluxius.core.registry import DeviceRecord, EntityRecord
from confluxius.core.schedule import At, Condition, Every, Schedule, SunUp, Window
from confluxius.core.state import State, Value
from confluxius.core.statistics import PeriodStat
from confluxius.i18n import Translator, description_text, value_texts
from confluxius.plugin_api.reading import Raw
from confluxius.web.provider import (
    BalanceAssignment,
    GroupDiagnostics,
    Health,
    IntegrationInfo,
    PluginInfo,
    Problem,
)

_FALLBACK = "en"
_PRIMITIVES = (str, int, float, bool, type(None))
RAW_LIMIT = 256  # characters or elements of a raw value shown by the diagnostics


def time_json(moment: datetime) -> str:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("naive datetime cannot be serialized")
    return moment.astimezone(UTC).replace(tzinfo=None).isoformat() + "Z"


_EPOCH = datetime(1970, 1, 1)
_DAY_MS = 86_400_000


def _times_json(moments: Iterable[int]) -> Iterator[str]:
    """Like time_json, for stored times in milliseconds: the text of the date is made once a
    day, not for each of its many points (measured on a Pi 2)."""
    known, date_text = None, ""
    for ts_ms in moments:
        day, rest = divmod(ts_ms, _DAY_MS)
        if day != known:
            known, date_text = day, (_EPOCH + timedelta(days=day)).date().isoformat()
        seconds, ms = divmod(rest, 1000)
        fraction = f".{ms:03d}000" if ms else ""
        clock = f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
        yield f"{date_text}T{clock}{fraction}Z"


def value_json(value: Value) -> tuple[str, object]:
    if isinstance(value, bool):
        return "bool", value
    if value is None:
        return "none", None
    if isinstance(value, str):
        return "text", value
    if isinstance(value, Decimal):
        return "decimal", str(value)
    raise TypeError(f"unsupported value type: {type(value).__name__}")


def state_json(state: State, entity_id: str | None) -> dict[str, object]:
    value_type, value = value_json(state.value)
    return {
        "entity_uid": state.entity_uid,
        "entity_id": entity_id,
        "value_type": value_type,
        "value": value,
        "measured_at": time_json(state.measured_at),
        "received_at": time_json(state.received_at),
        "quality": str(state.quality),
        "flags": sorted(str(flag) for flag in state.flags),
    }


def history_json(
    entity_id: str, start: datetime, end: datetime, result: HistoryRead
) -> dict[str, object]:
    points = []
    times = _times_json(point.ts_ms for point in result.points)
    for point, moment in zip(result.points, times, strict=True):
        value_type, value = value_json(point.value)
        points.append(
            {
                "t": moment,
                "value_type": value_type,
                "value": value,
                "quality": point.quality.value,
            }
        )
    return {
        "entity_id": entity_id,
        "level": "raw",
        "from": time_json(start),
        "to": time_json(end),
        "thinned": result.thinned,
        "returned": len(points),
        "points": points,
    }


def _decimal_text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def statistics_json(
    entity_id: str, period: str, start: datetime, end: datetime, items: list[PeriodStat]
) -> dict[str, object]:
    return {
        "entity_id": entity_id,
        "period": period,
        "from": time_json(start),
        "to": time_json(end),
        "items": [
            {
                "start": item.start,
                "hours": item.hours,
                "valid_seconds": item.valid_seconds,
                "mean": _decimal_text(item.mean),
                "minimum": _decimal_text(item.minimum),
                "maximum": _decimal_text(item.maximum),
                "increase": _decimal_text(item.increase),
                "energy_positive": _decimal_text(item.energy_positive),
                "energy_negative": _decimal_text(item.energy_negative),
            }
            for item in items
        ],
    }


def device_json(
    record: DeviceRecord,
    instance: str | None = None,
    orphaned: bool = False,
    display: EffectiveDisplay | None = None,
) -> dict[str, object]:
    """`instance`: the configured integration that registered the device (None: no
    setup is known for it); `orphaned`: its instance was removed, the data stays; `display`: the values
    its row shows (None: no running instance owns it, the surface applies the basic rule)."""
    return {
        "uid": record.uid,
        "integration": record.integration,
        "device_key": record.device_key,
        "name": record.name,
        "manufacturer": record.manufacturer,
        "model": record.model,
        "firmware": record.firmware,
        "instance": instance,
        "orphaned": orphaned,
        "display": None
        if display is None
        else {
            "points": list(display.tokens),
            "source": display.source,
            "available": list(display.available),
            "default": list(display.defaults),
        },
    }


def entity_json(
    record: EntityRecord,
    translator: Translator,
    plugin: str = "",
    role_source: str = "profile",
    language: str = _FALLBACK,
) -> dict[str, object]:
    """An entity; `plugin` is the plugin of its device, for the texts of its name key;
    `role_source` says whether its role comes from the profile or the configuration;
    `name_text` is the name in `language`."""
    description = record.description
    return {
        "uid": record.uid,
        "entity_id": record.entity_id,
        "device_uid": record.device_uid,
        "point": description.point,  # the key of the entity in the integration entry (`entities`)
        "name": record.overrides.name,
        "name_key": description.name,
        "name_en": description_text(
            translator, plugin, description.name, _FALLBACK, description.name_params_map
        ),
        "name_text": description_text(
            translator, plugin, description.name, language, description.name_params_map
        ),
        "name_params": description.name_params_map,
        "entity_type": str(description.entity_type),
        "measurement_class": description.measurement_class,
        "unit": description.unit,
        "value_behavior": description.value_behavior,
        "sign_convention": description.sign_convention,
        "role": description.role,
        "role_source": role_source,
        "source_rank": description.source_rank,
        "orphaned": record.orphaned,
        "enabled": record.overrides.enabled,
        "value_texts": value_texts(translator, plugin, description.point, language),
    }


def _json_value(value: object) -> object:
    if isinstance(value, float) and not isfinite(value):
        return str(value)
    if isinstance(value, _PRIMITIVES):
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted((_json_value(item) for item in value), key=str)
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return str(value)


def json_params(params: Mapping[str, object]) -> dict[str, object]:
    """Parameters are never setting values; non-JSON values are shown as their text."""
    return {str(key): _json_value(value) for key, value in params.items()}


def problem_json(problem: Problem, translator: Translator) -> dict[str, object]:
    params = json_params(problem.params)
    data: dict[str, object] = {
        "code": problem.code,
        "params": params,
        "message": translator.translate(problem.message_key, _FALLBACK, **params),
    }
    if problem.path:
        data["path"] = list(problem.path)
    if problem.file is not None:
        data["file"] = problem.file
    if problem.line is not None:
        data["line"] = problem.line
    return data


def _problems(problems: tuple[Problem, ...], translator: Translator) -> list[dict[str, object]]:
    return [problem_json(problem, translator) for problem in problems]


def plugin_json(info: PluginInfo, translator: Translator) -> dict[str, object]:
    return {
        "id": info.id,
        "version": info.version,
        "kind": info.kind,
        "name_key": info.name_key,
        "name_en": None
        if info.name_key is None
        else translator.translate(info.name_key, _FALLBACK),
        "accepted": info.accepted,
        "problems": _problems(info.problems, translator),
        "warnings": _problems(info.warnings, translator),
    }


def integration_json(
    info: IntegrationInfo, translator: Translator, language: str = _FALLBACK
) -> dict[str, object]:
    return {
        "id": info.id,
        "plugin": info.plugin,
        "state": info.state,
        "attempts": info.attempts,
        "next_retry_in": info.next_retry_in,
        "problem": None if info.problem is None else problem_json(info.problem, translator),
        "issues": _problems(info.issues, translator),
        "counters": dict(info.counters),
        "profile_check_state": info.profile_check_state,
        "feedback": info.feedback,
        "attachment": info.attachment,
        "link": None if info.link is None else dict(info.link),
        "title": info.title,
        "expects_device": info.expects_device,
        "profile_file": info.profile_file,
        "profile_newer": info.profile_newer,
        "profile_check": None if info.profile_check is None else dict(info.profile_check),
        "profile_in_use": None if info.profile_in_use is None else dict(info.profile_in_use),
        "value_problems": [
            {
                "point": point,
                "code": code,
                "message": translator.translate(
                    f"core.{_reasons_of(info.plugin)}.reason.{code}", language
                ),
            }
            for point, code in info.value_problems
        ],
    }


def _reasons_of(plugin: str) -> str:
    """The texts that explain why a value of this plugin has none."""
    return "mqtt_device" if plugin == "mqtt_device" else "computed"


def _time_health_json(health: Health) -> dict[str, object] | None:
    if health.time_state is None:
        return None
    last_jump = None
    if health.last_jump is not None:
        last_jump = {"at": time_json(health.last_jump[0]), "seconds": health.last_jump[1]}
    return {"state": health.time_state, "last_jump": last_jump}


def health_json(health: Health, translator: Translator) -> dict[str, object]:
    return {
        "status": health.status,
        "mode": health.mode,
        "version": health.version,
        "plugin_api_version": health.plugin_api_version,
        "started_at": time_json(health.started_at),
        "uptime_seconds": health.uptime_seconds,
        "groups": dict(health.groups),
        "loop": dict(health.loop),
        "database": None if health.database is None else dict(health.database),
        "config_problems": _problems(health.config_problems, translator),
        "time": _time_health_json(health),
        "load": {
            resource: {
                "utilization": round(load.utilization, 3),
                "findings": [
                    {"code": f.code, "group": f.group, "value": round(f.value, 3)}
                    for f in load.findings
                ],
            }
            for resource, load in health.load.items()
        },
        "history": None if health.history is None else dict(health.history),
        "statistics": None if health.statistics is None else dict(health.statistics),
        "backup": None if health.backup is None else dict(health.backup),
        "commands": None if health.commands is None else dict(health.commands),
        "auth": None if health.auth is None else dict(health.auth),
        "series": None if health.series is None else dict(health.series),
        "config_version": None
        if health.config_version is None
        else {
            "active_revision": health.config_version.active_revision,
            "activated_at": health.config_version.activated_at,
            "loaded_revision": health.config_version.loaded_revision,
            "drafts": health.config_version.drafts,
            "restart_required": health.config_version.restart_required,
        },
    }


def error_body(code: str, translator: Translator, **params: object) -> dict[str, object]:
    safe = json_params(params)
    return {
        "error": {
            "code": code,
            "params": safe,
            "message": translator.translate(f"core.api.error.{code}", _FALLBACK, **safe),
        }
    }


def raw_json(raw: Raw | None) -> tuple[object, bool]:
    """A raw value as shown by the diagnostics, and whether it was cut to RAW_LIMIT.

    Registers and coils are a list, bytes are hex text, a number is its text, text stays as it
    is; a bool stays a bool."""
    if raw is None or isinstance(raw, bool):
        return raw, False
    if isinstance(raw, tuple):
        return list(raw[:RAW_LIMIT]), len(raw) > RAW_LIMIT
    text = raw.hex() if isinstance(raw, bytes) else str(raw)
    return text[:RAW_LIMIT], len(text) > RAW_LIMIT


def outcome_json(raw: Raw | None, outcome: Outcome) -> dict[str, object]:
    shown, truncated = raw_json(raw)
    value_type, value = value_json(outcome.value)
    steps = []
    for step in outcome.steps:
        step_type, step_value = value_json(step.value)
        steps.append({"stage": step.stage, "value_type": step_type, "value": step_value})
    return {
        "raw": shown,
        "truncated": truncated,
        "steps": steps,
        "value_type": value_type,
        "value": value,
        "quality": str(outcome.quality),
        "reason": outcome.reason,
    }


def diagnostics_json(group: GroupDiagnostics) -> dict[str, object]:
    """The last run of a read group. `error` is a code; exception text never reaches the API."""
    run, stats = group.run, group.stats
    return {
        "group": run.group,
        "started_at": time_json(run.started_at),
        "duration_seconds": run.duration_seconds,
        "error": run.error,
        "stats": {
            "runs": stats.runs,
            "skipped": stats.skipped,
            "errors": stats.errors,
            "expected_offline_failures": stats.expected_offline_failures,
            "condition_skipped": stats.condition_skipped,
            "rate_per_minute": stats.rate_per_minute,
            "postprocess_errors": stats.postprocess_errors,
            "last_duration": stats.last_duration,
            "last_error": stats.last_error,
        },
        "schedule": {
            "next_run": None if stats.next_run is None else time_json(stats.next_run),
            "active_schedule": None
            if stats.active_schedule is None
            else schedule_json(stats.active_schedule),
            "night": stats.night,
            "schedules": sorted(
                (schedule_json(s) for s in stats.schedules), key=lambda shown: repr(shown)
            ),
        },
        "points": {name: outcome_json(raw, outcome) for name, (raw, outcome) in run.points.items()},
        "requests": [
            {"key": request.key, "points": list(request.points), "result": request.result}
            for request in run.requests
        ],
    }


def _number(value: float | Decimal) -> int | float:
    """A number as JSON shows it: whole numbers without a fraction."""
    return int(value) if value == int(value) else float(value)


def _clock(moment: time) -> str:
    return moment.strftime("%H:%M")


def _condition_json(condition: Condition) -> dict[str, object]:
    if isinstance(condition, Window):
        return {"window": {"from": _clock(condition.start), "to": _clock(condition.end)}}
    if isinstance(condition, SunUp):
        shown: dict[str, object] = {"sun": "up" if condition.up else "down"}
        if condition.after_sunrise_minutes:
            shown["after_sunrise_minutes"] = _number(condition.after_sunrise_minutes)
        if condition.before_sunset_minutes:
            shown["before_sunset_minutes"] = _number(condition.before_sunset_minutes)
        return shown
    value = condition.value
    if condition.op == "in":
        assert isinstance(value, tuple)
        shown_value: object = [_scalar_json(item) for item in value]
    else:
        shown_value = _scalar_json(value)
    return {"entity": condition.entity_uid, condition.op: shown_value}


def _scalar_json(value: object) -> object:
    return _number(value) if isinstance(value, Decimal) else value


def schedule_json(schedule: Schedule) -> dict[str, object]:
    """A schedule in the form of the configuration: parse_schedules reads it back unchanged."""
    trigger = schedule.trigger
    shown: dict[str, object]
    if isinstance(trigger, Every):
        shown = {"every": _number(trigger.seconds)}
    elif isinstance(trigger, At):
        times = [_clock(moment) for moment in trigger.times]
        shown = {"at": times[0] if len(times) == 1 else times}
        if trigger.catch_up:
            shown["catch_up"] = True
    else:
        shown = {"sun": trigger.event}
        if trigger.offset_minutes:
            shown["offset_minutes"] = _number(trigger.offset_minutes)
        if trigger.fallback_at is not None:
            shown["fallback_at"] = _clock(trigger.fallback_at)
    if schedule.when:
        shown["when"] = [_condition_json(condition) for condition in schedule.when]
    return shown


def _quantity_json(item: Quantity) -> dict[str, object]:
    return {
        "energy_kwh": _decimal_text(item.value_kwh),
        "status": item.status,
        "origin": item.origin,
        "missing_hours": item.missing_hours,
        "first_missing": list(item.first_missing),
        "catch_up_hours": list(item.catch_up_hours),
        "coverage": _decimal_text(item.coverage),
        "valid_share": _decimal_text(item.valid_share),
        "reason": item.reason,
    }


def balance_item_json(item: BalancePeriod) -> dict[str, object]:
    """One period of the balance."""
    return {
        "start": item.start,
        "hours": item.hours,
        "complete": item.complete,
        "values": {q: _quantity_json(v) for q, v in item.values.items()},
        "kpis": {
            k: {"value": _decimal_text(v.value), "reason": v.reason} for k, v in item.kpis.items()
        },
    }


def balance_json(
    period: str, start: datetime, end: datetime, items: list[BalancePeriod]
) -> dict[str, object]:
    """The energy balance per period: quantities in kWh, key figures, coverage."""
    return {
        "period": period,
        "from": time_json(start),
        "to": time_json(end),
        "items": [balance_item_json(item) for item in items],
    }


def energy_view_json(view: EnergyView, today: date) -> dict[str, object]:
    """One view of the energy page; `date` and `today` are local days of the plant."""
    found = view.view
    return {
        "span": view.span,
        "date": view.day,
        "today": today.isoformat(),
        "zone": view.zone,
        "start": time_json(view.start),
        "until": time_json(view.until),
        "first_day": view.first_day,
        "plausible": plausible(view.hints),
        "total": None if found.total is None else balance_item_json(found.total),
        "items": [balance_item_json(item) for item in found.items],
        "compared": {q: _decimal_text(v) for q, v in found.compared.items()},
        "curve": None if view.curve is None else _curve_json(view.curve),
        "sources": [_share_json(share) for share in found.shares],
        "hints": [{"code": hint.code, "params": hint.params} for hint in view.hints],
    }


def _curve_json(curve: dict[str, list[Decimal | None]]) -> dict[str, object]:
    values = {quantity: [_decimal_text(v) for v in slots] for quantity, slots in curve.items()}
    return {"slot_seconds": SLOT_MS // 1000, "values": values}


def _share_json(share: SourceShare) -> dict[str, object]:
    source = share.source
    return {
        "quantity": source.quantity,
        "device_uid": source.device_uid,
        "entity_id": source.entity_id,
        "kind": source.kind,
        "energy_kwh": _decimal_text(share.energy_kwh),
        "whole_kwh": share.whole_kwh,
    }


def _utc_text(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def closing_json(row: StoredClosing, *, latest: bool) -> dict[str, object]:
    """One version of a closed day: its header, the roles and the balance of the day."""
    return {
        "day": row.day,
        "version": row.version,
        "latest": latest,
        "closed_at": row.closed_at,
        "reason": row.reason,
        "zone": row.zone,
        "start": _utc_text(row.start_s),
        "end": _utc_text(row.end_s),
        "roles": json.loads(row.roles),
        **{k: v for k, v in json.loads(row.content).items() if k != "start"},  # `day` says it
    }


CLOSING_KPIS = ("self_consumption", "self_consumption_rate", "autarky")


def _plain(text: str | None) -> str | None:
    """A number without an exponent (0E-9 would be 0.000000000)."""
    return None if text is None else format(Decimal(text), "f")


def closings_csv(rows: Sequence[StoredClosing]) -> str:
    """One line per day and version: the totals in kWh with their status and the key figures.
    Values are numbers or fixed words; a missing value is an empty cell."""
    header = ["day", "version", "closed_at", "reason", "complete", "hours"]
    for quantity in QUANTITIES:
        header += [f"{quantity}_kwh", f"{quantity}_status"]
    for kpi in CLOSING_KPIS:
        header += [kpi, f"{kpi}_reason"]
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    for row in rows:
        content = json.loads(row.content)
        cells: list[object] = [
            row.day,
            row.version,
            row.closed_at,
            row.reason,
            "true" if content["complete"] else "false",
            content["hours"],
        ]
        for quantity in QUANTITIES:
            value = content["values"].get(quantity, {})
            cells += [_plain(value.get("energy_kwh")), value.get("status")]
        for kpi in CLOSING_KPIS:
            figure = content["kpis"].get(kpi, {})
            cells += [_plain(figure.get("value")), figure.get("reason")]
        writer.writerow(["" if cell is None else cell for cell in cells])
    return out.getvalue()


def balance_now_json(result: NowBalance) -> dict[str, object]:
    """The momentary balance in W."""
    return {
        "complete": result.complete,
        "values": {
            q: {"power_w": _decimal_text(v.watts), "status": v.status, "origin": v.origin}
            for q, v in result.values.items()
        },
    }


def assignment_json(view: BalanceAssignment) -> dict[str, object]:
    """Which entities feed which quantity, findings and missing roles."""
    assignment = view.assignment
    findings: list[dict[str, object]] = [
        {
            "code": f.code,
            "entity_id": f.entity_id,
            "device_uid": f.device_uid,
            "detail": f.detail,
        }
        for f in assignment.findings
    ]
    findings += [
        {
            "code": p.code,
            "integration": p.instance,
            "device_key": p.device_key,
            "point": p.point,
            "reason": p.reason,
        }
        for p in view.role_problems
    ]
    findings += [
        {"code": "source_not_present", "entity_id": s.entity_id, "device_uid": s.device_uid}
        for s in view.absent_sources
    ]
    return {
        "missing_roles": list(assignment.missing),
        "quantities": {
            quantity: [
                {
                    "entity_id": s.entity_id,
                    "device_uid": s.device_uid,
                    "integration": view.owners.get(s.device_uid),
                    "role": s.role,
                    "role_source": view.role_sources.get(s.entity_uid, "profile"),
                    "kind": s.kind,
                    "unit": s.unit,
                }
                for s in sources
            ]
            for quantity, sources in assignment.sources.items()
        },
        "findings": findings,
    }
