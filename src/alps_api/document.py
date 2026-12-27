"""PASS documents: loading, the inferred graph, element lookup and saving."""

from __future__ import annotations

import contextlib
import logging
import re
import time
import warnings
import xml.parsers.expat
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, TypeVar, overload

import rdflib
import rdflib.parser
import rdflib.plugin
from rdflib import OWL, RDF, RDFS, Graph, Literal, URIRef
from rdflib.namespace import NamespaceManager
from rdflib.term import Node

from . import _canonical, _inference, _iri_split, _limits
from ._iri_repair import decode, scan_rdf_xml
from ._jsonld_repair import scan_json_ld
from ._lang_tags import format_tag, json_ld_keeps, split_direction
from ._literal_check import check as check_literals
from ._literal_check import is_valid as literal_is_valid
from ._literal_lines import turtle_lines
from ._recursion import with_deep_recursion
from .elements import VIEW_TYPES, PassElement, ProcessModel, by_iri
from .validation import ValidationOptions, ValidationReport
from .issues import InvalidIriError, IriHandling, Links, LoadIssue, RdfFormat, UnreadableDocumentError
from .location import ModelLocation, detect_format, location_of
from .vocab import Alps, StandardPass

if TYPE_CHECKING:
    from .merge import PassMerge

log = logging.getLogger("alps_api")

E = TypeVar("E", bound=PassElement)

_ELEMENT = URIRef(StandardPass.PASSProcessModelElement)
_ID = URIRef(StandardPass.hasModelComponentID)


_HIERARCHY_PROPERTIES = (RDFS.subClassOf, RDFS.subPropertyOf, OWL.inverseOf)

# rdflib's RDF/XML parser, noting the lines of invalid literals (_literal_lines)
_RDF_XML_LINES = "alps-rdfxml-lines"
rdflib.plugin.register(_RDF_XML_LINES, rdflib.parser.Parser, "alps_api._literal_lines", "RdfXmlLineParser")


#: rdflib's Turtle parser takes up to 9 frames for each open bracket: more than these get a stack of their own
_FEW_BRACKETS = 10


class _Origin(NamedTuple):
    """The stored state a document started from: where, its revision, and its content as the base of a merge."""

    location: ModelLocation
    revision: str
    content: bytes
    format: RdfFormat
    base_iri: str

    @classmethod
    def at(cls, location: ModelLocation, revision: str, content: bytes, fmt: RdfFormat, base_iri: str) -> _Origin:
        if not revision:
            # without a revision, the next save would overwrite the changes of others unnoticed
            raise ValueError(f"The location gave no revision: {location.name}")
        return cls(location, revision, content, fmt, base_iri)


class PassDocument:
    """A PASS document: an RDF graph holding process models and their elements.

    ``raw_graph`` holds exactly the document's statements; ``graph`` adds what they entail over the bundled
    ontologies (class and property hierarchies, inverse properties). Element views read ``graph``; changes go to
    ``raw_graph``, and ``graph`` follows them.
    """

    def __init__(self, raw: Graph, base_iri: str, load_issues: list[LoadIssue] | None = None):
        self._raw = raw
        self._base_iri = base_iri
        self._load_issues = list(load_issues or [])
        self._inferred: Graph | None = None
        self._hierarchy: _inference.Hierarchy | None = None
        self._views: dict[URIRef, PassElement] = {}
        self._validation_options = ValidationOptions()
        # counts the changes of the raw statements; see revision
        self._revision = 0
        self._seen_size = len(raw)
        # the last validation, the revision it was made at and its options, for current_validation
        self._last_validation: ValidationReport | None = None
        self._last_validation_revision = -1
        self._last_validation_options: ValidationOptions | None = None
        self._origin: _Origin | None = None
        # the revision that is stored at the origin; -1 if the document differs from it from the start
        self._stored_revision = -1
        self._stored_statements: frozenset[tuple] = frozenset()  # what is stored there, see has_unsaved_changes
        self._iri_handling = IriHandling.REPAIR  # how it was loaded, for merge_with_stored
        self._allow_remote_contexts = False  # likewise

    # ---------------------------------------------------------------- creating and loading

    @classmethod
    def create(cls, base_iri: str) -> PassDocument:
        """An empty document whose new elements get IRIs ``base_iri#id``."""
        base = base_iri.rstrip("#")
        raw = Graph()
        raw.bind("", base_iri if base_iri.endswith(("#", "/")) else base_iri + "#")
        raw.bind("pass", StandardPass.NS)
        raw.bind("alps", Alps.NS)
        ontology = URIRef(base)
        raw.add((ontology, RDF.type, OWL.Ontology))
        for imported in _inference.ONTOLOGY_FILES.values():
            raw.add((ontology, OWL.imports, URIRef(imported)))
        return cls(raw, base)

    @classmethod
    def load(cls, path: str | Path, *, iri_handling: IriHandling = IriHandling.REPAIR,
             on_issue: Callable[[LoadIssue], None] | None = None,
             validation: ValidationOptions | None = None,
             allow_remote_contexts: bool = False) -> PassDocument:
        """Loads a document from a file. The format is taken from the content and the file name.

        Invalid IRIs are repaired and reported (``load_issues``), or refused with ``IriHandling.STRICT``.
        ``validation`` becomes the document's validation options; with ``validate_on_load`` the document is
        validated right after loading and the report goes to ``on_report``.

        ``allow_remote_contexts`` also loads contexts that a JSON-LD document only refers to
        (``"@context": "https://..."``). Without it, such a document is refused, because loading it would make this
        computer contact any address the document names. Only for documents from people you trust.
        """
        path = Path(path)
        data = path.read_bytes()
        fmt = detect_format(path, data)
        if fmt is None:
            raise UnreadableDocumentError(f"Unknown RDF format: {path}")
        return cls._parse(data, fmt, path.resolve().as_uri(), iri_handling, on_issue, str(path),
                          allow_remote_contexts)._loaded(validation)

    @classmethod
    def loads(cls, data: str | bytes, fmt: RdfFormat, base_iri: str, *,
              iri_handling: IriHandling = IriHandling.REPAIR,
              on_issue: Callable[[LoadIssue], None] | None = None,
              validation: ValidationOptions | None = None,
              allow_remote_contexts: bool = False) -> PassDocument:
        """Loads a document from a string or bytes in the given format."""
        raw = data.encode("utf-8") if isinstance(data, str) else data
        return cls._parse(raw, fmt, base_iri, iri_handling, on_issue, base_iri,
                          allow_remote_contexts)._loaded(validation)

    @classmethod
    def open(cls, location: str | Path | ModelLocation, *, iri_handling: IriHandling = IriHandling.REPAIR,
             on_issue: Callable[[LoadIssue], None] | None = None,
             validation: ValidationOptions | None = None,
             allow_remote_contexts: bool = False) -> PassDocument:
        """Opens the model stored at a location; ``save()`` writes it back there. A text is a file path or
        an ``https:`` address (see ``ModelLocation.of``). The other parameters are those of ``load``.

        Raises FileNotFoundError if there is no model, and another OSError if it cannot be read."""
        place = location_of(location)
        stored = place.read()
        doc = cls._parse(stored.content, stored.format, stored.base_iri, iri_handling, on_issue,
                         place.name, allow_remote_contexts)._loaded(validation)
        doc._origin = _Origin.at(place, stored.revision, stored.content, stored.format, stored.base_iri)
        doc._stored_revision = doc.revision
        doc._stored_statements = doc._statements()
        return doc

    @classmethod
    def _parse(cls, data: bytes, fmt: RdfFormat, base_iri: str, iri_handling: IriHandling,
               on_issue: Callable[[LoadIssue], None] | None, source: str, allow_remote_contexts: bool = False, *,
               quiet: bool = False) -> PassDocument:
        if fmt is RdfFormat.CANONICAL_TURTLE:
            fmt = RdfFormat.TURTLE  # reading the canonical form is reading Turtle
        issues: list[LoadIssue] = []
        graph = Graph()
        repair = iri_handling is IriHandling.REPAIR
        # Every format is decoded as Java does: a byte order mark, else an XML declaration's encoding, else UTF-8;
        # bytes that are not valid there become U+FFFD
        original = text = decode(data)  # the text as written: line numbers of invalid literals are searched in it
        # the lines the reference names for invalid literals: RDF/XML where their element is closed, Turtle where they
        # start; the other formats name none (the check searches the text)
        literal_lines: dict[str, int] = {}
        with _quiet_rdflib():
            try:
                # the limits (_limits) come first: nothing that recurses may see a document beyond them
                brackets = 0
                scan = None
                if fmt is RdfFormat.JSON_LD:
                    _limits.check_json_nesting(text)
                    scan = scan_json_ld(text, repair, allow_remote_contexts)
                elif fmt is RdfFormat.RDF_XML:
                    scan = scan_rdf_xml(text, repair)
                else:
                    brackets = _limits.check_turtle_nesting(text)
                if scan is not None:
                    issues += scan.issues
                    if iri_handling is IriHandling.STRICT and scan.issues:
                        raise InvalidIriError(scan.issues)
                    text = scan.text
                if fmt is RdfFormat.RDF_XML:
                    text = _limits.expand_entities(text)
                    _limits.check_xml_nesting(text)
                    _require_qualified_root(text)
                    graph.parse(data=text, format=_RDF_XML_LINES, publicID=base_iri, literal_lines=literal_lines,
                                is_invalid=lambda o: not literal_is_valid(o))
                elif brackets > _FEW_BRACKETS:
                    with_deep_recursion(lambda: graph.parse(data=text, format=fmt.value, publicID=base_iri))
                else:
                    graph.parse(data=text, format=fmt.value, publicID=base_iri)
                _languages_as_jena(graph, fmt is RdfFormat.JSON_LD)
            except InvalidIriError:
                raise
            except Exception as e:  # rdflib raises many kinds (SAX, syntax, type errors)
                raise UnreadableDocumentError(f"Not a readable {fmt.name} document: {source}: {e}") from e
            if fmt is RdfFormat.TURTLE:
                invalid = {str(o) for o in graph.objects() if isinstance(o, Literal) and not literal_is_valid(o)}
                literal_lines = turtle_lines(text, invalid)
            issues += check_literals(graph, original, literal_lines)
        for issue in issues:
            if on_issue:
                on_issue(issue)
        if issues and not quiet:
            log.warning("Loaded %s with %d issue(s); first: %s", source, len(issues), issues[0].message)
        declared = sorted(str(s) for s in graph.subjects(RDF.type, OWL.Ontology) if isinstance(s, URIRef))
        doc = cls(graph, declared[0] if declared else base_iri, issues)
        doc._iri_handling = iri_handling
        doc._allow_remote_contexts = allow_remote_contexts
        return doc

    def _loaded(self, validation: ValidationOptions | None) -> PassDocument:
        if validation is not None:
            self._validation_options = validation
            if validation.validate_on_load and validation.enabled:
                validation.on_report(self.validate())
        return self

    # ---------------------------------------------------------------- reading

    @property
    def base_iri(self) -> str:
        """The ontology IRI the document declares, or the IRI it was loaded or created with."""
        return self._base_iri

    @property
    def load_issues(self) -> list[LoadIssue]:
        """What loading found: repaired or invalid IRIs."""
        return list(self._load_issues)

    @property
    def raw_graph(self) -> Graph:
        """The document's own statements, without inferences. Change it only through the element views."""
        return self._raw

    @property
    def graph(self) -> Graph:
        """The document's statements plus inferences over the bundled ontologies (read only)."""
        if self._inferred is None:
            self._inferred = _inference.materialize(self._raw, self._current_hierarchy())
        return self._inferred

    def _current_hierarchy(self) -> _inference.Hierarchy:
        """The class and property hierarchies: the ontologies' plus the document's own hierarchy statements."""
        if self._hierarchy is None:
            self._hierarchy = _inference.hierarchy_for(self._raw)
        return self._hierarchy

    @property
    def process_models(self) -> list[ProcessModel]:
        return self.elements(ProcessModel)

    def elements(self, kind: type[E] = PassElement) -> list[E]:  # type: ignore[assignment]
        """All PASS elements of a kind described in this document, e.g. ``elements(Subject)``, sorted by IRI."""
        graph = self.graph
        result = []
        for node in set(graph.subjects(RDF.type, _ELEMENT)):
            if isinstance(node, URIRef) and (node, None, None) in self._raw:
                view = self._view(node)
                if isinstance(view, kind):
                    result.append(view)
        return sorted(result, key=by_iri)

    def element(self, iri: str) -> PassElement | None:
        node = URIRef(iri)
        return self._view(node) if (node, RDF.type, _ELEMENT) in self.graph else None

    @overload
    def element_by_id(self, element_id: str) -> PassElement | None: ...

    @overload
    def element_by_id(self, element_id: str, kind: type[E]) -> E | None: ...

    def element_by_id(self, element_id: str, kind: type[PassElement] | None = None) -> PassElement | None:
        """The element whose hasModelComponentID equals the id; with several, the one with the smallest IRI.

        With a kind, only elements of that kind count, e.g. ``element_by_id("Customer", Subject)``; None if no
        element of that kind has the id.
        """
        # With several matches (IDs are only unique by convention) the one with the smallest IRI, so the result
        # does not depend on the order of the statements.
        wanted = PassElement if kind is None else kind
        found = []
        for s, o in self._raw.subject_objects(_ID):
            if isinstance(s, URIRef) and isinstance(o, Literal) and str(o) == element_id:
                view = self._view(s)
                if isinstance(view, wanted):
                    found.append(view)
        return min(found, key=by_iri) if found else None

    def label_of(self, iri: str) -> str | None:
        """The label of any resource, e.g. a class the model defines (rdfs:label, else hasModelComponentLabel)."""
        node = URIRef(iri)
        for prop in (RDFS.label, URIRef(StandardPass.hasModelComponentLabel)):
            labels = sorted(str(o) for o in self._raw.objects(node, prop) if isinstance(o, Literal))
            if labels:
                return labels[0]
        return None

    # ---------------------------------------------------------------- editing

    def create_process_model(self, element_id: str) -> ProcessModel:
        """Adds a new, empty process model. New elements get the IRI ``<base IRI>#<id>``."""
        return self._create_element(element_id, URIRef(StandardPass.PASSProcessModel))  # type: ignore[return-value]

    def _new_iri(self, element_id: str) -> URIRef:
        local = "".join(c if c.isalnum() or c in "_-." else "_" for c in element_id)
        base = self._base_iri if self._base_iri.endswith(("#", "/")) else self._base_iri + "#"
        return URIRef(base + local)

    def _fresh_id(self, base: str) -> str:
        """``base`` itself if no element has its IRI yet, else ``base_2``, ``base_3`` and so on."""
        element_id, n = base, 2
        while self._mentions(self._new_iri(element_id)):
            element_id, n = f"{base}_{n}", n + 1
        return element_id

    def _mentions(self, node: URIRef) -> bool:
        return (node, None, None) in self._raw or (None, None, node) in self._raw or (None, node, None) in self._raw

    def _create_element(self, element_id: str, type_node: URIRef) -> PassElement:
        """A new element with the given type and hasModelComponentID."""
        node = self._new_iri(element_id)
        if (node, None, None) in self._raw:
            raise ValueError(f"An element with IRI {node} already exists")
        self._add((node, RDF.type, OWL.NamedIndividual))
        self._add((node, RDF.type, type_node))
        self._add((node, _ID, Literal(element_id)))
        return self._view(node)

    def _delete(self, element: PassElement) -> None:
        """Removes an element, the parts only it contains and its dependents, and every statement about them."""
        outside = set(element._ancestors())
        doomed: dict[PassElement, None] = {element: None}
        changed = True
        while changed:
            changed = False
            for d in list(doomed):
                for dependent in d._dependents():
                    if dependent not in doomed:
                        doomed[dependent] = None
                        changed = True
                for part in d._parts():
                    if part in doomed or part in outside:
                        continue
                    if all(c in doomed or c in outside for c in part.containers):
                        doomed[part] = None
                        changed = True
        removed = []
        for e in doomed:
            removed += list(self._raw.triples((e.node, None, None))) + list(self._raw.triples((None, None, e.node)))
            self._views.pop(e.node, None)
        for triple in removed:
            self._raw.remove(triple)
        self._withdrawn(removed)

    # ---------------------------------------------------------------- validation

    def validate(self, options: ValidationOptions | None = None) -> ValidationReport:
        """Checks the document and returns what was found; never changes it. Without options, the document's
        validation options (see ``validation_options``) decide which checks run.

        As long as the document does not change (see ``revision``), validating again with the same checks, disabled
        rules and minimum severity returns the same report without checking again."""
        from ._validator import Validator

        options = options if options is not None else self._validation_options
        revision = self.revision
        if (self._last_validation is not None and self._last_validation_revision == revision
                and _same_checks(options, self._last_validation_options)):  # type: ignore[arg-type]
            log.debug("Validation reused: the document has not changed since it was validated with these checks")
            return self._last_validation
        started = time.perf_counter_ns()
        self.graph  # computes the hierarchy
        report = Validator.validate(self, options)
        self._last_validation = report
        self._last_validation_revision = revision
        self._last_validation_options = options
        log.debug("Validated in %d ms: %d error(s), %d warning(s), %d finding(s) in all",
                  (time.perf_counter_ns() - started) // 1_000_000, len(report.errors), len(report.warnings),
                  len(report.issues))
        return report

    @property
    def revision(self) -> int:
        """A number that grows with every change of the document's statements; equal numbers mean an unchanged
        document.

        Every change made through the element views counts. rdflib graphs report no changes, so a change made
        directly in ``raw_graph`` is noticed by the number of its statements only: adding or removing statements
        directly counts, but replacing statements directly by as many others (a remove and an add between two reads
        of ``revision``) goes unnoticed. The Java library notices every direct change (Jena reports them); here,
        change the document through the views to be sure."""
        size = len(self._raw)
        if size != self._seen_size:
            self._seen_size = size
            self._revision += 1
        return self._revision

    @property
    def current_validation(self) -> ValidationReport | None:
        """The report of the last validation, if the document has not changed since (see ``revision``); None if it
        was never validated or has changed. Lets a later step (such as SiSi's model check) skip validating again."""
        return self._last_validation if self._last_validation_revision == self.revision else None

    @property
    def validation_options(self) -> ValidationOptions:
        """Which checks ``validate()`` runs, and whether validation runs on save."""
        return self._validation_options

    @validation_options.setter
    def validation_options(self, options: ValidationOptions) -> None:
        self._validation_options = options

    # ---------------------------------------------------------------- location

    @property
    def location(self) -> ModelLocation | None:
        """Where the document was opened or last saved with ``save_as``; None for documents that were created or
        loaded with ``load``."""
        return None if self._origin is None else self._origin.location

    @property
    def has_unsaved_changes(self) -> bool:
        """Whether the document has changes that are not stored at its ``location``. True for a document without a
        location. Changes made directly in ``raw_graph`` count too."""
        if self._origin is None or self._stored_revision != self.revision:
            return True
        # revision misses statements replaced directly in raw_graph by as many others
        if self._statements() == self._stored_statements:
            return False
        # now it is known: forget what was computed before the change (inferences, views, the last validation)
        self._hierarchy = None
        self._changed(True)
        return True

    def _statements(self) -> frozenset[tuple]:
        """The raw statements, to compare. rdflib's literals are equal if their language tags differ in case only,
        so the tags are compared separately."""
        return frozenset((s, p, o, o.language if isinstance(o, Literal) else None) for s, p, o in self._raw)

    def save_as(self, location: str | Path | ModelLocation) -> None:
        """Saves the document to a location, replacing what is stored there, and makes it the document's
        ``location``. With the document's own location it overwrites the changes of others.

        A text is a file path or an ``https:`` address (see ``ModelLocation.of``). ``.ttl`` files are written in
        ``RdfFormat.CANONICAL_TURTLE``; ``FileLocation(path, fmt)`` names another format. Validates first if
        ``validation_options`` say so. If saving fails, the document stays where it was."""
        self._store(location_of(location), None)

    def merge_with_stored(self) -> PassMerge.Result:
        """Merges this document with the model stored at its ``location`` now, after ``save()`` failed with a
        ConcurrentChangeError: ``base`` is the state that was opened or last saved, ``ours`` this document,
        ``theirs`` the stored one (see ``PassMerge``). Neither this document nor the stored one is changed. The
        merged document has the same location: look at the conflicts, then ``save()`` it.

        Raises ValueError if the document has no location or one of the documents cannot be merged (see
        ``PassMerge.three_way``), and FileNotFoundError if the stored model no longer exists."""
        from .merge import PassMerge

        origin = self._require_origin()
        now = origin.location.read()
        base = self._reload(origin.content, origin.format, origin.base_iri)
        result = PassMerge.three_way(base, self, self._reload(now.content, now.format, now.base_iri))
        merged = result.merged
        merged._origin = _Origin.at(origin.location, now.revision, now.content, now.format, now.base_iri)
        merged._validation_options = self._validation_options
        merged._iri_handling = self._iri_handling
        merged._allow_remote_contexts = self._allow_remote_contexts
        return result

    def _reload(self, content: bytes, fmt: RdfFormat, base_iri: str) -> PassDocument:
        """Reads a stored state for a merge: like the document, but without telling listeners or validating."""
        return PassDocument._load_quietly(content, fmt, base_iri, self._iri_handling, self._allow_remote_contexts)

    @classmethod
    def _load_quietly(cls, content: bytes, fmt: RdfFormat, base_iri: str,
                      iri_handling: IriHandling = IriHandling.REPAIR,
                      allow_remote_contexts: bool = False) -> PassDocument:
        """Reads a model to compare it, without logging its issues: opening it has logged them."""
        return cls._parse(content, fmt, base_iri, iri_handling, None, base_iri, allow_remote_contexts, quiet=True)

    def _store(self, location: ModelLocation, expected_revision: str | None) -> None:
        fmt = location.format
        content = self._content_to_save(fmt, Links.BOTH_DIRECTIONS)
        revision, statements = self.revision, self._statements()
        stored = location.write(content, expected_revision)
        self._origin = _Origin.at(location, stored, content, fmt, self._base_iri)
        self._stored_revision = revision
        self._stored_statements = statements

    def _require_origin(self) -> _Origin:
        if self._origin is None:
            raise ValueError("The document has no location; use save_as, or save with a path")
        return self._origin

    # ---------------------------------------------------------------- saving

    @overload
    def save(self) -> None: ...

    @overload
    def save(self, path: str | Path, fmt: RdfFormat | None = None, *, links: Links = ...) -> None: ...

    def save(self, path: str | Path | None = None, fmt: RdfFormat | None = None, *,
             links: Links | None = None) -> None:
        """Without a path, saves the document back to its ``location``; with one, writes a copy to that file (the
        document stays where it was).

        ``save()`` does nothing without unsaved changes (see ``has_unsaved_changes``). It raises
        ConcurrentChangeError if someone else changed the stored model since the document was opened or last saved;
        nothing is written then, and ``merge_with_stored`` helps. It raises ValueError if the document has no
        location; use ``save_as``.

        ``save(path)``: the format defaults to the one the file name suggests.
        No file extension selects ``RdfFormat.CANONICAL_TURTLE``; name it to save in the canonical form. By default
        links are written in both directions (see ``Links``); ``Links.AS_STATED`` writes exactly the document's
        statements.

        Both validate first if ``validation_options`` say so.
        """
        if path is None:
            if fmt is not None or links is not None:
                raise ValueError("fmt and links need a path; a location has its own format")
            origin = self._require_origin()
            if self.has_unsaved_changes:
                self._store(origin.location, origin.revision)
            return
        path = Path(path)
        fmt = fmt or RdfFormat.from_file_name(path)
        if fmt is None:
            raise ValueError(f"Cannot tell the format from the file name: {path}")
        # serialize first, so a failure leaves an existing file intact
        path.write_bytes(self._content_to_save(fmt, Links.BOTH_DIRECTIONS if links is None else links))

    def _content_to_save(self, fmt: RdfFormat, links: Links) -> bytes:
        """The serialized document, validated first if the validation options say so."""
        options = self._validation_options
        if options.validate_on_save and options.enabled:
            report = self.validate()
            options.on_report(report)
            if options.reject_save_with_errors and not report.conforms:
                raise ValueError(f"Not saved: validation found {len(report.errors)} error(s)\n{report}")
        return self.serialize(fmt, links=links)

    def serialize(self, fmt: RdfFormat, *, links: Links = Links.BOTH_DIRECTIONS) -> bytes:
        """The document in the given format. Raises ValueError where it cannot be written in that format, as Java
        does: in RDF/XML every property must end in an XML name (split as Jena does), such as ``#count``; a property
        such as ``http://example.org/props/9`` cannot be written there (nor read back). In
        ``RdfFormat.CANONICAL_TURTLE`` the blank nodes must form trees (see ``content_hash``)."""
        graph = self._raw
        if links is Links.BOTH_DIRECTIONS:
            graph = _inference.with_inverse_links(self._raw, self._current_hierarchy())
        if fmt is RdfFormat.CANONICAL_TURTLE:
            try:
                return self._canonical_turtle(graph).encode("utf-8")
            except ValueError as e:
                raise ValueError(f"Could not write the document as {fmt.name}: {e}") from e
        if fmt is RdfFormat.RDF_XML:
            _require_xml_characters(graph)
            for p in sorted({str(p) for p in graph.predicates() if isinstance(p, URIRef)}):
                namespace, local = _iri_split.split(p)
                if not _writable_namespace(namespace):
                    raise ValueError(f"Could not write the document as {fmt.name}: Not an RDF IRI: <{namespace}>")
                if not local:
                    raise ValueError(f"Could not write the document as {fmt.name}: {p} (the property does not end in "
                                     "an XML name)")
        names = graph.namespace_manager
        if fmt is RdfFormat.RDF_XML:
            # element names as Jena writes them: rdflib's own split would write "max%20count" as an element name
            graph.namespace_manager = _JenaQnames(graph)
        try:
            content = graph.serialize(format=fmt.value, encoding="utf-8")
            # rdflib writes blank nodes inside each other; what is saved must be readable again
            if fmt is RdfFormat.TURTLE:
                _limits.check_turtle_nesting(content.decode("utf-8"))
            elif fmt is RdfFormat.JSON_LD:
                _limits.check_json_nesting(content.decode("utf-8"))
            return content
        except Exception as e:  # rdflib raises many kinds
            raise ValueError(f"Could not write the document as {fmt.name}: {e}") from e
        finally:
            graph.namespace_manager = names

    def content_hash(self) -> str:
        """The content hash: the lowercase hexadecimal SHA-256 of the document in ``RdfFormat.CANONICAL_TURTLE``
        with links in both directions (the default of ``save``). Equal documents have equal hashes, in every PASS
        library, whatever file format and statement order they were loaded from; any change of a statement changes
        it.

        Raises ValueError if the document's blank nodes do not form trees: a blank node is the object of several
        statements, or can reach itself.
        """
        graph = _inference.with_inverse_links(self._raw, self._current_hierarchy())
        return _canonical.sha256(self._canonical_turtle(graph))

    def _canonical_terms(self) -> list[tuple[str, str, str]]:
        """The statements of the canonical form (the default save statements) as canonical terms; used by the merge.
        Raises ValueError if the canonical form refuses the document."""
        return _canonical.terms(_inference.with_inverse_links(self._raw, self._current_hierarchy()))

    def _canonical_turtle(self, graph: Graph) -> str:
        return _canonical.write(graph, [m.iri for m in self.process_models])

    # ---------------------------------------------------------------- internals for the views

    def _view(self, node: URIRef) -> PassElement:
        view = self._views.get(node)
        if view is None:
            view = self._views[node] = self._select_view(node)(self, node)
        return view

    def _select_view(self, node: URIRef) -> type[PassElement]:
        graph = self.graph
        hierarchy = self._current_hierarchy()
        matching = [(URIRef(t), cls) for t, cls in VIEW_TYPES if (node, RDF.type, URIRef(t)) in graph]
        for type_node, cls in matching:
            if not any(other != type_node and hierarchy.is_subclass_of(other, type_node) for other, _ in matching):
                return cls
        return PassElement

    def _changed(self, type_changed: bool, keep_inferences: bool = False) -> None:
        """Every change of the raw statements through the views ends here. ``keep_inferences``: the inferred graph
        was brought up to date already (an added statement); otherwise it is recomputed when it is next read."""
        self._revision += 1
        self._seen_size = len(self._raw)
        if not keep_inferences:
            self._inferred = None
        if type_changed:
            self._views.clear()

    def _add(self, triple: tuple[Node, Node, Node]) -> None:
        if triple in self._raw:
            return
        self._raw.add(triple)
        # An added statement only adds what it entails itself, so the inferences are extended instead of
        # recomputed; hierarchy statements change the hierarchy itself and need the full recomputation.
        hierarchy_changed = triple[1] in _HIERARCHY_PROPERTIES
        if hierarchy_changed:
            self._hierarchy = None
        incremental = self._inferred is not None and not hierarchy_changed
        if incremental:
            _inference.infer_from(triple, self._current_hierarchy(), self._inferred)
        # a new type changes the view of that element only; a hierarchy statement possibly every view
        if triple[1] == RDF.type:
            self._views.pop(triple[0], None)
        self._changed(hierarchy_changed, incremental)

    def _remove(self, triple: tuple[Node, Node, Node]) -> None:
        if triple not in self._raw:
            return
        self._raw.remove(triple)
        self._withdrawn([triple])

    def _withdrawn(self, removed: list) -> None:
        """Every removal of raw statements through the views ends here: the inferences lose what only the removed
        statements entailed (see _inference.withdraw); hierarchy statements change the hierarchy itself and
        recompute everything."""
        if not removed:
            return
        if any(t[1] in _HIERARCHY_PROPERTIES for t in removed):
            self._hierarchy = None
            self._changed(True)
            return
        if self._inferred is not None:
            _inference.withdraw(removed, self._raw, self._current_hierarchy(), self._inferred)
        for s, p, _ in removed:
            if p == RDF.type:
                self._views.pop(s, None)
        self._changed(False, self._inferred is not None)

    def _remove_links(self, subject: Node, prop: URIRef, obj: Node | None) -> None:
        """Removes ``subject prop obj`` (obj None: all values) in every form the document states it: directly, with
        a sub-property, or in the inverse direction. Otherwise the inference would bring it back."""
        hierarchy = self._current_hierarchy()
        removed: list = []
        # only the properties the document states around the subject can state the link (through rdflib's index;
        # all predicates of the document would mean reading every statement)
        anchors = [n for n in (subject, obj) if n is not None and not isinstance(n, Literal)]
        stated_here: set[Node] = set()
        for anchor in anchors[:1]:
            stated_here |= set(self._raw.predicates(anchor, None)) | set(self._raw.predicates(None, anchor))
        if not anchors:
            stated_here = set(self._raw.predicates())
        for stated in stated_here:
            for entailed, inverse in hierarchy.entailed(stated):
                if entailed != prop:
                    continue
                if not inverse:
                    removed += list(self._raw.triples((subject, stated, obj)))
                elif not isinstance(obj, Literal):
                    removed += list(self._raw.triples((obj, stated, subject)))
        for triple in removed:
            self._raw.remove(triple)
        # nothing removed (such as clearing the source of a new transition): the inferences stay valid
        self._withdrawn(removed)


def _same_checks(a: ValidationOptions, b: ValidationOptions) -> bool:
    """Whether two options make validation report the same: the same checks, rules and minimum severity."""
    return (a.checks == b.checks and a.disabled_rules == b.disabled_rules
            and a.minimum_severity is b.minimum_severity)


@contextlib.contextmanager
def _quiet_rdflib():
    """Parses without rdflib's literal normalization and its noise.

    rdflib normally rewrites lexical forms while parsing ("P1DT" becomes "P1D"), which would change the document's
    data and hide invalid values; and it logs a traceback for every literal it cannot convert, which are reported as
    LoadIssues instead. HTML literals stay texts: any text is valid there, and parsing deeply nested HTML takes minutes.
    """
    term_log = logging.getLogger("rdflib.term")
    level = term_log.level
    normalize = rdflib.NORMALIZE_LITERALS
    valid_langtag = rdflib.term._is_valid_langtag
    html = rdflib.term._toPythonMapping.pop(RDF.HTML, None)
    term_log.setLevel(logging.CRITICAL)
    rdflib.NORMALIZE_LITERALS = False
    # any language tag is readable, as in Jena (rdflib refuses tags such as "en_US" or "123")
    rdflib.term._is_valid_langtag = lambda tag: True
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            yield
    finally:
        if html is not None:
            rdflib.term._toPythonMapping[RDF.HTML] = html
        rdflib.term._is_valid_langtag = valid_langtag
        rdflib.NORMALIZE_LITERALS = normalize
        term_log.setLevel(level)


def _languages_as_jena(graph: Graph, json_ld: bool) -> None:
    """Language tags as Jena keeps them: in Jena's case (EN-us becomes en-US), without an RDF 1.2 base direction
    (en--ltr is en), and in JSON-LD only well-formed ones (the JSON-LD processor drops values with other tags).
    Raises ValueError for a base direction other than ltr and rtl, as Jena does."""
    changes: list[tuple[tuple, Literal | None]] = []
    for s, p, o in graph:
        if not isinstance(o, Literal) or o.language is None:
            continue
        if json_ld and not json_ld_keeps(o.language):
            changes.append(((s, p, o), None))
            continue
        tag = format_tag(split_direction(o.language))
        if tag != o.language:
            changes.append(((s, p, o), Literal(str(o), lang=tag or None)))
    for triple, replacement in changes:
        graph.remove(triple)
        if replacement is not None:
            graph.add((triple[0], triple[1], replacement))


# the characters XML 1.0 does not allow, except surrogates (tab, line feed and carriage return are allowed)
_NOT_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _require_xml_characters(graph: Graph) -> None:
    """Refuses, as Jena does, to write RDF/XML with an IRI or literal holding a character XML 1.0 does not allow."""
    for triple in graph:
        for node in triple:
            texts = [str(node)]
            if isinstance(node, Literal) and node.datatype is not None:
                texts.append(str(node.datatype))
            for text in texts:
                found = _NOT_XML.search(text)
                if found is not None:
                    raise ValueError(f"Could not write the document as RDF_XML: cannot encode (char) "
                                     f"U+{ord(found.group()):04X} in context XML")


class _JenaQnames(NamespaceManager):
    """Qualified names for RDF/XML with the namespace and local name Jena gives a property (see _iri_split); the
    prefixes are the graph's, new namespaces get ns1, ns2, ... as with rdflib."""

    def __init__(self, graph: Graph):
        super().__init__(graph, bind_namespaces="none")

    def compute_qname_strict(self, uri: str, generate: bool = True) -> tuple[str, str, str]:
        namespace, name = _iri_split.split(str(uri))
        if not name:
            raise ValueError(f"{uri} does not end in an XML name")
        ns = URIRef(namespace)
        prefix = self.store.prefix(ns)
        if prefix is None:
            num = 1
            while self.store.namespace(f"ns{num}") is not None:
                num += 1
            prefix = f"ns{num}"
            self.bind(prefix, ns)
        return prefix, ns, name


_URN_NAMESPACE = re.compile(r"urn:(?![xX]-)[A-Za-z0-9][A-Za-z0-9-]{0,30}[A-Za-z0-9]:[^?]*", re.ASCII)


def _writable_namespace(namespace: str) -> bool:
    """Whether Jena's RDF/XML writer accepts a property's namespace: the IRI rules Jena checks there for URNs and
    HTTP (a part of jena-iri3986's checks; the namespace of a property is usually an http IRI or a URN)."""
    scheme = namespace.split(":", 1)[0]
    if scheme.lower() == "urn":
        return _URN_NAMESPACE.fullmatch(namespace) is not None
    if scheme.lower() in ("http", "https"):
        return scheme == scheme.lower() and not namespace[len(scheme) + 1:].startswith("///")
    return True


class _RootFound(Exception):
    pass


#: A character XML 1.0 does not allow anywhere in a document
_NOT_XML_CHAR = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _require_qualified_root(text: str) -> None:
    """RDF/XML needs a namespaced root element (rdf:RDF or a typed node); rdflib would read any other XML file,
    such as an HTML export, as an empty model. And it must consist of XML characters: expat lets NUL characters pass
    (and so reads UTF-16 without a byte order mark, decoded as UTF-8), Java's XML parser does not."""
    bad = _NOT_XML_CHAR.search(text)
    if bad:
        line = text.count("\n", 0, bad.start()) + 1
        raise ValueError(f"line {line}: the character U+{ord(bad.group()):04X} is not allowed in XML")
    parser = xml.parsers.expat.ParserCreate(namespace_separator=" ")
    root: list[str] = []

    def start(name: str, _attributes: dict) -> None:
        root.append(name)
        raise _RootFound

    parser.StartElementHandler = start
    try:
        parser.Parse(text, True)
    except _RootFound:
        pass
    if root and " " not in root[0]:
        raise ValueError(f"the root element <{root[0]}> has no namespace")
