"""The inferences every document gets over the bundled ontologies (port of the Java library's PassInference).

Class and property hierarchies (as in RDFS, without domain and range) and the inverse of every owl:inverseOf pair.
With the inverses, a link can be read from either end however the file stated it: a state's outgoing transitions are
found whether the file says ``state hasOutgoingTransition t`` or ``t hasSourceState state``. PASS tools usually write
only one direction, and the ontology does not require both.

Inference is materialized: the inferred graph holds the document's statements plus everything they entail. Hierarchy
statements inside the document (a model file may define its own subclasses) take part, too.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import resources

from rdflib import OWL, RDF, RDFS, Graph, Literal, URIRef
from rdflib.term import Node

ONTOLOGY_FILES = {
    "standard_PASS_ont_v_1.1.0.owl": "http://www.i2pm.net/standard-pass-ont",
    "ALPS_ont_v_0.9.0.owl": "http://www.imi.kit.edu/abstract-pass-ont",
}

_HIERARCHY = (RDFS.subClassOf, RDFS.subPropertyOf, OWL.inverseOf)


@lru_cache(maxsize=1)
def schema() -> Graph:
    """The bundled Standard PASS 1.1.0 and ALPS 0.9.0 ontologies in one graph (read once)."""
    graph = Graph()
    package = resources.files("alps_api") / "resources"
    for file_name, iri in ONTOLOGY_FILES.items():
        graph.parse(data=(package / file_name).read_bytes(), format="xml", publicID=iri)
    return graph


class Hierarchy:
    """Class and property hierarchies and inverses, closed transitively, for one set of hierarchy statements."""

    def __init__(self, statements: list[tuple[Node, Node, Node]]):
        sub_class: dict[Node, set[Node]] = {}
        sub_property: dict[Node, set[Node]] = {}
        inverses: dict[Node, set[Node]] = {}
        for s, p, o in statements:
            if not isinstance(o, URIRef):
                continue  # restrictions and other anonymous classes play no part
            if p == RDFS.subClassOf:
                sub_class.setdefault(s, set()).add(o)
            elif p == RDFS.subPropertyOf:
                sub_property.setdefault(s, set()).add(o)
            elif p == OWL.inverseOf:
                inverses.setdefault(s, set()).add(o)
                inverses.setdefault(o, set()).add(s)
        self.super_classes = _closure(sub_class)
        self.super_properties = _closure(sub_property)
        self.inverses = {p: frozenset(q) for p, q in inverses.items()}
        self._entailed: dict[Node, frozenset[tuple[Node, bool]]] = {}

    def is_subclass_of(self, sub: Node, sup: Node) -> bool:
        return sub == sup or sup in self.super_classes.get(sub, ())

    def entailed(self, prop: Node) -> frozenset[tuple[Node, bool]]:
        """Everything ``a prop b`` makes true: (q, False) for ``a q b``, (q, True) for ``b q a``; includes prop."""
        result = self._entailed.get(prop)
        if result is None:
            seen: set[tuple[Node, bool]] = set()
            todo = [(prop, False)]
            while todo:
                nxt = todo.pop()
                if nxt in seen:
                    continue
                seen.add(nxt)
                q, inverse = nxt
                todo += [(sup, inverse) for sup in self.super_properties.get(q, ())]
                todo += [(inv, not inverse) for inv in self.inverses.get(q, ())]
            result = self._entailed[prop] = frozenset(seen)
        return result


@lru_cache(maxsize=1)
def schema_hierarchy() -> Hierarchy:
    return Hierarchy(_hierarchy_statements(schema()))


def hierarchy_for(raw: Graph) -> Hierarchy:
    """The hierarchy of the ontologies plus the hierarchy statements of a document (if it has any)."""
    own = _hierarchy_statements(raw)
    if not own:
        return schema_hierarchy()
    return Hierarchy(_hierarchy_statements(schema()) + own)


def materialize(raw: Graph, hierarchy: Hierarchy) -> Graph:
    """The document's statements plus types from the class hierarchy, super-properties and inverses."""
    inferred = Graph()
    for prefix, namespace in raw.namespaces():
        inferred.bind(prefix, namespace, override=False)
    for triple in raw:
        infer_from(triple, hierarchy, inferred)
    return inferred


def infer_from(triple, hierarchy: Hierarchy, inferred: Graph) -> None:
    """Adds one statement and everything it entails to an inferred graph. As the hierarchies are closed in advance,
    what a statement entails does not depend on the other statements: materializing is this for every statement, and
    adding a statement to a document only needs this for it. Not for hierarchy statements (subClassOf,
    subPropertyOf, inverseOf), which change the hierarchy itself."""
    add = inferred.add
    for c in conclusions(triple, hierarchy):
        add(c)


def conclusions(triple, hierarchy: Hierarchy) -> list:
    """A statement and everything it entails by itself (the statement included)."""
    s, p, o = triple
    result = [(s, p, o)]
    if p == RDF.type:
        result += [(s, RDF.type, sup) for sup in hierarchy.super_classes.get(o, ())]
        return result
    for q, inverse in hierarchy.entailed(p):
        if not inverse:
            result.append((s, q, o))
        elif not isinstance(o, Literal):
            result.append((o, q, s))
    return result


def withdraw(removed, raw: Graph, hierarchy: Hierarchy, inferred: Graph) -> None:
    """Takes statements that were removed from the document out of an inferred graph, with what they entailed, but
    keeps every conclusion that a remaining statement still entails (a receive state that stops being the initial
    state is still a state). As each conclusion follows from a single statement, the statements that could still
    support it are few and found by index: the other types of the same element, or the same link stated with another
    property or in the other direction. ``raw`` is the document after the removal. Not for hierarchy statements."""
    for triple in removed:
        for c in conclusions(triple, hierarchy):
            if not _supported(c, raw, hierarchy):
                inferred.remove(c)


def _supported(c, raw: Graph, hierarchy: Hierarchy) -> bool:
    """Whether a statement of the document entails ``c``."""
    s, p, o = c
    if p == RDF.type:
        return any(t == o or o in hierarchy.super_classes.get(t, ()) for t in raw.objects(s, RDF.type))
    # the links the document states between the two elements (usually one or two), in either direction
    if any((p, False) in hierarchy.entailed(q) for q in raw.predicates(s, o)):
        return True
    return not isinstance(o, Literal) and any((p, True) in hierarchy.entailed(q) for q in raw.predicates(o, s))


def with_inverse_links(raw: Graph, hierarchy: Hierarchy) -> Graph:
    """A copy of the statements with the reverse direction of links added.

    For each link, every reverse form it entails is written whose property has an inverse of its own: for
    ``s containsBehavior b`` that is ``b belongsTo s`` (containsBehavior is a kind of contains, whose inverse is
    belongsTo). Iterated to a fixpoint, so saving is stable: a file saved this way, loaded and saved again, does not
    change. Neither types nor generic super-properties are added. The same rule as alps.java.api.
    """
    result = Graph()
    for prefix, namespace in raw.namespaces():
        result.bind(prefix, namespace, override=False)
    for triple in raw:
        result.add(triple)
    todo = list(raw)
    while todo:
        s, p, o = todo.pop()
        if isinstance(o, Literal):
            continue
        for q, inverse in hierarchy.entailed(p):
            if not inverse or q not in hierarchy.inverses:
                continue
            reverse = (o, q, s)
            if reverse not in result:
                result.add(reverse)
                todo.append(reverse)
    return result


def _hierarchy_statements(graph: Graph) -> list[tuple[Node, Node, Node]]:
    return [t for p in _HIERARCHY for t in graph.triples((None, p, None))]


def _closure(direct: dict[Node, set[Node]]) -> dict[Node, frozenset[Node]]:
    result: dict[Node, frozenset[Node]] = {}
    for start in direct:
        seen: set[Node] = set()
        todo = list(direct[start])
        while todo:
            nxt = todo.pop()
            if nxt in seen or nxt == start:
                continue
            seen.add(nxt)
            todo += direct.get(nxt, ())
        result[start] = frozenset(seen)
    return result
