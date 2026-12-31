"""Combines subjects with their extensions (rules E1 to E5; the Java module's Extensions): the result is a copy of the
document in which every extended subject has one behavior, with everything its extensions add and replace. The original
is not changed.

The copies are made from the document's statements with links in both directions, as they are saved: Java writes and
reads them as N-Triples, here they are changed in memory.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from typing import NamedTuple

from rdflib import RDF, Graph, Literal, URIRef
from rdflib.term import Node

from .. import _inference
from ..document import PassDocument
from ..elements import AlpsTransitionType, LayerKind, StateKind, SubjectKind, TransitionKind, utf16_key
from ..vocab import Alps, StandardPass
from ._context import Remark, RemarkKind
from ._names import quoted, strip
from ._views import (
    Document,
    Element,
    MessageExchange,
    ModelLayer,
    ProcessModel,
    State,
    Subject,
    SubjectBehavior,
    Transition,
)

Triple = tuple[Node, Node, Node]
#: Statements in a fixed order
Triples = dict[Triple, None]

_IMPLEMENTS = URIRef(Alps.implements)
_CONTAINS = URIRef(StandardPass.contains)
_HAS_TARGET = URIRef(StandardPass.hasTargetState)
_HAS_INCOMING = URIRef(StandardPass.hasIncomingTransition)
_CONTAINMENT = (_CONTAINS, URIRef(StandardPass.containsBehavior), URIRef(StandardPass.containsBaseBehavior))
# what an extension hands over to the subject it extends
_SUBJECT_KEEPS = frozenset((_IMPLEMENTS, _CONTAINS, *(URIRef(p) for p in (
    StandardPass.containsBehavior, StandardPass.hasMessageExchange, StandardPass.hasIncomingMessageExchange,
    StandardPass.hasOutgoingMessageExchange))))
_REFERENCE_KEEPS = frozenset((_IMPLEMENTS, URIRef(StandardPass.hasOutgoingTransition), _HAS_INCOMING))
_BEHAVIOR_KEEPS = frozenset((_CONTAINS, URIRef(StandardPass.hasEndState)))
_BEHAVIOR_ENDS = frozenset((URIRef(StandardPass.hasInitialState), URIRef(StandardPass.hasEndState)))
_NO_PRIORITY = 2**31 - 1


class Combined(NamedTuple):
    """The combined models (Java: Extensions.Result). ``names`` leads from elements that are gone to those that stand
    for them."""

    document: Document
    names: dict[str, str]
    remarks: list[Remark]


class _Exit(NamedTuple):
    """A transition that leaves a state in the combined behavior, and how deep the extension is that it comes from
    (base: 0)."""

    transition: Transition
    origin: Subject | None
    depth: int


def is_extension(s: Subject) -> bool:
    """Whether a subject extends another one with normal behavior or messages, not only with macros and guards."""
    return s.kind is SubjectKind.EXTENSION and not s.is_provider


def combine(document: Document, models: Iterable[ProcessModel], without: Collection[str],
            targets: Mapping[str, str]) -> Combined:
    """``without``: layers to leave out, by IRI, ID or label. ``targets``: for the targets of ``implements``, what
    stands for elements of the specification that are gone."""
    left = [layer for m in models for layer in m.layers if is_named(layer, without)]
    if left:
        document = _without_layers(document, left)
    current = same(document, models)
    extensions = _Extensions(document, current)
    extended = any(is_extension(s) for m in current for s in m.subjects)
    renamed = bool(targets) and any(iri in targets for m in current for e in m.all for iri in e.implemented)
    if not extended and not renamed:
        return Combined(document, {}, [])
    extensions.triples = _read(document)
    if extended:
        extensions.run()
    extensions.rename_links(dict(targets))
    # in one document, Y may link to what the extensions of X replaced
    extensions.rename_links(extensions.names)
    return Combined(_write(document, extensions.triples), extensions.names, extensions.remarks)


def is_named(e: ProcessModel | ModelLayer, names: Collection[str]) -> bool:
    """Whether one of the names is the IRI, the ID or a label of the element."""
    return e.iri in names or e.id in names or any(label in names for label in e.labels.values())


def with_links(document: Document, links: Mapping[str, Iterable[str]]) -> Document:
    """A copy of a document with additional ``implements`` links, by the IRI of the element that gets them."""
    triples = _read(document)
    for origin, targets in links.items():
        for target in targets:
            triples[URIRef(origin), _IMPLEMENTS, URIRef(target)] = None
    return _write(document, triples)


def with_open_targets(document: Document, models: Iterable[ProcessModel], specifications: Collection[str]) -> Document:
    """A copy of a document in which every transition without a target leads to a placeholder of its own: where it leads
    is open (rule B28). This holds for all behaviors of a specification (given by their IRIs), and for those of
    abstract subjects in other models. A flow restrictor needs its target, and a target that is named but not there is
    a mistake."""
    missing: dict[Transition, SubjectBehavior] = {}
    for m in same(document, models):
        for s in m.subjects:
            if m.iri not in specifications and not s.is_abstract:
                continue
            for b in s.behaviors:
                for t in b.transitions:
                    if (t.source is not None and t.target is None
                            and t.alps_type is not AlpsTransitionType.FLOW_RESTRICTOR):
                        missing[t] = b
    if not missing:
        return document
    triples = _read(document)
    named = {s for s, p, _ in triples if p == _HAS_TARGET} | {o for _, p, o in triples if p == _HAS_INCOMING}
    for t, b in missing.items():
        node = URIRef(t.iri)
        if node in named:
            continue
        placeholder = URIRef(t.iri + "-open-target")
        triples[placeholder, RDF.type, URIRef(Alps.StatePlaceHolder)] = None
        triples[placeholder, URIRef(StandardPass.hasModelComponentLabel), Literal("anywhere")] = None
        triples[node, _HAS_TARGET, placeholder] = None
        triples[URIRef(b.iri), _CONTAINS, placeholder] = None
        # inside a path of a choice segment, it leads anywhere in this path
        for p in b.all_states:
            if p.kind is StateKind.CHOICE_SEGMENT_PATH and t.source in p.inner_states:
                triples[URIRef(p.iri), _CONTAINS, placeholder] = None
    return _write(document, triples)


def same(document: Document, models: Iterable[ProcessModel]) -> list[ProcessModel]:
    """The models of this document with the IRIs of the given ones."""
    return [next(n for n in document.process_models if n.iri == m.iri) for m in models]


# -------------------------------------------------------------------- statements

def _read(document: Document) -> Triples:
    source = document.document
    return dict.fromkeys(_inference.with_inverse_links(source.raw_graph, source._current_hierarchy()))


def _write(original: Document, triples: Iterable[Triple]) -> Document:
    graph = Graph()
    for t in triples:
        graph.add(t)
    return Document(PassDocument(graph, original.document.base_iri))


def _resolve(names: Mapping[str, str], iri: str) -> str:
    now = iri
    for _ in range(len(names) + 1):
        if now not in names:
            break
        now = names[now]
    return now


def _without_layers(document: Document, left: Iterable[ModelLayer]) -> Document:
    """Leaves out layers with everything that only they contain."""
    triples = _read(document)
    inside: dict[Node, list[Node]] = {}
    for s, p, o in triples:
        if p in _CONTAINMENT:
            inside.setdefault(s, []).append(o)
    layers = {URIRef(layer.iri) for layer in left}
    kept: set[Node] = set()
    for m in document.process_models:
        for layer in m.layers:
            if URIRef(layer.iri) not in layers:
                _collect(URIRef(layer.iri), inside, kept)
    gone: set[Node] = set()
    for node in layers:
        _collect(node, inside, gone)
    # The base subject of an extension also has its behavior; what the layer holds itself goes with it.
    extensions: set[Node] = set()
    for m in document.process_models:
        for s in m.subjects:
            if s.extended_subject is not None and URIRef(s.iri) in gone:
                _collect(URIRef(s.iri), inside, extensions)
    gone -= kept - extensions
    gone -= {URIRef(m.iri) for m in document.process_models}
    return _write(document, (t for t in triples if t[0] not in gone and t[2] not in gone))


def _collect(start: Node, inside: Mapping[Node, list[Node]], result: set[Node]) -> None:
    todo = [start]
    while todo:
        node = todo.pop()
        if node not in result:
            result.add(node)
            todo += inside.get(node, ())


# -------------------------------------------------------------------- combining

def _depth(s: Subject) -> int:
    seen: set[Subject] = set()
    now: Subject | None = s
    while now is not None and is_extension(now) and now not in seen:
        seen.add(now)
        now = now.extended_subject
    return len(seen)


class _Extensions:
    def __init__(self, document: Document, models: list[ProcessModel]):
        self._document = document
        self._models = models
        self.names: dict[str, str] = {}
        self.remarks: list[Remark] = []
        self._exits_of: dict[str, list[_Exit]] = {}
        # changes, applied to the statements one after the other
        self.triples: Triples = {}

    def rename_links(self, names: Mapping[str, str]) -> None:
        """Replaces the targets of ``implements`` (Java: rename)."""
        if names:
            self.triples = dict.fromkeys(
                (s, p, URIRef(_resolve(names, str(o))))
                if p == _IMPLEMENTS and isinstance(o, URIRef) and str(o) in names else (s, p, o)
                for s, p, o in self.triples)

    def _replace(self, old: str, by: str, keeps: Collection[URIRef]) -> None:
        """Puts one element in the place of another: of its own statements only ``keeps`` remain."""
        old_node, by_node = URIRef(old), URIRef(by)
        result: Triples = {}
        for t in self.triples:
            s, p, o = t
            if s == old_node:
                if p in keeps:
                    result[by_node, p, by_node if o == old_node else o] = None
            elif o == old_node:
                if p not in _BEHAVIOR_ENDS:
                    result[s, p, by_node] = None
            else:
                result[t] = None
        self.triples = result
        self.names[old] = by

    def _remove(self, iri: str) -> None:
        node = URIRef(iri)
        self.triples = {t: None for t in self.triples if t[0] != node and t[2] != node}

    def run(self) -> None:
        everyone: dict[Subject, None] = {}
        priority: dict[Subject, int] = {}
        for m in self._models:
            everyone.update((s, None) for s in m.subjects if is_extension(s))
            for layer in m.layers:
                number = _NO_PRIORITY if layer.priority is None else layer.priority
                for s in layer.subjects:
                    priority[s] = min(priority.get(s, number), number)
        # First what others extend; of two for the same subject, the one with the smaller number is more important.
        extensions = sorted(everyone, key=lambda s: (_depth(s), priority.get(s, _NO_PRIORITY), utf16_key(s.iri)))
        self._check_new_messages(extensions)
        for s in extensions:
            self._combine(s)

    def _combine(self, extension: Subject) -> None:
        who = f"The extension {quoted(extension)}"
        not_combined = f"{who} could not be combined with the subject it extends: "
        extended = extension.extended_subject
        base = None if extended is None else self._subject(_resolve(self.names, extended.iri))
        if base is None or is_extension(base) or all(base not in m.subjects for m in self._models):
            self._remark("E1", RemarkKind.NOT_CHECKED, extension, not_combined + "that one is not available.")
            return
        own = [b for b in extension.behaviors if not b.is_provided and b.all_states]
        target = base.main_behavior
        if target in own:
            target = None
        if target is None and own:
            self._remark("E1", RemarkKind.NOT_CHECKED, extension, f"{not_combined}{quoted(base)} has no behavior.")
            return
        references: dict[State, State] = {}
        for b in own:
            for s in b.all_states:
                if s.kind is not StateKind.REFERENCE:
                    continue
                to: Element | None = s.referenced_state or next(iter(s.related(Alps.extends)), None)
                if to is not None:
                    to = self._document.element(_resolve(self.names, to.iri))
                if not isinstance(to, State):
                    self._remark("E1", RemarkKind.NOT_CHECKED, extension, f"{not_combined}the state that {quoted(s)}"
                                                                          " refers to is not available.")
                    return
                references[s] = to
        for s, to in references.items():
            self._connect(extension, s, to)
        for s, to in references.items():
            self._replace(s.iri, to.iri, _REFERENCE_KEEPS)
        for b in own:
            assert target is not None
            self._replace(b.iri, target.iri, _BEHAVIOR_KEEPS)
        self._replace(extension.iri, base.iri, _SUBJECT_KEEPS)
        self._remark("E1", RemarkKind.NOTE, extension, f"{who} was combined with {quoted(base)}.")

    def _subject(self, iri: str) -> Subject | None:
        e = self._document.element(iri)
        return e if isinstance(e, Subject) else None

    def _remark(self, rule: str, kind: RemarkKind, e: Element, message: str) -> None:
        self.remarks.append(Remark(rule, kind, e, message))

    def _exits(self, s: State) -> list[_Exit]:
        if s.iri not in self._exits_of:
            self._exits_of[s.iri] = [_Exit(t, None, 0) for t in s.outgoing_transitions]
        return self._exits_of[s.iri]

    def _connect(self, extension: Subject, reference: State, state: State) -> None:
        """Rules E2, E3 and E5: what the transitions at a reference do to the state it refers to."""
        added = reference.exits
        who = f"The extension {quoted(extension)}"
        if not added:
            return
        if state.is_finalized:
            self._remark("E5", RemarkKind.ERROR, reference, f"{who} changes the exits of {quoted(state)}, which is"
                                                            " finalized.")
        before = tuple(self._exits(state))
        if sum(t.kind is TransitionKind.SEND for t in added) > 1 and state.kind is StateKind.SEND:
            self._remark("E2", RemarkKind.ERROR, reference, f"{who} gives the send state {quoted(state)} several send"
                                                            " transitions, but only one is allowed.")
        depth = _depth(extension)
        for t in added:
            old = next((e for e in before if e.transition.is_flow and self._replaces(t, e.transition, state)
                        and e.origin is not extension), None)
            if old is not None and old.depth == depth:
                assert old.origin is not None
                self._remark("E3", RemarkKind.NOTE, t, f"{quoted(t)} of {quoted(extension)} has no effect, because"
                                                       f" {quoted(old.origin)} replaces the same transition and has the"
                                                       " higher priority.")
                self._remove(t.iri)
                continue
            self._exits(state).append(_Exit(t, extension, depth))
            if old is None:
                continue
            if old.transition.alps_type is AlpsTransitionType.FINALIZED:
                self._remark("E5", RemarkKind.ERROR, t, f"{who} replaces {quoted(old.transition)}, which is a final"
                                                        " transition.")
            if old in self._exits(state):
                self._exits(state).remove(old)
            gone = old.transition.iri
            if self._same_condition(t, old.transition):
                # it stands for the old one, so it also implements what that one did
                node = URIRef(gone)
                links = [o for s, p, o in self.triples if s == node and p == _IMPLEMENTS]
                self.triples.update(((URIRef(t.iri), _IMPLEMENTS, o), None) for o in links)
                self.names[gone] = t.iri
                self.triples = {x: None for x in self.triples
                                if x[0] != node and (x[2] != node or x[1] == _IMPLEMENTS)}
            else:
                self._remove(gone)

    def _replaces(self, t: Transition, old: Transition, state: State) -> bool:
        """A send state has only one send transition, so a new one always replaces it."""
        return (t.kind is TransitionKind.SEND and old.kind is TransitionKind.SEND and state.kind is StateKind.SEND
                or self._same_condition(t, old))

    def _same_condition(self, t: Transition, old: Transition) -> bool:
        if t.kind is not old.kind:
            return False
        if t.kind in (TransitionKind.SEND, TransitionKind.RECEIVE):
            return (self._iri(t.message_type) == self._iri(old.message_type)
                    and self._iri(t.partner) == self._iri(old.partner))
        if t.kind in (TransitionKind.TIME, TransitionKind.USER_CANCEL, TransitionKind.SENDING_FAILED):
            return True
        return _stripped(t.label) == _stripped(old.label)

    def _iri(self, e: Element | None) -> str | None:
        return None if e is None else _resolve(self.names, e.iri)

    # ---------------------------------------------------------------- messages

    def _check_new_messages(self, extensions: list[Subject]) -> None:
        """Rule E5 for messages: nothing new for finalized subjects and exchanges."""
        bases = {e.iri: e.extended_subject.iri for e in extensions if e.extended_subject is not None}
        for m in self._models:
            on_extension_layers: set[Element] = set()
            on_others: set[Element] = set()
            for layer in m.layers:
                extends = layer.kind is LayerKind.EXTENSION or any(s in extensions for s in layer.subjects)
                (on_extension_layers if extends else on_others).update(layer.related(StandardPass.contains))
            exchanges = m.elements(MessageExchange)
            added = [e for e in exchanges if e.sender in extensions or e.receiver in extensions
                     or e in on_extension_layers and e not in on_others]
            for e in added:
                sender, receiver = self._end(e.sender, bases), self._end(e.receiver, bases)
                if sender is None or receiver is None:
                    continue
                old = [o for o in exchanges if o not in added and o.sender is sender and o.receiver is receiver]
                if any(o.message_type is e.message_type for o in old):
                    continue
                closed: Element | None = (
                    sender if sender.is_finalized else receiver if receiver.is_finalized
                    else next((o for o in old if o.has_type(Alps.FinalizedMessageExchange)), None))
                if closed is None:
                    continue
                message = "without a name" if e.message_type is None else quoted(e.message_type)
                self._remark("E5", RemarkKind.ERROR, e, f"An extension layer adds the message {message} from"
                                                        f" {quoted(sender)} to {quoted(receiver)}, but"
                                                        f" {quoted(closed)} is finalized.")

    def _end(self, s: Subject | None, bases: Mapping[str, str]) -> Subject | None:
        return None if s is None else self._subject(_resolve(bases, s.iri))


def _stripped(label: str | None) -> str | None:
    return None if label is None else strip(label)
