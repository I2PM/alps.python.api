"""The canonical Turtle form of alps.conformance's FORMAT.md: one statement per line, sorted, with fixed prefixes and
blank node names computed from their content, so that every PASS library writes the same text for the same
statements. Made for git: a change to a model changes single lines."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable

from rdflib import RDF, XSD, BNode, Graph, Literal, URIRef
from rdflib.term import Node

from .elements import utf16_key

PREFIXES = (
    ("alps", "http://www.imi.kit.edu/abstract-pass-ont#"),
    ("owl", "http://www.w3.org/2002/07/owl#"),
    ("pass", "http://www.i2pm.net/standard-pass-ont#"),
    ("rdf", "http://www.w3.org/1999/02/22-rdf-syntax-ns#"),
    ("rdfs", "http://www.w3.org/2000/01/rdf-schema#"),
    ("xsd", "http://www.w3.org/2001/XMLSchema#"),
)
_LOCAL = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*", re.ASCII)
_IRI_ESCAPED = frozenset('<>"{}|^`\\')
_LITERAL_ESCAPES = {"\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r", '"': '\\"', "\\": "\\\\"}
_XSD_STRING = str(XSD.string)
_SURROGATE = re.compile("[\ud800-\udfff]")
# the language tags Turtle can write (its LANGTAG production)
_TURTLE_LANGUAGE = re.compile(r"[a-zA-Z]+(-[a-zA-Z0-9]+)*")

Triple = tuple[Node, Node, Node]


def write(graph: Graph, process_model_iris: Iterable[str]) -> str:
    """The canonical Turtle text of ``graph``; ``process_model_iris`` decide the default prefix ``:``.

    Raises ValueError if the blank nodes do not form trees (one is the object of several statements, or can reach
    itself).
    """
    statements: list[Triple] = list(graph)
    names = _blank_node_names(statements)

    prefixes: list[tuple[str, str]] = []  # (name, namespace), in the order written
    namespace = _shared_namespace(process_model_iris)
    if namespace is not None:
        prefixes.append(("", namespace))
    prefixes.extend(PREFIXES)

    lines: list[tuple[bytes, str, str]] = []  # (sort key, subject, text)
    for s, p, o in statements:
        subject = _term(s, names)
        key = f"{subject} {_iri(str(p))} {_term(o, names)} ."
        predicate = "a" if p == RDF.type else _short_iri(str(p), prefixes)
        text = f"{_short_term(s, names, prefixes)} {predicate} {_short_term(o, names, prefixes)} ."
        lines.append((utf16_key(key), subject, text))
    lines.sort(key=lambda line: line[0])

    out = [f"@prefix {name}: {_iri(ns)} .\n" for name, ns in prefixes]
    previous = None
    for _, subject, text in lines:
        if subject != previous:
            out.append("\n")
        out.append(text + "\n")
        previous = subject
    return "".join(out)


def terms(graph: Graph) -> list[tuple[str, str, str]]:
    """The statements of ``graph`` as their canonical terms (subject, predicate, object: full IRIs, canonical blank
    node names), as in the sort key; with the same refusals as ``write``."""
    statements: list[Triple] = list(graph)
    names = _blank_node_names(statements)
    return [(_term(s, names), _iri(str(p)), _term(o, names)) for s, p, o in statements]


def iri_term(iri: str) -> str:
    """The full term of an IRI, as in the sort key."""
    return _iri(iri)


def sha256(text: str) -> str:
    """The lowercase hexadecimal SHA-256 of the UTF-8 bytes of ``text``."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- blank nodes

def _refused(why: str) -> ValueError:
    return ValueError(f"Cannot write canonical Turtle: {why}")


def _blank_node_names(statements: list[Triple]) -> dict[BNode, str]:
    outgoing: dict[BNode, list[Triple]] = {}
    incoming: dict[BNode, Triple] = {}
    blank: set[BNode] = set()
    for t in statements:
        s, _, o = t
        if isinstance(s, BNode):
            blank.add(s)
            outgoing.setdefault(s, []).append(t)
        if isinstance(o, BNode):
            blank.add(o)
            if o in incoming:
                raise _refused("a blank node is the object of several statements")
            incoming[o] = t
    if not blank:
        return {}

    # First the blank nodes that hang on nothing or on an IRI, then, level by level, those below them. As each is the
    # object of at most one statement, this finds every blank node once, except those on a cycle.
    levels: list[list[BNode]] = []
    level = [b for b in blank if b not in incoming or not isinstance(incoming[b][0], BNode)]
    while level:
        levels.append(level)
        level = [o for b in level for _, _, o in outgoing.get(b, ()) if isinstance(o, BNode)]
    if sum(map(len, levels)) != len(blank):
        raise _refused("blank nodes that can reach themselves")

    # from the innermost level outwards, without recursion: nesting may be deeper than the stack
    content: dict[BNode, str] = {}
    for level in reversed(levels):
        for b in level:
            content[b] = _content(b, outgoing, content)

    names: dict[BNode, str] = {}
    for level in levels:
        by_key: dict[str, list[BNode]] = {}
        for b in level:
            parent = incoming.get(b)
            if parent is None:
                key = content[b]
            else:
                key = sha256(f"{_term(parent[0], names)} {_iri(str(parent[1]))} {content[b]}")
            by_key.setdefault(key, []).append(b)
        for key, group in by_key.items():
            for i, b in enumerate(group):
                names[b] = "b" + key[:16] + ("" if i == 0 else f"_{i + 1}")
    return names


def _content(b: BNode, outgoing: dict[BNode, list[Triple]], content: dict[BNode, str]) -> str:
    """The content hash of a blank node, once those of the blank nodes below it are known."""
    lines = []
    for _, p, o in outgoing.get(b, ()):
        obj = "_:" + content[o] if isinstance(o, BNode) else _term(o, {})
        lines.append(f"{_iri(str(p))} {obj}\n")
    lines.sort(key=utf16_key)
    return sha256("".join(lines))


# ---------------------------------------------------------------- terms

def _term(node: Node, names: dict[BNode, str]) -> str:
    """The full form of a term, as in the sort key."""
    if isinstance(node, BNode):
        return "_:" + names[node]
    if isinstance(node, URIRef):
        return _iri(str(node))
    assert isinstance(node, Literal)
    return _literal(node, None)


def _short_term(node: Node, names: dict[BNode, str], prefixes: list[tuple[str, str]]) -> str:
    if isinstance(node, BNode):
        return "_:" + names[node]
    if isinstance(node, URIRef):
        return _short_iri(str(node), prefixes)
    assert isinstance(node, Literal)
    return _literal(node, prefixes)


def _short_iri(iri: str, prefixes: list[tuple[str, str]]) -> str:
    best_name: str | None = None
    best_ns = ""
    for name, ns in prefixes:
        if iri.startswith(ns) and len(ns) > len(best_ns) and _LOCAL.fullmatch(iri[len(ns):]):
            best_name, best_ns = name, ns
    return _iri(iri) if best_name is None else f"{best_name}:{iri[len(best_ns):]}"


def _text(text: str) -> str:
    """The text as UTF-16 reads it, as in Java: a high and a low surrogate next to each other are one character, an
    unpaired surrogate (possible in text from JSON-LD) becomes U+FFFD."""
    if _SURROGATE.search(text) is None:
        return text
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _iri(iri: str) -> str:
    return "<" + "".join(f"\\u{ord(c):04X}" if c <= " " or c in _IRI_ESCAPED else c for c in _text(iri)) + ">"


def _literal(literal: Literal, prefixes: list[tuple[str, str]] | None) -> str:
    out = ['"']
    for c in _text(str(literal)):
        escaped = _LITERAL_ESCAPES.get(c)
        if escaped is not None:
            out.append(escaped)
        elif c < " " or c == "\x7f":
            out.append(f"\\u{ord(c):04X}")
        else:
            out.append(c)
    out.append('"')
    if literal.language:
        if _TURTLE_LANGUAGE.fullmatch(literal.language) is None:
            raise _refused(f'the language tag "{literal.language}" cannot be written in Turtle')
        out.append("@" + literal.language)
    elif literal.datatype is not None and str(literal.datatype) != _XSD_STRING:
        datatype = str(literal.datatype)
        out.append("^^" + (_iri(datatype) if prefixes is None else _short_iri(datatype, prefixes)))
    return "".join(out)


def _shared_namespace(process_model_iris: Iterable[str]) -> str | None:
    """The namespace all process models share, or None."""
    shared: str | None = None
    for iri in process_model_iris:
        cut = iri.rfind("#")
        if cut < 0:
            cut = iri.rfind("/")
        if cut < 0:
            return None
        ns = iri[: cut + 1]
        if shared is not None and shared != ns:
            return None
        shared = ns
    return shared
