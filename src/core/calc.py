"""Working out a line that ends in ``=``.

The answer is shown greyed out after the ``=`` and kept with Tab (see
TextBoxItem). It reads plain text (``12*4``, ``3,5 × 2``, ``√2``, ``5!``) as
well as the LaTeX an equation writes out (``\\frac{1}{2}+\\sqrt[3]{8}``), and
is a parser of its own: nothing typed here is ever handed to Python.

Comma and point are both decimal marks, and the answer uses whichever the
calculation did. Angles are radians unless marked with ``°``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass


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
            elif name in _LATEX_SILENT:
                continue
            elif name in _LATEX_OPS:
                out.append(_LATEX_OPS[name])
            elif name in _LATEX_FRACS:
                out.append("frac")
            elif name == "sqrt":
                out.append("√")
            elif name in _FUNCTIONS:
                out.append(name)
            else:
                raise CalcError(f"\\{name}")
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
            out.append(_UNICODE_OPS.get(ch, ch))
            i += 1
    return out


def _split_name(word: str) -> list[str]:
    """A run of letters as names: ``pi``, ``sin``, or ``2pie`` as pi·e."""
    if word in _FUNCTIONS or word in _CONSTANTS:
        return [word]
    for size in range(len(word) - 1, 0, -1):
        if word[:size] in _CONSTANTS:
            return [word[:size], *_split_name(word[size:])]
    raise CalcError(word)


class _Parser:
    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens
        self.i = 0

    def peek(self) -> str | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def take(self, expected: str | None = None) -> str:
        token = self.peek()
        if token is None or (expected is not None and token != expected):
            raise CalcError(f"expected {expected or 'more'}")
        self.i += 1
        return token

    def expr(self) -> float:
        value = self.term()
        while self.peek() in ("+", "-"):
            right = self.term() if self.take() == "+" else -self.term()
            value += right
        return value

    def term(self) -> float:
        value = self.unary()
        while True:
            token = self.peek()
            if token in ("*", "/"):
                self.take()
                right = self.unary()
                if token == "/" and right == 0:
                    raise CalcError("division by zero")
                value = value * right if token == "*" else value / right
            elif token is not None and self._starts_factor(token):
                value *= self.power()  # 2π, 3(1+2), 2√2
            else:
                return value

    @staticmethod
    def _starts_factor(token: str) -> bool:
        # Two numbers side by side are not a product: "Room 12 3+4" is 3+4.
        return token in ("(", "[", "{", "√", "∛", "frac") or (
            token in _FUNCTIONS or token in _CONSTANTS
        )

    def unary(self) -> float:
        if self.peek() == "-":
            self.take()
            return -self.unary()
        if self.peek() == "+":
            self.take()
            return self.unary()
        return self.power()

    def power(self) -> float:
        base = self.postfix()
        if self.peek() == "^":
            self.take()
            exponent = self.unary()
            try:
                result = math.pow(base, exponent)
            except (OverflowError, ValueError) as exc:
                raise CalcError(str(exc)) from exc
            return result
        return base

    def postfix(self) -> float:
        value = self.primary()
        while self.peek() in ("!", "%", "°"):
            token = self.take()
            if token == "!":
                if value < 0 or value != int(value) or value > _MAX_FACTORIAL:
                    raise CalcError("factorial")
                value = float(math.factorial(int(value)))
            elif token == "%":
                value /= 100
            else:
                value = math.radians(value)
        return value

    def group(self) -> float:
        opener = self.take()
        closer = {"(": ")", "[": "]", "{": "}", "|": "|"}.get(opener)
        if closer is None:
            raise CalcError(f"unexpected {opener}")
        value = self.expr()
        self.take(closer)
        return abs(value) if opener == "|" else value

    def primary(self) -> float:
        token = self.peek()
        if token is None:
            raise CalcError("expected more")
        if token.startswith("#"):
            self.take()
            return float(token[1:])
        if token in _CONSTANTS:
            self.take()
            return _CONSTANTS[token]
        if token == "frac":
            self.take()
            num, den = self.group(), self.group()
            if den == 0:
                raise CalcError("division by zero")
            return num / den
        if token in ("√", "∛"):
            self.take()
            degree = 3.0 if token == "∛" else 2.0
            if token == "√" and self.peek() == "[":
                degree = self.group()
            return self._root(self.argument(), degree)
        if token in _FUNCTIONS:
            self.take()
            power = None
            if self.peek() == "^":  # \sin^2 x
                self.take()
                power = self.postfix()
            value = self._apply(_FUNCTIONS[token], self.argument())
            return value if power is None else math.pow(value, power)
        return self.group()

    def argument(self) -> float:
        """What a function applies to: sin(x)^2 squares the sine, sin x^2 doesn't."""
        return self.group() if self.peek() in ("(", "[", "{") else self.power()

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


def evaluate(source: str) -> float:
    """The value of *source*; CalcError if it is not a calculation."""
    tokens = _tokens(source)
    if not tokens:
        raise CalcError("empty")
    parser = _Parser(tokens)
    value = parser.expr()
    if parser.peek() is not None:
        raise CalcError(f"unexpected {parser.peek()}")
    if not math.isfinite(value):
        raise CalcError("not finite")
    return value


def format_number(value: float, comma: bool = False) -> tuple[str, str]:
    """*value* as (text, latex), rounded past float noise."""
    if value == 0:
        value = 0.0  # no "-0"
    text = f"{value:.12g}"
    if "e" in text:
        mantissa, exponent = text.split("e")
        exponent = str(int(exponent))
        plain = f"{mantissa}×10{exponent.translate(_TO_SUPERSCRIPT)}"
        latex = rf"{mantissa}\times 10^{{{exponent}}}"
    else:
        plain = latex = text
    if comma:
        plain, latex = plain.replace(".", ","), latex.replace(".", ",")
    return plain, latex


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
            value = evaluate(source)
        except (CalcError, OverflowError, ZeroDivisionError):
            continue
        comma = bool(re.search(r"\d,\d", source)) and "." not in source
        text, latex = format_number(value, comma)
        spaced = body.endswith(" ") and not line.endswith(" ")
        return Answer((" " if spaced else "") + text, latex)
    return None
