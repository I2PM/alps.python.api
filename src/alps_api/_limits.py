"""Protects loading against files made to do harm: small files that become huge in memory (XML entities that contain
entities), and nesting so deep that a parser runs out of stack (port of the Java library's DocumentLimits).

The limits are far above what models need, and the same in every PASS library (alps.conformance's FORMAT.md), so a file
is refused everywhere or nowhere. XML entities are replaced here, before the XML parser sees the document. The parser
then gets no DTD at all, so external entities are never read, and how many entity references a file may have does not
depend on the version of expat.

Every refusal is a ValueError with the reason; PassDocument makes an UnreadableDocumentError of it.
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple

MAX_ENTITY_GROWTH = 10_000_000
"""Entities may add this many characters (UTF-16 code units, as in Java) to a document, or ten times its length if
that is more."""
MAX_ENTITY_DEPTH = 20
"""How deep entities may contain entities."""
MAX_NESTING = 100
"""Open XML elements, or open brackets in Turtle and N-Triples."""
MAX_JSON_NESTING = 60
"""Open objects and arrays in JSON-LD."""

# Java's Character.isWhitespace, and the byte order mark
_BEFORE_DOCTYPE = re.compile("[\\t-\\r\\x1c- \u1680\u2000-\u2006\u2008-\u200a\u2028\u2029\u205f\u3000\ufeff]*")
_INTERNAL_ENTITY = re.compile(r"<!ENTITY\s+([^\s\"'<>&;%]+)\s+(?:\"([^\"]*)\"|'([^']*)')\s*>", re.ASCII)
_PREDEFINED = frozenset(("amp", "lt", "gt", "quot", "apos"))
_REFERENCE = re.compile("&([^\\x00- \"'<>&;%#]+);")
_PERCENT = re.compile("&#(?:37|[xX]25);")
_AMPERSAND = re.compile("&#(?:38|[xX]26);")

_IN_DOCTYPE = re.compile("[<\"'\\[\\]>]")
_IN_TAG = re.compile("[\"'>]")


# ---------------------------------------------------------------- the DTD

class Doctype(NamedTuple):
    """Where the document type declaration is, from ``<!DOCTYPE`` to after its ``>``."""

    start: int
    end: int


def doctype(text: str) -> Doctype | None:
    """The document type declaration before the root element, or None; refuses one that does not end."""
    i = 0
    while True:
        i = _BEFORE_DOCTYPE.match(text, i).end()  # type: ignore[union-attr]  # it matches everywhere
        if text.startswith("<?", i):
            i = _after(text, "?>", i + 2)
        elif text.startswith("<!--", i):
            i = _after(text, "-->", i + 4)
        else:
            break
    if not text.startswith("<!DOCTYPE", i):
        return None
    start = i
    in_subset = False
    i += len("<!DOCTYPE")
    while (found := _IN_DOCTYPE.search(text, i)) is not None:
        i = found.start()
        c = text[i]
        if text.startswith("<!--", i):
            i = _after(text, "-->", i + 4)
        elif text.startswith("<?", i):
            i = _after(text, "?>", i + 2)
        elif c in "\"'":
            i = _after(text, c, i + 1)
        elif in_subset and text.startswith("<!", i):
            i = _tag_end(text, i + 2)
        elif c == ">" and not in_subset:
            return Doctype(start, i + 1)
        else:
            if c in "[]":
                in_subset = c == "["
            i += 1
    raise ValueError("the document type declaration does not end")


def _tag_end(text: str, i: int) -> int:
    """The index after the next ``>`` outside quotes, or the text's length."""
    while (found := _IN_TAG.search(text, i)) is not None:
        if found.group() == ">":
            return found.end()
        i = _after(text, found.group(), found.end())
    return len(text)


def _after(text: str, end: str, start: int) -> int:
    """The index after the next ``end``, or the text's length."""
    at = text.find(end, start)
    return len(text) if at < 0 else at + len(end)


# ---------------------------------------------------------------- entities

def expand_entities(text: str) -> str:
    """The document without its DTD and with its own entities (``&sid;`` after ``<!ENTITY sid "...">``) replaced by
    their values. The DTD becomes as many line breaks as it had, so line numbers stay the same. Predefined entities and
    character references are left to the parser. Without a DTD, the text itself.

    Raises ValueError if entities make the document too large, contain themselves, or are not defined in the document
    (external entities are never read)."""
    dtd = doctype(text)
    if dtd is None:
        return text
    entities = _Entities(max(MAX_ENTITY_GROWTH, 10 * _utf16_length(text)))
    i = text.find("<", dtd.start + len("<!DOCTYPE"), dtd.end)
    while i >= 0:
        if text.startswith("<!--", i):
            i = _after(text, "-->", i + 4)
        elif text.startswith("<?", i):
            i = _after(text, "?>", i + 2)
        elif text.startswith("<!", i):
            end = _tag_end(text, i + 2)
            m = _INTERNAL_ENTITY.fullmatch(text, i, end)
            if m is not None and m[1] not in _PREDEFINED:
                value = _AMPERSAND.sub("&", _PERCENT.sub("%", m[2] if m[2] is not None else m[3]))
                entities.stated.setdefault(m[1], value)
            i = end
        else:
            i += 1
        i = text.find("<", i, dtd.end)

    out = [text[:dtd.start], "\n" * text.count("\n", dtd.start, dtd.end)]
    i = dtd.end
    while i < len(text):
        if text[i] != "<":
            end = text.find("<", i)
            if end < 0:
                end = len(text)
            entities.replace(text, i, end, False, out, 0)
        elif (skipped := _after_comment_or_similar(text, i)) is not None:
            end = skipped
            out.append(text[i:end])
        else:
            end = _tag_end(text, i + 1)
            entities.replace(text, i, end, True, out, 0)
        i = end
    return "".join(out)


def _after_comment_or_similar(text: str, i: int) -> int | None:
    """The index after the comment, CDATA section or processing instruction that starts here; None for others."""
    if text.startswith("<!--", i):
        return _after(text, "-->", i + 4)
    if text.startswith("<![CDATA[", i):
        return _after(text, "]]>", i + 9)
    if text.startswith("<?", i):
        return _after(text, "?>", i + 2)
    return None


def _utf16_length(text: str) -> int:
    return len(text) if text.isascii() else len(text.encode("utf-16-le", "surrogatepass")) // 2


class _Entities:
    def __init__(self, growth: int):
        self.stated: dict[str, str] = {}
        # name -> (the value in text, the value in tags), each with its length
        self._expanded: dict[str, tuple[tuple[str, int], tuple[str, int]]] = {}
        self._open: set[str] = set()
        self._left = growth

    def replace(self, text: str, start: int, end: int, in_tag: bool, out: list[str], depth: int) -> None:
        """Appends a part of a text with its entity references replaced; in a tag, quotes in values are escaped."""
        copied = start
        for m in _REFERENCE.finditer(text, start, end):
            if m[1] in _PREDEFINED:
                continue
            value, length = self._value(m[1], depth)[in_tag]
            self._left -= length
            if self._left < 0:
                raise ValueError("its entities make the document too large")
            out.append(text[copied:m.start()])
            out.append(value)
            copied = m.end()
        out.append(text[copied:end])

    def _value(self, name: str, depth: int) -> tuple[tuple[str, int], tuple[str, int]]:
        known = self._expanded.get(name)
        if known is not None:
            return known
        stated = self.stated.get(name)
        if stated is None:
            raise ValueError(f"the entity &{name}; is not defined in the document (external entities are not read)")
        if name in self._open:
            raise ValueError(f"the entity &{name}; contains itself")
        if depth >= MAX_ENTITY_DEPTH:
            raise ValueError(f"entities contain entities more than {MAX_ENTITY_DEPTH} levels deep")
        self._open.add(name)
        parts: list[str] = []
        self.replace(stated, 0, len(stated), False, parts, depth + 1)
        self._open.discard(name)
        value = "".join(parts)
        in_tag = value.replace('"', "&#34;").replace("'", "&#39;")
        result = self._expanded[name] = ((value, _utf16_length(value)), (in_tag, _utf16_length(in_tag)))
        return result


# ---------------------------------------------------------------- nesting

def check_xml_nesting(text: str) -> None:
    """Refuses RDF/XML with more than MAX_NESTING open elements."""
    depth = 0
    i = text.find("<")
    while i >= 0:
        end = _after_comment_or_similar(text, i)
        if end is None:
            end = _tag_end(text, i + 1)
            if text.startswith("</", i):
                depth -= 1
            elif not text.startswith("<!", i) and not (end - i > 2 and text[end - 2] == "/"):
                depth += 1
                if depth > MAX_NESTING:
                    raise _too_deep(MAX_NESTING)
        i = text.find("<", end)


_TURTLE_TOKEN = re.compile(r"<<|>>|[\\#\"'<>\[({\])}]")
_STRING_END = {quote: re.compile(rf"\\|{quote}|\n") for quote in "\"'"}
_LONG_STRING_END = {quote: re.compile(rf"\\|{quote * 3}") for quote in "\"'"}


def check_turtle_nesting(text: str) -> int:
    """Refuses Turtle or N-Triples with more than MAX_NESTING open brackets; returns how many are open at most."""
    depth = deepest = 0
    i = 0
    while (found := _TURTLE_TOKEN.search(text, i)) is not None:
        token = found.group()
        i = found.end()
        if token == "<":
            i = _after(text, ">", i)  # an IRI
        elif token in "\"'":
            i = _turtle_string_end(text, found.start(), token)
        elif token == "\\":
            i += 1  # an escaped character of a name
        elif token == "#":
            i = _after(text, "\n", i)  # a comment
        elif token in ("[", "(", "{", "<<"):
            depth += 1
            if depth > MAX_NESTING:
                raise _too_deep(MAX_NESTING)
            deepest = max(deepest, depth)
        else:
            depth -= 1
    return deepest


def _turtle_string_end(text: str, i: int, quote: str) -> int:
    is_long = text.startswith(quote * 3, i)
    ends = (_LONG_STRING_END if is_long else _STRING_END)[quote]
    i += 3 if is_long else 1
    while (found := ends.search(text, i)) is not None:
        if found.group() != "\\":
            return found.end()
        i = found.end() + 1
    return len(text)


_JSON_TOKEN = re.compile(r"[\"{\[}\]]")
_JSON_STRING_END = re.compile(r"[\\\"]")


def check_json_nesting(text: str) -> None:
    """Refuses JSON with more than MAX_JSON_NESTING open objects and arrays."""
    depth = 0
    i = 0
    while (found := _JSON_TOKEN.search(text, i)) is not None:
        i = found.end()
        if found.group() == '"':
            while (stop := _JSON_STRING_END.search(text, i)) is not None and stop.group() == "\\":
                i = stop.end() + 1
            if stop is None:
                return
            i = stop.end()
        elif found.group() in "{[":
            depth += 1
            if depth > MAX_JSON_NESTING:
                raise _too_deep(MAX_JSON_NESTING)
        else:
            depth -= 1


def _too_deep(limit: int) -> ValueError:
    return ValueError(f"nested more than {limit} levels deep")


# ---------------------------------------------------------------- external contexts

def external_context(json_ld: Any) -> str | None:
    """The address of a context that a JSON-LD document only refers to (``"@context": "address"``, also in a list or
    in the definition of a term, or ``@import``); None if it has all its contexts itself. rdflib would load it, and
    has no switch against that. Every ``@context`` and ``@import`` in the document counts, wherever it is: these are
    the only places rdflib takes addresses from."""
    todo = [json_ld]
    while todo:
        element = todo.pop()
        if isinstance(element, list):
            todo += element
        elif isinstance(element, dict):
            contexts = [element.get("@context"), element.get("@import")]
            while contexts:
                context = contexts.pop()
                if isinstance(context, str):
                    return context
                if isinstance(context, list):
                    contexts += context
            todo += element.values()
    return None
