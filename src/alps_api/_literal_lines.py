"""Where invalid literals are, as the reference (Apache Jena) names their lines (port of alps.rust.api).

- Turtle: the line where the (first) invalid literal starts, as the parser reads it. A light token scan finds each
  string literal's start line, its value with escapes resolved, and whether a datatype (``^^``) follows.
- RDF/XML: the line where the element of the (first) invalid literal is closed, from the XML parser's position at
  the end tag.
- N-Triples and JSON-LD: the reference names no line; the check searches the text for the value instead.

The lines only refine the issues: whatever the scan cannot make sense of falls back to the text search, and loading
never fails because of it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from rdflib import Graph, Literal
from rdflib.parser import InputSource
from rdflib.plugins.parsers.rdfxml import RDFXMLHandler, RDFXMLParser, create_parser


@dataclass(frozen=True)
class StringToken:
    """A string literal of Turtle text: the line it starts on, its value and whether a datatype follows."""

    line: int
    value: str
    typed: bool


_ESCAPES = {"t": "\t", "b": "\b", "n": "\n", "r": "\r", "f": "\f", '"': '"', "'": "'", "\\": "\\"}


def scan_turtle(text: str) -> list[StringToken] | None:
    """The string literals of Turtle text in order; None if the text cannot be scanned (unterminated strings or
    IRIs, line breaks in short strings)."""
    tokens: list[StringToken] = []
    n = len(text)
    line = 1
    i = 0
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
        elif c == "#":
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif c == "<":
            if text.startswith("<<", i):
                i += 2  # a triple term or quoted triple, not an IRI
                continue
            end = text.find(">", i + 1)
            if end < 0:
                return None
            iri = text[i + 1:end]
            if "\n" in iri or "\r" in iri:
                return None  # not an IRI the parser reads: the scan has lost its way
            i = end + 1
        elif c in "\"'":
            start_line = line
            long = text.startswith(c * 3, i)
            i += 3 if long else 1
            parts: list[str] = []
            seg = i
            while True:
                if i >= n:
                    return None
                ch = text[i]
                if ch == "\\":
                    parts.append(text[seg:i])
                    length, decoded = _escape(text, i)
                    parts.append(decoded if decoded is not None else text[i:i + length])
                    i += length
                    seg = i
                    continue
                if ch == c and (not long or text.startswith(c * 3, i)):
                    parts.append(text[seg:i])
                    i += 3 if long else 1
                    break
                if ch in "\r\n":
                    if not long:
                        return None
                    if ch == "\n":
                        line += 1
                i += 1
            k = i
            while k < n and text[k] in " \t\r\n":
                k += 1
            tokens.append(StringToken(start_line, "".join(parts), text.startswith("^^", k)))
        else:
            i += 1
    return tokens


def _escape(text: str, i: int) -> tuple[int, str | None]:
    """The escape sequence at text[i] (a backslash): its length and its character (None if it is not valid)."""
    nxt = text[i + 1:i + 2]
    if nxt in _ESCAPES:
        return 2, _ESCAPES[nxt]
    if nxt in ("u", "U"):
        size = 4 if nxt == "u" else 8
        digits = text[i + 2:i + 2 + size]
        if len(digits) == size and all(d in "0123456789abcdefABCDEF" for d in digits):
            code = int(digits, 16)
            if code <= 0x10FFFF:
                return 2 + size, chr(code)
        return min(2, len(text) - i), None
    return (2 if nxt else 1), None


def turtle_lines(text: str | None, invalid_values: set[str]) -> dict[str, int]:
    """Value -> the line of the first typed literal with that value, for the invalid values; empty if the text
    cannot be scanned."""
    if not text or not invalid_values:
        return {}
    try:
        tokens = scan_turtle(text)
    except Exception:  # the scan must never make loading fail
        return {}
    lines: dict[str, int] = {}
    for token in tokens or ():
        if token.typed and token.value in invalid_values:
            lines.setdefault(token.value, token.line)
    return lines


class _LineHandler(RDFXMLHandler):
    """rdflib's RDF/XML handler, noting the line where the element of each first invalid literal is closed."""

    def __init__(self, store: Graph, is_invalid: Callable[[Literal], bool], lines: dict[str, int]):
        super().__init__(store)
        self._is_invalid = is_invalid
        self._lines = lines

    def property_element_end(self, name: Any, qname: Any) -> None:
        super().property_element_end(name, qname)
        try:
            literal = self.current.object
            if isinstance(literal, Literal) and str(literal) not in self._lines and self._is_invalid(literal):
                line = self.locator.getLineNumber()
                if isinstance(line, int) and line > 0:
                    self._lines[str(literal)] = line
        except Exception:  # noting a line must never make loading fail
            pass


class RdfXmlLineParser(RDFXMLParser):
    """rdflib's RDF/XML parser with the handler above. Takes ``literal_lines`` (filled) and ``is_invalid``."""

    def parse(self, source: InputSource, sink: Graph, **args: Any) -> None:
        lines = args.pop("literal_lines")
        is_invalid = args.pop("is_invalid")
        self._parser = create_parser(source, sink)
        handler = _LineHandler(sink, is_invalid, lines)
        handler.setDocumentLocator(source)  # type: ignore[arg-type]  # as rdflib; the XML parser sets its own
        preserve_bnode_ids = args.get("preserve_bnode_ids")
        if preserve_bnode_ids is not None:
            handler.preserve_bnode_ids = preserve_bnode_ids
        self._parser.setContentHandler(handler)
        self._parser.parse(source)
