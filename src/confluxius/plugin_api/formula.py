"""Small formula language: numbers, names, + - * /, unary minus, parentheses, min, max, abs
and round. A recursive-descent parser builds a tree of small classes; nothing is ever passed
to eval().

The profile stage `formula` uses exactly that. Computed values (`computed=True`) add
`sum(...)`, comparisons and `if(condition, then, else)`, and are evaluated with rules for
missing inputs (`Formula.evaluate_computed`).

For plugins since 0.18.0: import this module directly. The core's processing uses the same."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import (
    ROUND_HALF_EVEN,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from functools import lru_cache

from confluxius.plugin_api.reading import StageFailure

MAX_LENGTH = 200
MAX_DEPTH = 20
MAX_LITERAL_EXPONENT = 100  # |adjusted exponent| of a number literal
MAX_RESULT_EXPONENT = 100  # the same for the result of a computed value

_TOKEN = re.compile(
    r"\s*(?:(?P<number>(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)"
    r"|(?P<name>[a-z_][a-z0-9_]*)"
    r"|(?P<op><=|>=|==|!=|[-+*/(),<>]))"
)
_COMPARISONS = ("<", "<=", ">", ">=", "==", "!=")
_FUNCTIONS = ("min", "max", "abs", "round")
_COMPUTED_FUNCTIONS = ("sum", "if")  # only in computed values
_INTEGER = re.compile(r"\d+", re.ASCII)


@contextmanager
def arithmetic() -> Iterator[None]:
    """Decimal context of decision D8: 28 digits, traps on invalid, division by zero, overflow."""
    with localcontext() as context:
        context.prec = 28
        context.rounding = ROUND_HALF_EVEN
        context.traps[InvalidOperation] = True
        context.traps[DivisionByZero] = True
        context.traps[Overflow] = True
        yield


class FormulaError(ValueError):
    """The formula text is invalid; `position` is the index of the offending character."""

    def __init__(self, position: int) -> None:
        super().__init__(f"formula invalid at position {position}")
        self.position = position


@dataclass(frozen=True, slots=True)
class _Num:
    value: Decimal


@dataclass(frozen=True, slots=True)
class _Name:
    name: str


@dataclass(frozen=True, slots=True)
class _Neg:
    operand: _Node


@dataclass(frozen=True, slots=True)
class _Binary:
    op: str
    left: _Node
    right: _Node


@dataclass(frozen=True, slots=True)
class _Call:
    function: str
    args: tuple[_Node, ...]


@dataclass(frozen=True, slots=True)
class _Round:
    operand: _Node
    digits: int


@dataclass(frozen=True, slots=True)
class _Sum:
    args: tuple[_Node, ...]


@dataclass(frozen=True, slots=True)
class _Compare:
    op: str
    left: _Node
    right: _Node


@dataclass(frozen=True, slots=True)
class _If:
    condition: _Compare
    then: _Node
    other: _Node


_Node = _Num | _Name | _Neg | _Binary | _Call | _Round | _Sum | _If


class _NoResult(Exception):
    """A `sum()` of which no argument counts; an outer `sum()` leaves such an argument out."""


@dataclass(frozen=True, slots=True)
class _Token:
    kind: str  # "number", "name", "op" or "end"
    text: str
    position: int


def _tokenize(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    index = 0
    while index < len(text):
        rest = text[index:]
        if not rest.strip():
            break
        match = _TOKEN.match(text, index)
        if match is None:
            raise FormulaError(index + len(rest) - len(rest.lstrip()))
        kind = match.lastgroup or "op"
        tokens.append(_Token(kind, match.group(kind), match.start(kind)))
        index = match.end()
    tokens.append(_Token("end", "", len(text)))
    return tokens


class _Parser:
    def __init__(self, tokens: list[_Token], computed: bool = False) -> None:
        self._computed = computed
        self._tokens = tokens
        self._index = 0
        self._depth = 0
        self.names: set[str] = set()

    @property
    def _current(self) -> _Token:
        return self._tokens[self._index]

    def _advance(self) -> _Token:
        token = self._tokens[self._index]
        self._index += 1
        return token

    def _is_op(self, *texts: str) -> bool:
        return self._current.kind == "op" and self._current.text in texts

    def _expect(self, text: str) -> None:
        if not self._is_op(text):
            raise FormulaError(self._current.position)
        self._advance()

    def _enter(self, token: _Token) -> None:
        self._depth += 1
        if self._depth > MAX_DEPTH:
            raise FormulaError(token.position)

    def parse(self) -> _Node:
        node = self._expr()
        if self._current.kind != "end":
            raise FormulaError(self._current.position)
        return node

    def _expr(self) -> _Node:
        node = self._term()
        while self._is_op("+", "-"):
            op = self._advance().text
            node = _Binary(op, node, self._term())
        return node

    def _term(self) -> _Node:
        node = self._unary()
        while self._is_op("*", "/"):
            op = self._advance().text
            node = _Binary(op, node, self._unary())
        return node

    def _unary(self) -> _Node:
        if self._is_op("-"):
            token = self._advance()
            self._enter(token)
            node = _Neg(self._unary())
            self._depth -= 1
            return node
        return self._atom()

    def _atom(self) -> _Node:
        token = self._current
        if token.kind == "number":
            self._advance()
            return _Num(_literal(token))
        if token.kind == "name":
            self._advance()
            if self._is_op("("):
                return self._call(token)
            self.names.add(token.text)
            return _Name(token.text)
        if self._is_op("("):
            self._advance()
            self._enter(token)
            node = self._expr()
            self._expect(")")
            self._depth -= 1
            return node
        raise FormulaError(token.position)

    def _call(self, name: _Token) -> _Node:
        if name.text not in _FUNCTIONS and not (
            self._computed and name.text in _COMPUTED_FUNCTIONS
        ):
            raise FormulaError(name.position)
        opening = self._advance()
        self._enter(opening)
        if name.text == "if":
            return self._if()
        args = [self._expr()]
        if name.text == "round":
            return self._round(args[0])
        while self._is_op(","):
            self._advance()
            args.append(self._expr())
        self._expect(")")
        self._depth -= 1
        if name.text == "sum":
            return _Sum(tuple(args))
        count = len(args)
        if (name.text == "abs" and count != 1) or (name.text != "abs" and count < 2):
            raise FormulaError(name.position)
        return _Call(name.text, tuple(args))

    def _round(self, operand: _Node) -> _Node:
        """The rest of `round(x`: a comma, a whole number of at most 10 digits and `)`."""
        self._expect(",")
        digits_token = self._current
        if digits_token.kind != "number" or not _INTEGER.fullmatch(digits_token.text):
            raise FormulaError(digits_token.position)
        digits = int(digits_token.text)
        self._advance()
        if digits > 10 or not self._is_op(")"):
            raise FormulaError(digits_token.position)
        self._advance()
        self._depth -= 1
        return _Round(operand, digits)

    def _if(self) -> _Node:
        """The rest of `if(`: a comparison, the only place for one, and two values."""
        left = self._expr()
        if not self._is_op(*_COMPARISONS):
            raise FormulaError(self._current.position)
        op = self._advance().text
        condition = _Compare(op, left, self._expr())
        self._expect(",")
        then = self._expr()
        self._expect(",")
        other = self._expr()
        self._expect(")")
        self._depth -= 1
        return _If(condition, then, other)


def _literal(token: _Token) -> Decimal:
    try:
        value = Decimal(token.text)
    except ArithmeticError:
        raise FormulaError(token.position) from None
    if value != 0 and abs(value.adjusted()) > MAX_LITERAL_EXPONENT:
        raise FormulaError(token.position)
    return value


@dataclass(frozen=True, slots=True)
class Computed:
    """The outcome of a computed value: None without a result; `incomplete` if a replacement
    went in or a `sum()` left an argument out."""

    value: Decimal | None
    incomplete: bool = False


@dataclass(frozen=True, slots=True)
class Formula:
    tree: _Node
    names: frozenset[str]

    def evaluate_computed(
        self,
        values: Mapping[str, Decimal | None],
        *,
        replacements: Mapping[str, Decimal] | None = None,
        strict: bool = False,
    ) -> Computed:
        """Evaluate with inputs that may be missing (no entry or None). Never raises.

        No result if no name of the formula has a real value. `strict` (a counter): no result
        as soon as one is missing. Otherwise a replacement stands in for a missing name; a
        name still missing outside every `sum()` gives no result, even in a branch of `if`
        that is not taken, and inside a `sum()` the argument that needs it is left out."""
        real = {name: values[name] for name in self.names if values.get(name) is not None}
        if self.names and not real:
            return Computed(None)
        missing = self.names - real.keys()
        if strict and missing:
            return Computed(None)
        substitutes = {
            name: value for name, value in (replacements or {}).items() if name in missing
        }
        known = {**real, **substitutes}
        missing -= substitutes.keys()
        if _unshielded(self.tree) & missing:
            return Computed(None)
        run = _Run(known, frozenset(missing), bool(substitutes))
        try:
            with arithmetic():
                result = _evaluate(self.tree, known, run)
        except (ArithmeticError, KeyError, TypeError, _NoResult):
            return Computed(None)
        if not isinstance(result, Decimal) or not result.is_finite():
            return Computed(None)
        if abs(result.adjusted()) > MAX_RESULT_EXPONENT:
            if result:  # exporters write plain digits: such a number would break them
                return Computed(None)
            result = Decimal(0)
        return Computed(result, run.incomplete)

    def evaluate(self, values: Mapping[str, Decimal]) -> Decimal:
        """Evaluate with the values of the named points; any trap is StageFailure."""
        try:
            with arithmetic():
                result = _evaluate(self.tree, values)
        except (ArithmeticError, KeyError, TypeError):
            raise StageFailure("formula_failed") from None
        if not isinstance(result, Decimal) or not result.is_finite():
            raise StageFailure("formula_failed")
        return result


@dataclass(slots=True)
class _Run:
    values: Mapping[str, Decimal]
    missing: frozenset[str]
    incomplete: bool = False


def _unshielded(node: _Node) -> frozenset[str]:
    """The names of `node` that are not inside a `sum()`."""
    if isinstance(node, _Name):
        return frozenset((node.name,))
    if isinstance(node, _Neg | _Round):
        return _unshielded(node.operand)
    if isinstance(node, _Binary):
        return _unshielded(node.left) | _unshielded(node.right)
    if isinstance(node, _Call):
        return frozenset().union(*(_unshielded(arg) for arg in node.args))
    if isinstance(node, _If):
        parts = (node.condition.left, node.condition.right, node.then, node.other)
        return frozenset().union(*(_unshielded(part) for part in parts))
    return frozenset()  # a number, or a sum(), which shields its names


def _compare(node: _Compare, values: Mapping[str, Decimal], run: _Run | None) -> bool:
    left = _evaluate(node.left, values, run)
    right = _evaluate(node.right, values, run)
    if node.op == "<":
        return left < right
    if node.op == "<=":
        return left <= right
    if node.op == ">":
        return left > right
    if node.op == ">=":
        return left >= right
    return (left == right) is (node.op == "==")


def _sum(node: _Sum, values: Mapping[str, Decimal], run: _Run | None) -> Decimal:
    assert run is not None  # only computed formulas have a sum
    counted: list[Decimal] = []
    for arg in node.args:
        if _unshielded(arg) & run.missing:
            run.incomplete = True
            continue
        try:
            counted.append(_evaluate(arg, values, run))
        except _NoResult:
            run.incomplete = True
    if not counted:
        raise _NoResult
    total = counted[0]
    for value in counted[1:]:
        total += value
    return total


def _evaluate(node: _Node, values: Mapping[str, Decimal], run: _Run | None = None) -> Decimal:
    if isinstance(node, _Num):
        return node.value
    if isinstance(node, _Name):
        value = values[node.name]
        if isinstance(value, bool) or not isinstance(value, Decimal):
            raise TypeError(node.name)
        return value
    if isinstance(node, _Neg):
        return -_evaluate(node.operand, values, run)
    if isinstance(node, _Binary):
        return _binary(node, values, run)
    if isinstance(node, _Round):
        value = _evaluate(node.operand, values, run)
        return value.quantize(Decimal(1).scaleb(-node.digits))  # InvalidOperation if too wide
    if isinstance(node, _Sum):
        return _sum(node, values, run)
    if isinstance(node, _If):
        taken = node.then if _compare(node.condition, values, run) else node.other
        return _evaluate(taken, values, run)
    args = [_evaluate(arg, values, run) for arg in node.args]
    if node.function == "abs":
        return abs(args[0])
    return min(args) if node.function == "min" else max(args)


def _binary(node: _Binary, values: Mapping[str, Decimal], run: _Run | None) -> Decimal:
    left = _evaluate(node.left, values, run)
    right = _evaluate(node.right, values, run)
    if node.op == "+":
        return left + right
    if node.op == "-":
        return left - right
    if node.op == "*":
        return left * right
    return left / right


@lru_cache(maxsize=512)
def parse_formula(text: str, *, computed: bool = False) -> Formula:
    """Parse a formula; raises FormulaError with the position of the first fault. `computed`
    allows the language of computed values (`sum`, comparisons, `if`)."""
    if len(text) > MAX_LENGTH:
        raise FormulaError(MAX_LENGTH)
    parser = _Parser(_tokenize(text), computed)
    tree = parser.parse()
    return Formula(tree, frozenset(parser.names))
