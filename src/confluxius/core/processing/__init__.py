"""Value processing chain: decode, invalid, scale, combine, formula, map, plausible, normalize."""

from confluxius.core.processing.chain import Outcome, Step, evaluate_group, references
from confluxius.core.processing.decode import StageFailure, decode, width
from confluxius.core.processing.formula import Formula, FormulaError, parse_formula
from confluxius.core.processing.specs import STAGE_SCHEMAS, UNIT_FACTORS
from confluxius.core.processing.stages import (
    apply_invalid,
    apply_map,
    apply_normalize,
    apply_plausible,
    apply_scale,
    arithmetic,
    plain,
    reverse,
)

__all__ = [
    "STAGE_SCHEMAS",
    "UNIT_FACTORS",
    "Formula",
    "FormulaError",
    "Outcome",
    "StageFailure",
    "Step",
    "apply_invalid",
    "apply_map",
    "apply_normalize",
    "apply_plausible",
    "apply_scale",
    "arithmetic",
    "decode",
    "evaluate_group",
    "parse_formula",
    "plain",
    "references",
    "reverse",
    "width",
]
