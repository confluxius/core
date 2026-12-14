"""The confirmation of an unverified device profile at one device.

A profile written from a manufacturer document is `unverified`: read-only. A person may
confirm it at their own device after comparing a value with the display or the app of the
device. The confirmation is a record on the integration entry, bound to the content of the
profile that reads (a hash), never a verification level of the profile itself: the write lock
of `DeviceProfile` keeps hanging on `Verification.UNVERIFIED`.

Pure functions; reading and storing are done elsewhere."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from confluxius.plugin_api.profile import DeviceProfile, ProfileVariant, Verification

CODE_UNCONFIRMED = "profile_unconfirmed"

STATE_NOT_REQUIRED = "not_required"
STATE_CONFIRMED = "confirmed"
STATE_FIRMWARE_CHANGED = "firmware_changed"
STATE_UNCONFIRMED = "unconfirmed"
STATE_MODIFIED = "modified"  # the file of the device was changed: read only, no check

VERDICT_PLAUSIBLE = "plausible"
VERDICT_OUT_OF_RANGE = "out_of_range"  # beyond the limits of the profile
VERDICT_INVALID = "invalid_value"  # the device sent its "no value" marker
VERDICT_NOT_READ = "not_read"  # the point has no answer in the test
VERDICT_ERROR = "error"  # the value could not be computed

# the codes a failed read run carries -> what the person is told
PROFILE_PROBLEMS = {
    "response_timeout": "no_answer",
    "queue_timeout": "no_answer",
    "overdue": "no_answer",
    "device_exception": "address_rejected",
}
PROBLEM_NO_ANSWER = "no_answer"
PROBLEM_ADDRESS_REJECTED = "address_rejected"

_OUT_OF_RANGE_REASONS = frozenset({"out_of_range", "step_too_large", "decreasing"})
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


@dataclass(frozen=True, slots=True)
class ProfileCheckRecord:
    """What a person confirmed: the profile and variant, its content at that time, what the
    device said about itself, and the points compared with the display."""

    profile: str
    variant: str
    content_hash: str
    model: str
    firmware: str
    confirmed_at: str
    compared: tuple[str, ...]


def needs_confirmation(profile: DeviceProfile) -> bool:
    return profile.verification is Verification.UNVERIFIED


def _plain(value: Any) -> Any:
    """Data of a profile as plain JSON values: mappings by key, sets sorted."""
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, set | frozenset):
        return sorted(_plain(item) for item in value)
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    return value


def _groups(groups: Sequence[Sequence[str]]) -> list[list[str]]:
    return sorted(sorted(group) for group in groups)


def profile_content_hash(profile: DeviceProfile, variant: ProfileVariant) -> str:
    """SHA-256 over everything that decides how the variant reads: addresses, read rules and
    options of the variant, the defaults and the stages of every point it addresses. Texts,
    entities, write limits, test cases and the order of keys do not count."""
    points = {
        name: {
            "stages": _plain(profile.points[name].stages),
            "firmware_from": profile.points[name].firmware_from,
            "firmware_to": profile.points[name].firmware_to,
        }
        for name in variant.points
        if name in profile.points
    }
    content = {
        "addressing": variant.addressing,
        "transport": variant.transport,
        "addresses": _plain(variant.points),
        "unsupported": sorted(variant.unsupported),
        "read_together": _groups(variant.read_together),
        "no_read_together": _groups(variant.no_read_together),
        "options": _plain(variant.options),
        "defaults": _plain(profile.defaults),
        "points": points,
    }
    text = json.dumps(content, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def record_for(
    profile: DeviceProfile,
    variant: ProfileVariant,
    *,
    compared: Sequence[str],
    model: str,
    firmware: str,
    now: datetime,
) -> ProfileCheckRecord:
    return ProfileCheckRecord(
        profile=profile.key,
        variant=variant.name,
        content_hash=profile_content_hash(profile, variant),
        model=model,
        firmware=firmware,
        confirmed_at=now.astimezone(UTC).strftime(_TIME_FORMAT),
        compared=tuple(compared),
    )


def record_entry(record: ProfileCheckRecord) -> dict[str, object]:
    """The form of the record in an integration entry (and in a YAML file)."""
    return {
        "profile": record.profile,
        "variant": record.variant,
        "content_hash": record.content_hash,
        "model": record.model,
        "firmware": record.firmware,
        "confirmed_at": record.confirmed_at,
        "compared": list(record.compared),
    }


def _text(raw: Mapping[str, Any], key: str, *, required: bool) -> str | None:
    value = raw.get(key, None if required else "")
    if not isinstance(value, str) or (required and not value):
        return None
    return value


def parse_record(raw: object) -> ProfileCheckRecord | None:
    """The record of an entry; None for anything that is not exactly its form."""
    if not isinstance(raw, Mapping):
        return None
    compared = raw.get("compared")
    if (
        not isinstance(compared, list | tuple)
        or not compared
        or not all(isinstance(item, str) and item for item in compared)
    ):
        return None
    required = {
        key: _text(raw, key, required=True)
        for key in ("profile", "variant", "content_hash", "confirmed_at")
    }
    optional = {key: _text(raw, key, required=False) for key in ("model", "firmware")}
    if any(value is None for value in (*required.values(), *optional.values())):
        return None
    return ProfileCheckRecord(
        **required,  # type: ignore[arg-type]
        **optional,  # type: ignore[arg-type]
        compared=tuple(compared),
    )


def _matches(
    profile: DeviceProfile, variant: ProfileVariant, record: ProfileCheckRecord | None
) -> bool:
    return (
        record is not None
        and record.profile == profile.key
        and record.variant == variant.name
        and record.content_hash == profile_content_hash(profile, variant)
    )


def confirmation_problem(
    profile: DeviceProfile,
    variant: ProfileVariant,
    record: ProfileCheckRecord | None,
    *,
    skip: bool,
) -> str | None:
    """`CODE_UNCONFIRMED` if the profile is unverified and not (or no longer, because its content
    changed) confirmed at this device; else None. It only feeds the state the device list shows:
    an unconfirmed device reads all the same, and never writes. `skip` is the obsolete expert
    switch, which counts as confirmed."""
    if not needs_confirmation(profile) or skip:
        return None
    return None if _matches(profile, variant, record) else CODE_UNCONFIRMED


def check_state(
    profile: DeviceProfile,
    variant: ProfileVariant,
    record: ProfileCheckRecord | None,
    *,
    skip: bool,
    firmware: str | None,
) -> str:
    """`firmware` is what the device reports now (None: unknown). A changed firmware keeps the
    confirmation, but is reported."""
    if not needs_confirmation(profile):
        return STATE_NOT_REQUIRED
    if confirmation_problem(profile, variant, record, skip=skip) is not None:
        return STATE_UNCONFIRMED
    if record is not None and record.firmware and firmware and record.firmware != firmware:
        return STATE_FIRMWARE_CHANGED
    return STATE_CONFIRMED


def verdict_for_point(outcome: Mapping[str, Any]) -> str:
    """What one point of a test says: the quality and reason of its outcome (as the diagnostics
    show it)."""
    if outcome.get("quality") == "valid":
        return VERDICT_PLAUSIBLE
    reason = outcome.get("reason")
    if reason == "no_value":
        return VERDICT_INVALID
    if reason in _OUT_OF_RANGE_REASONS:
        return VERDICT_OUT_OF_RANGE
    return VERDICT_ERROR


def stage_value(outcome: Mapping[str, Any], stage: str | None) -> Any:
    """The value after `stage`, or after the last stage that ran (stage None)."""
    steps = outcome.get("steps") or []
    if stage is None:
        found = steps[-1]["value"] if steps else None
    else:
        found = next((step["value"] for step in steps if step["stage"] == stage), None)
    return _plain_number(found)


def _plain_number(value: Any) -> Any:
    """A number text without exponent (the stages keep the precision as `2.0000E+5`)."""
    if not isinstance(value, str):
        return value
    try:
        number = Decimal(value)
    except InvalidOperation:
        return value
    return format(number.normalize(), "f") if number.is_finite() else value


def _nonzero_number(value: object) -> bool:
    if value is None or isinstance(value, bool):
        return False
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return False
    return number.is_finite() and number != 0


def _row(point: str, unit: str | None, outcome: Mapping[str, Any] | None) -> dict[str, object]:
    if outcome is None:
        return {
            "point": point,
            "raw": None,
            "value": None,
            "unit": unit,
            "verdict": VERDICT_NOT_READ,
            "comparable": False,
        }
    verdict = verdict_for_point(outcome)
    value = outcome.get("value")
    if value is None and verdict == VERDICT_OUT_OF_RANGE:
        value = stage_value(outcome, None)  # what the device sent, as far as the stages got
    return {
        "point": point,
        "raw": stage_value(outcome, "decode"),
        "value": value,
        "unit": unit,
        "verdict": verdict,
        "comparable": verdict == VERDICT_PLAUSIBLE and _nonzero_number(value),
    }


def _problem(body: Mapping[str, Any], read_any: bool) -> str | None:
    """Why nothing can be compared: no answer, or a device that knows none of the addresses.
    One group that fails while other points were read is no problem of the whole test: its points
    show as not read."""
    if read_any:
        return None
    items = body.get("items") or []
    codes = [item.get("error") for item in items]
    codes.append((body.get("device") or {}).get("last_error"))
    for code in codes:
        if code in PROFILE_PROBLEMS:
            return PROFILE_PROBLEMS[code]
    if items:
        return PROBLEM_ADDRESS_REJECTED
    return None


def profile_check_block(
    profile: DeviceProfile, variant: ProfileVariant, body: Mapping[str, Any]
) -> dict[str, object]:
    """The `profile_check` block of a connection test: one row per measurement of the variant
    (points with an entity), with the verdict and whether it can be compared with a display.
    `read_points` of the body, when the probe tells it, are the points the device was asked for:
    a plugin that reports fewer points than its profile has (the cells of a pack) shows no row
    for the rest."""
    outcomes: dict[str, Mapping[str, Any]] = {}
    for item in body.get("items") or []:
        outcomes.update(item.get("points") or {})
    asked = body.get("read_points")
    wanted = [
        (name, point.entity.unit)
        for name, point in profile.points.items()
        if point.entity is not None
        and name in variant.points
        and name not in variant.unsupported
        and (asked is None or name in asked)
    ]
    points = [_row(name, unit, outcomes.get(name)) for name, unit in wanted]
    read_any = any(row["verdict"] != VERDICT_NOT_READ for row in points)
    return {
        "required": True,
        "profile": profile.key,
        "variant": variant.name,
        "content_hash": profile_content_hash(profile, variant),
        "problem": _problem(body, read_any),
        "points": points,
    }
