"""Names of elements for people."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from ..sisi._java import collapse_whitespace

if TYPE_CHECKING:
    from ..elements import PassElement
    from ._views import Element

# Java's Character.isWhitespace (unlike str.strip(), without the no-break spaces)
_WHITESPACE = (" \t\n\x0b\f\r\x1c\x1d\x1e\x1f\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2008\u2009\u200a\u2028\u2029"
               "\u205f\u3000")


def strip(text: str) -> str:
    """String.strip()."""
    return text.strip(_WHITESPACE)


def of(e: Element | PassElement) -> str:
    """The label, else the ID, else the local name; on one line."""
    name = e.label
    if name is None or not strip(name):
        name = e.id
    if name is None or not strip(name):
        name = local(e.iri)
    return collapse_whitespace(strip(name))


def quoted(e: Element) -> str:
    return f'"{e.name}"'


def local(iri: str) -> str:
    return iri[len(namespace(iri)):]


def namespace(iri: str) -> str:
    """The IRI up to and including the last ``#``, or else the last ``/``."""
    cut = iri.rfind("#")
    return iri[:(cut if cut >= 0 else iri.rfind("/")) + 1]


def joined(elements: Iterable[Element], separator: str = ", ") -> str:
    """The quoted names of several elements, for texts."""
    return separator.join(quoted(e) for e in elements)
