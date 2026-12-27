"""Small helpers that behave like the Java operations the Java port of SiSi uses, so both give identical results
and messages: number formatting and parsing, whitespace handling, and Math.max/min/round."""

from __future__ import annotations

import math
import re
from decimal import ROUND_HALF_UP, Decimal

_JAVA_WHITESPACE = re.compile(r"[ \t\n\x0b\f\r]+")  # Java's \s
_JAVA_DOUBLE = re.compile(r"[+-]?(NaN|Infinity|(([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?))[fFdD]?")


def trim(s: str) -> str:
    """String.trim(): removes characters up to U+0020 at both ends."""
    start, end = 0, len(s)
    while start < end and s[start] <= " ":
        start += 1
    while end > start and s[end - 1] <= " ":
        end -= 1
    return s[start:end]


def collapse_whitespace(s: str) -> str:
    """s.replaceAll("\\s+", " ")."""
    return _JAVA_WHITESPACE.sub(" ", s)


def parse_double(text: str) -> float | None:
    """Double.parseDouble (decimal forms); None where Java throws a NumberFormatException."""
    t = trim(text)
    if not _JAVA_DOUBLE.fullmatch(t):
        return None
    t = t.rstrip("fFdD")
    if t.lstrip("+-") == "Infinity":
        return -math.inf if t.startswith("-") else math.inf
    if t.lstrip("+-") == "NaN":
        return math.nan
    return float(t)


def double_to_string(x: float) -> str:
    """Double.toString(x): the shortest digits that identify x, as 0.875, 1.0, 1.0E-7 or 1.234E7."""
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "-0.0" if math.copysign(1, x) < 0 else "0.0"
    a = abs(x)
    sign = "-" if x < 0 else ""
    if a == 5e-324:
        return sign + "4.9E-324"  # Java's special case for the smallest double
    digits, exponent = _shortest_digits(a)
    if 1e-3 <= a < 1e7:
        point = exponent + 1  # digits before the decimal point
        if point <= 0:
            text = "0." + "0" * (-point) + digits
        elif point >= len(digits):
            text = digits + "0" * (point - len(digits)) + ".0"
        else:
            text = digits[:point] + "." + digits[point:]
        return sign + text
    mantissa = digits[0] + "." + (digits[1:] or "0")
    return f"{sign}{mantissa}E{exponent}"


def _shortest_digits(a: float) -> tuple[str, int]:
    """The shortest decimal digits of a positive double and the exponent of the first digit."""
    shortest = repr(a)  # Python's repr is the shortest round-trip form, like Java 19+
    if "e" in shortest or "E" in shortest:
        m, _, e = shortest.lower().partition("e")
        digits = m.replace(".", "").lstrip("0")
        return digits.rstrip("0") or "0", int(e)
    int_part, _, frac = shortest.partition(".")
    if int_part.strip("0"):
        digits = (int_part.lstrip("0") + frac).rstrip("0")
        return digits or "0", len(int_part.lstrip("0")) - 1
    lead = len(frac) - len(frac.lstrip("0"))
    return frac.lstrip("0").rstrip("0") or "0", -(lead + 1)


def fixed(x: float, decimals: int) -> str:
    """String.format(Locale.ROOT, "%.Nf", x): rounds the shortest decimal form half-up."""
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    quantum = Decimal(1).scaleb(-decimals)
    return str(Decimal(repr(x)).quantize(quantum, rounding=ROUND_HALF_UP))


def jmax(a: float, b: float) -> float:
    """Math.max: NaN wins."""
    if a != a or b != b:
        return math.nan
    return a if a >= b else b


def jmin(a: float, b: float) -> float:
    """Math.min: NaN wins."""
    if a != a or b != b:
        return math.nan
    return a if a <= b else b


def jround(x: float) -> int:
    """Math.round: half up."""
    return math.floor(x + 0.5)


def stream_sum(values) -> float:
    """DoubleStream.sum(): Java's compensated summation, which can differ in the last digit from a plain sum."""
    total = 0.0
    compensation = 0.0
    simple = 0.0
    for v in values:
        tmp = v - compensation
        velvel = total + tmp
        compensation = (velvel - total) - tmp
        total = velvel
        simple += v
    result = total - compensation
    if math.isnan(result) and math.isinf(simple):
        return simple
    return result
