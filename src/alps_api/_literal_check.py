"""Finds literals that do not match their datatype (port of the Java library's LiteralCheck).

Such values are kept unchanged and only reported, because applications that compute with them would fail. rdflib
accepts any duration, so the XSD duration types are checked with their own patterns; other types use rdflib's
ill_typed flag.
"""

from __future__ import annotations

import re

from rdflib import RDF, XSD, Graph, Literal, URIRef

from .issues import LoadIssue, LoadIssueKind

_DURATION = re.compile(r"-?P(?=\d|T\d)(\d+Y)?(\d+M)?(\d+D)?(T(?=\d)(\d+H)?(\d+M)?(\d+(\.\d+)?S)?)?")
_DAY_TIME = re.compile(r"-?P(?=\d|T\d)(\d+D)?(T(?=\d)(\d+H)?(\d+M)?(\d+(\.\d+)?S)?)?")
_YEAR_MONTH = re.compile(r"-?P(?=\d)(\d+Y)?(\d+M)?")
_PATTERNS = {XSD.duration: _DURATION, XSD.dayTimeDuration: _DAY_TIME, XSD.yearMonthDuration: _YEAR_MONTH}


def is_valid(literal: Literal) -> bool:
    datatype = literal.datatype
    if datatype is None or datatype in (XSD.string, RDF.langString):
        return True
    pattern = _PATTERNS.get(datatype)
    if pattern is not None:
        return pattern.fullmatch(str(literal).strip()) is not None
    return not literal.ill_typed


def check(raw: Graph, source_text: str | None) -> list[LoadIssue]:
    """One issue per distinct (value, datatype), ordered by line."""
    found: dict[tuple[str, str], list] = {}  # (value, datatype) -> [property, element, count]
    for s, p, o in raw:
        if isinstance(o, Literal) and not is_valid(o):
            element = f"<{s}>" if isinstance(s, URIRef) else "a blank node"
            entry = found.setdefault((str(o), str(o.datatype)), [_local_name(str(p)), element, 0])
            if element < entry[1]:  # name the same element whatever order the graph lists statements in
                entry[0], entry[1] = _local_name(str(p)), element
            entry[2] += 1
    issues = []
    for (value, datatype), (prop, element, count) in found.items():
        detail = f"for {_short(datatype)} in {prop} of {element}"
        issues.append(LoadIssue(LoadIssueKind.LITERAL_INVALID, _line_of(source_text, value), value, "", count,
                                detail))
    issues.sort(key=lambda i: (i.line or 10**9, i.original))
    return issues


def _short(datatype: str) -> str:
    return "xsd:" + datatype[len(str(XSD)):] if datatype.startswith(str(XSD)) else f"<{datatype}>"


def _local_name(iri: str) -> str:
    return re.split(r"[#/]", iri)[-1]


def _line_of(text: str | None, value: str) -> int:
    if not text or not value:
        return 0
    at = text.find(value)
    return text.count("\n", 0, at) + 1 if at >= 0 else 0
