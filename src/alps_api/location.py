"""Where a model is stored: the place ``PassDocument.open`` reads it from and ``PassDocument.save`` writes it back to.

A program that uses locations does not depend on the kind of storage; ``ModelLocation.of`` chooses it from a text, for
example from a configuration file. The library brings files (``FileLocation``) and models on a
server (``HttpLocation``). Other storages, such as a database, are added by implementing ``ModelLocation``.
"""

from __future__ import annotations

import hashlib
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .issues import RdfFormat, UnreadableDocumentError


@dataclass(frozen=True)
class StoredModel:
    """A stored model as read by ``ModelLocation.read``."""

    content: bytes
    """The model's bytes."""
    format: RdfFormat
    """Their format."""
    base_iri: str
    """Resolves relative IRIs in the content."""
    revision: str
    """Identifies this stored state: a different state has a different revision; never None or empty."""


class ConcurrentChangeError(OSError):
    """The stored model was changed (or deleted) by someone else since the document was opened or last saved, so
    ``PassDocument.save`` wrote nothing. ``PassDocument.merge_with_stored`` combines both versions;
    ``PassDocument.save_as`` overwrites the stored one or saves elsewhere."""

    def __init__(self, location_name: str):
        super().__init__(f"Not saved: {location_name} was changed by someone else since it was opened or last saved")


class ModelLocation(ABC):
    """A place where a model is stored. Implement it for own kinds of storage: a name, a format, and two methods that
    read and write a whole model as bytes, with a revision that tells whether it has changed. ``name`` and ``format``
    may be plain attributes of the class."""

    @staticmethod
    def of(text: str) -> ModelLocation:
        """The location a text names: a file path, a ``file:`` URI, or the ``http:`` or ``https:`` address of a model
        on a server (see ``HttpLocation``, also for servers that want a login).

        Raises ValueError if an address is not valid, or contains a user name or password."""
        lower = text.lower()
        if lower.startswith(("http:", "https:")):  # also with a slash missing: refused, not taken for a file
            from .http_location import HttpLocation

            return HttpLocation(text)
        return FileLocation(_path_of_uri(text) if lower.startswith("file:") else Path(text))

    @property
    @abstractmethod
    def name(self) -> str:
        """A name for messages, such as the file's path."""

    @property
    @abstractmethod
    def format(self) -> RdfFormat:
        """The format ``write`` gets the model in."""

    @abstractmethod
    def read(self) -> StoredModel:
        """Reads the stored model. Raises FileNotFoundError if there is none."""

    @abstractmethod
    def write(self, content: bytes, expected_revision: str | None) -> str:
        """Stores a model, given in ``format``, replacing the stored one, and returns the new revision
        (never None or empty).

        ``expected_revision`` is the revision the stored model must still have; None stores in any case. If the
        stored model has another revision or no longer exists, raises ConcurrentChangeError and writes nothing."""


@dataclass(frozen=True)
class FileLocation(ModelLocation):
    """A model in a file; its revision is the SHA-256 of the file's bytes.

    With ``fmt`` the file is read and written in this format, whatever its extension. Without, it is written in the
    format of its extension, where ``.ttl`` means ``RdfFormat.CANONICAL_TURTLE``, the form made for git.

    A relative path is resolved when the location is created: a later change of the current directory does not move
    it. ``path`` and ``name`` stay as given."""

    path: Path
    fmt: RdfFormat | None = None
    _absolute: Path = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", Path(self.path))  # a str is fine too
        object.__setattr__(self, "_absolute", self.path.absolute())

    @property
    def name(self) -> str:
        return str(self.path)

    @property
    def format(self) -> RdfFormat:
        """The format ``write`` gets the model in. Raises ValueError if neither ``fmt`` nor the extension tells."""
        if self.fmt is not None:
            return self.fmt
        by_name = RdfFormat.from_file_name(self.path)
        if by_name is None:
            raise ValueError(f"Cannot tell the format from the file name: {self.path}")
        return RdfFormat.CANONICAL_TURTLE if by_name is RdfFormat.TURTLE else by_name

    def read(self) -> StoredModel:
        """Reads the file. Without ``fmt``, its format is detected as by ``PassDocument.load``, from the content and
        the file name; where ``fmt`` is RDF/XML or JSON-LD, the content decides between these two."""
        content = self._absolute.read_bytes()
        fmt = self.fmt
        if fmt is None:
            fmt = detect_format(self.path, content)
        elif fmt in (RdfFormat.RDF_XML, RdfFormat.JSON_LD):
            fmt = _format_of_content(content) or fmt
        if fmt is None:
            raise UnreadableDocumentError(f"Unknown RDF format: {self.path}")
        return StoredModel(content, fmt, self._absolute.resolve().as_uri(), _sha256(content))

    def write(self, content: bytes, expected_revision: str | None) -> str:
        """Writes the file. Comparing and writing are two steps: a change by another program in the moment between
        them is not noticed."""
        if expected_revision is not None:
            try:
                current = _sha256(self._absolute.read_bytes())
            except FileNotFoundError:
                current = None
            if current != expected_revision:
                raise ConcurrentChangeError(self.name)
        self._absolute.write_bytes(content)
        return _sha256(content)

    def __str__(self) -> str:
        return self.name


def location_of(location: str | Path | ModelLocation) -> ModelLocation:
    """The location a caller names as a text (see ``ModelLocation.of``), a path or a location."""
    if isinstance(location, ModelLocation):
        return location
    return ModelLocation.of(location) if isinstance(location, str) else FileLocation(location)


def detect_format(path: Path, data: bytes) -> RdfFormat | None:
    """Turtle and N-Triples by extension; otherwise the content decides ('<' RDF/XML, '[' or '{' JSON-LD), so an
    .owl file that Protégé saved as JSON-LD is read correctly."""
    by_name = RdfFormat.from_file_name(path)
    if by_name in (RdfFormat.TURTLE, RdfFormat.N_TRIPLES):
        return by_name
    return _format_of_content(data) or by_name


def _format_of_content(data: bytes) -> RdfFormat | None:
    """'<' at the start (after a byte order mark and whitespace) means RDF/XML, '[' or '{' JSON-LD."""
    start = data[3:] if data.startswith(b"\xef\xbb\xbf") else data
    for b in start[:4096]:
        if b in (0, 0xFE, 0xFF) or chr(b).isspace():
            continue
        if b == ord("<"):
            return RdfFormat.RDF_XML
        if b in (ord("["), ord("{")):
            return RdfFormat.JSON_LD
        break
    return None


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _path_of_uri(uri: str) -> Path:
    """The path of a ``file:`` URI (Path.from_uri needs Python 3.13)."""
    parts = urlsplit(uri)
    if not parts.path.startswith("/") or "?" in uri or "#" in uri:
        raise ValueError(f"Not the URI of a file: {uri}")
    path = unquote(parts.path)
    if os.name == "nt":
        if parts.netloc:
            return Path(f"//{unquote(parts.netloc)}{path}")  # a network share
        return Path(path[1:] if re.match("/[A-Za-z]:", path) else path)
    if parts.netloc:
        raise ValueError(f"Not the URI of a file on this computer: {uri}")
    return Path(path)
