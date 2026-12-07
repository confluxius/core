"""Evaluation of one read group: every point through its stages (decisions D6, D10, D16, D17)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from confluxius.core.processing.decode import MAX_TEXT_CHARS, StageFailure, _bounded, decode
from confluxius.core.processing.formula import FormulaError, parse_formula
from confluxius.core.processing.stages import (
    apply_invalid,
    apply_map,
    apply_normalize,
    apply_plausible,
    apply_scale,
    arithmetic,
    plain,
)
from confluxius.plugin_api.contracts import Value
from confluxius.plugin_api.profile import DeviceProfile, ProfilePoint, ProfileVariant
from confluxius.plugin_api.reading import Raw
from confluxius.plugin_api.vocabulary import Quality

MAX_POW10 = 1000  # largest exponent of a pow10 combination


@dataclass(frozen=True, slots=True)
class Step:
    """The value after one stage."""

    stage: str
    value: Value


@dataclass(frozen=True, slots=True)
class Outcome:
    """Result of one point: final value, quality, reason and the values after each stage."""

    value: Value
    quality: Quality
    reason: str | None
    steps: tuple[Step, ...]


def references(stages: Mapping[str, Any]) -> frozenset[str]:
    """Points a stage set refers to: the `combine.with` target and the names in `formula.expr`.

    A formula that does not parse refers to nothing here; the loader reports it."""
    found: set[str] = set()
    combine = stages.get("combine")
    if isinstance(combine, Mapping) and isinstance(combine.get("with"), str):
        found.add(combine["with"])
    formula = stages.get("formula")
    if isinstance(formula, Mapping) and isinstance(formula.get("expr"), str):
        try:
            found |= parse_formula(formula["expr"]).names
        except FormulaError:
            pass
    return frozenset(found)


def _order(candidates: Mapping[str, frozenset[str]]) -> list[str]:
    """Points ordered so that every reference comes first; points in a cycle are dropped."""
    done: set[str] = set()
    order: list[str] = []
    pending = dict(candidates)
    while pending:
        ready = [name for name, refs in pending.items() if refs <= done]
        if not ready:
            break
        for name in ready:
            del pending[name]
            done.add(name)
            order.append(name)
    return order


def _evaluable(
    profile: DeviceProfile, variant: ProfileVariant, raws: Mapping[str, Raw]
) -> dict[str, frozenset[str]]:
    """Points to evaluate with their references, after dropping those with a missing target."""
    candidates = {
        name: references(profile.points[name].stages)
        for name in raws
        if name in profile.points and name in variant.points
    }
    changed = True
    while changed:
        changed = False
        for name in list(candidates):
            refs = candidates[name]
            if any(ref not in candidates or _postprocessed(profile, ref) for ref in refs):
                del candidates[name]
                changed = True
    return candidates


def _postprocessed(profile: DeviceProfile, name: str) -> bool:
    return bool(profile.points[name].stages.get("postprocess"))


def evaluate_group(
    profile: DeviceProfile,
    variant: ProfileVariant,
    raws: Mapping[str, Raw],
    *,
    last_valid: Mapping[str, Value],
    postprocess: Callable[[str, Mapping[str, Value]], Value] | None = None,
) -> dict[str, Outcome]:
    """Run every point of `raws` through its chain.

    A point whose references are not all in `raws` is left out. Points with `postprocess`
    are evaluated after all others and see the processed values of the group.

    A point whose final outcome is not valid is no reference for others: its dependents are
    `implausible` with reason `helper_invalid`. A BaseException (such as CancelledError) from
    `postprocess` is not caught."""
    candidates = _evaluable(profile, variant, raws)
    ordered = _order(candidates)
    ordered = [n for n in ordered if not _postprocessed(profile, n)] + [
        n for n in ordered if _postprocessed(profile, n)
    ]
    processed: dict[str, Value] = {}  # D10 values of points whose final outcome is valid
    outcomes: dict[str, Outcome] = {}
    for name in ordered:
        point = profile.points[name]
        outcome, reference = _evaluate_point(
            point,
            variant.addressing,
            raws[name],
            profile.defaults,
            processed,
            last_valid.get(name),
            postprocess,
        )
        outcomes[name] = outcome
        if outcome.quality is Quality.VALID and reference is not None:
            processed[name] = reference
    return outcomes


def _step(steps: list[Step], stage: str, new: Any) -> Any:
    steps.append(Step(stage, new))
    return new


def _arithmetic_stages(
    stages: Mapping[str, Any], value: Any, processed: Mapping[str, Value], steps: list[Step]
) -> tuple[Any, Value]:
    """Scale, combine, formula and map; the value after the formula is the one dependents
    use (D10)."""
    if "scale" in stages:
        value = _step(steps, "scale", apply_scale(_number(value), stages["scale"]))
    if "combine" in stages:
        value = _step(steps, "combine", _combine(value, stages["combine"], processed))
    if "formula" in stages:
        value = _step(steps, "formula", _formula(stages["formula"], processed))
    reference = value  # D10: the value others see, if the final outcome is valid
    if "map" in stages:
        value = _step(steps, "map", apply_map(value, stages["map"]))
    return value, reference


def _closing_stages(point: ProfilePoint, value: Any, last_valid: Value, steps: list[Step]) -> Any:
    """Plausibility, unit normalization and the plain form of a number."""
    stages = point.stages
    if "plausible" in stages:
        apply_plausible(value, stages["plausible"], last_valid)
        _step(steps, "plausible", value)
    unit = point.entity.unit if point.entity is not None else None
    normalize = stages.get("normalize")
    if normalize is not None and isinstance(value, Decimal):
        value = _step(steps, "normalize", apply_normalize(value, normalize, unit))
    if isinstance(value, Decimal) and not (normalize and "digits" in normalize):
        value = plain(value)
    return value


def _run_stages(
    point: ProfilePoint,
    addressing: str,
    raw: Raw,
    defaults: Mapping[str, str],
    processed: Mapping[str, Value],
    last_valid: Value,
    postprocess: Callable[[str, Mapping[str, Value]], Value] | None,
    steps: list[Step],
) -> tuple[Any, Value]:
    """The stages of a point in order, recorded in `steps`; the value and the D10 value.
    Raises StageFailure."""
    stages = point.stages
    if "decode" not in stages:
        raise StageFailure("undecodable")
    value = _step(steps, "decode", decode(raw, addressing, stages["decode"], defaults))
    if "invalid" in stages:
        apply_invalid(value, stages["invalid"])
        _step(steps, "invalid", value)
    reference: Value = None
    if stages.get("postprocess"):
        value = _step(steps, "postprocess", _call_postprocess(point.name, postprocess, processed))
        if value is None:
            raise StageFailure("no_value")
    else:
        value, reference = _arithmetic_stages(stages, value, processed, steps)
    return _closing_stages(point, value, last_valid, steps), reference


def _evaluate_point(
    point: ProfilePoint,
    addressing: str,
    raw: Raw,
    defaults: Mapping[str, str],
    processed: Mapping[str, Value],
    last_valid: Value,
    postprocess: Callable[[str, Mapping[str, Value]], Value] | None,
) -> tuple[Outcome, Value]:
    """The outcome and the D10 value (after formula) that dependents use if it is valid."""
    steps: list[Step] = []
    try:
        value, reference = _run_stages(
            point, addressing, raw, defaults, processed, last_valid, postprocess, steps
        )
    except StageFailure as failure:
        if failure.reason == "no_value":
            return Outcome(None, Quality.UNAVAILABLE, "no_value", tuple(steps)), None
        return Outcome(last_valid, Quality.IMPLAUSIBLE, failure.reason, tuple(steps)), None
    return Outcome(value, Quality.VALID, None, tuple(steps)), reference


def _number(value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, Decimal):
        raise StageFailure("arithmetic")
    return value


def _helper(name: str, processed: Mapping[str, Value]) -> Decimal:
    value = processed.get(name)
    if isinstance(value, bool) or not isinstance(value, Decimal):
        raise StageFailure("helper_invalid")
    return value


def _combine(value: Any, spec: Mapping[str, Any], processed: Mapping[str, Value]) -> Decimal:
    other = _helper(spec["with"], processed)
    number = _number(value)
    try:
        with arithmetic():
            if spec["op"] == "mul":
                return number * other
            if spec["op"] == "add":
                return number + other
            if other != other.to_integral_value() or abs(other) > MAX_POW10:
                raise StageFailure("arithmetic")
            return number.scaleb(int(other))
    except ArithmeticError:
        raise StageFailure("arithmetic") from None


def _formula(spec: Mapping[str, Any], processed: Mapping[str, Value]) -> Decimal:
    try:
        formula = parse_formula(spec["expr"])
    except FormulaError:
        raise StageFailure("formula_failed") from None
    values = {name: _helper(name, processed) for name in formula.names}
    return formula.evaluate(values)


def _call_postprocess(
    name: str,
    postprocess: Callable[[str, Mapping[str, Value]], Value] | None,
    processed: Mapping[str, Value],
) -> Decimal | bool | str | None:
    if postprocess is None:
        raise StageFailure("postprocess_failed")
    try:
        result = postprocess(name, dict(processed))
    except Exception:  # noqa: BLE001  plugin code must not stop the chain; its text is never kept
        raise StageFailure("postprocess_failed") from None
    if isinstance(result, str) and len(result) > MAX_TEXT_CHARS:
        raise StageFailure("postprocess_failed")
    if result is None or isinstance(result, (bool, str)):
        return result
    if not isinstance(result, Decimal):
        raise StageFailure("postprocess_failed")
    try:
        return _bounded(result)  # same bounds as a decoded number
    except StageFailure:
        raise StageFailure("postprocess_failed") from None
