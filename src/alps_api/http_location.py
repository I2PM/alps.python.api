"""Models on a server: ``HttpLocation``, and ``Credentials`` for servers that want a login."""

from __future__ import annotations

import base64
import errno
import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote, unquote, unquote_plus, urlsplit

from rdflib import XSD, Graph, Literal, URIRef

from . import _canonical, _http
from .document import PassDocument
from .issues import RdfFormat, UnreadableDocumentError
from .location import ConcurrentChangeError, ModelLocation, StoredModel, detect_format
from .location import _sha256 as _sha256_of_bytes

_ACCEPT = ("text/turtle, application/n-triples;q=0.9, application/rdf+xml;q=0.8, application/ld+json;q=0.7, "
           "*/*;q=0.1")

_FORMAT_OF_TYPE = {
    "text/turtle": RdfFormat.TURTLE,
    "application/x-turtle": RdfFormat.TURTLE,
    "application/turtle": RdfFormat.TURTLE,
    "application/n-triples": RdfFormat.N_TRIPLES,
    "application/rdf+xml": RdfFormat.RDF_XML,
    "application/ld+json": RdfFormat.JSON_LD,
}

_TYPE_OF_FORMAT = {
    RdfFormat.RDF_XML: "application/rdf+xml",
    RdfFormat.TURTLE: "text/turtle; charset=utf-8",
    RdfFormat.CANONICAL_TURTLE: "text/turtle; charset=utf-8",
    RdfFormat.N_TRIPLES: "application/n-triples",
    RdfFormat.JSON_LD: "application/ld+json",
}


class Credentials(ABC):
    """How a program identifies itself to a server: called without arguments, credentials return the value of the
    ``Authorization`` header, or None for none.

    ``basic`` and ``bearer`` cover the usual cases. For others, such as asking the user or renewing a token, implement
    this class or pass any function to ``HttpLocation``: the library asks once for every reading and every saving.
    Credentials are never stored in a model or shown in messages."""

    @abstractmethod
    def __call__(self) -> str | None:
        """The value of the ``Authorization`` header, or None for none."""

    @staticmethod
    def basic(user: str, password: str) -> Credentials:
        """A user name and a password (HTTP basic authentication)."""
        if ":" in user:
            raise ValueError("A user name cannot contain a colon")
        return _Fixed("basic", "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode("ascii"))

    @staticmethod
    def bearer(token: str) -> Credentials:
        """A token, for example from a single sign-on (HTTP bearer authentication)."""
        return _Fixed("bearer", "Bearer " + token)


class _Fixed(Credentials):
    def __init__(self, kind: str, value: str):
        self._kind = kind
        self._value = _header_value(value)

    def __call__(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return f"Credentials.{self._kind}(...)"


def _header_value(value: str) -> str:
    # checked here because the message of http.client would show the value
    if re.fullmatch(r"[\x20-\x7e]*", value) is None:
        raise ValueError("The credentials contain a character that cannot be sent, such as a line break")
    return value


@dataclass(frozen=True)
class HttpLocation(ModelLocation):
    """A model on a server, read with HTTP GET and written with HTTP PUT. This is

    - a named graph of a triple store that speaks the SPARQL 1.1 Graph Store Protocol, such as Apache Jena Fuseki or
      Oxigraph: ``https://server/dataset/data?graph=<the graph's IRI, percent-encoded>`` (see ``graph``), or
    - any address at which a server offers a model file; saving needs a server that accepts PUT there.

    **Changes of others.** The revision is the model's content hash (``PassDocument.content_hash``), so it does not
    matter in which order or format the server sends the statements. Before writing, the location reads the stored
    model again and compares. If the server sends an ``ETag``, the write is bound to exactly that state with
    ``If-Match``; otherwise a change in the moment between checking and writing goes unnoticed. (Fuseki 6.4 and
    Oxigraph 0.5 send none.) After writing, it reads the model back, because some triple stores rewrite values, such
    as ``"007"`` to ``"7"``: that does not count as a change by someone else.

    **Credentials** (see ``Credentials``; any function that returns the ``Authorization`` header's value will do) are
    sent over HTTPS, and over plain HTTP only to this computer or with ``allow_plain_http``: anyone on the way can then
    read them. With credentials, redirects are not followed, so they never reach another address.

    ``fmt`` is the format to write. Without it, an address that ends in a file name with a known extension is written
    in that format; everything else, such as a graph, in ``RdfFormat.CANONICAL_TURTLE``.

    Raises ValueError if the address is not valid, or contains a user name or password."""

    address: str
    fmt: RdfFormat | None = None
    credentials: Callable[[], str | None] | None = field(default=None, repr=False, kw_only=True)
    allow_plain_http: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        _check_address(self.address)
        if self.credentials is not None and not callable(self.credentials):
            raise TypeError("credentials must be Credentials or a function that returns the Authorization header")

    @classmethod
    def graph(cls, store: str, graph_iri: str, fmt: RdfFormat | None = None, *,
              credentials: Callable[[], str | None] | None = None, allow_plain_http: bool = False) -> HttpLocation:
        """A named graph of a triple store.

        ``store`` is the address of the store's Graph Store Protocol service, for example
        ``https://server/dataset/data`` (Fuseki) or ``https://server/store`` (Oxigraph), ``graph_iri`` the graph's
        IRI; usually the model's."""
        _check_address(store)
        name = quote(graph_iri, safe="*").replace("~", "%7E")  # the same address as in Java
        return cls(f"{store}{'&' if '?' in store else '?'}graph={name}", fmt, credentials=credentials,
                   allow_plain_http=allow_plain_http)

    @property
    def name(self) -> str:
        return self.address

    @property
    def format(self) -> RdfFormat:
        if self.fmt is not None:
            return self.fmt
        by_name = RdfFormat.from_file_name(_file_name(self.address))
        return RdfFormat.CANONICAL_TURTLE if by_name in (None, RdfFormat.TURTLE) else by_name

    def read(self) -> StoredModel:
        """Reads the model. Raises FileNotFoundError if there is none, and OSError if the server cannot be reached,
        refuses, or sends something else than a model."""
        return self._get(self._authorization()).stored

    def write(self, content: bytes, expected_revision: str | None) -> str:
        """Writes the model; see the class for how changes of others are noticed. Raises OSError as ``read``."""
        authorization, fmt = self._authorization(), self.format
        base_iri = _base_iri(self.address)
        written = _revision(content, fmt, base_iri)  # first: nothing may fail once the model is stored
        headers = {"Content-Type": _TYPE_OF_FORMAT[fmt]}
        if expected_revision is not None:
            try:
                current = self._get(authorization)
            except FileNotFoundError:
                raise ConcurrentChangeError(self.name) from None
            if current.stored.revision != expected_revision:
                raise ConcurrentChangeError(self.name)
            if current.etag is not None:
                headers["If-Match"] = current.etag
        response = _http.send("PUT", self.address, _with_login(headers, authorization), content)
        if response.status == 412 and expected_revision is not None:
            raise ConcurrentChangeError(self.name)
        if response.status // 100 != 2:
            raise _failure("save", self.address, response)
        return self._revision_after_writing(authorization, StoredModel(content, fmt, base_iri, written))

    def _revision_after_writing(self, authorization: str | None, written: StoredModel) -> str:
        """Triple stores may rewrite values: Oxigraph and Fuseki's database turn ``"007"`` into ``"7"``, Oxigraph
        also ``"PT0H30M"`` into ``"PT30M"``. So the stored model is read back: if it differs from the written one in
        nothing but such values, its revision counts. With any other difference someone else was faster; the revision
        of the written model then makes the next save notice it."""
        try:
            now = self._get(authorization).stored
            if now.revision == written.revision or _hash_without_values(now) != _hash_without_values(written):
                return written.revision
            return now.revision
        except Exception:  # the model is stored; that it cannot be read back must not look like a failed save
            return written.revision

    def _get(self, authorization: str | None) -> _Read:
        headers = _with_login({"Accept": _ACCEPT, "Cache-Control": "no-cache"}, authorization)
        response = _http.send("GET", self.address, headers, follow_redirects=authorization is None)
        if response.status in (404, 410):
            raise FileNotFoundError(errno.ENOENT, "There is no model at this address", self.address)
        if response.status != 200:
            raise _failure("read", self.address, response)
        content_type = response.headers.get("Content-Type", "")
        fmt = _format_of(content_type, self.address, response.body)
        if fmt is None:
            raise OSError(f"The server did not send a model from {self.address} "
                          f"(content type {content_type or 'missing'})")
        base_iri = _base_iri(self.address)
        etag = response.headers.get("ETag", "")
        return _Read(StoredModel(response.body, fmt, base_iri, _revision(response.body, fmt, base_iri)),
                     etag if etag.startswith('"') else None)

    def _authorization(self) -> str | None:
        if self.credentials is None:
            return None
        if not (self.address.lower().startswith("https:") or self.allow_plain_http
                or _http.is_this_computer(self.address)):
            raise OSError(f"Credentials are not sent over plain HTTP to {urlsplit(self.address).hostname}: use https, "
                          "or allow_plain_http")
        value = self.credentials()
        return None if value is None else _header_value(value)

    def __str__(self) -> str:
        return self.name


class _Read(NamedTuple):
    stored: StoredModel
    etag: str | None
    """Only a strong one: a weak one does not identify the exact state (RFC 9110, If-Match)."""


def _with_login(headers: dict[str, str], authorization: str | None) -> dict[str, str]:
    return headers if authorization is None else {**headers, "Authorization": authorization}


def _check_address(address: str) -> None:
    authority = re.match("[^/?#]*//([^/?#]*)", address)
    if authority is not None and "@" in authority[1]:
        raise ValueError("An address must not contain a user name or password; use credentials")
    if not _http.is_address(address):
        # with an @, it may be a login that was not recognized, for example because the password contains a slash
        shown = "" if "@" in address else f": {address}"
        raise ValueError(f"Not a valid http(s) address of a model (are special characters percent-encoded?){shown}")


def _revision(content: bytes, fmt: RdfFormat, base_iri: str) -> str:
    """The content hash; the hash of the bytes for a model that has none (see ``PassDocument.content_hash``), and for one
    that cannot be read with the default options: the caller's options may allow it, or else reading it reports why."""
    try:
        return PassDocument._load_quietly(content, fmt, base_iri).content_hash()
    except ValueError:  # no canonical form, or unreadable (UnreadableDocumentError)
        return "bytes:" + _sha256_of_bytes(content)


def _hash_without_values(stored: StoredModel) -> str:
    """A hash of a model's statements that ignores how values are written: every literal of an XSD type other than
    string counts as the same."""
    some = Literal("", datatype=URIRef("urn:value"))
    result = Graph()
    for s, p, o in PassDocument._load_quietly(stored.content, stored.format, stored.base_iri).raw_graph:
        value = (isinstance(o, Literal) and o.datatype is not None and o.datatype.startswith(str(XSD))
                 and o.datatype != XSD.string)
        result.add((s, p, some if value else o))
    return _canonical.sha256(_canonical.write(result, []))


def _failure(what: str, address: str, response: _http.Response) -> OSError:
    status = response.status
    if status == 401:
        reason = "the server wants a login, or refused the credentials"
    elif status == 403:
        reason = "the server does not allow it"
    elif status in (405, 501):
        reason = "the server does not support it at this address"
    elif status in (301, 302, 303, 307, 308):
        target = response.headers.get("Location", "@")
        # with an @, it may contain a password
        reason = f"the server points to another address: {'(not shown)' if '@' in target else target}"
    else:
        reason = "the server answered with an error"
    detail = re.sub(r"[\s\x00-\x1f\x7f]+", " ", response.body[:300].decode("utf-8", errors="replace")).strip()
    text = f": {detail}" if detail and not detail.startswith("<") else ""
    return OSError(f"Could not {what} {address}: {reason} (HTTP {status}){text}")


# ---------------------------------------------------------------- formats and addresses

def _format_of(content_type: str, address: str, content: bytes) -> RdfFormat | None:
    """By content type; servers of plain files often send a general one, then by name and content as for a file."""
    kind = content_type.split(";", 1)[0].strip().lower()
    if kind in ("text/html", "application/xhtml+xml"):
        return None  # a login or error page, not a model
    return _FORMAT_OF_TYPE.get(kind) or detect_format(Path(_file_name(address)), content)


def _file_name(address: str) -> str:
    """The file name an address ends in; empty for a graph."""
    return "" if _graph_of(address) is not None else unquote(urlsplit(address).path).rpartition("/")[2]


def _base_iri(address: str) -> str:
    """The base IRI of a stored model: its graph's IRI, else its address."""
    graph = _graph_of(address)
    if graph is not None and re.fullmatch(r'[A-Za-z][A-Za-z0-9+.-]*:[^\s\x00-\x1f\x7f<>"{}|\\^`]*', graph, re.ASCII):
        return graph
    return address.split("?", 1)[0]


def _graph_of(address: str) -> str | None:
    """The graph a Graph Store Protocol address names, or None."""
    for part in urlsplit(address).query.split("&"):
        if part.startswith("graph="):
            return unquote_plus(part[6:])
    return None
