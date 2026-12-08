"""Repairs invalid IRIs in JSON-LD text before it is parsed (port of the Java library's JsonLdIriRepair).

Repaired: the values of @id, @type, @base and @vocab, term definitions inside @context, and compact IRIs used as
keys. Never touched: @value and other literal values. Uses the same encoding as the RDF/XML repair.
"""

from __future__ import annotations

import json
from typing import Any

from ._iri_repair import ScanResult, encode
from .issues import LoadIssue, LoadIssueKind

_IRI_KEYWORDS = {"@id", "@type", "@base", "@vocab"}
_WALKED_KEYWORDS = {"@list", "@set", "@graph", "@reverse", "@included", "@nest"}


def scan_json_ld(text: str, repair: bool) -> ScanResult:
    """Scans JSON-LD text for invalid IRIs (see scan_rdf_xml for the meaning of ``repair``)."""
    root = json.loads(text)
    counts: dict[str, int] = {}
    repaired = _walk(root, False, counts)
    kind = LoadIssueKind.IRI_REPAIRED if repair else LoadIssueKind.IRI_INVALID
    issues = [LoadIssue(kind, _line_of(text, original), original, encode(original), n)
              for original, n in counts.items()]
    out = json.dumps(repaired, ensure_ascii=False) if repair and issues else text
    return ScanResult(out, issues)


def _walk(element: Any, in_context: bool, counts: dict[str, int]) -> Any:
    if isinstance(element, list):
        return [_walk(e, in_context, counts) for e in element]
    if not isinstance(element, dict):
        return element
    copy: dict[str, Any] = {}
    for key, value in element.items():
        if key in _IRI_KEYWORDS:
            new_value = _repair_strings(value, counts)
        elif key == "@context":
            new_value = _walk(value, True, counts)
        elif key.startswith("@"):
            new_value = _walk(value, in_context, counts) if key in _WALKED_KEYWORDS else value
        elif in_context and isinstance(value, str):
            new_value = _repair_strings(value, counts)  # "term": "http://..." mapping in a context
        else:
            new_value = _walk(value, in_context, counts)
        new_key = key if key.startswith("@") or ":" not in key else _repair_string(key, counts)
        if new_key in copy:  # a repaired key now equals an existing one: merge the values
            existing = copy[new_key]
            copy[new_key] = (existing if isinstance(existing, list) else [existing]) + (
                new_value if isinstance(new_value, list) else [new_value])
        else:
            copy[new_key] = new_value
    return copy


def _repair_strings(value: Any, counts: dict[str, int]) -> Any:
    if isinstance(value, str):
        return _repair_string(value, counts)
    if isinstance(value, list):
        return [_repair_strings(v, counts) for v in value]
    return value


def _repair_string(iri: str, counts: dict[str, int]) -> str:
    fixed = encode(iri)
    if fixed != iri:
        counts[iri] = counts.get(iri, 0) + 1
    return fixed


def _line_of(text: str, original: str) -> int:
    at = text.find(json.dumps(original, ensure_ascii=False))
    return text.count("\n", 0, at) + 1 if at >= 0 else 0
