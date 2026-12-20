"""Options for loading and saving, and what loading reports."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path


class RdfFormat(Enum):
    """RDF serializations the library reads and writes."""

    RDF_XML = "xml"
    """RDF/XML, the format of OWL files written by Protégé and the PASS tools (.owl, .rdf, .xml)."""
    TURTLE = "turtle"
    """Turtle (.ttl)."""
    N_TRIPLES = "nt"
    """N-Triples (.nt)."""
    JSON_LD = "json-ld"
    """JSON-LD (.jsonld, .json); Protégé can also write it into .owl files."""
    CANONICAL_TURTLE = "canonical-turtle"
    """Turtle in the canonical form shared by all PASS libraries: one statement per line, sorted, with fixed
    prefixes, so that every library writes the same text for the same model and git can diff and merge it line by
    line. Reading it is reading Turtle. No file extension selects it; name it when saving."""

    @staticmethod
    def from_file_name(path: str | Path) -> RdfFormat | None:
        """Guesses the format from a file name's extension alone. Loading also looks at the content."""
        name = Path(path).name.lower()
        if name.endswith((".owl", ".rdf", ".xml")):
            return RdfFormat.RDF_XML
        if name.endswith(".ttl"):
            return RdfFormat.TURTLE
        if name.endswith(".nt"):
            return RdfFormat.N_TRIPLES
        if name.endswith((".jsonld", ".json")):
            return RdfFormat.JSON_LD
        return None


class IriHandling(Enum):
    """What to do with IRIs that are not valid, such as ``...#[Test]_Model`` or ``.../SID 18``."""

    REPAIR = "repair"
    """Percent-encode the characters that make an IRI invalid (' ' becomes %20, '[' becomes %5B, ...). Valid IRIs
    are never changed, and the same invalid IRI is always repaired the same way. Each repair is reported."""
    STRICT = "strict"
    """Refuse to load a document with invalid IRIs; the exception lists all of them with their line numbers."""


class Links(Enum):
    """Which directions of a link are written, for links whose property has an inverse in the ontologies."""

    BOTH_DIRECTIONS = "both"
    """Both directions: for ``t hasSourceState s`` the file also gets ``s hasOutgoingTransition t``, and so on for
    every owl:inverseOf pair. Tools that do not apply the ontology then find every link from either end."""
    AS_STATED = "as-stated"
    """Exactly the statements the document holds: a loaded file saved unchanged is written back unchanged."""


class LoadIssueKind(Enum):
    """What kind of issue a LoadIssue is. Later versions may add kinds."""

    IRI_REPAIRED = "iri-repaired"
    """An invalid IRI was replaced by a valid, percent-encoded one."""
    IRI_INVALID = "iri-invalid"
    """An invalid IRI was found (reported in strict mode, where nothing is repaired)."""
    LITERAL_INVALID = "literal-invalid"
    """A literal does not match its datatype, e.g. "P1DT"^^xsd:dayTimeDuration. It is kept unchanged."""


@dataclass(frozen=True)
class LoadIssue:
    """Something found while loading a document. Created by the library."""

    kind: LoadIssueKind
    line: int
    """The line of the first occurrence in the source (1-based), or 0 if unknown."""
    original: str
    """The text as it was in the source: the IRI, or the literal's lexical form."""
    replacement: str = ""
    """For IRI_REPAIRED the IRI used instead, for IRI_INVALID the IRI a repair would produce; empty for literals."""
    occurrences: int = 1
    """How many times the same issue occurred in the source."""
    detail: str = ""
    """Where the issue is, e.g. the datatype, property and element of an invalid literal; may be empty."""

    @property
    def message(self) -> str:
        """A one-line description for logs and user messages."""
        where = f"line {self.line}: " if self.line > 0 else ""
        times = f" ({self.occurrences} occurrences)" if self.occurrences > 1 else ""
        about = f" {self.detail}" if self.detail else ""
        if self.kind is LoadIssueKind.IRI_REPAIRED:
            return f"{where}invalid IRI <{self.original}> repaired to <{self.replacement}>{times}"
        if self.kind is LoadIssueKind.IRI_INVALID:
            return f"{where}invalid IRI <{self.original}>{times}"
        return f'{where}invalid value "{self.original}"{about}{times}'


class UnreadableDocumentError(ValueError):
    """Raised when a file is not a readable RDF document (wrong format, malformed XML or JSON, ...)."""


class InvalidIriError(UnreadableDocumentError):
    """Raised in strict mode when a document contains invalid IRIs."""

    def __init__(self, issues: list[LoadIssue]):
        self.issues = issues
        super().__init__("Invalid IRIs (strict mode):\n" + "\n".join(i.message for i in issues))
