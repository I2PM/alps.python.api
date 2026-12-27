"""Repairs invalid IRIs in RDF/XML text before it is parsed (port of the Java library's IriRepair).

Only places that hold IRIs are touched: rdf:about, rdf:resource, rdf:ID, rdf:datatype (for every prefix bound to
the RDF namespace), xml:base, namespace declarations and <!ENTITY> definitions. Entity and character references are
left as they are. The same invalid IRI is always repaired the same way, so repaired IRIs are stable across loads.
"""

from __future__ import annotations

import bisect
import codecs
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

from . import _java_charsets, _limits
from .issues import LoadIssue, LoadIssueKind

RDF_NS = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"

_RDF_PREFIX = re.compile(r"xmlns:([\w.-]+)\s*=\s*([\"'])(?:" + re.escape(RDF_NS) + r"|&rdf;)\2")
_ENTITY = re.compile(r"<!ENTITY\s+[^\s\"'<>&;%]+\s+(?:\"([^\"]*)\"|'([^']*)')\s*>", re.ASCII)
# after a space: an attribute that may hold an IRI (for the prefixes of RDF, see _iri_attributes), up to its value
_IRI_ATTRIBUTE = re.compile(
    r"(?<=\s)([\w.-]+:(?:about|resource|ID|datatype)|xml:base|xmlns(?::[\w.-]+)?)\s*=\s*([\"'])")
_XML_ENCODING = re.compile(r"^<\?xml[^>]*encoding\s*=\s*[\"']([\w.:-]+)[\"']", re.ASCII)  # \w as in Java
_REFERENCE = re.compile(r"&#?[\w.:-]+;", re.ASCII)

#: Characters that are never allowed in an IRI (except brackets in an IPv6 host).
_FORBIDDEN = set(" \t\r\n[]{}|\\^`\"<>")


@dataclass(frozen=True)
class ScanResult:
    """The (possibly) repaired text and one issue per distinct invalid IRI."""

    text: str
    issues: list[LoadIssue]


def decode(data: bytes) -> str:
    """Decodes RDF/XML bytes as Java does: honoring a byte order mark, else the XML declaration's encoding (UTF-8 if
    there is none or Java does not know it). Bytes that are not valid in the charset become U+FFFD."""
    if data.startswith(codecs.BOM_UTF8):
        return data[3:].decode("utf-8", errors="replace")
    if data.startswith(codecs.BOM_UTF16_BE):
        return data[2:].decode("utf-16-be", errors="replace")
    if data.startswith(codecs.BOM_UTF16_LE):
        return data[2:].decode("utf-16-le", errors="replace")
    head = data[:200].decode("latin-1")
    match = _XML_ENCODING.search(head)
    name = match.group(1).lower() if match else "utf-8"
    table = _java_charsets.BY_NAME.get(name)
    if table is not None:
        return _decode_single_byte(data, table)
    encoding = _java_charsets.UNICODE.get(name)
    if encoding is None:
        # Charsets beyond the generated tables (East Asian ones, for example): Python's codec of the same name
        try:
            encoding = codecs.lookup(name).name
        except LookupError:
            encoding = "utf-8"  # as Java, which keeps UTF-8 for a charset it does not know
    return data.decode(encoding, errors="replace")


@lru_cache(maxsize=None)
def _single_byte_map(index: int) -> dict[int, str]:
    table = _java_charsets.TABLES[index]
    offset = 256 - len(table)
    return {offset + b: c for b, c in enumerate(table)}


def _decode_single_byte(data: bytes, index: int) -> str:
    """Java's decoding of a single-byte charset, from the table Java generated (tools/JavaCharsets.java)."""
    return data.decode("latin-1").translate(_single_byte_map(index))


def encode(iri: str) -> str:
    """Percent-encodes the characters that make an IRI invalid; leaves entity and character references alone."""
    host = _ipv6_host_range(iri)
    out: list[str] = []
    i = 0
    while i < len(iri):
        c = iri[i]
        if c == "&":
            reference = _REFERENCE.match(iri, i)
            if reference is not None:
                out.append(reference.group())  # &entity; or &#123;
                i = reference.end()
                continue
        in_ipv6_host = host[0] <= i < host[1]
        if c == "%" and not (i + 2 < len(iri) and _is_hex(iri[i + 1]) and _is_hex(iri[i + 2])):
            out.append("%25")
        elif (c in _FORBIDDEN and not (c in "[]" and in_ipv6_host)) or ord(c) < 0x20 or ord(c) == 0x7F:
            out.append(f"%{ord(c):02X}")
        else:
            out.append(c)
        i += 1
    return "".join(out)


def scan_rdf_xml(text: str, repair: bool) -> ScanResult:
    """Scans RDF/XML text for invalid IRIs.

    With ``repair`` the result holds the repaired text and IRI_REPAIRED issues; without, the text is unchanged and
    the issues are IRI_INVALID (strict mode). Raises ValueError for a document type declaration that does not end.
    """
    # spans: (start, end, inside an <!ENTITY> definition)
    spans = [(start, end, False) for start, end in _iri_attributes(text, _rdf_prefixes(text))]
    dtd = _limits.doctype(text)
    if dtd is not None:
        spans += [(*m.span(m.lastindex or 0), True) for m in _ENTITY.finditer(text, dtd.start, dtd.end)]
    spans.sort()

    line_starts = [0] + [i + 1 for i, ch in enumerate(text) if ch == "\n"]
    found: dict[str, list] = {}  # original -> [line, repaired, count]
    out: list[str] = []
    pos = 0
    for start, end, in_entity in spans:
        if start < pos:
            continue  # overlapping match (cannot normally happen)
        value = text[start:end]
        fixed = encode(value)
        out.append(text[pos:start])
        if fixed != value:
            entry = found.setdefault(value, [bisect.bisect_right(line_starts, start), fixed, 0])
            entry[2] += 1
            # In a DTD entity value '%' starts a parameter entity reference; write it as a character reference.
            written = fixed.replace("%", "&#37;") if in_entity else fixed
            out.append(written if repair else value)
        else:
            out.append(value)
        pos = end
    out.append(text[pos:])

    kind = LoadIssueKind.IRI_REPAIRED if repair else LoadIssueKind.IRI_INVALID
    issues = [LoadIssue(kind, line, original, repaired, count) for original, (line, repaired, count) in found.items()]
    return ScanResult("".join(out) if repair else text, issues)


def _rdf_prefixes(text: str) -> set[str]:
    return {"rdf"} | {m.group(1) for m in _RDF_PREFIX.finditer(text)}


def _iri_attributes(text: str, prefixes: set[str]) -> Iterator[tuple[int, int]]:
    """Start and end of the attribute values that hold IRIs. The prefixes are looked up, not made part of a pattern: a
    document may declare thousands of them."""
    pos = 0
    while (m := _IRI_ATTRIBUTE.search(text, pos)) is not None:
        name = m[1]
        prefix, _, _ = name.partition(":")
        if prefix in prefixes or prefix == "xmlns" or name == "xml:base":
            end = text.find(m[2], m.end())
            if end >= 0:
                yield m.end(), end
                pos = end + 1
                continue
        pos = m.start() + 1


def _ipv6_host_range(iri: str) -> tuple[int, int]:
    """Start and end index of the bracketed host in 'scheme://[...]...', or an empty range."""
    scheme = iri.find("://")
    if scheme > 0 and scheme + 3 < len(iri) and iri[scheme + 3] == "[":
        close = iri.find("]", scheme + 3)
        if close > 0:
            return scheme + 3, close + 1
    return 0, 0


def _is_hex(c: str) -> bool:
    return c in "0123456789abcdefABCDEF"
