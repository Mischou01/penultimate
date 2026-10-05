"""Working out a line that ends in ``=``.

The answer is shown greyed out after the ``=`` and kept with Tab (see
TextBoxItem). It reads plain text (``12*4``, ``3,5 × 2``, ``√2``, ``5!``) as
well as the LaTeX an equation writes out (``\\frac{1}{2}+\\sqrt[3]{8}``), and
is a parser of its own: nothing typed here is ever handed to Python.

Comma and point are both decimal marks, and the answer uses whichever the
calculation did. Angles are radians unless marked with ``°``.

An answer is only as precise as the numbers typed (significant figures, the
school rule): ``3,5 × 2,14 = 7,5`` and ``2,0 × 3 = 6,0``. Whole numbers and
constants are exact, so ``1/3`` gets six figures and ``2^10`` all of its own.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal


class CalcError(ValueError):
    pass


@dataclass(frozen=True)
class Answer:
    text: str  # as it goes after the "=" in text, spacing included
    latex: str  # the same number for an equation


_FUNCTIONS = {
    "sqrt": math.sqrt,
    "cbrt": math.cbrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "cot": lambda x: 1 / math.tan(x),
    "sec": lambda x: 1 / math.cos(x),
    "csc": lambda x: 1 / math.sin(x),
    "arcsin": math.asin,
    "arccos": math.acos,
    "arctan": math.atan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "sinh": math.sinh,
    "cosh": math.cosh,
    "tanh": math.tanh,
    "ln": math.log,
    "log": math.log10,
    "lg": math.log10,
    "exp": math.exp,
    "abs": abs,
}
_CONSTANTS = {"pi": math.pi, "π": math.pi, "e": math.e, "τ": math.tau, "tau": math.tau}

_LATEX_OPS = {
    "cdot": "*", "times": "*", "ast": "*", "div": "/", "%": "%", "pi": "π",
    "tau": "τ", "lvert": "|", "rvert": "|", "vert": "|", "mid": "|",
    "lbrace": "{", "rbrace": "}",
}
_LATEX_SILENT = {
    "left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl",
    "Bigr", "biggl", "biggr", "Biggl", "Biggr", ",", ";", ":", "!", " ",
    "quad", "qquad", "displaystyle", "textstyle",
}
_LATEX_FRACS = {"frac", "dfrac", "tfrac", "cfrac"}
_BIG_OPS = {"sum": "sum", "prod": "prod", "∑": "sum", "∏": "prod"}
_UNICODE_OPS = {
    "×": "*", "·": "*", "⋅": "*", "∙": "*", "÷": "/", ":": "/", "−": "-",
    "√": "√", "∛": "∛",
}
_SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")
_TO_SUPERSCRIPT = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")
_DEGREE_RE = re.compile(r"\^\s*(?:\{\s*\\circ\s*\}|\\circ)")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?|[.,]\d+")
_NAME_RE = re.compile(r"[A-Za-z]+")
_MAX_FACTORIAL = 170  # the largest that still fits a float
_MAX_STEPS = 20_000  # terms a sum or product may add up, nested ones included
_EXACT_FIGURES = 6  # for an answer from whole numbers that isn't one
_EXACT_DIGITS = 15  # a whole answer this long is still shown in full


@dataclass(frozen=True)
class _Num:
    """A value and how precisely it is known.

    *sig* is its significant figures, what a product keeps; *place* is the
    power of ten of its last certain digit, what a sum keeps. Exact numbers
    have sig inf and place -inf.
    """

    value: float
    sig: float = math.inf
    place: float = -math.inf


def _magnitude(value: float) -> int:
    return math.floor(math.log10(abs(value)))


def _by_sig(value: float, sig: float) -> _Num:
    if math.isinf(sig) or value == 0:
        return _Num(value, sig)
    return _Num(value, sig, _magnitude(value) - sig + 1)


def _by_place(value: float, place: float) -> _Num:
    if math.isinf(place):
        return _Num(value)
    sig = _magnitude(value) - place + 1 if value else 1
    return _Num(value, max(sig, 1), place)


def _literal(token: str) -> _Num:
    digits = token[1:]
    if "." not in digits:
        return _Num(float(digits))
    whole, decimals = digits.split(".")
    figures = len((whole + decimals).lstrip("0")) or 1
    return _Num(float(digits), figures, -len(decimals))


def _tokens(source: str) -> list[str]:
    source = _DEGREE_RE.sub("°", source)
    out: list[str] = []
    i = 0
    while i < len(source):
        ch = source[i]
        if ch.isspace():
            i += 1
        elif m := _NUMBER_RE.match(source, i):
            out.append("#" + m.group().replace(",", "."))
            i = m.end()
        elif ch == "\\":
            m = _NAME_RE.match(source, i + 1)
            name = m.group() if m else source[i + 1 : i + 2]
            i += 1 + len(name)
            if name in ("operatorname", "mathrm", "text", "mathit"):
                close = source.find("}", i)
                if source[i : i + 1] != "{" or close < 0:
                    raise CalcError(name)
                out.append(source[i + 1 : close].strip())
                i = close + 1
            elif name not in _LATEX_SILENT:
                out.append(_latex_command(name))
        elif ch in "⁰¹²³⁴⁵⁶⁷⁸⁹⁻":
            j = i
            while j < len(source) and source[j] in "⁰¹²³⁴⁵⁶⁷⁸⁹⁻":
                j += 1
            out += ["^", "{", *_tokens(source[i:j].translate(_SUPERSCRIPT)), "}"]
            i = j
        elif m := _NAME_RE.match(source, i):
            out += _split_name(m.group())
            i = m.end()
        else:
            out.append(_BIG_OPS.get(ch) or _UNICODE_OPS.get(ch, ch))
            i += 1
    return out


def _latex_command(name: str) -> str:
    if name in _LATEX_OPS:
        return _LATEX_OPS[name]
    if name in _LATEX_FRACS:
        return "frac"
    if name in _BIG_OPS:
        return _BIG_OPS[name]
    if name == "sqrt":
        return "√"
    if name in _FUNCTIONS:
        return name
    raise CalcError(f"\\{name}")


def _split_name(word: str) -> list[str]:
    """A run of letters as names: ``pi``, ``sin``, or ``2pie`` as pi·e.

    A lone other letter is a variable, ``$i``, which only a sum or product
    gives a value.
    """
    if word in _FUNCTIONS or word in _CONSTANTS:
        return [word]
    for size in range(len(word) - 1, 0, -1):
        if word[:size] in _CONSTANTS:
            return [word[:size], *_split_name(word[size:])]
    if len(word) == 1:
        return ["$" + word]
    raise CalcError(word)


class _Parser:
    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens
        self.i = 0
        self.variables: dict[str, _Num] = {}
        self.steps = 0

    def peek(self) -> str | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def take(self, expected: str | None = None) -> str:
        token = self.peek()
        if token is None or (expected is not None and token != expected):
            raise CalcError(f"expected {expected or 'more'}")
        self.i += 1
        return token

    def expr(self) -> _Num:
        value = self.term()
        while self.peek() in ("+", "-"):
            sign = 1 if self.take() == "+" else -1
            value = _add(value, self.term(), sign)
        return value

    def term(self) -> _Num:
        value = self.unary()
        while True:
            token = self.peek()
            if token in ("*", "/"):
                self.take()
                right = self.unary()
                if token == "/" and right.value == 0:
                    raise CalcError("division by zero")
                value = _multiply(value, right if token == "*" else replace(right, value=1 / right.value))
            elif token is not None and self._starts_factor(token):
                value = _multiply(value, self.power())  # 2π, 3(1+2), 2√2
            else:
                return value

    @staticmethod
    def _starts_factor(token: str) -> bool:
        # Two numbers side by side are not a product: "Room 12 3+4" is 3+4.
        return token in ("(", "[", "{", "√", "∛", "frac", "sum", "prod") or (
            token in _FUNCTIONS or token in _CONSTANTS or token.startswith("$")
        )

    def unary(self) -> _Num:
        if self.peek() == "-":
            self.take()
            value = self.unary()
            return replace(value, value=-value.value)
        if self.peek() == "+":
            self.take()
            return self.unary()
        return self.power()

    def power(self) -> _Num:
        base = self.postfix()
        if self.peek() == "^":
            self.take()
            exponent = self.unary()
            try:
                result = math.pow(base.value, exponent.value)
            except (OverflowError, ValueError) as exc:
                raise CalcError(str(exc)) from exc
            return _by_sig(result, min(base.sig, exponent.sig))
        return base

    def postfix(self) -> _Num:
        value = self.primary()
        while self.peek() in ("!", "%", "°"):
            token = self.take()
            v = value.value
            if token == "!":
                if v < 0 or v != int(v) or v > _MAX_FACTORIAL:
                    raise CalcError("factorial")
                v = float(math.factorial(int(v)))
            elif token == "%":
                v /= 100
            else:
                v = math.radians(v)
            value = _by_sig(v, value.sig)
        return value

    def group(self) -> _Num:
        opener = self.take()
        closer = {"(": ")", "[": "]", "{": "}", "|": "|"}.get(opener)
        if closer is None:
            raise CalcError(f"unexpected {opener}")
        value = self.expr()
        self.take(closer)
        return replace(value, value=abs(value.value)) if opener == "|" else value

    def primary(self) -> _Num:
        token = self.peek()
        if token is None:
            raise CalcError("expected more")
        if token.startswith("#"):
            self.take()
            return _literal(token)
        if token.startswith("$"):
            self.take()
            if token not in self.variables:
                raise CalcError(token[1:])
            return self.variables[token]
        if token in _CONSTANTS:
            self.take()
            return _Num(_CONSTANTS[token])
        if token == "frac":
            self.take()
            num, den = self.group(), self.group()
            if den.value == 0:
                raise CalcError("division by zero")
            return _multiply(num, replace(den, value=1 / den.value))
        if token in ("√", "∛"):
            self.take()
            degree = _Num(3.0 if token == "∛" else 2.0)
            if token == "√" and self.peek() == "[":
                degree = self.group()
            value = self.argument()
            return _by_sig(self._root(value.value, degree.value), min(value.sig, degree.sig))
        if token in _FUNCTIONS:
            self.take()
            power = None
            if self.peek() == "^":  # \sin^2 x
                self.take()
                power = self.postfix()
            value = self.argument()
            result = self._apply(_FUNCTIONS[token], value.value)
            if power is not None:
                result = math.pow(result, power.value)
            return _by_sig(result, value.sig)
        if token in ("sum", "prod"):
            self.take()
            return self.big_operator(token)
        return self.group()

    def argument(self) -> _Num:
        """What a function applies to: sin(x)^2 squares the sine, sin x^2 doesn't."""
        return self.group() if self.peek() in ("(", "[", "{") else self.power()

    def big_operator(self, op: str) -> _Num:
        """``\\sum_{i=1}^{n}`` and ``\\prod``, over the term that follows."""
        self.take("_")
        self.take("{")
        name = self.take()
        if not name.startswith("$"):
            raise CalcError("no index")
        self.take("=")
        low = self.expr().value
        self.take("}")
        self.take("^")
        high = (self.group() if self.peek() in ("(", "[", "{") else self.primary()).value
        if low != int(low) or high != int(high):
            raise CalcError("bounds")
        count = int(high) - int(low) + 1
        self.steps += max(count, 1)
        if self.steps > _MAX_STEPS:
            raise CalcError("too many terms")
        outer = self.variables.get(name)
        body = self.i
        total = _Num(0.0 if op == "sum" else 1.0)
        for k in range(int(low), int(high) + 1) if count > 0 else [int(low)]:
            self.variables[name] = _Num(float(k))
            self.i = body
            value = self.term()
            if count > 0:
                total = _add(total, value, 1) if op == "sum" else _multiply(total, value)
        if outer is None:
            del self.variables[name]
        else:
            self.variables[name] = outer
        if not math.isfinite(total.value):
            raise CalcError("not finite")
        return total

    @staticmethod
    def _root(value: float, degree: float) -> float:
        if degree == 0:
            raise CalcError("root of degree 0")
        if value < 0 and degree % 2 == 1:
            return -math.pow(-value, 1 / degree)
        if value < 0:
            raise CalcError("even root of a negative")
        return math.pow(value, 1 / degree)

    @staticmethod
    def _apply(fn, value: float) -> float:
        try:
            return float(fn(value))
        except (ValueError, OverflowError, ZeroDivisionError) as exc:
            raise CalcError(str(exc)) from exc


def _add(a: _Num, b: _Num, sign: int) -> _Num:
    return _by_place(a.value + sign * b.value, max(a.place, b.place))


def _multiply(a: _Num, b: _Num) -> _Num:
    value = a.value * b.value
    if not math.isfinite(value):
        raise CalcError("not finite")
    return _by_sig(value, min(a.sig, b.sig))


def evaluate(source: str) -> float:
    """The value of *source*; CalcError if it is not a calculation."""
    return _evaluate(source).value


def _evaluate(source: str) -> _Num:
    tokens = _tokens(source)
    if not tokens:
        raise CalcError("empty")
    parser = _Parser(tokens)
    value = parser.expr()
    if parser.peek() is not None:
        raise CalcError(f"unexpected {parser.peek()}")
    if not math.isfinite(value.value):
        raise CalcError("not finite")
    return value


def format_number(
    value: float, comma: bool = False, sig: float = math.inf, place: float = -math.inf
) -> tuple[str, str]:
    """*value* as (text, latex), to *sig* significant figures.

    A zero has no figures of its own, so *place* says how many decimals it
    keeps: 1,5 - 1,5 = 0,0.
    """
    exact = math.isinf(sig)
    if value == 0:
        value = 0.0  # no "-0"
        plain = latex = f"{value:.{max(0, -place) if math.isfinite(place) else 0}f}"
    elif exact and value.is_integer() and abs(value) < 10**_EXACT_DIGITS:
        plain = latex = str(int(value))
    else:
        figures = _EXACT_FIGURES if exact else max(1, int(sig))
        mantissa, exponent = _round_half_up(value, figures)
        if -5 <= exponent < 12:
            plain = f"{Decimal(mantissa).scaleb(exponent):.{max(0, figures - 1 - exponent)}f}"
            if exact and "." in plain:
                plain = plain.rstrip("0").rstrip(".")
            latex = plain
        else:
            if exact and "." in mantissa:
                mantissa = mantissa.rstrip("0").rstrip(".")
            plain = f"{mantissa}×10{str(exponent).translate(_TO_SUPERSCRIPT)}"
            latex = rf"{mantissa}\times 10^{{{exponent}}}"
    if comma:
        plain, latex = plain.replace(".", ","), latex.replace(".", ",")
    return plain, latex


def _round_half_up(value: float, figures: int) -> tuple[str, int]:
    """Mantissa and exponent of *value* to *figures*, a 5 rounding up as taught."""
    digits = Decimal(repr(value))
    exponent = digits.adjusted()
    quantum = Decimal(1).scaleb(1 - figures)
    mantissa = digits.scaleb(-exponent).quantize(quantum, ROUND_HALF_UP)
    if abs(mantissa) >= 10:  # 9,96 → 10
        exponent += 1
        mantissa = (mantissa / 10).quantize(quantum, ROUND_HALF_UP)
    return f"{mantissa:f}", exponent


def _is_calculation(source: str) -> bool:
    """More than a lone number: "2024 =" is a heading, not a sum."""
    return not re.fullmatch(r"\s*[-+−]?\s*[\d.,]+\s*", source)


def _starts(source: str) -> list[int]:
    """Where a calculation at the end of *source* could begin, longest first.

    After prose or a ``=``, never mid-number or after an operator: a sum that
    fails as a whole must not fall back to its last few terms.
    """
    starts = [0]
    for i in range(1, len(source)):
        before = source[:i].rstrip()
        if (
            before
            and (source[i - 1].isspace() or source[i - 1] in ":=;")
            and not source[i].isspace()
            and (before[-1].isalnum() or before[-1] in ":=;,.?!")
            # "a - 3*2" subtracts from the a it can't read; it isn't -6.
            and not (source[i] in "+-−" and before[-1].isalnum())
        ):
            starts.append(i)
    return starts


def answer(line: str) -> Answer | None:
    """The answer to *line* if it is a calculation ending in ``=``, else None.

    Only the end of the line is read, so prose before the sum is fine:
    "Rent is 3 × 420 =" works out 3 × 420.
    """
    body = line.rstrip()
    if not body.endswith("=") or len(body) > 2000:
        return None
    body = body[:-1]
    for start in _starts(body):
        source = body[start:]
        if not source.strip() or not _is_calculation(source):
            continue
        try:
            value = _evaluate(source)
        except (CalcError, OverflowError, ZeroDivisionError):
            continue
        comma = bool(re.search(r"\d,\d", source)) and "." not in source
        text, latex = format_number(value.value, comma, value.sig, value.place)
        spaced = body.endswith(" ") and not line.endswith(" ")
        return Answer((" " if spaced else "") + text, latex)
    return None
