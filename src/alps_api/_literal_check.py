"""Finds literals that do not match their datatype (port of the Java library's LiteralCheck).

Such values are kept unchanged and only reported, because applications that compute with them would fail. rdflib
accepts any duration, so the XSD duration types are checked with their own patterns; other types use rdflib's
ill_typed flag.
"""

from __future__ import annotations

import bisect
import re

from rdflib import RDF, XSD, Graph, Literal, URIRef

from . import _iri_split
from .issues import LoadIssue, LoadIssueKind

# The XSD duration types: their XML Schema form, ASCII digits, and at most 2,147,483,647 years, months, days, hours
# and minutes each (Jena's limit; seconds have none); spaces, tabs, line feeds and carriage returns at either end
# (FORMAT.md in alps.conformance).
_WS = "[ \\t\\n\\r]*"
_DURATION = re.compile(_WS + r"-?P(?=[0-9]|T[0-9])(?:([0-9]+)Y)?(?:([0-9]+)M)?(?:([0-9]+)D)?"
                       r"(?:T(?=[0-9])(?:([0-9]+)H)?(?:([0-9]+)M)?(?:[0-9]+(?:\.[0-9]+)?S)?)?" + _WS)
_DAY_TIME = re.compile(_WS + r"-?P(?=[0-9]|T[0-9])(?:([0-9]+)D)?(?:T(?=[0-9])(?:([0-9]+)H)?(?:([0-9]+)M)?"
                       r"(?:[0-9]+(?:\.[0-9]+)?S)?)?" + _WS)
_YEAR_MONTH = re.compile(_WS + r"-?P(?=[0-9])(?:([0-9]+)Y)?(?:([0-9]+)M)?" + _WS)
_PATTERNS = {XSD.duration: _DURATION, XSD.dayTimeDuration: _DAY_TIME, XSD.yearMonthDuration: _YEAR_MONTH}
_INT_MAX = 2_147_483_647


def is_valid(literal: Literal) -> bool:
    datatype = literal.datatype
    if datatype is None or datatype in (XSD.string, RDF.langString):
        return True
    pattern = _PATTERNS.get(datatype)
    if pattern is not None:
        m = pattern.fullmatch(str(literal))
        return m is not None and all(_fits_int(g) for g in m.groups() if g is not None)
    return not literal.ill_typed


def check(raw: Graph, source_text: str | None, literal_lines: dict[str, int] | None = None) -> list[LoadIssue]:
    """One issue per distinct (value, datatype), ordered by line. The line of a value is the one the parser names
    (``literal_lines``, see _literal_lines), else that of its first occurrence in the source text."""
    found: dict[tuple[str, str], list] = {}  # (value, datatype) -> [property, element, count]
    for s, p, o in raw:
        if isinstance(o, Literal) and not is_valid(o):
            element = f"<{s}>" if isinstance(s, URIRef) else "a blank node"
            entry = found.setdefault((str(o), str(o.datatype)), [_local_name(str(p)), element, 0])
            if element < entry[1]:  # name the same element whatever order the graph lists statements in
                entry[0], entry[1] = _local_name(str(p)), element
            entry[2] += 1
    issues = []
    line_ends = [m.start() for m in re.finditer("\n", source_text)] if found and source_text else []
    for (value, datatype), (prop, element, count) in found.items():
        detail = f"for {_short(datatype)} in {prop} of {element}"
        line = (literal_lines or {}).get(value) or _line_of(source_text, value, line_ends)
        issues.append(LoadIssue(LoadIssueKind.LITERAL_INVALID, line, value, "", count,
                                detail))
    issues.sort(key=lambda i: (i.line or 10**9, i.original))
    return issues


def _fits_int(digits: str) -> bool:
    digits = digits.lstrip("0")
    return len(digits) <= 10 and int(digits or "0") <= _INT_MAX  # Python refuses to read very long numbers


def _short(datatype: str) -> str:
    return "xsd:" + datatype[len(str(XSD)):] if datatype.startswith(str(XSD)) else f"<{datatype}>"


def _local_name(iri: str) -> str:
    return _iri_split.local_name(iri)


def _line_of(text: str | None, value: str, line_ends: list[int]) -> int:
    if not text or not value:
        return 0
    at = text.find(value)
    return bisect.bisect_left(line_ends, at) + 1 if at >= 0 else 0
